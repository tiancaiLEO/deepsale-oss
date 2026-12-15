"""Read-only source drivers: synthetic plus the two Xiaohongshu source lines.

Platform-specific modules live only in this package. The rest of the core asks
this facade for status, readiness, a configured driver or a pre-send liveness
check without embedding any platform literal.
"""

from .base import FetchDriver, SourceItem, StaticDriver

REAL_SOURCES = ("bsk", "tikhub")


def _bsk():
    from . import xhs_bsk as module

    return module


def _tikhub():
    from . import xhs_tikhub as module

    return module


class DriverBuildError(RuntimeError):
    code = "driver_build_error"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def source_platform(source: str) -> str:
    if source == "bsk":
        return _bsk().BskDriver.platform
    if source == "tikhub":
        return _tikhub().TikHubDriver.platform
    raise DriverBuildError("unknown_source")


def source_status(source: str, context) -> dict:
    if source == "bsk":
        return _bsk().bsk_status(context)
    if source == "tikhub":
        return _tikhub().tikhub_status(context)
    raise DriverBuildError("unknown_source")


def source_ready(source: str, context) -> tuple[bool, str | None]:
    try:
        status = source_status(source, context)
    except DriverBuildError as error:
        return False, error.reason
    if status.get("available"):
        return True, None
    return False, str(status.get("reason") or status.get("status") or "source_not_ready")


def build_driver(
    source: str,
    context,
    *,
    settings=None,
    should_stop=None,
    options: dict | None = None,
):
    options = options if isinstance(options, dict) else {}
    max_requests = options.get("max_requests")
    if source == "bsk":
        bsk_module = _bsk()
        try:
            config = bsk_module.BskConfig.from_workspace(context)
        except bsk_module.BskConfigError as error:
            raise DriverBuildError(error.reason) from None
        return bsk_module.BskDriver(
            context,
            config,
            exec_fn=getattr(settings, "bsk_exec_fn", None),
            ocr_fn=getattr(settings, "bsk_ocr_fn", None),
            should_stop=should_stop,
            max_requests=max_requests,
        )
    if source == "tikhub":
        tikhub_module = _tikhub()
        try:
            config = tikhub_module.TikHubConfig.from_workspace(context)
        except tikhub_module.TikHubConfigError as error:
            raise DriverBuildError(error.reason) from None
        return tikhub_module.TikHubDriver(
            context,
            config,
            transport=getattr(settings, "tikhub_transport", None),
            should_stop=should_stop,
            max_requests=max_requests,
            max_retries=int(options.get("max_retries", 0) or 0),
            retry_backoff_s=0.0 if getattr(settings, "tikhub_transport", None) else 0.2,
        )
    raise DriverBuildError("unknown_source")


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
    """Read one candidate's stable source id without platform keys in core."""
    if not isinstance(note, dict):
        return None
    method = getattr(driver, "candidate_id", None)
    if callable(method):
        value = method(note)
        return value if isinstance(value, str) else None
    value = note.get("note_id")
    return value if isinstance(value, str) else None


def verify_lead_live(context, lead: dict, *, settings=None) -> dict:
    from datetime import datetime
    bsk_module = _bsk()

    checked_at = datetime.now().astimezone().isoformat(timespec="seconds")
    if not isinstance(lead, dict) or lead.get("platform") != bsk_module.BskDriver.platform:
        return {
            "ok": False,
            "status": "not_applicable",
            "reason": "source_not_supported",
            "checked_at": checked_at,
        }
    note_id = lead.get("stable_source_id")
    if not isinstance(note_id, str):
        return {
            "ok": False,
            "status": "unconfirmed",
            "reason": "note_id_missing",
            "checked_at": checked_at,
        }
    return bsk_module.verify_note_live(
        context,
        note_id,
        {"text": lead.get("text"), "extended": lead.get("extended") or {}},
        exec_fn=getattr(settings, "bsk_exec_fn", None),
    )


def reconcile_source_state(context) -> dict:
    return {"reconciled_cents": _tikhub().reconcile_on_startup(context)}


__all__ = [
    "DriverBuildError",
    "FetchDriver",
    "REAL_SOURCES",
    "SourceItem",
    "StaticDriver",
    "build_driver",
    "candidate_id",
    "driver_stats",
    "reconcile_source_state",
    "source_platform",
    "source_ready",
    "source_status",
    "verify_lead_live",
]
