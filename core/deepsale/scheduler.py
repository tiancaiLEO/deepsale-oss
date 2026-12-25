"""Workspace-scoped in-process scheduler and bounded rejudge heartbeat.

Every schedule lives under ``<workspace>/schedules/schedules.json`` and is
read/written through the workspace-owned atomic state store. The scheduler is
strictly embedded in the engine process: it never registers a Windows
scheduled task, a system-level job entry, a registry entry or any host-level job.

Scheduled runs share the workspace's single active-run mutex with manual runs,
never auto-authorize or push cards, never replay historical batches missed
while the engine was offline, and are auto-paused (without auto-revival) when
the workspace hits a real safety verification wall.
"""

from __future__ import annotations

import inspect
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from . import rejudge as rejudge_module
from . import runs as runs_module
from .env_guard import EnvironmentGuard
from .gates import EgressGate, GateError, RiskGuard
from .state import StateError, owned_state_store
from .store import Store
from .workspace import WorkspaceError

SCHEDULES_FILENAME = "schedules.json"
SCHEDULE_TYPES = ("every_1h", "every_2h", "daily", "once")
ALLOWED_SOURCES = ("bsk", "sample", "tikhub")
PAID_SOURCES = frozenset({"tikhub"})
DEFAULT_SOURCE = "bsk"
DEFAULT_TIMEZONE = "+08:00"
MAX_RULES = 200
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

_SCHEDULE_ID = re.compile(r"^sch-[0-9a-f]{8,32}$")
_PACK_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_DAILY_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_OFFSET = re.compile(r"^([+-])(\d{2}):(\d{2})$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")

RULE_FIELDS = frozenset(
    {
        "id",
        "name",
        "schedule_type",
        "time",
        "run_at",
        "timezone",
        "pack",
        "source",
        "goal",
        "city",
        "options",
        "enabled",
        "last_run_at",
        "last_run_id",
        "last_status",
        "next_run_at",
        "auto_paused_reason",
        "completed",
        "paused_at",
        "created_at",
        "updated_at",
    }
)

WRITE_FIELDS = frozenset(
    {
        "name",
        "schedule_type",
        "type",
        "frequency",
        "cadence",
        "kind",
        "time",
        "daily_time",
        "run_at",
        "timezone",
        "tz",
        "pack",
        "pack_name",
        "pack_version",
        "source",
        "goal",
        "city",
        "options",
        "enabled",
        "actor",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
    }
)

_TRIGGER_LOCKS_GUARD = threading.Lock()
_TRIGGER_LOCKS: dict[str, threading.Lock] = {}


class ScheduleError(RuntimeError):
    code = "schedule_error"

    def __init__(self, reason: str) -> None:
        self.reason = str(reason)
        self.detail = self.reason
        super().__init__(self.reason)


class ScheduleValidationError(ScheduleError):
    code = "invalid_schedule"


class ScheduleNotFound(ScheduleError):
    code = "schedule_not_found"


class ScheduleBlocked(ScheduleError):
    code = "schedule_blocked"


class ScheduleStateError(ScheduleError):
    code = "schedules_state_abnormal"


def _trigger_lock(path) -> threading.Lock:
    key = str(path)
    with _TRIGGER_LOCKS_GUARD:
        lock = _TRIGGER_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _TRIGGER_LOCKS[key] = lock
        return lock


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone(timedelta(hours=8)))
    return value


def _as_now(clock=None, now=None) -> datetime:
    if isinstance(now, datetime):
        return _aware(now)
    if now is not None:
        return _aware(datetime.fromtimestamp(float(now), tz=timezone.utc))
    current = clock() if callable(clock) else datetime.now().astimezone()
    if isinstance(current, (int, float)) and not isinstance(current, bool):
        return datetime.fromtimestamp(float(current), tz=timezone.utc)
    if isinstance(current, datetime):
        return _aware(current)
    return datetime.now().astimezone()


def parse_timezone(value) -> tuple[timezone, str]:
    if value is None or value == "":
        return timezone(timedelta(hours=8)), DEFAULT_TIMEZONE
    if not isinstance(value, str):
        raise ScheduleValidationError("invalid_timezone")
    text = value.strip()
    if not text:
        return timezone(timedelta(hours=8)), DEFAULT_TIMEZONE
    if text.upper() in ("Z", "UTC"):
        return timezone.utc, "+00:00"
    match = _OFFSET.match(text)
    if not match:
        raise ScheduleValidationError("invalid_timezone")
    sign, hours_text, minutes_text = match.groups()
    hours = int(hours_text)
    minutes = int(minutes_text)
    if minutes >= 60 or hours > 14 or (hours == 14 and minutes != 0):
        raise ScheduleValidationError("invalid_timezone")
    if hours == 0 and minutes == 0:
        return timezone.utc, "+00:00"
    delta = timedelta(hours=hours, minutes=minutes)
    if sign == "-":
        delta = -delta
    canonical = "%s%02d:%02d" % (sign, hours, minutes)
    return timezone(delta), canonical


def _parse_iso(value, tz: timezone) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ScheduleValidationError("invalid_run_at")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ScheduleValidationError("invalid_run_at") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed


def _optional_text(value, name: str, *, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ScheduleValidationError("invalid_%s" % name)
    text = value.strip()
    if not text:
        return None
    if len(text) > limit or any(ord(ch) < 32 for ch in text):
        raise ScheduleValidationError("invalid_%s" % name)
    return text


def _pack_binding(payload: dict) -> dict:
    raw = payload.get("pack")
    name = None
    version = payload.get("pack_version")
    if isinstance(raw, str) and raw.strip():
        if "@" in raw:
            name, _, parsed_version = raw.strip().partition("@")
            name = name.strip()
            if parsed_version.strip():
                version = parsed_version.strip()
        else:
            name = raw.strip()
    elif isinstance(raw, dict):
        extra = set(raw) - {"name", "version"}
        if extra:
            raise ScheduleValidationError("invalid_pack")
        name = raw.get("name")
        if raw.get("version") is not None:
            version = raw.get("version")
    elif raw is not None:
        raise ScheduleValidationError("invalid_pack")
    if name is None and isinstance(payload.get("pack_name"), str):
        name = payload.get("pack_name")
    if not isinstance(name, str) or not _PACK_SEGMENT.match(name.strip()):
        raise ScheduleValidationError("invalid_pack_name")
    if not isinstance(version, str) or not _PACK_SEGMENT.match(version.strip()):
        raise ScheduleValidationError("invalid_pack_version")
    return {"name": name.strip(), "version": version.strip()}


def _paid_source_allowed(context, source: str) -> tuple[bool, str | None]:
    if source not in PAID_SOURCES:
        return True, None
    try:
        gate = EgressGate(context)
        if not gate.is_open():
            return False, "paid_source_not_enabled"
        snapshot = gate.budget.snapshot()
        if snapshot.get("abnormal") or int(snapshot.get("available", 0)) <= 0:
            return False, "paid_source_budget_required"
    except Exception:
        return False, "paid_source_not_enabled"
    return True, None


def _risk_status(context, now: datetime) -> dict:
    try:
        return RiskGuard(context).status(now)
    except Exception:
        return {
            "walled": True,
            "wall_reason": "state_abnormal",
            "blocked_reason": "state_abnormal",
            "abnormal": True,
            "can_start_round": False,
        }


def true_wall_reason(risk: dict) -> str | None:
    if not isinstance(risk, dict) or not risk.get("walled"):
        return None
    reason = str(risk.get("wall_reason") or "risk_wall")
    if reason.startswith("environment_error:") or reason in ("state_abnormal",):
        return None
    code = reason.split(":", 1)[1] if reason.startswith("human_required:") else reason
    if code in TRUE_WALL_CODES or reason in TRUE_WALL_CODES:
        return reason
    if reason.startswith("risk_wall"):
        return reason
    return None


def _schedule_state(store) -> dict:
    try:
        probe = store.inspect()
    except (StateError, WorkspaceError, OSError):
        raise ScheduleStateError("schedules_state_abnormal") from None
    if not probe["exists"]:
        return {"version": 1, "rules": []}
    if not probe["valid"]:
        raise ScheduleStateError("schedules_state_abnormal")
    data = probe["data"]
    if not isinstance(data, dict):
        raise ScheduleStateError("schedules_state_abnormal")
    rules = data.get("rules")
    if not isinstance(rules, list):
        raise ScheduleStateError("schedules_state_abnormal")
    version = data.get("version", 1)
    if version != 1:
        raise ScheduleStateError("schedules_state_abnormal")
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("id"), str):
            raise ScheduleStateError("schedules_state_abnormal")
    return {"version": 1, "rules": [dict(rule) for rule in rules]}


def _next_run_at(rule: dict, after: datetime) -> str | None:
    tz_value, _ = parse_timezone(rule.get("timezone"))
    local_after = after.astimezone(tz_value)
    kind = rule.get("schedule_type")
    if kind == "every_1h":
        return (local_after + timedelta(hours=1)).isoformat(timespec="seconds")
    if kind == "every_2h":
        return (local_after + timedelta(hours=2)).isoformat(timespec="seconds")
    if kind == "daily":
        match = _DAILY_TIME.match(str(rule.get("time") or ""))
        if not match:
            raise ScheduleValidationError("invalid_daily_time")
        hour, minute = int(match.group(1)), int(match.group(2))
        candidate = local_after.replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        if candidate <= local_after:
            candidate = candidate + timedelta(days=1)
        return candidate.isoformat(timespec="seconds")
    if kind == "once":
        run_at = _parse_iso(rule.get("run_at"), tz_value)
        return run_at.astimezone(tz_value).isoformat(timespec="seconds")
    raise ScheduleValidationError("invalid_schedule_type")


def _due_at(rule: dict, now: datetime) -> bool:
    value = rule.get("next_run_at")
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        tz_value, _ = parse_timezone(rule.get("timezone"))
        parsed = _parse_iso(value, tz_value)
    except ScheduleValidationError:
        return False
    return parsed <= now


def _canonical_patch(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ScheduleValidationError("payload_must_be_an_object")
    unknown = sorted(set(payload) - WRITE_FIELDS)
    if unknown:
        raise ScheduleValidationError("field_not_allowed:%s" % ",".join(unknown[:6]))
    patch: dict = {}
    for alias, canonical in (
        ("type", "schedule_type"),
        ("frequency", "schedule_type"),
        ("cadence", "schedule_type"),
        ("kind", "schedule_type"),
        ("daily_time", "time"),
        ("tz", "timezone"),
    ):
        if alias in payload:
            if canonical in patch:
                raise ScheduleValidationError("duplicate_%s" % canonical)
            patch[canonical] = payload[alias]
    for key in (
        "name",
        "schedule_type",
        "time",
        "run_at",
        "timezone",
        "pack",
        "pack_name",
        "pack_version",
        "source",
        "goal",
        "city",
        "options",
        "enabled",
    ):
        if key in payload and key not in patch:
            patch[key] = payload[key]
    if any(key in payload for key in ("pack", "pack_name", "pack_version")):
        patch["pack"] = _pack_binding(payload)
    return patch


def _validate_rule(rule: dict, context, now: datetime, *, check_paid: bool = True) -> dict:
    kind = rule.get("schedule_type")
    if not isinstance(kind, str) or kind not in SCHEDULE_TYPES:
        raise ScheduleValidationError("invalid_schedule_type")
    tz_value, tz_text = parse_timezone(rule.get("timezone"))
    time_value = rule.get("time")
    run_at_value = rule.get("run_at")
    if kind == "daily":
        if not isinstance(time_value, str) or not _DAILY_TIME.match(time_value.strip()):
            raise ScheduleValidationError("invalid_daily_time")
        time_value = time_value.strip()
        run_at_value = None
    elif kind == "once":
        parsed_run_at = _parse_iso(run_at_value, tz_value)
        run_at_value = parsed_run_at.isoformat(timespec="seconds")
        time_value = None
    else:
        if time_value not in (None, "") or run_at_value not in (None, ""):
            raise ScheduleValidationError("schedule_fields_not_applicable")
        time_value = None
        run_at_value = None
    pack = rule.get("pack")
    if not isinstance(pack, dict):
        raise ScheduleValidationError("invalid_pack")
    pack_name = pack.get("name")
    pack_version = pack.get("version")
    if not isinstance(pack_name, str) or not _PACK_SEGMENT.match(pack_name.strip()):
        raise ScheduleValidationError("invalid_pack_name")
    if not isinstance(pack_version, str) or not _PACK_SEGMENT.match(pack_version.strip()):
        raise ScheduleValidationError("invalid_pack_version")
    source = rule.get("source", DEFAULT_SOURCE)
    if not isinstance(source, str) or source not in ALLOWED_SOURCES:
        raise ScheduleValidationError("invalid_source")
    if check_paid:
        allowed, reason = _paid_source_allowed(context, source)
        if not allowed:
            raise ScheduleBlocked(reason or "paid_source_not_enabled")
    goal = _optional_text(rule.get("goal"), "goal", limit=500)
    city = _optional_text(rule.get("city"), "city", limit=64)
    name = _optional_text(rule.get("name"), "name", limit=120)
    enabled = rule.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ScheduleValidationError("invalid_enabled")
    raw_options = rule.get("options")
    if raw_options is None:
        raw_options = {}
    if not isinstance(raw_options, dict):
        raise ScheduleValidationError("invalid_options")
    from . import source_runs

    try:
        options = source_runs.parse_options(raw_options, source)
    except source_runs.OptionsError as error:
        raise ScheduleValidationError("invalid_options:%s" % error) from None
    if enabled:
        risk = _risk_status(context, now)
        if risk.get("walled") or risk.get("abnormal"):
            raise ScheduleBlocked("risk_walled")
    return {
        "name": name or ("%s %s" % (pack_name.strip(), kind)),
        "schedule_type": kind,
        "type": kind,
        "time": time_value,
        "run_at": run_at_value,
        "timezone": tz_text,
        "pack": {"name": pack_name.strip(), "version": pack_version.strip()},
        "source": source,
        "goal": goal,
        "city": city,
        "options": options,
        "enabled": enabled,
    }


def pause_for_risk_wall(context, *, reason: str | None = None, now=None) -> int:
    """Auto-pause every enabled rule on a real safety wall; never auto-revive."""
    store = owned_state_store(
        context, context.base_dir / "schedules" / SCHEDULES_FILENAME
    )
    try:
        probe = store.inspect()
    except (StateError, WorkspaceError, OSError):
        return 0
    if not probe["exists"]:
        return 0
    state = _schedule_state(store)
    if not any(rule.get("enabled") is True for rule in state["rules"]):
        return 0
    stamp = _aware(now if isinstance(now, datetime) else datetime.now().astimezone())
    paused = {"count": 0}

    def mutate(data: dict) -> dict:
        if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
            raise ScheduleStateError("schedules_state_abnormal")
        for rule in data["rules"]:
            if not isinstance(rule, dict):
                raise ScheduleStateError("schedules_state_abnormal")
            if rule.get("enabled") is True:
                rule["enabled"] = False
                rule["auto_paused_reason"] = "risk_wall"
                rule["paused_at"] = stamp.isoformat(timespec="seconds")
                rule["updated_at"] = stamp.isoformat(timespec="seconds")
                if reason:
                    rule["paused_detail"] = str(reason)[:120]
                paused["count"] += 1
        return data

    try:
        store.update(mutate, strict=True)
    except (StateError, WorkspaceError, OSError):
        return 0
    return paused["count"]


def _invoke_hook(fn, *args, **kwargs):
    """Call an injected hook with as many positional/keyword args as it accepts."""
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    params = list(signature.parameters.values())
    positional = []
    keywords = {}
    has_var_positional = any(
        param.kind == inspect.Parameter.VAR_POSITIONAL for param in params
    )
    has_var_keyword = any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in params
    )
    for index, value in enumerate(args):
        if index < len(params) and params[index].kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            positional.append(value)
        elif has_var_positional:
            positional.append(value)
    for name, value in kwargs.items():
        if name in signature.parameters and signature.parameters[name].kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            keywords[name] = value
        elif has_var_keyword:
            keywords[name] = value
    return fn(*positional, **keywords)


class WorkspaceScheduler:
    """Embedded workspace scheduler with injectable clock and runners."""

    def __init__(
        self,
        context,
        *,
        clock=None,
        runner=None,
        rejudge_runner=None,
        poll_interval: float = 0.2,
        rejudge_interval_s: float = 60.0,
        max_rejudge_per_tick: int = rejudge_module.DEFAULT_MAX_REJUDGE_PER_TICK,
        active_run_check=None,
        stop_run=None,
        recover: bool = True,
        auto_start: bool = False,
    ) -> None:
        self.context = context
        self._store = owned_state_store(
            context, context.base_dir / "schedules" / SCHEDULES_FILENAME
        )
        self._clock = clock
        self._runner = runner
        self._rejudge_runner = rejudge_runner
        try:
            self.poll_interval = max(0.01, float(poll_interval))
        except (TypeError, ValueError):
            self.poll_interval = 0.2
        try:
            self.rejudge_interval_s = max(0.0, float(rejudge_interval_s))
        except (TypeError, ValueError):
            self.rejudge_interval_s = 60.0
        self.max_rejudge_per_tick = max(0, int(max_rejudge_per_tick))
        self._active_run_check = active_run_check
        self._stop_run = stop_run
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._trigger_lock = _trigger_lock(self._store.path)
        self._active_run_id: str | None = None
        self._active_rule_id: str | None = None
        self._next_rejudge_at: datetime | None = None
        self.last_rejudge_result: dict | None = None
        self.last_error: str | None = None
        if recover:
            self.recover_on_start()
        if auto_start:
            self.start()

    # -- clock / persistence -------------------------------------------------

    def _now(self, now=None) -> datetime:
        return _as_now(self._clock, now)

    def _load_state(self) -> dict:
        return _schedule_state(self._store)

    def _mutate(self, mutate) -> dict:
        def apply(data: dict) -> dict:
            if not isinstance(data, dict):
                raise ScheduleStateError("schedules_state_abnormal")
            if not data:
                data = {"version": 1, "rules": []}
            if data.get("version", 1) != 1 or not isinstance(data.get("rules"), list):
                raise ScheduleStateError("schedules_state_abnormal")
            data.setdefault("version", 1)
            return mutate(data)

        try:
            return self._store.update(apply, strict=True)
        except ScheduleError:
            raise
        except (StateError, WorkspaceError, OSError):
            raise ScheduleStateError("schedules_state_abnormal") from None

    # -- lifecycle -----------------------------------------------------------

    def recover_on_start(self, now=None) -> dict:
        """Recover enabled rules without replaying batches missed offline."""
        try:
            probe = self._store.inspect()
        except (StateError, WorkspaceError, OSError):
            raise ScheduleStateError("schedules_state_abnormal") from None
        if not probe["exists"]:
            return {"rescheduled": 0, "missed_once": 0, "paused": 0}
        stamp = self._now(now)
        stats = {"rescheduled": 0, "missed_once": 0, "paused": 0}
        changed = {"value": False}
        wall = true_wall_reason(_risk_status(self.context, stamp))

        def mutate(data: dict) -> dict:
            rules = data.get("rules")
            if not isinstance(rules, list):
                raise ScheduleStateError("schedules_state_abnormal")
            for rule in rules:
                if not isinstance(rule, dict):
                    raise ScheduleStateError("schedules_state_abnormal")
                if rule.get("auto_paused_reason") == "risk_wall" and rule.get("enabled"):
                    rule["enabled"] = False
                    changed["value"] = True
                if rule.get("enabled") is not True:
                    continue
                if wall:
                    rule["enabled"] = False
                    rule["auto_paused_reason"] = "risk_wall"
                    rule["paused_at"] = stamp.isoformat(timespec="seconds")
                    rule["updated_at"] = stamp.isoformat(timespec="seconds")
                    stats["paused"] += 1
                    changed["value"] = True
                    continue
                if not _due_at(rule, stamp):
                    continue
                kind = rule.get("schedule_type")
                if kind == "once":
                    rule["enabled"] = False
                    rule["completed"] = False
                    rule["last_status"] = "missed_while_offline"
                    rule["next_run_at"] = None
                    rule["updated_at"] = stamp.isoformat(timespec="seconds")
                    stats["missed_once"] += 1
                    changed["value"] = True
                    continue
                rule["next_run_at"] = _next_run_at(rule, stamp)
                rule["updated_at"] = stamp.isoformat(timespec="seconds")
                stats["rescheduled"] += 1
                changed["value"] = True
            return data

        if changed["value"] or any(
            _due_at(rule, stamp) or wall
            for rule in _schedule_state(self._store)["rules"]
            if rule.get("enabled") is True
        ):
            self._mutate(mutate)
        return stats

    def start(self) -> "WorkspaceScheduler":
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="deepsale-scheduler-%s" % self.context.client,
            daemon=True,
        )
        self._thread.start()
        return self

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
                self.last_error = None
            except Exception as error:  # keep the loop alive, fail closed per tick
                self.last_error = "%s: %s" % (type(error).__name__, str(error)[:160])
            self._stop_event.wait(self.poll_interval)

    def stop(self, *, timeout: float = 5.0) -> dict:
        self._stop_event.set()
        active_run = self._active_run_id
        if callable(self._stop_run):
            try:
                self._stop_run(active_run)
            except Exception:
                pass
        thread = self._thread
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(max(0.0, float(timeout)))
        self._thread = None
        return {
            "stopped": True,
            "running": False,
            "active_run_id": active_run,
        }

    def status(self) -> dict:
        return {
            "running": bool(self._thread is not None and self._thread.is_alive()),
            "stopping": bool(self._stop_event.is_set()),
            "poll_interval_s": self.poll_interval,
            "rejudge_interval_s": self.rejudge_interval_s,
            "max_rejudge_per_tick": self.max_rejudge_per_tick,
            "last_rejudge": dict(self.last_rejudge_result or {})
            if self.last_rejudge_result
            else None,
            "last_error": self.last_error,
        }

    # -- CRUD ----------------------------------------------------------------

    def list_rules(self) -> list[dict]:
        return [
            dict(rule) for rule in self._load_state()["rules"] if isinstance(rule, dict)
        ]

    def get_rule(self, rule_id: str) -> dict:
        if not isinstance(rule_id, str) or not _SCHEDULE_ID.match(rule_id):
            raise ScheduleNotFound("schedule_not_found")
        for rule in self._load_state()["rules"]:
            if rule.get("id") == rule_id:
                return dict(rule)
        raise ScheduleNotFound("schedule_not_found")

    def create_rule(self, payload: dict, *, now=None) -> dict:
        stamp = self._now(now)
        patch = _canonical_patch(payload)
        fields = _validate_rule(
            {
                "schedule_type": patch.get("schedule_type"),
                "time": patch.get("time"),
                "run_at": patch.get("run_at"),
                "timezone": patch.get("timezone", DEFAULT_TIMEZONE),
                "pack": patch.get("pack"),
                "source": patch.get("source", DEFAULT_SOURCE),
                "goal": patch.get("goal"),
                "city": patch.get("city"),
                "options": patch.get("options"),
                "enabled": patch.get("enabled", True),
                "name": patch.get("name"),
            },
            self.context,
            stamp,
        )
        if fields["schedule_type"] == "once":
            tz_value, _ = parse_timezone(fields["timezone"])
            if _parse_iso(fields["run_at"], tz_value) <= stamp:
                raise ScheduleValidationError("run_at_in_past")
        fields["id"] = "sch-%s" % secrets.token_hex(6)
        fields.update(
            {
                "last_run_at": None,
                "last_run_id": None,
                "last_status": None,
                "next_run_at": _next_run_at(fields, stamp),
                "auto_paused_reason": None,
                "completed": False,
                "paused_at": None,
                "created_at": stamp.isoformat(timespec="seconds"),
                "updated_at": stamp.isoformat(timespec="seconds"),
            }
        )
        created = {"rule": None}

        def mutate(data: dict) -> dict:
            rules = data.setdefault("rules", [])
            if len(rules) >= MAX_RULES:
                raise ScheduleValidationError("schedule_limit_reached")
            rule = dict(fields)
            rule["id"] = "sch-%s" % secrets.token_hex(6)
            while any(item.get("id") == rule["id"] for item in rules):
                rule["id"] = "sch-%s" % secrets.token_hex(6)
            rules.append(rule)
            created["rule"] = dict(rule)
            return data

        self._mutate(mutate)
        return created["rule"]

    def update_rule(self, rule_id: str, payload: dict, *, now=None) -> dict:
        stamp = self._now(now)
        if not isinstance(rule_id, str) or not _SCHEDULE_ID.match(rule_id):
            raise ScheduleNotFound("schedule_not_found")
        patch = _canonical_patch(payload)
        updated = {"rule": None}

        def mutate(data: dict) -> dict:
            rules = data.setdefault("rules", [])
            target = next(
                (item for item in rules if item.get("id") == rule_id), None
            )
            if target is None:
                raise ScheduleNotFound("schedule_not_found")
            merged = dict(target)
            for key, value in patch.items():
                if key == "pack":
                    merged["pack"] = value
                elif key in (
                    "schedule_type",
                    "type",
                    "time",
                    "run_at",
                    "timezone",
                    "source",
                    "goal",
                    "city",
                    "options",
                    "enabled",
                    "name",
                ):
                    merged[key] = value
            # Switching cadence clears fields that no longer apply.
            if "schedule_type" in patch:
                new_kind = patch.get("schedule_type")
                if new_kind != "daily" and "time" not in patch:
                    merged["time"] = None
                if new_kind != "once" and "run_at" not in patch:
                    merged["run_at"] = None
            was_enabled = target.get("enabled") is True
            fields = _validate_rule(merged, self.context, stamp)
            if fields["enabled"] and not was_enabled:
                fields["auto_paused_reason"] = None
                fields["paused_at"] = None
                target.pop("paused_detail", None)
            elif "auto_paused_reason" not in patch:
                fields["auto_paused_reason"] = target.get("auto_paused_reason")
                fields["paused_at"] = target.get("paused_at")
            if fields["schedule_type"] == "once" and fields["enabled"]:
                tz_value, _ = parse_timezone(fields["timezone"])
                if _parse_iso(fields["run_at"], tz_value) <= stamp:
                    if "run_at" in patch and target.get("run_at") != fields["run_at"]:
                        raise ScheduleValidationError("run_at_in_past")
                    if not was_enabled:
                        fields["enabled"] = False
                        fields["last_status"] = "missed_while_offline"
                        fields["next_run_at"] = None
            timing_changed = any(
                patch.get(key) is not None
                and merged.get(key) != target.get(key)
                for key in ("schedule_type", "time", "run_at", "timezone")
            )
            if fields["enabled"] and (timing_changed or not was_enabled):
                if fields["schedule_type"] == "once":
                    tz_value, _ = parse_timezone(fields["timezone"])
                    next_at = _parse_iso(fields["run_at"], tz_value).astimezone(
                        tz_value
                    ).isoformat(timespec="seconds")
                else:
                    next_at = _next_run_at(fields, stamp)
                fields["next_run_at"] = next_at
            else:
                fields["next_run_at"] = target.get("next_run_at")
            for key in (
                "name",
                "schedule_type",
                "type",
                "time",
                "run_at",
                "timezone",
                "pack",
                "source",
                "goal",
                "city",
                "options",
                "enabled",
                "auto_paused_reason",
                "paused_at",
                "next_run_at",
                "last_status",
                "completed",
            ):
                if key in fields:
                    target[key] = fields[key]
            if fields.get("last_status") == "missed_while_offline":
                target["last_status"] = "missed_while_offline"
                target["completed"] = False
            if patch.get("enabled") is False and fields["enabled"] is False:
                if target.get("auto_paused_reason") != "risk_wall":
                    target["auto_paused_reason"] = None
            target["id"] = rule_id
            target["updated_at"] = stamp.isoformat(timespec="seconds")
            updated["rule"] = dict(target)
            return data

        self._mutate(mutate)
        return updated["rule"]

    def delete_rule(self, rule_id: str) -> dict:
        if not isinstance(rule_id, str) or not _SCHEDULE_ID.match(rule_id):
            raise ScheduleNotFound("schedule_not_found")
        removed = {"rule": None}

        def mutate(data: dict) -> dict:
            rules = data.setdefault("rules", [])
            for index, item in enumerate(rules):
                if isinstance(item, dict) and item.get("id") == rule_id:
                    removed["rule"] = rules.pop(index)
                    return data
            raise ScheduleNotFound("schedule_not_found")

        self._mutate(mutate)
        return removed["rule"]

    # -- execution -----------------------------------------------------------

    def _active_run_id_now(self) -> str | None:
        if self._active_run_id:
            return self._active_run_id
        if callable(self._active_run_check):
            try:
                found = self._active_run_check()
            except Exception:
                found = None
            if found:
                return str(found)
        if not self.context.db_path.exists():
            return None
        try:
            store = Store.open(self.context)
            try:
                return runs_module.active_run_id(store, self.context.workspace)
            finally:
                store.close()
        except Exception:
            return None

    def _plateau_block(self, rule: dict, now: datetime) -> str | None:
        risk = _risk_status(self.context, now)
        wall = true_wall_reason(risk)
        if wall:
            pause_for_risk_wall(self.context, reason=wall, now=now)
            return "skipped_risk_wall"
        if risk.get("walled") or risk.get("abnormal"):
            return "skipped_risk_wall"
        blocked = risk.get("blocked_reason")
        if blocked in ("cooldown", "daily_limit"):
            return "skipped_cooldown"
        if not risk.get("can_start_round", False) and blocked:
            return "skipped_risk_wall"
        try:
            if EnvironmentGuard(self.context).in_cooldown():
                return "skipped_cooldown"
        except GateError:
            return "skipped_risk_wall"
        from . import drivers as drivers_module

        if drivers_module.real_wall_cooldown_remaining(
            str(rule.get("source", "")), self.context, now=now
        ) > 0:
            return "skipped_cooldown"
        allowed, reason = _paid_source_allowed(self.context, rule.get("source", ""))
        if not allowed:
            return "skipped_paid_source_closed"
        return None

    def _set_rule_status(
        self,
        rule_id: str,
        *,
        status: str,
        now: datetime,
        run_id: str | None = None,
        attempted: bool = False,
        advance: bool = False,
        paused_reason: str | None = None,
    ) -> dict | None:
        result = {"rule": None}

        def mutate(data: dict) -> dict:
            rules = data.setdefault("rules", [])
            target = next(
                (item for item in rules if item.get("id") == rule_id), None
            )
            if target is None:
                return data
            stamp_iso = now.isoformat(timespec="seconds")
            target["last_status"] = status
            target["updated_at"] = stamp_iso
            if attempted:
                target["last_run_at"] = stamp_iso
                if run_id:
                    target["last_run_id"] = run_id
            if paused_reason:
                for item in rules:
                    if item.get("enabled") is True:
                        item["enabled"] = False
                        item["auto_paused_reason"] = "risk_wall"
                        item["paused_at"] = stamp_iso
                        item["updated_at"] = stamp_iso
            if target.get("schedule_type") == "once":
                if attempted:
                    target["enabled"] = False
                    target["completed"] = True
                    target["next_run_at"] = None
                elif status == "skipped_busy" and advance:
                    target["next_run_at"] = (
                        now + timedelta(seconds=60)
                    ).isoformat(timespec="seconds")
            elif advance or (attempted and _due_at(target, now)):
                target["next_run_at"] = _next_run_at(target, now)
            result["rule"] = dict(target)
            return data

        self._mutate(mutate)
        return result["rule"]

    def _execute_rule(
        self, rule: dict, now: datetime, *, trigger: bool
    ) -> dict:
        rule_id = rule["id"]
        if self._stop_event.is_set():
            return {
                "rule_id": rule_id,
                "status": "stopped",
                "triggered": False,
                "run_id": None,
            }
        block = self._plateau_block(rule, now)
        if block:
            status = block
            updated = self._set_rule_status(
                rule_id,
                status=status,
                now=now,
                attempted=False,
                advance=(not trigger),
            )
            return {
                "rule_id": rule_id,
                "status": status,
                "triggered": False,
                "run_id": None,
                "rule": updated,
            }
        if self._trigger_lock.acquire(blocking=False) is False:
            updated = self._set_rule_status(
                rule_id,
                status="skipped_busy",
                now=now,
                attempted=False,
                advance=(not trigger),
            )
            return {
                "rule_id": rule_id,
                "status": "skipped_busy",
                "triggered": False,
                "run_id": None,
                "rule": updated,
            }
        try:
            active = self._active_run_id_now()
            if active is not None:
                updated = self._set_rule_status(
                    rule_id,
                    status="skipped_busy",
                    now=now,
                    attempted=False,
                    advance=(not trigger),
                )
                return {
                    "rule_id": rule_id,
                    "status": "skipped_busy",
                    "triggered": False,
                    "run_id": None,
                    "existing_run_id": active,
                    "rule": updated,
                }
            self._active_rule_id = rule_id
            status = "completed"
            run_id = None
            detail: dict = {}
            try:
                if callable(self._runner):
                    outcome = _invoke_hook(
                        self._runner, dict(rule), self._stop_event
                    )
                else:
                    outcome = {"status": "skipped_no_runner"}
                if isinstance(outcome, dict):
                    detail = dict(outcome)
                    status = str(outcome.get("status") or "completed")
                    run_id = outcome.get("run_id")
                elif isinstance(outcome, str) and outcome:
                    status = outcome
                else:
                    status = "completed"
            except Exception as error:
                status = "failed"
                detail = {
                    "status": "failed",
                    "error": "%s: %s" % (type(error).__name__, str(error)[:200]),
                }
            if self._stop_event.is_set() and status == "completed":
                status = "stopped"
            wall = true_wall_reason(_risk_status(self.context, now))
            attempted = status not in (
                "skipped_busy",
                "skipped_risk_wall",
                "skipped_cooldown",
            ) and not status.startswith("skipped_paid_source_closed")
            updated = self._set_rule_status(
                rule_id,
                status=status,
                now=now,
                run_id=run_id if isinstance(run_id, str) else None,
                attempted=attempted,
                advance=(not trigger),
                paused_reason=wall,
            )
            return {
                "rule_id": rule_id,
                "status": status,
                "triggered": attempted,
                "run_id": run_id,
                "rule": updated,
                "detail": detail,
            }
        finally:
            self._active_rule_id = None
            self._active_run_id = None
            try:
                self._trigger_lock.release()
            except RuntimeError:
                pass

    def trigger_rule(self, rule_id: str, *, now=None) -> dict:
        stamp = self._now(now)
        rule = self.get_rule(rule_id)
        if (
            rule.get("enabled") is not True
            and rule.get("auto_paused_reason") == "risk_wall"
        ):
            raise ScheduleBlocked("risk_wall")
        return self._execute_rule(rule, stamp, trigger=True)

    def tick(self, now=None) -> dict:
        stamp = self._now(now)
        summary: dict = {
            "now": stamp.isoformat(timespec="seconds"),
            "processed": [],
            "rejudge": None,
            "paused": 0,
        }
        if self._stop_event.is_set():
            summary["stopped"] = True
            return summary
        wall = true_wall_reason(_risk_status(self.context, stamp))
        if wall:
            summary["paused"] = pause_for_risk_wall(
                self.context, reason=wall, now=stamp
            )
            rules = self.list_rules()
        else:
            rules = self.list_rules()
        due = [
            rule
            for rule in rules
            if rule.get("enabled") is True and _due_at(rule, stamp)
        ]
        due.sort(key=lambda item: (str(item.get("next_run_at") or ""), item.get("id") or ""))
        for rule in due:
            if self._stop_event.is_set():
                break
            fresh = next(
                (
                    item
                    for item in self.list_rules()
                    if item.get("id") == rule.get("id")
                ),
                None,
            )
            if fresh is None or fresh.get("enabled") is not True:
                continue
            if not _due_at(fresh, stamp):
                continue
            outcome = self._execute_rule(fresh, stamp, trigger=False)
            summary["processed"].append(
                {
                    "rule_id": outcome.get("rule_id"),
                    "status": outcome.get("status"),
                    "run_id": outcome.get("run_id"),
                    "triggered": outcome.get("triggered"),
                }
            )
            if true_wall_reason(_risk_status(self.context, stamp)):
                summary["paused"] += pause_for_risk_wall(
                    self.context, reason=wall or "risk_wall", now=stamp
                )
                break
        summary["rejudge"] = self._rejudge_tick(stamp)
        return summary

    def _rejudge_tick(self, now: datetime) -> dict:
        if self._next_rejudge_at is not None and now < self._next_rejudge_at:
            return self.last_rejudge_result or {
                "status": "not_due",
                "processed": 0,
                "model_calls": 0,
            }
        self._next_rejudge_at = now + timedelta(seconds=self.rejudge_interval_s)
        if self._stop_event.is_set():
            return {"status": "stopped", "processed": 0, "model_calls": 0}
        risk = _risk_status(self.context, now)
        if risk.get("walled") or risk.get("abnormal"):
            result = {
                "status": "skipped_risk_wall",
                "processed": 0,
                "model_calls": 0,
                "remaining": None,
            }
            self.last_rejudge_result = result
            return result
        if not callable(self._rejudge_runner):
            result = {
                "status": "not_configured",
                "processed": 0,
                "model_calls": 0,
                "remaining": None,
            }
            self.last_rejudge_result = result
            return result
        try:
            result = _invoke_hook(
                self._rejudge_runner,
                now,
                self.max_rejudge_per_tick,
                self._stop_event,
            )
        except Exception as error:
            result = {
                "status": "failed",
                "processed": 0,
                "model_calls": 0,
                "error": "%s: %s" % (type(error).__name__, str(error)[:200]),
            }
        if not isinstance(result, dict):
            result = {"status": "completed", "processed": 0, "model_calls": 0}
        result = dict(result)
        result.setdefault("processed", 0)
        result.setdefault("model_calls", 0)
        self.last_rejudge_result = result
        return result


__all__ = [
    "DEFAULT_SOURCE",
    "DEFAULT_TIMEZONE",
    "PAID_SOURCES",
    "SCHEDULES_FILENAME",
    "SCHEDULE_TYPES",
    "ScheduleBlocked",
    "ScheduleError",
    "ScheduleNotFound",
    "ScheduleStateError",
    "ScheduleValidationError",
    "WorkspaceScheduler",
    "parse_timezone",
    "pause_for_risk_wall",
    "true_wall_reason",
]
