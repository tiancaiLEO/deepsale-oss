"""Tier 1 Feishu Card 2.0 sink, card builder and card update helper.

The sink talks only through an injectable ``opener`` so every test is offline
and deterministic. Message cards carry the workspace/client/delivery binding on
every button, and every business rejection (including HTTP 200 with a non-zero
Feishu code) is a failed sink outcome instead of a false success.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from urllib.parse import quote

from ..workspace import WorkspaceError
from . import AMBIGUOUS, FAILED, SUCCESS, SinkResult
from . import config as sinks_config

FEISHU_API_BASE = "https://open.feishu.cn"
CARD_UPDATE_VALID_DAYS = 14

_EXPIRED_UPDATE_CODES = frozenset(
    {
        230001,
        230002,
        230011,
        230020,
        230025,
        230099,
    }
)

_REPLY_STATUS = {
    "A": ("已联系", "orange"),
    "B": ("未联系", "grey"),
    "C": ("不感兴趣", "grey"),
    "D": ("已成单", "green"),
}
_STATE_TO_REPLY = {
    "contacted": "A",
    "not_contacted": "B",
    "not_interested": "C",
    "deal": "D",
}


class FeishuError(RuntimeError):
    def __init__(self, code: str, *, ambiguous: bool = False) -> None:
        self.code = code
        self.ambiguous = ambiguous
        super().__init__(code)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _direct_opener():
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect()
    ).open


def _call(
    opener,
    method: str,
    url: str,
    *,
    headers: dict | None = None,
    payload: dict | None = None,
    timeout: float = 10.0,
) -> tuple[int | None, dict | None, str | None]:
    """Return (http_status, parsed_json, transport_error)."""
    data = None
    request_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    selected = opener if opener is not None else _direct_opener()
    response = None
    try:
        try:
            response = selected(request, timeout=timeout)
        except TypeError:
            response = selected(request)
    except (TimeoutError, socket.timeout):
        return None, None, "timeout"
    except urllib.error.HTTPError as error:
        response = error
    except Exception:
        return None, None, "transport_failed"
    status = None
    try:
        status = getattr(response, "status", None)
        if status is None:
            try:
                status = response.getcode()
            except Exception:
                status = None
        if isinstance(getattr(response, "code", None), int) and status is None:
            status = response.code
        if isinstance(status, int) and 300 <= status < 400:
            return status, None, "redirect_forbidden"
        try:
            raw = response.read()
        except (TimeoutError, socket.timeout):
            return status, None, "timeout"
        except Exception:
            return status, None, "invalid_response"
    finally:
        closer = getattr(response, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", "replace")
    elif isinstance(raw, str):
        text = raw
    else:
        return status, None, "invalid_response"
    try:
        parsed = json.loads(text) if text.strip() else {}
    except (TypeError, ValueError):
        return status, None, "invalid_json"
    if not isinstance(parsed, dict):
        return status, None, "invalid_json"
    return status, parsed, None


def _business_code(data: dict | None) -> int | None:
    if not isinstance(data, dict):
        return None
    for key in ("code", "StatusCode"):
        value = data.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value.strip())
    return None


def fetch_tenant_access_token(
    app_id: str,
    app_secret: str,
    *,
    opener=None,
    base_url: str = FEISHU_API_BASE,
    timeout: float = 10.0,
) -> str:
    if not isinstance(app_id, str) or not app_id.strip():
        raise FeishuError("feishu_app_id_missing")
    if not isinstance(app_secret, str) or not app_secret.strip():
        raise FeishuError("feishu_app_secret_missing")
    status, data, error = _call(
        opener,
        "POST",
        base_url.rstrip("/") + "/open-apis/auth/v3/tenant_access_token/internal",
        payload={"app_id": app_id.strip(), "app_secret": app_secret.strip()},
        timeout=timeout,
    )
    if error == "timeout":
        raise FeishuError("feishu_token_timeout", ambiguous=True)
    if error:
        raise FeishuError("feishu_token_%s" % error, ambiguous=error == "transport_failed")
    code = _business_code(data)
    if status == 200 and code == 0 and isinstance(data, dict):
        bearer_value = data.get("tenant_access_token") or data.get("app_access_token")
        if isinstance(bearer_value, str) and bearer_value.strip():
            return bearer_value.strip()
    if code is not None and code != 0:
        raise FeishuError("feishu_token_code_%d" % code)
    raise FeishuError("feishu_token_http_%s" % status)


def _extract_copy(payload: dict) -> dict:
    if not isinstance(payload, dict):
        return {}
    nested = payload.get("card_copy")
    if isinstance(nested, dict):
        return nested
    nested = payload.get("copy")
    if isinstance(nested, dict):
        return nested
    nested = payload.get("card_snapshot")
    if isinstance(nested, dict):
        return nested.get("card_copy") if isinstance(nested.get("card_copy"), dict) else nested
    return payload


def _status_for(reply: str | None, state: str | None) -> tuple[str, str]:
    key = None
    if isinstance(reply, str) and reply.strip():
        key = reply.strip().upper()
    elif isinstance(state, str) and state.strip():
        key = _STATE_TO_REPLY.get(state.strip().casefold())
    if key in _REPLY_STATUS:
        return _REPLY_STATUS[key]
    return "待反馈", "blue"


def _button(
    label: str,
    button_type: str,
    reply: str,
    base_value: dict,
) -> dict:
    value = dict(base_value)
    value["reply"] = reply
    return {
        "tag": "button",
        "type": button_type,
        "text": {"tag": "plain_text", "content": label},
        "behaviors": [{"type": "callback", "value": value}],
    }


def _button_row(buttons: list[dict]) -> dict:
    columns = []
    for button in buttons:
        columns.append(
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "vertical_align": "center",
                "elements": [button],
            }
        )
    return {"tag": "column_set", "flex_mode": "none", "columns": columns}


def build_feishu_card(
    card_copy: dict,
    *,
    workspace_id: str = "",
    client_id: str = "",
    delivery_id="",
    lead_code: str | None = None,
    content_revision: str | None = None,
    message_id: str | None = None,
    batch_id: str | None = None,
    reply: str | None = None,
    state: str | None = None,
    operator_id: str | None = None,
    updated_at: str | None = None,
    status: str | None = None,
) -> dict:
    copy = card_copy if isinstance(card_copy, dict) else {}
    chosen_lead = lead_code or copy.get("lead_code") or ""
    revision = content_revision if content_revision is not None else copy.get("content_revision")
    chosen_reply = reply
    if chosen_reply is None and isinstance(status, str) and status in _REPLY_STATUS:
        chosen_reply = status
    status_label, template = _status_for(chosen_reply, state)
    platform_label = str(copy.get("platform_label") or "未知平台")
    title = str(copy.get("title") or copy.get("lead_code") or "线索")
    value_headline = str(copy.get("value_headline") or "")
    post_summary = str(copy.get("post_summary") or "")
    status_line = "**状态**：%s" % status_label
    if isinstance(operator_id, str) and operator_id.strip():
        status_line += " · 操作人：%s" % operator_id.strip()
    if isinstance(updated_at, str) and updated_at.strip():
        status_line += " · 更新：%s" % updated_at.strip()
    summary_lines = [status_line]
    summary_lines.append("### %s · %s" % (chosen_lead, title))
    if value_headline:
        summary_lines.append("**%s**" % value_headline)
    if post_summary:
        summary_lines.append(post_summary)
    info_lines = [
        "**平台**：%s" % platform_label,
        "**服务**：%s" % str(copy.get("service_label") or "未标注"),
        "**谁**：%s" % str(copy.get("who") or ""),
        "**要什么**：%s" % str(copy.get("what") or ""),
        "**建议打法**：%s" % str(copy.get("approach") or ""),
        "**%s**：%s"
        % (
            str(copy.get("first_touch_label") or "首触达话术"),
            str(copy.get("first_touch") or ""),
        ),
    ]
    if copy.get("supports_comment") and str(copy.get("comment") or "").strip():
        info_lines.append(
            "**%s**：%s"
            % (
                str(copy.get("comment_label") or "评论"),
                str(copy.get("comment") or ""),
            )
        )
    source_url = str(copy.get("source_url") or "").strip()
    source_link_label = str(copy.get("source_link_label") or "打开原文")
    if source_url:
        info_lines.append("**原文**：[%s](%s)" % (source_link_label, source_url))
    else:
        info_lines.append("**原文**：%s" % str(copy.get("source_link_text") or "原文链接不可用"))
    scope_workspace = str(workspace_id)
    base_value = {
        "workspace_id": scope_workspace,
        "client_id": client_id,
        "delivery_id": delivery_id,
        "lead_code": chosen_lead,
        "reply": "",
        "content_revision": revision,
        "message_id": message_id,
        "batch_id": batch_id,
    }
    row_one = _button_row(
        [
            _button("A 已联系", "primary", "A", base_value),
            _button("B 未联系", "default", "B", base_value),
        ]
    )
    row_two = _button_row(
        [
            _button("C 不感兴趣", "danger", "C", base_value),
            _button("D 已成单", "primary", "D", base_value),
        ]
    )
    return {
        "schema": "2.0",
        "config": {"wide_screen_mode": True, "update_multi": True},
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "DeepSale 执行反馈卡 · %s" % platform_label,
            },
            "template": template,
        },
        "body": {
            "elements": [
                {"tag": "markdown", "content": "\n".join(summary_lines)},
                {"tag": "markdown", "content": "\n".join(info_lines)},
                {"tag": "hr"},
                row_one,
                row_two,
            ]
        },
    }


def _card_from_payload(payload: dict) -> tuple[dict, str]:
    copy = _extract_copy(payload)
    card = build_feishu_card(
        copy,
        workspace_id=str(payload.get("workspace_id") or ""),
        client_id=str(payload.get("client_id") or ""),
        delivery_id=payload.get("delivery_id") or payload.get("delivery_ref") or "",
        lead_code=payload.get("lead_code") or copy.get("lead_code"),
        content_revision=payload.get("content_revision") or copy.get("content_revision"),
        message_id=payload.get("message_id"),
        batch_id=payload.get("batch_id"),
        reply=payload.get("reply"),
        state=payload.get("state"),
        operator_id=payload.get("operator_id"),
        updated_at=payload.get("updated_at"),
    )
    return card, str(copy.get("material_hash") or payload.get("card_material_hash") or "")


class FeishuCardSink:
    """Tier 1 Feishu bot sink; supports an injected offline HTTP opener."""

    def __init__(
        self,
        app_id: str,
        app_secret: str,
        chat_id: str,
        *,
        opener=None,
        base_url: str = FEISHU_API_BASE,
        timeout: float = 10.0,
    ) -> None:
        self.app_id = app_id or ""
        self.app_secret = app_secret or ""
        self.chat_id = chat_id or ""
        self.opener = opener
        self.base_url = base_url or FEISHU_API_BASE
        self.timeout = timeout

    def deliver(self, payload: dict, target: str) -> SinkResult:
        del target
        if not self.chat_id:
            return SinkResult(FAILED, "feishu_chat_id_missing")
        try:
            bearer_value = fetch_tenant_access_token(
                self.app_id,
                self.app_secret,
                opener=self.opener,
                base_url=self.base_url,
                timeout=self.timeout,
            )
        except FeishuError as error:
            return SinkResult(
                AMBIGUOUS if error.ambiguous else FAILED,
                error.code,
            )
        card, _material = _card_from_payload(payload)
        status, data, error = _call(
            self.opener,
            "POST",
            self.base_url.rstrip("/") + "/open-apis/im/v1/messages?receive_id_type=chat_id",
            headers={"Authorization": "Bearer " + bearer_value},
            payload={
                "receive_id": self.chat_id,
                "msg_type": "interactive",
                "content": json.dumps(card, ensure_ascii=False),
            },
            timeout=self.timeout,
        )
        if error == "timeout":
            return SinkResult(AMBIGUOUS, "feishu_send_timeout", chat_id=self.chat_id)
        if error:
            return SinkResult(
                AMBIGUOUS if error in ("transport_failed", "invalid_response") else FAILED,
                "feishu_send_%s" % error,
                chat_id=self.chat_id,
            )
        code = _business_code(data)
        if status == 200 and code == 0:
            message_id = None
            if isinstance(data, dict):
                body = data.get("data") if isinstance(data.get("data"), dict) else data
                message_id = body.get("message_id")
            return SinkResult(
                SUCCESS,
                "",
                external_id=str(message_id) if message_id else None,
                chat_id=self.chat_id,
            )
        if status == 200 and code is not None and code != 0:
            return SinkResult(FAILED, "feishu_code_%d" % code, chat_id=self.chat_id)
        if status is not None and status >= 400:
            return SinkResult(FAILED, "feishu_http_%s" % status, chat_id=self.chat_id)
        return SinkResult(FAILED, "feishu_send_failed", chat_id=self.chat_id)

    def send_test_card(self, *, opener=None) -> dict:
        return send_test_card(
            self.app_id,
            self.app_secret,
            self.chat_id,
            opener=opener if opener is not None else self.opener,
            base_url=self.base_url,
            timeout=self.timeout,
        )

    def list_chats(self, *, opener=None) -> dict:
        return list_bot_chats(
            self.app_id,
            self.app_secret,
            opener=opener if opener is not None else self.opener,
            base_url=self.base_url,
            timeout=self.timeout,
        )

    def send_text(self, text: str, *, opener=None) -> dict:
        return send_text_message(
            self.app_id,
            self.app_secret,
            self.chat_id,
            text,
            opener=opener if opener is not None else self.opener,
            base_url=self.base_url,
            timeout=self.timeout,
        )


def _parse_time(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.astimezone()
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.astimezone()


def patch_card_message(
    app_id: str,
    app_secret: str,
    message_id: str,
    card: dict,
    *,
    opener=None,
    delivered_at=None,
    created_at=None,
    sent_at=None,
    now: datetime | None = None,
    base_url: str = FEISHU_API_BASE,
    timeout: float = 10.0,
) -> dict:
    """Best-effort cross-surface card refresh; never raises on expiry/failure."""
    if not isinstance(message_id, str) or not message_id.strip():
        return {
            "synced": False,
            "degraded": True,
            "reason": "feishu_message_id_missing",
        }
    moment = now or datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.astimezone()
    sent_at_value = _parse_time(
        delivered_at
        if delivered_at is not None
        else (created_at if created_at is not None else sent_at)
    )
    if sent_at_value is not None and moment - sent_at_value > timedelta(days=CARD_UPDATE_VALID_DAYS):
        return {
            "synced": False,
            "degraded": True,
            "reason": "feishu_card_update_expired_14d",
        }
    try:
        bearer_value = fetch_tenant_access_token(
            app_id,
            app_secret,
            opener=opener,
            base_url=base_url,
            timeout=timeout,
        )
    except FeishuError as error:
        return {
            "synced": False,
            "degraded": True,
            "reason": error.code,
        }
    status, data, error = _call(
        opener,
        "PATCH",
        base_url.rstrip("/") + "/open-apis/im/v1/messages/%s" % quote(message_id.strip(), safe=""),
        headers={"Authorization": "Bearer " + bearer_value},
        payload={"content": json.dumps(card, ensure_ascii=False)},
        timeout=timeout,
    )
    if error:
        return {
            "synced": False,
            "degraded": True,
            "reason": "feishu_update_%s" % error,
        }
    code = _business_code(data)
    if status == 200 and code == 0:
        return {"synced": True, "degraded": False, "reason": None}
    if code in _EXPIRED_UPDATE_CODES or (
        isinstance(code, int) and code != 0 and "expire" in str(data).casefold()
    ):
        return {
            "synced": False,
            "degraded": True,
            "reason": "feishu_card_update_expired",
        }
    if isinstance(code, int) and code != 0:
        return {
            "synced": False,
            "degraded": True,
            "reason": "feishu_update_rejected_%d" % code,
        }
    return {
        "synced": False,
        "degraded": True,
        "reason": "feishu_update_http_%s" % status,
    }


def build_test_card() -> dict:
    """A pure connectivity card: zero business lead or customer data."""
    return {
        "schema": "2.0",
        "config": {"wide_screen_mode": True, "update_multi": True},
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "DeepSale 连通测试卡片 · 测试卡片",
            },
            "template": "blue",
        },
        "body": {
            "elements": [
                {
                    "tag": "markdown",
                    "content": (
                        "### 测试卡片\n"
                        "这是一张纯连通测试卡片，不包含任何业务线索或客户数据。\n"
                        "看到这张卡片说明当前工作区的应用凭据与会话目标配置连通。"
                    ),
                }
            ]
        },
    }


def send_test_card(
    app_id: str,
    app_secret: str,
    chat_id: str,
    *,
    opener=None,
    base_url: str = FEISHU_API_BASE,
    timeout: float = 10.0,
) -> dict:
    card = build_test_card()
    if not isinstance(chat_id, str) or not chat_id.strip():
        return {
            "ok": False,
            "status": FAILED,
            "detail": "feishu_chat_id_missing",
            "external_id": None,
            "card": card,
        }
    try:
        bearer_value = fetch_tenant_access_token(
            app_id,
            app_secret,
            opener=opener,
            base_url=base_url,
            timeout=timeout,
        )
    except FeishuError as error:
        return {
            "ok": False,
            "status": AMBIGUOUS if error.ambiguous else FAILED,
            "detail": error.code,
            "external_id": None,
            "card": card,
        }
    status, data, error = _call(
        opener,
        "POST",
        base_url.rstrip("/") + "/open-apis/im/v1/messages?receive_id_type=chat_id",
        headers={"Authorization": "Bearer " + bearer_value},
        payload={
            "receive_id": chat_id.strip(),
            "msg_type": "interactive",
            "content": json.dumps(card, ensure_ascii=False),
        },
        timeout=timeout,
    )
    if error:
        return {
            "ok": False,
            "status": AMBIGUOUS if error in ("timeout", "transport_failed") else FAILED,
            "detail": "feishu_send_%s" % error,
            "external_id": None,
            "card": card,
        }
    code = _business_code(data)
    if status == 200 and code == 0:
        body = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else {}
        return {
            "ok": True,
            "status": SUCCESS,
            "detail": "",
            "external_id": body.get("message_id"),
            "message_id": body.get("message_id"),
            "card": card,
        }
    detail = (
        "feishu_code_%d" % code
        if isinstance(code, int) and code != 0
        else "feishu_http_%s" % status
    )
    return {
        "ok": False,
        "status": FAILED,
        "detail": detail,
        "external_id": None,
        "card": card,
    }


def send_text_message(
    app_id: str,
    app_secret: str,
    chat_id: str,
    text: str,
    *,
    opener=None,
    base_url: str = FEISHU_API_BASE,
    timeout: float = 10.0,
) -> dict:
    if not isinstance(chat_id, str) or not chat_id.strip():
        return {"ok": False, "status": FAILED, "detail": "feishu_chat_id_missing"}
    try:
        bearer_value = fetch_tenant_access_token(
            app_id,
            app_secret,
            opener=opener,
            base_url=base_url,
            timeout=timeout,
        )
    except FeishuError as error:
        return {
            "ok": False,
            "status": AMBIGUOUS if error.ambiguous else FAILED,
            "detail": error.code,
        }
    status, data, error = _call(
        opener,
        "POST",
        base_url.rstrip("/") + "/open-apis/im/v1/messages?receive_id_type=chat_id",
        headers={"Authorization": "Bearer " + bearer_value},
        payload={
            "receive_id": chat_id.strip(),
            "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False),
        },
        timeout=timeout,
    )
    if error:
        return {"ok": False, "status": AMBIGUOUS, "detail": "feishu_send_%s" % error}
    code = _business_code(data)
    if status == 200 and code == 0:
        return {"ok": True, "status": SUCCESS, "detail": ""}
    return {
        "ok": False,
        "status": FAILED,
        "detail": "feishu_code_%s" % code if code is not None else "feishu_http_%s" % status,
    }


def list_bot_chats(
    app_id: str,
    app_secret: str,
    *,
    opener=None,
    base_url: str = FEISHU_API_BASE,
    timeout: float = 10.0,
    page_size: int = 50,
) -> dict:
    try:
        bearer_value = fetch_tenant_access_token(
            app_id,
            app_secret,
            opener=opener,
            base_url=base_url,
            timeout=timeout,
        )
    except FeishuError as error:
        return {"ok": False, "error": error.code, "chats": []}
    status, data, error = _call(
        opener,
        "GET",
        base_url.rstrip("/") + "/open-apis/im/v1/chats?page_size=%d" % max(1, min(int(page_size), 100)),
        headers={"Authorization": "Bearer " + bearer_value},
        timeout=timeout,
    )
    if error:
        return {"ok": False, "error": "feishu_chats_%s" % error, "chats": []}
    code = _business_code(data)
    if status != 200 or code != 0:
        return {
            "ok": False,
            "error": "feishu_code_%s" % code if code is not None else "feishu_http_%s" % status,
            "chats": [],
        }
    body = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else data
    items = body.get("items") if isinstance(body, dict) else []
    chats = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        chats.append(
            {
                "chat_id": item.get("chat_id"),
                "name": item.get("name") or "",
                "chat_mode": item.get("chat_mode") or "",
                "chat_type": item.get("chat_type") or "",
                "description": item.get("description") or "",
            }
        )
    return {"ok": True, "chats": chats, "has_more": bool(body.get("has_more")) if isinstance(body, dict) else False}


def sink_from_context(context, *, opener=None) -> FeishuCardSink:
    config = sinks_config.read_sinks_config(context)["feishu"]
    app_id = sinks_config.read_credential(context, sinks_config.FEISHU_APP_ID_KEY)
    app_secret = sinks_config.read_credential(context, sinks_config.FEISHU_APP_SECRET_NAME)
    return FeishuCardSink(
        app_id,
        app_secret,
        str(config.get("chat_id") or ""),
        opener=opener,
    )


__all__ = [
    "FEISHU_API_BASE",
    "CARD_UPDATE_VALID_DAYS",
    "FeishuError",
    "FeishuCardSink",
    "build_feishu_card",
    "build_test_card",
    "fetch_tenant_access_token",
    "patch_card_message",
    "send_test_card",
    "send_text_message",
    "list_bot_chats",
    "sink_from_context",
]
