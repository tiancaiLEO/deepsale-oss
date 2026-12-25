"""Environment-failure streak, cooldown and circuit breaker per workspace.

Only the workspace's single :class:`~deepsale.gates.RiskGuard` wall is the
breaker of record: when two consecutive environment errors occur (for example a
login wall or a captcha on the read-only source line), this module marks that
same wall with a typed reason. The operator clears it only through the
existing human ``/api/v1/risk/resume`` route; daily counters, cooldown and total
risk hits keep their existing meaning. A successful source call resets the
environment streak and cooldown.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .gates import GateError, RiskGuard
from .state import StateError, StateStore, owned_state_store
from .workspace import WorkspaceError

STATE_FILENAME = "env_guard.json"
DEFAULT_THRESHOLD = 2
DEFAULT_COOLDOWN_S = 60
_SAFE_CODE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
TRUE_WALL_CODES = frozenset(
    {
        "captcha_required",
        "login_required",
        "rate_limited",
        "restricted_page",
        "access_restricted",
        "risk_wall",
        "risk_limited",
        "account_restricted",
    }
)


def _safe_code(value) -> str:
    text = str(value or "").strip()
    return text if _SAFE_CODE.match(text) else "environment_error"


def is_true_wall_code(code) -> bool:
    return _safe_code(code) in TRUE_WALL_CODES


def _parse_time(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return parsed


class EnvironmentGuard:
    def __init__(
        self,
        context,
        *,
        threshold: int = DEFAULT_THRESHOLD,
        cooldown_s: int | None = None,
        clock=None,
    ) -> None:
        self.context = context
        self.risk = RiskGuard(context)
        self.state = owned_state_store(
            context, context.base_dir / "run" / STATE_FILENAME
        )
        self.threshold = max(1, int(threshold))
        try:
            self.cooldown_s = (
                DEFAULT_COOLDOWN_S if cooldown_s is None else max(0, int(cooldown_s))
            )
        except (TypeError, ValueError):
            self.cooldown_s = DEFAULT_COOLDOWN_S
        self._clock = clock or (lambda: datetime.now().astimezone())

    def _now(self) -> datetime:
        current = self._clock()
        if not isinstance(current, datetime):
            current = datetime.now().astimezone()
        if current.tzinfo is None:
            current = current.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return current

    def _data(self) -> dict:
        try:
            probe = self.state.inspect()
        except (StateError, WorkspaceError, OSError):
            raise GateError("risk_state_abnormal") from None
        if not probe["valid"]:
            raise GateError("risk_state_abnormal")
        raw = probe["data"]
        try:
            streak = max(0, int(raw.get("streak", 0)))
        except (TypeError, ValueError):
            streak = 0
        last_error = raw.get("last_error")
        if not isinstance(last_error, str) or not _SAFE_CODE.match(last_error):
            last_error = None
        return {
            "streak": streak,
            "last_error": last_error,
            "last_error_at": raw.get("last_error_at")
            if isinstance(raw.get("last_error_at"), str)
            else None,
            "cooldown_until": raw.get("cooldown_until")
            if isinstance(raw.get("cooldown_until"), str)
            else None,
            "human_required": raw.get("human_required") is True,
        }

    def cooldown_remaining(self) -> int:
        data = self._data()
        until = _parse_time(data.get("cooldown_until"))
        if until is None:
            return 0
        remaining = (until - self._now()).total_seconds()
        return max(0, int(remaining))

    def in_cooldown(self) -> bool:
        return self.cooldown_remaining() > 0

    def record_success(self) -> None:
        def mutate(data: dict) -> dict:
            data["streak"] = 0
            data["last_error"] = None
            data["cooldown_until"] = None
            return data

        self._update(mutate)

    def _update(self, mutate) -> dict:
        try:
            return self.state.update(mutate)
        except (StateError, WorkspaceError, OSError):
            raise GateError("risk_state_abnormal") from None

    def record_environment_error(self, code: str) -> dict:
        normalized = _safe_code(code)
        now = self._now()
        outcome = {"streak": 0, "tripped": False, "cooldown_until": None}

        def mutate(data: dict) -> dict:
            try:
                previous = max(0, int(data.get("streak", 0)))
            except (TypeError, ValueError):
                previous = 0
            streak = previous + 1
            data["streak"] = streak
            data["last_error"] = normalized
            data["last_error_at"] = now.isoformat(timespec="seconds")
            if self.cooldown_s > 0:
                data["cooldown_until"] = (
                    now + timedelta(seconds=self.cooldown_s)
                ).isoformat(timespec="seconds")
            else:
                data["cooldown_until"] = None
            outcome["streak"] = streak
            outcome["cooldown_until"] = data["cooldown_until"]
            return data

        self._update(mutate)
        if outcome["streak"] >= self.threshold:
            risk = self.risk.status()
            if not risk.get("walled"):
                self.risk.mark_wall("environment_error:%s" % normalized)
            outcome["tripped"] = True
        return outcome

    def record_human_required(self, code: str) -> dict:
        """A platform/takeover signal walls on the first hit for a human."""
        normalized = _safe_code(code)
        now = self._now()
        current = self._data()
        risk = self.risk.status()
        if current.get("human_required") and risk.get("walled"):
            return {
                "tripped": True,
                "streak": current["streak"],
                "cooldown_until": None,
            }
        outcome = {"tripped": True, "streak": 0, "cooldown_until": None}

        def mutate(data: dict) -> dict:
            try:
                previous = max(0, int(data.get("streak", 0)))
            except (TypeError, ValueError):
                previous = 0
            data["streak"] = previous + 1
            data["last_error"] = normalized
            data["last_error_at"] = now.isoformat(timespec="seconds")
            data["cooldown_until"] = None
            data["human_required"] = True
            outcome["streak"] = data["streak"]
            return data

        self._update(mutate)
        reason = "human_required:%s" % normalized
        if not risk.get("walled"):
            self.risk.mark_wall(reason)
        if normalized in TRUE_WALL_CODES:
            # Adaptive BSK pacing reacts only to a real safety wall. A
            # minute-level environment jitter never reaches this branch and
            # therefore never shrinks the daily limit or sets a 6-hour cooldown.
            try:
                from .drivers import record_real_wall_usage

                record_real_wall_usage(self.context, normalized, now=now)
            except Exception:
                pass
            try:
                from .scheduler import pause_for_risk_wall

                pause_for_risk_wall(self.context, reason=reason, now=now)
            except Exception:
                pass
        return outcome

    def reset(self) -> None:
        """Human recovery clears the environment streak and cooldown only."""
        def mutate(data: dict) -> dict:
            data["streak"] = 0
            data["last_error"] = None
            data["cooldown_until"] = None
            data["human_required"] = False
            return data

        self._update(mutate)
        try:
            from .drivers import clear_human_wall_cooldowns

            clear_human_wall_cooldowns(self.context)
        except Exception:
            pass

    def status(self) -> dict:
        try:
            data = self._data()
        except GateError:
            return {
                "threshold": self.threshold,
                "streak": 0,
                "last_error": None,
                "last_error_at": None,
                "cooldown_remaining_s": 0,
                "walled": True,
                "wall_reason": "risk_state_abnormal",
                "risk_hits": 0,
                "human_required": True,
                "abnormal": True,
            }
        risk = self.risk.status()
        return {
            "threshold": self.threshold,
            "streak": data["streak"],
            "last_error": data["last_error"],
            "last_error_at": data["last_error_at"],
            "cooldown_remaining_s": self.cooldown_remaining(),
            "walled": bool(risk.get("walled")),
            "wall_reason": risk.get("wall_reason"),
            "risk_hits": risk.get("risk_hits"),
            "human_required": bool(data.get("human_required")),
            "abnormal": False,
        }
