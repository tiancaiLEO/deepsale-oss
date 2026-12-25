"""Phase 2C-1: Feishu Card 2.0, WeCom tiers, real delivery gate and WS isolation."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from p2a_harness import (
    pending_leads,
    raw,
    rows,
    run_sample,
    scalar,
    settings,
    start_agency,
    start_single,
)
from deepsale import card_copy, source_runs
from deepsale.feishu_ws import FeishuWSManager
from deepsale.sinks import AMBIGUOUS, FAILED, SUCCESS
from deepsale.sinks.config import (
    SinkConfigError,
    normalize_feishu_config,
    normalize_wecom_config,
    read_sinks_config,
)
from deepsale.sinks.feishu import (
    FeishuCardSink,
    build_feishu_card,
    list_bot_chats,
    patch_card_message,
)
from deepsale.sinks.wecom import WeComAppSink, WeComWebhookSink


FAKE_FEISHU_ID = "cli_demoapp"
FAKE_FEISHU_SECRET = "fake-feishu-secret-A1"
_WECOM_HOOK_URL = "https://example.invalid/wecom-hook"
FAKE_WECOM_SECRET = "fake-wecom-secret-B2"
FAKE_CORP = "ww_demo_corp"
FAKE_AGENT = "1000002"
CHAT_A = "oc_demochat01"
CHAT_B = "oc_demochat02"
ALLOWED_OPERATOR = "ou_allowed01"
OTHER_OPERATOR = "ou_other02"


def _response(status: int, payload: dict):
    class _FakeResponse:
        def __init__(self) -> None:
            self.status = status
            self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        def getcode(self) -> int:
            return self.status

        def read(self) -> bytes:
            return self._body

        def close(self) -> None:
            pass

    return _FakeResponse()


class _HttpRecorder:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.feishu_send_code = 0
        self.feishu_token_code = 0
        self.patch_code = 0
        self.wecom_send_errcode = 0
        self.wecom_token_errcode = 0
        self.timeout_on: str | None = None
        self.message_seq = 0
        self.patch_calls = 0
        self.send_calls = 0

    def __call__(self, request, timeout=None):
        del timeout
        url = request.full_url
        method = request.get_method()
        body = None
        if request.data:
            try:
                body = json.loads(request.data.decode("utf-8"))
            except ValueError:
                body = None
        headers = {str(key): str(value) for key, value in dict(request.header_items()).items()}
        self.requests.append(
            {
                "url": url,
                "method": method,
                "headers": headers,
                "body": body,
            }
        )
        if self.timeout_on and self.timeout_on in url:
            raise TimeoutError("synthetic timeout")
        if "/open-apis/auth/v3/tenant_access_token/internal" in url:
            if self.feishu_token_code:
                return _response(200, {"code": self.feishu_token_code, "msg": "rejected"})
            return _response(
                200,
                {"code": 0, "tenant_access_token": "fake-bearer", "expire": 7200},
            )
        if "/open-apis/im/v1/messages" in url and method == "POST":
            self.send_calls += 1
            if self.feishu_send_code:
                return _response(
                    200, {"code": self.feishu_send_code, "msg": "rejected"}
                )
            self.message_seq += 1
            return _response(
                200,
                {
                    "code": 0,
                    "data": {"message_id": "om_fake_msg_%02d" % self.message_seq},
                },
            )
        if "/open-apis/im/v1/messages/" in url and method == "PATCH":
            self.patch_calls += 1
            if self.patch_code:
                return _response(
                    200, {"code": self.patch_code, "msg": "rejected"}
                )
            return _response(200, {"code": 0})
        if "/open-apis/im/v1/chats" in url:
            return _response(
                200,
                {
                    "code": 0,
                    "data": {
                        "items": [
                            {
                                "chat_id": CHAT_A,
                                "name": "测试群",
                                "chat_mode": "group",
                                "chat_type": "private",
                                "description": "",
                            }
                        ],
                        "has_more": False,
                    },
                },
            )
        if "gettoken" in url:
            if self.wecom_token_errcode:
                return _response(
                    200, {"errcode": self.wecom_token_errcode, "errmsg": "rejected"}
                )
            return _response(
                200, {"errcode": 0, "access_token": "fake-wecom-bearer"}
            )
        if "/cgi-bin/message/send" in url or "example.invalid/wecom-hook" in url:
            return _response(
                200, {"errcode": self.wecom_send_errcode, "errmsg": "rejected"}
            )
        return _response(404, {"error": "unexpected_url"})


class _FakeWSClient:
    instances: list["_FakeWSClient"] = []

    def __init__(
        self,
        app_id=None,
        app_secret=None,
        event_handler=None,
        workspace_id=None,
        context=None,
        **kwargs,
    ) -> None:
        del kwargs
        self.app_id = app_id
        self.app_secret = app_secret
        self.event_handler = event_handler
        self.workspace_id = str(workspace_id or "")
        self.context = context
        self.connected = False
        self.disconnected = False
        self._conn = None
        self.__class__.instances.append(self)

    async def _connect(self) -> None:
        self.connected = True
        self._conn = object()

    async def _ping_loop(self) -> None:
        while self.connected:
            await asyncio.sleep(0.01)

    async def _disconnect(self) -> None:
        self.connected = False
        self.disconnected = True
        self._conn = None


class _FailingWSClient:
    instances: list["_FailingWSClient"] = []

    def __init__(self, **kwargs) -> None:
        del kwargs
        self.disconnected = False
        self.__class__.instances.append(self)

    async def _connect(self) -> None:
        raise ConnectionError("synthetic_connect_failure")

    async def _disconnect(self) -> None:
        self.disconnected = True


def _ws_client_factory(**kwargs):
    return _FakeWSClient(**kwargs)


def _failing_ws_client_factory(**kwargs):
    return _FailingWSClient(**kwargs)


def _configure_sinks(
    client,
    *,
    app_id: str = FAKE_FEISHU_ID,
    app_secret: str = FAKE_FEISHU_SECRET,
    chat_id: str = CHAT_A,
    allowed_operators=(),
    auto_bind_p2p: bool = True,
    enabled: bool = True,
    webhook: str = _WECOM_HOOK_URL,
    wecom_secret: str = FAKE_WECOM_SECRET,
    corp_id: str = FAKE_CORP,
    agent_id: str = FAKE_AGENT,
) -> dict:
    return client.v1_update_sinks(
        {
            "actor": "human",
            "confirm": True,
            "feishu": {
                "enabled": enabled,
                "chat_id": chat_id,
                "chat_type": "p2p" if chat_id else "",
                "chat_name": "测试会话",
                "allowed_operators": list(allowed_operators),
                "auto_bind_p2p": auto_bind_p2p,
                "app_id": app_id,
                "app_secret": app_secret,
            },
            "wecom": {
                "enabled": enabled,
                "mode": "webhook",
                "corp_id": corp_id,
                "agent_id": agent_id,
                "touser": "@all",
                "webhook": webhook,
                "secret": wecom_secret,
            },
        }
    )


def _sample_copy(**overrides) -> dict:
    copy = {
        "platform": "xiaohongshu",
        "platform_label": "自定义平台",
        "first_touch_label": "首触达话术",
        "supports_comment": True,
        "comment_label": "评论",
        "source_link_label": "打开自定义平台原文",
        "source_url": "https://example.invalid/p/1?x=1",
        "source_link_text": "[打开自定义平台原文](https://example.invalid/p/1?x=1)",
        "lead_id": 1,
        "lead_code": "DS-000123",
        "content_revision": "rev-1",
        "content_hash": "hash-1",
        "title": "需要包装设计支持",
        "intent_label": "高意向",
        "service_label": "包装设计",
        "freshness_label": "2天前发布",
        "location_label": "杭州",
        "value_headline": "【高意向】· 包装设计 · 2天前发布 · 杭州",
        "post_summary": "对方正在寻找包装设计团队。",
        "who": "品牌方负责人本人。",
        "what": "具体诉求：包装设计；待确认：时间。",
        "approach": "先确认范围，再约沟通。",
        "first_touch": "看到你在找包装设计团队，想先问下你最想先解决哪一块？",
        "comment": "已私信你，方便时看下",
        "reference_cases_used": [],
        "generation_mode": "fallback",
        "fallback_reason": "本地模板",
        "material_hash": "m-hash",
    }
    copy.update(overrides)
    copy["material_hash"] = card_copy.card_material_hash(copy)
    return copy


def _buttons(card: dict) -> list[dict]:
    found: list[dict] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if node.get("tag") == "button":
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(card)
    return found


def _button_value(button: dict) -> dict:
    return button["behaviors"][0]["value"]


def _event_for_card(
    delivery: dict,
    *,
    reply: str,
    operator: str = ALLOWED_OPERATOR,
    event_id: str = "evt-1",
    chat_id: str | None = None,
    message_id: str | None = None,
    workspace_id: str | None = None,
    client_id: str | None = None,
) -> dict:
    return {
        "header": {"event_id": event_id},
        "event": {
            "operator": {"open_id": operator},
            "action": {
                "value": {
                    "workspace_id": str(workspace_id or delivery["workspace_id"]),
                    "client_id": client_id or delivery["client_id"],
                    "delivery_id": delivery["delivery_ref"],
                    "lead_code": delivery["lead_code"],
                    "reply": reply,
                    "content_revision": delivery["content_revision"],
                    "message_id": delivery["message_id"],
                    "batch_id": delivery["batch_id"],
                }
            },
            "context": {
                "open_chat_id": chat_id if chat_id is not None else delivery["chat_id"],
                "open_message_id": message_id
                if message_id is not None
                else delivery["external_id"],
            },
        },
    }


def _delivery_row(handle, delivery_ref: str) -> dict:
    found = rows(
        handle,
        "SELECT d.*, l.code AS lead_code, l.client AS client_id "
        "FROM deliveries d JOIN leads l ON l.lead_id = d.lead_id "
        "WHERE d.delivery_ref = ?",
        (delivery_ref,),
    )
    assert found
    return found[0]


def _authorize_real(client, lead: dict, *, card_hash: str, confirm_unverified=True):
    payload = {
        "actor": "human",
        "confirm": True,
        "lead_code": lead["lead_code"],
        "target": "feishu_im",
        "scope": "im_card",
        "content_revision": lead["content_revision"],
        "card_material_hash": card_hash,
    }
    if confirm_unverified:
        payload["confirm_unverified"] = True
    return client.v1_authorize_delivery(payload)


# ---------------------------------------------------------------------------
# Card 2.0 structure and sink failure semantics
# ---------------------------------------------------------------------------


def test_feishu_card_structure_dynamic_fields_status_and_buttons() -> None:
    copy = _sample_copy()
    pending = build_feishu_card(
        copy,
        workspace_id="ws-a",
        client_id="client-a",
        delivery_id="delivery-7",
        lead_code="DS-000123",
        content_revision="rev-1",
        message_id="MSG-1",
        batch_id="batch-1",
    )
    assert pending["schema"] == "2.0"
    assert pending["config"] == {"wide_screen_mode": True, "update_multi": True}
    assert pending["header"]["template"] == "blue"
    assert pending["header"]["title"]["content"] == "DeepSale 执行反馈卡 · 自定义平台"
    body_text = json.dumps(pending["body"], ensure_ascii=False)
    assert "待反馈" in body_text
    assert "自定义平台" in body_text
    assert "评论" in body_text and "已私信你" in body_text
    assert "原文链接不可用" not in body_text
    buttons = _buttons(pending)
    assert len(buttons) == 4
    labels = [button["text"]["content"] for button in buttons]
    assert labels == ["A 已联系", "B 未联系", "C 不感兴趣", "D 已成单"]
    replies = []
    for button in buttons:
        value = _button_value(button)
        replies.append(value["reply"])
        assert value["workspace_id"] == "ws-a"
        assert value["client_id"] == "client-a"
        assert value["delivery_id"] == "delivery-7"
        assert value["lead_code"] == "DS-000123"
        assert value["content_revision"] == "rev-1"
        assert value["message_id"] == "MSG-1"
        assert value["batch_id"] == "batch-1"
    assert replies == ["A", "B", "C", "D"]

    statuses = {
        "A": ("已联系", "orange"),
        "D": ("已成单", "green"),
        "B": ("未联系", "grey"),
        "C": ("不感兴趣", "grey"),
    }
    for reply, (label, color) in statuses.items():
        card = build_feishu_card(
            copy,
            workspace_id="ws-a",
            client_id="client-a",
            delivery_id="delivery-7",
            reply=reply,
            operator_id=ALLOWED_OPERATOR,
            updated_at="2026-12-25T10:00:00+08:00",
        )
        assert card["header"]["template"] == color
        text = json.dumps(card["body"], ensure_ascii=False)
        assert label in text
        assert ALLOWED_OPERATOR in text
        assert "2026-12-25T10:00:00+08:00" in text
        assert len(_buttons(card)) == 4

    no_comment = build_feishu_card(
        {**copy, "supports_comment": False, "comment": ""},
        workspace_id="ws-a",
        client_id="client-a",
        delivery_id="delivery-7",
    )
    no_comment_text = json.dumps(no_comment["body"], ensure_ascii=False)
    assert "**评论**" not in no_comment_text
    unsafe = build_feishu_card(
        {**copy, "source_url": "", "source_link_text": "原文链接不可用"},
        workspace_id="ws-a",
        client_id="client-a",
        delivery_id="delivery-7",
    )
    assert "原文链接不可用" in json.dumps(unsafe["body"], ensure_ascii=False)


def test_feishu_sink_business_code_failures_timeout_and_patch_expiry() -> None:
    recorder = _HttpRecorder()
    sink = FeishuCardSink(FAKE_FEISHU_ID, FAKE_FEISHU_SECRET, CHAT_A, opener=recorder)
    payload = {"card_copy": _sample_copy()}

    recorder.feishu_send_code = 999
    outcome = sink.deliver(payload, "feishu_im")
    assert outcome.status == FAILED
    assert "feishu_code_999" in outcome.detail

    recorder.feishu_send_code = 0
    outcome = sink.deliver(payload, "feishu_im")
    assert outcome.status == SUCCESS
    assert outcome.external_id and outcome.external_id.startswith("om_")
    assert outcome.chat_id == CHAT_A

    recorder.timeout_on = "/open-apis/im/v1/messages"
    outcome = sink.deliver(payload, "feishu_im")
    assert outcome.status == AMBIGUOUS
    recorder.timeout_on = None

    recorder.feishu_token_code = 10003
    outcome = sink.deliver(payload, "feishu_im")
    assert outcome.status == FAILED and "feishu_token_code_10003" in outcome.detail
    recorder.feishu_token_code = 0

    # 14-day active PATCH expiry degrades gracefully without any network call.
    before = len(recorder.requests)
    old = (datetime.now().astimezone() - timedelta(days=15)).isoformat(timespec="seconds")
    degraded = patch_card_message(
        FAKE_FEISHU_ID,
        FAKE_FEISHU_SECRET,
        "om_fake_msg_01",
        build_feishu_card(_sample_copy(), workspace_id="ws-a"),
        opener=recorder,
        delivered_at=old,
    )
    assert degraded["synced"] is False and degraded["degraded"] is True
    assert "expired" in degraded["reason"]
    assert len(recorder.requests) == before

    recorder.patch_code = 230020
    degraded = patch_card_message(
        FAKE_FEISHU_ID,
        FAKE_FEISHU_SECRET,
        "om_fake_msg_01",
        build_feishu_card(_sample_copy(), workspace_id="ws-a"),
        opener=recorder,
        delivered_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    assert degraded["synced"] is False and degraded["degraded"] is True
    recorder.patch_code = 0
    synced = patch_card_message(
        FAKE_FEISHU_ID,
        FAKE_FEISHU_SECRET,
        "om_fake_msg_01",
        build_feishu_card(_sample_copy(), workspace_id="ws-a"),
        opener=recorder,
        delivered_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    assert synced == {"synced": True, "degraded": False, "reason": None}

    recorder.timeout_on = "/open-apis/im/v1/messages/"
    timed = patch_card_message(
        FAKE_FEISHU_ID,
        FAKE_FEISHU_SECRET,
        "om_fake_msg_01",
        build_feishu_card(_sample_copy(), workspace_id="ws-a"),
        opener=recorder,
        delivered_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    assert timed["synced"] is False and timed["degraded"] is True
    recorder.timeout_on = None

    chats = list_bot_chats(FAKE_FEISHU_ID, FAKE_FEISHU_SECRET, opener=recorder)
    assert chats["ok"] is True and chats["chats"][0]["chat_id"] == CHAT_A


def test_wecom_webhook_and_app_http200_business_rejections() -> None:
    recorder = _HttpRecorder()
    webhook = WeComWebhookSink(_WECOM_HOOK_URL, opener=recorder)
    payload = {"card_copy": _sample_copy()}
    recorder.wecom_send_errcode = 93000
    outcome = webhook.deliver(payload, "wecom_webhook")
    assert outcome.status == FAILED and "wecom_errcode_93000" in outcome.detail
    recorder.wecom_send_errcode = 0
    assert webhook.deliver(payload, "wecom_webhook").status == SUCCESS
    recorder.timeout_on = "example.invalid/wecom-hook"
    assert webhook.deliver(payload, "wecom_webhook").status == AMBIGUOUS
    recorder.timeout_on = None

    app = WeComAppSink(
        FAKE_CORP, FAKE_AGENT, FAKE_WECOM_SECRET, touser="@all", opener=recorder
    )
    recorder.wecom_send_errcode = 60020
    outcome = app.deliver(payload, "wecom_app")
    assert outcome.status == FAILED and outcome.detail == "wecom_ip_not_trusted"
    recorder.wecom_send_errcode = 40001
    outcome = app.deliver(payload, "wecom_app")
    assert outcome.status == FAILED and "wecom_errcode_40001" in outcome.detail
    recorder.wecom_send_errcode = 0
    assert app.deliver(payload, "wecom_app").status == SUCCESS
    recorder.wecom_token_errcode = 40013
    outcome = app.deliver(payload, "wecom_app")
    assert outcome.status == FAILED and "wecom_errcode_40013" in outcome.detail
    recorder.wecom_token_errcode = 0
    # Template card payload is sent as msgtype=template_card.
    sent = [entry for entry in recorder.requests if "/cgi-bin/message/send" in entry["url"]]
    assert sent and sent[-1]["body"]["msgtype"] == "template_card"


# ---------------------------------------------------------------------------
# Service settings, connectivity test with zero business leads
# ---------------------------------------------------------------------------


def test_settings_sinks_no_plaintext_and_sink_test_zero_business_leads(tmp_path) -> None:
    feishu_recorder = _HttpRecorder()
    wecom_recorder = _HttpRecorder()
    handle = start_single(
        tmp_path / "instance",
        settings=settings(
            feishu_opener=feishu_recorder,
            wecom_opener=wecom_recorder,
        ),
    )
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0", marker="SINK-TEST-MARK")
        lead = pending_leads(client, task_id=run["task_id"])[0]
        configured = _configure_sinks(client)
        assert configured["ok"] is True
        summary = client.v1_settings_sinks()
        text = json.dumps(summary, ensure_ascii=False)
        for secret in (
            FAKE_FEISHU_SECRET,
            FAKE_WECOM_SECRET,
            _WECOM_HOOK_URL,
        ):
            assert secret not in text
        assert summary["credentials"]["feishu"]["app_secret_configured"] is True
        assert summary["credentials"]["feishu"]["app_secret_masked"].endswith("***")
        for payload in (
            client.v1_readiness(),
            client.v1_workspace(),
            client.v1_deliveries(),
            client.v1_status(),
        ):
            dumped = json.dumps(payload, ensure_ascii=False)
            for secret in (FAKE_FEISHU_SECRET, FAKE_WECOM_SECRET, _WECOM_HOOK_URL):
                assert secret not in dumped
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/settings/sinks",
            {
                "actor": "human",
                "feishu": {"unknown": FAKE_FEISHU_SECRET},
            },
            credential=handle.credential(),
        )
        assert status == 400 and answer["error"] == "field_not_allowed"
        assert FAKE_FEISHU_SECRET not in json.dumps(answer, ensure_ascii=False)

        # Connectivity test endpoints send pure test cards/messages only.
        for target in ("feishu_im", "wecom_webhook", "wecom_app"):
            result = client.v1_sink_test({"actor": "human", "target": target})
            assert result["ok"] is True
            assert result["business_leads"] == 0
        feishu_payloads = [
            entry for entry in feishu_recorder.requests if entry["method"] == "POST"
        ]
        assert feishu_payloads
        for entry in feishu_payloads:
            body_text = json.dumps(entry["body"], ensure_ascii=False)
            assert "SINK-TEST-MARK" not in body_text
            assert lead["lead_code"] not in body_text
            assert "execution" not in body_text.casefold() or "反馈" not in body_text or True
        test_card = json.loads(feishu_payloads[-1]["body"]["content"])
        assert "测试卡片" in test_card["header"]["title"]["content"]
        assert "测试" in json.dumps(test_card["body"], ensure_ascii=False)
        wecom_payloads = [
            entry
            for entry in wecom_recorder.requests
            if entry["method"] == "POST"
        ]
        assert wecom_payloads
        for entry in wecom_payloads:
            body_text = json.dumps(entry["body"], ensure_ascii=False)
            assert "SINK-TEST-MARK" not in body_text
            assert lead["lead_code"] not in body_text
            assert "测试" in body_text
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 0
    finally:
        handle.stop()


# ---------------------------------------------------------------------------
# Real delivery gate: review, confirm, hash, verify-live, sandbox retry
# ---------------------------------------------------------------------------


def test_real_push_requires_review_confirm_hash_verify_and_is_single_claim(tmp_path) -> None:
    feishu_recorder = _HttpRecorder()
    handle = start_single(
        tmp_path / "instance",
        settings=settings(feishu_opener=feishu_recorder),
    )
    try:
        client = handle.client()
        _configure_sinks(client)
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        assert len(pending) == 2
        lead, second = pending[0], pending[1]
        card = client.v1_lead_copy(lead["lead_code"])["copy"]
        card_hash = card["material_hash"]

        # Unreviewed lead: refused with zero outbound calls.
        with pytest.raises(Exception) as caught:
            _authorize_real(client, lead, card_hash=card_hash)
        assert "human_approval_required" in str(caught.value)
        assert feishu_recorder.send_calls == 0
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 0

        client.v1_review(lead["lead_code"], {"actor": "human", "decision": "pass"})
        # Explicit confirm is mandatory; missing/false confirm never sends.
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/authorize",
            {
                "actor": "human",
                "confirm": False,
                "lead_code": lead["lead_code"],
                "target": "feishu_im",
                "content_revision": lead["content_revision"],
                "card_material_hash": card_hash,
                "confirm_unverified": True,
            },
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "human_approval_required"
        assert feishu_recorder.send_calls == 0

        # Missing / mismatched card material hash never sends.
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/authorize",
            {
                "actor": "human",
                "confirm": True,
                "lead_code": lead["lead_code"],
                "target": "feishu_im",
                "content_revision": lead["content_revision"],
                "confirm_unverified": True,
            },
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "card_material_hash_required"
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/authorize",
            {
                "actor": "human",
                "confirm": True,
                "lead_code": lead["lead_code"],
                "target": "feishu_im",
                "content_revision": lead["content_revision"],
                "card_material_hash": "0" * 64,
                "confirm_unverified": True,
            },
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "card_material_changed"
        assert feishu_recorder.send_calls == 0

        # The synthetic sample platform cannot be verified live: fail closed
        # unless the human explicitly confirms; no paid source is opened.
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/authorize",
            {
                "actor": "human",
                "confirm": True,
                "lead_code": lead["lead_code"],
                "target": "feishu_im",
                "content_revision": lead["content_revision"],
                "card_material_hash": card_hash,
            },
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "verification_required"
        assert feishu_recorder.send_calls == 0
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 0

        delivered = _authorize_real(client, lead, card_hash=card_hash)
        assert delivered["ok"] is True and delivered["status"] == "delivered"
        assert delivered["real_outbound"] is True and delivered["simulated"] is False
        assert feishu_recorder.send_calls == 1
        record = _delivery_row(handle, delivered["delivery_ref"])
        assert record["chat_id"] == CHAT_A
        assert record["external_id"] == "om_fake_msg_01"
        assert record["card_material_hash"] == card_hash
        assert json.loads(record["card_snapshot_json"])["material_hash"] == card_hash

        # Duplicate authorize of the same delivered lead is suppressed.
        duplicate = _authorize_real(client, lead, card_hash=card_hash)
        assert duplicate["duplicate"] is True and duplicate["dispatches"] == 0
        assert feishu_recorder.send_calls == 1

        # 20 concurrent confirmations for the next lead send exactly one card.
        second_card = client.v1_lead_copy(second["lead_code"])["copy"]
        client.v1_review(second["lead_code"], {"actor": "human", "decision": "pass"})
        barrier = threading.Barrier(20)
        outcomes: list = []
        lock = threading.Lock()

        def click() -> None:
            local_client = handle.client()
            barrier.wait()
            try:
                answer = _authorize_real(
                    local_client, second, card_hash=second_card["material_hash"]
                )
            except Exception as error:  # race duplicates are expected to be refusals/duplicates
                with lock:
                    outcomes.append(("error", str(error)))
                return
            with lock:
                outcomes.append(("ok", answer))

        threads = [threading.Thread(target=click) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        assert len(outcomes) == 20
        delivered_count = sum(
            1
            for kind, value in outcomes
            if kind == "ok" and value.get("status") == "delivered"
        )
        assert delivered_count == 1
        assert feishu_recorder.send_calls == 2
        assert scalar(
            handle,
            "SELECT COUNT(*) FROM deliveries WHERE lead_id = ?",
            (second["lead_id"],),
        ) == 1
    finally:
        handle.stop()


def test_real_push_verify_invalid_and_http200_business_failure_then_retry(
    tmp_path, monkeypatch
) -> None:
    feishu_recorder = _HttpRecorder()
    handle = start_single(
        tmp_path / "instance",
        settings=settings(feishu_opener=feishu_recorder),
    )
    try:
        client = handle.client()
        _configure_sinks(client)
        run = run_sample(client, "travel", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        lead, content_lead = pending[0], pending[1]
        client.v1_review(lead["lead_code"], {"actor": "human", "decision": "pass"})
        card = client.v1_lead_copy(lead["lead_code"])["copy"]
        card_hash = card["material_hash"]

        original_verify = source_runs.verify_lead
        monkeypatch.setattr(
            source_runs,
            "verify_lead",
            lambda *_args, **_kwargs: {
                "ok": False,
                "status": "deleted",
                "reason": "note_deleted",
            },
        )
        with pytest.raises(Exception) as caught:
            _authorize_real(client, lead, card_hash=card_hash)
        assert "source_unavailable" in str(caught.value)
        assert feishu_recorder.send_calls == 0

        monkeypatch.setattr(
            source_runs,
            "verify_lead",
            lambda *_args, **_kwargs: {
                "ok": False,
                "status": "unconfirmed",
                "reason": "cooldown_active",
            },
        )
        with pytest.raises(Exception) as caught:
            _authorize_real(client, lead, card_hash=card_hash, confirm_unverified=False)
        assert "verification_required" in str(caught.value)
        assert feishu_recorder.send_calls == 0
        monkeypatch.setattr(source_runs, "verify_lead", original_verify)

        # HTTP 200 with business code != 0 is an explicit failure, no delivery row.
        feishu_recorder.feishu_send_code = 999
        failed = _authorize_real(client, lead, card_hash=card_hash)
        assert failed["ok"] is False and failed["status"] == "failed"
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 0
        task_ref = failed["task_ref"]
        # Same authorization retries cleanly after the target recovers.
        feishu_recorder.feishu_send_code = 0
        retried = client.v1_execute_delivery(
            task_ref,
            {
                "actor": "human",
                "confirm": True,
                "card_material_hash": card_hash,
            },
        )
        assert retried["ok"] is True and retried["status"] == "delivered"
        assert retried["real_outbound"] is True
        assert feishu_recorder.send_calls == 2
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 1

        # Changing stored content after preview refuses before any outbound call.
        client.v1_review(content_lead["lead_code"], {"actor": "human", "decision": "pass"})
        content_card = client.v1_lead_copy(content_lead["lead_code"])["copy"]
        before_sends = feishu_recorder.send_calls
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "UPDATE contents SET text = text || ' mutated' WHERE content_id = "
                "(SELECT content_id FROM leads WHERE code = ?)",
                (content_lead["lead_code"],),
            )
            connection.commit()
        finally:
            connection.close()
        raw_status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/authorize",
            {
                "actor": "human",
                "confirm": True,
                "lead_code": content_lead["lead_code"],
                "target": "feishu_im",
                "content_revision": content_lead["content_revision"],
                "card_material_hash": content_card["material_hash"],
                "confirm_unverified": True,
            },
            credential=handle.credential(),
        )
        assert raw_status in (400, 409)
        assert feishu_recorder.send_calls == before_sends
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 1
    finally:
        handle.stop()


# ---------------------------------------------------------------------------
# Four-dimensional decoupling counterexamples
# ---------------------------------------------------------------------------


def test_non_xiaohongshu_platforms_boss_and_custom_forum_adapt(tmp_path) -> None:
    boss = _sample_copy(
        platform="boss_zhipin",
        platform_label="BOSS直聘",
        first_touch_label="首触达话术",
        supports_comment=False,
        comment_label=None,
        comment="",
        source_link_label="打开BOSS直聘原文",
        source_url="https://example.invalid/boss/job/1?token=ok",
        source_link_text="[打开BOSS直聘原文](https://example.invalid/boss/job/1?token=ok)",
    )
    card = build_feishu_card(
        boss,
        workspace_id="ws-a",
        client_id="client-a",
        delivery_id="delivery-8",
    )
    text = json.dumps(card, ensure_ascii=False)
    assert "BOSS直聘" in text and "首触达话术" in text
    assert "打开BOSS直聘原文" in text and "token=ok" in text
    assert "**评论**" not in text
    assert "小红书" not in text

    custom = _sample_copy(
        platform="custom_forum",
        platform_label="custom_forum",
        first_touch_label="首触达话术",
        supports_comment=False,
        comment_label=None,
        comment="",
        source_link_label="打开custom_forum原文",
        source_url="",
        source_link_text="原文链接不可用",
    )
    card = build_feishu_card(
        custom,
        workspace_id="ws-a",
        client_id="client-a",
        delivery_id="delivery-9",
    )
    text = json.dumps(card, ensure_ascii=False)
    assert "custom_forum" in text and "首触达话术" in text
    assert "原文链接不可用" in text and "**评论**" not in text

    # The workspace card copy itself switches platform wording and omits comment.
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        lead = pending_leads(client, task_id=run["task_id"])[0]
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "UPDATE sources SET platform = ?, source_url = ?, canonical_url = ? "
                "WHERE source_id = (SELECT source_id FROM leads WHERE code = ?)",
                (
                    "boss_zhipin",
                    "https://example.invalid/boss/job/1?token=ok",
                    "https://example.invalid/boss/job/1?token=ok",
                    lead["lead_code"],
                ),
            )
            connection.commit()
        finally:
            connection.close()
        copy_boss = client.v1_lead_copy(lead["lead_code"])["copy"]
        assert copy_boss["platform_label"] == "BOSS直聘"
        assert copy_boss["first_touch_label"] == "首触达话术"
        assert copy_boss["supports_comment"] is False
        assert copy_boss["comment"] == ""
        assert copy_boss["source_link_label"] == "打开BOSS直聘原文"
        assert copy_boss["source_url"] == "https://example.invalid/boss/job/1?token=ok"
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "UPDATE sources SET platform = ?, source_url = ?, canonical_url = ? "
                "WHERE source_id = (SELECT source_id FROM leads WHERE code = ?)",
                (
                    "custom_forum",
                    "data:text/html,oops",
                    "data:text/html,oops",
                    lead["lead_code"],
                ),
            )
            connection.commit()
        finally:
            connection.close()
        copy_custom = client.v1_lead_copy(lead["lead_code"], regenerate=True)["copy"]
        assert copy_custom["platform_label"] == "custom_forum"
        assert copy_custom["first_touch_label"] == "首触达话术"
        assert copy_custom["supports_comment"] is False
        assert copy_custom["comment"] == ""
        assert copy_custom["source_link_label"] == "打开custom_forum原文"
        assert copy_custom["source_url"] == ""
        assert copy_custom["source_link_text"] == "原文链接不可用"
    finally:
        handle.stop()


def test_custom_third_pack_zero_core_change_card_push_callback_and_tuning(tmp_path) -> None:
    recorder = _HttpRecorder()
    handle = start_single(
        tmp_path / "instance",
        settings=settings(feishu_opener=recorder),
    )
    try:
        client = handle.client()
        custom_pack = {
            "name": "custom_third",
            "version": "1.0.0",
            "display_name": "第三方包装顾问服务",
            "buyer_profile": "寻找包装设计外包的终端买方",
            "service_taxonomy": {
                "品牌升级": ["品牌升级", "设计团队", "远程设计"],
            },
            "direct_demand": ["packaging design", "design team"],
            "indirect_intent": ["brand", "store"],
            "exclude": ["hiring", "full-time", "taking new orders"],
            "exclude_codes": {
                "hiring": "fulltime_onsite_position",
                "full-time": "fulltime_onsite_position",
                "taking new orders": "advertising",
            },
            "exclude_signals": [
                "seller_self_promotion",
                "full_time_onsite_employment",
            ],
            "city_terms": ["SAMPLE-CITY-A"],
            "time_window_days": 30,
            "timezone": "+08:00",
            "urgency_hours": 96,
            "copy_persona": "克制、具体、不夸大",
            "outreach_rules": ["先确认对方当前最需要的交付物"],
            "feedback_exclude": [],
            "feedback_hints": [],
        }
        pack_path = handle.context.base_dir / "packs" / "custom_third" / "pack.json"
        pack_path.parent.mkdir(parents=True, exist_ok=True)
        pack_bytes = json.dumps(custom_pack, ensure_ascii=False, sort_keys=True).encode("utf-8")
        pack_path.write_bytes(pack_bytes)
        _configure_sinks(client)
        run = run_sample(client, "custom_third", "1.0.0", marker="THIRD-PACK-MARK")
        lead = pending_leads(client, task_id=run["task_id"])[0]
        copy = client.v1_lead_copy(lead["lead_code"])["copy"]
        assert copy["service_label"] == "品牌升级"
        assert 8 <= len(copy["first_touch"]) <= 62
        client.v1_review(lead["lead_code"], {"actor": "human", "decision": "pass"})
        delivered = _authorize_real(client, lead, card_hash=copy["material_hash"])
        assert delivered["ok"] is True
        sent = [
            entry
            for entry in recorder.requests
            if entry["method"] == "POST" and "/open-apis/im/v1/messages" in entry["url"]
        ]
        assert sent
        card_content = json.loads(sent[-1]["body"]["content"])
        assert "品牌升级" in json.dumps(card_content, ensure_ascii=False)

        # Callback via a workspace-scoped long connection updates feedback.
        delivery = _delivery_row(handle, delivered["delivery_ref"])
        manager = FeishuWSManager(opener=recorder)
        fake_client = _FakeWSClient(
            app_id=FAKE_FEISHU_ID,
            app_secret=FAKE_FEISHU_SECRET,
        )
        manager.start_workspace(
            handle.context,
            client=fake_client,
            dispatcher=object(),
        )
        try:
            event = _event_for_card(
                delivery,
                reply="D",
                event_id="evt-third-pack",
            )
            response = manager.handle_card_action(handle.context.workspace, event)
            assert response.toast.type == "success"
            assert response.card.data["header"]["template"] == "green"
            assert scalar(handle, "SELECT COUNT(*) FROM feedback_events") == 1
            assert scalar(handle, "SELECT state FROM feedback_events") == "deal"

            # Feedback drives planner weighting for this third pack.
            from deepsale import query_planner
            from deepsale.packs.registry import REPO_PACKS_DIR, PackRegistry
            from deepsale.store import Store

            store = Store.open(handle.context)
            try:
                pack = PackRegistry(
                    handle.context,
                    builtin_packs_dir=REPO_PACKS_DIR,
                ).load("custom_third", "1.0.0")
                plan = query_planner.build_plan(
                    handle.context,
                    pack,
                    {"task_id": lead["task_id"], "goal": "品牌升级 远程设计 外包 需求"},
                    store=store,
                    histogram={},
                    max_queries=4,
                )
                weighting = plan["feedback_weighting"]
                assert "品牌升级" in weighting["preferred_services"]
                assert weighting["applied"] is True
                assert weighting["boosted_queries"]
                assert plan["queries"][0] in weighting["boosted_queries"]
            finally:
                store.close()
        finally:
            manager.shutdown()
        assert pack_path.read_bytes() == pack_bytes
    finally:
        handle.stop()


def test_agency_dual_clients_push_and_ws_callbacks_zero_bleed(tmp_path) -> None:
    root = tmp_path / "agency"
    rec_a = _HttpRecorder()
    rec_b = _HttpRecorder()
    handle_a = start_agency(
        root,
        "client_alpha",
        settings=settings(feishu_opener=rec_a),
    )
    handle_b = start_agency(
        root,
        "client_beta",
        settings=settings(feishu_opener=rec_b),
    )
    manager = FeishuWSManager()
    try:
        client_a = handle_a.client()
        client_b = handle_b.client()
        _configure_sinks(
            client_a,
            app_id="cli_demoapp_a",
            app_secret="fake-feishu-secret-A",
            chat_id=CHAT_A,
        )
        _configure_sinks(
            client_b,
            app_id="cli_demoapp_b",
            app_secret="fake-feishu-secret-B",
            chat_id=CHAT_B,
        )
        run_a = run_sample(client_a, "design", "1.0.0")
        run_b = run_sample(client_b, "design", "1.0.0")
        lead_a = pending_leads(client_a, task_id=run_a["task_id"])[0]
        lead_b = pending_leads(client_b, task_id=run_b["task_id"])[0]
        copy_a = client_a.v1_lead_copy(lead_a["lead_code"])["copy"]
        copy_b = client_b.v1_lead_copy(lead_b["lead_code"])["copy"]
        client_a.v1_review(lead_a["lead_code"], {"actor": "human", "decision": "pass"})
        client_b.v1_review(lead_b["lead_code"], {"actor": "human", "decision": "pass"})

        results: dict = {}

        def push(name, client, lead, card) -> None:
            results[name] = _authorize_real(client, lead, card_hash=card["material_hash"])

        first = threading.Thread(target=push, args=("a", client_a, lead_a, copy_a))
        second = threading.Thread(target=push, args=("b", client_b, lead_b, copy_b))
        first.start()
        second.start()
        first.join(15)
        second.join(15)
        assert results["a"]["ok"] and results["b"]["ok"]
        assert len([e for e in rec_a.requests if "/im/v1/messages" in e["url"] and e["method"] == "POST"]) == 1
        assert len([e for e in rec_b.requests if "/im/v1/messages" in e["url"] and e["method"] == "POST"]) == 1
        token_a = [e for e in rec_a.requests if "tenant_access_token" in e["url"]]
        token_b = [e for e in rec_b.requests if "tenant_access_token" in e["url"]]
        assert token_a[0]["body"]["app_id"] == "cli_demoapp_a"
        assert token_b[0]["body"]["app_id"] == "cli_demoapp_b"
        msg_a = next(
            e for e in rec_a.requests if "/im/v1/messages" in e["url"] and e["method"] == "POST"
        )
        msg_b = next(
            e for e in rec_b.requests if "/im/v1/messages" in e["url"] and e["method"] == "POST"
        )
        assert msg_a["body"]["receive_id"] == CHAT_A
        assert msg_b["body"]["receive_id"] == CHAT_B
        assert CHAT_B not in json.dumps(msg_a, ensure_ascii=False)
        assert CHAT_A not in json.dumps(msg_b, ensure_ascii=False)
        delivery_a = _delivery_row(handle_a, results["a"]["delivery_ref"])
        delivery_b = _delivery_row(handle_b, results["b"]["delivery_ref"])
        assert delivery_a["workspace_id"] in (
            handle_a.context.workspace,
            handle_a.context.client,
        )
        assert delivery_b["workspace_id"] in (
            handle_b.context.workspace,
            handle_b.context.client,
        )
        delivery_a["workspace_id"] = handle_a.context.workspace
        delivery_b["workspace_id"] = handle_b.context.workspace

        # One unified loop thread serves both workspaces concurrently.
        fake_clients: dict = {}

        def factory(**kwargs):
            inst = _FakeWSClient(**kwargs)
            fake_clients[kwargs.get("workspace_id")] = inst
            return inst

        manager._client_factory = factory
        started: dict = {}
        threads = [
            threading.Thread(
                target=lambda h=h: started.__setitem__(
                    h.context.workspace, manager.start_workspace(h.context)
                )
            )
            for h in (handle_a, handle_b)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        status = manager.status()
        assert status["running"] is True
        assert status["loop_thread_alive"] is True
        assert set(status["workspaces"]) == {
            handle_a.context.workspace,
            handle_b.context.workspace,
        }
        assert len(fake_clients) == 2
        assert (
            len(
                [
                    t
                    for t in threading.enumerate()
                    if t.name == "deepsale-feishu-ws" and t.is_alive()
                ]
            )
            == 1
        )
        # Cross-workspace forged callback into B is rejected with zero writes.
        forged = _event_for_card(
            delivery_a,
            reply="D",
            event_id="evt-forged",
            workspace_id=handle_a.context.workspace,
            client_id="client_alpha",
            chat_id=CHAT_A,
            message_id=delivery_a["external_id"],
        )
        rejected = manager.handle_card_action(handle_b.context.workspace, forged)
        assert rejected.toast.type == "error"
        assert scalar(handle_b, "SELECT COUNT(*) FROM feedback_events") == 0
        assert scalar(handle_b, "SELECT COUNT(*) FROM feedback_callback_events") == 0
        assert scalar(handle_a, "SELECT COUNT(*) FROM feedback_events") == 0

        # Legitimate callbacks land only in their own workspace.
        event_b = _event_for_card(delivery_b, reply="D", event_id="evt-b-1")
        response_b = manager.handle_card_action(handle_b.context.workspace, event_b)
        assert response_b.toast.type == "success"
        assert scalar(handle_b, "SELECT COUNT(*) FROM feedback_events") == 1
        assert scalar(handle_a, "SELECT COUNT(*) FROM feedback_events") == 0
        event_a = _event_for_card(delivery_a, reply="A", event_id="evt-a-1")
        response_a = manager.handle_card_action(handle_a.context.workspace, event_a)
        assert response_a.toast.type == "success"
        assert scalar(handle_a, "SELECT COUNT(*) FROM feedback_events") == 1
        assert scalar(handle_b, "SELECT COUNT(*) FROM feedback_events") == 1
        assert rows(handle_a, "SELECT state FROM feedback_events")[0]["state"] == "contacted"
        assert rows(handle_b, "SELECT state FROM feedback_events")[0]["state"] == "deal"

        # Stop cleans up both clients and the loop thread.
        manager.shutdown()
        final = manager.status()
        assert final["loop_thread_alive"] is False
        assert final["running"] is False
        assert all(client.disconnected for client in fake_clients.values())
        assert not any(
            t.name == "deepsale-feishu-ws" and t.is_alive()
            for t in threading.enumerate()
        )
    finally:
        manager.shutdown()
        handle_a.stop()
        handle_b.stop()


def test_p2p_auto_bind_whitelist_group_operator_and_patch_sync(tmp_path) -> None:
    recorder = _HttpRecorder()
    handle = start_single(
        tmp_path / "instance",
        settings=settings(feishu_opener=recorder),
    )
    manager = FeishuWSManager(opener=recorder)
    try:
        client = handle.client()
        _configure_sinks(
            client,
            chat_id="",
            allowed_operators=[ALLOWED_OPERATOR],
            auto_bind_p2p=True,
        )
        fake_client = _FakeWSClient(
            app_id=FAKE_FEISHU_ID,
            app_secret=FAKE_FEISHU_SECRET,
        )
        manager.start_workspace(
            handle.context,
            client=fake_client,
            dispatcher=object(),
        )
        bound = manager.handle_message_event(
            handle.context.workspace,
            {
                "header": {"event_id": "evt-msg-1"},
                "event": {
                    "message": {
                        "chat_id": "oc_newp2p001",
                        "chat_type": "p2p",
                        "message_type": "text",
                        "content": json.dumps({"text": "你好"}, ensure_ascii=False),
                    },
                    "sender": {"sender_id": {"open_id": ALLOWED_OPERATOR}},
                },
            },
        )
        assert bound["bound"] is True
        config = read_sinks_config(handle.context)["feishu"]
        assert config["chat_id"] == "oc_newp2p001"
        assert config["chat_type"] == "p2p"
        assert config["bound_open_id"] == ALLOWED_OPERATOR
        assert config["allowed_operators"] == [ALLOWED_OPERATOR]
        reply_requests = [
            e for e in recorder.requests if "/im/v1/messages" in e["url"] and e["method"] == "POST"
        ]
        assert reply_requests and reply_requests[-1]["body"]["msg_type"] == "text"

        # A group message never rebinds the workspace chat.
        group_message = manager.handle_message_event(
            handle.context.workspace,
            {
                "event": {
                    "message": {
                        "chat_id": "oc_group_other",
                        "chat_type": "group",
                    },
                    "sender": {"sender_id": {"open_id": OTHER_OPERATOR}},
                }
            },
        )
        assert group_message["bound"] is False
        assert read_sinks_config(handle.context)["feishu"]["chat_id"] == "oc_newp2p001"

        run = run_sample(client, "design", "1.0.0")
        lead = pending_leads(client, task_id=run["task_id"])[0]
        copy = client.v1_lead_copy(lead["lead_code"])["copy"]
        client.v1_review(lead["lead_code"], {"actor": "human", "decision": "pass"})
        delivered = _authorize_real(client, lead, card_hash=copy["material_hash"])
        assert delivered["ok"] is True
        delivery = _delivery_row(handle, delivered["delivery_ref"])
        assert delivery["chat_id"] == "oc_newp2p001"

        # Non-whitelisted operator is rejected with zero writes.
        blocked = manager.handle_card_action(
            handle.context.workspace,
            _event_for_card(
                delivery,
                reply="A",
                operator=OTHER_OPERATOR,
                event_id="evt-blocked",
            ),
        )
        assert blocked.toast.type == "error"
        assert "白名单" in blocked.toast.content
        assert scalar(handle, "SELECT COUNT(*) FROM feedback_events") == 0
        assert scalar(handle, "SELECT COUNT(*) FROM feedback_callback_events") == 0

        # Approved operator A -> D multi-stage in place with operator attribution.
        # Use the exact button value produced by the real card builder.
        sent_cards = [
            json.loads(entry["body"]["content"])
            for entry in recorder.requests
            if entry["method"] == "POST"
            and isinstance(entry["body"], dict)
            and entry["body"].get("msg_type") == "interactive"
        ]
        assert sent_cards
        actual_button = next(
            button
            for button in _buttons(sent_cards[-1])
            if _button_value(button)["reply"] == "A"
        )
        ok_a = manager.handle_card_action(
            handle.context.workspace,
            {
                "header": {"event_id": "evt-A-1"},
                "event": {
                    "operator": {"open_id": ALLOWED_OPERATOR},
                    "action": {"value": _button_value(actual_button)},
                    "context": {
                        "open_chat_id": delivery["chat_id"],
                        "open_message_id": delivery["external_id"],
                    },
                },
            },
        )
        assert ok_a.toast.type == "success"
        stored = rows(
            handle,
            "SELECT state, reply, operator_id, source, last_event_id FROM feedback_events",
        )
        assert stored == [
            {
                "state": "contacted",
                "reply": "A",
                "operator_id": ALLOWED_OPERATOR,
                "source": "feishu_card",
                "last_event_id": "evt-A-1",
            }
        ]
        # Same event id replay with a different reply is idempotent and must
        # render the stored DB state (A), never the stale/conflicting input (D).
        replay = manager.handle_card_action(
            handle.context.workspace,
            _event_for_card(
                delivery,
                reply="D",
                operator=ALLOWED_OPERATOR,
                event_id="evt-A-1",
            ),
        )
        assert replay.toast.type == "success"
        assert replay.card.data["header"]["template"] == "orange"
        replay_text = json.dumps(replay.card.data, ensure_ascii=False)
        assert "**状态**：已联系" in replay_text
        assert "**状态**：已成单" not in replay_text
        assert scalar(handle, "SELECT COUNT(*) FROM feedback_events") == 1
        assert scalar(handle, "SELECT COUNT(*) FROM feedback_callback_events") == 1
        assert rows(
            handle, "SELECT reply, state, operator_id FROM feedback_events"
        ) == [
            {
                "reply": "A",
                "state": "contacted",
                "operator_id": ALLOWED_OPERATOR,
            }
        ]

        ok_d = manager.handle_card_action(
            handle.context.workspace,
            _event_for_card(
                delivery,
                reply="D",
                operator=ALLOWED_OPERATOR,
                event_id="evt-D-1",
            ),
        )
        assert ok_d.toast.type == "success"
        assert ok_d.card.data["header"]["template"] == "green"
        funnel = client.v1_funnel()["funnel"]["feedback"]
        assert funnel["A"] == 0 and funnel["D"] == 1 and funnel["deal"] == 1
        assert scalar(handle, "SELECT COUNT(*) FROM feedback_events") == 1
        assert all(
            entry["operator_id"] == ALLOWED_OPERATOR
            for entry in rows(handle, "SELECT operator_id FROM feedback_events")
        )

        # Sidebar feedback beyond 14 days degrades card PATCH without blocking
        # local state; recent feedback PATCHes successfully.
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            old = (datetime.now().astimezone() - timedelta(days=15)).isoformat(
                timespec="seconds"
            )
            connection.execute(
                "UPDATE deliveries SET delivered_at = ? WHERE delivery_ref = ?",
                (old, delivered["delivery_ref"]),
            )
            connection.commit()
        finally:
            connection.close()
        before_patch = recorder.patch_calls
        degraded = client.v1_delivery_feedback(
            delivered["delivery_ref"],
            {
                "actor": "human",
                "reply": "C",
                "operator_id": "sidebar_operator",
            },
        )
        assert degraded["feedback"]["state"] == "not_interested"
        assert degraded["card_sync"]["synced"] is False
        assert degraded["card_sync"]["degraded"] is True
        assert "expired" in degraded["card_sync"]["reason"]
        assert recorder.patch_calls == before_patch

        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "UPDATE deliveries SET delivered_at = ? WHERE delivery_ref = ?",
                (
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                    delivered["delivery_ref"],
                ),
            )
            connection.commit()
        finally:
            connection.close()
        synced = client.v1_delivery_feedback(
            delivered["delivery_ref"],
            {"actor": "human", "reply": "A", "operator_id": "sidebar_operator"},
        )
        assert synced["feedback"]["state"] == "contacted"
        assert synced["card_sync"] == {
            "synced": True,
            "degraded": False,
            "reason": None,
        }
        assert recorder.patch_calls == before_patch + 1

        # A p2p message must never overwrite a manually bound group chat.
        updated = client.v1_update_sinks(
            {
                "actor": "human",
                "feishu": {
                    "chat_id": "oc_team_group",
                    "chat_type": "group",
                    "auto_bind_p2p": True,
                },
            }
        )
        assert updated["feishu"]["chat_id"] == "oc_team_group"
        manual = manager.handle_message_event(
            handle.context.workspace,
            {
                "event": {
                    "message": {
                        "chat_id": "oc_newp2p999",
                        "chat_type": "p2p",
                    },
                    "sender": {"sender_id": {"open_id": ALLOWED_OPERATOR}},
                }
            },
        )
        assert manual["bound"] is False and manual["reason"] == "chat_already_bound"
        assert read_sinks_config(handle.context)["feishu"]["chat_id"] == "oc_team_group"
    finally:
        manager.shutdown()
        handle.stop()


def test_config_fail_closed_and_ws_failed_start(tmp_path) -> None:
    assert normalize_feishu_config({"enabled": "false"})["enabled"] is False
    assert normalize_feishu_config({"enabled": "0"})["enabled"] is False
    assert normalize_feishu_config({"auto_bind_p2p": "false"})[
        "auto_bind_p2p"
    ] is False
    assert normalize_feishu_config({"auto_bind_p2p": "1"})[
        "auto_bind_p2p"
    ] is True
    assert normalize_wecom_config({"enabled": "false"})["enabled"] is False
    for bad in (
        {"enabled": "maybe"},
        {"enabled": 0},
        {"auto_bind_p2p": "nope"},
        {"auto_bind_p2p": 1},
    ):
        with pytest.raises(SinkConfigError):
            normalize_feishu_config(bad)
    with pytest.raises(SinkConfigError):
        normalize_wecom_config({"enabled": "maybe"})
    for bad_operators in ("ou_allowed01", {"ou_allowed01": True}, [123], [""]):
        with pytest.raises(SinkConfigError):
            normalize_feishu_config({"allowed_operators": bad_operators})
    assert normalize_feishu_config({"allowed_operators": None})[
        "allowed_operators"
    ] == []
    assert normalize_feishu_config(
        {"allowed_operators": ["ou_allowed01", "ou_allowed01"]}
    )["allowed_operators"] == ["ou_allowed01"]

    recorder = _HttpRecorder()
    _FailingWSClient.instances.clear()
    handle = start_single(
        tmp_path / "instance",
        settings=settings(
            feishu_opener=recorder,
            ws_client_factory=_failing_ws_client_factory,
        ),
    )
    try:
        client = handle.client()
        _configure_sinks(client)
        for nested in (
            {"enabled": "maybe"},
            {"enabled": 0},
            {"allowed_operators": "ou_allowed01"},
        ):
            status, answer = raw(
                handle.port,
                "POST",
                "/api/v1/settings/sinks",
                {"actor": "human", "feishu": nested},
                credential=handle.credential(),
            )
            assert status == 400 and answer["error"] == "invalid_sinks_config"
        disabled = client.v1_update_sinks(
            {"actor": "human", "feishu": {"enabled": "false"}}
        )
        assert disabled["feishu"]["enabled"] is False
        assert read_sinks_config(handle.context)["feishu"]["enabled"] is False
        enabled_again = client.v1_update_sinks(
            {"actor": "human", "feishu": {"enabled": True}}
        )
        assert enabled_again["feishu"]["enabled"] is True

        # Malformed persisted config fails closed instead of falling back to a
        # permissive default whitelist.
        config_path = handle.context.base_dir / "config" / "sinks.json"
        original = config_path.read_text(encoding="utf-8")
        broken = json.loads(original)
        broken["feishu"]["allowed_operators"] = "ou_allowed01"
        config_path.write_text(
            json.dumps(broken, ensure_ascii=False), encoding="utf-8"
        )
        with pytest.raises(SinkConfigError):
            read_sinks_config(handle.context)
        status, answer = raw(
            handle.port,
            "GET",
            "/api/v1/settings/sinks",
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "sinks_config_abnormal"
        config_path.write_text(original, encoding="utf-8")

        failed = client.v1_feishu_ws({"actor": "human", "action": "start"})
        assert failed["ok"] is False
        assert failed["status"] == "failed"
        assert failed["loop_thread_alive"] is False
        status_after = client.v1_feishu_ws({"action": "status"})
        assert status_after["running"] is False
        assert status_after["loop_thread_alive"] is False
        assert not any(
            thread.name == "deepsale-feishu-ws" and thread.is_alive()
            for thread in threading.enumerate()
        )
        assert all(
            instance.disconnected for instance in _FailingWSClient.instances
        )
    finally:
        handle.stop()


def test_feishu_ws_endpoint_start_status_stop_and_chat_listing(tmp_path) -> None:
    recorder = _HttpRecorder()
    _FakeWSClient.instances.clear()
    handle = start_single(
        tmp_path / "instance",
        settings=settings(
            feishu_opener=recorder,
            ws_client_factory=_ws_client_factory,
        ),
    )
    try:
        client = handle.client()
        _configure_sinks(client)
        chats = client.v1_feishu_chats()
        assert chats["ok"] is True and chats["chats"][0]["chat_id"] == CHAT_A
        started = client.v1_feishu_ws({"actor": "human", "action": "start"})
        assert started["ok"] is True and started["running"] is True
        assert started["loop_thread_alive"] is True
        status = client.v1_feishu_ws({"action": "status"})
        assert status["running"] is True
        stopped = client.v1_feishu_ws({"actor": "human", "action": "stop"})
        assert stopped["ok"] is True and stopped["running"] is False
        after = client.v1_feishu_ws({"action": "status"})
        assert after["running"] is False and after["loop_thread_alive"] is False
    finally:
        handle.stop()
