"""Phase 2B demand-focus tests: specific direction, keyword focus, strict freshness."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from deepsale import demand, llm_judge, query_planner, runs, source_runs
from deepsale.judge import decide_disposition
from deepsale.models import LeadSignal, SourceLocator
from deepsale.packs.base import IndustryPack, InvalidPack
from deepsale.packs.registry import PackRegistry
from deepsale.prefilter import evaluate_declarative_rules, prefilter_list_item
from deepsale.prompt_builder import build_judge_system_prompt, build_judge_user_prompt
from deepsale.tasks import effective_rules_fingerprint, extract_task_spec
from deepsale.timeval import normalize_publish_time
from deepsale.workspace import WorkspaceContext
from p2a_harness import settings as service_settings
from p2a_harness import start_single, wait_run
from p2b_harness import (
    AUTHOR_A,
    FakeBsk,
    FakeLLM,
    FakeLLMResponse,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
    recent_date,
)

REPO = Path(__file__).resolve().parent.parent
BUILTIN_PACKS = REPO / "packs"
GOAL = "给我找5个想要ai生图高潜力的需求，项目需求、远程岗位都可以，行业不限，但是发帖需要一个星期内"
NOW = datetime.fromisoformat("2026-12-24T12:00:00+08:00")
LLM_BASE = "http://127.0.0.1:9/v1"
LLM_SECRET = "fake-focus-key-0000"


def _pack(context):
    return PackRegistry(context, builtin_packs_dir=BUILTIN_PACKS).load("design", "1.0.0")


def _context(tmp_path, name="ctx"):
    return WorkspaceContext.open(
        tmp_path / name, mode="self-hosted", client="default", create=True
    )


def _llm_config():
    return llm_judge.LLMJudgeConfig(
        base_url=LLM_BASE,
        api_key=LLM_SECRET,
        model="test-model",
    )


def _json_opener(payload, *, calls):
    content = json.dumps(payload, ensure_ascii=False)

    def opener(request, timeout=None):
        raw = getattr(request, "data", None)
        body = {}
        if isinstance(raw, (bytes, bytearray)):
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                body = {}
        calls.append({"body": body, "timeout": timeout})
        return FakeLLMResponse(
            200,
            {
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    return opener


def _task(pack):
    return source_runs.build_real_task(
        pack,
        task_id="task-focus",
        client="default",
        source="bsk",
        goal=GOAL,
        city=None,
    )


def _signal(
    *,
    title="求 AI 生图 外包服务",
    body="想找靠谱团队做方案，预算充足，欢迎推荐。",
    published_at=None,
    extended=None,
    note_id="note-focus-000000000001",
):
    material = {"title": title, "body": body}
    if extended:
        material.update(extended)
    return LeadSignal(
        locator=SourceLocator("xiaohongshu", "post", note_id),
        canonical_url="https://www.xiaohongshu.com/explore/%s" % note_id,
        text="%s\n%s" % (title, body),
        author_id=AUTHOR_A,
        author_display="作者甲",
        published_at=published_at,
        observed_at="2026-12-24T11:00:00+08:00",
        city=None,
        parent_stable_source_id=None,
        extended=material,
        driver_id="bsk-readonly",
        observation_id="obs-focus-1",
    )


def test_demand_time_window_parses_goal_and_defaults() -> None:
    assert demand.time_window_from_goal(GOAL, default=30) == (7, True)
    assert demand.time_window_from_goal("半个月内要", default=30) == (15, True)
    assert demand.time_window_from_goal("最近两周找远程设计", default=30) == (14, True)
    assert demand.time_window_from_goal("within 3 days please", default=30) == (3, True)
    assert demand.time_window_from_goal("找设计需求，预算高", default=30) == (30, False)
    # Calendar months are point-in-time dates, not duration windows.
    assert demand.time_window_from_goal("找12月发布的设计需求", default=30) == (30, False)
    assert demand.time_window_from_goal("找 12 月发布的 AI 生图需求", default=30) == (30, False)
    assert demand.time_window_from_goal("2026年3月更新需求", default=30) == (30, False)
    # Bare “N月” stays a calendar month even with 最近/内 nearby (F4).
    assert demand.time_window_from_goal("12月内发布的设计需求", default=30) == (30, False)
    assert demand.time_window_from_goal("最近3月的设计需求", default=30) == (30, False)
    assert demand.time_window_from_goal("2026年12月内发布", default=30) == (30, False)
    # Duration months require the measure word “个” (“N个月”).
    assert demand.time_window_from_goal("3个月内需要", default=30) == (90, True)
    assert demand.time_window_from_goal("最近12个月的需求", default=30) == (360, True)
    assert demand.time_window_from_goal("最近3个月的需求", default=30) == (90, True)
    # Non-month durations with recent/within cues remain valid.
    assert demand.time_window_from_goal("近7天发布的设计需求", default=30) == (7, True)
    assert demand.time_window_from_goal("7天内有效", default=30) == (7, True)


def test_service_focus_aligns_ai_image_direction_and_generic_goal_stays_pack_level(tmp_path) -> None:
    context = _context(tmp_path)
    pack = _pack(context)
    focus = demand.service_focus(pack, GOAL)
    assert focus.categories == ("AI商业视觉",)
    assert focus.seeded is True
    assert "AI生图" in focus.matched_terms
    assert any("服装出图" in note for note in focus.notes)
    assert focus.matches_query("AI 生图 外包 需求")
    assert focus.matches_query("服装出图 外包 需求")
    assert not focus.matches_query("杭州 UI设计 外包 比价")
    assert not focus.matches_query("品牌VI 外包 求推荐")
    assert focus.text_matches("服装出图 AI 模特 换装 外包")
    assert not focus.text_matches("VI 设计 包装 设计 外包")

    generic = demand.service_focus(pack, "品牌VI 外包 需求")
    assert generic.seeded is False
    assert generic.categories == ("品牌VI设计",)

    focused = query_planner.build_base_queries(pack, {"goal": GOAL}, max_queries=4)
    assert focused == [
        "AI 模特 图 外包 需求",
        "AI 生图 外包 需求",
        "时尚摄影 AI 生成 需求",
        "电商 AI 视觉 外包",
    ]
    generic_queries = query_planner.build_base_queries(
        pack, {"goal": "品牌VI 外包 需求"}, max_queries=4
    )
    assert not any("AI" in query for query in generic_queries)


def test_design_pack_service_focus_shapes_match_shape_and_reject_unrelated(tmp_path) -> None:
    pack = _pack(_context(tmp_path))
    focus = demand.service_focus(pack, GOAL)
    assert focus.focus_shapes
    assert focus.matches_query("ai 电商 摄影 合作")
    assert focus.matches_query("求 AI 商品图 外包")
    assert not focus.matches_query("杭州 UI设计 外包 比价")
    assert not focus.matches_query("品牌VI 外包 求推荐")


def test_synthetic_non_design_pack_uses_its_own_focus_shapes(tmp_path) -> None:
    context = _context(tmp_path)
    payload = {
        "name": "synthetic_niche",
        "version": "1.0.0",
        "service_taxonomy": {"演示方向": ["方向触发词"]},
        "service_focus_shapes": {
            "演示方向": [
                {"all_of": ["orbit"], "any_of": ["scan", "probe"]},
                {"all_of": [], "any_of": ["beacon"]},
            ]
        },
    }
    directory = context.base_dir / "packs" / "synthetic_niche"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pack.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    pack = PackRegistry(context).load("synthetic_niche", "1.0.0")
    focus = demand.service_focus(pack, "需要方向触发词服务")
    assert focus.categories == ("演示方向",)
    assert focus.focus_shapes
    assert focus.matches_query("orbit scan 合作")
    assert focus.matches_query("beacon 合作")
    assert not focus.matches_query("orbit only 合作")
    assert not focus.matches_query("unrelated request")


def test_service_focus_shapes_validation_and_fingerprint(tmp_path) -> None:
    malformed = (
        "not-a-mapping",
        {"cat": "not-a-list"},
        {"cat": ["not-a-rule"]},
        {"cat": [{"all_of": "ai", "any_of": ["x"]}]},
        {"cat": [{"all_of": ["ai"], "any_of": ["x"], "extra": ["y"]}]},
        {"cat": [{"all_of": [], "any_of": []}]},
        {"cat": [{"all_of": [1], "any_of": ["x"]}]},
        {"": [{"all_of": ["ai"]}]},
    )
    for shapes in malformed:
        try:
            IndustryPack(
                name="synthetic_niche",
                version="1.0.0",
                service_focus_shapes=shapes,
            )
        except InvalidPack:
            continue
        raise AssertionError("expected InvalidPack for %r" % (shapes,))

    pack = _pack(_context(tmp_path))
    original = pack.rules_fingerprint
    changed = replace(
        pack,
        service_focus_shapes={
            **dict(pack.service_focus_shapes),
            "AI商业视觉": (
                {"all_of": ("ai",), "any_of": ("换装", "商品图")},
            ),
        },
    )
    assert changed.rules_fingerprint != original
    snapshot = runs.pack_snapshot(pack)
    assert snapshot["service_focus_shapes"] == {
        "AI商业视觉": [
            {
                "all_of": ["ai"],
                "any_of": [
                    "生图", "出图", "模特", "换装", "商品图", "主图", "详情页",
                    "场景图", "白底图", "上身图", "产品图", "电商", "视觉",
                    "图像", "图片", "绘图", "摄影", "商配", "海报", "kv", "设计",
                ],
            }
        ]
    }
    restored = runs.pack_from_snapshot(snapshot)
    assert restored.service_focus_shapes == pack.service_focus_shapes
    assert demand.service_focus(restored, GOAL).matches_query("ai 电商 摄影 合作")


def test_plan_filters_off_target_llm_queries_and_keeps_focused_seeds(tmp_path) -> None:
    context = _context(tmp_path)
    pack = _pack(context)
    plan = query_planner.build_plan(
        context,
        pack,
        {"task_id": "task-focus", "goal": GOAL, "city": None},
        max_queries=4,
        digested_queries=[
            "品牌VI 外包 求推荐",
            "AI 生图 外包 需求",
            "包装设计 找人做",
            "服装出图 外包 需求",
        ],
        planner_mode="llm_digested",
    )
    assert plan["queries"] == [
        "AI 模特 图 外包 需求",
        "AI 生图 外包 需求",
        "时尚摄影 AI 生成 需求",
        "电商 AI 视觉 外包",
    ]
    assert not any("品牌VI" in query for query in plan["queries"])
    assert not any("包装" in query for query in plan["queries"])
    assert plan["early_stop"]["max_empty_searches"] == 3


def test_llm_digest_prompt_contains_focus_block_and_768_token_budget(tmp_path) -> None:
    context = _context(tmp_path)
    pack = _pack(context)
    calls = []
    opener = _json_opener(
        {
            "intent_summary": "服装电商 AI 生图与 AI 模特的远程外包需求",
            "queries": ["AI 生图 外包 需求", "品牌VI 外包 求推荐"],
        },
        calls=calls,
    )
    result = query_planner.digest_goal_with_llm(
        pack,
        {"goal": GOAL, "city": None},
        llm_config=_llm_config(),
        max_queries=4,
        opener=opener,
    )
    assert result["mode"] == "llm_digested"
    assert result["queries"] == ["AI 生图 外包 需求", "品牌VI 外包 求推荐"]
    assert len(calls) == 1
    assert calls[0]["body"]["max_tokens"] == 768
    prompt = calls[0]["body"]["messages"][1]["content"]
    for token in (
        "用户具体需求对齐（最高优先级）",
        "AI商业视觉",
        "AI生图",
        "AI 模特 图 外包 需求",
        "AI 生图 外包 需求",
        "时尚摄影 AI 生成 需求",
        "细分方向判定说明",
        "task_match=false",
    ):
        assert token in prompt


def test_normalize_publish_time_real_xhs_formats() -> None:
    values = {
        "编辑于 3天前 意大利": "2026-12-21T12:00:00+08:00",
        "昨天 19:56 广东": "2026-12-23T19:56:00+08:00",
        "3小时前": "2026-12-24T09:00:00+08:00",
        "2026-11-20 广东": "2026-11-20T00:00:00+08:00",
    }
    for raw, expected in values.items():
        assert normalize_publish_time(raw, now=NOW, timezone="+08:00") == expected, raw
    rounded = normalize_publish_time("09-25 安徽", now=NOW, timezone="+08:00")
    assert rounded is not None
    assert rounded.startswith("2026-09-25T")
    assert normalize_publish_time("unknown-text", now=NOW) is None


def test_build_real_task_sets_explicit_window_and_strict_fingerprint(tmp_path) -> None:
    context = _context(tmp_path)
    pack = _pack(context)
    exact = _task(pack)
    assert exact["time_window_days"] == 7
    assert exact["strict_time_window"] is True
    generic = source_runs.build_real_task(
        pack,
        task_id="task-generic",
        client="default",
        source="bsk",
        goal="找设计需求，预算高",
        city=None,
    )
    assert generic["time_window_days"] == 30
    assert generic["strict_time_window"] is False

    exact_spec = extract_task_spec(exact, pack, clock=NOW)
    assert exact_spec.time_window_days == 7
    assert exact_spec.strict_time_window is True
    generic_spec = extract_task_spec(generic, pack, clock=NOW)
    assert generic_spec.strict_time_window is False
    fp_a = effective_rules_fingerprint(
        pack,
        goal=exact["goal"],
        platforms=("xiaohongshu",),
        city=None,
        time_window_days=7,
        exclude_signals=(),
        review_required=True,
        strict_time_window=False,
    )
    fp_b = effective_rules_fingerprint(
        pack,
        goal=exact["goal"],
        platforms=("xiaohongshu",),
        city=None,
        time_window_days=7,
        exclude_signals=(),
        review_required=True,
        strict_time_window=True,
    )
    assert fp_a != fp_b


def test_strict_freshness_prefilter_and_judge_fail_closed_on_unknown(tmp_path) -> None:
    context = _context(tmp_path)
    pack = _pack(context)
    task = _task(pack)
    spec = extract_task_spec(task, pack, clock=NOW)
    relaxed_spec = extract_task_spec(
        {**task, "strict_time_window": False}, pack, clock=NOW
    )

    unknown = _signal()
    reason = prefilter_list_item(spec, unknown)
    assert reason is not None and reason.code == "publish_time_unknown"
    assert prefilter_list_item(relaxed_spec, unknown) is None

    stale = _signal(extended={"list_time": "40天前"})
    reason = prefilter_list_item(spec, stale)
    assert reason is not None and reason.code == "stale_in_list"

    fresh = _signal(published_at="2026-12-23T10:00:00+08:00")
    assert prefilter_list_item(spec, fresh) is None
    fresh_card = _signal(extended={"list_time": "3天前"})
    assert prefilter_list_item(spec, fresh_card) is None

    packet = {"schema": "high_ticket_v1", "task_match": True}
    disposition = decide_disposition(unknown, spec, packet, "unknown")
    assert disposition[0] == "rejected"
    assert disposition[1] == "publish_time_unknown"
    legacy = decide_disposition(unknown, spec, {}, "unknown")
    assert legacy[0] == "rejected"
    assert legacy[1] == "publish_time_unknown"
    expired = decide_disposition(fresh, spec, packet, "expired")
    assert expired[0] == "rejected"
    assert expired[1] == "expired"


def test_remote_wording_exception_for_onsite_rule(tmp_path) -> None:
    pack = _pack(_context(tmp_path))
    for body in ("合作形式：外包按款结算，不是坐班", "长期项目外包，非坐班，可远程"):
        assert evaluate_declarative_rules(pack, _signal(body=body), stage="detail") is None
    onsite = evaluate_declarative_rules(
        pack, _signal(body="要求坐班，线下办公"), stage="detail"
    )
    assert onsite is not None and onsite.code == "onsite_only_excluded"


def test_judge_prompt_contains_goal_focus_and_strict_window(tmp_path) -> None:
    context = _context(tmp_path)
    pack = _pack(context)
    spec = extract_task_spec(_task(pack), pack, clock=NOW)
    system = build_judge_system_prompt(spec)
    for token in (
        "本次用户具体需求（task_match 最高优先级）",
        "AI商业视觉",
        "AI生图",
        "AI 生图 外包 需求",
        "细分方向判定说明",
        "服装出图",
        "严格时效要求",
        "7 天",
        "task_match=false",
    ):
        assert token in system
    user = build_judge_user_prompt(spec, _signal())
    assert "时间窗口：7 天（严格时效）；" in user
    assert "时间窗口：7 天（严格时效） 天" not in user
    assert "天 天" not in user
    relaxed = replace(spec, time_window_days=30, strict_time_window=False)
    relaxed_user = build_judge_user_prompt(relaxed, _signal())
    assert "时间窗口：30 天；" in relaxed_user
    assert "天 天" not in relaxed_user


class PerQueryFakeBsk(FakeBsk):
    def __init__(self, card_mapping, **kwargs):
        self.card_mapping = dict(card_mapping)
        super().__init__(search_card_items=[], search_links=[], **kwargs)

    def __call__(self, argv, env, timeout, creationflags, cwd):
        if len(argv) > 2 and argv[1] in ("open", "navigate") and "keyword" in argv[2]:
            keyword = parse_qs(urlsplit(argv[2]).query).get("keyword", [""])[0]
            self.search_card_items = list(self.card_mapping.get(keyword, []))
            self._search_card_items_supplied = True
        return super().__call__(argv, env, timeout, creationflags, cwd)


def _note_id(seed: int) -> str:
    return ("focuscard%02d" % seed).ljust(24, "0")[:24]


def _card(note_id: str, title: str, list_time: str = "1天前") -> dict:
    return {
        "values": {
            "title": title,
            "author": "作者",
            "title_href": "/search_result/%s?xsec_token=tok" % note_id,
            "list_time": list_time,
        }
    }


def _focus_service(tmp_path, fake_bsk, *, name="focus"):
    fake_llm = FakeLLM(quote="想找靠谱团队做方案，预算充足")
    handle = start_single(
        tmp_path / name,
        settings=service_settings(
            bsk_exec_fn=fake_bsk,
            llm_opener=fake_llm,
            query_llm_opener=FakeLLM(),
        ),
    )
    home = make_bsk_home(tmp_path, name="bsk-home-" + name)
    handle.context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=40)
            + llm_secrets_lines(base_url=LLM_BASE)
        )
        + "\n",
        encoding="utf-8",
    )
    return handle


def _start_focus_run(client, *, max_queries=2, max_notes=4):
    started = client.v1_start_run(
        {
            "pack": {"name": "design", "version": "1.0.0"},
            "source": "bsk",
            "goal": GOAL,
            "city": None,
            "options": {
                "max_queries": max_queries,
                "max_notes": max_notes,
                "include_comments": False,
                "max_duration_s": 600,
            },
        }
    )
    return wait_run(client, started["run_id"], timeout=30)


def test_worker_splits_detail_budget_across_focused_queries(tmp_path) -> None:
    context = _context(tmp_path / "plan")
    pack = _pack(context)
    queries = query_planner.build_base_queries(pack, {"goal": GOAL}, max_queries=2)
    assert queries == ["AI 模特 图 外包 需求", "AI 生图 外包 需求"]
    first_ids = [_note_id(i) for i in range(1, 6)]
    second_ids = [_note_id(i) for i in range(6, 8)]
    notes_map = {}
    for index, note_id in enumerate(first_ids + second_ids, 1):
        notes_map[note_id] = {
            "title": "求 AI 生图 外包 团队 %d" % index,
            "body": "想找靠谱团队做方案，预算充足，求 AI 生图 外包服务 %d" % index,
            "author_id": AUTHOR_A,
            "date": recent_date(),
        }
    fake = PerQueryFakeBsk(
        {
            queries[0]: [
                _card(note_id, "求 AI 生图 外包 团队 %d" % index)
                for index, note_id in enumerate(first_ids, 1)
            ],
            queries[1]: [
                _card(note_id, "求 AI 模特 图 外包 团队 %d" % index)
                for index, note_id in enumerate(second_ids, 6)
            ],
        },
        notes=notes_map,
    )
    handle = _focus_service(tmp_path, fake, name="budget")
    try:
        client = handle.client()
        run = _start_focus_run(client, max_queries=2, max_notes=4)
        assert run["status"] == "completed", run
        assert run["counts"]["queries_done"] == 2
        assert run["counts"]["posts_fetched"] == 4
        assert run["counts"]["details_made"] == 4
        navigated = [
            match.group(1)
            for call in fake.calls
            if call["argv"][0] == "navigate"
            for match in [re.search(r"/explore/([A-Za-z0-9_-]{24})", call["argv"][1])]
            if match
        ]
        assert len(navigated) == 4
        assert len(set(navigated)) == 4
        assert sum(note_id in first_ids for note_id in navigated) == 2
        assert sum(note_id in second_ids for note_id in navigated) == 2
    finally:
        handle.stop()


def test_worker_skips_stale_search_card_before_detail_fetch(tmp_path) -> None:
    query = query_planner.build_base_queries(
        _pack(_context(tmp_path / "q")), {"goal": GOAL}, max_queries=1
    )[0]
    note_id = _note_id(9)
    fake = FakeBsk(
        search_card_items=[_card(note_id, "求 AI 生图 外包 团队", "40天前")],
        search_links=[],
        notes={
            note_id: {
                "title": "求 AI 生图 外包 团队",
                "body": "想找靠谱团队做方案，预算充足，求 AI 生图 外包服务",
                "author_id": AUTHOR_A,
                "date": recent_date(),
            }
        },
    )
    handle = _focus_service(tmp_path, fake, name="stale")
    try:
        client = handle.client()
        run = _start_focus_run(client, max_queries=1, max_notes=1)
        assert run["status"] == "completed", run
        assert run["counts"]["details_made"] == 0
        assert run["counts"]["posts_fetched"] == 0
        assert run["counts"]["prefilter_rejects"] >= 1
        assert query
    finally:
        handle.stop()
