"""Phase 2C-1: pre-push card copy, hard gates and workspace-scoped D cases."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from p2a_harness import (
    pending_leads,
    raw,
    rows,
    run_sample,
    scalar,
    settings,
    start_single,
)
from deepsale import card_copy


def _update_lead_platform(handle, lead_code: str, platform: str, source_url: str | None = None) -> None:
    connection = sqlite3.connect(str(handle.context.db_path))
    try:
        connection.execute(
            "UPDATE sources SET platform = ? WHERE source_id = "
            "(SELECT source_id FROM leads WHERE code = ?)",
            (platform, lead_code),
        )
        if source_url is not None:
            connection.execute(
                "UPDATE sources SET source_url = ?, canonical_url = ? WHERE source_id = "
                "(SELECT source_id FROM leads WHERE code = ?)",
                (source_url, source_url, lead_code),
            )
        connection.commit()
    finally:
        connection.close()


def _write_llm_secrets(handle) -> None:
    path = handle.context.secrets_path
    path.write_text(
        "DEEPSALE_LLM_BASE_URL=https://example.invalid/v1\n"
        "DEEPSALE_LLM_API_KEY=fake-key-for-tests\n"
        "DEEPSALE_LLM_MODEL=synthetic-model\n",
        encoding="utf-8",
    )


class _FakeResponse:
    def __init__(self, status: int, payload: dict) -> None:
        self.status = status
        self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def getcode(self) -> int:
        return self.status

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        pass


class _FakeLLM:
    def __init__(self, content: dict | None = None, *, mode: str = "ok") -> None:
        self.calls: list[dict] = []
        self.mode = mode
        self.content = content or {
            "first_touch": "看到你在忙新品包装设计，我们常做这类项目，想先问下你最想先解决哪一块？",
            "comment": "已私信你，方便时看下",
            "who": "品牌方负责人本人，需求明确，可远程沟通。",
            "what": "需要包装设计支持，交付时间待确认。",
            "approach": "先围绕新品包装范围确认需求，再约进一步沟通。",
            "post_summary": "对方正在寻找新品包装设计团队。",
        }

    def __call__(self, request, timeout=None):
        del timeout
        body = json.loads(request.data.decode("utf-8")) if request.data else {}
        self.calls.append(body)
        if self.mode == "timeout":
            raise TimeoutError("synthetic timeout")
        return _FakeResponse(
            200,
            {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(self.content, ensure_ascii=False)
                        }
                    }
                ]
            },
        )


@pytest.fixture
def service(tmp_path):
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        yield handle
    finally:
        handle.stop()


def test_card_copy_fields_zero_machine_fields_and_fallback(service) -> None:
    client = service.client()
    run = run_sample(client, "design", "1.0.0", marker="COPY-MARK")
    lead = pending_leads(client, task_id=run["task_id"])[0]
    _update_lead_platform(
        service,
        lead["lead_code"],
        "xiaohongshu",
        "https://example.invalid/xhs/post/1?xsec_token=keep-me&a=1",
    )
    body = client.v1_lead_copy(lead["lead_code"])
    card = body["copy"]
    assert card["platform"] == "xiaohongshu"
    assert card["platform_label"] == "小红书"
    assert card["first_touch_label"] == "私信"
    assert card["supports_comment"] is True
    assert card["comment_label"] == "评论"
    assert card["source_link_label"] == "打开小红书原文"
    assert card["source_url"].endswith("?xsec_token=keep-me&a=1")
    assert card["source_link_text"].startswith("[打开小红书原文](")
    assert card["generation_mode"] == "fallback"
    assert card["fallback_reason"] and "密钥" not in card["fallback_reason"]
    assert 8 <= len(card["first_touch"]) <= 62
    assert 3 <= len(card["comment"]) <= 26
    assert card["value_headline"].startswith("【")
    assert card["lead_code"] == lead["lead_code"]
    rendered = json.dumps(card, ensure_ascii=False)
    for token in card_copy.FORBIDDEN_MACHINE_TOKENS:
        assert token not in rendered
    assert "COPY-MARK" not in card["post_summary"]
    assert card["material_hash"] == card_copy.card_material_hash(card)
    assert card_copy.verify_card_material_hash(card) is True

    # Missing or dangerous URLs become the safe display copy.
    _update_lead_platform(service, lead["lead_code"], "custom_forum", "javascript:alert(1)")
    body = client.v1_lead_copy(lead["lead_code"], regenerate=True)
    card = body["copy"]
    assert card["platform"] == "custom_forum"
    assert card["platform_label"] == "custom_forum"
    assert card["first_touch_label"] == "首触达话术"
    assert card["supports_comment"] is False
    assert card["comment"] == ""
    assert card["source_link_label"] == "打开custom_forum原文"
    assert card["source_url"] == ""
    assert card["source_link_text"] == "原文链接不可用"


def test_banned_words_machine_fields_and_anti_hallucination_gates(service) -> None:
    client = service.client()
    run = run_sample(client, "design", "1.0.0")
    lead = pending_leads(client, task_id=run["task_id"])[0]
    _update_lead_platform(service, lead["lead_code"], "xiaohongshu")
    card = client.v1_lead_copy(lead["lead_code"])["copy"]
    source_text = lead["text"]
    base_problems = card_copy.validate_card_copy_fields(
        card,
        source_text=source_text,
        cases=[],
    )
    assert base_problems == []

    for word in card_copy.FORBIDDEN_TOUCH_WORDS:
        bad = dict(card)
        bad["first_touch"] = "看到你提到细节，想先问下你现在%s怎么安排？" % word
        if len(bad["first_touch"]) > 62:
            bad["first_touch"] = bad["first_touch"][:60] + "？"
        problems = card_copy.validate_card_copy_fields(
            bad, source_text=source_text, cases=[]
        )
        assert "banned_word_in_first_touch" in problems, word
        bad_comment = dict(card)
        bad_comment["comment"] = "想问下%s" % word
        problems = card_copy.validate_card_copy_fields(
            bad_comment, source_text=source_text, cases=[]
        )
        assert "banned_word_in_comment" in problems, word

    machine = dict(card)
    machine["post_summary"] = "high_ticket_v1 结论"
    problems = card_copy.validate_card_copy_fields(
        machine, source_text=source_text, cases=[]
    )
    assert any(item.startswith("machine_field:post_summary") for item in problems)

    hallucinated = dict(card)
    hallucinated["first_touch"] = "看到你在忙新品包装，我们常用ZyxToolX处理这类需求，想先问下你？"
    problems = card_copy.validate_card_copy_fields(
        hallucinated, source_text=source_text, cases=[]
    )
    assert any(item.startswith("untraceable_term:ZyxToolX") for item in problems)

    served = dict(card)
    served["first_touch"] = "看到你在找包装团队，我们服务过星际宇航，想先问下你的需求？"
    problems = card_copy.validate_card_copy_fields(
        served, source_text=source_text, cases=[]
    )
    assert any(item.startswith("untraceable_claim:") for item in problems)

    traceable = dict(card)
    traceable["first_touch"] = "看到你在找packaging团队，我们也做这类项目，想先问下你呢？"
    problems = card_copy.validate_card_copy_fields(
        traceable, source_text=source_text + " packaging design", cases=[]
    )
    assert not any(item.startswith("untraceable_term:") for item in problems)
    assert not any(item.startswith("untraceable_claim:") for item in problems)

    tampered = dict(card)
    tampered["first_touch"] = card["first_touch"] + "！"
    assert card_copy.verify_card_material_hash(tampered) is False


def test_safe_source_url_rejects_dangerous_schemes_and_keeps_query() -> None:
    safe = "https://example.invalid/p/1?xsec_token=abc&ref=feed"
    assert card_copy.safe_source_url(safe) == safe
    for bad in (
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:text/html,<script>1</script>",
        "file:///etc/passwd",
        "vbscript:msgbox(1)",
        "",
        "not a url",
        "https://example.invalid/p 1",
    ):
        assert card_copy.safe_source_url(bad) == "", bad


def test_llm_cache_hit_regenerate_and_deterministic_fallbacks(service) -> None:
    client = service.client()
    _write_llm_secrets(service)
    # Replace the service's opener is not possible after start; start a second
    # instance with the same workspace root and a fake model opener.
    service.stop()
    fake = _FakeLLM()
    handle = start_single(Path(service.context.root), settings=settings(llm_opener=fake))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        lead = pending_leads(client, task_id=run["task_id"])[0]
        _update_lead_platform(handle, lead["lead_code"], "xiaohongshu")
        first = client.v1_lead_copy(lead["lead_code"])
        assert first["copy"]["generation_mode"] == "llm"
        assert first["from_cache"] is False
        assert len(fake.calls) == 1
        material = first["copy"]["material_hash"]
        second = client.v1_lead_copy(lead["lead_code"])
        assert second["from_cache"] is True
        assert second["copy"]["material_hash"] == material
        assert len(fake.calls) == 1
        regenerated = client.v1_lead_copy(lead["lead_code"], regenerate=True)
        assert regenerated["from_cache"] is False
        assert regenerated["copy"]["material_hash"] == material
        assert len(fake.calls) == 2

        # Invalid LLM output (banned word) must degrade to the template.
        fake.content = {
            "first_touch": "看到你在忙新品包装，想先问下你的预算怎么安排？",
            "comment": "已私信你，方便时看下",
            "who": "品牌方负责人本人。",
            "what": "需要包装设计支持。",
            "approach": "先确认需求范围。",
            "post_summary": "对方正在寻找包装设计团队。",
        }
        bad = client.v1_lead_copy(lead["lead_code"], regenerate=True)["copy"]
        assert bad["generation_mode"] == "fallback"
        assert "合规校验" in bad["fallback_reason"]

        # Timeout also degrades deterministically, never leaking a stack/secret.
        fake.mode = "timeout"
        timed = client.v1_lead_copy(lead["lead_code"], regenerate=True)["copy"]
        assert timed["generation_mode"] == "fallback"
        assert "超时" in timed["fallback_reason"]
        assert "fake-key-for-tests" not in json.dumps(timed, ensure_ascii=False)

        # A pack-only English technical term (AIGC exists in design pack.json)
        # must still fail tracing when it never appears in the original post.
        fake.mode = "ok"
        fake.content = {
            "first_touch": "看到你在忙新品包装，我们用AIGC出图，想先问下你最想先解决哪块？",
            "comment": "已私信你，方便时看下",
            "who": "品牌方负责人本人。",
            "what": "需要包装设计支持。",
            "approach": "先确认需求范围。",
            "post_summary": "对方正在寻找包装设计团队。",
        }
        pack_only = client.v1_lead_copy(lead["lead_code"], regenerate=True)["copy"]
        assert pack_only["generation_mode"] == "fallback"
        assert "合规校验" in pack_only["fallback_reason"]
    finally:
        handle.stop()


def test_anti_hallucination_punctuation_pack_only_and_history_brand_case(
    service,
) -> None:
    client = service.client()
    run = run_sample(client, "design", "1.0.0")
    lead = pending_leads(client, task_id=run["task_id"])[0]
    _update_lead_platform(service, lead["lead_code"], "xiaohongshu")
    card = client.v1_lead_copy(lead["lead_code"])["copy"]
    source_text = lead["text"]
    pack_document = json.loads(
        (Path(__file__).resolve().parent.parent / "packs" / "design" / "pack.json").read_text(
            encoding="utf-8"
        )
    )
    assert "AIGC" in json.dumps(pack_document, ensure_ascii=False)
    assert "AIGC" not in source_text

    block_cases = (
        ("看到你在找团队，服务过：星际宇航，想先问下你？", "untraceable_claim"),
        ("看到你在找团队，服务过，星际宇航，想先问下你？", "untraceable_claim"),
        ("看到你在找团队，合作过、星际宇航，想先问下你？", "untraceable_claim"),
        ("看到你在找团队，做过—星际宇航，想先问下你？", "untraceable_claim"),
        (
            "看到你在找团队，服务过（比如星际宇航），想先问下你？",
            "untraceable_claim",
        ),
        ("看到你在找团队，合作过【星际宇航】，想先问下你？", "untraceable_claim"),
        ("看到你在找团队，做过(星际宇航)，想先问下你？", "untraceable_claim"),
        ("看到你在找团队，操盘过；星际宇航，想先问下你？", "untraceable_claim"),
        ("看到你在找团队，负责过**星际宇航**，想先问下你？", "untraceable_claim"),
        ("看到你在找团队，经手过/星际宇航，想先问下你？", "untraceable_claim"),
        (
            "看到你在找团队，服务过\u200b星际宇航，想先问下你？",
            "untraceable_claim",
        ),
        ("我们帮星际宇航做过项目，想先问下你现在的需求？", "untraceable_claim"),
        ("看到你在找团队，我们用AIGC出图，想先问下你呢？", "untraceable_term"),
        ("看到你在找团队，我们常用Figma来做，想先问下你呢？", "untraceable_term"),
        ("我们服务过星河品牌，想先问下你现在的需求？", "untraceable_claim"),
    )
    for text, expected in block_cases:
        bad = dict(card)
        bad["first_touch"] = text
        if expected == "untraceable_claim":
            cases = [
                {
                    "lead_code": "DS-000001",
                    "service_label": "包装设计",
                    "summary": "DS-000001 · 包装设计：我们服务过星河品牌",
                }
            ]
        else:
            cases = []
        problems = card_copy.validate_card_copy_fields(
            bad,
            source_text=source_text,
            pack_document=pack_document,
            cases=cases,
        )
        assert any(item.startswith(expected) for item in problems), (text, problems)

    # Same claim passes only when the brand actually exists in the original post.
    traceable = dict(card)
    traceable["first_touch"] = "看到你在找团队，服务过：星际宇航，想先问下你？"
    problems = card_copy.validate_card_copy_fields(
        traceable,
        source_text=source_text + "\n星际宇航",
        cases=[],
    )
    assert not any(item.startswith("untraceable_claim") for item in problems)

    # Generic non-brand phrases and conversational closers are not hallucinated
    # client brands and must not be false positives.
    positive = dict(card)
    positive["first_touch"] = "我们服务过类似项目，聊聊看"
    problems = card_copy.validate_card_copy_fields(
        positive,
        source_text=source_text,
        pack_document=pack_document,
        cases=[],
    )
    assert problems == [], problems


def test_history_d_cases_are_same_workspace_and_same_pack_only(tmp_path) -> None:
    handle_one = start_single(tmp_path / "ws-one", settings=settings())
    handle_two = start_single(tmp_path / "ws-two", settings=settings())
    try:
        client = handle_one.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        assert len(pending) == 2
        first_lead, second_lead = pending[0], pending[1]
        client.v1_review(first_lead["lead_code"], {"actor": "human", "decision": "pass"})
        delivered = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": first_lead["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": first_lead["content_revision"],
            }
        )
        client.v1_delivery_feedback(delivered["delivery_ref"], {"actor": "human", "reply": "D"})
        copy_two = client.v1_lead_copy(second_lead["lead_code"])["copy"]
        assert copy_two["reference_cases_used"]
        assert any(first_lead["lead_code"] in item for item in copy_two["reference_cases_used"])

        # A different pack in the same workspace never reads this pack's D case.
        travel_run = run_sample(client, "travel", "1.0.0")
        travel_lead = pending_leads(client, task_id=travel_run["task_id"])[0]
        travel_copy = client.v1_lead_copy(travel_lead["lead_code"])["copy"]
        assert travel_copy["reference_cases_used"] == []

        # Another workspace with the same pack stays isolated and sees no case.
        client_two = handle_two.client()
        run_two = run_sample(client_two, "design", "1.0.0")
        lead_two = pending_leads(client_two, task_id=run_two["task_id"])[0]
        copy_other = client_two.v1_lead_copy(lead_two["lead_code"])["copy"]
        assert copy_other["reference_cases_used"] == []
    finally:
        handle_one.stop()
        handle_two.stop()


def test_lead_copy_api_rejects_cross_client_and_bad_fields(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        lead = pending_leads(client, task_id=run["task_id"])[0]
        status, answer = raw(
            handle.port,
            "GET",
            "/api/v1/leads/%s/copy?evil=1" % lead["lead_code"],
            credential=handle.credential(),
        )
        assert status == 400 and answer["error"] == "field_not_allowed"
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/leads/%s/copy" % lead["lead_code"],
            {"actor": "human", "evil": 1},
            credential=handle.credential(),
        )
        assert status == 400 and answer["error"] == "field_not_allowed"
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/leads/%s/copy" % lead["lead_code"],
            {"actor": "model"},
            credential=handle.credential(),
        )
        assert status == 403 and answer["error"] == "unauthorized_actor"
        status, answer = raw(
            handle.port,
            "GET",
            "/api/v1/leads/DS-999999/copy",
            credential=handle.credential(),
        )
        assert status == 404 and answer["error"] == "lead_missing"
        ok = client.v1_lead_copy(lead["lead_code"])
        assert ok["ok"] is True
        assert scalar(handle, "SELECT COUNT(*) FROM card_copy_cache") == 1
    finally:
        handle.stop()
