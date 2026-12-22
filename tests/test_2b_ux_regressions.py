"""Regression coverage for UX defects D1/D2-backend/D3/D4/D8.

All tests are offline synthetic: no real keys, network calls or external
services are touched.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from deepsale import query_planner, runs
from deepsale.packs.registry import PackRegistry
from deepsale.workspace import WorkspaceContext
from p2a_harness import pending_leads, raw, rows, run_sample, settings, start_single, scalar

REPO = Path(__file__).resolve().parent.parent


def test_d1_planner_and_offline_sample_override_pack_default_city(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "planner", mode="self-hosted", client="default", create=True
    )
    registry = PackRegistry(context, builtin_packs_dir=REPO / "packs")
    pack = registry.load("dental", "1.0.0")
    queries = query_planner.build_base_queries(
        pack, {"goal": "隐形矫正", "city": "杭州"}, max_queries=12
    )
    joined = "\n".join(queries)
    assert "杭州" in joined
    assert "上海" not in joined
    assert "上海 隐形矫正 求推荐" not in queries
    assert all("上海" not in query for query in queries)

    sample = runs.build_sample(pack, {"goal": "隐形矫正", "city": "杭州"})
    positive = [
        entry["fetch"]["text"] for entry in sample["batch"]["observations"][:2]
    ]
    assert positive and all("杭州" in text for text in positive)
    assert all("上海" not in text for text in positive)

    # Generic pack: every non-default city term replacement derives from
    # pack.city_terms; no industry or city literal exists in core code.
    generic = replace(
        pack,
        city_terms=("甲城", "北区", "南区"),
        search_seeds=(
            "甲城北区 咨询 求推荐",
            "甲城 咨询 求推荐",
            "{city} 咨询 对比",
        ),
    )
    generic_queries = query_planner.build_base_queries(
        generic, {"goal": "咨询", "city": "乙城"}, max_queries=8
    )
    assert generic_queries
    assert all("甲城" not in query for query in generic_queries)
    assert any("乙城" in query for query in generic_queries)


def test_d2_query_plan_reports_min_tuning_count_and_reject_histogram(tmp_path) -> None:
    handle = start_single(
        tmp_path / "instance",
        settings=settings(run_step_delay=0.0),
    )
    try:
        client = handle.client()
        plan = client.v1_query_plan(
            pack="design", version="1.0.0", goal="品牌VI", city="上海", max_queries=4
        )["plan"]
        assert plan["min_tuning_count"] == 2
        assert isinstance(plan["reject_histogram"], dict)
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        rejected = pending[0]
        client.v1_review(
            rejected["lead_code"],
            {
                "actor": "human",
                "decision": "reject",
                "reason_code": "city_mismatch",
                "reason_text": "非目标城市",
            },
        )
        preview = client.v1_query_plan(
            pack="design", version="1.0.0", goal="品牌VI", city="上海", max_queries=4
        )["plan"]
        assert preview["reject_histogram"].get("city_mismatch", 0) >= 1
        queue = client.v1_rejudge_queue()
        assert all(
            item.get("lead_code") != rejected["lead_code"]
            for item in queue.get("queue") or []
        )
    finally:
        handle.stop()


def test_reject_histogram_isolates_batches_by_pack_and_client(tmp_path) -> None:
    handle = start_single(
        tmp_path / "instance", settings=settings(run_step_delay=0.0)
    )
    try:
        client = handle.client()
        task_ids = {}
        for pack_name, goal in (("design", "品牌VI"), ("dental", "隐形矫正")):
            run = run_sample(
                client, pack_name, "1.0.0", goal=goal, city="上海"
            )
            assert run["status"] == "completed"
            task_ids[pack_name] = run["task_id"]

        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            for task_id in task_ids.values():
                connection.execute(
                    "UPDATE judgments SET reject_code = NULL "
                    "WHERE lead_id IN (SELECT lead_id FROM leads WHERE task_id = ?)",
                    (task_id,),
                )
                judgment = connection.execute(
                    "SELECT j.judgment_id FROM judgments j "
                    "JOIN leads l ON l.lead_id = j.lead_id "
                    "WHERE l.task_id = ? ORDER BY j.judgment_id LIMIT 1",
                    (task_id,),
                ).fetchone()
                assert judgment is not None
                connection.execute(
                    "UPDATE judgments SET reject_code = ?, reject_text = ? "
                    "WHERE judgment_id = ?",
                    (
                        "shared_auto_code",
                        "synthetic auto rejection",
                        judgment[0],
                    ),
                )
            source = connection.execute(
                "SELECT b.workspace_id, b.snapshot_json, b.manifest, b.created_at, "
                "l.source_id, l.content_id FROM leads l "
                "JOIN batches b ON b.batch_id = l.first_batch_id "
                "WHERE l.task_id = ? ORDER BY l.lead_id LIMIT 1",
                (task_ids["design"],),
            ).fetchone()
            assert source is not None
            connection.execute(
                "INSERT INTO batches(batch_id, task_id, client, workspace_id, "
                "trigger, run_at, snapshot_json, manifest, created_at) "
                "VALUES ('foreign-batch', 'foreign-task', 'client_beta', ?, "
                "'manual_run', ?, ?, ?, ?)",
                (source[0], source[3], source[1], source[2], source[3]),
            )
            cursor = connection.execute(
                "INSERT INTO leads(code, client, task_id, source_id, content_id, "
                "first_batch_id, created_at) "
                "VALUES ('foreign-lead', 'client_beta', 'foreign-task', ?, ?, "
                "'foreign-batch', ?)",
                (source[4], source[5], source[3]),
            )
            connection.execute(
                "INSERT INTO judgments(lead_id, content_id, disposition, "
                "reject_code, reject_text, rules_fingerprint, judge_version, "
                "timeval_status, evidence_json, judged_at) "
                "VALUES (?, ?, 'rejected', 'shared_auto_code', "
                "'foreign client rejection', 'foreign-fp', 'foreign-v', "
                "'valid', '{}', ?)",
                (cursor.lastrowid, source[5], source[3]),
            )
            connection.commit()
        finally:
            connection.close()

        for pack_name, goal in (("design", "品牌VI"), ("dental", "隐形矫正")):
            plan = client.v1_query_plan(
                pack=pack_name,
                version="1.0.0",
                goal=goal,
                city="上海",
                max_queries=4,
            )["plan"]
            assert plan["reject_histogram"] == {"shared_auto_code": 1}
            assert plan["min_tuning_count"] == 2
            assert "shared_auto_code" not in {
                entry["code"] for entry in plan["tuning"]
            }
    finally:
        handle.stop()


def test_runs_list_excludes_other_client_rows_for_dashboard_history(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "INSERT INTO runs(run_id, workspace_id, client_id, task_id, "
                "pack_name, pack_version, source, status, stage, marker, batch_id, "
                "task_json, batch_json, pack_json, replies_json, recovery_replies_json, "
                "counts_json, config_json, error, stop_requested, created_at, "
                "updated_at, started_at, finished_at) "
                "SELECT 'foreign-run', workspace_id, 'client_beta', task_id, "
                "pack_name, pack_version, source, status, stage, marker, batch_id, "
                "task_json, batch_json, pack_json, replies_json, recovery_replies_json, "
                "counts_json, config_json, error, stop_requested, "
                "'9999-01-01T00:00:00+00:00', updated_at, started_at, finished_at "
                "FROM runs WHERE run_id = ?",
                (run["run_id"],),
            )
            connection.commit()
        finally:
            connection.close()
        listed = client.v1_runs()["runs"]
        assert [item["run_id"] for item in listed] == [run["run_id"]]
    finally:
        handle.stop()


def test_d3_withdraw_awaiting_authorize_is_local_durable_and_creates_nothing(tmp_path) -> None:
    root = tmp_path / "instance"
    handle = start_single(root, settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        assert len(pending) >= 2
        for lead in pending:
            client.v1_review(
                lead["lead_code"], {"actor": "human", "decision": "pass"}
            )
        before_items = client.v1_deliveries()["items"]
        awaiting = [item for item in before_items if item["status"] == "awaiting_authorize"]
        assert len(awaiting) == len(pending)
        target = awaiting[0]
        assert target["can_cancel"] is True
        before_funnel = client.v1_funnel()["funnel"]
        assert before_funnel["pending_push"] == len(pending)
        assert (
            before_funnel["pending_review"]
            + before_funnel["needs_rejudge"]
            + before_funnel["unresolved"]
            + before_funnel["rejected_auto"]
            + before_funnel["approved"]
            + before_funnel["rejected_human"]
            == before_funnel["total_leads"]
        )

        # Non-human and unknown identifiers write nothing.
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/%s/cancel" % target["lead_code"],
            {"actor": "agent", "reason": "sidebar_withdraw"},
            credential=handle.credential(),
        )
        assert status == 403 and answer["error"] == "unauthorized_actor"
        assert scalar(handle, "SELECT COUNT(*) FROM delivery_withdrawals") == 0

        cancelled = client.v1_cancel_delivery(
            target["lead_code"],
            {"actor": "human", "reason": "sidebar_withdraw"},
        )
        assert cancelled["ok"] is True and cancelled["cancelled"] is True
        assert cancelled["status"] == "withdrawn"
        assert cancelled["authorization_id"] is None and cancelled["task_ref"] is None
        assert cancelled["simulated"] is True and cancelled["real_outbound"] is False

        after_items = client.v1_deliveries()["items"]
        assert target["lead_code"] not in {
            item["lead_code"] for item in after_items
        }
        after_funnel = client.v1_funnel()["funnel"]
        assert after_funnel["pending_push"] == before_funnel["pending_push"] - 1
        assert after_funnel["approved"] == before_funnel["approved"]
        assert (
            after_funnel["pending_review"]
            + after_funnel["needs_rejudge"]
            + after_funnel["unresolved"]
            + after_funnel["rejected_auto"]
            + after_funnel["approved"]
            + after_funnel["rejected_human"]
            == after_funnel["total_leads"]
        )
        assert scalar(handle, "SELECT COUNT(*) FROM authorizations") == 0
        assert scalar(handle, "SELECT COUNT(*) FROM delivery_tasks") == 0
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 0
        audit = rows(
            handle,
            "SELECT actor, reason, lead_code FROM delivery_withdrawals",
        )
        assert audit == [
            {
                "actor": "human",
                "reason": "sidebar_withdraw",
                "lead_code": target["lead_code"],
            }
        ]
        # Second withdraw is idempotent and does not add another audit row.
        again = client.v1_cancel_delivery(
            target["lead_code"],
            {"actor": "human", "reason": "sidebar_withdraw"},
        )
        assert again["ok"] is True and again["already_withdrawn"] is True
        assert scalar(handle, "SELECT COUNT(*) FROM delivery_withdrawals") == 1
        # Withdrawn awaiting_authorize cannot be implicitly re-authorized.
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/authorize",
            {
                "actor": "human",
                "confirm": True,
                "lead_code": target["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": target["content_revision"],
            },
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "delivery_withdrawn"
        assert scalar(handle, "SELECT COUNT(*) FROM authorizations") == 0
    finally:
        handle.stop()

    restarted = start_single(root, settings=settings(run_step_delay=0.0))
    try:
        client = restarted.client()
        assert target["lead_code"] not in {
            item["lead_code"] for item in client.v1_deliveries()["items"]
        }
        funnel = client.v1_funnel()["funnel"]
        assert funnel["pending_push"] == len(pending) - 1
        assert (
            funnel["pending_review"]
            + funnel["needs_rejudge"]
            + funnel["unresolved"]
            + funnel["rejected_auto"]
            + funnel["approved"]
            + funnel["rejected_human"]
            == funnel["total_leads"]
        )
        assert scalar(restarted, "SELECT COUNT(*) FROM authorizations") == 0
        assert scalar(restarted, "SELECT COUNT(*) FROM delivery_tasks") == 0
        assert scalar(restarted, "SELECT COUNT(*) FROM deliveries") == 0
        audit = rows(
            restarted,
            "SELECT actor, reason FROM delivery_withdrawals",
        )
        assert audit == [{"actor": "human", "reason": "sidebar_withdraw"}]
    finally:
        restarted.stop()


def test_d4_funnel_unresolved_closes_and_leads_filter_includes_undecided(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        assert len(pending) >= 2
        unresolved_lead, other_lead = pending[0], pending[1]
        unresolved_content_id = scalar(
            handle,
            "SELECT content_id FROM leads WHERE lead_id = ?",
            (unresolved_lead["lead_id"],),
        )
        other_content_id = scalar(
            handle,
            "SELECT content_id FROM leads WHERE lead_id = ?",
            (other_lead["lead_id"],),
        )
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "DELETE FROM judgments WHERE lead_id = ? AND content_id = ?",
                (unresolved_lead["lead_id"], unresolved_content_id),
            )
            connection.execute(
                "INSERT INTO decisions(lead_id, content_id, decision, note, "
                "decided_at, scope, actor, reason_code, reason_text, batch_id, "
                "content_revision, decision_ref) VALUES (?, ?, 'pass', NULL, "
                "?, 'review_only', 'agent', NULL, NULL, NULL, 'rev-1', NULL)",
                (
                    other_lead["lead_id"],
                    other_content_id,
                    "2026-01-01T00:00:00+00:00",
                ),
            )
            connection.commit()
        finally:
            connection.close()

        funnel = client.v1_funnel()["funnel"]
        assert funnel["unresolved"] == 2
        assert (
            funnel["pending_review"]
            + funnel["needs_rejudge"]
            + funnel["unresolved"]
            + funnel["rejected_auto"]
            + funnel["approved"]
            + funnel["rejected_human"]
            == funnel["total_leads"]
        )
        filtered = client.v1_leads(state="unresolved")["leads"]
        codes = {lead["lead_code"] for lead in filtered}
        assert {unresolved_lead["lead_code"], other_lead["lead_code"]} <= codes
        assert len(filtered) == 2
    finally:
        handle.stop()


def test_d8_export_timestamps_use_local_offset_and_normalize_legacy_utc(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        client.v1_review(pending[0]["lead_code"], {"actor": "human", "decision": "pass"})
        exported = client.v1_export({"format": "csv", "basename": "tz-check"})
        assert exported["ok"] is True
        stored = rows(
            handle,
            "SELECT exported_at, path FROM export_logs ORDER BY export_id",
        )
        assert len(stored) == 1
        local_offset = datetime.now().astimezone().utcoffset()
        stored_time = datetime.fromisoformat(stored[0]["exported_at"])
        assert stored_time.tzinfo is not None
        assert stored_time.utcoffset() == local_offset
        workspace = client.v1_workspace()
        history = workspace["exports"]
        assert len(history) == 1
        history_time = datetime.fromisoformat(history[0]["exported_at"])
        assert history_time.tzinfo is not None
        assert history_time.utcoffset() == local_offset
        assert history[0]["exported_at"] == stored[0]["exported_at"]

        # Legacy SQLite datetime('now') UTC text is rendered in local time
        # with an explicit offset instead of a bare ambiguous timestamp.
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "INSERT INTO export_logs(workspace_id, client_id, kind, path, "
                "item_count, item_keys_json, execution_card_delta, exported_at) "
                "VALUES (?, 'default', 'csv', ?, 1, '[]', 0, '2026-01-01 00:00:00')",
                (handle.context.workspace, stored[0]["path"]),
            )
            connection.commit()
        finally:
            connection.close()
        history2 = client.v1_workspace()["exports"]
        assert len(history2) == 2
        expected = datetime(2026, 1, 1, tzinfo=timezone.utc).astimezone().isoformat(
            timespec="seconds"
        )
        for entry in history2:
            parsed = datetime.fromisoformat(entry["exported_at"])
            assert parsed.tzinfo is not None
            assert parsed.utcoffset() == local_offset
        assert expected in {entry["exported_at"] for entry in history2}
    finally:
        handle.stop()
