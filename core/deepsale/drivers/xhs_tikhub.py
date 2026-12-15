"""Optional paid read-only line: TikHub App V2 GET endpoints, fail-closed.

Every request must pass the workspace's ``EgressGate`` and reserve its exact
per-call cost in the workspace's ``BudgetLedger`` *before* the transport is
called. The default gate is closed and the default budget is zero: no request
can be made until a human explicitly opens the gate with a positive budget in
this workspace's settings, a positive API credential exists in this
workspace's ``secrets.env``, and a paid run explicitly selects this source.

The documented unit price for this endpoint family is 0.01 USD per successful
request (1 cent). ``DEEPSALE_TIKHUB_CALL_COST_CENTS`` may raise that ceiling,
but never lower it below one cent. Only the three read-only App V2 GET routes
are reachable, by note id/keyword only; no URL, share link or redirect is
followed. Every attempt that reaches the transport reserves and settles its
own cost before any retry; no failed, timed-out, redirected or ambiguous
attempt is refunded.
"""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from ..adapters.xiaohongshu import (
    PLATFORM,
    XiaohongshuAdapter,
    build_comment_records,
    build_post_record,
    extract_comments_from_payload,
    extract_note_and_comments,
    extract_notes_from_payload,
    validate_note_id,
)
from ..gates import (
    BudgetExceeded,
    EgressBlocked,
    EgressGate,
    GateError,
    RiskGuard,
)

DRIVER_ID = "tikhub-paid"
SOURCE_ID = "tikhub"
API_HOST = "api.tikhub.io"
API_BASE = "https://%s" % API_HOST
SEARCH_PATH = "/api/v1/xiaohongshu/app_v2/search_notes"
DETAIL_PATH = "/api/v1/xiaohongshu/app_v2/get_note_detail"
COMMENTS_PATH = "/api/v1/xiaohongshu/app_v2/get_note_comments"
ALLOWED_PATHS = frozenset({SEARCH_PATH, DETAIL_PATH, COMMENTS_PATH})
DEFAULT_COST_CENTS = 1
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
ABSOLUTE_MAX_REQUESTS = 42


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

    def __init__(self, reason: str, *, retryable: bool = False, http_status: int = 0) -> None:
        self.reason = reason
        self.retryable = bool(retryable)
        self.http_status = int(http_status or 0)
        super().__init__(reason)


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
    reason = None
    status = "ready"
    if budget_abnormal:
        status = "state_abnormal"
        reason = "budget_state_abnormal"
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
    elif available < cost_cents:
        status = "budget_below_unit_cost"
        reason = "budget_below_unit_cost"
    return {
        "id": "tikhub",
        "label": "TikHub 付费线（App V2 只读）",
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
            "available_cents": available,
            "budget_usd": cents_to_usd(budget),
            "spent_usd": cents_to_usd(spent),
            "reserved_usd": cents_to_usd(reserved),
            "available_usd": cents_to_usd(available),
        },
        "endpoints": {
            "mode": "app_v2_get_only",
            "search": "search_notes",
            "detail": "get_note_detail",
            "comments": "get_note_comments",
            "sort_type": "general",
            "pagination_default_pages": 1,
        },
        "limits": {
            "max_requests": ABSOLUTE_MAX_REQUESTS,
            "max_retries_default": 0,
            "pagination": False,
            "planned_budget_usd": cents_to_usd(ABSOLUTE_MAX_REQUESTS * DEFAULT_COST_CENTS),
        },
        "detail": (
            "默认锁闭：需人工显式开闸、选择付费来源、配置本工作区凭据并设置正数预算上限后才会发起请求。"
            if not (status == "ready")
            else "已就绪：仅 App V2 只读 GET，逐请求原子预留并扣减预算。"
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
        return urllib.request.Request(
            url,
            headers=dict(headers or {}),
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
        self._clock = clock or time.monotonic
        self._sleep = sleep_fn or time.sleep
        self.requests_made = 0
        self.billable_requests = 0
        self.success_requests = 0
        self.failed_requests = 0
        self.cost_cents = 0
        self.last_failure = None
        self._request_lock = threading.Lock()

    def __repr__(self) -> str:
        return "TikHubDriver(configured=True, requests_made=%d)" % self.requests_made

    def configure_limits(
        self,
        *,
        max_requests: int | None = None,
        max_retries: int | None = None,
        should_stop=None,
    ) -> None:
        if max_requests is not None:
            self.max_requests = int(max_requests)
        if max_retries is not None:
            self.max_retries = max(0, min(int(max_retries), 3))
        if should_stop is not None:
            self.should_stop = should_stop

    def stats(self) -> dict:
        return {
            "requests_made": self.requests_made,
            "billable_requests": self.billable_requests,
            "success_requests": self.success_requests,
            "failed_requests": self.failed_requests,
            "cost_cents": self.cost_cents,
            "cost_usd": cents_to_usd(self.cost_cents),
        }

    def candidate_id(self, note) -> str | None:
        if not isinstance(note, dict):
            return None
        value = note.get("note_id")
        return value if isinstance(value, str) else None

    def _check_before_attempt(self) -> None:
        if callable(self.should_stop) and self.should_stop():
            raise TikHubBlocked("stopped")
        if RiskGuard(self.context).walled():
            raise TikHubBlocked("risk_wall")
        if self.max_requests is not None and self.requests_made >= int(self.max_requests):
            raise TikHubBlocked("request_limit_reached")
    def _pre_send_check(self) -> None:
        self._check_before_attempt()
        try:
            outbound = self.gate.outbound_count()
        except GateError:
            raise TikHubBlocked("egress_state_abnormal") from None
        if outbound >= ABSOLUTE_MAX_REQUESTS:
            raise TikHubBlocked("request_limit_reached")

    def _settle(self, reservation_id: str) -> int:
        amount = int(self.gate.budget.settle(reservation_id))
        self.billable_requests += 1
        self.cost_cents += amount
        return amount

    def _request(self, path: str, params: dict) -> dict:
        if path not in ALLOWED_PATHS:
            raise TikHubRequestError("path_forbidden")
        headers = {
            "Authorization": "Bearer " + self.config.api_key,
            "Accept": "application/json",
        }
        attempts = self.max_retries + 1
        last_reason = "transient_failed"
        with self._request_lock:
            hard_limit = min(
                int(self.max_requests)
                if self.max_requests is not None
                else ABSOLUTE_MAX_REQUESTS,
                ABSOLUTE_MAX_REQUESTS,
            )
            if hard_limit <= 0:
                raise TikHubBlocked("request_limit_reached")
            for attempt in range(attempts):
                self._check_before_attempt()
                if self.requests_made >= hard_limit:
                    raise TikHubBlocked("request_limit_reached")
                holder: dict = {}
                transport_error = False
                result = None
                try:
                    with self.gate.guard_send(
                        paid=True,
                        amount=self.config.cost_cents,
                        pre_send=self._pre_send_check,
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
                if 200 <= status < 300 and isinstance(payload, dict) and not error:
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
                if 400 <= status < 500 and not error:
                    if status in (401, 403):
                        self.last_failure = "auth_failed"
                        raise TikHubRequestError(
                            "auth_failed", retryable=False, http_status=status
                        )
                    if status == 429:
                        last_reason = "rate_limited"
                        if attempt + 1 < attempts:
                            if self.retry_backoff_s > 0:
                                self._sleep(self.retry_backoff_s)
                                if callable(self.should_stop) and self.should_stop():
                                    raise TikHubBlocked("stopped")
                            continue
                        self.last_failure = last_reason
                        raise TikHubRequestError(
                            last_reason, retryable=False, http_status=status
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
                    )
                if error == "redirect_forbidden":
                    self.last_failure = "redirect_forbidden"
                    raise TikHubRequestError(
                        "redirect_forbidden",
                        retryable=False,
                        http_status=status,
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
        if not isinstance(keyword, str):
            raise TikHubRequestError("keyword_invalid")
        cleaned = "".join(ch for ch in keyword if ord(ch) >= 32 and ch not in "|").strip()
        if not cleaned or len(cleaned) > 64:
            raise TikHubRequestError("keyword_invalid")
        if sort_type != "general":
            raise TikHubRequestError("sort_type_invalid")
        if isinstance(page, bool) or not isinstance(page, int) or page != 1:
            raise TikHubRequestError("page_invalid")
        payload = self._request(
            SEARCH_PATH,
            {"keyword": cleaned, "page": page, "sort_type": "general"},
        )
        return extract_notes_from_payload(payload)

    def fetch_note(
        self, note_id: str, *, include_comments: bool = True, comment_limit: int = 20
    ) -> dict:
        note_id = validate_note_id(note_id)
        detail_payload = self._request(DETAIL_PATH, {"note_id": note_id})
        if not _contains_note_identity(detail_payload, note_id):
            raise TikHubRequestError("note_identity_mismatch")
        note, comments = extract_note_and_comments(detail_payload, note_id)
        if note is None:
            raise TikHubRequestError("detail_unparseable")
        if include_comments:
            try:
                comment_payload = self._request(
                    COMMENTS_PATH,
                    {"note_id": note_id, "cursor": "", "index": 0},
                )
                api_comments = extract_comments_from_payload(comment_payload)
                comments = api_comments
            except TikHubBlocked:
                raise
            except TikHubRequestError as error:
                if error.reason == "auth_failed":
                    raise
                # The parent detail was paid for and is still usable; surface a
                # comment technical failure to the caller via note metadata.
                note = dict(note)
                note["_comment_error"] = True
        note = dict(note)
        note["note_id"] = note_id
        consumed = list(comments or []) if include_comments else []
        if comment_limit:
            consumed = consumed[: int(comment_limit)]
        return {"note": note, "comments": consumed}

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
