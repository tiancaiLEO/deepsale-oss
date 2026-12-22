"""Phase 2B Fix 41: LLM goal digestion with safe rule fallback and UI plan display."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

import pytest

from deepsale import llm_judge
from deepsale import query_planner
from deepsale import service
from deepsale.gates import RiskGuard
from deepsale.packs.registry import PackRegistry
from deepsale.workspace import WorkspaceContext
from p2a_harness import raw as raw_http
from p2a_harness import settings as service_settings
from p2a_harness import start_single, wait_run
from p2b_harness import (
    FakeBsk,
    FakeLLM,
    FakeLLMResponse,
    FakeTikHub,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
)

REPO = Path(__file__).resolve().parent.parent
BUILTIN_PACKS = REPO / "packs"
LLM_BASE = "http://127.0.0.1:9/v1"
LLM_SECRET = "fake-judge-key-0000"


def _config():
    return llm_judge.LLMJudgeConfig(
        base_url=LLM_BASE,
        api_key=LLM_SECRET,
        model="test-model",
    )


def _response(content=None, *, status: int = 200, payload=None):
    if payload is not None:
        body = payload
    else:
        body = {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ]
        }
    return FakeLLMResponse(status, body)


def _json_opener(payload, *, calls=None, status=200):
    text = json.dumps(payload, ensure_ascii=False)

    def opener(request, timeout=None):
        body = {}
        raw = getattr(request, "data", None)
        if isinstance(raw, (bytes, bytearray)):
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                body = {}
        if calls is not None:
            calls.append({"body": body, "timeout": timeout})
        return _response(text, status=status)

    return opener


def _pack(context, name):
    return PackRegistry(context, builtin_packs_dir=BUILTIN_PACKS).load(name, "1.0.0")


def _write_secrets(handle, home, *, with_llm=True, with_tikhub=False):
    lines = list(bsk_secrets_lines(home, max_total_loads=20))
    if with_llm:
        lines.extend(llm_secrets_lines(base_url=LLM_BASE))
    if with_tikhub:
        lines.append("DEEPSALE_TIKHUB_API_KEY=fake-tikhub-key-0000")
    handle.context.secrets_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _service(tmp_path, opener, *, name="inst", tikhub_transport=None):
    handle = start_single(
        tmp_path / name,
        settings=service_settings(
            bsk_exec_fn=FakeBsk(),
            llm_opener=FakeLLM(),
            query_llm_opener=opener,
            tikhub_transport=tikhub_transport,
        ),
    )
    home = make_bsk_home(tmp_path, name="bsk-home-" + name)
    _write_secrets(handle, home, with_llm=True, with_tikhub=tikhub_transport is not None)
    return handle, home


def _start_bsk_run(client, pack_name, goal, city, *, options=None, task_id=None):
    payload = {
        "pack": {"name": pack_name, "version": "1.0.0"},
        "source": "bsk",
        "goal": goal,
        "city": city,
        "options": options
        or {
            "max_queries": 1,
            "max_notes": 1,
            "include_comments": False,
            "max_duration_s": 600,
        },
    }
    if task_id is not None:
        payload["task_id"] = task_id
    started = client.v1_start_run(payload)
    return wait_run(client, started["run_id"], timeout=20)


def test_fix41_complete_json_single_attempt_and_safe_error_codes() -> None:
    cfg = _config()
    calls = []
    ok = llm_judge.complete_json(
        cfg,
        [{"role": "user", "content": "digest"}],
        opener=_json_opener({"queries": ["a"], "intent_summary": "x"}, calls=calls),
    )
    assert ok == ({"queries": ["a"], "intent_summary": "x"}, None)
    assert len(calls) == 1
    assert calls[0]["body"]["model"] == "test-model"
    assert calls[0]["body"]["max_tokens"] == 384

    timeout_calls = []

    def timeout_opener(request, timeout=None):
        timeout_calls.append(timeout)
        raise TimeoutError("SECRET " + LLM_SECRET)

    assert llm_judge.complete_json(
        cfg, [{"role": "user", "content": "x"}], opener=timeout_opener
    ) == (None, "timeout")
    assert len(timeout_calls) == 1
    assert llm_judge.complete_json(
        cfg,
        [{"role": "user", "content": "x"}],
        opener=lambda request, timeout=None: _response(
            payload={"error": {"message": LLM_SECRET}}, status=500
        ),
    ) == (None, "http_500")
    assert llm_judge.complete_json(
        cfg,
        [{"role": "user", "content": "x"}],
        opener=lambda request, timeout=None: _response("{not-json"),
    ) == (None, "INVALID_JSON")
    assert llm_judge.complete_json(
        cfg,
        [{"role": "user", "content": "x"}],
        opener=lambda request, timeout=None: _response(""),
    ) == (None, "INVALID_JSON")


def test_fix41_digest_multi_pack_prompts_and_outputs(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "digest", mode="self-hosted", client="default", create=True
    )
    dental = _pack(context, "dental")
    calls = []
    opener = _json_opener(
        {
            "intent_summary": "宜昌本地隐形矫正与种植牙到店面诊需求",
            "queries": ["宜昌 隐形矫正 求推荐", "宜昌 种植牙 价格 面诊"],
        },
        calls=calls,
    )
    result = query_planner.digest_goal_with_llm(
        dental,
        {
            "goal": "帮我在宜昌找做隐形矫正和种植牙的本地患者需求",
            "city": "宜昌",
        },
        llm_config=_config(),
        max_queries=2,
        histogram={"city_mismatch": 7, "advertising": 3, "expired": 1},
        opener=opener,
    )
    assert result == {
        "mode": "llm_digested",
        "queries": ["宜昌 隐形矫正 求推荐", "宜昌 种植牙 价格 面诊"],
        "intent_summary": "宜昌本地隐形矫正与种植牙到店面诊需求",
        "fallback_reason": None,
    }
    assert len(calls) == 1
    messages = calls[0]["body"]["messages"]
    assert messages[0]["role"] == "system" and messages[1]["role"] == "user"
    prompt = messages[1]["content"]
    for token in (
        dental.display_name,
        dental.buyer_profile[:20],
        dental.buyer_ask_cues[0],
        dental.direct_demand[0],
        "宜昌 隐形矫正 求推荐",
        "city_mismatch×7",
        "宜昌",
    ):
        assert token in prompt, token
    assert "上海 隐形矫正 求推荐" not in prompt

    elderly_calls = []
    elderly = query_planner.digest_goal_with_llm(
        dental,
        {"goal": "帮家里老人找宜昌种植牙医院，预算三万求推荐", "city": "宜昌"},
        llm_config=_config(),
        max_queries=3,
        opener=_json_opener(
            {
                "intent_summary": "宜昌老人种植牙预算与医院推荐",
                "queries": ["宜昌 老人 种植牙 求推荐", "宜昌 种植牙 预算 面诊"],
            },
            calls=elderly_calls,
        ),
    )
    assert elderly["mode"] == "llm_digested"
    assert elderly["queries"][0] == "宜昌 老人 种植牙 求推荐"
    assert "预算三万求推荐" in elderly_calls[0]["body"]["messages"][1]["content"]

    aivideo = _pack(context, "aivideo")
    video_calls = []
    video = query_planner.digest_goal_with_llm(
        aivideo,
        {"goal": "品牌方找AI短剧承制和TVC外包团队，带报价来"},
        llm_config=_config(),
        max_queries=3,
        opener=_json_opener(
            {
                "intent_summary": "品牌方AI短剧承制与TVC外包采购",
                "queries": ["AI短剧 承制 求推荐", "TVC 外包 带报价来"],
            },
            calls=video_calls,
        ),
    )
    assert video["mode"] == "llm_digested"
    assert video["queries"] == ["AI短剧 承制 求推荐", "TVC 外包 带报价来"]
    video_prompt = video_calls[0]["body"]["messages"][1]["content"]
    assert aivideo.display_name in video_prompt
    assert aivideo.service_taxonomy["AI短剧/漫剧承制"][0] in video_prompt

    design = _pack(context, "design")
    design_calls = []
    design_result = query_planner.digest_goal_with_llm(
        design,
        {"goal": "找杭州品牌VI设计外包团队", "city": "杭州"},
        llm_config=_config(),
        max_queries=2,
        opener=_json_opener(
            {
                "intent_summary": "杭州品牌VI设计外包求推荐",
                "queries": ["杭州 品牌VI 外包 求推荐", "杭州 UI设计 外包 比价"],
            },
            calls=design_calls,
        ),
    )
    assert design_result["mode"] == "llm_digested"
    assert "杭州 品牌VI 外包 求推荐" in design_calls[0]["body"]["messages"][1]["content"]


def test_fix41_digest_cleaning_city_rewrite_and_rejections(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "clean", mode="self-hosted", client="default", create=True
    )
    dental = _pack(context, "dental")
    long_sentence = "帮我找宜昌本地非常靠谱的隐形矫正医生和口腔医院推荐"
    assert len(long_sentence) > 24
    raw_queries = [
        '1. "宜昌 隐形矫正 求推荐"',
        "• 上海 种植牙 价格 面诊",
        "- 浦东 牙齿贴面 避坑",
        "Dental 求推荐",
        "dental 求推荐",
        "给我",
        long_sentence,
        "https://example.invalid/search",
        "www.example.invalid 牙科",
        "求推荐\n种植牙",
        "求推荐\x07种植牙",
        "json 求推荐",
        "system 种植牙",
        "buyer_profile 求推荐",
        "search_seeds 种植牙",
    ]
    result = query_planner.digest_goal_with_llm(
        dental,
        {"goal": "找宜昌本地牙齿矫正和种植牙患者", "city": "宜昌"},
        llm_config=_config(),
        opener=_json_opener(
            {
                "intent_summary": "  找宜昌本地靠谱\n隐形矫正医生  " + "长" * 70,
                "queries": raw_queries,
            }
        ),
    )
    assert result["mode"] == "llm_digested"
    assert result["queries"] == [
        "宜昌 隐形矫正 求推荐",
        "宜昌 种植牙 价格 面诊",
        "宜昌 牙齿贴面 避坑",
        "Dental 求推荐",
    ]
    assert result["intent_summary"] is not None
    assert "\n" not in result["intent_summary"]
    assert len(result["intent_summary"]) <= 60

    none_valid = query_planner.digest_goal_with_llm(
        dental,
        {"goal": "找宜昌患者", "city": "宜昌"},
        llm_config=_config(),
        opener=_json_opener(
            {
                "intent_summary": "无效",
                "queries": ["给我", "https://bad.invalid", "json"],
            }
        ),
    )
    assert none_valid == {
        "mode": "rule_fallback",
        "queries": [],
        "intent_summary": None,
        "fallback_reason": "no_valid_queries",
    }


@pytest.mark.parametrize(
    ("opener_factory", "expected_reason"),
    [
        (
            lambda: (lambda request, timeout=None: _response(
                payload={"error": {"message": LLM_SECRET}}, status=500
            )),
            "http_500",
        ),
        (
            lambda: (lambda request, timeout=None: (_ for _ in ()).throw(
                TimeoutError("SECRET " + LLM_SECRET)
            )),
            "timeout",
        ),
        (
            lambda: (lambda request, timeout=None: _response("not a json object")),
            "INVALID_JSON",
        ),
        (
            lambda: _json_opener({"intent_summary": "x", "queries": []}),
            "no_valid_queries",
        ),
    ],
)
def test_fix41_digest_failure_modes_rule_fallback_without_secret_leak(
    tmp_path, opener_factory, expected_reason
) -> None:
    context = WorkspaceContext.open(
        tmp_path / "fallback", mode="self-hosted", client="default", create=True
    )
    dental = _pack(context, "dental")
    opener = opener_factory()
    result = query_planner.digest_goal_with_llm(
        dental,
        {"goal": "找宜昌本地靠谱患者", "city": "宜昌"},
        llm_config=_config(),
        opener=opener,
    )
    assert result == {
        "mode": "rule_fallback",
        "queries": [],
        "intent_summary": None,
        "fallback_reason": expected_reason,
    }
    assert LLM_SECRET not in json.dumps(result, ensure_ascii=False)

    handle, _ = _service(tmp_path, opener_factory(), name="svc-" + expected_reason)
    try:
        client = handle.client()
        run = _start_bsk_run(client, "dental", "找宜昌本地靠谱患者", "宜昌")
        assert run["status"] == "completed", run
        plan = run["plan"]
        assert plan["planner_mode"] == "rule_fallback"
        assert plan["llm_fallback_reason"] == expected_reason
        assert plan["queries"]
        dumped = json.dumps(run, ensure_ascii=False)
        assert LLM_SECRET not in dumped
    finally:
        handle.stop()


def test_fix41_service_digests_and_query_plan_post_runs_outside_db_lock(
    tmp_path, monkeypatch
) -> None:
    captured = {}
    original_init = service._State.__init__

    def capture_state(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        captured["state"] = self

    monkeypatch.setattr(service._State, "__init__", capture_state)
    observed = {"free": [], "calls": 0}

    def opener(request, timeout=None):
        state = captured.get("state")
        probe = []

        def try_lock():
            acquired = state.db_lock.acquire(blocking=False)
            probe.append(bool(acquired))
            if acquired:
                state.db_lock.release()

        worker = threading.Thread(target=try_lock)
        worker.start()
        worker.join(2)
        observed["free"].append(bool(probe and probe[0]))
        observed["calls"] += 1
        return _response(
            json.dumps(
                {
                    "intent_summary": "宜昌本地隐形矫正求推荐",
                    "queries": ["宜昌 隐形矫正 求推荐", "宜昌 种植牙 价格 面诊"],
                },
                ensure_ascii=False,
            )
        )

    handle, _ = _service(tmp_path, opener)
    try:
        client = handle.client()
        run = _start_bsk_run(
            client,
            "dental",
            "帮宜昌本地人找隐形矫正和种植牙医院",
            "宜昌",
            options={
                "max_queries": 2,
                "max_notes": 1,
                "include_comments": False,
                "max_duration_s": 600,
            },
        )
        assert run["status"] == "completed", run
        plan = run["plan"]
        assert plan["planner_mode"] == "llm_digested"
        assert plan["intent_summary"] == "宜昌本地隐形矫正求推荐"
        assert plan["queries"][:2] == ["宜昌 隐形矫正 求推荐", "宜昌 种植牙 价格 面诊"]
        assert plan["llm_fallback_reason"] is None
        assert observed["calls"] == 1
        assert observed["free"] == [True]

        status_code, body = raw_http(
            handle.port,
            "POST",
            "/api/v1/query-plan",
            {
                "pack": "dental",
                "version": "1.0.0",
                "goal": "找宜昌种植牙医院",
                "city": "宜昌",
                "max_queries": 2,
            },
            credential=handle.credential(),
        )
        assert status_code == 200, body
        assert body["plan"]["planner_mode"] == "llm_digested"
        assert body["plan"]["intent_summary"] == "宜昌本地隐形矫正求推荐"
        assert observed["calls"] == 2
        assert observed["free"] == [True, True]
    finally:
        handle.stop()


def test_fix41_literal_locked_goal_skips_llm_rule_only(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "literal", mode="self-hosted", client="default", create=True
    )
    dental = _pack(context, "dental")
    calls = []
    result = query_planner.digest_goal_with_llm(
        dental,
        {"goal": "帮我找「宜昌 隐形矫正 求推荐」", "city": "宜昌"},
        llm_config=_config(),
        opener=_json_opener({"queries": ["x"]}, calls=calls),
    )
    assert result == {
        "mode": "rule_only",
        "queries": [],
        "intent_summary": None,
        "fallback_reason": None,
    }
    assert calls == []

    service_calls = []

    def must_not_call(request, timeout=None):
        service_calls.append(request)
        raise AssertionError("locked goal must skip LLM digestion")

    handle, _ = _service(tmp_path, must_not_call, name="locked-svc")
    try:
        client = handle.client()
        run = _start_bsk_run(
            client,
            "dental",
            "帮我找「宜昌 隐形矫正 求推荐」",
            "宜昌",
        )
        assert run["status"] == "completed", run
        assert run["plan"]["planner_mode"] == "rule_only"
        assert run["plan"]["llm_fallback_reason"] is None
        assert service_calls == []
    finally:
        handle.stop()


def test_fix41_digested_queries_rotate_untried_and_zero_yield(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "rotate", mode="self-hosted", client="default", create=True
    )
    dental = _pack(context, "dental")
    task = {
        "task_id": "ai-rotate",
        "goal": "找宜昌本地口腔诊疗需求",
        "city": "宜昌",
    }
    digested = [
        "宜昌 隐形矫正 求推荐",
        "宜昌 种植牙 价格 面诊",
        "宜昌 牙齿贴面 避坑",
        "宜昌 正畸 对比",
        "宜昌 牙科 避坑",
    ]
    first = query_planner.build_plan(
        context,
        dental,
        task,
        histogram={},
        max_queries=2,
        digested_queries=digested,
        planner_mode="llm_digested",
        intent_summary="宜昌本地正畸种植需求",
    )
    assert first["planner_mode"] == "llm_digested"
    assert first["intent_summary"] == "宜昌本地正畸种植需求"
    assert first["queries"] == digested[:2]
    assert first["base_queries"] == query_planner.build_base_queries(
        dental, task, max_queries=2
    )

    kept = {"discovered": 1, "fetched": 1, "kept": 1, "rejected": 0}
    query_planner.record_run(
        context,
        dental,
        task_id="ai-rotate",
        outcomes={digested[0]: kept, digested[1]: kept},
    )
    second = query_planner.build_plan(
        context,
        dental,
        task,
        histogram={},
        max_queries=2,
        digested_queries=digested,
        planner_mode="llm_digested",
        intent_summary="宜昌本地正畸种植需求",
    )
    assert second["queries"] == [digested[2], digested[3]]

    zero = {"discovered": 1, "fetched": 1, "kept": 0, "rejected": 1}
    for _ in range(2):
        query_planner.record_run(
            context, dental, task_id="ai-rotate", outcomes={digested[2]: zero}
        )
    third = query_planner.build_plan(
        context,
        dental,
        task,
        histogram={},
        max_queries=2,
        digested_queries=digested,
        planner_mode="llm_digested",
    )
    assert digested[2] in third["word_audit"]["suggested_drops"]
    assert digested[2] not in third["queries"]
    assert third["queries"] == [digested[3], digested[4]]


def test_fix41_tikhub_run_never_triggers_query_llm_opener(tmp_path) -> None:
    calls = []

    def opener(request, timeout=None):
        calls.append(request)
        return _response(json.dumps({"queries": ["不该出现"]}))

    handle, _ = _service(
        tmp_path,
        opener,
        name="tikhub-no-digest",
        tikhub_transport=FakeTikHub(comments_per_note=1),
    )
    try:
        client = handle.client()
        configured = client.v1_configure_source(
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget_cents": 10,
            }
        )
        assert configured["available"] is True
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "goal": "帮我找品牌VI设计外包团队",
                "city": "上海",
                "options": {"include_comments": False},
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        assert calls == []
        assert run["plan"]["planner_mode"] == "rule_only"
        assert "不该出现" not in json.dumps(run, ensure_ascii=False)
    finally:
        handle.stop()
