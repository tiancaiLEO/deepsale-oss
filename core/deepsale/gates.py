"""Per-client egress, budget and risk gates, all persisted under the workspace.

``EgressGate`` is fail-closed: no outbound or paid call happens until the switch
is explicitly opened, and a paid call reserves budget atomically before any
outbound is counted. A reservation that cannot be turned into an outbound call is
released again, so a failed ledger write never strands budget.

``RiskGuard`` stops batches on a daily limit, a round cooldown or a risk wall, and
its counters survive concurrent writers and restarts. ``RunGuard`` separates
environmental failures from repeated errors: the same-error pause needs an
unbroken run of one code, while the batch stop counts every consecutive failure.

No guard re-applies its defaults on construction: a rebuild only fills in the
keys a fresh workspace does not have yet, so the operator's persisted limits
survive a restart. Every entry point (manual, simulated timer, retry) uses the
same check-then-record methods.
"""

from __future__ import annotations

import secrets
import re
from datetime import date, datetime, timedelta

from .state import StateError, StateStore
from .workspace import WorkspaceContext


class GateError(RuntimeError):
    code = "gate_error"


class EgressBlocked(GateError):
    code = "egress_blocked"


class BudgetExceeded(GateError):
    code = "budget_exceeded"


RISK_DEFAULTS = {"daily_limit": 100, "cooldown_s": 0}
RUN_DEFAULTS = {"pause_threshold": 3, "repeat_limit": 3, "retry_limit": 5}


def _now_iso(now) -> str:
    if isinstance(now, str):
        return now
    return now.isoformat()


def _seed_missing(**defaults):
    """A mutation that fills in missing keys and never overwrites a stored one."""

    def mutate(data: dict) -> dict:
        for key, value in defaults.items():
            data.setdefault(key, value)
        return data

    return mutate


class BudgetLedger:
    """Atomic per-workspace budget: reserve before spend, reconcile after restart.

    ``available`` is what has never been committed: the budget minus what is
    already spent and minus what is currently reserved. A settled reservation
    moves into ``spent`` and stays there, so it can never be reserved twice.
    """

    def __init__(self, context: WorkspaceContext) -> None:
        self.state = StateStore(context.base_dir / "run" / "budget.json")

    def set_budget(self, amount: int) -> None:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise BudgetExceeded("budget_must_be_non_negative")
        self.state.update(lambda d: {**d, "budget": amount, "reserved": int(d.get("reserved", 0)), "spent": int(d.get("spent", 0))})

    def snapshot(self) -> dict:
        data = self.state.read()
        budget = int(data.get("budget", 0))
        reserved = int(data.get("reserved", 0))
        spent = int(data.get("spent", 0))
        return {
            "budget": budget,
            "reserved": reserved,
            "spent": spent,
            "available": budget - spent - reserved,
        }

    def reserve(self, amount: int) -> str:
        """Atomically reserve ``amount``; raises before any spend on shortfall."""
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise BudgetExceeded("amount_must_be_positive")
        reservation_id = secrets.token_hex(8)

        def mutate(data: dict) -> dict:
            budget = int(data.get("budget", 0))
            reserved = int(data.get("reserved", 0))
            spent = int(data.get("spent", 0))
            available = budget - spent - reserved
            if amount > available:
                raise BudgetExceeded("budget_insufficient")
            data["reserved"] = reserved + amount
            data.setdefault("reservations", {})[reservation_id] = amount
            return data

        self.state.update(mutate)
        return reservation_id

    def settle(self, reservation_id: str) -> int:
        """Move a reservation to spent; returns the settled amount."""
        settled = {"amount": 0}

        def mutate(data: dict) -> dict:
            reservations = data.get("reservations", {})
            amount = int(reservations.pop(reservation_id, 0))
            settled["amount"] = amount
            data["reserved"] = max(0, int(data.get("reserved", 0)) - amount)
            data["spent"] = int(data.get("spent", 0)) + amount
            return data

        self.state.update(mutate)
        return settled["amount"]

    def release(self, reservation_id: str) -> int:
        """Drop a reservation without spending it; returns the released amount.

        This is the rollback path: a reservation that never became an outbound
        call must go back to ``available`` and must not appear in ``spent``.
        """
        released = {"amount": 0}

        def mutate(data: dict) -> dict:
            reservations = data.get("reservations", {})
            amount = int(reservations.pop(reservation_id, 0))
            released["amount"] = amount
            data["reserved"] = max(0, int(data.get("reserved", 0)) - amount)
            return data

        self.state.update(mutate)
        return released["amount"]

    def reconcile_outstanding(self) -> int:
        """Conservatively turn every outstanding reservation into spent.

        Called once at service startup while the single-instance lock is held:
        any reservation still on disk belongs to a previous, dead process and
        may already have reached the provider, so it is never returned to
        ``available``. Returns the total amount reconciled.
        """
        settled = {"total": 0}

        def mutate(data: dict) -> dict:
            reservations = data.get("reservations", {}) or {}
            total = 0
            if isinstance(reservations, dict):
                for value in reservations.values():
                    if isinstance(value, bool):
                        continue
                    try:
                        total += max(0, int(value))
                    except (TypeError, ValueError):
                        continue
            data["reserved"] = 0
            data["reservations"] = {}
            if total:
                data["spent"] = int(data.get("spent", 0)) + total
            settled["total"] = total
            return data

        self.state.update(mutate)
        return settled["total"]


class EgressGate:
    """Fail-closed outbound gate with an optional paid budget reservation."""

    def __init__(self, context: WorkspaceContext) -> None:
        self.context = context
        self.ledger = StateStore(context.base_dir / "run" / "egress.json")
        self.budget = BudgetLedger(context)

    def open(self) -> None:
        self.ledger.update(lambda d: {**d, "enabled": True})

    def close(self) -> None:
        self.ledger.update(lambda d: {**d, "enabled": False})

    def is_open(self) -> bool:
        return bool(self.ledger.read().get("enabled"))

    def outbound_count(self) -> int:
        return int(self.ledger.read().get("outbound", 0))

    def check(self, *, paid: bool = False, amount: int = 0) -> str | None:
        """Gate one outbound call; returns a reservation id for a paid call."""
        if not self.is_open():
            raise EgressBlocked("egress_closed")
        reservation_id = None
        if paid:
            reservation_id = self.budget.reserve(amount)
        try:
            self.ledger.update(lambda d: {**d, "outbound": int(d.get("outbound", 0)) + 1})
        except BaseException:
            # The outbound was never counted, so the reservation must not stay
            # claimed: release it before surfacing the failure.
            if reservation_id is not None:
                try:
                    self.budget.release(reservation_id)
                except StateError:
                    pass
            raise
        return reservation_id


class RiskGuard:
    """Daily limit, round cooldown and a risk wall, with monotonic hit counters."""

    def __init__(self, context: WorkspaceContext) -> None:
        self.state = StateStore(context.base_dir / "run" / "risk.json")

    def configure(self, *, daily_limit: int = 100, cooldown_s: int = 0) -> None:
        def mutate(data: dict) -> dict:
            data["daily_limit"] = int(daily_limit)
            data["cooldown_s"] = int(cooldown_s)
            return data

        self.state.update(mutate)

    def _read(self) -> dict:
        return self.state.read()

    def _inspect_valid(self) -> tuple[bool, dict]:
        probe = self.state.inspect()
        if not probe["valid"]:
            return False, {}
        return self._normalize_valid(probe["data"])

    @staticmethod
    def _normalize_valid(raw) -> tuple[bool, dict]:
        if not isinstance(raw, dict):
            return False, {}
        data = dict(raw)
        for key, value in RISK_DEFAULTS.items():
            data.setdefault(key, value)
        # Expected scalar types must be sane; a malformed stored value blocks
        # the gate instead of letting a comparison raise or pass silently.
        for key in ("daily_limit", "cooldown_s", "rounds_today", "risk_hits"):
            value = data.get(key, 0)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return False, {}
        if "wall" in data and not isinstance(data.get("wall"), bool):
            return False, {}
        if data.get("wall_reason") is not None and not isinstance(data.get("wall_reason"), str):
            return False, {}
        if data.get("day") is not None:
            day_value = data.get("day")
            if not isinstance(day_value, str) or not re.fullmatch(
                r"\d{4}-\d{2}-\d{2}", day_value
            ):
                return False, {}
            try:
                date.fromisoformat(day_value)
            except ValueError:
                return False, {}
        if data.get("resumed_by") is not None and not isinstance(data.get("resumed_by"), str):
            return False, {}
        if data.get("resumed_at") is not None and not isinstance(data.get("resumed_at"), str):
            return False, {}
        if data.get("resumed_at") not in (None, ""):
            try:
                _as_datetime(data["resumed_at"])
            except (TypeError, ValueError):
                return False, {}
        if data.get("last_round_at") not in (None, ""):
            try:
                _as_datetime(data["last_round_at"])
            except (TypeError, ValueError):
                return False, {}
        return True, data

    def _blocked_reason(self, moment: datetime, data: dict) -> str | None:
        if data.get("wall"):
            return "wall"
        day = moment.date().isoformat()
        if data.get("day") == day and int(data.get("rounds_today", 0)) >= int(
            data.get("daily_limit", 10**9)
        ):
            return "daily_limit"
        last = data.get("last_round_at")
        cooldown = int(data.get("cooldown_s", 0))
        if last and cooldown > 0:
            try:
                if moment - _as_datetime(last) < timedelta(seconds=cooldown):
                    return "cooldown"
            except (TypeError, ValueError):
                return "state_abnormal"
        return None

    def status(self, now=None) -> dict:
        """Read-only, fail-closed breaker view with the current block reason."""
        moment = _as_datetime(now if now is not None else datetime.now().astimezone())
        valid, data = self._inspect_valid()
        if not valid:
            return {
                "status": "abnormal",
                "tripped": True,
                "walled": True,
                "wall": True,
                "wall_reason": "state_abnormal",
                "risk_hits": 0,
                "daily_limit": RISK_DEFAULTS["daily_limit"],
                "cooldown_s": RISK_DEFAULTS["cooldown_s"],
                "rounds_today": 0,
                "day": None,
                "last_round_at": None,
                "can_start_round": False,
                "blocked_reason": "state_abnormal",
                "abnormal": True,
                "can_resume": False,
            }
        walled = bool(data.get("wall"))
        reason = self._blocked_reason(moment, data)
        return {
            "status": "open" if walled else ("blocked" if reason else "closed"),
            "tripped": walled,
            "walled": walled,
            "wall": walled,
            "wall_reason": data.get("wall_reason") if walled else None,
            "last_wall_reason": data.get("wall_reason"),
            "risk_hits": int(data.get("risk_hits", 0)),
            "daily_limit": int(data.get("daily_limit", RISK_DEFAULTS["daily_limit"])),
            "cooldown_s": int(data.get("cooldown_s", RISK_DEFAULTS["cooldown_s"])),
            "rounds_today": int(data.get("rounds_today", 0)),
            "day": data.get("day"),
            "last_round_at": data.get("last_round_at"),
            "can_start_round": reason is None,
            "blocked_reason": reason,
            "abnormal": False,
            "can_resume": walled,
            "resumed_at": data.get("resumed_at"),
            "resumed_by": data.get("resumed_by"),
        }

    def manual_resume(self, *, actor) -> dict:
        """Clear only the risk wall on an explicit human action.

        Daily quota, cooldown, the day's round counter and the monotonic risk
        hit count are preserved exactly. An abnormal stored state is refused
        rather than overwritten.
        """
        if actor != "human":
            raise GateError("human_actor_required")
        changed = False

        class _NoChange(Exception):
            pass

        def mutate(data: dict) -> dict:
            nonlocal changed
            valid, normalized = self._normalize_valid(data)
            if not valid:
                raise GateError("risk_state_abnormal")
            # Validate inside the same atomic update as the wall clear, then
            # mutate only the wall and audit markers so every other stored
            # field stays byte-for-byte semantically intact.
            if not normalized.get("wall"):
                raise _NoChange()
            changed = True
            data["wall"] = False
            data["resumed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            data["resumed_by"] = "human"
            return data

        try:
            self.state.update(mutate, strict=True)
        except _NoChange:
            changed = False
        except StateError:
            raise GateError("risk_state_abnormal") from None
        return {"changed": changed, "risk": self.status()}

    def can_start_round(self, now) -> bool:
        moment = _as_datetime(now)
        valid, data = self._inspect_valid()
        if not valid:
            return False
        return self._blocked_reason(moment, data) is None

    def record_round(self, now) -> None:
        moment = _as_datetime(now)

        def mutate(data: dict) -> dict:
            day = moment.date().isoformat()
            if data.get("day") != day:
                data["day"] = day
                data["rounds_today"] = 0
            data["rounds_today"] = int(data.get("rounds_today", 0)) + 1
            data["last_round_at"] = moment.isoformat()
            return data

        self.state.update(mutate)

    def mark_wall(self, reason: str = "") -> None:
        def mutate(data: dict) -> dict:
            data["wall"] = True
            data["wall_reason"] = reason
            data["risk_hits"] = int(data.get("risk_hits", 0)) + 1
            return data

        self.state.update(mutate)

    def walled(self) -> bool:
        valid, data = self._inspect_valid()
        return (not valid) or bool(data.get("wall"))

    def risk_hits(self) -> int:
        valid, data = self._inspect_valid()
        return int(data.get("risk_hits", 0)) if valid else 0

    def rounds_today(self) -> int:
        valid, data = self._inspect_valid()
        return int(data.get("rounds_today", 0)) if valid else 0


def _as_datetime(now) -> datetime:
    if isinstance(now, datetime):
        return now
    if isinstance(now, str):
        return datetime.fromisoformat(now)
    raise TypeError("now_must_be_a_datetime_or_iso_string")


class RunGuard:
    """Environmental vs repeated failure handling with pause and stop.

    Two different questions, two different counters:

    * ``same_error_streak`` counts an unbroken run of one error code and drives
      the same-error pause. A different code resets it to one, so an alternating
      ``errA``/``errB`` feed is a wobbling service, not one repeating fault.
    * ``consecutive_failures`` counts every consecutive failure whatever its code
      and drives the batch stop at ``retry_limit``.
    """

    def __init__(self, context: WorkspaceContext) -> None:
        self.state = StateStore(context.base_dir / "run" / "run_guard.json")
        self.state.update(_seed_missing(**RUN_DEFAULTS))

    def configure(
        self,
        *,
        pause_threshold: int | None = None,
        retry_limit: int = 5,
        repeat_limit: int | None = None,
    ) -> None:
        threshold = repeat_limit if repeat_limit is not None else (3 if pause_threshold is None else pause_threshold)

        def mutate(data: dict) -> dict:
            data["pause_threshold"] = int(threshold)
            data["repeat_limit"] = int(threshold)
            data["retry_limit"] = int(retry_limit)
            return data

        self.state.update(mutate)

    def on_failure(self, error_kind: str, *, environmental: bool = False) -> dict:
        def mutate(data: dict) -> dict:
            if environmental:
                data["environmental_failures"] = int(data.get("environmental_failures", 0)) + 1
                return data
            kind = str(error_kind)
            legacy = data.setdefault("consecutive", {})
            legacy[kind] = int(legacy.get(kind, 0)) + 1
            data["last_error"] = kind
            if data.get("last_error_code") == kind:
                data["same_error_streak"] = int(data.get("same_error_streak", 0)) + 1
            else:
                data["last_error_code"] = kind
                data["same_error_streak"] = 1
            threshold = int(
                data.get("repeat_limit")
                or data.get("pause_threshold")
                or RUN_DEFAULTS["repeat_limit"]
            )
            if data["same_error_streak"] >= max(1, threshold):
                data["paused"] = True
            total = int(data.get("total_failures", 0)) + 1
            data["total_failures"] = total
            data["consecutive_failures"] = total
            if total >= int(data.get("retry_limit") or RUN_DEFAULTS["retry_limit"]):
                data["stopped"] = True
            return data

        return self.state.update(mutate)

    def on_success(self) -> None:
        def mutate(data: dict) -> dict:
            data["consecutive"] = {}
            data["total_failures"] = 0
            data["consecutive_failures"] = 0
            data["same_error_streak"] = 0
            data["last_error_code"] = None
            data["paused"] = False
            return data

        self.state.update(mutate)

    def is_paused(self) -> bool:
        return bool(self.state.read().get("paused"))

    def is_stopped(self) -> bool:
        return bool(self.state.read().get("stopped"))

    def environmental_failures(self) -> int:
        return int(self.state.read().get("environmental_failures", 0))

    def total_failures(self) -> int:
        """Consecutive (non-environmental) failures since the last success."""
        return int(self.state.read().get("total_failures", 0))

    def consecutive_failures(self) -> int:
        return self.total_failures()

    def same_error_streak(self) -> int:
        return int(self.state.read().get("same_error_streak", 0))
