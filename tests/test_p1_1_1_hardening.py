"""Focused Phase 1.1.1 hardening regressions (five scoped fixes)."""

from __future__ import annotations

import copy
import importlib.util
import json
import re
from pathlib import Path

from c_harness import signals_from_batch
from deepsale import feedback_profile
from deepsale.evidence import verify_evidence_quote
from deepsale.feedback_profile import (
    apply_feedback_calibration,
    build_feedback_profile,
    match_service_categories,
)
from deepsale.llm_judge import LLMJudgeConfig, OpenAICompatibleJudgeClient
from deepsale.models import LeadSignal, SourceLocator
from deepsale.packs.base import IndustryPack
from deepsale.prefilter import evaluate_declarative_rules, extract_signal_parts
from deepsale.prompt_builder import build_judge_system_prompt
from test_p1_1b_llm_and_calibration import (
    MockLLMServer,
    SECRET,
    _calibration_case,
    _chat_payload,
    _insert_decision,
    _lead_row,
    _semantic_content,
    _setup,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKS_DIR = REPO_ROOT / "packs"
EVAL_PATH = REPO_ROOT / "tools" / "eval_judge.py"


def _load_pack(name: str) -> tuple[dict, IndustryPack]:
    document = json.loads(
        (PACKS_DIR / name / "pack.json").read_text(encoding="utf-8")
    )
    return document, IndustryPack.from_dict(document)


def _signal(text: str) -> LeadSignal:
    return LeadSignal(
        locator=SourceLocator("xiaohongshu", "post", "SRC-P111-1"),
        canonical_url="https://example.invalid/xhs/post/SRC-P111-1",
        text=text,
        author_id="sample_author",
        author_display="SAMPLE AUTHOR",
        published_at="2026-12-10T10:00:00+08:00",
        observed_at="2026-12-13T08:00:00+08:00",
        city="SAMPLE-CITY-A",
        parent_stable_source_id=None,
        extended={},
        driver_id="sim-x",
        observation_id="obs-p111-1",
    )


def _load_eval_module():
    spec = importlib.util.spec_from_file_location("deepsale_eval_p111", EVAL_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# --- Fix 1: llm_judge invalid JSON retry -----------------------------------


def test_invalid_json_retries_once_with_strict_reminder_and_no_pin(tmp_path) -> None:
    with MockLLMServer(
        lambda body, index: (
            _chat_payload("not a valid json object")
            if index == 0
            else _chat_payload(_semantic_content())
        )
    ) as server:
        store, context, spec, batch, _ = _setup(tmp_path)
        signal = signals_from_batch(batch)[0]
        config = LLMJudgeConfig(
            base_url=server.base_url,
            api_key=SECRET,
            model="primary-model",
            timeout_s=5.0,
            max_attempts=2,
        )
        assert LLMJudgeConfig(
            base_url="http://127.0.0.1:9/v1", api_key="key", model="m"
        ).timeout_s >= 30
        client = OpenAICompatibleJudgeClient(config)
        receipt = client.judge(signal, spec)
        assert receipt["transport"]["outcome"] == "ok"
        assert receipt["transport"]["attempts"] == 2
        assert receipt["transport"]["models_tried"] == ["primary-model"]
        assert client.selected_model is None
        assert client._retired_models == set()
        assert len(server.requests) == 2
        first_body = server.requests[0]["body"]
        second_body = server.requests[1]["body"]
        assert first_body["max_tokens"] >= 1200
        assert len(first_body["messages"]) == 2
        assert len(second_body["messages"]) == 2
        assert second_body["messages"][0] == first_body["messages"][0]
        assert second_body["messages"][1]["role"] == "user"
        original_user = first_body["messages"][1]["content"]
        retry_user = second_body["messages"][1]["content"]
        assert retry_user.startswith(original_user)
        reminder = retry_user[len(original_user):]
        assert "JSON" in reminder and "Markdown" in reminder
        store.close()


def test_invalid_json_twice_falls_over_to_fallback_without_pinning(tmp_path) -> None:
    with MockLLMServer(
        lambda body, index: (
            _chat_payload("not json")
            if body.get("model") == "primary-model"
            else _chat_payload(_semantic_content())
        )
    ) as server:
        store, context, spec, batch, _ = _setup(tmp_path)
        signal = signals_from_batch(batch)[0]
        config = LLMJudgeConfig(
            base_url=server.base_url,
            api_key=SECRET,
            model="primary-model",
            fallback_models=("fallback-model",),
            timeout_s=5.0,
            max_attempts=3,
        )
        client = OpenAICompatibleJudgeClient(config)
        receipt = client.judge(signal, spec)
        assert receipt["transport"]["outcome"] == "ok"
        assert receipt["transport"]["model"] == "fallback-model"
        assert receipt["transport"]["attempts"] == 3
        assert receipt["transport"]["models_tried"] == [
            "primary-model",
            "fallback-model",
        ]
        assert client.selected_model is None
        assert client._retired_models == set()
        models = [request["body"]["model"] for request in server.requests]
        assert models == ["primary-model", "primary-model", "fallback-model"]
        # One retry only on primary (even with max_attempts=3); fallback starts clean.
        assert len(server.requests[1]["body"]["messages"]) == 2
        assert len(server.requests[2]["body"]["messages"]) == 2
        assert "上一次回复不是合法 JSON" in server.requests[1]["body"]["messages"][1]["content"]
        assert "上一次回复不是合法 JSON" not in server.requests[2]["body"]["messages"][1]["content"]
        store.close()

    # No fallback model: both invalid responses exhaust the retry cleanly.
    with MockLLMServer(
        lambda body, index: _chat_payload("still not json")
    ) as server:
        store, context, spec, batch, _ = _setup(tmp_path / "no-fallback")
        signal = signals_from_batch(batch)[0]
        client = OpenAICompatibleJudgeClient(
            LLMJudgeConfig(
                base_url=server.base_url,
                api_key=SECRET,
                model="primary-model",
                timeout_s=5.0,
                max_attempts=2,
            )
        )
        receipt = client.judge(signal, spec)
        assert receipt["transport"]["outcome"] == "invalid_response"
        assert receipt["transport"]["error_code"] == "INVALID_JSON"
        assert receipt["transport"]["attempts"] == 2
        assert client.selected_model is None
        assert len(server.requests) == 2
        store.close()


def test_invalid_json_deadline_exhaustion_stops_without_overshoot(tmp_path) -> None:
    clock = [100.0]

    def responder(body, index):
        clock[0] += 1.5
        return _chat_payload("not json")

    with MockLLMServer(responder) as server:
        store, context, spec, batch, _ = _setup(tmp_path)
        signal = signals_from_batch(batch)[0]
        client = OpenAICompatibleJudgeClient(
            LLMJudgeConfig(
                base_url=server.base_url,
                api_key=SECRET,
                model="primary-model",
                fallback_models=("fallback-model",),
                timeout_s=1.0,
                max_attempts=3,
            ),
            clock_fn=lambda: clock[0],
        )
        receipt = client.judge(signal, spec)
        assert receipt["transport"]["outcome"] == "invalid_response"
        assert receipt["transport"]["error_code"] == "INVALID_JSON"
        assert receipt["transport"]["attempts"] == 1
        assert receipt["transport"]["models_tried"] == ["primary-model"]
        assert len(server.requests) == 1
        store.close()


# --- Fix 2: prompt_builder classification/side/OCR quote rule --------------


def test_judge_prompt_separates_remote_buyers_from_job_seekers_and_ocr_verbatim(
    tmp_path,
) -> None:
    store, context, spec, batch, _ = _setup(tmp_path)
    prompt = build_judge_system_prompt(spec)
    assert "远程外包" in prompt
    assert "兼职合作" in prompt
    assert "项目制/远程岗位" in prompt
    assert "仅指求职者找工作/投简历自荐" in prompt
    assert "不包含甲方/雇主本人主动招募外包或远程合作需求" in prompt
    assert "真正终端买方/客户" in prompt
    assert "直接招募远程外包/远程兼职" in prompt
    assert "第三方代运营" in prompt
    assert "第三方猎头" in prompt
    assert prompt.count("封面 OCR 存在个别错别字、乱码或标点异常") >= 2
    assert "严禁自行纠错改字" in prompt
    assert "否则原文核验失败" in prompt
    # Strict grounding invariant remains untouched: corrected OCR text fails.
    author_source = "想找靠谱团對做方案，预算充足"
    ok, _, _ = verify_evidence_quote("想找靠谱团對做方案", author_source)
    assert ok is True
    ok, _, _ = verify_evidence_quote("想找靠谱团队做方案", author_source)
    assert ok is False
    store.close()


# --- Fix 3: pure-JSON pack hardening ---------------------------------------


def test_travel_pack_negations_and_feedback_hints() -> None:
    document, pack = _load_pack("travel")
    rules = {rule["id"]: rule for rule in document["hard_rules"]}
    carpool_negations = {
        "不想拼团",
        "不要拼团",
        "不想拼车",
        "不要拼车",
        "拒绝拼团",
        "拒绝拼车",
        "不接受拼团",
        "独立成团",
        "单独包车",
        "单包车",
        "不拼房",
        "不想找搭子",
        "不要搭子",
    }
    assert carpool_negations <= set(rules["companion_carpool"]["unless_any"])
    anti_middleman = {
        "不要过来",
        "中介别来",
        "旅行社别来",
        "代理别来",
        "别找我",
        "怕转包",
        "拒绝转包",
        "不要转包",
        "不接受转包",
        "不要中介",
        "拒绝中介",
        "中介别",
        "无中介",
        "我是直客",
        "只要直客",
    }
    assert anti_middleman <= set(rules["middleman_dispatch"]["unless_any"])
    assert anti_middleman <= set(rules["trade_wholesale"]["unless_any"])
    hints = " ".join(document["feedback_hints"])
    assert "独立成团" in hints and "单独包车" in hints
    assert "buyer_active" in hints

    keep_texts = [
        "想找私人包车，拒绝拼车，独立成团",
        "不要拼团，只要单独包车",
        "可以接受单包，不想拼车",
        "不想找搭子，想包一辆车",
        "找私人包车带司机，拒绝转包",
        "只找直客，不要中介，不接受转包",
    ]
    for text in keep_texts:
        assert evaluate_declarative_rules(pack, _signal(text), stage="prefilter") is None
    rejected = evaluate_declarative_rules(
        pack, _signal("找搭子一起去新疆，拼车拼房AA分摊"), stage="prefilter"
    )
    assert rejected is not None and rejected.code == "peer_carpool_excluded"
    rejected = evaluate_declarative_rules(
        pack, _signal("派单抽成拉群派单，转包渠道合作"), stage="prefilter"
    )
    assert rejected is not None and rejected.code == "middleman_excluded"
    assert pack.rules_fingerprint


def test_aivideo_pack_remote_buyers_new_taxonomy_and_guards() -> None:
    document, pack = _load_pack("aivideo")
    taxonomy = document["service_taxonomy"]
    assert taxonomy["AI短剧/漫剧承制"] == [
        "AI短剧",
        "漫剧",
        "AI漫剧",
        "AI动画",
        "短剧承制",
        "AIGC短剧",
        "短剧制作",
    ]
    assert taxonomy["AI动效与商业视频外包"] == [
        "AI动效",
        "AIGC剪辑",
        "AI短视频制作",
        "AI视频剪辑",
        "长期AI视频合作",
        "商业视频外包",
    ]
    profile = document["buyer_profile"]
    hints = " ".join(document["feedback_hints"])
    for text in (profile, hints):
        assert "AI短剧/漫剧承制" in text or "AI短剧" in text
        assert "AI动效" in text
        assert "buyer_active + client" in text
        assert "远程兼职" in text
        assert "纯人工剪辑" in text or "纯实拍团队" in text
        assert "派单中介" in text
    indirect = set(document["indirect_intent"])
    assert {"AI短剧", "漫剧", "AI动效", "AIGC剪辑", "短剧承制"} <= indirect
    boundary_texts = [example["text"] for example in document["boundary_examples"]]
    assert any("AI短剧承制" in text for text in boundary_texts)
    assert any("AI动效" in text and "长期" in text for text in boundary_texts)
    rules = {rule["id"]: rule for rule in document["hard_rules"]}
    anti_middleman = {
        "不要过来",
        "中介别来",
        "代理别来",
        "怕转包",
        "拒绝转包",
        "不要中介",
        "拒绝中介",
    }
    assert anti_middleman <= set(rules["middleman_dispatch"]["unless_any"])
    assert (
        evaluate_declarative_rules(
            pack, _signal("品牌方找AI视频团队，拒绝转包，不要中介"), stage="prefilter"
        )
        is None
    )
    rejected = evaluate_declarative_rules(
        pack, _signal("AI视频派单群拉群派单，抽成25%"), stage="prefilter"
    )
    assert rejected is not None and rejected.code == "middleman_excluded"
    matched = match_service_categories(
        "需要AI短剧承制和漫剧外包，长期AI视频合作",
        {key: tuple(value) for key, value in taxonomy.items()},
    )
    assert "AI短剧/漫剧承制" in matched
    assert "AI动效与商业视频外包" in matched


def test_design_pack_remote_buyer_clarification_and_guards() -> None:
    document, pack = _load_pack("design")
    profile = document["buyer_profile"]
    hints = " ".join(document["feedback_hints"])
    for text in (profile, hints):
        assert "远程设计外包" in text
        assert "线上兼职设计合作" in text
        assert "buyer_active + client" in text
        assert "第三方猎头" in text
        assert "转包抽成" in text
    assert "强坐班/驻场/必须到公司" in profile
    rules = {rule["id"]: rule for rule in document["hard_rules"]}
    anti_middleman = {
        "不要过来",
        "中介别来",
        "代理别来",
        "怕转包",
        "拒绝转包",
        "不要中介",
        "拒绝中介",
    }
    assert anti_middleman <= set(rules["middleman_dispatch"]["unless_any"])
    assert (
        evaluate_declarative_rules(
            pack, _signal("品牌方找远程设计，拒绝中介，不要转包"), stage="prefilter"
        )
        is None
    )
    rejected = evaluate_declarative_rules(
        pack, _signal("设计派单群拉群派单，转包抽成"), stage="prefilter"
    )
    assert rejected is not None and rejected.code == "middleman_excluded"


# --- Fix 4: feedback profile suppression & natural-language calibration ----


def test_structural_rejections_record_reason_but_do_not_penalize_services(
    tmp_path,
) -> None:
    entries = [
        ("SRC-R1", "广告推广方案咨询"),
        ("SRC-R2", "方案咨询需求"),
        ("SRC-R3", "方案咨询需求"),
        ("SRC-R4", "方案咨询需求，需要坐班"),
        ("SRC-R5", "方案咨询需求"),
        ("SRC-R6", "方案咨询和运营需求"),
    ]
    store, context, spec, batch, pack = _calibration_case(tmp_path, entries)
    reasons = {
        "SRC-R1": ("ad_like", "广告引流", ""),
        "SRC-R2": ("expired", "原帖打不开", ""),
        "SRC-R3": ("middleman", "中介转包", ""),
        "SRC-R4": ("onsite_only", "非远程", ""),
        "SRC-R5": ("low_ticket", "报价太低", ""),
        "SRC-R6": ("human_reject", "只和公司合作", ""),
    }
    for sid, (code, text, note) in reasons.items():
        row = _lead_row(store, sid)
        _insert_decision(
            store,
            row,
            "reject",
            reason_code=code,
            reason_text=text,
            note=note,
        )
    profile = build_feedback_profile(store, pack)
    assert profile["counts"]["human_reject"] == 6
    assert profile["service_scores"]["strategy"] == 0
    assert profile["service_scores"]["operations"] == 0
    assert profile["per_service"]["strategy"]["rejected"] == 0
    assert profile["per_service"]["operations"]["rejected"] == 0
    assert profile["suppressed_services"] == []
    assert profile["reject_reason_histogram"] == {
        "ad_like": 1,
        "expired": 1,
        "middleman": 1,
        "onsite_only": 1,
        "low_ticket": 1,
        "human_reject": 1,
    }
    joined_hints = " ".join(profile["screening_hints"])
    assert profile["pending_suggestions"] == []
    assert "只和公司合作" not in joined_hints
    assert "原帖打不开" not in joined_hints
    assert "过期" not in joined_hints
    assert profile["candidate_exclude"] == []
    store.close()


def test_non_structural_rejections_still_penalize_and_respect_safety_guard(
    tmp_path,
) -> None:
    entries = [
        ("SRC-OP1", "运营外包需求"),
        ("SRC-OP2", "运营外包需求"),
        ("SRC-OK", "运营外包需求"),
    ]
    store, context, spec, batch, pack = _calibration_case(tmp_path / "suppress", entries)
    for sid in ("SRC-OP1", "SRC-OP2"):
        _insert_decision(
            store,
            _lead_row(store, sid),
            "reject",
            reason_code="human_reject",
            reason_text="方向不符合当前诉求",
        )
    profile = build_feedback_profile(store, pack)
    assert profile["service_scores"]["operations"] == -4
    assert profile["per_service"]["operations"]["rejected"] == 2
    assert "operations" in profile["suppressed_services"]
    store.close()

    # A single approved/post-deal row blocks suppression of the category.
    store, context, spec, batch, pack = _calibration_case(
        tmp_path / "guarded", entries
    )
    _insert_decision(store, _lead_row(store, "SRC-OK"), "pass")
    for sid in ("SRC-OP1", "SRC-OP2"):
        _insert_decision(
            store,
            _lead_row(store, sid),
            "reject",
            reason_code="human_reject",
            reason_text="方向不符合当前诉求",
        )
    profile = build_feedback_profile(store, pack)
    assert profile["service_scores"]["operations"] == -2
    assert "operations" not in profile["suppressed_services"]
    store.close()


def test_natural_language_preferences_filter_noise_and_bound_candidates(
    tmp_path,
) -> None:
    entries = [("SRC-SYN-0", "方案咨询需求")]
    entries += [("SRC-PREF-%02d" % i, "方案咨询需求") for i in range(1, 20)]
    store, context, spec, batch, pack = _calibration_case(tmp_path, entries)
    rows = [
        ("SRC-PREF-01", "", "需要公对公", ""),
        ("SRC-PREF-02", "", "只和公司合作", ""),
        ("SRC-PREF-03", "", "只和公司合作", ""),
        ("SRC-PREF-04", "", "他不和个人合作 只和公司合作", ""),
        ("SRC-PREF-05", "", "他不和个人合作 只和公司合作", ""),
        ("SRC-PREF-06", "", "原帖打不开", ""),
        ("SRC-PREF-07", "", "过期", ""),
        ("SRC-PREF-08", "", "N", ""),
        ("SRC-PREF-09", "", "人工不通过（N，未写原因）", ""),
        ("SRC-PREF-10", "", "", "排除:过期,游戏原画"),
    ]
    for sid, code, text, note in rows:
        _insert_decision(
            store,
            _lead_row(store, sid),
            "reject",
            reason_code=code or "human_reject",
            reason_text=text,
            note=note,
        )
    for index in range(9):
        _insert_decision(
            store,
            _lead_row(store, "SRC-PREF-%02d" % (11 + index)),
            "reject",
            reason_code="human_reject",
            reason_text="客户偏好需求%02d" % index,
        )
    profile = build_feedback_profile(store, pack)
    excludes = profile["candidate_exclude"]
    assert "只和公司合作" not in excludes
    assert "游戏原画" in excludes
    assert "需要公对公" not in excludes
    assert "他不和个人合作 只和公司合作" not in excludes
    assert "过期" not in excludes
    assert "原帖打不开" not in excludes
    assert "N" not in excludes
    assert "人工不通过（N，未写原因）" not in excludes
    hints = profile["screening_hints"]
    joined = " ".join(hints)
    assert "需要公对公" not in joined
    assert any("「只和公司合作」（出现 2 次）" in hint for hint in hints)
    matching = [
        item for item in profile["pending_suggestions"]
        if item["label"] == "只和公司合作"
    ]
    assert len(matching) == 1
    assert matching[0]["count"] == 2
    assert matching[0]["apply_mode"] == "explicit_only"
    assert "原帖打不开" not in joined
    assert "「过期」" not in joined
    assert "「N」" not in joined
    assert "「人工不通过" not in joined
    preference_hints = [
        hint
        for hint in hints
        if hint.startswith("客户历史明确拒收偏好（显式命中才排除）")
    ]
    assert len(preference_hints) == 2
    # Top frequency comes first and ties are deterministic.
    assert all("（出现 2 次）" in hint for hint in preference_hints)
    store.close()


def test_apply_calibration_uses_short_atomic_temp_filename(
    tmp_path, monkeypatch
) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-1", "想找团队做方案")]
    )
    replaced: list[tuple[Path, Path]] = []

    def fake_replace(source, target):
        replaced.append((Path(source), Path(target)))
        Path(target).write_bytes(Path(source).read_bytes())
        Path(source).unlink()

    monkeypatch.setattr(feedback_profile.os, "replace", fake_replace)
    applied = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        feedback_exclude=["测试词"],
    )
    assert applied["applied"] is True
    assert len(replaced) == 1
    source, target = replaced[0]
    assert source.parent == target.parent
    assert len(source.name) <= len(target.name)
    assert re.fullmatch(r"[0-9a-f]{2,16}\.tmp", source.name)
    hex_part = source.name[:-4]
    assert len(hex_part) == min(16, len(target.name) - 4)
    assert target.name == pack.name + ".json"
    assert target.is_file()
    assert not source.exists()
    assert [p.name for p in target.parent.iterdir() if p.name.endswith(".tmp")] == []
    stored = json.loads(target.read_text(encoding="utf-8"))
    assert stored["feedback_exclude"] == ["测试词"]
    store.close()


# --- Fix 5: eval_judge audit persistence and prompt hashes -----------------


def test_run_pack_judge_persists_full_audit_details_including_errors(
    tmp_path,
) -> None:
    module = _load_eval_module()
    offline = module.run_offline_checks()
    dataset = copy.deepcopy(offline["datasets"]["design"]["held_out"])
    case = next(c for c in dataset["cases"] if c["id"] == "des-h-01")
    dataset["cases"] = [case]
    dataset["task"] = {**dataset["task"], "task_id": "task-p111-audit"}

    class OkClient:
        version = "audit-ok-v1"

        def judge(self, signal, spec):
            parts = extract_signal_parts(signal)
            source = parts["author_text"].strip()
            quote = (parts["title"] or parts["body"] or source)[:24].strip()
            return {
                "transport": {
                    "outcome": "ok",
                    "model": "audit",
                    "attempts": 1,
                    "models_tried": ["audit"],
                },
                "material": {
                    "task_match": True,
                    "classification": "buyer_active",
                    "side": "client",
                    "window": "open",
                    "worth_following": True,
                    "confidence": 0.87,
                    "evidence_quote": quote,
                    "reason": "audit reasoning marker",
                    "missing_fields": ["预算范围"],
                },
            }

    result = module.run_pack_judge(
        "design", dataset, tmp_path / "audit-ok", OkClient()
    )
    detail = result["details"][case["id"]]
    assert detail["disposition"] == "pending_review"
    assert detail["evidence_quote"]
    assert detail["reason"] == "audit reasoning marker"
    assert detail["confidence"] == 0.87
    assert detail["classification"] == "buyer_active"
    assert detail["window"] == "open"
    assert detail["side"] == "client"
    assert "预算范围" in detail["missing_fields"]
    assert detail["error_code"] is None

    class InvalidJsonClient:
        version = "audit-invalid-v1"

        def judge(self, signal, spec):
            return {
                "transport": {
                    "outcome": "invalid_response",
                    "error_code": "INVALID_JSON",
                    "attempts": 2,
                    "models_tried": ["audit"],
                },
                "material": None,
            }

    error_result = module.run_pack_judge(
        "design", dataset, tmp_path / "audit-err", InvalidJsonClient()
    )
    error_detail = error_result["details"][case["id"]]
    assert error_detail["disposition"] == "needs_rejudge"
    assert error_detail["error_code"] == "INVALID_JSON"
    assert error_detail["evidence_quote"] is None
    assert error_detail["reason"] is None
    assert error_detail["classification"] is None
    assert error_detail["missing_fields"] is None


def test_prompt_hashes_use_provided_override_merged_packs(tmp_path) -> None:
    module = _load_eval_module()
    offline = module.run_offline_checks()
    base_packs = offline["packs"]
    datasets = offline["datasets"]
    absent_one = tmp_path / "absent-before"
    absent_two = tmp_path / "absent-after"
    before = module._prompt_hashes(
        base_packs, datasets, module.PACKS_DIR, absent_one
    )
    assert not absent_one.exists()
    overridden_packs = dict(base_packs)
    overridden_packs["design"] = base_packs["design"].with_feedback_overrides(
        feedback_hints=("客户历史偏好覆盖提示",)
    )
    after = module._prompt_hashes(
        overridden_packs, datasets, module.PACKS_DIR, absent_two
    )
    assert not absent_two.exists()
    assert (
        after["prompt_sha256"]["design"] != before["prompt_sha256"]["design"]
    )
    assert (
        after["pack_fingerprints"]["design"]
        != before["pack_fingerprints"]["design"]
    )
    assert (
        after["spec_fingerprints"]["design"]
        != before["spec_fingerprints"]["design"]
    )
    for other in ("aivideo", "travel", "dental"):
        assert after["prompt_sha256"][other] == before["prompt_sha256"][other]
        assert after["pack_fingerprints"][other] == before["pack_fingerprints"][other]
        assert after["spec_fingerprints"][other] == before["spec_fingerprints"][other]
