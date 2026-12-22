"""Phase 1.1.2: layered client preferences, onboarding SOP and EXPLICIT-ONLY."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from c_harness import load_spec, open_store, open_workspace, write_pack
from deepsale import feedback_profile
from deepsale.feedback_profile import (
    FeedbackCalibrationDenied,
    FeedbackCalibrationError,
    apply_feedback_calibration,
    apply_onboarding_preferences,
    build_feedback_profile,
    build_onboarding_preferences,
    load_feedback_override,
)
from deepsale.llm_judge import LLMJudgeConfig, OpenAICompatibleJudgeClient
from deepsale.models import LeadSignal, SourceLocator
from deepsale.packs.base import IndustryPack
from deepsale.packs.registry import PackRegistry
from deepsale.prefilter import prefilter_list_item
from deepsale.prompt_builder import build_judge_system_prompt
from test_p1_1b_llm_and_calibration import (
    _calibration_case,
    _insert_decision,
    _lead_row,
    _pack_doc,
    _workspace_files,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _reject(store, sid, *, reason_code="human_reject", reason_text="", note=""):
    _insert_decision(
        store,
        _lead_row(store, sid),
        "reject",
        reason_code=reason_code,
        reason_text=reason_text,
        note=note,
    )


def _signal(text: str) -> LeadSignal:
    return LeadSignal(
        locator=SourceLocator("xiaohongshu", "post", "SRC-P112-1"),
        canonical_url="https://example.invalid/xhs/post/SRC-P112-1",
        text=text,
        author_id="sample_author",
        author_display="SAMPLE AUTHOR",
        published_at="2026-12-10T10:00:00+08:00",
        observed_at="2026-12-13T08:00:00+08:00",
        city="SAMPLE-CITY-A",
        parent_stable_source_id=None,
        extended={},
        driver_id="sim-x",
        observation_id="obs-p112-1",
    )


def test_empty_onboarding_preferences_are_zero_intrusion(tmp_path) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-P112-E1", "想找靠谱团队做方案，预算充足")]
    )
    built = build_onboarding_preferences()
    assert built["empty"] is True
    assert built["active"] is False
    assert built["feedback_hints"] == []
    assert built["feedback_exclude"] == []
    assert built["client_preferences"] == {
        "work_mode": "any",
        "contract_entity": "any",
        "excluded_subtypes": [],
        "min_budget_note": "",
        "extra_exclusions": [],
    }
    registry = PackRegistry(context)
    fingerprint = registry.load(pack.name, pack.version).rules_fingerprint
    files_before = _workspace_files(context)

    preview = apply_onboarding_preferences(
        store, pack.name, actor="human", confirm=False
    )
    assert preview["applied"] is False and preview["preview"] is True
    blank = apply_onboarding_preferences(
        store, pack.name, actor="human", confirm=True
    )
    assert blank["applied"] is False and blank["no_op"] is True
    assert _workspace_files(context) == files_before
    assert registry.load(pack.name, pack.version).rules_fingerprint == fingerprint
    assert not (
        context.base_dir / "config" / "feedback_overrides" / (pack.name + ".json")
    ).exists()
    store.close()


def test_onboarding_five_item_card_preview_apply_persist_and_clear(tmp_path) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-P112-C1", "想找靠谱团队做方案，预算充足")]
    )
    registry = PackRegistry(context)
    original = registry.load(pack.name, pack.version)
    override_path = (
        context.base_dir / "config" / "feedback_overrides" / (pack.name + ".json")
    )

    for bad_actor in ("agent", "", "system", None):
        with pytest.raises(FeedbackCalibrationDenied):
            apply_onboarding_preferences(
                store, pack.name, actor=bad_actor, confirm=True, work_mode="remote_only"
            )
    with pytest.raises(FeedbackCalibrationDenied):
        apply_onboarding_preferences(
            store, pack.name, actor="human", confirm="yes", work_mode="remote_only"
        )
    assert not override_path.exists()

    card = {
        "work_mode": "remote_only",
        "contract_entity": "individual_only",
        "excluded_subtypes": ["游戏UI设计", "礼盒生产厂"],
        "min_budget_note": "预算明确低于3000元",
        "extra_exclusions": ["明确要求大厂背景"],
    }
    preview = apply_onboarding_preferences(
        store, pack.name, actor="human", confirm=False, **card
    )
    assert preview["applied"] is False and preview["preview"] is True
    assert preview["client_preferences"] == {
        **card,
        "excluded_subtypes": ["游戏UI设计", "礼盒生产厂"],
        "extra_exclusions": ["明确要求大厂背景"],
    }
    compiled = preview["feedback_hints"]
    assert len(compiled) == 5
    joined = " ".join(compiled)
    assert "仅当作者本人原文明确写出该条件时排除" in joined
    assert "若作者未提及，绝不拒单" in joined
    assert "missing_fields" in joined
    assert "严禁以路人评论数量多、竞争激烈或路人发言为由拒单" in joined
    assert not override_path.exists()

    applied = apply_onboarding_preferences(
        store, pack.name, actor="human", confirm=True, **card
    )
    assert applied["applied"] is True
    assert applied["confirmed_by"] == "human"
    assert applied["client_preferences"] == preview["client_preferences"]
    assert applied["feedback_hints"] == compiled
    assert override_path.is_file()
    raw = json.loads(override_path.read_text(encoding="utf-8"))
    assert raw["client_preferences"] == preview["client_preferences"]
    assert raw["confirmed_by"] == "human"
    loaded = load_feedback_override(context, pack.name)
    assert loaded["client_preferences"] == preview["client_preferences"]
    assert loaded["feedback_hints"] == compiled
    updated = registry.load(pack.name, pack.version)
    assert updated.rules_fingerprint != original.rules_fingerprint
    for hint in compiled:
        assert hint in updated.feedback_hints
    prompt = build_judge_system_prompt(spec, feedback_hints=compiled)
    assert "EXPLICIT-ONLY" in prompt
    assert "仅接远程" in prompt and "游戏UI设计" in prompt
    assert "严禁以路人评论数量多、竞争激烈或路人发言为由拒单" in prompt

    cleared = apply_onboarding_preferences(
        store, pack.name, actor="human", confirm=True, clear=True
    )
    assert cleared["applied"] is True and cleared["cleared"] is True
    assert not override_path.exists()
    restored = load_feedback_override(context, pack.name)
    assert restored["feedback_hints"] == []
    assert restored["client_preferences"]["work_mode"] == "any"
    assert registry.load(pack.name, pack.version).rules_fingerprint == original.rules_fingerprint
    store.close()


def test_company_only_and_single_rejection_do_not_pollute_hints(tmp_path) -> None:
    entries = [("SRC-P112-S1", "想找靠谱团队做方案，预算充足")]
    entries += [
        ("SRC-P112-N%02d" % index, "想找靠谱团队做方案，预算充足")
        for index in range(1, 50)
    ]
    store, context, spec, batch, pack = _calibration_case(tmp_path, entries)
    _reject(store, "SRC-P112-N01", reason_text="只接远程")
    noise_pairs = [
        ("SRC-P112-N02", "human: N", ""),
        ("SRC-P112-N03", "human: Y", ""),
        ("SRC-P112-N04", "人工审核：拒绝", ""),
        ("SRC-P112-N05", "人工不通过", ""),
        ("SRC-P112-N06", "人工通过", ""),
        ("SRC-P112-N07", "unspecified", ""),
        ("SRC-P112-N08", "N", ""),
        ("SRC-P112-N09", "Y", ""),
        ("SRC-P112-N10", "原帖找不到了", ""),
        ("SRC-P112-N11", "过时", ""),
        ("SRC-P112-N12", "竞争太激烈", ""),
        ("SRC-P112-N13", "太多人留言", ""),
        ("SRC-P112-N14", "重复", ""),
        ("SRC-P112-N15", "expired", ""),
    ]
    cursor = 2
    for _sid, text, note in noise_pairs:
        for duplicate in range(2):
            sid = "SRC-P112-N%02d" % cursor
            cursor += 1
            _reject(store, sid, reason_text=text, note=note)
    for text in ("human: N 需要坐班", "human: N 需要坐班", "只接公对公", "只接公对公"):
        sid = "SRC-P112-N%02d" % cursor
        cursor += 1
        _reject(store, sid, reason_text=text)
    profile = build_feedback_profile(store, pack)
    assert profile["reject_reason_histogram"]["human_reject"] == 33
    suggestion_labels = [item["label"] for item in profile["pending_suggestions"]]
    assert "只接远程" not in suggestion_labels
    assert "需要坐班" in suggestion_labels
    assert "只接公对公" in suggestion_labels
    joined = " ".join(profile["screening_hints"])
    for noise in (
        "只接远程",
        "human:",
        "人工审核：拒绝",
        "人工不通过",
        "人工通过",
        "unspecified",
        "原帖找不到了",
        "过时",
        "竞争太激烈",
        "太多人留言",
        "expired",
    ):
        assert noise not in joined
    assert "「N」" not in joined and "「Y」" not in joined
    assert len(profile["screening_hints"]) == len(set(profile["screening_hints"]))
    assert len(suggestion_labels) == len(set(suggestion_labels))
    assert profile["candidate_exclude"] == []
    store.close()

    built = build_onboarding_preferences(contract_entity="company_only")
    assert len(built["feedback_hints"]) == 1
    assert "仅公司主体对接" in built["feedback_hints"][0]
    with pytest.raises(FeedbackCalibrationError):
        build_onboarding_preferences(work_mode="onsite_only")
    with pytest.raises(FeedbackCalibrationError):
        build_onboarding_preferences(contract_entity="everyone")


def test_uncategorized_never_enters_suppressed_or_hints(tmp_path) -> None:
    entries = [("SRC-P112-U1", "完全无关的闲聊内容"), ("SRC-P112-U2", "完全无关的闲聊内容")]
    store, context, spec, batch, pack = _calibration_case(tmp_path, entries)
    _reject(store, "SRC-P112-U1", reason_text="不符合方向")
    _reject(store, "SRC-P112-U2", reason_text="不符合方向")
    profile = build_feedback_profile(store, pack)
    assert "uncategorized" not in profile["suppressed_services"]
    assert "uncategorized" not in profile["preferred_services"]
    assert "uncategorized" not in " ".join(profile["screening_hints"])
    assert all("uncategorized" not in item["label"] for item in profile["pending_suggestions"])
    store.close()


def test_pending_suggestions_threshold_cap_and_selected_confirmation(tmp_path) -> None:
    entries = []
    for index in range(20):
        entries.append(("SRC-P112-P%02d" % index, "想找靠谱团队做方案，预算充足"))
    store, context, spec, batch, pack = _calibration_case(tmp_path, entries)
    labels = ["偏好%02d" % index for index in range(10)]
    for index in range(20):
        label = labels[index // 2]
        _reject(store, "SRC-P112-P%02d" % index, reason_text=label)
    profile = build_feedback_profile(store, pack)
    assert profile["min_hint_count"] == 2
    suggestions = profile["pending_suggestions"]
    assert len(suggestions) == 8
    assert len({item["suggestion_id"] for item in suggestions}) == 8
    for item in suggestions:
        assert item["count"] == 2
        assert item["apply_mode"] == "explicit_only"
        assert item["hint_text"] == (
            "客户历史明确拒收偏好（显式命中才排除）：「%s」（出现 2 次）。"
            "仅当作者本人原文明确写出该条件时排除；若作者未提及，绝不拒单，"
            "仅标入 missing_fields 提醒人工复核；严禁以路人评论数量多、竞争激烈"
            "或路人发言为由拒单。" % item["label"]
        )
    preference_hints = [
        hint
        for hint in profile["screening_hints"]
        if hint.startswith("客户历史明确拒收偏好")
    ]
    assert len(preference_hints) == 8
    assert len(set(preference_hints)) == 8
    strict = build_feedback_profile(store, pack, min_hint_count=3)
    assert strict["pending_suggestions"] == []
    assert [
        hint
        for hint in strict["screening_hints"]
        if hint.startswith("客户历史明确拒收偏好")
    ] == []

    override_path = (
        context.base_dir / "config" / "feedback_overrides" / (pack.name + ".json")
    )
    selected = [suggestions[1]["suggestion_id"], suggestions[3]["label"]]
    preview = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=False,
        profile=profile,
        selected_suggestions=selected,
    )
    assert preview["applied"] is False and preview["preview"] is True
    assert preview["feedback_exclude"] == []
    assert preview["feedback_hints"] == [
        suggestions[1]["hint_text"],
        suggestions[3]["hint_text"],
    ]
    assert not override_path.exists()
    applied = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        profile=profile,
        selected_suggestions=selected,
    )
    assert applied["applied"] is True
    assert applied["feedback_exclude"] == []
    assert applied["feedback_hints"] == preview["feedback_hints"]
    loaded = load_feedback_override(context, pack.name)
    assert loaded["feedback_hints"] == preview["feedback_hints"]
    assert suggestions[0]["hint_text"] not in loaded["feedback_hints"]
    with pytest.raises(FeedbackCalibrationError):
        apply_feedback_calibration(
            store,
            pack.name,
            actor="human",
            confirm=True,
            profile=profile,
            selected_suggestions=["not-a-real-suggestion"],
        )
    store.close()


def test_feedback_calibration_compiles_client_preferences_and_keeps_legacy(tmp_path) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-P112-L1", "想找靠谱团队做方案，预算充足")]
    )
    registry = PackRegistry(context)
    prefs = {
        "work_mode": "remote_only",
        "contract_entity": "any",
        "excluded_subtypes": ["游戏UI设计"],
        "min_budget_note": "",
        "extra_exclusions": [],
    }
    preview = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=False,
        feedback_exclude=["旧词"],
        feedback_hints=["人工提示"],
        client_preferences=prefs,
    )
    assert preview["applied"] is False
    assert preview["client_preferences"] == prefs
    assert "人工提示" in preview["feedback_hints"]
    assert any("仅接远程" in hint for hint in preview["feedback_hints"])
    applied = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        feedback_exclude=["旧词"],
        feedback_hints=["人工提示"],
        client_preferences=prefs,
    )
    assert applied["applied"] is True
    assert applied["client_preferences"] == prefs
    assert applied["feedback_exclude"] == ["旧词"]
    updated = registry.load(pack.name, pack.version)
    assert updated.feedback_exclude == ("旧词",)
    assert "人工提示" in updated.feedback_hints
    assert any("仅接远程" in hint for hint in updated.feedback_hints)
    loaded = load_feedback_override(context, pack.name)
    assert loaded["client_preferences"] == prefs

    replaced = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        client_preferences={
            "work_mode": "any",
            "contract_entity": "company_only",
            "excluded_subtypes": [],
            "min_budget_note": "",
            "extra_exclusions": [],
        },
        merge_existing=True,
    )
    assert replaced["applied"] is True
    final_pack = registry.load(pack.name, pack.version)
    assert final_pack.feedback_exclude == ("旧词",)
    assert "人工提示" in final_pack.feedback_hints
    assert any("仅公司主体对接" in hint for hint in final_pack.feedback_hints)
    assert not any("仅接远程" in hint for hint in final_pack.feedback_hints)
    assert len(final_pack.feedback_hints) == len(set(final_pack.feedback_hints))
    store.close()


def test_cross_client_and_cross_pack_preferences_do_not_bleed(tmp_path) -> None:
    root = tmp_path / "agency"
    alpha_context = open_workspace(root, "client_alpha")
    beta_context = open_workspace(root, "client_beta")
    pack_a = _pack_doc("pack_a")
    pack_b = _pack_doc("pack_b")
    for context in (alpha_context, beta_context):
        write_pack(context, pack_a)
        write_pack(context, pack_b)
    alpha_store = open_store(root, "client_alpha")
    beta_store = open_store(root, "client_beta")
    alpha_registry = PackRegistry(alpha_context, builtin_packs_dir=None)
    beta_registry = PackRegistry(beta_context, builtin_packs_dir=None)
    # Workspace pack lookup needs a builtin directory fallback only when absent;
    # both packs are written into each workspace below via registry load.
    alpha_a_before = alpha_registry.load("pack_a", "1.0.0").rules_fingerprint
    alpha_b_before = alpha_registry.load("pack_b", "1.0.0").rules_fingerprint
    beta_a_before = beta_registry.load("pack_a", "1.0.0").rules_fingerprint
    beta_b_before = beta_registry.load("pack_b", "1.0.0").rules_fingerprint

    result = apply_onboarding_preferences(
        alpha_store,
        "pack_a",
        actor="human",
        confirm=True,
        work_mode="remote_only",
        excluded_subtypes=["游戏UI设计"],
    )
    assert result["applied"] is True
    alpha_a_after = alpha_registry.load("pack_a", "1.0.0")
    assert alpha_a_after.rules_fingerprint != alpha_a_before
    assert any("仅接远程" in hint for hint in alpha_a_after.feedback_hints)
    assert alpha_registry.load("pack_b", "1.0.0").rules_fingerprint == alpha_b_before
    assert beta_registry.load("pack_a", "1.0.0").rules_fingerprint == beta_a_before
    assert beta_registry.load("pack_b", "1.0.0").rules_fingerprint == beta_b_before
    assert (
        beta_registry.load("pack_a", "1.0.0").feedback_hints
        == ("优先保留明确写明预算的帖子",)
    )
    assert not (
        beta_context.base_dir / "config" / "feedback_overrides" / "pack_a.json"
    ).exists()
    apply_onboarding_preferences(
        beta_store,
        "pack_a",
        actor="human",
        confirm=True,
        contract_entity="company_only",
    )
    assert any(
        "仅接远程" in hint
        for hint in alpha_registry.load("pack_a", "1.0.0").feedback_hints
    )
    assert not any(
        "仅公司主体对接" in hint
        for hint in alpha_registry.load("pack_a", "1.0.0").feedback_hints
    )
    assert any(
        "仅公司主体对接" in hint
        for hint in beta_registry.load("pack_a", "1.0.0").feedback_hints
    )
    alpha_store.close()
    beta_store.close()


def test_pack_protected_substrings_prompt_guard_and_strict_reminder() -> None:
    for name in ("travel", "design", "aivideo"):
        document = json.loads(
            (REPO_ROOT / "packs" / name / "pack.json").read_text(encoding="utf-8")
        )
        unless_all = {
            token
            for rule in document["hard_rules"]
            for token in rule.get("unless_any", [])
        }
        assert "直客" not in unless_all
        assert "单包" not in unless_all
        assert "别来" not in unless_all
        assert "中介别来" in unless_all
        assert "代理别来" in unless_all
        if name == "travel":
            assert "旅行社别来" in unless_all
        else:
            assert "旅行社别来" not in unless_all
    travel = json.loads(
        (REPO_ROOT / "packs" / "travel" / "pack.json").read_text(encoding="utf-8")
    )
    travel_unless = {
        token
        for rule in travel["hard_rules"]
        for token in rule.get("unless_any", [])
    }
    assert {"我是直客", "只要直客", "单包车"} <= travel_unless

    pack = IndustryPack.from_dict(_pack_doc())
    spec = SimpleNamespace(
        now=datetime.fromisoformat("2026-12-13T08:00:00+08:00"),
        goal="",
        city=None,
        pack=pack,
        pack_name=pack.name,
        pack_version=pack.version,
        time_window_days=30,
        platforms=(),
    )
    prompt = build_judge_system_prompt(spec)
    for phrase in (
        "EXPLICIT-ONLY",
        "仅在作者本人原文（标题+正文+封面文字+作者本人评论）明确写出该禁忌条件时才判排除",
        "若作者未提及该条件",
        "绝不拒单",
        "missing_fields",
        "严禁以路人评论数量多、竞争激烈或路人发言为由拒单",
    ):
        assert phrase in prompt

    client = OpenAICompatibleJudgeClient(
        LLMJudgeConfig(
            base_url="http://127.0.0.1:9/v1",
            api_key="example-judge-key-02",
            model="demo-model",
        )
    )
    body = client.build_request_body(spec, _signal("想找团队做方案"), strict_json_reminder=True)
    assert [message["role"] for message in body["messages"]] == ["system", "user"]
    assert "上一次回复不是合法 JSON" in body["messages"][1]["content"]
    assert "Markdown" in body["messages"][1]["content"]


def test_onboarding_compiled_hints_compact_and_prioritized_over_legacy(
    tmp_path,
) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-P112-H1", "想找靠谱团队做方案，预算充足")]
    )
    legacy_hints = ["历史反馈提示%02d" % index for index in range(8)]
    applied = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        feedback_hints=legacy_hints,
        merge_existing=False,
    )
    assert applied["feedback_hints"] == legacy_hints
    card = {
        "work_mode": "remote_only",
        "contract_entity": "individual_only",
        "excluded_subtypes": ["游戏UI设计", "礼盒生产厂", "纯领队"],
        "min_budget_note": "预算明确低于3000元",
        "extra_exclusions": ["明确要求大厂背景", "明确限定非本地区域线下对接"],
    }
    saved = apply_onboarding_preferences(
        store, pack.name, actor="human", confirm=True, **card
    )
    compiled = [
        hint
        for hint in saved["feedback_hints"]
        if hint.startswith("客户私有偏好（显式命中才排除）：")
    ]
    assert len(compiled) == 5
    assert any(
        "游戏UI设计" in hint and "礼盒生产厂" in hint and "纯领队" in hint
        for hint in compiled
    )
    assert any(
        "明确要求大厂背景" in hint and "明确限定非本地区域线下对接" in hint
        for hint in compiled
    )
    assert saved["feedback_hints"][:5] == compiled
    assert len(saved["feedback_hints"]) == 8
    assert any(hint.startswith("历史反馈提示") for hint in saved["feedback_hints"])
    loaded_pack = PackRegistry(context).load(pack.name, pack.version)
    assert all(hint in loaded_pack.feedback_hints for hint in compiled)
    override_hints = list(loaded_pack.feedback_hints)[1:]
    assert override_hints[:5] == compiled
    assert "历史反馈提示00" in loaded_pack.feedback_hints
    assert "历史反馈提示03" not in loaded_pack.feedback_hints
    store.close()


def test_structural_constraints_excluded_from_candidate_exclude_and_safe_apply(
    tmp_path,
) -> None:
    entries = [
        ("SRC-P112-R%02d" % index, "想找靠谱团队做方案，预算充足")
        for index in range(12)
    ]
    store, context, spec, batch, pack = _calibration_case(tmp_path, entries)
    structural = ["需要坐班", "只接公对公", "要求大厂", "非远程", "报价太低"]
    for index in range(10):
        _reject(
            store,
            "SRC-P112-R%02d" % index,
            reason_text=structural[index // 2],
        )
    _reject(
        store,
        "SRC-P112-R10",
        reason_code="human_reject",
        note="排除:游戏UI",
    )
    profile = build_feedback_profile(store, pack)
    labels = {item["label"] for item in profile["pending_suggestions"]}
    assert set(structural) <= labels
    assert profile["candidate_exclude"] == ["游戏UI"]
    store.close()

    # Red-team: the legacy profile path must not turn the structural phrase
    # into an unguarded substring exclude that kills a negated buyer.
    store, context, spec, batch, pack = _calibration_case(
        tmp_path / "redteam",
        [
            ("SRC-P112-T1", "想找靠谱团队做方案，预算充足"),
            ("SRC-P112-T2", "想找靠谱团队做方案，预算充足"),
        ],
    )
    _reject(store, "SRC-P112-T1", reason_text="需要坐班")
    _reject(store, "SRC-P112-T2", reason_text="需要坐班")
    profile = build_feedback_profile(store, pack)
    assert profile["candidate_exclude"] == []
    assert profile["pending_suggestions"][0]["label"] == "需要坐班"
    applied = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        profile=profile,
    )
    assert applied["applied"] is True
    assert applied["feedback_exclude"] == []
    reloaded = PackRegistry(context).load(pack.name, pack.version)
    task = {
        "task_id": "task-p11b",
        "workspace_id": "alpha",
        "client_id": "client_alpha",
        "platforms": ["xiaohongshu"],
        "pack": {"name": pack.name, "version": pack.version},
        "city": "SAMPLE-CITY-A",
    }
    updated_spec = load_spec(task, reloaded)
    buyer = _signal("求靠谱设计团队合作，全程远程不需要坐班，预算充足")
    assert prefilter_list_item(updated_spec, buyer) is None
    store.close()


def test_override_write_short_exclusive_temp_near_path_limit_and_cleanup(
    tmp_path, monkeypatch
) -> None:
    tail = (
        Path("instance")
        / "workspaces"
        / "clients"
        / "client_alpha"
        / "config"
        / "feedback_overrides"
    )
    old_name_len = len(".fb.%x.%x.tmp" % (os.getpid(), 0xFFFFFFFF))
    desired_parent_len = 261 - old_name_len
    pad_len = desired_parent_len - len(str(tmp_path / tail)) - 1
    assert pad_len > 0
    parts = []
    remaining = pad_len
    while remaining > 0:
        take = remaining if remaining <= 200 else 100
        parts.append("p" * take)
        remaining -= take + (1 if remaining > take else 0)
    long_root = tmp_path.joinpath(*parts)
    assert len(str(long_root / tail)) == desired_parent_len
    store, context, spec, batch, pack = _calibration_case(
        long_root, [("SRC-LONG-1", "想找靠谱团队做方案，预算充足")]
    )
    target = (
        context.base_dir / "config" / "feedback_overrides" / (pack.name + ".json")
    )
    assert len(str(target)) <= 259
    old_temp = target.parent / (".fb.%x.%x.tmp" % (os.getpid(), 0xFFFFFFFF))
    assert len(str(old_temp)) > 259
    override_dir = target.parent
    override_dir.mkdir(parents=True, exist_ok=True)
    hex_len = min(16, len(target.name) - 4)
    tokens = iter(["a" * 16, "b" * 16, "c" * 16])
    monkeypatch.setattr(
        feedback_profile.secrets, "token_hex", lambda size: next(tokens)
    )
    colliding = override_dir / ("a" * hex_len + ".tmp")
    colliding.write_text("foreign-temp", encoding="utf-8")
    applied = apply_feedback_calibration(
        store, pack.name, actor="human", confirm=True,
        feedback_hints=["长路径偏好"],
    )
    assert applied["applied"] is True
    assert colliding.read_text(encoding="utf-8") == "foreign-temp"
    assert target.is_file()
    assert [p.name for p in override_dir.glob("*.tmp")] == [colliding.name]
    before = target.read_text(encoding="utf-8")

    def fail_replace(src, dst):
        raise PermissionError("synthetic replace failure")

    monkeypatch.setattr(feedback_profile.os, "replace", fail_replace)
    with pytest.raises(FeedbackCalibrationError) as caught:
        apply_feedback_calibration(
            store, pack.name, actor="human", confirm=True,
            feedback_hints=["失败清理"],
        )
    assert str(caught.value) == "feedback_override_write_failed"
    assert target.read_text(encoding="utf-8") == before
    assert colliding.read_text(encoding="utf-8") == "foreign-temp"
    assert [p.name for p in override_dir.glob("*.tmp")] == [colliding.name]
    store.close()


def test_override_scratch_name_not_longer_than_target_even_with_long_parent(
    tmp_path,
) -> None:
    long_parent = tmp_path / ("p" * 300)
    assert len(str(long_parent)) > 253
    for filename in ("demo_pack_a.json", "ab.json", "x" * 40 + ".json"):
        name = feedback_profile._override_scratch_name(long_parent / filename)
        assert name.endswith(".tmp")
        assert len(name) <= len(filename)
        hex_part = name[:-4]
        assert hex_part and all(ch in "0123456789abcdef" for ch in hex_part)


def test_human_prefix_attachment_multiline_reason_code_and_competition_noise(
    tmp_path,
) -> None:
    entries = [
        ("SRC-P112-M%02d" % index, "想找靠谱团队做方案，预算充足")
        for index in range(20)
    ]
    store, context, spec, batch, pack = _calibration_case(tmp_path, entries)
    cursor = 0

    def next_sid() -> str:
        nonlocal cursor
        sid = "SRC-P112-M%02d" % cursor
        cursor += 1
        return sid

    for _ in range(2):
        _reject(store, next_sid(), reason_text="human: N需要坐班")
    for _ in range(2):
        _reject(store, next_sid(), reason_text="第一行\nhuman: Y只接公对公")
    for _ in range(2):
        _reject(store, next_sid(), reason_code="human: N要求大厂", reason_text="")
    for noise in ("评论区回复太多", "回复太多", "评论太多", "评论区"):
        for _ in range(2):
            _reject(store, next_sid(), reason_text=noise)
    for _ in range(2):
        _reject(store, next_sid(), reason_text="评论区有真实客户询价")
    profile = build_feedback_profile(store, pack)
    labels = {item["label"] for item in profile["pending_suggestions"]}
    assert "需要坐班" in labels
    assert "只接公对公" in labels
    assert "要求大厂" in labels
    assert "评论区有真实客户询价" in labels
    assert not labels & {"评论区回复太多", "回复太多", "评论太多", "评论区"}
    assert "human:" not in " ".join(labels)
    store.close()


def test_preview_matches_applied_merge_truncation_and_corrupt_force_clear(
    tmp_path,
) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-P112-V1", "想找靠谱团队做方案，预算充足")]
    )
    existing = ["旧提示%02d" % index for index in range(7)]
    apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        feedback_hints=existing,
        merge_existing=False,
    )
    preview = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=False,
        feedback_hints=["新提示"],
        merge_existing=True,
    )
    applied = apply_feedback_calibration(
        store,
        pack.name,
        actor="human",
        confirm=True,
        feedback_hints=["新提示"],
        merge_existing=True,
    )
    assert preview["feedback_hints"] == applied["feedback_hints"]
    assert preview["feedback_exclude"] == applied["feedback_exclude"]
    assert applied["feedback_hints"] == [*existing, "新提示"]
    assert load_feedback_override(context, pack.name)["feedback_hints"] == applied[
        "feedback_hints"
    ]

    override_path = (
        context.base_dir / "config" / "feedback_overrides" / (pack.name + ".json")
    )
    override_path.write_text("{broken json", encoding="utf-8")
    cleared = apply_onboarding_preferences(
        store,
        pack.name,
        actor="human",
        confirm=True,
        clear=True,
        merge_existing=False,
    )
    assert cleared["applied"] is True and cleared["cleared"] is True
    assert not override_path.exists()
    store.close()


def test_registry_recompiles_missing_client_preference_hints(tmp_path) -> None:
    store, context, spec, batch, pack = _calibration_case(
        tmp_path, [("SRC-P112-G1", "想找靠谱团队做方案，预算充足")]
    )
    override_path = (
        context.base_dir / "config" / "feedback_overrides" / (pack.name + ".json")
    )
    override_path.parent.mkdir(parents=True, exist_ok=True)
    legacy = ["手工历史提示%02d" % index for index in range(8)]
    override_path.write_text(
        json.dumps(
            {
                "pack_name": pack.name,
                "workspace": context.workspace,
                "feedback_exclude": [],
                "feedback_hints": legacy,
                "client_preferences": {
                    "work_mode": "remote_only",
                    "contract_entity": "individual_only",
                    "excluded_subtypes": ["游戏UI设计"],
                    "min_budget_note": "",
                    "extra_exclusions": [],
                },
                "confirmed_by": "human",
                "confirmed_at": "2026-12-13T09:00:00+08:00",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    loaded_pack = PackRegistry(context).load(pack.name, pack.version)
    override_view = list(loaded_pack.feedback_hints)[1:]
    assert len(override_view) == 8
    assert override_view[0].startswith("客户私有偏好（显式命中才排除）：")
    assert any("仅接远程" in hint for hint in override_view[:3])
    assert any("仅个人接单" in hint for hint in override_view[:3])
    assert any("游戏UI设计" in hint for hint in override_view[:3])
    assert "手工历史提示00" in loaded_pack.feedback_hints
    assert "手工历史提示04" in loaded_pack.feedback_hints
    assert "手工历史提示05" not in loaded_pack.feedback_hints
    store.close()


def test_no_duplicate_guardrail_wording_and_pack_p2_cleanup() -> None:
    built = build_onboarding_preferences(
        work_mode="remote_only",
        contract_entity="individual_only",
        excluded_subtypes=["游戏UI设计", "礼盒生产厂"],
        min_budget_note="预算明确低于3000元",
        extra_exclusions=["明确要求大厂背景"],
    )
    assert len(built["feedback_hints"]) == 5
    for hint in built["feedback_hints"]:
        assert hint.count("仅当作者本人原文明确写出") == 1
    pack = IndustryPack.from_dict(_pack_doc())
    prompt_spec = SimpleNamespace(
        now=datetime.fromisoformat("2026-12-13T08:00:00+08:00"),
        goal="",
        city=None,
        pack=pack,
        pack_name=pack.name,
        pack_version=pack.version,
        time_window_days=30,
        platforms=(),
    )
    prompt = build_judge_system_prompt(prompt_spec)
    assert "；仅在作者本人原文明确写出该条件时排除" not in prompt

    for name in ("design", "aivideo"):
        document = json.loads(
            (REPO_ROOT / "packs" / name / "pack.json").read_text(encoding="utf-8")
        )
        tokens = {
            token
            for rule in document["hard_rules"]
            for token in rule.get("unless_any", [])
        }
        assert "旅行社别来" not in tokens
    source = (REPO_ROOT / "core" / "deepsale" / "feedback_profile.py").read_text(
        encoding="utf-8"
    )
    assert "def _screening_reason_label" not in source
