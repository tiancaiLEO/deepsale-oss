"""Phase 2B: real-judge configuration helpers and task-scoped query planner."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from deepsale import backoff, query_planner
from deepsale.llm_judge import (
    LLMConfigError,
    LLMJudgeConfig,
    build_judge_client_from_workspace,
    probe_connectivity,
)
from deepsale.packs.registry import PackRegistry
from deepsale.store import Store
from deepsale.workspace import WorkspaceContext
from p2a_harness import start_single, settings, run_sample, wait_run
from p2b_harness import (
    FakeLLM,
    FakeLLMResponse,
    llm_secrets_lines,
)

LLM_BASE = "http://127.0.0.1:9/v1"
SECRET = "fake-judge-key-0000"
BUILTIN_PACKS = Path(__file__).resolve().parent.parent / "packs"


def _context(tmp_path: Path) -> WorkspaceContext:
    return WorkspaceContext.open(
        tmp_path / "inst", mode="self-hosted", client="default", create=True
    )


def test_llm_config_workspace_only_redacted_and_probe_error_classes(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSALE_LLM_BASE_URL", LLM_BASE)
    monkeypatch.setenv("DEEPSALE_LLM_API_KEY", SECRET)
    monkeypatch.setenv("DEEPSALE_LLM_MODEL", "env-model")
    context = _context(tmp_path)
    with pytest.raises(LLMConfigError) as caught:
        LLMJudgeConfig.from_workspace(context)
    assert SECRET not in str(caught.value)
    assert "env-model" not in str(caught.value)
    context.secrets_path.write_text(
        "\n".join(llm_secrets_lines(base_url=LLM_BASE, model="test-model")) + "\n",
        encoding="utf-8",
    )
    config = LLMJudgeConfig.from_workspace(context)
    assert config.model == "test-model"
    assert config.base_url == LLM_BASE
    assert SECRET not in repr(config)

    ok_fake = FakeLLM()
    result = probe_connectivity(config, opener=ok_fake)
    assert result == {
        **result,
        "ok": True,
        "configured": True,
        "reachable": True,
        "error_code": None,
    }
    assert SECRET not in json.dumps(result)
    assert LLM_BASE not in json.dumps(result)
    assert ok_fake.requests and ok_fake.requests[0]["has_auth"] is True

    timeout = probe_connectivity(
        config, opener=lambda request, timeout=None: (_ for _ in ()).throw(TimeoutError("t"))
    )
    assert timeout["ok"] is False and timeout["reachable"] is False
    assert timeout["error_code"] == "TIMEOUT"

    def raise_http(request, timeout=None):
        raise ConnectionError("synthetic")

    network = probe_connectivity(config, opener=raise_http)
    assert network["ok"] is False and network["error_code"] == "NETWORK_ERROR"

    bad = probe_connectivity(config, opener=lambda request, timeout=None: FakeLLMResponse(401, {"error": "x"}))
    assert bad["ok"] is False and bad["error_code"] == "http_401"
    api_error = probe_connectivity(
        config,
        opener=lambda request, timeout=None: FakeLLMResponse(200, {"error": {"message": "x"}}),
    )
    assert api_error["ok"] is False and api_error["error_code"] == "api_error"

    client = build_judge_client_from_workspace(context, opener=FakeLLM())
    assert client.version.startswith("llm:test-model")
    assert SECRET not in repr(client)


def test_probe_uses_short_prompt_small_budget_and_provider_thinking_rules() -> None:
    base = "http://127.0.0.1:9/v1"

    def capture(content="OK"):
        seen = []

        def opener(request, timeout=None):
            body = json.loads((getattr(request, "data", b"") or b"").decode("utf-8"))
            seen.append(
                {
                    "body": body,
                    "authorization": getattr(request, "headers", {}).get(
                        "Authorization"
                    ),
                }
            )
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

        return opener, seen

    generic = LLMJudgeConfig(
        base_url=base, api_key=SECRET, model="generic-model"
    )
    opener, seen = capture("OK")
    result = probe_connectivity(generic, opener=opener)
    assert result == {
        **result,
        "ok": True,
        "configured": True,
        "reachable": True,
        "error_code": None,
    }
    assert set(result) == {
        "ok",
        "configured",
        "reachable",
        "error_code",
        "latency_ms",
    }
    dumped = json.dumps(result, ensure_ascii=False)
    assert SECRET not in dumped and base not in dumped
    assert "generic-model" not in dumped and "Reply only OK" not in dumped
    assert seen[0]["authorization"] == "Bearer " + SECRET
    body = seen[0]["body"]
    assert body["model"] == "generic-model"
    assert body["messages"] == [{"role": "user", "content": "Reply only OK"}]
    assert body["max_tokens"] == 32
    assert body["temperature"] == 0
    assert body["stream"] is False
    assert "thinking" not in body
    assert "response_format" not in body

    disabled_configs = (
        LLMJudgeConfig(
            base_url=base, api_key=SECRET, model="any-model", provider_hint="magpie"
        ),
        LLMJudgeConfig(
            base_url=base, api_key=SECRET, model="any-model", provider_hint="DeepSeek"
        ),
        LLMJudgeConfig(base_url=base, api_key=SECRET, model="deepseek-chat"),
        LLMJudgeConfig(base_url=base, api_key=SECRET, model="magpie-chat"),
        LLMJudgeConfig(
            base_url=base,
            api_key=SECRET,
            model="generic-model",
            disable_thinking=True,
        ),
    )
    for config in disabled_configs:
        opener, seen = capture("OK")
        outcome = probe_connectivity(config, opener=opener)
        assert outcome["ok"] is True and outcome["reachable"] is True
        body = seen[0]["body"]
        assert body["messages"] == [{"role": "user", "content": "Reply only OK"}]
        assert body["max_tokens"] == 32
        assert body["thinking"] == {"type": "disabled"}

    generic_hint = LLMJudgeConfig(
        base_url=base,
        api_key=SECRET,
        model="generic-model",
        provider_hint="openai",
    )
    opener, seen = capture("OK")
    assert probe_connectivity(generic_hint, opener=opener)["ok"] is True
    assert "thinking" not in seen[0]["body"]

    invalid_payloads = (
        ({}, "invalid_response"),
        ({"choices": []}, "invalid_response"),
        ({"choices": None}, "invalid_response"),
        ({"choices": [{"message": {}}]}, "invalid_response"),
        ({"choices": [{"message": {"content": "   "}}]}, "invalid_response"),
        ({"choices": [{"message": {"content": "{}"}}]}, "invalid_response"),
        ({"choices": [{"message": {"content": "[]"}}]}, "invalid_response"),
        ({"choices": [{"message": {"content": "null"}}]}, "invalid_response"),
        (
            {"choices": [{"message": {"content": "", "reasoning_content": "OK"}}]},
            "invalid_response",
        ),
        ({"choices": [{"message": {"content": 123}}]}, "invalid_response"),
        ({"error": {"message": "synthetic"}}, "api_error"),
    )
    for payload, expected_error in invalid_payloads:
        rejected = probe_connectivity(
            disabled_configs[0],
            opener=lambda request, timeout=None, payload=payload: FakeLLMResponse(
                200, payload
            ),
        )
        assert rejected["ok"] is False
        assert rejected["reachable"] is True
        assert rejected["error_code"] == expected_error
        rejected_text = json.dumps(rejected, ensure_ascii=False)
        assert SECRET not in rejected_text and base not in rejected_text
        assert "synthetic" not in rejected_text


def test_backoff_is_bounded_and_monotonic() -> None:
    delays = [backoff.bounded_delay_s(count) for count in range(1, 15)]
    assert delays == sorted(delays)
    assert delays[0] == 30
    assert max(delays) == backoff.MAX_DELAY_S == 900
    now = datetime.now().astimezone().replace(microsecond=0)
    later = datetime.fromisoformat(backoff.next_retry_at(3, now))
    assert later - now == timedelta(seconds=backoff.bounded_delay_s(3))
    assert backoff.bounded_delay_s(True) == 30
    assert backoff.bounded_delay_s("x") == 30


def test_query_planner_split_and_base_queries_use_only_task_and_pack(tmp_path) -> None:
    context = _context(tmp_path)
    pack = PackRegistry(context, builtin_packs_dir=BUILTIN_PACKS).load("design", "1.0.0")
    terms = query_planner.split_terms("想找品牌VI设计，求推荐靠谱团队；预算充足")
    assert terms
    assert all(isinstance(term, str) and 2 <= len(term) <= 40 for term in terms)
    assert terms == query_planner._dedupe(terms)
    assert query_planner.split_terms("") == []
    assert query_planner.split_terms(None) == []

    task = {
        "task_id": "t1",
        "goal": "品牌VI 求推荐",
        "city": "上海",
        "time_window_days": 30,
    }
    plan = query_planner.build_plan(
        context, pack, task, options={"max_queries": 3}, histogram={}
    )
    assert plan["pack"] == {"name": "design", "version": "1.0.0"}
    assert plan["city"] == "上海"
    assert len(plan["queries"]) <= 3
    assert all(isinstance(q, str) and q for q in plan["queries"])
    assert any("上海" in q for q in plan["base_queries"])
    assert "early_stop" in plan and "word_audit" in plan
    assert plan["goal"] == "品牌VI 求推荐"
    # No mutation of pack or task.
    assert task["goal"] == "品牌VI 求推荐"


def test_query_planner_quantity_prefix_strip_and_pack_relevance_ranking(tmp_path) -> None:
    from types import SimpleNamespace

    context = _context(tmp_path)
    pack = PackRegistry(context, builtin_packs_dir=BUILTIN_PACKS).load("aivideo", "1.0.0")
    goal = "找3条高报价的ai视频外包的需求线索"
    terms = query_planner.split_terms(goal)
    assert "ai视频外包" in terms and "高报价" in terms
    assert all(not term.startswith("3条") for term in terms)
    assert query_planner.split_terms("3条") == []
    assert query_planner.split_terms("约2个海报设计") == ["海报设计"]
    queries = query_planner.build_base_queries(
        pack, {"goal": goal}, max_queries=1
    )
    assert len(queries) == 1
    assert "ai视频外包" in queries[0]
    ask_cue = next(
        cue.strip() for cue in pack.buyer_ask_cues if isinstance(cue, str) and cue.strip()
    )
    assert ask_cue in queries[0]

    synthetic = SimpleNamespace(
        name="synthetic-pack",
        version="1.0.0",
        city_terms=(),
        service_taxonomy={"合成服务": ("合成服务", "合成交付")},
        direct_demand=("合成外包",),
        indirect_intent=("合成交付",),
        search_seeds=("{city} 合成交付 求推荐",),
    )
    synthetic_goal = "找3条高报价的合成交付的需求线索"
    synthetic_terms = query_planner.split_terms(synthetic_goal)
    assert "合成交付" in synthetic_terms and "高报价" in synthetic_terms
    assert "3条高报价" not in synthetic_terms
    assert (
        query_planner.build_base_queries(
            synthetic, {"goal": synthetic_goal}, max_queries=1
        )
        == ["合成交付"]
    )


def test_query_planner_reject_histogram_tuning_rules_and_word_audit(tmp_path) -> None:
    context = _context(tmp_path)
    pack = PackRegistry(context, builtin_packs_dir=BUILTIN_PACKS).load("design", "1.0.0")
    base = query_planner.build_base_queries(pack, {"goal": "品牌VI", "city": "上海"}, max_queries=4)
    tuned, tuning = query_planner.tune_queries(
        base,
        {
            "city_mismatch": 3,
            "advertising": 2,
            "budget_mismatch": 2,
            "expired": 2,
            "unknown_code": 5,
        },
        pack,
        city="北京",
        max_queries=4,
        min_tuning_count=2,
    )
    by_code = {entry["code"]: entry for entry in tuning}
    assert by_code["city_mismatch"]["action"] == "prepend_city"
    assert by_code["city_mismatch"]["added_terms"] == ["北京"]
    assert all(q.startswith("北京 ") for q in tuned)
    assert by_code["advertising"]["action"] == "append_buyer_cue"
    assert by_code["advertising"]["added_terms"]
    assert by_code["budget_mismatch"]["action"] == "append_budget"
    assert by_code["expired"]["action"] == "no_change"
    assert by_code["unknown_code"]["action"] == "no_change"
    assert len(tuned) <= 4
    assert len(set(q.casefold() for q in tuned)) == len(tuned)

    plan = query_planner.build_plan(
        context,
        pack,
        {"task_id": "t2", "goal": "品牌VI", "city": "上海"},
        histogram={"advertising": 2},
        max_queries=2,
    )
    assert plan["tuning"] and plan["tuning"][0]["code"] == "advertising"
    assert plan["reject_histogram"] == {"advertising": 2}

    # Word audit removes a query only after repeated zero-yield runs in this
    # workspace and only when another query remains.
    first = query_planner.record_run(
        context,
        pack,
        outcomes={"查询甲": {"discovered": 2, "fetched": 1, "kept": 0, "rejected": 1}},
    )
    assert first["查询甲"]["runs"] == 1
    second = query_planner.record_run(
        context,
        pack,
        outcomes={"查询甲": {"discovered": 2, "fetched": 1, "kept": 0, "rejected": 1}},
    )
    assert second["查询甲"]["runs"] == 2
    audit_plan = query_planner.build_plan(
        context,
        pack,
        {"goal": "品牌VI", "city": "上海"},
        histogram={},
        max_queries=4,
    )
    assert "查询甲" in audit_plan["word_audit"]["zero_yield"]
    assert "查询甲" not in audit_plan["queries"]

    # Another workspace has no access to this workspace's audit state.
    other = WorkspaceContext.open(
        tmp_path / "other", mode="self-hosted", client="default", create=True
    )
    other_plan = query_planner.build_plan(
        other, pack, {"goal": "品牌VI", "city": "上海"}, histogram={}, max_queries=4
    )
    assert "查询甲" not in other_plan["word_audit"]["seen_before"]
    assert "查询甲" not in other_plan["word_audit"]["zero_yield"]


def test_query_planner_early_stop_thresholds() -> None:
    assert query_planner.should_early_stop(empty_streak=1, duplicate_streak=0) is True
    assert query_planner.should_early_stop(empty_streak=0, duplicate_streak=2) is True
    assert query_planner.should_early_stop(empty_streak=0, duplicate_streak=1) is False
    custom = {"max_empty_searches": 3, "max_duplicate_searches": 4}
    assert query_planner.should_early_stop(empty_streak=2, duplicate_streak=3, early_stop=custom) is False
    assert query_planner.should_early_stop(empty_streak=3, duplicate_streak=0, early_stop=custom) is True


def test_query_planner_reject_histogram_reads_workspace_judgments(tmp_path) -> None:
    handle = start_single(tmp_path / "inst", settings=settings())
    try:
        client = handle.client()
        run = run_sample(client, "design")
        assert run["status"] == "completed"
        context = handle.context
        pack = PackRegistry(context, builtin_packs_dir=BUILTIN_PACKS).load("design", "1.0.0")
        store = Store.open(context)
        try:
            histogram = query_planner.reject_histogram(store, pack)
        finally:
            store.close()
        assert isinstance(histogram, dict)
        assert all(isinstance(k, str) and isinstance(v, int) and v > 0 for k, v in histogram.items())
        # Scoped to a nonexistent task gives an empty automatic histogram.
        store = Store.open(context)
        try:
            scoped = query_planner.reject_histogram(store, pack, task_id="task-does-not-exist")
        finally:
            store.close()
        assert isinstance(scoped, dict)
    finally:
        handle.stop()


def test_paths(tmp_path) -> None:
    from types import SimpleNamespace

    from deepsale.drivers import xhs_tikhub as tikhub

    context = _context(tmp_path)
    long_pack = SimpleNamespace(name="p" * 300, version="v" * 300)
    first = query_planner._plan_state_path(context, long_pack, "t" * 1000)
    second = query_planner._plan_state_path(context, long_pack, "u" * 1000)
    assert first != second
    assert first.parent == context.base_dir / "config" / "query_plans"
    assert len(first.name) <= 60
    scratch = first.with_name(first.name + ".tmp-" + "0" * 12)
    assert len(scratch.name) <= 80
    cache_one = tikhub._PaidCache(context, "t" * 1000).state.path
    cache_two = tikhub._PaidCache(context, "u" * 1000).state.path
    assert cache_one != cache_two
    assert len(cache_one.name) <= 48
    state = query_planner.record_run(
        context,
        long_pack,
        task_id="z" * 1000,
        outcomes={
            "查询甲": {
                "discovered": 1,
                "fetched": 1,
                "kept": 1,
                "rejected": 0,
            }
        },
    )
    assert state["查询甲"]["runs"] == 1
