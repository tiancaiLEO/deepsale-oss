"""Read-only source drivers: synthetic plus the two real source lines.

Platform-specific modules live only in this package. This facade discovers the
platform driver modules by their declared ``SOURCE_ID`` and exposes status,
readiness, build, liveness and reconciliation operations without embedding a
platform name or platform field literal. The rest of the core stays neutral.
"""

from __future__ import annotations

import importlib
import pkgutil

from .base import FetchDriver, SourceItem, StaticDriver

REAL_SOURCES = ("bsk", "tikhub")
_MODULES: dict[str, object] = {}


class DriverBuildError(RuntimeError):
    code = "driver_build_error"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class TrialSettingError(RuntimeError):
    code = "trial_setting_error"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _registry() -> dict:
    if not _MODULES:
        for info in pkgutil.iter_modules(__path__):
            if info.name == "base":
                continue
            module = importlib.import_module("." + info.name, __package__)
            source = getattr(module, "SOURCE_ID", None)
            if isinstance(source, str) and source:
                _MODULES[source] = module
    return _MODULES


def _module(source: str):
    module = _registry().get(source)
    if module is None:
        raise DriverBuildError("unknown_source")
    return module


def source_platform(source: str) -> str:
    return _module(source).platform_name()


def source_status(source: str, context) -> dict:
    return _module(source).status(context)


def source_ready(source: str, context) -> tuple[bool, str | None]:
    try:
        status = source_status(source, context)
    except DriverBuildError as error:
        return False, error.reason
    if status.get("available"):
        return True, None
    return False, str(status.get("reason") or status.get("status") or "source_not_ready")


def read_trial_setting(source: str, context):
    """Read a source's optional explicit workspace trial cap generically."""
    module = _module(source)
    reader = getattr(module, "read_trial_setting", None)
    if not callable(reader):
        return None
    try:
        return reader(context)
    except Exception as error:
        reason = getattr(error, "reason", None)
        if isinstance(reason, str) and reason:
            raise TrialSettingError(reason) from None
        raise


def small_trial_defaults(source: str) -> dict:
    """Expose one source's explicit small-trial preset without naming it here."""
    module = _module(source)
    reader = getattr(module, "small_trial_defaults", None)
    value = reader() if callable(reader) else getattr(module, "SMALL_TRIAL_DEFAULTS", None)
    if not isinstance(value, dict):
        raise DriverBuildError("small_trial_unsupported")
    return dict(value)


def safe_source_error_reason(source: str, reason) -> str:
    """Return one source's whitelisted public error reason token."""
    module = _module(source)
    sanitizer = getattr(module, "safe_error_reason", None)
    if not callable(sanitizer):
        return "error"
    value = sanitizer(reason)
    return value if isinstance(value, str) and value else "error"


def source_unit_cost_cents(source: str, context) -> int:
    """Read one source's current effective per-request cost for quoting."""
    module = _module(source)
    reader = getattr(module, "current_unit_cost_cents", None)
    if not callable(reader):
        raise DriverBuildError("unit_cost_unsupported")
    try:
        value = reader(context)
    except Exception as error:
        config_error = getattr(module, "CONFIG_ERROR", None)
        if isinstance(config_error, type) and issubclass(config_error, Exception) and isinstance(error, config_error):
            raise DriverBuildError(error.reason) from None
        raise
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DriverBuildError("unit_cost_invalid")
    return value


def build_driver(
    source: str,
    context,
    *,
    settings=None,
    should_stop=None,
    options: dict | None = None,
):
    options = options if isinstance(options, dict) else {}
    module = _module(source)
    extra_kwargs = {}
    if source == "bsk":
        if options.get("max_queries") is not None:
            extra_kwargs["max_searches"] = options.get("max_queries")
        if options.get("max_notes") is not None:
            extra_kwargs["max_details"] = options.get("max_notes")
        if options.get("max_comments") is not None:
            extra_kwargs["max_comments"] = options.get("max_comments")
        if options.get("query_cooldown_s") is not None:
            extra_kwargs["query_cooldown_s"] = options.get("query_cooldown_s")
    try:
        return module.build_source(
            context,
            exec_fn=getattr(settings, "bsk_exec_fn", None),
            ocr_fn=getattr(settings, "bsk_ocr_fn", None),
            transport=getattr(settings, "tikhub_transport", None),
            should_stop=should_stop,
            max_requests=options.get("max_requests"),
            max_retries=int(options.get("max_retries", 0) or 0),
            retry_backoff_s=(
                0.0 if getattr(settings, "tikhub_transport", None) else 0.2
            ),
            refresh=bool(options.get("refresh", False)),
            **extra_kwargs,
        )
    except module.CONFIG_ERROR as error:
        raise DriverBuildError(error.reason) from None


def driver_stats(driver) -> dict:
    stats_fn = getattr(driver, "stats", None)
    if callable(stats_fn):
        return dict(stats_fn())
    return {
        "requests_made": int(getattr(driver, "requests_made", 0) or 0),
        "billable_requests": 0,
        "cost_cents": 0,
    }


def candidate_id(driver, note) -> str | None:
    """Read one candidate's stable source id through the driver's own method."""
    if not isinstance(note, dict):
        return None
    method = getattr(driver, "candidate_id", None)
    if not callable(method):
        return None
    value = method(note)
    return value if isinstance(value, str) else None


def verify_lead_live(context, lead: dict, *, settings=None, policy=None) -> dict:
    from datetime import datetime

    verifier = _module("bsk")
    checked_at = datetime.now().astimezone().isoformat(timespec="seconds")
    if not isinstance(lead, dict) or lead.get("platform") != verifier.platform_name():
        return {
            "ok": False,
            "status": "not_applicable",
            "reason": "source_not_supported",
            "checked_at": checked_at,
        }
    if lead.get("object_type") == "comment":
        return {
            "ok": False,
            "status": "not_applicable",
            "reason": "comment_verification_unsupported",
            "source": getattr(verifier, "DRIVER_ID", None),
            "checked_at": checked_at,
        }
    source_id = lead.get("stable_source_id")
    if not isinstance(source_id, str):
        return {
            "ok": False,
            "status": "unconfirmed",
            "reason": "source_id_missing",
            "checked_at": checked_at,
        }
    expected = {
        "text": lead.get("text"),
        "extended": lead.get("extended") or {},
        "published_at": lead.get("published_at"),
        "author_id": lead.get("author_id"),
        "object_type": lead.get("object_type"),
        "time_window_days": (
            policy.get("time_window_days") if isinstance(policy, dict) else None
        ),
    }
    return verifier.verify_source(
        context,
        source_id,
        expected,
        exec_fn=getattr(settings, "bsk_exec_fn", None),
        open_url=lead.get("source_url"),
    )


def reconcile_source_state(context) -> dict:
    total = 0
    for source in REAL_SOURCES:
        try:
            reconciled = _module(source).reconcile_startup(context)
        except DriverBuildError:
            continue
        if isinstance(reconciled, int) and reconciled > 0:
            total += reconciled
    return {"reconciled_cents": total}


def clear_human_wall_cooldowns(context) -> int:
    """Clear source-side cooldowns only on an explicit human resume."""
    total = 0
    for source in REAL_SOURCES:
        try:
            module = _module(source)
        except DriverBuildError:
            continue
        clearer = getattr(module, "clear_wall_cooldown", None)
        if callable(clearer):
            try:
                total += int(clearer(context) or 0)
            except Exception:
                continue
    return total


def record_real_wall_usage(context, code: str, *, now=None) -> int:
    """Record one real safety wall against every configured source's pacing."""
    total = 0
    for source in REAL_SOURCES:
        try:
            module = _module(source)
        except DriverBuildError:
            continue
        recorder = getattr(module, "record_workspace_real_wall", None)
        if callable(recorder):
            try:
                result = recorder(context, code, now=now)
                if isinstance(result, dict) and result:
                    total += 1
            except Exception:
                continue
    return total


def real_wall_cooldown_remaining(source: str, context, now=None) -> int:
    """Read-only generic query for a source's real-wall cooldown."""
    try:
        module = _module(source)
    except DriverBuildError:
        return 0
    reader = getattr(module, "real_wall_cooldown_remaining", None)
    if not callable(reader):
        return 0
    try:
        return max(0, int(reader(context, now=now) or 0))
    except Exception:
        return 0


__all__ = [
    "DriverBuildError",
    "FetchDriver",
    "REAL_SOURCES",
    "SourceItem",
    "StaticDriver",
    "build_driver",
    "candidate_id",
    "clear_human_wall_cooldowns",
    "record_real_wall_usage",
    "real_wall_cooldown_remaining",
    "driver_stats",
    "reconcile_source_state",
    "safe_source_error_reason",
    "small_trial_defaults",
    "source_platform",
    "source_ready",
    "source_status",
    "source_unit_cost_cents",
    "verify_lead_live",
]
