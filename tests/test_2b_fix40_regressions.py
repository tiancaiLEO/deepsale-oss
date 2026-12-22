"""Phase 2B Fix 40 regressions: production BSK pacing and pack-aware planning."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from deepsale import query_planner
from deepsale import source_runs
from deepsale.drivers import xhs_bsk as bsk
from deepsale.gates import RiskGuard
from deepsale.packs.registry import PackRegistry
from deepsale.prompt_builder import build_judge_system_prompt
from deepsale.tasks import extract_task_spec
from deepsale.workspace import WorkspaceContext
from p2a_harness import settings as service_settings
from p2a_harness import start_single, wait_run
from p2b_harness import (
    AUTHOR_A,
    NOTE_A,
    NOTE_B,
    TOKEN_MARK,
    FakeBsk,
    FakeLLM,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
)

REPO = Path(__file__).resolve().parent.parent
BUILTIN_PACKS = REPO / "packs"
LLM_BASE = "http://127.0.0.1:9/v1"
NOTE_C = "c" * 24
NOTE_D = "d" * 24


def _workspace(
    tmp_path: Path,
    *,
    extra: list[str] | None = None,
    max_total_loads: int | None = 10,
    min_interval: str | None = "0",
):
    context = WorkspaceContext.open(
        tmp_path / "inst", mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(tmp_path)
    lines = bsk_secrets_lines(
        home,
        max_total_loads=max_total_loads,
        min_interval=min_interval,
        extra=extra,
    )
    context.secrets_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return context, home


def _driver(context, fake, **kwargs):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner, **kwargs)


def _service(tmp_path, fake_bsk, fake_llm, *, name="inst", extra=(), max_total_loads=20):
    handle = start_single(
        tmp_path / name,
        settings=service_settings(
            bsk_exec_fn=fake_bsk,
            llm_opener=fake_llm,
        ),
    )
    home = make_bsk_home(tmp_path, name="bsk-home-" + name)
    handle.context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=max_total_loads, extra=list(extra))
            + llm_secrets_lines(base_url=LLM_BASE)
        )
        + "\n",
        encoding="utf-8",
    )
    return handle, home


def test_fix40_bsk_default_limits_daily_quota_round_limit_and_legacy_usage(
    tmp_path,
) -> None:
    context, _ = _workspace(
        tmp_path / "daily",
        extra=[
            "DEEPSALE_BSK_MAX_DAILY_LOADS=2",
        ],
        max_total_loads=None,
        min_interval=None,
    )
    cfg = bsk.BskConfig.from_workspace(context)
    assert cfg.explicit_total_cap is False
    assert cfg.max_daily_loads == 2
    assert cfg.max_total_loads == 2
    assert cfg.max_round_loads == 25
    assert cfg.min_interval_s == 3.0
    assert cfg.min_batch_interval_s == 45
    view = bsk.bsk_status(context)
    limits = view["limits"]
    assert limits["max_searches_per_round"] == 3
    assert limits["max_details_per_round"] == 15
    assert limits["max_comments"] == 10
    assert limits["min_batch_interval_s"] == 45
    assert limits["max_daily_loads"] == 2
    assert limits["max_round_loads"] == 25
    assert limits["explicit_total_cap"] is False
    assert limits["max_total_loads"] == 2
    assert limits["loads_used"] == 0
    assert limits["loads_today"] == 0
    assert limits["loads_remaining"] == 2

    usage = bsk.BskUsage(context)
    day1 = datetime(2026, 1, 1, 10, 0, tzinfo=datetime.now().astimezone().tzinfo)
    day2 = day1 + timedelta(days=1)
    usage.mark_read(NOTE_A, now=day1)
    usage.consume_load(cfg, "search", round_loads=0, now=day1)
    usage.consume_load(cfg, "detail", round_loads=1, now=day1)
    assert usage.loads() == 2 and usage.loads_today(day1) == 2
    with pytest.raises(bsk.BskBlocked) as caught:
        usage.consume_load(cfg, "search", round_loads=0, now=day1)
    assert caught.value.reason == "load_limit_reached"
    assert usage.loads_today(day2) == 0
    usage.consume_load(cfg, "search", round_loads=0, now=day2)
    assert usage.loads() == 3
    assert usage.loads_today(day2) == 1
    assert usage.seen(NOTE_A) is True

    legacy_context, _ = _workspace(
        tmp_path / "legacy", max_total_loads=None, min_interval="0"
    )
    legacy_path = legacy_context.base_dir / "run" / "bsk_usage.json"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_text(
        json.dumps(
            {
                "loads": 5,
                "last_batch_at": None,
                "read_notes": {},
                "session": None,
                "login_status": "not_checked",
            }
        ),
        encoding="utf-8",
    )
    legacy_view = bsk.bsk_status(legacy_context)
    assert legacy_view["status"] == "ready"
    assert legacy_view["limits"]["loads_today"] == 0
    legacy_usage = bsk.BskUsage(legacy_context)
    assert legacy_usage.loads() == 5
    legacy_cfg = bsk.BskConfig.from_workspace(legacy_context)
    legacy_usage.consume_load(legacy_cfg, "search", round_loads=0, now=day1)
    assert legacy_usage.loads() == 6 and legacy_usage.loads_today(day1) == 1

    explicit_context, _ = _workspace(
        tmp_path / "explicit",
        extra=["DEEPSALE_BSK_MAX_DAILY_LOADS=100"],
        max_total_loads=1,
        min_interval="0",
    )
    explicit_cfg = bsk.BskConfig.from_workspace(explicit_context)
    assert explicit_cfg.explicit_total_cap is True
    assert explicit_cfg.max_total_loads == 1
    explicit_usage = bsk.BskUsage(explicit_context)
    explicit_usage.consume_load(explicit_cfg, "search", round_loads=0, now=day1)
    with pytest.raises(bsk.BskBlocked) as caught:
        explicit_usage.consume_load(explicit_cfg, "search", round_loads=0, now=day2)
    assert caught.value.reason == "load_limit_reached"
    explicit_view = bsk.bsk_status(explicit_context)
    assert explicit_view["limits"]["explicit_total_cap"] is True
    assert explicit_view["limits"]["max_total_loads"] == 1
    assert explicit_view["limits"]["loads_used"] == 1
    assert explicit_view["limits"]["loads_remaining"] == 0
    assert explicit_view["status"] == "load_cap_reached"

    round_context, _ = _workspace(
        tmp_path / "round",
        extra=["DEEPSALE_BSK_MAX_ROUND_LOADS=2"],
        max_total_loads=10,
        min_interval="0",
    )
    fake = FakeBsk()
    driver = _driver(round_context, fake)
    driver.search_notes("设计")
    driver.fetch_note(NOTE_A)
    assert driver._round_loads == 2
    calls_before = len(fake.calls)
    with pytest.raises(bsk.BskBlocked) as caught:
        driver.fetch_note(NOTE_B)
    assert caught.value.reason == "load_limit_reached"
    assert len(fake.calls) == calls_before

    cooldown_context, _ = _workspace(
        tmp_path / "cooldown", max_total_loads=10, min_interval="0"
    )
    cooldown_cfg = bsk.BskConfig.from_workspace(cooldown_context)
    assert cooldown_cfg.min_batch_interval_s == 45
    cooldown_usage = bsk.BskUsage(cooldown_context)
    start = day1.replace(microsecond=0)
    assert cooldown_usage.begin_batch(cooldown_cfg, now=start)["started"] is True
    with pytest.raises(bsk.BskBlocked) as caught:
        cooldown_usage.begin_batch(
            cooldown_cfg, now=start + timedelta(seconds=44)
        )
    assert caught.value.reason == "batch_cooldown"
    assert (
        cooldown_usage.begin_batch(
            cooldown_cfg, now=start + timedelta(seconds=45)
        )["started"]
        is True
    )


def test_fix40_bsk_harvest_multiple_notes_and_mock_throttle_is_deterministic(
    tmp_path, monkeypatch
) -> None:
    context, _ = _workspace(tmp_path, max_total_loads=20, min_interval=None)
    notes = {
        NOTE_A: {
            "title": "求推荐 A",
            "body": "想找靠谱团队做方案 A",
            "author_id": AUTHOR_A,
        },
        NOTE_B: {
            "title": "求推荐 B",
            "body": "想找靠谱团队做方案 B",
            "author_id": AUTHOR_A,
        },
    }
    fake = FakeBsk(
        notes=notes,
        search_links=[("@e11", "求推荐 A"), ("@e12", "求推荐 B")],
        ref_notes={"@e11": NOTE_A, "@e12": NOTE_B},
        token=TOKEN_MARK,
    )
    driver = _driver(context, fake)
    harvested = driver.search_notes("设计")
    assert [note["note_id"] for note in harvested] == [NOTE_A, NOTE_B]
    assert TOKEN_MARK not in json.dumps(harvested, ensure_ascii=False)
    assert driver.loads_used == 1
    for note_id in (NOTE_A, NOTE_B):
        in_memory = driver._search_candidates[note_id].get("in_memory_url")
        assert isinstance(in_memory, str) and TOKEN_MARK in in_memory

    first = driver.fetch_note(NOTE_A)
    second = driver.fetch_note(NOTE_B)
    assert first["note"]["note_id"] == NOTE_A
    assert second["note"]["note_id"] == NOTE_B
    assert driver.loads_used == 3
    commands = fake.commands()
    assert commands.count("open") == 1
    assert commands.count("click") == 1
    assert commands.count("navigate") == 1
    persisted = (
        context.base_dir / "run" / "bsk_usage.json"
    ).read_text(encoding="utf-8")
    assert TOKEN_MARK not in persisted
    assert TOKEN_MARK not in json.dumps(first, ensure_ascii=False)
    assert TOKEN_MARK not in json.dumps(second, ensure_ascii=False)

    cfg = bsk.BskConfig.from_workspace(context)
    sleeps: list[float] = []
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=FakeBsk(),
        clock=lambda: 2.0,
        sleep_fn=sleeps.append,
    )
    runner._last_call = 0.0
    monkeypatch.setattr(
        bsk.random,
        "uniform",
        lambda *args: (_ for _ in ()).throw(AssertionError("jitter called")),
    )
    runner._throttle()
    assert sleeps == [1.0]


def test_fix40_bsk_service_multi_note_run_has_no_token_in_db_files_or_responses(
    tmp_path,
) -> None:
    notes = {
        NOTE_A: {
            "title": "设计需求 A",
            "body": "想找靠谱团队做方案，预算充足 A",
            "author_id": AUTHOR_A,
        },
        NOTE_B: {
            "title": "设计需求 B",
            "body": "想找靠谱团队做方案，预算充足 B",
            "author_id": AUTHOR_A,
        },
    }
    fake_bsk = FakeBsk(
        notes=notes,
        search_links=[("@e11", "设计需求 A"), ("@e12", "设计需求 B")],
        ref_notes={"@e11": NOTE_A, "@e12": NOTE_B},
        token=TOKEN_MARK,
    )
    handle, _ = _service(tmp_path, fake_bsk, FakeLLM())
    try:
        client = handle.client()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {
                    "max_queries": 1,
                    "max_notes": 2,
                    "include_comments": False,
                    "max_duration_s": 600,
                },
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        assert run["counts"]["posts_fetched"] == 2
        assert run["counts"]["loads_used"] == 3
        assert fake_bsk.commands().count("open") == 1
        assert fake_bsk.commands().count("click") == 1
        assert fake_bsk.commands().count("navigate") == 1
        response_text = json.dumps(
            [client.v1_run(started["run_id"]), client.v1_leads()],
            ensure_ascii=False,
        )
        assert TOKEN_MARK not in response_text
        context = handle.context
        files = [
            path
            for path in context.base_dir.rglob("*")
            if path.is_file()
        ] + [Path(context.db_path)]
        for path in files:
            assert TOKEN_MARK not in path.read_bytes().decode(
                "utf-8", errors="ignore"
            ), path
    finally:
        handle.stop()


@pytest.mark.parametrize("marker", ["300013", "异常访问"])
def test_fix40_bsk_access_restricted_markers_wall_first(tmp_path, marker) -> None:
    assert bsk._detect_human_required(marker) == "access_restricted"
    context, _ = _workspace(tmp_path, max_total_loads=10, min_interval="0")
    fake = FakeBsk(human_on={"open": marker})
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "access_restricted"
    assert RiskGuard(context).walled() is True
    view = bsk.bsk_status(context)
    assert view["available"] is False and view["status"] == "risk_wall"


def test_fix40_bsk_soft_duration_stop_completes_ingest_and_judge(
    tmp_path, monkeypatch
) -> None:
    offset = {"seconds": 0.0}
    real_time = source_runs.time

    class _TimeProxy:
        def __getattr__(self, name):
            return getattr(real_time, name)

        def monotonic(self):
            return real_time.monotonic() + offset["seconds"]

    class _TimedFakeBsk(FakeBsk):
        def __call__(self, argv, *args, **kwargs):
            result = super().__call__(argv, *args, **kwargs)
            if (
                offset["seconds"] == 0.0
                and len(argv) > 1
                and argv[1] == "read"
                and "body" in argv
            ):
                offset["seconds"] = 31.0
            return result

    notes = {
        NOTE_A: {
            "title": "设计需求 A",
            "body": "想找靠谱团队做方案，预算充足 A",
            "author_id": AUTHOR_A,
        },
        NOTE_B: {
            "title": "设计需求 B",
            "body": "想找靠谱团队做方案，预算充足 B",
            "author_id": AUTHOR_A,
        },
    }
    fake_bsk = _TimedFakeBsk(
        notes=notes,
        search_links=[("@e11", "设计需求 A"), ("@e12", "设计需求 B")],
        ref_notes={"@e11": NOTE_A, "@e12": NOTE_B},
        token=TOKEN_MARK,
    )
    monkeypatch.setattr(source_runs, "time", _TimeProxy())
    handle, _ = _service(tmp_path, fake_bsk, FakeLLM())
    try:
        client = handle.client()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {
                    "max_queries": 2,
                    "max_notes": 2,
                    "include_comments": False,
                    "max_duration_s": 30,
                },
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        assert run["stage"] == "completed"
        assert not run.get("error")
        assert run["counts"]["early_stopped"] is True
        assert run["counts"]["posts_fetched"] == 1
        assert run["counts"]["pending_review"] >= 1
        assert run["counts"]["model_calls"] >= 1
        assert fake_bsk.commands().count("click") == 1
        assert fake_bsk.commands().count("navigate") == 0
    finally:
        handle.stop()


def test_fix40_bsk_title_prefilter_skips_supply_and_prioritizes_buyer(tmp_path) -> None:
    notes = {
        NOTE_C: {
            "title": "聊聊本周设计思考",
            "body": "想找靠谱团队做方案，预算充足 C",
            "author_id": AUTHOR_A,
        },
        NOTE_A: {
            "title": "品牌VI设计求推荐",
            "body": "想找靠谱团队做方案，预算充足 A",
            "author_id": AUTHOR_A,
        },
        NOTE_B: {
            "title": "品牌VI价目表公开",
            "body": "想找靠谱团队做方案，预算充足 B",
            "author_id": AUTHOR_A,
        },
        NOTE_D: {
            "title": "设计新手教程干货",
            "body": "想找靠谱团队做方案，预算充足 D",
            "author_id": AUTHOR_A,
        },
    }
    fake_bsk = FakeBsk(
        notes=notes,
        search_links=[
            ("@e11", "聊聊本周设计思考"),
            ("@e12", "品牌VI设计求推荐"),
            ("@e13", "品牌VI价目表公开"),
            ("@e14", "设计新手教程干货"),
        ],
        ref_notes={
            "@e11": NOTE_C,
            "@e12": NOTE_A,
            "@e13": NOTE_B,
            "@e14": NOTE_D,
        },
        token=TOKEN_MARK,
    )
    handle, _ = _service(tmp_path, fake_bsk, FakeLLM())
    try:
        client = handle.client()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {
                    "max_queries": 1,
                    "max_notes": 4,
                    "include_comments": False,
                    "max_duration_s": 600,
                },
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        counts = run["counts"]
        assert counts["discovered_total"] == 4
        assert counts["posts_fetched"] == 2
        assert counts["prefilter_rejects"] == 2
        assert counts["filtered_total"] == 2
        assert counts["loads_used"] == 3
        click = next(c for c in fake_bsk.calls if c["argv"][0] == "click")
        assert click["argv"][1] == "@e12"
        navigate = next(c for c in fake_bsk.calls if c["argv"][0] == "navigate")
        assert "/%s" % NOTE_C in navigate["argv"][1]
        assert NOTE_B not in navigate["argv"][1]
        assert NOTE_D not in navigate["argv"][1]
    finally:
        handle.stop()


def test_fix40_query_planner_dental_city_and_fillers(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "planner", mode="self-hosted", client="default", create=True
    )
    pack = PackRegistry(context, builtin_packs_dir=BUILTIN_PACKS).load(
        "dental", "1.0.0"
    )
    goal = "给我找到5个高潜消费需求线索"
    terms = query_planner.split_terms(goal)
    for filler in ("给我", "找到", "高潜", "消费", "需求", "线索"):
        assert filler not in terms
    queries = query_planner.build_base_queries(
        pack, {"goal": goal, "city": "宜昌"}, max_queries=6
    )
    assert all("给我" not in query for query in queries)
    assert "宜昌 隐形矫正 求推荐" in queries
    assert "宜昌 种植牙 价格 面诊" in queries
    assert all("上海" not in query for query in queries)


def test_fix40_query_planner_untried_first_rotation(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "planner", mode="self-hosted", client="default", create=True
    )
    pack = PackRegistry(context, builtin_packs_dir=BUILTIN_PACKS).load(
        "design", "1.0.0"
    )
    task = {"task_id": "rotate", "goal": "品牌VI", "city": "上海"}
    wide = query_planner.build_base_queries(pack, task, max_queries=12)
    assert len(wide) >= 5
    first = query_planner.build_plan(
        context, pack, task, histogram={}, max_queries=2
    )
    assert first["queries"] == wide[:2]
    assert first["base_queries"] == wide[:2]
    kept_one = {"discovered": 1, "fetched": 1, "kept": 1, "rejected": 0}
    zero = {"discovered": 1, "fetched": 1, "kept": 0, "rejected": 1}
    query_planner.record_run(
        context,
        pack,
        task_id="rotate",
        outcomes={wide[0]: kept_one, wide[1]: kept_one},
    )
    for _ in range(2):
        query_planner.record_run(
            context, pack, task_id="rotate", outcomes={wide[2]: zero}
        )
    second = query_planner.build_plan(
        context, pack, task, histogram={}, max_queries=2
    )
    assert wide[2] in second["word_audit"]["suggested_drops"]
    tried = {wide[0], wide[1], wide[2]}
    assert second["queries"] == [wide[3], wide[4]]
    assert all(query not in tried for query in second["queries"])


def test_fix40_prompt_builder_explicit_city_override(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "prompt", mode="self-hosted", client="default", create=True
    )
    pack = PackRegistry(context, builtin_packs_dir=BUILTIN_PACKS).load(
        "dental", "1.0.0"
    )
    task_document = {
        "task_id": "task-city",
        "goal": "找本地口腔需求",
        "city": "宜昌",
        "platforms": ["xiaohongshu"],
        "time_window_days": 30,
        "review_required": True,
    }
    task_document["workspace_" + "id"] = context.workspace
    task_document["client_" + "id"] = context.client
    spec = extract_task_spec(
        task_document,
        pack,
        clock=datetime.now().astimezone(),
    )
    prompt = build_judge_system_prompt(spec)
    assert "宜昌" in prompt
    assert "城市优先级" in prompt
    assert "buyer_profile" in prompt
    assert "显式指定" in prompt
    no_city_spec = SimpleNamespace(**{**spec.__dict__, "city": None})
    assert "城市优先级" not in build_judge_system_prompt(no_city_spec)
