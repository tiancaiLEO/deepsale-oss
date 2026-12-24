"""Phase 2B: TikHub small-trial preset from light sidebar to backend limits."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepsale import drivers as drivers_module
from deepsale import source_runs
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate
from deepsale.store import Store
from deepsale.workspace import WorkspaceContext
from p2a_harness import raw, rows, settings as service_settings, start_single, wait_run
from p2b_harness import (
    NOTE_A,
    NOTE_B,
    NOTE_C,
    FakeBsk,
    FakeLLM,
    FakeTikHub,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
)

REPO = Path(__file__).resolve().parent.parent
SIDEBAR_SMALL_TRIAL_OPTIONS = {
    "small_trial": True,
    "max_cost_cents": 5,
    "max_queries": 1,
    "max_notes": 2,
    "max_pages": 1,
    "include_comments": True,
    "max_comments": 20,
    "max_requests": 5,
    "max_retries": 0,
}
SIDEBAR_SINGLE_NOTE_OPTIONS = {
    "small_trial": True,
    "max_cost_cents": 3,
    "max_queries": 1,
    "max_notes": 1,
    "max_pages": 1,
    "include_comments": True,
    "max_comments": 4,
    "max_requests": 3,
    "max_retries": 0,
}


def _service_workspace(root: Path, *, llm_extra=None, cost=None):
    context = WorkspaceContext.open(
        root, mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root, name="bsk-home")
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=10, min_interval="0")
            + llm_secrets_lines(extra=list(llm_extra or []))
            + ["DEEPSALE_TIKHUB_API_KEY=synthetic"]
            + (
                ["DEEPSALE_TIKHUB_CALL_COST_CENTS=%d" % cost]
                if cost is not None
                else []
            )
        )
        + "\n",
        encoding="utf-8",
    )
    return context


def _start_handle(context, transport, llm):
    return start_single(
        context.root,
        settings=service_settings(
            bsk_exec_fn=FakeBsk(),
            tikhub_transport=transport,
            llm_opener=llm,
        ),
    )


def _open_source(client, *, budget_cents: int = 10) -> dict:
    return client.v1_configure_source(
        {
            "actor": "human",
            "confirm": True,
            "source": "tikhub",
            "enabled": True,
            "budget_cents": budget_cents,
        }
    )


def _post(handle, path: str, payload: dict):
    return raw(
        handle.port, "POST", path, payload, credential=handle.credential()
    )


def _workspace_with_key(tmp_path: Path, extra: str = ""):
    context = WorkspaceContext.open(
        tmp_path / "inst", mode="self-hosted", client="default", create=True
    )
    context.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=synthetic\n" + extra, encoding="utf-8"
    )
    return context


def test_small_trial_options_preset_conflicts_and_normal_batch_preserved(
    tmp_path,
) -> None:
    preset = source_runs.parse_options(
        {"small_trial": True, "max_cost_cents": 5}, "tikhub"
    )
    assert preset == {
        **tikhub.TIKHUB_SMALL_TRIAL_DEFAULTS,
        "small_trial": True,
        "max_cost_cents": 5,
    }
    assert preset["small_trial"] is True
    assert preset["max_cost_cents"] == 5
    assert preset["max_queries"] == 1 and preset["max_pages"] == 1
    assert preset["max_notes"] == 2 and preset["max_requests"] == 5
    assert preset["max_retries"] == 0 and preset["include_comments"] is True
    assert preset["max_comments"] == 20
    sidebar = source_runs.parse_options(SIDEBAR_SMALL_TRIAL_OPTIONS, "tikhub")
    assert sidebar == preset

    conflicts = (
        ({"small_trial": True}, "small_trial_quote_required"),
        (
            {"small_trial": True, "max_cost_cents": True},
            "small_trial_quote_invalid",
        ),
        (
            {"small_trial": True, "max_cost_cents": 0},
            "small_trial_quote_invalid",
        ),
        (
            {"small_trial": True, "max_cost_cents": "5"},
            "small_trial_quote_invalid",
        ),
        (
            {"small_trial": True, "max_cost_cents": 5.0},
            "small_trial_quote_invalid",
        ),
        ({"max_cost_cents": 5}, "max_cost_cents_requires_small_trial"),
        (
            {"small_trial": True, "max_cost_cents": 5, "max_queries": 2},
            "small_trial_conflict_max_queries",
        ),
        (
            {"small_trial": True, "max_cost_cents": 5, "max_notes": 3},
            "small_trial_conflict_max_notes",
        ),
        (
            {"small_trial": True, "max_cost_cents": 5, "max_requests": 6},
            "small_trial_conflict_max_requests",
        ),
        (
            {"small_trial": True, "max_cost_cents": 5, "max_retries": 1},
            "small_trial_conflict_max_retries",
        ),
        (
            {"small_trial": True, "max_cost_cents": 5, "include_comments": False},
            "small_trial_conflict_include_comments",
        ),
        (
            {"small_trial": True, "max_cost_cents": 5, "max_comments": 0},
            "small_trial_conflict_max_comments",
        ),
        (
            {"small_trial": True, "max_cost_cents": 5, "max_comments": 21},
            "small_trial_conflict_max_comments",
        ),
        (
            {"small_trial": True, "max_cost_cents": 5, "max_pages": 2},
            "max_pages_out_of_range",
        ),
    )
    for raw_options, reason in conflicts:
        with pytest.raises(source_runs.OptionsError) as caught:
            source_runs.parse_options(raw_options, "tikhub")
        assert caught.value.code == "invalid_options"
        assert str(caught.value) == reason, raw_options
    with pytest.raises(source_runs.OptionsError) as caught:
        source_runs.parse_options({"small_trial": 1}, "tikhub")
    assert str(caught.value) == "small_trial_must_be_boolean"
    with pytest.raises(source_runs.OptionsError) as caught:
        source_runs.parse_options({"small_trial": True}, "bsk")
    assert str(caught.value).startswith("unknown_options:")

    tighter = source_runs.parse_options(
        {
            "small_trial": True,
            "max_cost_cents": 5,
            "max_notes": 1,
            "max_requests": 4,
            "max_comments": 4,
        },
        "tikhub",
    )
    assert tighter["small_trial"] is True
    assert tighter["max_notes"] == 1 and tighter["max_requests"] == 4
    assert tighter["max_comments"] == 4

    normal = source_runs.parse_options(
        {
            "max_queries": 2,
            "max_notes": 20,
            "max_pages": 1,
            "include_comments": False,
            "max_comments": 100,
            "max_requests": 200,
            "max_retries": 3,
        },
        "tikhub",
    )
    assert normal["small_trial"] is False
    assert normal["max_queries"] == 2 and normal["max_notes"] == 20
    assert normal["max_requests"] == 200 and normal["max_retries"] == 3
    assert normal["include_comments"] is False and normal["max_comments"] == 100
    assert normal["max_cost_cents"] is None
    assert source_runs.parse_options({"max_requests": 60}, "tikhub")["max_requests"] == 60
    assert source_runs.parse_options(None, "tikhub")["small_trial"] is False


def test_single_note_options_are_exact_downward_preset_with_strict_quote(
    tmp_path,
) -> None:
    parsed = source_runs.parse_options(
        SIDEBAR_SINGLE_NOTE_OPTIONS, "tikhub"
    )
    assert parsed == {
        **tikhub.TIKHUB_SMALL_TRIAL_DEFAULTS,
        "small_trial": True,
        "max_cost_cents": 3,
        "max_notes": 1,
        "max_comments": 4,
        "max_requests": 3,
    }
    assert parsed["max_queries"] == 1 and parsed["max_pages"] == 1
    assert parsed["include_comments"] is True
    assert parsed["max_retries"] == 0

    context = _workspace_with_key(
        tmp_path / "single-quote",
        extra="DEEPSALE_TIKHUB_CALL_COST_CENTS=2\n",
    )
    with pytest.raises(source_runs.OptionsError) as caught:
        source_runs.validate_small_trial_cost(context, parsed)
    assert str(caught.value) == "small_trial_quote_stale"
    refreshed = {**parsed, "max_cost_cents": 6}
    source_runs.validate_small_trial_cost(context, refreshed)

    # Single-note options still cannot exceed the existing small-trial caps.
    for tampered, expected in (
        ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_notes": 3}, "small_trial_conflict_max_notes"),
        ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_requests": 6}, "small_trial_conflict_max_requests"),
        ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_retries": 1}, "small_trial_conflict_max_retries"),
        ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_pages": 2}, "max_pages_out_of_range"),
    ):
        with pytest.raises(source_runs.OptionsError) as caught:
            source_runs.parse_options(tampered, "tikhub")
        assert str(caught.value) == expected


def test_single_note_small_trial_executes_exactly_three_requests(tmp_path) -> None:
    context = _service_workspace(tmp_path / "single-success")
    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=6)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "single-ok",
                "options": SIDEBAR_SINGLE_NOTE_OPTIONS,
            }
        )
        options = started["run"]["options"]
        assert options["small_trial"] is True
        assert options["max_queries"] == 1
        assert options["max_notes"] == 1
        assert options["max_pages"] == 1
        assert options["include_comments"] is True
        assert options["max_comments"] == 4
        assert options["max_requests"] == 3
        assert options["max_retries"] == 0
        assert options["max_cost_cents"] == 3
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        assert [call["path"] for call in transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
            tikhub.COMMENTS_PATH,
        ]
        assert run["counts"]["posts_fetched"] == 1
        assert run["counts"]["comments_fetched"] == 4
        assert run["counts"]["requests_made"] == 3
        assert run["counts"]["cost_cents"] == 3
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot == {
            "budget": 20,
            "spent": 3,
            "reserved": 0,
            "available": 17,
        }
        assert EgressGate(context).outbound_count() == 3
        assert llm.calls >= 1
    finally:
        handle.stop()


def test_single_note_rejects_stale_quote_and_unopened_gate_without_side_effects(
    tmp_path,
) -> None:
    context = _service_workspace(tmp_path / "single-gate")
    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        baseline = EgressGate(context).budget.snapshot()

        def post(options, task_id):
            return _post(
                handle,
                "/api/v1/runs",
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": task_id,
                    "options": options,
                },
            )

        # Closed gate/source permission stays closed even with a valid single quote.
        status, answer = post(SIDEBAR_SINGLE_NOTE_OPTIONS, "single-closed")
        assert status == 400 and answer["error"] == "source_not_available"
        assert transport.calls == []
        assert EgressGate(context).is_open() is False
        assert EgressGate(context).budget.snapshot() == baseline
        assert EgressGate(context).outbound_count() == 0
        assert client.v1_runs()["runs"] == []
        assert llm.calls == 0

        _open_source(client, budget_cents=20)
        gate_before = EgressGate(context).budget.snapshot()
        bad_cases = (
            ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_cost_cents": 1}, "small_trial_quote_stale"),
            ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_cost_cents": 2}, "small_trial_quote_stale"),
            ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_cost_cents": 4}, "small_trial_quote_stale"),
            ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_cost_cents": 5}, "small_trial_quote_stale"),
            ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_cost_cents": 0}, "small_trial_quote_invalid"),
            ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_cost_cents": "3"}, "small_trial_quote_invalid"),
            ({**SIDEBAR_SINGLE_NOTE_OPTIONS, "max_cost_cents": True}, "small_trial_quote_invalid"),
        )
        for index, (options, expected) in enumerate(bad_cases):
            status, answer = post(options, "single-bad-%d" % index)
            assert status == 400 and answer["error"] == "invalid_options"
            assert expected in answer["detail"], answer
            assert transport.calls == []
            assert EgressGate(context).outbound_count() == 0
            assert EgressGate(context).budget.snapshot() == gate_before
            assert client.v1_runs()["runs"] == []
            assert llm.calls == 0
    finally:
        handle.stop()


def test_small_trial_defaults_and_unit_cost_come_from_drivers_facade(tmp_path) -> None:
    defaults = drivers_module.small_trial_defaults("tikhub")
    assert defaults == tikhub.TIKHUB_SMALL_TRIAL_DEFAULTS
    defaults["max_notes"] = 99
    assert tikhub.TIKHUB_SMALL_TRIAL_DEFAULTS["max_notes"] == 2
    context = _workspace_with_key(
        tmp_path / "facade", extra="DEEPSALE_TIKHUB_CALL_COST_CENTS=2\n"
    )
    assert drivers_module.source_unit_cost_cents("tikhub", context) == 2
    parsed = source_runs.parse_options(
        {"small_trial": True, "max_cost_cents": 10}, "tikhub"
    )
    assert parsed["max_notes"] == 2 and parsed["max_cost_cents"] == 10
    with pytest.raises(drivers_module.DriverBuildError):
        drivers_module.small_trial_defaults("bsk")

    status = tikhub.tikhub_status(_workspace_with_key(tmp_path))
    limits = status["limits"]
    assert limits["batch_max_requests"] == 200
    small = limits["small_trial"]
    assert small["max_queries"] == 1 and small["max_notes"] == 2
    assert small["max_pages"] == 1 and small["max_requests"] == 5
    assert small["max_retries"] == 0 and small["include_comments"] is True
    assert small["max_comments"] == 20
    assert small["comment_requests_per_note"] == 1
    assert small["stop_on_first_error"] is True
    assert small["estimated_max_cost_cents"] == 5
    assert small["estimated_max_cost_usd"] == "0.05"
    status2 = tikhub.tikhub_status(
        _workspace_with_key(
            tmp_path / "cost2", "DEEPSALE_TIKHUB_CALL_COST_CENTS=2\n"
        )
    )
    assert status2["limits"]["small_trial"]["estimated_max_cost_cents"] == 10
    assert status2["limits"]["small_trial"]["estimated_max_cost_usd"] == "0.10"
    assert status2["limits"]["batch_max_requests"] == 200


def test_plugin_client_small_trial_contract_and_build_sync() -> None:
    source = (REPO / "plugin" / "src" / "client" / "index.js").read_text(
        encoding="utf-8"
    ).replace("\r\n", "\n")
    built = (REPO / "plugin" / "lib" / "client.js").read_text(encoding="utf-8")
    assert source.strip() in built
    for text in (source, built):
        for marker in (
            "TIKHUB_SMALL_TRIAL_OPTIONS",
            "small_trial: true",
            "max_cost_cents: maxCostCents",
            "请刷新页面确认最新单价与本批费用上限后重试",
            "smallTrialConsistent",
            "max_notes: smallCaps.max_notes",
            "小批试跑限额信息缺失或与后端不一致，请刷新后重试",
            "仅产品缓存保留已付详情供后续补回，当批不写入该帖记录",
            "小批试跑（默认）",
            "small-trial-toggle",
            "small-trial-summary",
            "预计最高费用",
            "首个技术错误即停止新增外发",
            "全局 API 单批上限",
            "小批试跑本批",
            "max_queries: 1",
            "max_notes: 2",
            "max_pages: 1",
            "include_comments: true",
            "max_comments: 20",
            "max_requests: 5",
            "max_retries: 0",
            "TIKHUB_SMALL_TRIAL_SINGLE_OPTIONS",
            "small-trial-single-toggle",
            "精简单篇（1 篇详情 / 最多 3 次请求 / 首屏评论最多 4 条）",
            "resolveSmallTrialQuote",
            "smallTrialSummaryText",
            "smallTrialPayloadOptions",
            "精简单篇本批上限",
        ):
            assert marker in text, marker
    assert "useState(true)" in source
    assert "const [smallTrialSingle, setSmallTrialSingle] = React.useState(false)" in source
    preset = source_runs.parse_options(SIDEBAR_SMALL_TRIAL_OPTIONS, "tikhub")
    assert preset["max_requests"] == 5 and preset["small_trial"] is True


def test_small_trial_service_success_ledger_cache_and_approval(tmp_path) -> None:
    context = _service_workspace(tmp_path / "small-success")
    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        # Paid source still requires human gate approval; closed gate = no call.
        status, answer = _post(
            handle,
            "/api/v1/runs",
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            },
        )
        assert status == 400 and answer["error"] == "source_not_available"
        assert transport.calls == []
        status, answer = _post(
            handle,
            "/api/v1/settings/sources",
            {"actor": "bot", "confirm": True, "source": "tikhub", "enabled": True, "budget_cents": 10},
        )
        assert status == 403 and answer["error"] == "unauthorized_actor"
        status, answer = _post(
            handle,
            "/api/v1/settings/sources",
            {"actor": "human", "source": "tikhub", "enabled": True, "budget_cents": 10},
        )
        assert status == 403 and answer["error"] == "confirmation_required"
        assert transport.calls == []
        _open_source(client)
        gate_before = EgressGate(context).budget.snapshot()
        # Tampering a small-trial cap upward is rejected before any request.
        tampered = dict(SIDEBAR_SMALL_TRIAL_OPTIONS)
        tampered["max_notes"] = 3
        status, answer = _post(
            handle,
            "/api/v1/runs",
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "small-tamper",
                "options": tampered,
            },
        )
        assert status == 400 and answer["error"] == "invalid_options"
        assert "small_trial_conflict_max_notes" in answer["detail"]
        assert transport.calls == []
        assert EgressGate(context).budget.snapshot() == gate_before

        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "small-ok",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        assert started["run"]["options"]["small_trial"] is True
        assert started["run"]["options"]["max_cost_cents"] == 5
        assert started["run"]["options"]["max_notes"] == 2
        assert started["run"]["options"]["max_requests"] == 5
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        paths = [call["path"] for call in transport.calls]
        assert len(paths) == 5
        assert paths[0] == tikhub.SEARCH_PATH
        assert paths.count(tikhub.DETAIL_PATH) == 2
        assert paths.count(tikhub.COMMENTS_PATH) == 2
        detail_ids = {
            call["params"]["note_id"]
            for call in transport.calls
            if call["path"] == tikhub.DETAIL_PATH
        }
        assert detail_ids == {NOTE_A, NOTE_B}
        for call in transport.calls:
            if call["path"] == tikhub.COMMENTS_PATH:
                assert call["params"] == {
                    "note_id": call["params"]["note_id"],
                    "cursor": "",
                    "index": 0,
                }
        counts = run["counts"]
        assert counts["queries_done"] == 1 and counts["queries_planned"] == 1
        assert counts["posts_fetched"] == 2 and counts["comments_fetched"] == 2
        assert counts["requests_made"] == 5
        assert counts["billable_requests"] == 5 and counts["cost_cents"] == 5
        # Comments are context on the post, not separate judge objects; the two
        # identical synthetic posts may share one content-addressed verdict.
        assert counts["model_calls"] >= 1
        assert counts["model_calls"] + counts["cache_hits"] >= 1
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 5 and snapshot["reserved"] == 0
        assert snapshot["available"] == 5
        assert EgressGate(context).outbound_count() == 5
        leads = client.v1_leads()["leads"]
        assert any(lead["state"] == "pending_review" for lead in leads)
        assert client.v1_deliveries()["items"] == []
        cache_dir = context.base_dir / "cache" / "tikhub_paid"
        cache_files = sorted(cache_dir.glob("*.json"))
        assert cache_files
        cache_bytes = [path.read_bytes() for path in cache_files]
        calls_after_first = len(transport.calls)
        llm_after_first = llm.calls

        rerun = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "small-ok",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run2 = wait_run(client, rerun["run_id"], timeout=20)
        assert run2["status"] == "completed"
        assert len(transport.calls) == calls_after_first
        assert run2["counts"]["requests_made"] == 0
        assert run2["counts"]["cost_cents"] == 0
        assert run2["counts"]["reused_searches"] >= 1
        assert run2["counts"]["reused_details"] == 2
        assert run2["counts"]["reused_comments"] == 2
        assert llm.calls == llm_after_first
        assert EgressGate(context).budget.snapshot()["spent"] == 5
        assert EgressGate(context).outbound_count() == 5
        assert [path.read_bytes() for path in cache_files] == cache_bytes
    finally:
        handle.stop()


def test_small_trial_stops_on_first_search_detail_and_comment_error(
    tmp_path,
) -> None:
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def make_handler(mode):
        def handler(path, params, headers, timeout):
            if mode == "search" and path == tikhub.SEARCH_PATH:
                return {"status": 500, "json": None, "error": None}
            if mode == "detail" and path == tikhub.DETAIL_PATH and params.get("note_id") == NOTE_A:
                return {"status": 404, "json": {"code": 404}, "error": None}
            if mode == "comment" and path == tikhub.COMMENTS_PATH and params.get("note_id") == NOTE_A:
                return {"status": 500, "json": None, "error": None}
            return base.get(path, params, headers, timeout)
        return handler

    for mode, expected_error, expected_paths, spent in (
        ("search", "tikhub_search_failed: http_500", [tikhub.SEARCH_PATH], 1),
        (
            "detail",
            "tikhub_detail_failed: not_found",
            [tikhub.SEARCH_PATH, tikhub.DETAIL_PATH],
            2,
        ),
        (
            "comment",
            "tikhub_comments_failed: comment_error",
            [tikhub.SEARCH_PATH, tikhub.DETAIL_PATH, tikhub.COMMENTS_PATH],
            3,
        ),
    ):
        context = _service_workspace(tmp_path / ("err-" + mode))
        transport = FakeTikHub(handler=make_handler(mode))
        llm = FakeLLM(quote="预算充足")
        handle = _start_handle(context, transport, llm)
        try:
            client = handle.client()
            _open_source(client)
            started = client.v1_start_run(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": "small-" + mode,
                    "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
                }
            )
            run = wait_run(client, started["run_id"], timeout=20)
            assert run["status"] == "failed", run
            assert run["error"] == expected_error
            assert [call["path"] for call in transport.calls] == expected_paths
            assert llm.calls == 0
            counts = run["counts"]
            assert counts["requests_made"] == spent
            assert counts["billable_requests"] == spent
            assert counts["cost_cents"] == spent
            snapshot = EgressGate(context).budget.snapshot()
            assert snapshot["spent"] == spent and snapshot["reserved"] == 0
            assert EgressGate(context).outbound_count() == spent
            if mode == "comment":
                # Received detail is retained (record + paid cache), no data loss.
                assert counts["posts_fetched"] == 1
                assert counts["comments_fetched"] == 0
                assert rows(handle, "SELECT COUNT(*) AS n FROM observations")[0]["n"] >= 1
                cache_dir = context.base_dir / "cache" / "tikhub_paid"
                cache_docs = [
                    json.loads(path.read_text(encoding="utf-8"))
                    for path in cache_dir.glob("*.json")
                ]
                assert any(NOTE_A in (doc.get("notes") or {}) for doc in cache_docs)
                assert not any(NOTE_B in (doc.get("notes") or {}) for doc in cache_docs)
            else:
                assert counts["posts_fetched"] == 0
        finally:
            handle.stop()


def test_small_trial_stops_on_business_failure_and_budget_exhausted(tmp_path) -> None:
    marker = "SYNTHETIC_SMALL_TRIAL_BUSINESS_MARKER"
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def business_handler(path, params, headers, timeout):
        if path == tikhub.DETAIL_PATH:
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "data": {
                        "ok": True,
                        "success": False,
                        "code": 40013,
                        "msg": marker,
                        "data": None,
                    },
                },
                "error": None,
            }
        return base.get(path, params, headers, timeout)

    context = _service_workspace(tmp_path / "err-business")
    transport = FakeTikHub(handler=business_handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "small-business",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed"
        assert run["error"] == "详情服务未返回可用笔记，已停止，未重试"
        assert marker not in (run["error"] or "")
        assert [call["path"] for call in transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
        ]
        assert llm.calls == 0
        assert run["counts"]["requests_made"] == 2
        assert run["counts"]["cost_cents"] == 2
        assert EgressGate(context).budget.snapshot()["spent"] == 2
    finally:
        handle.stop()

    # Budget stops before the comment request; fetched post is retained.
    context2 = _service_workspace(tmp_path / "err-budget")
    transport2 = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    llm2 = FakeLLM(quote="预算充足")
    handle2 = _start_handle(context2, transport2, llm2)
    try:
        client2 = handle2.client()
        _open_source(client2, budget_cents=2)
        started = client2.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "small-budget",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client2, started["run_id"], timeout=20)
        assert run["status"] == "stopped"
        assert run["stage"] == "budget_exhausted"
        assert run["error"] == "budget_exhausted"
        assert [call["path"] for call in transport2.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
        ]
        assert llm2.calls == 0
        assert run["counts"]["budget_exhausted"] is True
        assert run["counts"]["posts_fetched"] == 1
        assert rows(handle2, "SELECT COUNT(*) AS n FROM observations")[0]["n"] >= 1
        snapshot = EgressGate(context2).budget.snapshot()
        assert snapshot["spent"] == 2 and snapshot["reserved"] == 0
        assert EgressGate(context2).outbound_count() == 2
    finally:
        handle2.stop()


def test_small_trial_first_judge_error_stops_further_model_calls(tmp_path) -> None:
    override = [
        "DEEPSALE_LLM_MAX_ATTEMPTS=3",
        "DEEPSALE_LLM_FALLBACK_MODELS=fallback-model",
    ]
    for name, llm_factory in (
        ("500", lambda: FakeLLM(status=500)),
        # Would succeed on a second attempt; small trial must not retry.
        ("timeout", lambda: FakeLLM(timeout_times=1)),
    ):
        context = _service_workspace(tmp_path / ("err-judge-" + name), llm_extra=override)
        transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
        llm = llm_factory()
        handle = _start_handle(context, transport, llm)
        try:
            client = handle.client()
            _open_source(client)
            started = client.v1_start_run(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": "small-judge-" + name,
                    "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
                }
            )
            run = wait_run(client, started["run_id"], timeout=20)
            assert run["status"] == "failed"
            assert run["error"] == "tikhub_judge_failed: needs_rejudge"
            assert len(transport.calls) == 5
            assert run["counts"]["posts_fetched"] == 2
            assert run["counts"]["comments_fetched"] == 2
            assert run["counts"]["needs_rejudge"] >= 1
            assert run["counts"]["judged_total"] <= 1
            assert llm.calls == 1
            assert len(llm.requests) == 1
            assert llm.requests[0]["body"]["model"] == "test-model"
            assert rows(handle, "SELECT COUNT(*) AS n FROM observations")[0]["n"] >= 2
            assert (
                rows(handle, "SELECT COUNT(*) AS n FROM sources WHERE object_type = 'comment'")[0]["n"]
                == 0
            )
            assert EgressGate(context).budget.snapshot()["spent"] == 5
        finally:
            handle.stop()

    # The same timeout settings keep normal-batch retry behavior.
    normal_context = _service_workspace(
        tmp_path / "normal-judge-retry", llm_extra=override
    )
    normal_transport = FakeTikHub(note_ids=[NOTE_A], comments_per_note=1)
    normal_llm = FakeLLM(timeout_times=1)
    normal_handle = _start_handle(normal_context, normal_transport, normal_llm)
    try:
        client = normal_handle.client()
        _open_source(client, budget_cents=42)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "normal-judge-retry",
                "options": {"include_comments": False},
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed"
        assert normal_llm.calls == 2
        assert all(
            req["body"]["model"] == "test-model"
            for req in normal_llm.requests
        )
    finally:
        normal_handle.stop()


def test_small_trial_quote_stale_and_invalid_rejected_without_ledger_change(
    tmp_path,
) -> None:
    context = _service_workspace(tmp_path / "quote-service")
    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        baseline = EgressGate(context).budget.snapshot()
        base_runs = len(client.v1_runs()["runs"])

        def post(options, task_id):
            return _post(
                handle,
                "/api/v1/runs",
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": task_id,
                    "options": options,
                },
            )

        missing = dict(SIDEBAR_SMALL_TRIAL_OPTIONS)
        missing.pop("max_cost_cents")
        for options, expected in (
            (missing, "small_trial_quote_required"),
            (
                {**SIDEBAR_SMALL_TRIAL_OPTIONS, "max_cost_cents": True},
                "small_trial_quote_invalid",
            ),
            ({**SIDEBAR_SMALL_TRIAL_OPTIONS, "max_cost_cents": 0}, "small_trial_quote_invalid"),
            ({**SIDEBAR_SMALL_TRIAL_OPTIONS, "max_cost_cents": "5"}, "small_trial_quote_invalid"),
            ({**SIDEBAR_SMALL_TRIAL_OPTIONS, "max_cost_cents": 4}, "small_trial_quote_stale"),
            ({**SIDEBAR_SMALL_TRIAL_OPTIONS, "max_cost_cents": 6}, "small_trial_quote_stale"),
        ):
            status, answer = post(options, "quote-invalid")
            assert status == 400 and answer["error"] == "invalid_options"
            assert expected in answer["detail"], (options, answer)
            assert transport.calls == []
            assert EgressGate(context).budget.snapshot() == baseline
            assert len(client.v1_runs()["runs"]) == base_runs
            assert llm.calls == 0

        # User saw $0.05; operator raises the configured unit price to 2 cents
        # before the click. The old quote must be rejected for a refresh.
        lines = [
            line
            for line in context.secrets_path.read_text(encoding="utf-8").splitlines()
            if not line.startswith("DEEPSALE_TIKHUB_CALL_COST_CENTS=")
        ]
        lines.append("DEEPSALE_TIKHUB_CALL_COST_CENTS=2")
        context.secrets_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        readiness = client.v1_readiness()
        tikhub_view = next(s for s in readiness["sources"] if s["id"] == "tikhub")
        assert tikhub_view["limits"]["small_trial"]["estimated_max_cost_cents"] == 10
        assert tikhub_view["limits"]["small_trial"]["estimated_max_cost_usd"] == "0.10"
        status, answer = post(SIDEBAR_SMALL_TRIAL_OPTIONS, "quote-stale")
        assert status == 400 and answer["error"] == "invalid_options"
        assert "small_trial_quote_stale" in answer["detail"]
        assert transport.calls == []
        assert EgressGate(context).budget.snapshot() == baseline
        assert len(client.v1_runs()["runs"]) == base_runs
        assert llm.calls == 0

        refreshed = {**SIDEBAR_SMALL_TRIAL_OPTIONS, "max_cost_cents": 10}
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "quote-refreshed",
                "options": refreshed,
            }
        )
        assert started["run"]["options"]["max_cost_cents"] == 10
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed"
        assert len(transport.calls) == 5
        assert run["counts"]["requests_made"] == 5
        assert run["counts"]["cost_cents"] == 10
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 10 and snapshot["reserved"] == 0
        assert snapshot["budget"] == 20 and snapshot["available"] == 10
    finally:
        handle.stop()


def test_small_trial_worker_rechecks_persisted_quote_before_outbound(
    tmp_path, monkeypatch
) -> None:
    context = _service_workspace(tmp_path / "quote-worker")
    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    llm = FakeLLM(quote="预算充足")
    original_build = source_runs.drivers_module.build_driver
    built = []

    def build_after_cost_change(*args, **kwargs):
        ctx = args[1] if len(args) > 1 else kwargs["context"]
        built.append(True)
        lines = [
            line
            for line in ctx.secrets_path.read_text(encoding="utf-8").splitlines()
            if not line.startswith("DEEPSALE_TIKHUB_CALL_COST_CENTS=")
        ]
        lines.append("DEEPSALE_TIKHUB_CALL_COST_CENTS=2")
        ctx.secrets_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return original_build(*args, **kwargs)

    monkeypatch.setattr(
        source_runs.drivers_module, "build_driver", build_after_cost_change
    )
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        baseline = EgressGate(context).budget.snapshot()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "quote-worker",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert built == [True]
        assert run["status"] == "failed"
        assert run["error"] == "invalid_options:small_trial_quote_stale"
        assert run["options"]["max_cost_cents"] == 5
        assert transport.calls == []
        assert llm.calls == 0
        assert EgressGate(context).budget.snapshot() == baseline
        assert EgressGate(context).outbound_count() == 0
        assert rows(handle, "SELECT COUNT(*) AS n FROM observations")[0]["n"] == 0
    finally:
        handle.stop()


def test_persisted_small_trial_validation_never_falls_back_to_normal_batch(
    tmp_path, monkeypatch
) -> None:
    for options, expected in (
        ({"small_trial": 1, "max_cost_cents": 5}, "small_trial_must_be_boolean"),
        (
            {"small_trial": False, "max_cost_cents": 5},
            "small_trial_required_for_quote",
        ),
        ({"max_cost_cents": 5}, "small_trial_required_for_quote"),
    ):
        with pytest.raises(source_runs.OptionsError) as caught:
            source_runs.persisted_small_trial_mode(options, "tikhub")
        assert str(caught.value) == expected
    assert source_runs.persisted_small_trial_mode(
        {"small_trial": False, "max_cost_cents": None}, "tikhub"
    ) is False
    assert source_runs.persisted_small_trial_mode({}, "tikhub") is False

    context = _service_workspace(tmp_path / "persisted-invalid")
    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    llm = FakeLLM(quote="预算充足")
    original_worker = source_runs.run_real_worker

    def tampered_worker(state, run_id, event):
        with state.db_lock:
            store = Store.open(state.context)
            try:
                row = store._connection.execute(
                    "SELECT config_json FROM runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                config = json.loads(row["config_json"] or "{}")
                config["options"]["small_trial"] = 1
                store._connection.execute(
                    "UPDATE runs SET config_json = ? WHERE run_id = ?",
                    (json.dumps(config, ensure_ascii=False), run_id),
                )
                store._connection.commit()
            finally:
                store.close()
        lines = [
            line
            for line in state.context.secrets_path.read_text(
                encoding="utf-8"
            ).splitlines()
            if not line.startswith("DEEPSALE_TIKHUB_CALL_COST_CENTS=")
        ]
        lines.append("DEEPSALE_TIKHUB_CALL_COST_CENTS=2")
        state.context.secrets_path.write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
        return original_worker(state, run_id, event)

    monkeypatch.setattr(source_runs, "run_real_worker", tampered_worker)
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        baseline = EgressGate(context).budget.snapshot()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "persisted-int-one",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed"
        assert run["error"] == "invalid_options:small_trial_must_be_boolean"
        assert transport.calls == []
        assert llm.calls == 0
        assert EgressGate(context).budget.snapshot() == baseline
        assert EgressGate(context).outbound_count() == 0
        assert rows(handle, "SELECT COUNT(*) AS n FROM observations")[0]["n"] == 0
    finally:
        handle.stop()


def test_persisted_plan_cannot_exceed_max_queries_before_request(
    tmp_path, monkeypatch
) -> None:
    context = _service_workspace(tmp_path / "plan-cap")
    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    llm = FakeLLM(quote="预算充足")
    original_worker = source_runs.run_real_worker

    def tampered_worker(state, run_id, event):
        with state.db_lock:
            store = Store.open(state.context)
            try:
                row = store._connection.execute(
                    "SELECT config_json FROM runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                config = json.loads(row["config_json"] or "{}")
                queries = list((config.get("plan") or {}).get("queries") or [])
                assert queries
                config["plan"]["queries"] = [queries[0], "second-keyword-must-not-run"]
                store._connection.execute(
                    "UPDATE runs SET config_json = ? WHERE run_id = ?",
                    (json.dumps(config, ensure_ascii=False), run_id),
                )
                store._connection.commit()
            finally:
                store.close()
        return original_worker(state, run_id, event)

    monkeypatch.setattr(source_runs, "run_real_worker", tampered_worker)
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        baseline = EgressGate(context).budget.snapshot()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "plan-two-words",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed"
        assert run["error"] == "invalid_options:plan_queries_exceed_max_queries"
        assert transport.calls == []
        assert llm.calls == 0
        assert EgressGate(context).budget.snapshot() == baseline
        assert EgressGate(context).outbound_count() == 0
        assert rows(handle, "SELECT COUNT(*) AS n FROM observations")[0]["n"] == 0
    finally:
        handle.stop()


def test_small_trial_fatal_comment_failure_keeps_only_cached_detail(
    tmp_path,
) -> None:
    for label, comment_result in (
        ("403", {"status": 403, "json": {"code": 403}, "error": None}),
        (
            "structure",
            {"status": 200, "json": {"code": 200, "data": {"comments": "bad"}}, "error": None},
        ),
    ):
        context = _service_workspace(tmp_path / ("comment-fatal-" + label))
        base_transport = FakeTikHub(note_ids=[NOTE_A], comments_per_note=1)

        def handler(path, params, headers, timeout_s, _base=base_transport, _result=comment_result):
            if path == tikhub.COMMENTS_PATH:
                return _result
            return _base.get(path, params, headers, timeout_s)

        transport = FakeTikHub(note_ids=[NOTE_A], handler=handler)
        llm = FakeLLM(quote="预算充足")
        handle = _start_handle(context, transport, llm)
        try:
            client = handle.client()
            _open_source(client, budget_cents=20)
            started = client.v1_start_run(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": "fatal-comment-" + label,
                    "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
                }
            )
            run = wait_run(client, started["run_id"], timeout=20)
            assert run["status"] == "failed"
            assert run["error"] in (
                "tikhub_comments_failed: auth_failed:http_403",
                "tikhub_comments_failed: comment_unparseable",
            )
            assert len(transport.calls) == 3
            assert run["counts"]["posts_fetched"] == 0
            assert rows(handle, "SELECT COUNT(*) AS n FROM observations")[0]["n"] == 0
            cache_dir = context.base_dir / "cache" / "tikhub_paid"
            cache_text = "\n".join(
                path.read_text(encoding="utf-8")
                for path in cache_dir.glob("*.json")
            )
            assert NOTE_A in cache_text
            snapshot = EgressGate(context).budget.snapshot()
            assert snapshot["spent"] == 3 and snapshot["reserved"] == 0
            assert EgressGate(context).outbound_count() == 3
        finally:
            handle.stop()


def test_small_trial_top_level_comment_note_id_mismatch_stops_at_third_request(
    tmp_path,
) -> None:
    context = _service_workspace(tmp_path / "comment-top-note-id")
    base_transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    marker = "SYNTHETIC_TOPLEVEL_COMMENT_MARKER"

    def handler(path, params, headers, timeout_s):
        result = base_transport.get(path, params, headers, timeout_s)
        if path == tikhub.COMMENTS_PATH and params.get("note_id") == NOTE_A:
            result["json"]["note_id"] = NOTE_B
            result["json"]["data"]["data"]["comments"][0]["content"] = marker
        return result

    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], handler=handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "top-level-comment-mismatch",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed"
        assert run["error"] == "tikhub_comments_failed: comment_identity_mismatch"
        assert len(transport.calls) == 3
        assert run["counts"]["posts_fetched"] == 0
        assert run["counts"].get("model_calls", 0) == 0
        assert llm.calls == 0
        assert rows(handle, "SELECT COUNT(*) AS n FROM observations")[0]["n"] == 0
        cache_dir = context.base_dir / "cache" / "tikhub_paid"
        cache_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in cache_dir.glob("*.json")
        )
        assert marker not in cache_text
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 3 and snapshot["reserved"] == 0
        assert EgressGate(context).outbound_count() == 3
    finally:
        handle.stop()


def test_tikhub_auth_failure_observability_is_fixed_and_stage_specific(tmp_path) -> None:
    marker = "SYNTHETIC_PROVIDER_BODY_SECRET"
    cases = (
        (
            "search-http-401",
            tikhub.SEARCH_PATH,
            {"status": 401, "json": {"code": 401, "message": marker}, "error": None},
            "tikhub_search_failed: auth_failed:http_401",
            1,
        ),
        (
            "search-http-403",
            tikhub.SEARCH_PATH,
            {"status": 403, "json": {"code": 403, "message": marker}, "error": None},
            "tikhub_search_failed: auth_failed:http_403",
            1,
        ),
        (
            "search-business-auth",
            tikhub.SEARCH_PATH,
            {"status": 200, "json": {"code": 401, "message": marker}, "error": None},
            "tikhub_search_failed: auth_failed:business_auth",
            1,
        ),
        (
            "detail-http-403",
            tikhub.DETAIL_PATH,
            {"status": 403, "json": {"code": 403, "message": marker}, "error": None},
            "tikhub_detail_failed: auth_failed:http_403",
            2,
        ),
        (
            "detail-business-auth",
            tikhub.DETAIL_PATH,
            {"status": 200, "json": {"code": 403, "message": marker}, "error": None},
            "tikhub_detail_failed: auth_failed:business_auth",
            2,
        ),
        (
            "comments-http-403",
            tikhub.COMMENTS_PATH,
            {"status": 403, "json": {"code": 403, "message": marker}, "error": None},
            "tikhub_comments_failed: auth_failed:http_403",
            3,
        ),
        (
            "comments-business-auth",
            tikhub.COMMENTS_PATH,
            {"status": 200, "json": {"code": 403, "message": marker}, "error": None},
            "tikhub_comments_failed: auth_failed:business_auth",
            3,
        ),
    )
    for label, target, response, expected, expected_calls in cases:
        context = _service_workspace(tmp_path / label)
        base_transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

        def handler(path, params, headers, timeout_s, _target=target, _response=response):
            if path == _target:
                return _response
            return base_transport.get(path, params, headers, timeout_s)

        transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], handler=handler)
        llm = FakeLLM(quote="预算充足")
        handle = _start_handle(context, transport, llm)
        try:
            client = handle.client()
            _open_source(client, budget_cents=20)
            started = client.v1_start_run(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": "observability-" + label,
                    "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
                }
            )
            run = wait_run(client, started["run_id"], timeout=20)
            assert run["status"] == "failed", label
            assert run["error"] == expected, label
            assert marker not in (run.get("error") or ""), label
            assert len(transport.calls) == expected_calls, label
            assert llm.calls == 0, label
            assert run["counts"].get("model_calls", 0) == 0, label
            assert rows(handle, "SELECT COUNT(*) AS n FROM observations")[0]["n"] == 0, label
        finally:
            handle.stop()


def test_small_trial_respects_existing_trial_cap_and_ledger(tmp_path) -> None:
    context = _service_workspace(tmp_path / "trial-cap")
    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=42)
        tikhub.ensure_trial_setting(
            handle.context, max_requests=2, budget_cents=42
        )
        trial_path = handle.context.base_dir / "run" / "tikhub_trial.json"
        trial_bytes = trial_path.read_bytes()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "small-trial-cap",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "stopped"
        assert run["error"] == "request_limit_reached"
        assert [call["path"] for call in transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
        ]
        assert llm.calls == 0
        assert trial_path.read_bytes() == trial_bytes
        # The paid detail is already cached before the comment request hits
        # the existing trial cap, so no received data is lost.
        assert run["counts"]["posts_fetched"] == 0
        cache_dir = context.base_dir / "cache" / "tikhub_paid"
        cache_docs = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in cache_dir.glob("*.json")
        ]
        assert any(NOTE_A in (doc.get("notes") or {}) for doc in cache_docs)
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 2 and snapshot["reserved"] == 0
        assert EgressGate(context).outbound_count() == 2
    finally:
        handle.stop()


def test_small_trial_skips_transient_upstream_400_within_hard_cap(tmp_path) -> None:
    marker = "SYNTHETIC_PROVIDER_400_SECRET_TEXT"
    retry_message = (
        "Request failed. Please retry in a moment. You won't be charged. "
        + marker
    )
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def handler(path, params, headers, timeout_s):
        if path == tikhub.DETAIL_PATH and params.get("note_id") == NOTE_A:
            return {
                "status": 400,
                "json": {"message": retry_message},
                "error": None,
            }
        return base.get(path, params, headers, timeout_s)

    context = _service_workspace(tmp_path / "retryable-400-skip")
    transport = FakeTikHub(handler=handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "retryable-400-skip",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        calls = transport.calls
        assert len(calls) <= 5
        assert [call["path"] for call in calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
            tikhub.DETAIL_PATH,
            tikhub.COMMENTS_PATH,
        ]
        detail_ids = [
            call["params"]["note_id"]
            for call in calls
            if call["path"] == tikhub.DETAIL_PATH
        ]
        assert detail_ids == [NOTE_A, NOTE_B]
        counts = run["counts"]
        assert counts["technical_failures"] == 1
        assert counts["posts_fetched"] == 1
        assert counts["comments_fetched"] == 1
        assert counts["requests_made"] == 4
        assert counts["billable_requests"] == 4
        assert counts["cost_cents"] == 4
        assert not run.get("error")
        serialized = json.dumps(run, ensure_ascii=False)
        assert marker not in serialized
        assert "You won't be charged" not in serialized
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 4 and snapshot["reserved"] == 0
        assert EgressGate(context).outbound_count() == 4
        for path in context.base_dir.rglob("*"):
            if path.is_file():
                assert marker.encode("utf-8") not in path.read_bytes(), path
        assert any(
            lead["state"] == "pending_review"
            for lead in client.v1_leads()["leads"]
        )
    finally:
        handle.stop()


def test_small_trial_all_candidates_transient_400_exhausts_with_clear_error(
    tmp_path,
) -> None:
    marker = "SYNTHETIC_PROVIDER_400_SECRET_TEXT"
    retry_message = "wont be charged " + marker
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def handler(path, params, headers, timeout_s):
        if path == tikhub.DETAIL_PATH:
            return {
                "status": 400,
                "json": {"detail": retry_message},
                "error": None,
            }
        return base.get(path, params, headers, timeout_s)

    context = _service_workspace(tmp_path / "retryable-400-two-candidates")
    transport = FakeTikHub(handler=handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "retryable-400-two-candidates",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed"
        assert (
            run["error"]
            == "tikhub_detail_failed: http_400_upstream_retryable"
        )
        assert [call["path"] for call in transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
            tikhub.DETAIL_PATH,
        ]
        assert len(transport.calls) <= 5
        counts = run["counts"]
        assert counts["technical_failures"] == 2
        assert counts["posts_fetched"] == 0
        assert counts["fetched_total"] == 0
        assert counts["requests_made"] == 3
        assert counts["cost_cents"] == 3
        assert llm.calls == 0
        assert marker not in json.dumps(run, ensure_ascii=False)
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 3 and snapshot["reserved"] == 0
        assert EgressGate(context).outbound_count() == 3
    finally:
        handle.stop()


def test_retryable_upstream_400_stops_after_two_skips_without_exceeding_cap(
    tmp_path,
) -> None:
    marker = "SYNTHETIC_PROVIDER_400_SECRET_TEXT"
    retry_message = "Request failed. Please retry later. " + marker
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B, NOTE_C], comments_per_note=0)

    def handler(path, params, headers, timeout_s):
        if path == tikhub.DETAIL_PATH:
            return {
                "status": 400,
                "json": {"msg": retry_message},
                "error": None,
            }
        return base.get(path, params, headers, timeout_s)

    context = _service_workspace(tmp_path / "retryable-400-three")
    transport = FakeTikHub(handler=handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "retryable-400-three",
                "options": {
                    "max_notes": 3,
                    "max_requests": 6,
                    "include_comments": False,
                },
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed"
        assert (
            run["error"]
            == "tikhub_detail_failed: http_400_upstream_retryable"
        )
        assert [call["path"] for call in transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
            tikhub.DETAIL_PATH,
            tikhub.DETAIL_PATH,
        ]
        assert [
            call["params"]["note_id"] for call in transport.calls[1:]
        ] == [NOTE_A, NOTE_B, NOTE_C]
        counts = run["counts"]
        assert counts["technical_failures"] == 3
        assert counts["posts_fetched"] == 0
        assert counts["fetched_total"] == 0
        assert counts["requests_made"] == 4
        assert counts["cost_cents"] == 4
        assert llm.calls == 0
        assert marker not in json.dumps(run, ensure_ascii=False)
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 4 and snapshot["reserved"] == 0
        assert EgressGate(context).outbound_count() == 4
    finally:
        handle.stop()


def test_retryable_upstream_400_skip_respects_compact_request_cap(tmp_path) -> None:
    marker = "SYNTHETIC_PROVIDER_400_SECRET_TEXT"
    retry_message = "Please retry; you won't be charged. " + marker
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def handler(path, params, headers, timeout_s):
        if path == tikhub.DETAIL_PATH and params.get("note_id") == NOTE_A:
            return {
                "status": 400,
                "json": {"message": retry_message},
                "error": None,
            }
        return base.get(path, params, headers, timeout_s)

    options = {
        **SIDEBAR_SMALL_TRIAL_OPTIONS,
        "max_notes": 2,
        "max_requests": 3,
        "max_cost_cents": 3,
    }
    context = _service_workspace(tmp_path / "retryable-400-compact")
    transport = FakeTikHub(handler=handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=10)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "retryable-400-compact",
                "options": options,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "stopped"
        assert run["error"] == "request_limit_reached"
        assert [call["path"] for call in transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
            tikhub.DETAIL_PATH,
        ]
        assert len(transport.calls) == 3
        counts = run["counts"]
        assert counts["technical_failures"] == 1
        assert counts["requests_made"] == 3
        assert counts["billable_requests"] == 3
        assert counts["cost_cents"] == 3
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 3 and snapshot["reserved"] == 0
        assert EgressGate(context).outbound_count() == 3
        assert marker not in json.dumps(run, ensure_ascii=False)
    finally:
        handle.stop()


@pytest.mark.parametrize(
    ("label", "target", "response", "expected", "expected_paths"),
    [
        (
            "plain-400",
            tikhub.DETAIL_PATH,
            {
                "status": 400,
                "json": {"message": "bad request"},
                "error": None,
            },
            "tikhub_detail_failed: http_400",
            [tikhub.SEARCH_PATH, tikhub.DETAIL_PATH],
        ),
        (
            "detail-401",
            tikhub.DETAIL_PATH,
            {
                "status": 401,
                "json": {"message": "SYNTHETIC_AUTH_MARKER"},
                "error": None,
            },
            "tikhub_detail_failed: auth_failed:http_401",
            [tikhub.SEARCH_PATH, tikhub.DETAIL_PATH],
        ),
        (
            "detail-403",
            tikhub.DETAIL_PATH,
            {
                "status": 403,
                "json": {"message": "SYNTHETIC_AUTH_MARKER"},
                "error": None,
            },
            "tikhub_detail_failed: auth_failed:http_403",
            [tikhub.SEARCH_PATH, tikhub.DETAIL_PATH],
        ),
        (
            "detail-404",
            tikhub.DETAIL_PATH,
            {"status": 404, "json": {"code": 404}, "error": None},
            "tikhub_detail_failed: not_found",
            [tikhub.SEARCH_PATH, tikhub.DETAIL_PATH],
        ),
        (
            "comment-retry-400",
            tikhub.COMMENTS_PATH,
            {
                "status": 400,
                "json": {
                    "message": (
                        "Request failed. Please retry later. "
                        "You won't be charged. SYNTHETIC_COMMENT_MARKER"
                    )
                },
                "error": None,
            },
            "tikhub_comments_failed: comment_error",
            [
                tikhub.SEARCH_PATH,
                tikhub.DETAIL_PATH,
                tikhub.COMMENTS_PATH,
            ],
        ),
    ],
)
def test_small_trial_other_upstream_errors_still_stop_on_first_error(
    tmp_path, label, target, response, expected, expected_paths
) -> None:
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def handler(path, params, headers, timeout_s):
        if path == target and params.get("note_id") == NOTE_A:
            return response
        return base.get(path, params, headers, timeout_s)

    context = _service_workspace(tmp_path / ("stop-" + label))
    transport = FakeTikHub(handler=handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=10)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "stop-" + label,
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed", label
        assert run["error"] == expected, label
        assert [call["path"] for call in transport.calls] == expected_paths, label
        assert not any(
            call["params"].get("note_id") == NOTE_B
            for call in transport.calls
        ), label
        counts = run["counts"]
        assert counts["technical_failures"] == 1, label
        assert counts["requests_made"] == len(expected_paths), label
        assert counts["cost_cents"] == len(expected_paths), label
        assert llm.calls == 0, label
        serialized = json.dumps(run, ensure_ascii=False)
        assert "SYNTHETIC_AUTH_MARKER" not in serialized, label
        assert "SYNTHETIC_COMMENT_MARKER" not in serialized, label
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == len(expected_paths), label
        assert snapshot["reserved"] == 0, label
        assert EgressGate(context).outbound_count() == len(expected_paths), label
    finally:
        handle.stop()


def test_small_trial_skips_empty_detail_and_fetches_second_note(tmp_path) -> None:
    marker = "SYNTHETIC_EMPTY_DETAIL_CANARY"
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def handler(path, params, headers, timeout_s):
        if (
            path == tikhub.DETAIL_PATH
            and params.get("note_id") == NOTE_A
        ):
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "msg": "Bearer " + marker,
                    "data": {
                        "code": 0,
                        "success": True,
                        "msg": "https://synthetic.invalid/" + NOTE_A,
                        "data": [],
                    },
                },
                "error": None,
            }
        return base.get(path, params, headers, timeout_s)

    context = _service_workspace(tmp_path / "empty-detail-skip")
    transport = FakeTikHub(handler=handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "empty-detail-skip",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        calls = transport.calls
        assert len(calls) <= 5
        assert [call["path"] for call in calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
            tikhub.DETAIL_PATH,
            tikhub.COMMENTS_PATH,
        ]
        assert [
            call["params"]["note_id"]
            for call in calls
            if call["path"] == tikhub.DETAIL_PATH
        ] == [NOTE_A, NOTE_B]
        counts = run["counts"]
        assert counts["technical_failures"] == 1
        assert counts["posts_fetched"] == 1
        assert counts["comments_fetched"] == 1
        assert counts["requests_made"] == 4
        assert counts["billable_requests"] == 4
        assert counts["cost_cents"] == 4
        assert not run.get("error")
        assert marker not in json.dumps(run, ensure_ascii=False)
        diag_path = (
            handle.context.base_dir
            / "run"
            / "tikhub_last_unparseable.json"
        )
        assert diag_path.exists()
        diag = json.loads(diag_path.read_text(encoding="utf-8"))
        assert diag["reject_step"] == "inner_empty_list"
        assert diag["stage"] == "detail"
        assert diag["http_status"] == 200
        assert isinstance(diag["recorded_at"], str) and diag["recorded_at"]
        text = diag_path.read_text(encoding="utf-8")
        for canary in (
            NOTE_A,
            NOTE_B,
            marker,
            "Bearer",
            "https://",
            "synthetic.invalid",
            "Authorization",
        ):
            assert canary not in text
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 4 and snapshot["reserved"] == 0
        assert EgressGate(context).outbound_count() == 4
        assert any(
            lead["state"] == "pending_review"
            for lead in client.v1_leads()["leads"]
        )
    finally:
        handle.stop()


def test_small_trial_empty_text_detail_stops_and_writes_zero_leak_diag(
    tmp_path,
) -> None:
    marker = "SYNTHETIC_UNPARSEABLE_DETAIL_CANARY"
    body_canary = "CANARY_BODY_MUST_NOT_LEAK"
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def handler(path, params, headers, timeout_s):
        if (
            path == tikhub.DETAIL_PATH
            and params.get("note_id") == NOTE_A
        ):
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "msg": "Bearer " + marker,
                    "data": {
                        "code": 0,
                        "success": True,
                        "msg": "https://synthetic.invalid/" + marker,
                        "data": [
                            {
                                "id": NOTE_A,
                                "model_type": "note",
                                "type": "normal",
                                "title": "",
                                "desc": "",
                                "raw_body": body_canary,
                                "share_url": "https://synthetic.invalid/"
                                + marker,
                                "message": "Bearer " + marker,
                            }
                        ],
                    },
                },
                "error": None,
            }
        return base.get(path, params, headers, timeout_s)

    context = _service_workspace(tmp_path / "empty-text-detail")
    transport = FakeTikHub(handler=handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "empty-text-detail",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed", run
        assert run["error"] == "tikhub_detail_failed: detail_unparseable"
        assert len(transport.calls) == 2
        assert [call["path"] for call in transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
        ]
        assert not any(
            call["params"].get("note_id") == NOTE_B
            for call in transport.calls
        )
        counts = run["counts"]
        assert counts["technical_failures"] == 1
        assert counts["posts_fetched"] == 0
        assert counts["requests_made"] == 2
        assert counts["billable_requests"] == 2
        assert counts["cost_cents"] == 2
        assert llm.calls == 0
        assert marker not in json.dumps(run, ensure_ascii=False)
        diag_path = (
            handle.context.base_dir
            / "run"
            / "tikhub_last_unparseable.json"
        )
        assert diag_path.exists()
        diag = json.loads(diag_path.read_text(encoding="utf-8"))
        assert diag["reject_step"] == "empty_text"
        assert diag["stage"] == "detail"
        assert diag["http_status"] == 200
        assert isinstance(diag["recorded_at"], str) and diag["recorded_at"]
        text = diag_path.read_text(encoding="utf-8")
        for canary in (
            NOTE_A,
            NOTE_B,
            marker,
            body_canary,
            "Bearer",
            "https://",
            "synthetic.invalid",
            "Authorization",
        ):
            assert canary not in text
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 2 and snapshot["reserved"] == 0
        assert EgressGate(context).outbound_count() == 2
    finally:
        handle.stop()
