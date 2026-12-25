"""Tier 2 WeCom sinks: group-robot webhook and self-built app template card.

Both tiers are offline-testable through an injected opener, and both treat an
HTTP 200 answer whose business ``errcode`` is non-zero as an explicit failure.
Credentials live only in the workspace ``secrets.env`` and never appear in a
result detail or log line.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

from . import AMBIGUOUS, FAILED, SUCCESS, SinkResult
from . import config as sinks_config
from .feishu import _extract_copy

WECOM_API_BASE = "https://qyapi.weixin.qq.com"
WECOM_IP_NOT_TRUSTED_CODE = 60020


class WeComError(RuntimeError):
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
    payload: dict | None = None,
    timeout: float = 10.0,
) -> tuple[int | None, dict | None, str | None]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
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


def _errcode(data: dict | None) -> int | None:
    if not isinstance(data, dict):
        return None
    value = data.get("errcode")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _wecom_error_detail(code: int | None, status: int | None) -> str:
    if code == WECOM_IP_NOT_TRUSTED_CODE:
        return "wecom_ip_not_trusted"
    if code is not None and code != 0:
        return "wecom_errcode_%d" % code
    return "wecom_http_%s" % status


def build_wecom_markdown(card_copy: dict, *, reply: str | None = None, operator_id: str | None = None) -> str:
    copy = card_copy if isinstance(card_copy, dict) else {}
    platform_label = str(copy.get("platform_label") or "未知平台")
    lines = [
        "### DeepSale 执行反馈卡 · %s" % platform_label,
        "**%s · %s**" % (str(copy.get("lead_code") or ""), str(copy.get("title") or "")),
    ]
    if copy.get("value_headline"):
        lines.append("**%s**" % str(copy.get("value_headline")))
    status_text = {
        "A": "已联系",
        "B": "未联系",
        "C": "不感兴趣",
        "D": "已成单",
    }.get(str(reply or "").strip().upper(), "待反馈")
    status_line = "状态：%s" % status_text
    if isinstance(operator_id, str) and operator_id.strip():
        status_line += "（操作人：%s）" % operator_id.strip()
    lines.append(status_line)
    if copy.get("post_summary"):
        lines.append("> %s" % str(copy.get("post_summary")))
    lines.extend(
        [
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
    )
    if copy.get("supports_comment") and str(copy.get("comment") or "").strip():
        lines.append(
            "**%s**：%s"
            % (
                str(copy.get("comment_label") or "评论"),
                str(copy.get("comment") or ""),
            )
        )
    source_url = str(copy.get("source_url") or "").strip()
    if source_url:
        lines.append(
            "**原文**：[%s](%s)"
            % (str(copy.get("source_link_label") or "打开原文"), source_url)
        )
    else:
        lines.append("**原文**：%s" % str(copy.get("source_link_text") or "原文链接不可用"))
    return "\n".join(lines)


def build_wecom_template_card(card_copy: dict, *, reply: str | None = None) -> dict:
    copy = card_copy if isinstance(card_copy, dict) else {}
    platform_label = str(copy.get("platform_label") or "未知平台")
    status_text = {
        "A": "已联系",
        "B": "未联系",
        "C": "不感兴趣",
        "D": "已成单",
    }.get(str(reply or "").strip().upper(), "待反馈")
    content_list = [
        {"keyname": "平台", "value": platform_label},
        {"keyname": "服务", "value": str(copy.get("service_label") or "未标注")},
        {"keyname": "谁", "value": str(copy.get("who") or "")[:80]},
        {"keyname": "要什么", "value": str(copy.get("what") or "")[:120]},
        {"keyname": "建议打法", "value": str(copy.get("approach") or "")[:120]},
        {
            "keyname": str(copy.get("first_touch_label") or "首触达话术"),
            "value": str(copy.get("first_touch") or "")[:200],
        },
    ]
    source_url = str(copy.get("source_url") or "").strip()
    card: dict = {
        "card_type": "text_notice",
        "source": {"desc": "DeepSale"},
        "main_title": {
            "title": "DeepSale 执行反馈卡 · %s" % platform_label,
            "desc": "%s · %s"
            % (str(copy.get("lead_code") or ""), str(copy.get("title") or "")),
        },
        "emphasis_content": {"title": status_text, "desc": ""},
        "sub_title_text": str(copy.get("post_summary") or "")[:200],
        "horizontal_content_list": content_list,
    }
    if source_url:
        card["jump_list"] = [
            {
                "type": 1,
                "title": str(copy.get("source_link_label") or "打开原文"),
                "url": source_url,
            }
        ]
        card["card_action"] = {"type": 1, "url": source_url}
    else:
        card["card_action"] = {"type": 0}
    return card


class WeComWebhookSink:
    """Group-robot webhook sink: a Markdown execution card."""

    def __init__(
        self,
        webhook_url: str,
        *,
        opener=None,
        timeout: float = 10.0,
    ) -> None:
        self.webhook_url = webhook_url or ""
        self.opener = opener
        self.timeout = timeout

    def deliver(self, payload: dict, target: str) -> SinkResult:
        del target
        if not self.webhook_url:
            return SinkResult(FAILED, "wecom_webhook_missing")
        copy = _extract_copy(payload)
        markdown = build_wecom_markdown(
            copy,
            reply=payload.get("reply"),
            operator_id=payload.get("operator_id"),
        )
        status, data, error = _call(
            self.opener,
            "POST",
            self.webhook_url,
            payload={"msgtype": "markdown", "markdown": {"content": markdown}},
            timeout=self.timeout,
        )
        if error == "timeout":
            return SinkResult(AMBIGUOUS, "wecom_webhook_timeout")
        if error:
            return SinkResult(
                AMBIGUOUS if error in ("transport_failed", "invalid_response") else FAILED,
                "wecom_webhook_%s" % error,
            )
        code = _errcode(data)
        if status == 200 and code == 0:
            return SinkResult(SUCCESS, "")
        if status == 200 and code is not None and code != 0:
            return SinkResult(FAILED, _wecom_error_detail(code, status))
        return SinkResult(FAILED, _wecom_error_detail(code, status))

    def send_test_message(self, *, opener=None) -> dict:
        return send_test_message(
            webhook_url=self.webhook_url,
            opener=opener if opener is not None else self.opener,
            timeout=self.timeout,
        )


class WeComAppSink:
    """Self-built app sink: fetch a token then send a template_card."""

    def __init__(
        self,
        corp_id: str,
        agent_id,
        secret: str,
        *,
        touser: str = "@all",
        opener=None,
        base_url: str = WECOM_API_BASE,
        timeout: float = 10.0,
    ) -> None:
        self.corp_id = corp_id or ""
        self.agent_id = agent_id
        self.secret = secret or ""
        self.touser = touser or "@all"
        self.opener = opener
        self.base_url = base_url or WECOM_API_BASE
        self.timeout = timeout

    def _token(self) -> str:
        if not self.corp_id or not self.secret:
            raise WeComError("wecom_app_credentials_missing")
        url = (
            self.base_url.rstrip("/")
            + "/cgi-bin/gettoken?corpid=%s&corpsecret=%s"
            % (self.corp_id, self.secret)
        )
        status, data, error = _call(
            self.opener, "GET", url, timeout=self.timeout
        )
        if error == "timeout":
            raise WeComError("wecom_token_timeout", ambiguous=True)
        if error:
            raise WeComError(
                "wecom_token_%s" % error,
                ambiguous=error == "transport_failed",
            )
        code = _errcode(data)
        if status == 200 and code == 0 and isinstance(data, dict):
            token = data.get("access_token")
            if isinstance(token, str) and token.strip():
                return token.strip()
        raise WeComError(_wecom_error_detail(code, status))

    def _agent_id_value(self):
        text = str(self.agent_id).strip() if self.agent_id is not None else ""
        return int(text) if text.isdigit() else text

    def deliver(self, payload: dict, target: str) -> SinkResult:
        del target
        try:
            token = self._token()
        except WeComError as error:
            return SinkResult(AMBIGUOUS if error.ambiguous else FAILED, error.code)
        copy = _extract_copy(payload)
        template_card = build_wecom_template_card(copy, reply=payload.get("reply"))
        status, data, error = _call(
            self.opener,
            "POST",
            self.base_url.rstrip("/")
            + "/cgi-bin/message/send?access_token=%s" % token,
            payload={
                "touser": self.touser,
                "msgtype": "template_card",
                "agentid": self._agent_id_value(),
                "template_card": template_card,
            },
            timeout=self.timeout,
        )
        if error == "timeout":
            return SinkResult(AMBIGUOUS, "wecom_send_timeout")
        if error:
            return SinkResult(
                AMBIGUOUS if error in ("transport_failed", "invalid_response") else FAILED,
                "wecom_send_%s" % error,
            )
        code = _errcode(data)
        if status == 200 and code == 0:
            return SinkResult(SUCCESS, "")
        return SinkResult(FAILED, _wecom_error_detail(code, status))

    def send_test_message(self, *, opener=None) -> dict:
        return send_test_message(
            corp_id=self.corp_id,
            agent_id=self.agent_id,
            secret=self.secret,
            touser=self.touser,
            opener=opener if opener is not None else self.opener,
            base_url=self.base_url,
            timeout=self.timeout,
            mode="app",
        )


def _test_template_card() -> dict:
    return {
        "card_type": "text_notice",
        "source": {"desc": "DeepSale"},
        "main_title": {
            "title": "DeepSale 连通测试消息 · 测试",
            "desc": "纯连通测试，不含任何业务线索或客户数据",
        },
        "emphasis_content": {"title": "测试", "desc": ""},
        "sub_title_text": "这是一条纯连通测试消息，不含任何业务线索或客户数据。",
    }


def send_test_message(
    context=None,
    *,
    opener=None,
    webhook_url: str | None = None,
    corp_id: str | None = None,
    agent_id=None,
    secret: str | None = None,
    touser: str = "@all",
    mode: str | None = None,
    base_url: str = WECOM_API_BASE,
    timeout: float = 10.0,
) -> dict:
    """Pure connectivity test message: zero business lead/customer data."""
    if isinstance(context, str) and not hasattr(context, "base_dir"):
        if webhook_url is None:
            webhook_url = context
        context = None
    if context is not None:
        config = sinks_config.read_sinks_config(context)["wecom"]
        if webhook_url is None:
            webhook_url = sinks_config.read_credential(
                context, sinks_config.WECOM_WEBHOOK_KEY
            )
        if corp_id is None:
            corp_id = str(config.get("corp_id") or "")
        if agent_id is None:
            agent_id = str(config.get("agent_id") or "")
        if secret is None:
            secret = sinks_config.read_credential(context, sinks_config.WECOM_SECRET_NAME)
        if mode is None:
            mode = str(config.get("mode") or "webhook")
        touser = str(config.get("touser") or touser or "@all")
    selected_mode = mode or ("app" if corp_id and secret else "webhook")
    if selected_mode == "app":
        try:
            sink = WeComAppSink(
                corp_id or "",
                agent_id,
                secret or "",
                touser=touser,
                opener=opener,
                base_url=base_url,
                timeout=timeout,
            )
            try:
                token = sink._token()
            except WeComError as error:
                return {
                    "ok": False,
                    "status": AMBIGUOUS if error.ambiguous else FAILED,
                    "detail": error.code,
                    "mode": "app",
                    "card": _test_template_card(),
                }
            status, data, error = _call(
                opener,
                "POST",
                base_url.rstrip("/") + "/cgi-bin/message/send?access_token=%s" % token,
                payload={
                    "touser": touser,
                    "msgtype": "template_card",
                    "agentid": sink._agent_id_value(),
                    "template_card": _test_template_card(),
                },
                timeout=timeout,
            )
            if error:
                return {
                    "ok": False,
                    "status": AMBIGUOUS if error in ("timeout", "transport_failed") else FAILED,
                    "detail": "wecom_send_%s" % error,
                    "mode": "app",
                    "card": _test_template_card(),
                }
            code = _errcode(data)
            if status == 200 and code == 0:
                return {
                    "ok": True,
                    "status": SUCCESS,
                    "detail": "",
                    "mode": "app",
                    "card": _test_template_card(),
                }
            return {
                "ok": False,
                "status": FAILED,
                "detail": _wecom_error_detail(code, status),
                "mode": "app",
                "card": _test_template_card(),
            }
        except Exception:
            return {
                "ok": False,
                "status": FAILED,
                "detail": "wecom_test_failed",
                "mode": "app",
                "card": _test_template_card(),
            }
    if not webhook_url:
        return {
            "ok": False,
            "status": FAILED,
            "detail": "wecom_webhook_missing",
            "mode": "webhook",
            "markdown": "### DeepSale 连通测试消息\n这是一条纯连通测试消息，不含任何业务线索或客户数据。",
        }
    markdown = "### DeepSale 连通测试消息 · 测试\n这是一条纯连通测试消息，不含任何业务线索或客户数据。"
    status, data, error = _call(
        opener,
        "POST",
        webhook_url,
        payload={"msgtype": "markdown", "markdown": {"content": markdown}},
        timeout=timeout,
    )
    if error:
        return {
            "ok": False,
            "status": AMBIGUOUS if error in ("timeout", "transport_failed") else FAILED,
            "detail": "wecom_webhook_%s" % error,
            "mode": "webhook",
            "markdown": markdown,
        }
    code = _errcode(data)
    if status == 200 and code == 0:
        return {
            "ok": True,
            "status": SUCCESS,
            "detail": "",
            "mode": "webhook",
            "markdown": markdown,
        }
    return {
        "ok": False,
        "status": FAILED,
        "detail": _wecom_error_detail(code, status),
        "mode": "webhook",
        "markdown": markdown,
    }


def sink_from_context(context, target: str, *, opener=None):
    config = sinks_config.read_sinks_config(context)["wecom"]
    if target == "wecom_webhook":
        return WeComWebhookSink(
            sinks_config.read_credential(context, sinks_config.WECOM_WEBHOOK_KEY),
            opener=opener,
        )
    if target == "wecom_app":
        return WeComAppSink(
            str(config.get("corp_id") or ""),
            config.get("agent_id") or "",
            sinks_config.read_credential(context, sinks_config.WECOM_SECRET_NAME),
            touser=str(config.get("touser") or "@all"),
            opener=opener,
        )
    raise ValueError("unsupported_wecom_target")


WecomWebhookSink = WeComWebhookSink
WecomAppSink = WeComAppSink


__all__ = [
    "WECOM_API_BASE",
    "WECOM_IP_NOT_TRUSTED_CODE",
    "WeComError",
    "WeComWebhookSink",
    "WeComAppSink",
    "WecomWebhookSink",
    "WecomAppSink",
    "build_wecom_markdown",
    "build_wecom_template_card",
    "send_test_message",
    "sink_from_context",
]
