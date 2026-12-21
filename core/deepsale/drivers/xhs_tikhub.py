"""Optional paid read-only line: TikHub App V2 只读搜索/图文详情/评论 three
GET endpoints, fail-closed.

Every request must pass the workspace's ``EgressGate`` and reserve its exact
per-call cost in the workspace's ``BudgetLedger`` *before* the transport is
called. The default gate is closed and the default budget is zero: no request
can be made until a human explicitly opens the gate with a positive budget in
this workspace's settings, a positive API credential exists in this
workspace's ``secrets.env``, and a paid run explicitly selects this source.

The documented unit price for this endpoint family is 0.01 USD per successful
request (1 cent). ``DEEPSALE_TIKHUB_CALL_COST_CENTS`` may raise that ceiling,
but never lower it below one cent. Only three read-only GET routes are
reachable, by note id/keyword only; no URL, share link or redirect is
followed. Every attempt that reaches the transport reserves and settles its
own cost before any retry; no failed, timed-out, redirected or ambiguous
attempt is refunded.
"""

from __future__ import annotations

import json
import hashlib
import os
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path

from ..adapters.xiaohongshu import (
    PLATFORM,
    SEARCH_IDENTITY_VERSION,
    XiaohongshuAdapter,
    build_comment_records,
    build_post_record,
    comment_items_from_payload,
    declared_note_id,
    declared_note_ids,
    extract_app_v2_note_detail,
    extract_notes_from_items_with_stats,
    extract_notes_from_payload,
    inspect_app_v2_note_detail,
    minimal_comment_mapping,
    search_items_from_payload,
    validate_note_id,
)
from ..gates import (
    BudgetExceeded,
    EgressBlocked,
    EgressGate,
    EgressLimitExceeded,
    GateError,
    RiskGuard,
)
from ..state import StateError, StateStore, owned_state_store, _lock_path_for
from ..workspace import WorkspaceError

DRIVER_ID = "tikhub-paid"
SOURCE_ID = "tikhub"
API_HOST = "api.tikhub.io"
API_BASE = "https://%s" % API_HOST
USER_AGENT = "deepsale-core/0.1"
SEARCH_PATH = "/api/v1/xiaohongshu/app_v2/search_notes"
DETAIL_PATH = "/api/v1/xiaohongshu/app_v2/get_image_note_detail"
COMMENTS_PATH = "/api/v1/xiaohongshu/app_v2/get_note_comments"
ALLOWED_PATHS = frozenset({SEARCH_PATH, DETAIL_PATH, COMMENTS_PATH})
DEFAULT_COST_CENTS = 1
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
TRIAL_SETTING_FILENAME = "tikhub_trial.json"
TRIAL_SETTING_VERSION = 1
TRIAL_MAX_REQUESTS = 42
TRIAL_BUDGET_CENTS = 42
UNPARSEABLE_DIAG_FILENAME = "tikhub_last_unparseable.json"
HTTP400_DIAG_FILENAME = "tikhub_last_http400.json"
TIKHUB_SMALL_TRIAL_CAPS = {
    "max_queries": 1,
    "max_notes": 2,
    "max_pages": 1,
    "include_comments": True,
    "max_comments": 20,
    "max_requests": 5,
    "max_retries": 0,
}
TIKHUB_SMALL_TRIAL_DEFAULTS = {
    **TIKHUB_SMALL_TRIAL_CAPS,
    "refresh": False,
    "small_trial": True,
}
SMALL_TRIAL_DEFAULTS = TIKHUB_SMALL_TRIAL_DEFAULTS

_SAFE_ERROR_REASONS = frozenset(
    {
        "api_error",
        "auth_failed",
        "business_failed",
        "cache_state_abnormal",
        "comment_business_failed",
        "comment_error",
        "comment_identity_mismatch",
        "comment_unparseable",
        "detail_business_failed",
        "detail_empty",
        "detail_unparseable",
        "http_400_upstream_retryable",
        "invalid_json",
        "invalid_response",
        "not_found",
        "note_identity_mismatch",
        "path_forbidden",
        "rate_limited",
        "redirect_forbidden",
        "response_too_large",
        "search_business_failed",
        "search_unparseable",
        "timeout",
        "transient_failed",
        "transport_error",
    }
)


def safe_error_reason(reason) -> str:
    """Return only a whitelisted public error reason token."""
    if not isinstance(reason, str):
        return "error"
    text = reason.strip()
    if text in _SAFE_ERROR_REASONS:
        return text
    if len(text) == 8 and text.startswith("http_") and text[5:].isdigit():
        return text
    return "error"


def small_trial_defaults() -> dict:
    return dict(TIKHUB_SMALL_TRIAL_DEFAULTS)


class TikHubConfigError(RuntimeError):
    code = "tikhub_config_error"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


CONFIG_ERROR = TikHubConfigError


class TikHubBlocked(RuntimeError):
    code = "tikhub_blocked"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class TikHubRequestError(RuntimeError):
    code = "tikhub_request_error"

    def __init__(
        self,
        reason: str,
        *,
        retryable: bool = False,
        http_status: int = 0,
        fatal: bool = False,
        stage: str = "",
    ) -> None:
        self.reason = reason
        self.retryable = bool(retryable)
        self.http_status = int(http_status or 0)
        self.fatal = bool(fatal)
        self.stage = stage if stage in ("search", "detail", "comments") else ""
        super().__init__(reason)


class TikHubTrialError(RuntimeError):
    code = "tikhub_trial_error"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _trial_setting_path(context):
    return context.base_dir / "run" / TRIAL_SETTING_FILENAME


def _validate_trial_setting(data) -> dict:
    if not isinstance(data, dict):
        raise TikHubTrialError("trial_state_abnormal")
    allowed = {"version", "max_requests", "budget_cents", "created_at"}
    if set(data) - allowed:
        raise TikHubTrialError("trial_state_abnormal")
    version = data.get("version")
    if isinstance(version, bool) or version != TRIAL_SETTING_VERSION:
        raise TikHubTrialError("trial_state_abnormal")
    max_requests = data.get("max_requests")
    budget_cents = data.get("budget_cents")
    for value in (max_requests, budget_cents):
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value <= 0
            or value > TRIAL_MAX_REQUESTS
        ):
            raise TikHubTrialError("trial_state_abnormal")
    created_at = data.get("created_at")
    if created_at is not None and (
        not isinstance(created_at, str) or not created_at.strip()
    ):
        raise TikHubTrialError("trial_state_abnormal")
    normalized = {
        "version": TRIAL_SETTING_VERSION,
        "max_requests": int(max_requests),
        "budget_cents": int(budget_cents),
    }
    if created_at is not None:
        normalized["created_at"] = created_at
    return normalized


def read_trial_setting(context) -> dict | None:
    """Read the optional workspace trial cap without modifying the file."""
    try:
        probe = owned_state_store(context, _trial_setting_path(context)).inspect()
    except (StateError, WorkspaceError, OSError):
        raise TikHubTrialError("trial_state_abnormal") from None
    if not probe["exists"]:
        return None
    if not probe["valid"]:
        raise TikHubTrialError("trial_state_abnormal")
    return _validate_trial_setting(probe["data"])


def ensure_trial_setting(
    context,
    *,
    max_requests: int = TRIAL_MAX_REQUESTS,
    budget_cents: int = TRIAL_BUDGET_CENTS,
) -> dict:
    """Create the explicit trial setting once; never raise an existing cap."""
    requested_requests = max_requests
    requested_budget = budget_cents
    if (
        isinstance(requested_requests, bool)
        or not isinstance(requested_requests, int)
        or requested_requests <= 0
        or requested_requests > TRIAL_MAX_REQUESTS
        or isinstance(requested_budget, bool)
        or not isinstance(requested_budget, int)
        or requested_budget <= 0
        or requested_budget > TRIAL_BUDGET_CENTS
    ):
        raise TikHubTrialError("trial_cap_invalid")
    path = _trial_setting_path(context)
    effective: dict = {}

    def mutate(data: dict) -> dict:
        if not path.exists():
            created = {
                "version": TRIAL_SETTING_VERSION,
                "max_requests": requested_requests,
                "budget_cents": requested_budget,
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            effective.update(created)
            return created
        try:
            existing = _validate_trial_setting(data)
        except TikHubTrialError:
            raise ValueError("trial_state_abnormal") from None
        if (
            existing["max_requests"] > requested_requests
            or existing["budget_cents"] > requested_budget
        ):
            raise ValueError("trial_state_abnormal")
        effective.update(existing)
        return data

    try:
        owned_state_store(context, path).update(mutate, strict=True)
    except (StateError, ValueError, WorkspaceError, OSError):
        raise TikHubTrialError("trial_state_abnormal") from None
    return dict(effective)


def cents_to_usd(cents: int) -> str:
    return "%.2f" % (max(0, int(cents)) / 100.0)


def _read_secret(context, *keys) -> str | None:
    for key in keys:
        try:
            value = context.read_credential(key)
        except Exception:
            continue
        if isinstance(value, str):
            text = value.strip()
            if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
                text = text[1:-1]
            if text:
                return text
    return None


@dataclass(frozen=True)
class TikHubConfig:
    api_key: str = field(repr=False)
    cost_cents: int = DEFAULT_COST_CENTS
    timeout_s: float = 20.0

    def __repr__(self) -> str:
        return "TikHubConfig(configured=True, cost_cents=%r)" % (self.cost_cents,)

    @classmethod
    def from_workspace(cls, context) -> "TikHubConfig":
        credential = _read_secret(context, "DEEPSALE_TIKHUB_API_KEY", "TIKHUB_API_KEY")
        if credential is None:
            raise TikHubConfigError("missing:DEEPSALE_TIKHUB_API_KEY")
        if any(ord(ch) < 32 or ch in "\r\n|" for ch in credential):
            raise TikHubConfigError("api_key_invalid")
        cost_cents = DEFAULT_COST_CENTS
        raw_cost = _read_secret(context, "DEEPSALE_TIKHUB_CALL_COST_CENTS")
        if raw_cost is not None:
            try:
                parsed = int(raw_cost)
            except ValueError:
                raise TikHubConfigError("invalid_call_cost_cents") from None
            if parsed < 0 or parsed > 100000:
                raise TikHubConfigError("invalid_call_cost_cents")
            # Documented 0.01 USD per successful request is the floor; the
            # operator may only configure a more conservative ceiling.
            cost_cents = max(DEFAULT_COST_CENTS, parsed)
        timeout_s = 20.0
        raw_timeout = _read_secret(context, "DEEPSALE_TIKHUB_TIMEOUT_S")
        if raw_timeout is not None:
            try:
                timeout_s = float(raw_timeout)
            except ValueError:
                raise TikHubConfigError("invalid_timeout") from None
        if not (0 < timeout_s <= 120):
            raise TikHubConfigError("invalid_timeout")
        return cls(api_key=credential, cost_cents=cost_cents, timeout_s=timeout_s)


def current_unit_cost_cents(context) -> int:
    """Effective per-request ceiling from this workspace's own configuration."""
    return TikHubConfig.from_workspace(context).cost_cents


def tikhub_status(context) -> dict:
    """Secret-free readiness view for the paid source."""
    configured = _read_secret(context, "DEEPSALE_TIKHUB_API_KEY", "TIKHUB_API_KEY") is not None
    raw_cost = _read_secret(context, "DEEPSALE_TIKHUB_CALL_COST_CENTS")
    cost_cents = DEFAULT_COST_CENTS
    cost_valid = True
    if raw_cost is not None:
        try:
            parsed = int(raw_cost)
            if parsed < 0 or parsed > 100000:
                cost_valid = False
            else:
                cost_cents = max(DEFAULT_COST_CENTS, parsed)
        except ValueError:
            cost_valid = False
            cost_cents = 0
    gate = EgressGate(context)
    enabled = gate.is_open()
    snapshot = gate.budget.snapshot()
    budget_abnormal = bool(snapshot.get("abnormal"))
    budget = int(snapshot["budget"])
    reserved = int(snapshot["reserved"])
    spent = int(snapshot["spent"])
    available = int(snapshot["available"])
    outbound = None
    egress_abnormal = False
    try:
        outbound = int(gate.outbound_count())
    except GateError:
        egress_abnormal = True
    trial = None
    trial_abnormal = False
    try:
        trial = read_trial_setting(context)
    except TikHubTrialError:
        trial_abnormal = True
    effective_available = available
    trial_view = None
    if trial is not None:
        trial_budget_remaining = max(
            0, int(trial["budget_cents"]) - spent - reserved
        )
        effective_available = min(effective_available, trial_budget_remaining)
        trial_view = {
            "active": True,
            "max_requests": int(trial["max_requests"]),
            "budget_cents": int(trial["budget_cents"]),
            "requests_used": outbound if outbound is not None else 0,
            "requests_remaining": max(
                0, int(trial["max_requests"]) - (outbound or 0)
            ),
            "budget_remaining_cents": trial_budget_remaining,
        }
    reason = None
    status = "ready"
    if budget_abnormal:
        status = "state_abnormal"
        reason = "budget_state_abnormal"
    elif egress_abnormal:
        status = "state_abnormal"
        reason = "egress_state_abnormal"
    elif trial_abnormal:
        status = "state_abnormal"
        reason = "trial_state_abnormal"
    elif not enabled:
        status = "disabled"
        reason = "egress_closed"
    elif not configured:
        status = "credential_missing"
        reason = "credential_missing"
    elif not cost_valid:
        status = "unit_cost_invalid"
        reason = "invalid_call_cost_cents"
    elif budget <= 0:
        status = "budget_missing"
        reason = "budget_missing"
    elif (
        trial is not None
        and outbound is not None
        and outbound >= int(trial["max_requests"])
    ):
        status = "request_limit_reached"
        reason = "request_limit_reached"
    elif effective_available < cost_cents:
        status = "budget_below_unit_cost"
        reason = "budget_below_unit_cost"
    return {
        "id": "tikhub",
        "label": "TikHub 付费线（App V2 只读搜索/图文详情/评论）",
        "available": status == "ready",
        "configured": configured,
        "enabled": enabled,
        "status": status,
        "reason": reason,
        "synthetic": False,
        "cost_cents": cost_cents if cost_valid else 0,
        "cost_usd": cents_to_usd(cost_cents) if cost_valid else None,
        "unit_cost_floor_cents": DEFAULT_COST_CENTS,
        "budget": {
            "budget_cents": budget,
            "spent_cents": spent,
            "reserved_cents": reserved,
            "available_cents": effective_available,
            "budget_usd": cents_to_usd(budget),
            "spent_usd": cents_to_usd(spent),
            "reserved_usd": cents_to_usd(reserved),
            "available_usd": cents_to_usd(effective_available),
        },
        "endpoints": {
            "mode": "app_v2_search_image_detail_comments",
            "search": "search_notes",
            "detail": "get_image_note_detail",
            "comments": "get_note_comments",
            "sort_type": "general",
            "pagination_default_pages": 1,
        },
        "limits": {
            "max_requests": None,
            "batch_max_requests": 200,
            "max_retries_default": 0,
            "pagination": False,
            "planned_budget_usd": None,
            "small_trial": {
                **TIKHUB_SMALL_TRIAL_CAPS,
                "comment_requests_per_note": 1,
                "stop_on_first_error": True,
                "estimated_max_cost_cents": (
                    TIKHUB_SMALL_TRIAL_CAPS["max_requests"] * cost_cents
                    if cost_valid
                    else None
                ),
                "estimated_max_cost_usd": (
                    cents_to_usd(
                        TIKHUB_SMALL_TRIAL_CAPS["max_requests"] * cost_cents
                    )
                    if cost_valid
                    else None
                ),
            },
        },
        "trial": trial_view,
        "detail": (
            "默认锁闭：需人工显式开闸、选择付费来源、配置本工作区凭据并设置正数预算上限后才会发起请求。"
            if not (status == "ready")
            else "已就绪：仅 App V2 只读搜索/图文详情/评论三个只读 GET，逐请求原子预留并扣减预算，按显式预算累计消耗与单批请求上限执行。"
        ),
    }


def reconcile_on_startup(context) -> int:
    """Conservatively settle any reservation left by a dead process."""
    return EgressGate(context).budget.reconcile_outstanding()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _parse_json_bytes(raw: bytes):
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        return None
    try:
        parsed = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


_RETRYABLE_400_MESSAGE_KEYS = (
    "message",
    "message_en",
    "message_zh",
    "msg",
    "detail",
    "error",
)
_RETRYABLE_400_NESTED_KEYS = ("data", "detail", "error")
_RETRYABLE_400_REJECT_MARKERS = (
    "invalid token",
    "insufficient",
    "balance",
    "permission",
    "unauthorized",
    "forbidden",
    "quota",
    "api key",
    "expired",
)
_RETRYABLE_400_MESSAGE_MARKERS = (
    "please retry",
    "won't be charged",
    "wont be charged",
    "请重试",
    "不会扣费",
    "不扣费",
    "request failed",
)
_HTTP400_DIAG_WHITELIST_KEYS = (
    "code",
    "data",
    "msg",
    "message",
    "message_en",
    "message_zh",
    "detail",
    "error",
    "success",
    "ok",
)


def _iter_retryable_400_strings(payload):
    """Yield normalized strings from safe dict nodes only (depth <= 2)."""
    seen: set[int] = set()
    stack = [(payload, 0)]
    while stack:
        node, depth = stack.pop()
        if not isinstance(node, dict) or depth > 2:
            continue
        identity = id(node)
        if identity in seen:
            continue
        seen.add(identity)
        for key in _RETRYABLE_400_MESSAGE_KEYS:
            value = node.get(key)
            if isinstance(value, str):
                yield value.strip().casefold()
        if depth < 2:
            for key in _RETRYABLE_400_NESTED_KEYS:
                child = node.get(key)
                if isinstance(child, dict):
                    stack.append((child, depth + 1))


def _is_retryable_upstream_400(payload) -> bool:
    """Detect transient upstream 400 hints without retaining provider text."""
    if not isinstance(payload, dict):
        return False
    texts = list(_iter_retryable_400_strings(payload))
    if any(
        marker in text
        for text in texts
        for marker in _RETRYABLE_400_REJECT_MARKERS
    ):
        return False
    return any(
        marker in text
        for text in texts
        for marker in _RETRYABLE_400_MESSAGE_MARKERS
    )


def _safe_diag_type_name(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, list):
        return "list"
    if isinstance(value, str):
        return "str"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    return "other"


def _http400_root_keys(payload) -> dict:
    if not isinstance(payload, dict):
        return {"count": 0, "types": {}}
    return {
        "count": len(payload),
        "types": {
            key: _safe_diag_type_name(payload[key])
            for key in _HTTP400_DIAG_WHITELIST_KEYS
            if key in payload
        },
    }


def _contains_note_identity(payload, note_id: str, depth: int = 0) -> bool:
    if depth > 6:
        return False
    if isinstance(payload, dict):
        for key in ("note_id", "noteId", "noteID"):
            value = payload.get(key)
            if isinstance(value, str) and value == note_id:
                return True
        value = payload.get("id")
        if (
            isinstance(value, str)
            and value == note_id
            and any(key in payload for key in ("title", "display_title", "desc", "content", "body"))
        ):
            return True
        for child in payload.values():
            if _contains_note_identity(child, note_id, depth + 1):
                return True
        return False
    if isinstance(payload, list):
        return any(
            _contains_note_identity(child, note_id, depth + 1)
            for child in payload[:50]
        )
    return False


def _declared_note_ids(node, depth: int = 0) -> set[str]:
    found: set[str] = set()
    if depth > 6:
        return found
    if isinstance(node, dict):
        found.update(declared_note_ids(node))
        for value in node.values():
            if isinstance(value, (dict, list)):
                found.update(_declared_note_ids(value, depth + 1))
    elif isinstance(node, list):
        for item in node[:200]:
            if isinstance(item, (dict, list)):
                found.update(_declared_note_ids(item, depth + 1))
    return found


def _empty_error_value(value) -> bool:
    if value is None or value is False:
        return True
    if isinstance(value, int) and not isinstance(value, bool) and value == 0:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict)):
        return not value
    return False


def _business_error(payload) -> str | None:
    """Validate an API envelope code without echoing provider text."""
    if not isinstance(payload, dict):
        return "invalid_response"
    if "error" in payload and not _empty_error_value(payload.get("error")):
        return "api_error"
    if "code" not in payload:
        return None
    raw = payload.get("code")
    if isinstance(raw, bool):
        return "invalid_response"
    if isinstance(raw, str):
        text = raw.strip().casefold()
        if text in ("", "0", "200", "ok", "success"):
            return None if text else "invalid_response"
        if text.isdigit():
            code = int(text)
        else:
            return "api_error"
    elif isinstance(raw, int):
        code = raw
    else:
        return "invalid_response"
    if code in (0, 200):
        return None
    if code in (401, 403):
        return "auth_failed"
    if code == 429:
        return "rate_limited"
    if 300 <= code < 400:
        return "redirect_forbidden"
    if code == 404:
        return "not_found"
    return "api_error"


def _explicit_failed_marker_node(node) -> bool:
    if not isinstance(node, dict):
        return False
    if node.get("ok") is False or node.get("success") is False:
        return True
    if "error" in node and not _empty_error_value(node.get("error")):
        return True
    for key in ("code", "status"):
        if key not in node:
            continue
        raw = node.get(key)
        if isinstance(raw, bool):
            if raw is False:
                return True
            continue
        if isinstance(raw, int):
            if raw not in (0, 200):
                return True
        elif isinstance(raw, str):
            text = raw.strip().casefold()
            if text and text not in ("0", "200", "ok", "success", "true"):
                return True
    return False


def _explicit_business_failed(payload) -> bool:
    """Explicit provider business-failure markers on any paid route."""
    if not isinstance(payload, dict):
        return False
    if "data" in payload and payload.get("data") is None:
        return True
    if _explicit_failed_marker_node(payload):
        return True
    data = payload.get("data")
    if isinstance(data, dict):
        if _explicit_failed_marker_node(data):
            return True
        if "data" in data and data.get("data") is None:
            return True
        inner = data.get("data")
        if isinstance(inner, dict) and _explicit_failed_marker_node(inner):
            return True
        if isinstance(inner, list):
            for item in inner[:20]:
                if not isinstance(item, dict):
                    continue
                if (
                    item.get("success") is False
                    or item.get("ok") is False
                    or (
                        "error" in item
                        and not _empty_error_value(item.get("error"))
                    )
                ):
                    return True
    return False


def _detail_empty_envelope(payload) -> bool:
    """The explicit empty App V2 detail shape: code 0, success true, data null."""
    if not isinstance(payload, dict):
        return False
    data = payload.get("data")
    if not isinstance(data, dict):
        return False
    raw_code = data.get("code")
    code_ok = (
        isinstance(raw_code, int)
        and not isinstance(raw_code, bool)
        and raw_code == 0
    ) or (isinstance(raw_code, str) and raw_code.strip() == "0")
    return (
        code_ok
        and data.get("success") is True
        and "data" in data
        and data.get("data") is None
        and not _explicit_failed_marker_node(payload)
        and not _explicit_failed_marker_node(data)
    )


def _atomic_write_json(path, payload: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    fd = None
    scratch = None
    try:
        fd, scratch_name = tempfile.mkstemp(
            prefix=".%s." % path.name,
            suffix=".tmp",
            dir=str(path.parent),
        )
        scratch = Path(scratch_name)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = None
            stream.write(text)
        os.replace(str(scratch), str(path))
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if scratch is not None:
            try:
                if scratch.exists():
                    scratch.unlink()
            except OSError:
                pass


def _copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def _prioritize_image_notes(notes: list) -> list:
    """Stable order: non-video candidates before video candidates."""
    return sorted(
        notes,
        key=lambda note: isinstance(note, dict)
        and note.get("note_type") == "video",
    )


_CACHE_NOTE_KEYS = frozenset(
    {
        "note_id",
        "title",
        "body",
        "cover_text",
        "author_id",
        "author_display",
        "published_at",
        "interactions",
        "note_type",
    }
)
_LEGACY_CACHE_NOTE_KEYS = _CACHE_NOTE_KEYS - {"note_type"}
_INTERACTION_KEYS = (
    "liked_count",
    "collected_count",
    "comment_count",
    "share_count",
)
_CACHE_COMMENT_KEYS = frozenset(
    {"comment_id", "content", "user_id", "nickname", "published_at"}
)


def _sanitize_note(note) -> dict:
    if not isinstance(note, dict):
        raise ValueError("cache_note_invalid")
    note_id = validate_note_id(note.get("note_id"))
    clean = {"note_id": note_id}
    for key in ("title", "body", "cover_text", "author_id", "author_display"):
        value = note.get(key)
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ValueError("cache_note_invalid")
        clean[key] = value
    published = note.get("published_at")
    if published is not None and not isinstance(published, str):
        raise ValueError("cache_note_invalid")
    clean["published_at"] = published
    interactions = note.get("interactions")
    if interactions is None:
        interactions = {}
    if not isinstance(interactions, dict):
        raise ValueError("cache_note_invalid")
    clean_interactions = {}
    for key in _INTERACTION_KEYS:
        value = interactions.get(key, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ValueError("cache_note_invalid")
        clean_interactions[key] = value
    clean["interactions"] = clean_interactions
    note_type = note.get("note_type", "")
    if note_type is None:
        note_type = ""
    if not isinstance(note_type, str) or note_type not in ("", "normal", "video"):
        raise ValueError("cache_note_invalid")
    clean["note_type"] = note_type
    return clean


class _PaidCache:
    """Per-workspace, per-task paid fetch cache to avoid paying twice.

    Only this workspace's owned ``cache/tikhub_paid`` directory is used. The
    cache stores already-paid search/detail results together with the comments
    fetch state so a budget-interrupted run can backfill comments without
    paying for the search/detail again. A malformed cache fails closed rather
    than silently triggering another paid fetch.
    """

    _COMMENT_STATES = frozenset({"ok", "disabled", "budget_exhausted", "error"})

    def __init__(self, context, task_id: str) -> None:
        self.context = context
        self.owner = hashlib.sha256(
            (
                os.path.normcase(os.path.realpath(os.fspath(context.root)))
                + "\0"
                + context.workspace
            ).encode("utf-8")
        ).hexdigest()[:32]
        digest = hashlib.sha1(task_id.encode("utf-8")).hexdigest()[:24]
        self.task_id = task_id
        self._init_error = None
        try:
            self.state = StateStore(
                context.base_dir / "cache" / "tikhub_paid" / ("%s.json" % digest),
                guard=self._guard,
            )
        except (StateError, WorkspaceError, OSError) as error:
            self.state = None
            self._init_error = error

    def _guard(self, path) -> None:
        target = path
        try:
            self.context.require_owned(target)
            self.context.require_owned(_lock_path_for(target))
        except (StateError, WorkspaceError, OSError):
            raise TikHubRequestError("cache_state_abnormal", fatal=True) from None

    def _require_state(self):
        if self.state is None or self._init_error is not None:
            raise TikHubRequestError("cache_state_abnormal", fatal=True)
        return self.state

    def ensure_writable(self) -> None:
        """Fail closed before a paid request if this workspace cannot cache."""
        state = self._require_state()
        try:
            self._guard(state.path)
            state.preflight()
        except TikHubRequestError:
            raise
        except (StateError, WorkspaceError, OSError):
            raise TikHubRequestError("cache_state_abnormal", fatal=True) from None

    def _normalize(self, raw, *, initial: bool = False) -> dict:
        if not isinstance(raw, dict):
            raise ValueError("cache_not_object")
        if initial and not raw:
            return {
                "version": 1,
                "task_id": self.task_id,
                "owner": self.owner,
                "queries": {},
                "notes": {},
                "validated_queries": [],
                "validated_queries_version": SEARCH_IDENTITY_VERSION,
            }
        required = {"version", "task_id", "owner", "queries", "notes"}
        allowed = required | {
            "validated_queries", "validated_queries_version",
        }
        if not required <= set(raw) or set(raw) - allowed:
            raise ValueError("cache_shape_invalid")
        if (
            raw.get("version") != 1
            or raw.get("task_id") != self.task_id
            or raw.get("owner") != self.owner
        ):
            raise ValueError("cache_identity_invalid")
        raw_queries = raw.get("queries")
        raw_notes = raw.get("notes")
        if not isinstance(raw_queries, dict) or not isinstance(raw_notes, dict):
            raise ValueError("cache_shape_invalid")
        queries: dict[str, list] = {}
        for keyword, notes in raw_queries.items():
            if not isinstance(keyword, str) or not keyword:
                raise ValueError("cache_query_invalid")
            if not isinstance(notes, list) or not all(
                isinstance(item, dict) for item in notes
            ):
                raise ValueError("cache_query_invalid")
            cleaned_notes = []
            for item in notes:
                if set(item) not in (_CACHE_NOTE_KEYS, _LEGACY_CACHE_NOTE_KEYS):
                    raise ValueError("cache_query_invalid")
                try:
                    cleaned_notes.append(_sanitize_note(item))
                except ValueError:
                    raise ValueError("cache_query_invalid") from None
            queries[keyword] = cleaned_notes
        raw_validated = raw.get("validated_queries", [])
        if not isinstance(raw_validated, list) or not all(
            isinstance(keyword, str) and keyword for keyword in raw_validated
        ):
            raise ValueError("cache_shape_invalid")
        if any(keyword not in queries for keyword in raw_validated):
            raise ValueError("cache_shape_invalid")
        validated_queries = list(dict.fromkeys(raw_validated))
        raw_validated_version = raw.get("validated_queries_version")
        if raw_validated_version is not None and (
            isinstance(raw_validated_version, bool)
            or not isinstance(raw_validated_version, int)
            or raw_validated_version < 1
        ):
            raise ValueError("cache_shape_invalid")
        notes_out: dict[str, dict] = {}
        for note_id, entry in raw_notes.items():
            if not isinstance(note_id, str) or not note_id or not isinstance(entry, dict):
                raise ValueError("cache_note_invalid")
            try:
                validate_note_id(note_id)
            except ValueError:
                raise ValueError("cache_note_invalid") from None
            expected = {
                "note",
                "comments",
                "comments_state",
                "comments_error",
                "detail_fetched_at",
            }
            if set(entry) != expected:
                raise ValueError("cache_note_invalid")
            note = entry.get("note")
            comments = entry.get("comments")
            state = entry.get("comments_state")
            failure = entry.get("comments_error")
            fetched_at = entry.get("detail_fetched_at")
            if (
                not isinstance(note, dict)
                or set(note) not in (_CACHE_NOTE_KEYS, _LEGACY_CACHE_NOTE_KEYS)
                or not isinstance(comments, list)
            ):
                raise ValueError("cache_note_invalid")
            try:
                clean_note = _sanitize_note(note)
            except ValueError:
                raise ValueError("cache_note_invalid") from None
            if clean_note["note_id"] != note_id:
                raise ValueError("cache_note_invalid")
            clean_comments = []
            for item in comments:
                if not isinstance(item, dict) or set(item) != _CACHE_COMMENT_KEYS:
                    raise ValueError("cache_note_invalid")
                if (
                    not isinstance(item.get("comment_id"), str)
                    or not item.get("comment_id")
                    or not isinstance(item.get("content"), str)
                    or not isinstance(item.get("user_id"), str)
                    or not isinstance(item.get("nickname"), str)
                    or (
                        item.get("published_at") is not None
                        and not isinstance(item.get("published_at"), str)
                    )
                ):
                    raise ValueError("cache_note_invalid")
                clean_comments.append(
                    {
                        key: item.get(key) for key in _CACHE_COMMENT_KEYS
                    }
                )
            if not all(
                isinstance(item, dict)
                for item in clean_comments
            ):
                raise ValueError("cache_note_invalid")
            if state not in self._COMMENT_STATES:
                raise ValueError("cache_note_invalid")
            if failure is not None and not isinstance(failure, str):
                raise ValueError("cache_note_invalid")
            if fetched_at is not None and not isinstance(fetched_at, str):
                raise ValueError("cache_note_invalid")
            notes_out[note_id] = {
                "note": clean_note,
                "comments": clean_comments,
                "comments_state": state,
                "comments_error": failure,
                "detail_fetched_at": fetched_at,
            }
        normalized = {
            "version": 1,
            "task_id": self.task_id,
            "owner": self.owner,
            "queries": queries,
            "notes": notes_out,
        }
        if "validated_queries" in raw:
            normalized["validated_queries"] = validated_queries
        if raw_validated_version is not None:
            normalized["validated_queries_version"] = raw_validated_version
        return normalized

    def _load(self) -> dict:
        self._require_state()
        probe = self.state.inspect()
        if not isinstance(probe, dict):
            raise TikHubRequestError("cache_state_abnormal", fatal=True)
        if not probe["exists"]:
            return self._normalize({}, initial=True)
        if not probe["valid"]:
            raise TikHubRequestError("cache_state_abnormal", fatal=True)
        try:
            return self._normalize(probe["data"], initial=False)
        except ValueError:
            raise TikHubRequestError("cache_state_abnormal", fatal=True) from None

    def _update(self, mutate):
        state = self._require_state()

        def apply(data: dict) -> dict:
            try:
                normalized = self._normalize(
                    data, initial=not state.path.exists()
                )
            except ValueError:
                raise TikHubRequestError("cache_state_abnormal", fatal=True) from None
            return mutate(normalized)

        try:
            state.update(apply, strict=True)
        except TikHubRequestError:
            raise
        except (StateError, WorkspaceError, OSError):
            raise TikHubRequestError("cache_state_abnormal", fatal=True) from None

    def load_state(self) -> dict:
        return self._load()

    def cached_search(self, keyword: str, data: dict | None = None):
        data = self._load() if data is None else data
        if keyword not in data["queries"]:
            return None
        return _copy(data["queries"][keyword])

    def store_search(self, keyword: str, notes: list) -> None:
        try:
            cleaned = [_sanitize_note(item) for item in notes]
        except (TypeError, ValueError):
            raise TikHubRequestError("search_unparseable", fatal=True) from None

        def mutate(data: dict) -> dict:
            data["queries"][keyword] = _copy(cleaned)
            if (
                data.get("validated_queries_version")
                != SEARCH_IDENTITY_VERSION
            ):
                validated = [keyword]
                data["validated_queries_version"] = SEARCH_IDENTITY_VERSION
            else:
                validated = list(data.get("validated_queries") or [])
                if keyword not in validated:
                    validated.append(keyword)
            data["validated_queries"] = validated
            return data

        self._update(mutate)

    def cached_note(self, note_id: str, data: dict | None = None):
        data = self._load() if data is None else data
        entry = data["notes"].get(note_id)
        return _copy(entry) if entry is not None else None

    def store_detail(self, note_id: str, note: dict, fetched_at: str) -> None:
        try:
            clean = _sanitize_note(note)
        except ValueError:
            raise TikHubRequestError("detail_unparseable", fatal=True) from None
        if clean["note_id"] != note_id:
            raise TikHubRequestError("note_identity_mismatch", fatal=True)

        def mutate(data: dict) -> dict:
            existing = data["notes"].get(note_id) or {}
            data["notes"][note_id] = {
                "note": _copy(clean),
                "comments": list(existing.get("comments") or []),
                "comments_state": "disabled",
                "comments_error": None,
                "detail_fetched_at": fetched_at,
            }
            return data

        self._update(mutate)

    def store_comments(
        self,
        note_id: str,
        comments: list,
        state: str,
        error: str | None = None,
    ) -> None:
        try:
            for item in comments:
                if not isinstance(item, dict) or set(item) != _CACHE_COMMENT_KEYS:
                    raise ValueError("comment_invalid")
        except (TypeError, ValueError, AttributeError):
            raise TikHubRequestError("comment_unparseable", fatal=True) from None

        def mutate(data: dict) -> dict:
            entry = data["notes"].get(note_id)
            if entry is None:
                return data
            entry["comments"] = _copy(comments)
            entry["comments_state"] = state
            entry["comments_error"] = error
            return data

        self._update(mutate)


class UrllibTikHubTransport:
    """Real HTTP GET transport, fixed host/path allowlist, no redirects/proxies."""

    @staticmethod
    def build_request(path: str, params: dict, headers: dict):
        if path not in ALLOWED_PATHS:
            return None
        query = urllib.parse.urlencode(params or {}, doseq=False)
        url = API_BASE + path + (("?" + query) if query else "")
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or parts.hostname != API_HOST or parts.port is not None:
            return None
        merged = {"User-Agent": USER_AGENT, **dict(headers or {})}
        return urllib.request.Request(
            url,
            headers=merged,
            data=None,
            method="GET",
        )

    def get(self, path: str, params: dict, headers: dict, timeout_s: float) -> dict:
        request = self.build_request(path, params, headers)
        if request is None:
            return {"status": 0, "json": None, "error": "path_forbidden"}
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect()
        )
        try:
            with opener.open(request, timeout=timeout_s) as response:
                final_url = getattr(response, "geturl", lambda: request.full_url)()
                final_parts = urllib.parse.urlsplit(str(final_url or ""))
                if (
                    final_parts.scheme != "https"
                    or final_parts.hostname != API_HOST
                    or final_parts.port is not None
                ):
                    return {
                        "status": 0,
                        "json": None,
                        "error": "redirect_forbidden",
                    }
                status = int(getattr(response, "status", None) or response.getcode() or 0)
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            try:
                raw = error.read(MAX_RESPONSE_BYTES)
            except Exception:
                raw = b""
            return {
                "status": int(error.code or 0),
                "json": _parse_json_bytes(raw),
                "error": None,
            }
        except (TimeoutError, socket.timeout):
            return {"status": 0, "json": None, "error": "timeout"}
        except (urllib.error.URLError, ConnectionError, OSError):
            return {"status": 0, "json": None, "error": "transport_error"}
        except Exception:
            return {"status": 0, "json": None, "error": "transport_error"}
        if len(raw) > MAX_RESPONSE_BYTES:
            return {"status": status, "json": None, "error": "response_too_large"}
        parsed = _parse_json_bytes(raw)
        if parsed is None:
            return {"status": status, "json": None, "error": "invalid_json"}
        return {"status": status, "json": parsed, "error": None}


class TikHubDriver:
    driver_id = DRIVER_ID
    platform = PLATFORM
    read_only = True
    paid = True
    synthetic = False

    def __init__(
        self,
        context,
        config: TikHubConfig | None = None,
        *,
        transport=None,
        gate: EgressGate | None = None,
        clock=None,
        sleep_fn=None,
        should_stop=None,
        max_requests: int | None = None,
        max_retries: int = 0,
        retry_backoff_s: float = 0.2,
        refresh: bool = False,
    ) -> None:
        self.context = context
        self.config = config or TikHubConfig.from_workspace(context)
        self.transport = transport or UrllibTikHubTransport()
        self.gate = gate or EgressGate(context)
        self.adapter = XiaohongshuAdapter()
        self.should_stop = should_stop
        self.max_requests = max_requests
        self.max_retries = max(0, min(int(max_retries), 3))
        self.retry_backoff_s = max(0.0, float(retry_backoff_s))
        self.refresh = bool(refresh)
        self.task_id: str | None = None
        self._cache: _PaidCache | None = None
        self._clock = clock or time.monotonic
        self._sleep = sleep_fn or time.sleep
        self.requests_made = 0
        self.billable_requests = 0
        self.success_requests = 0
        self.failed_requests = 0
        self.reused_searches = 0
        self.reused_details = 0
        self.reused_comments = 0
        self.comment_backfills = 0
        self.cost_cents = 0
        self.last_failure = None
        self.last_search_stats = {
            "raw_items": 0,
            "confirmed": 0,
            "conflict_or_non_note": 0,
            "pending": 0,
            "duplicates": 0,
            "cache_hit": False,
            "raw_distribution_known": False,
        }
        self._request_lock = threading.Lock()

    def __repr__(self) -> str:
        return "TikHubDriver(configured=True, requests_made=%d)" % self.requests_made

    def configure_limits(
        self,
        *,
        max_requests: int | None = None,
        max_retries: int | None = None,
        should_stop=None,
        refresh: bool | None = None,
    ) -> None:
        if max_requests is not None:
            self.max_requests = int(max_requests)
        if max_retries is not None:
            self.max_retries = max(0, min(int(max_retries), 3))
        if should_stop is not None:
            self.should_stop = should_stop
        if refresh is not None:
            self.refresh = bool(refresh)

    def bind_task_scope(self, task_id: str | None, *, refresh: bool | None = None) -> None:
        if refresh is not None:
            self.refresh = bool(refresh)
        self.task_id = task_id if isinstance(task_id, str) and task_id.strip() else None
        if self.task_id is None:
            self._cache = None
        else:
            self._cache = _PaidCache(self.context, self.task_id)

    def stats(self) -> dict:
        return {
            "requests_made": self.requests_made,
            "billable_requests": self.billable_requests,
            "success_requests": self.success_requests,
            "failed_requests": self.failed_requests,
            "cost_cents": self.cost_cents,
            "cost_usd": cents_to_usd(self.cost_cents),
            "reused_searches": self.reused_searches,
            "reused_details": self.reused_details,
            "reused_comments": self.reused_comments,
            "comment_backfills": self.comment_backfills,
            "search_selection": dict(self.last_search_stats),
        }

    def candidate_id(self, note) -> str | None:
        if not isinstance(note, dict):
            return None
        value = note.get("note_id")
        return value if isinstance(value, str) else None

    def _trial_setting(self) -> dict | None:
        try:
            return read_trial_setting(self.context)
        except TikHubTrialError:
            raise TikHubBlocked("trial_state_abnormal") from None

    def _check_before_attempt(self) -> None:
        if callable(self.should_stop) and self.should_stop():
            raise TikHubBlocked("stopped")
        if RiskGuard(self.context).walled():
            raise TikHubBlocked("risk_wall")
        if self.max_requests is not None and self.requests_made >= int(self.max_requests):
            raise TikHubBlocked("request_limit_reached")
        try:
            outbound = self.gate.outbound_count()
        except GateError:
            raise TikHubBlocked("egress_state_abnormal") from None
        trial = self._trial_setting()
        if trial is not None:
            if outbound >= int(trial["max_requests"]):
                raise TikHubBlocked("request_limit_reached")
            snapshot = self.gate.budget.snapshot()
            if snapshot.get("abnormal"):
                raise TikHubBlocked("budget_state_abnormal")
            if (
                int(snapshot["spent"])
                + int(snapshot["reserved"])
                + int(self.config.cost_cents)
                > int(trial["budget_cents"])
            ):
                raise TikHubBlocked("budget_exhausted")

    def _pre_send_check(self) -> None:
        if callable(self.should_stop) and self.should_stop():
            raise TikHubBlocked("stopped")
        if RiskGuard(self.context).walled():
            raise TikHubBlocked("risk_wall")
        if self.max_requests is not None and self.requests_made >= int(self.max_requests):
            raise TikHubBlocked("request_limit_reached")
        trial = self._trial_setting()
        try:
            outbound = self.gate.outbound_count()
        except GateError:
            raise TikHubBlocked("egress_state_abnormal") from None
        if trial is not None:
            if outbound >= int(trial["max_requests"]):
                raise TikHubBlocked("request_limit_reached")
            snapshot = self.gate.budget.snapshot()
            if snapshot.get("abnormal"):
                raise TikHubBlocked("budget_state_abnormal")
            if (
                int(snapshot["spent"]) + int(snapshot["reserved"])
                > int(trial["budget_cents"])
            ):
                raise TikHubBlocked("budget_exhausted")

    def _post_wait_check(self) -> None:
        if callable(self.should_stop) and self.should_stop():
            raise TikHubBlocked("stopped")
        if RiskGuard(self.context).walled():
            raise TikHubBlocked("risk_wall")

    def _settle(self, reservation_id: str) -> int:
        amount = int(self.gate.budget.settle(reservation_id))
        self.billable_requests += 1
        self.cost_cents += amount
        return amount

    def _request(self, path: str, params: dict) -> dict:
        try:
            return self._request_inner(path, params)
        except TikHubRequestError as error:
            if not error.stage:
                error.stage = {
                    SEARCH_PATH: "search",
                    DETAIL_PATH: "detail",
                    COMMENTS_PATH: "comments",
                }.get(path, "")
            raise

    def _request_inner(self, path: str, params: dict) -> dict:
        if path not in ALLOWED_PATHS:
            raise TikHubRequestError("path_forbidden")
        headers = {
            "Authorization": "Bearer " + self.config.api_key,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        attempts = self.max_retries + 1
        last_reason = "transient_failed"
        with self._request_lock:
            if self.max_requests is not None and int(self.max_requests) <= 0:
                raise TikHubBlocked("request_limit_reached")
            for attempt in range(attempts):
                self._check_before_attempt()
                if self.max_requests is not None and self.requests_made >= int(
                    self.max_requests
                ):
                    raise TikHubBlocked("request_limit_reached")
                trial = self._trial_setting()
                max_outbound = (
                    int(trial["max_requests"]) if trial is not None else None
                )
                max_committed = (
                    int(trial["budget_cents"]) if trial is not None else None
                )
                holder: dict = {}
                transport_error = False
                result = None
                try:
                    with self.gate.guard_send(
                        paid=True,
                        amount=self.config.cost_cents,
                        pre_send=self._pre_send_check,
                        post_wait_check=self._post_wait_check,
                        max_outbound=max_outbound,
                        max_committed=max_committed,
                    ) as reservation:
                        holder["reservation"] = reservation
                        self.requests_made += 1
                        try:
                            result = self.transport.get(
                                path, dict(params), headers, self.config.timeout_s
                            )
                        except Exception:
                            transport_error = True
                except EgressBlocked:
                    if callable(self.should_stop) and self.should_stop():
                        raise TikHubBlocked("stopped") from None
                    raise TikHubBlocked("egress_closed") from None
                except BudgetExceeded as error:
                    if "abnormal" in str(error):
                        raise TikHubBlocked("budget_state_abnormal") from None
                    raise TikHubBlocked("budget_exhausted") from None
                except EgressLimitExceeded:
                    raise TikHubBlocked("request_limit_reached") from None
                except GateError:
                    raise TikHubBlocked("egress_state_abnormal") from None
                reservation = holder.get("reservation")
                if transport_error:
                    # The request may have reached the provider: bill the attempt.
                    if reservation is not None:
                        self._settle(reservation)
                    self.failed_requests += 1
                    last_reason = "transport_error"
                    if attempt + 1 < attempts:
                        if self.retry_backoff_s > 0:
                            self._sleep(self.retry_backoff_s)
                            if callable(self.should_stop) and self.should_stop():
                                raise TikHubBlocked("stopped")
                        continue
                    self.last_failure = last_reason
                    raise TikHubRequestError(last_reason, retryable=False) from None
                if not isinstance(result, dict):
                    if reservation is not None:
                        self._settle(reservation)
                    self.failed_requests += 1
                    last_reason = "transport_error"
                    if attempt + 1 < attempts:
                        if self.retry_backoff_s > 0:
                            self._sleep(self.retry_backoff_s)
                            if callable(self.should_stop) and self.should_stop():
                                raise TikHubBlocked("stopped")
                        continue
                    self.last_failure = last_reason
                    raise TikHubRequestError(last_reason, retryable=False)
                raw_status = result.get("status")
                try:
                    status = int(raw_status or 0)
                except (TypeError, ValueError):
                    status = 0
                payload = result.get("json")
                error = result.get("error")
                check_payload = payload
                if (
                    path == DETAIL_PATH
                    and isinstance(payload, dict)
                    and isinstance(payload.get("error"), str)
                    and not payload["error"].strip()
                ):
                    check_payload = {**payload, "error": None}
                business_error = (
                    _business_error(check_payload)
                    if 200 <= status < 300 and isinstance(payload, dict) and not error
                    else None
                )
                if (
                    business_error is None
                    and 200 <= status < 300
                    and isinstance(payload, dict)
                    and not error
                    and path in (DETAIL_PATH, COMMENTS_PATH)
                ):
                    route_failure = (
                        "detail_business_failed"
                        if path == DETAIL_PATH
                        else "comment_business_failed"
                    )
                    root_code = payload.get("code")
                    root_ok = (
                        isinstance(root_code, int)
                        and not isinstance(root_code, bool)
                        and root_code == 200
                    ) or (
                        isinstance(root_code, str)
                        and root_code.strip() == "200"
                    )
                    if not root_ok:
                        business_error = route_failure
                    else:
                        data_envelope = payload.get("data")
                        if (
                            isinstance(data_envelope, dict)
                            and "code" in data_envelope
                        ):
                            data_code = data_envelope.get("code")
                            data_ok = (
                                isinstance(data_code, int)
                                and not isinstance(data_code, bool)
                                and data_code == 0
                            ) or (
                                isinstance(data_code, str)
                                and data_code.strip() == "0"
                            )
                            if not data_ok:
                                business_error = route_failure
                explicit_failed = bool(
                    200 <= status < 300
                    and isinstance(payload, dict)
                    and not error
                    and _explicit_business_failed(payload)
                )
                if (
                    explicit_failed
                    and path == SEARCH_PATH
                    and "data" in payload
                    and payload.get("data") is None
                    and not _explicit_failed_marker_node(payload)
                ):
                    # Search classifies the pure missing-data shape as a
                    # structural search failure before success accounting.
                    explicit_failed = False
                if (
                    explicit_failed
                    and path == DETAIL_PATH
                    and _detail_empty_envelope(payload)
                ):
                    explicit_failed = False
                if business_error is None and explicit_failed:
                    business_error = {
                        SEARCH_PATH: "search_business_failed",
                        DETAIL_PATH: "detail_business_failed",
                        COMMENTS_PATH: "comment_business_failed",
                    }.get(path, "business_failed")
                if (
                    200 <= status < 300
                    and not error
                    and business_error is None
                    and (path == SEARCH_PATH or isinstance(payload, dict))
                ):
                    if path == SEARCH_PATH:
                        _items, structure_error = search_items_from_payload(
                            payload
                        )
                        if structure_error is not None:
                            if reservation is not None:
                                self._settle(reservation)
                            self.failed_requests += 1
                            self.last_failure = "search_unparseable"
                            raise TikHubRequestError(
                                "search_unparseable",
                                retryable=False,
                                http_status=status,
                                fatal=True,
                            )
                    if reservation is not None:
                        self._settle(reservation)
                    self.success_requests += 1
                    return payload
                # Any attempt that reached the transport is conservatively billed;
                # retries each reserve and settle separately, so budget cannot grow
                # past its cap on failures, timeouts or ambiguous responses.
                if reservation is not None:
                    self._settle(reservation)
                self.failed_requests += 1
                if business_error is not None:
                    self.last_failure = business_error
                    raise TikHubRequestError(
                        business_error,
                        retryable=False,
                        http_status=status,
                        fatal=True,
                    )
                matched_retryable_400 = False
                if status == 400:
                    matched_retryable_400 = _is_retryable_upstream_400(payload)
                    self._record_http400_diag(
                        path, payload, matched_retryable_400
                    )
                if 400 <= status < 500 and not error:
                    if status == 400 and matched_retryable_400:
                        self.last_failure = "http_400_upstream_retryable"
                        raise TikHubRequestError(
                            "http_400_upstream_retryable",
                            retryable=False,
                            http_status=400,
                            fatal=False,
                        )
                    if status in (401, 403):
                        self.last_failure = "auth_failed"
                        raise TikHubRequestError(
                            "auth_failed",
                            retryable=False,
                            http_status=status,
                            fatal=True,
                        )
                    if status == 429:
                        self.last_failure = "rate_limited"
                        raise TikHubRequestError(
                            "rate_limited",
                            retryable=False,
                            http_status=status,
                            fatal=True,
                        )
                    if status == 404:
                        self.last_failure = "not_found"
                        raise TikHubRequestError(
                            "not_found", retryable=False, http_status=status
                        )
                    self.last_failure = "http_%d" % status
                    raise TikHubRequestError(
                        self.last_failure, retryable=False, http_status=status
                    )
                if 300 <= status < 400:
                    self.last_failure = "redirect_forbidden"
                    raise TikHubRequestError(
                        "redirect_forbidden",
                        retryable=False,
                        http_status=status,
                        fatal=True,
                    )
                if error == "redirect_forbidden":
                    self.last_failure = "redirect_forbidden"
                    raise TikHubRequestError(
                        "redirect_forbidden",
                        retryable=False,
                        http_status=status,
                        fatal=True,
                    )
                if status >= 500:
                    last_reason = "http_%d" % status
                elif error == "invalid_json":
                    last_reason = "invalid_json"
                elif error == "timeout":
                    last_reason = "timeout"
                elif error:
                    last_reason = str(error)[:32]
                else:
                    last_reason = "transient_failed"
                if attempt + 1 < attempts:
                    if self.retry_backoff_s > 0:
                        self._sleep(self.retry_backoff_s)
                        if callable(self.should_stop) and self.should_stop():
                            raise TikHubBlocked("stopped")
                    continue
                self.last_failure = last_reason
                raise TikHubRequestError(last_reason, retryable=False)
            raise TikHubRequestError(last_reason or "transient_failed")

    def search_notes(
        self, keyword: str, *, page: int = 1, sort_type: str = "general"
    ) -> list[dict]:
        self.last_search_stats = {
            "raw_items": 0,
            "confirmed": 0,
            "conflict_or_non_note": 0,
            "pending": 0,
            "duplicates": 0,
            "cache_hit": False,
            "raw_distribution_known": False,
        }
        if not isinstance(keyword, str):
            raise TikHubRequestError("keyword_invalid")
        cleaned = "".join(ch for ch in keyword if ord(ch) >= 32 and ch not in "|").strip()
        if not cleaned or len(cleaned) > 64:
            raise TikHubRequestError("keyword_invalid")
        if sort_type != "general":
            raise TikHubRequestError("sort_type_invalid")
        if isinstance(page, bool) or not isinstance(page, int) or page != 1:
            raise TikHubRequestError("page_invalid")
        cache_state = None
        if self._cache is not None:
            # Validate the cache (ownership, shape, task binding) before any
            # paid request, even when the caller asked for an explicit refresh.
            cache_state = self._cache.load_state()
            if not self.refresh:
                cached = self._cache.cached_search(cleaned, cache_state)
                if cached is not None:
                    if (
                        cache_state.get("validated_queries_version")
                        != SEARCH_IDENTITY_VERSION
                        or cleaned not in set(
                            cache_state.get("validated_queries") or []
                        )
                    ):
                        self.last_failure = "search_cache_unvalidated"
                        raise TikHubRequestError(
                            "search_cache_unvalidated", fatal=True
                        )
                    self.reused_searches += 1
                    cached = _prioritize_image_notes(cached)
                    self.last_search_stats = {
                        "raw_items": None,
                        "confirmed": len(cached),
                        "conflict_or_non_note": None,
                        "pending": None,
                        "duplicates": None,
                        "cache_hit": True,
                        "raw_distribution_known": False,
                    }
                    return cached
            self._cache.ensure_writable()
        payload = self._request(
            SEARCH_PATH,
            {"keyword": cleaned, "page": page, "sort_type": "general"},
        )
        items, structure_error = search_items_from_payload(payload)
        if structure_error is not None or not isinstance(items, list):
            raise TikHubRequestError(
                "search_unparseable",
                retryable=False,
                http_status=200,
                fatal=True,
                stage="search",
            )
        raw_notes, selection_stats = extract_notes_from_items_with_stats(items)
        self.last_search_stats = {
            **selection_stats,
            "cache_hit": False,
            "raw_distribution_known": True,
        }
        notes = []
        for item in raw_notes:
            try:
                notes.append(_sanitize_note(item))
            except (TypeError, ValueError):
                raise TikHubRequestError("search_unparseable", fatal=True, stage="search") from None
        notes = _prioritize_image_notes(notes)
        if self._cache is not None:
            self._cache.store_search(cleaned, notes)
        return notes

    def fetch_note(
        self, note_id: str, *, include_comments: bool = True, comment_limit: int = 20
    ) -> dict:
        note_id = validate_note_id(note_id)
        try:
            limit = int(comment_limit)
        except (TypeError, ValueError):
            limit = 20
        limit = max(0, min(limit, 100))
        if not include_comments:
            limit = 0
        cache_state = None
        entry = None
        if self._cache is not None:
            cache_state = self._cache.load_state()
            if not self.refresh:
                entry = self._cache.cached_note(note_id, cache_state)
        if entry is not None and isinstance(entry.get("note"), dict):
            note = _copy(entry["note"])
            if note.get("note_id") != note_id:
                raise TikHubRequestError("cache_state_abnormal", fatal=True)
            self.reused_details += 1
        else:
            if self._cache is not None:
                self._cache.ensure_writable()
            detail_payload = self._request(DETAIL_PATH, {"note_id": note_id})
            try:
                extracted, redacted_diag = inspect_app_v2_note_detail(
                    detail_payload, note_id
                )
            except ValueError as error:
                reason = str(error) or "detail_unparseable"
                if reason != "note_identity_mismatch":
                    reason = "detail_unparseable"
                raise TikHubRequestError(reason, fatal=True, stage="detail") from None
            if extracted is None:
                self._record_detail_unparseable(redacted_diag)
                if redacted_diag.get("reject_step") == "inner_empty_list":
                    raise TikHubRequestError(
                        "detail_empty",
                        retryable=False,
                        http_status=200,
                        fatal=False,
                        stage="detail",
                    )
                raise TikHubRequestError("detail_unparseable", fatal=True, stage="detail")
            if (
                extracted.get("note_id") != note_id
                or declared_note_id(extracted) not in (None, note_id)
            ):
                raise TikHubRequestError("note_identity_mismatch", fatal=True, stage="detail")
            try:
                note = _sanitize_note(extracted)
            except (TypeError, ValueError):
                raise TikHubRequestError("detail_unparseable", fatal=True, stage="detail") from None
            if note["note_id"] != note_id:
                raise TikHubRequestError("note_identity_mismatch", fatal=True, stage="detail")
            entry = {
                "note": _copy(note),
                "comments": [],
                "comments_state": "disabled",
            }
            if self._cache is not None:
                self._cache.store_detail(
                    note_id,
                    note,
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                )
        if not include_comments or limit <= 0:
            return {"note": note, "comments": []}
        if entry is not None and entry.get("comments_state") == "ok":
            comments = list(entry.get("comments") or [])
            self.reused_comments += 1
            return {"note": note, "comments": comments[:limit]}
        if entry is not None:
            self.comment_backfills += 1
        try:
            if self._cache is not None:
                self._cache.ensure_writable()
            comment_payload = self._request(
                COMMENTS_PATH,
                {"note_id": note_id, "cursor": "", "index": 0},
            )
            if not isinstance(comment_payload, dict) or "data" not in comment_payload:
                raise TikHubRequestError("comment_unparseable", fatal=True, stage="comments")
            comment_data = comment_payload.get("data")
            try:
                selected_comments = comment_items_from_payload(comment_payload)
            except ValueError:
                raise TikHubRequestError("comment_unparseable", fatal=True, stage="comments") from None
            comment_ids = _declared_note_ids(comment_payload)
            comment_ids = set(comment_ids) | _declared_note_ids(comment_data)
            inner_comment_data = (
                comment_data.get("data")
                if isinstance(comment_data, dict)
                else None
            )
            if isinstance(inner_comment_data, dict):
                comment_ids = set(comment_ids) | _declared_note_ids(
                    inner_comment_data
                )
            if any(value != note_id for value in comment_ids):
                raise TikHubRequestError(
                    "comment_identity_mismatch", fatal=True, stage="comments"
                )
            api_comments = []
            for comment_entry in selected_comments:
                if not isinstance(comment_entry, dict):
                    raise TikHubRequestError("comment_unparseable", fatal=True, stage="comments")
                entry_ids = declared_note_ids(comment_entry)
                if any(value != note_id for value in entry_ids):
                    raise TikHubRequestError(
                        "comment_identity_mismatch", fatal=True, stage="comments"
                    )
                identity_values = set()
                for key in ("comment_id", "commentId", "id", "cid"):
                    if key not in comment_entry:
                        continue
                    value = comment_entry.get(key)
                    if isinstance(value, bool) or value is None:
                        continue
                    if isinstance(value, (str, int)):
                        cleaned_id = str(value).strip()
                        if cleaned_id:
                            if cleaned_id.casefold().startswith("comment-"):
                                cleaned_id = cleaned_id[len("comment-") :]
                            identity_values.add(cleaned_id)
                    else:
                        raise TikHubRequestError(
                            "comment_unparseable", fatal=True, stage="comments"
                        )
                if len(identity_values) > 1:
                    raise TikHubRequestError(
                        "comment_identity_mismatch", fatal=True, stage="comments"
                    )
                minimal = minimal_comment_mapping(
                    comment_entry, note_id=note_id
                )
                if minimal is None:
                    raise TikHubRequestError(
                        "comment_unparseable", fatal=True, stage="comments"
                    )
                api_comments.append(minimal)
            authorized_comments = list(api_comments)[:limit]
            if self._cache is not None:
                self._cache.store_comments(note_id, authorized_comments, "ok")
            return {"note": note, "comments": authorized_comments}
        except TikHubBlocked as blocked:
            if blocked.reason == "budget_exhausted":
                if self._cache is not None:
                    self._cache.store_comments(
                        note_id, [], "budget_exhausted", "budget_exhausted"
                    )
                return {
                    "note": note,
                    "comments": [],
                    "_comments_blocked": "budget_exhausted",
                }
            raise
        except TikHubRequestError as error:
            if error.reason in (
                "auth_failed",
                "rate_limited",
                "redirect_forbidden",
                "comment_business_failed",
                "comment_identity_mismatch",
                "comment_unparseable",
                "api_error",
                "cache_state_abnormal",
            ):
                if self._cache is not None:
                    try:
                        self._cache.store_comments(
                            note_id, [], "error", error.reason
                        )
                    except Exception:
                        pass
                raise
            # The paid detail stays usable; comment failure is a technical
            # failure surfaced to the caller and retried as a backfill later.
            if self._cache is not None:
                self._cache.store_comments(
                    note_id, [], "error", error.reason
                )
            failed_note = dict(note)
            failed_note["_comment_error"] = True
            return {"note": failed_note, "comments": []}

    def _record_detail_unparseable(self, redacted_diag: dict) -> None:
        context = getattr(self, "context", None)
        if context is None:
            return
        base_dir = getattr(context, "base_dir", None)
        if base_dir is None:
            return
        diag = dict(redacted_diag) if isinstance(redacted_diag, dict) else {}
        diag["stage"] = "detail"
        diag["http_status"] = 200
        diag["recorded_at"] = datetime.now().astimezone().isoformat(
            timespec="seconds"
        )
        try:
            _atomic_write_json(
                Path(base_dir) / "run" / UNPARSEABLE_DIAG_FILENAME,
                diag,
            )
        except OSError:
            pass

    def _record_http400_diag(
        self, path: str, payload, matched_retryable: bool
    ) -> None:
        context = getattr(self, "context", None)
        if context is None:
            return
        base_dir = getattr(context, "base_dir", None)
        if base_dir is None:
            return
        stage = {
            SEARCH_PATH: "search",
            DETAIL_PATH: "detail",
            COMMENTS_PATH: "comments",
        }.get(path, "unknown")
        is_dict = isinstance(payload, dict)
        diag = {
            "stage": stage,
            "http_status": 400,
            "is_json": is_dict,
            "root_keys": _http400_root_keys(payload),
            "detail_is_dict": is_dict
            and isinstance(payload.get("detail"), dict),
            "data_is_dict": is_dict
            and isinstance(payload.get("data"), dict),
            "matched_retryable_400": bool(matched_retryable),
            "recorded_at": datetime.now().astimezone().isoformat(
                timespec="seconds"
            ),
        }
        try:
            _atomic_write_json(
                Path(base_dir) / "run" / HTTP400_DIAG_FILENAME,
                diag,
            )
        except OSError:
            pass

    def to_records(
        self,
        note: dict,
        comments,
        *,
        collected_at=None,
        include_comments: bool = True,
        comment_limit: int = 20,
    ) -> list[dict]:
        record = build_post_record(
            self.driver_id,
            note,
            collected_at=collected_at,
            observation_prefix="tikhub",
        )
        records = [record]
        if include_comments:
            records.extend(
                build_comment_records(
                    self.driver_id,
                    note["note_id"],
                    comments or [],
                    note_author_id=note.get("author_id"),
                    collected_at=collected_at,
                    limit=comment_limit,
                )
            )
        return records


def platform_name() -> str:
    return PLATFORM


def status(context) -> dict:
    return tikhub_status(context)


def build_source(
    context,
    *,
    exec_fn=None,
    ocr_fn=None,
    should_stop=None,
    max_requests=None,
    transport=None,
    max_retries=0,
    retry_backoff_s=0.2,
    refresh=False,
):
    del exec_fn, ocr_fn
    config = TikHubConfig.from_workspace(context)
    return TikHubDriver(
        context,
        config,
        transport=transport,
        should_stop=should_stop,
        max_requests=max_requests,
        max_retries=max_retries,
        retry_backoff_s=retry_backoff_s,
        refresh=refresh,
    )


def verify_source(context, source_id: str, expected: dict, *, exec_fn=None) -> dict:
    del context, source_id, expected, exec_fn
    return {
        "ok": False,
        "status": "not_applicable",
        "reason": "source_not_supported",
    }


def reconcile_startup(context) -> int:
    return reconcile_on_startup(context)
