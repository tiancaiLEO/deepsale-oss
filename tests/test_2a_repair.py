"""Phase 2A repair regressions from the first independent REJECT findings."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from deepsale import gates, service as service_module
from deepsale.evidence import build_evidence_packet
from deepsale.judge import decide_disposition
from deepsale.models import LeadSignal, SourceLocator
from deepsale.packs.registry import PackRegistry
from deepsale.prefilter import prefilter_list_item
from deepsale.prompt_builder import build_judge_messages
from deepsale.tasks import extract_task_spec

from p2a_harness import (
    pending_leads,
    raw,
    rows,
    run_sample,
    scalar,
    settings,
    start_agency,
    start_run,
    start_single,
    wait_run,
)


def test_workspace_history_filters_tenant_and_foreign_export_paths(tmp_path) -> None:
    root = tmp_path / "agency"
    alpha = start_agency(root, "client_alpha", settings=settings())
    beta = start_agency(root, "client_beta", settings=settings())
    try:
        alpha.client().v1_status()
        beta.client().v1_status()
        beta_export = beta.context.base_dir / "exports" / "beta-secret.csv"
        beta_export.parent.mkdir(parents=True, exist_ok=True)
        beta_export.write_bytes(b"0123456789abcdefghijk")
        connection = sqlite3.connect(str(alpha.context.db_path))
        try:
            # Foreign client row and a same-tenant row with a path outside
            # this workspace's exports directory must both be silently skipped.
            connection.execute(
                "INSERT INTO export_logs(workspace_id, client_id, kind, path, item_count, "
                "item_keys_json, execution_card_delta, exported_at) VALUES (?, 'client_beta', 'csv', ?, 1, '[]', 0, '2026-01-01')",
                (alpha.context.workspace, str(beta_export)),
            )
            connection.execute(
                "INSERT INTO export_logs(workspace_id, client_id, kind, path, item_count, "
                "item_keys_json, execution_card_delta, exported_at) VALUES (?, 'client_alpha', 'csv', ?, 1, '[]', 0, '2026-01-01')",
                (alpha.context.workspace, str(beta_export)),
            )
            connection.commit()
        finally:
            connection.close()
        payload = alpha.client().v1_workspace()
        blob = str(payload)
        assert str(beta_export) not in blob
        assert "beta-secret.csv" not in blob
        assert payload["exports"] == []
        assert payload["storage"]["export_count"] == 0
    finally:
        alpha.stop()
        beta.stop()


def test_read_status_never_interrupts_a_starting_run_and_mutex_holds(tmp_path, monkeypatch) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    entered = threading.Event()
    release = threading.Event()
    original = gates.RiskGuard.record_round
    lock = threading.Lock()
    calls = {"count": 0}

    def blocking_record_round(self, now):
        with lock:
            calls["count"] += 1
            first = calls["count"] == 1
        if first:
            entered.set()
            if not release.wait(8):
                raise RuntimeError("probe_release_timeout")
        return original(self, now)

    monkeypatch.setattr(service_module.RiskGuard, "record_round", blocking_record_round)
    try:
        client = handle.client()
        result_box = {}

        def first_start():
            try:
                result_box["value"] = start_run(client, "design", "1.0.0", marker="RACE-FIRST")
            except BaseException as error:  # pragma: no cover - surfaced below
                result_box["error"] = repr(error)

        thread = threading.Thread(target=first_start)
        thread.start()
        try:
            assert entered.wait(8), "record_round was not reached"
            listed = client.v1_runs()["runs"]
            assert len(listed) == 1
            assert listed[0]["status"] in ("queued", "running"), listed[0]
            assert listed[0]["error"] is None
            status, answer = raw(
                handle.port,
                "POST",
                "/api/v1/runs",
                {"pack": {"name": "travel", "version": "1.0.0"}, "source": "sample"},
                credential=handle.credential(),
            )
            assert status == 409 and answer["error"] == "run_in_progress", (status, answer)
        finally:
            release.set()
            thread.join(timeout=10)
            assert not thread.is_alive()
        assert "error" not in result_box, result_box
        first_run = wait_run(client, result_box["value"]["run_id"], timeout=10)
        assert first_run["status"] == "completed", first_run
    finally:
        release.set()
        monkeypatch.setattr(service_module.RiskGuard, "record_round", original)
        handle.stop()


def test_rejudge_task_id_scope_and_unknown_task(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run_a = run_sample(client, "design", "1.0.0", goal="范围A", marker="SCOPE-A")
        run_b = run_sample(client, "travel", "1.0.0", goal="范围B", marker="SCOPE-B")
        queue = client.v1_rejudge_queue()["queue"]
        assert len(queue) == 2
        item_a = next(item for item in queue if item["task_id"] == run_a["task_id"])
        item_b = next(item for item in queue if item["task_id"] == run_b["task_id"])
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/rejudge/run",
            {"task_id": "task-does-not-exist"},
            credential=handle.credential(),
        )
        assert status == 404 and answer["error"] == "task_not_found"
        result = client.v1_rejudge_run({"task_id": run_a["task_id"]})
        assert result["processed"] == 1, result
        assert [entry["lead_code"] for entry in result["results"]] == [item_a["lead_code"]]
        assert result["remaining"] == 1
        assert scalar(
            handle,
            "SELECT disposition FROM judgments WHERE judgment_id = ?",
            (item_b["judgment_id"],),
        ) == "needs_rejudge"
        assert scalar(
            handle,
            "SELECT disposition FROM judgments WHERE judgment_id = ?",
            (item_a["judgment_id"],),
        ) == "pending_review"
    finally:
        handle.stop()


def test_review_legacy_omission_cannot_approve_new_revision(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        first = start_run(client, "design", "1.0.0", marker="REV-ONE")
        run_a = wait_run(client, first["run_id"])
        task_id = run_a["task_id"]
        pending = pending_leads(client, task_id=task_id)
        target = next(lead for lead in pending if "REV-ONE" in lead["text"])
        assert target["content_revision"] == "rev-1"
        second = start_run(
            client, "design", "1.0.0", marker="REV-TWO", task_id=task_id
        )
        run_b = wait_run(client, second["run_id"])
        assert run_b["status"] == "completed"
        refreshed = next(
            lead
            for lead in client.v1_leads(task_id=task_id)["leads"]
            if lead["lead_code"] == target["lead_code"]
        )
        assert refreshed["content_revision"] == "rev-2", refreshed
        for payload in (
            {"actor": "human", "decision": "pass", "task_id": task_id, "content_revision": "rev-1"},
            {"actor": "human", "decision": "pass", "task_id": task_id},
        ):
            status, answer = raw(
                handle.port,
                "POST",
                "/api/v1/leads/%s/review" % target["lead_code"],
                payload,
                credential=handle.credential(),
            )
            assert 400 <= status < 500, (payload, status, answer)
        assert scalar(
            handle, "SELECT COUNT(*) FROM decisions WHERE lead_id = ?", (target["lead_id"],)
        ) == 0
        # The caller that supplies the seen task and current revision succeeds.
        passed = client.v1_review(
            target["lead_code"],
            {
                "actor": "human",
                "decision": "pass",
                "task_id": task_id,
                "content_revision": "rev-2",
            },
        )
        assert passed["decision"]["content_revision"] == "rev-2"
    finally:
        handle.stop()


def test_review_foreign_batch_rejected_and_own_batch_accepted(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run_a = run_sample(client, "design", "1.0.0", marker="BATCH-A", goal="批A")
        run_c = run_sample(client, "design", "1.0.0", marker="BATCH-C", goal="批C")
        lead_a = next(
            lead
            for lead in client.v1_leads(task_id=run_a["task_id"])["leads"]
            if lead["state"] == "pending_review"
        )
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/leads/%s/review" % lead_a["lead_code"],
            {
                "actor": "human",
                "decision": "pass",
                "task_id": run_a["task_id"],
                "content_revision": lead_a["content_revision"],
                "batch_id": run_c["batch_id"],
            },
            credential=handle.credential(),
        )
        assert 400 <= status < 500, (status, answer)
        assert scalar(
            handle, "SELECT COUNT(*) FROM decisions WHERE lead_id = ?", (lead_a["lead_id"],)
        ) == 0
        own = client.v1_review(
            lead_a["lead_code"],
            {
                "actor": "human",
                "decision": "pass",
                "task_id": run_a["task_id"],
                "content_revision": lead_a["content_revision"],
                "batch_id": run_a["batch_id"],
            },
        )
        assert own["decision"]["decision"] == "pass"
        stored = rows(
            handle,
            "SELECT batch_id FROM decisions WHERE lead_id = ?",
            (lead_a["lead_id"],),
        )[0]
        assert stored["batch_id"] == run_a["batch_id"]
    finally:
        handle.stop()


def test_numeric_feedback_targets_delivery_id_and_action_ids_are_explicit(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        for lead in pending:
            client.v1_review(
                lead["lead_code"],
                {
                    "actor": "human",
                    "decision": "pass",
                    "task_id": lead["task_id"],
                    "content_revision": lead["content_revision"],
                },
            )
        approved = client.v1_leads(state="approved")["leads"]
        first, second = approved[0], approved[1]
        auth_one = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": first["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": first["content_revision"],
                "execute": False,
            }
        )
        auth_two = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": second["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": second["content_revision"],
                "execute": False,
            }
        )
        # Execute task 2 first (delivery_id 1), then task 1 (delivery_id 2).
        client.v1_execute_delivery(
            auth_two["task_ref"],
            {"actor": "human", "confirm": True, "target": "simulated_local"},
        )
        client.v1_execute_delivery(
            auth_one["task_ref"],
            {"actor": "human", "confirm": True, "target": "simulated_local"},
        )
        delivery_rows = rows(
            handle,
            "SELECT delivery_id, delivery_ref, lead_id FROM deliveries ORDER BY delivery_id",
        )
        assert [row["delivery_id"] for row in delivery_rows] == [1, 2]
        assert delivery_rows[0]["lead_id"] == second["lead_id"]
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/1/feedback",
            {"actor": "human", "reply": "D"},
            credential=handle.credential(),
        )
        assert status == 200, (status, answer)
        events = rows(handle, "SELECT delivery_ref FROM feedback_events")
        assert len(events) == 1
        expected_ref = delivery_rows[0]["delivery_ref"] or "delivery-1"
        assert events[0]["delivery_ref"] == expected_ref, (events, delivery_rows)
        # Feedback accepts delivery identifiers only; task prefixes stay for
        # execute/cancel, and bare digits are never parsed as a task ref there.
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/%s/feedback" % auth_one["task_ref"],
            {"actor": "human", "reply": "C"},
            credential=handle.credential(),
        )
        assert status == 400 and answer["error"] == "invalid_delivery_id"
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/1/execute",
            {"actor": "human", "confirm": True},
            credential=handle.credential(),
        )
        assert status == 400 and answer["error"] == "invalid_delivery_id"
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/1/cancel",
            {"actor": "human"},
            credential=handle.credential(),
        )
        assert status == 400 and answer["error"] == "invalid_delivery_id"
    finally:
        handle.stop()


def test_execute_and_cancel_accept_explicit_auth_or_task_identifiers(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        for lead in pending:
            client.v1_review(
                lead["lead_code"],
                {
                    "actor": "human",
                    "decision": "pass",
                    "task_id": lead["task_id"],
                    "content_revision": lead["content_revision"],
                },
            )
        approved = client.v1_leads(state="approved")["leads"]
        auth_one = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": approved[0]["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": approved[0]["content_revision"],
                "execute": False,
            }
        )
        auth_two = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": approved[1]["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": approved[1]["content_revision"],
                "execute": False,
            }
        )
        delivered = client.v1_execute_delivery(
            auth_one["authorization_id"],
            {"actor": "human", "confirm": True, "target": "simulated_local"},
        )
        assert delivered["status"] == "delivered"
        cancelled = client.v1_cancel_delivery(
            auth_two["authorization_id"], {"actor": "human"}
        )
        assert cancelled["cancelled"] is True
        task_two = rows(
            handle,
            "SELECT status FROM delivery_tasks WHERE authorization_id = ?",
            (auth_two["authorization_id"],),
        )[0]
        assert task_two["status"] == "revoked"
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 1
    finally:
        handle.stop()


def test_declared_delivery_claims_prevalidate_and_server_damage_refuses(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        for lead in pending:
            client.v1_review(
                lead["lead_code"],
                {
                    "actor": "human",
                    "decision": "pass",
                    "task_id": lead["task_id"],
                    "content_revision": lead["content_revision"],
                },
            )
        approved = client.v1_leads(state="approved")["leads"]
        delivered_lead, pending_lead = approved[0], approved[1]
        delivered = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": delivered_lead["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": delivered_lead["content_revision"],
            }
        )
        pending_auth = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": pending_lead["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": pending_lead["content_revision"],
                "execute": False,
            }
        )
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/%s/feedback" % delivered["delivery_ref"],
            {"actor": "human", "reply": "C", "target": "simulated_local", "content_revision": "rev-999"},
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "content_revision_stale"
        assert scalar(handle, "SELECT COUNT(*) FROM feedback_events") == 0
        # Wrong target on a pending task: accepted target id must match, and
        # wrong hash/revision must leave status/attempts/authorization untouched.
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/%s/cancel" % pending_auth["task_ref"],
            {
                "actor": "human",
                "target": "simulated_local",
                "content_revision": "rev-999",
                "payload_hash": "0" * 64,
            },
            credential=handle.credential(),
        )
        assert 400 <= status < 500, (status, answer)
        assert rows(
            handle,
            "SELECT status, attempts FROM delivery_tasks WHERE authorization_id = ?",
            (pending_auth["authorization_id"],),
        )[0] == {"status": "pending", "attempts": 0}
        assert scalar(
            handle,
            "SELECT revoked_at IS NULL FROM authorizations WHERE authorization_id = ?",
            (pending_auth["authorization_id"],),
        ) == 1
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/%s/execute" % pending_auth["task_ref"],
            {"actor": "human", "confirm": True, "payload_hash": "f" * 64},
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "payload_hash_changed"
        assert rows(
            handle,
            "SELECT status, attempts FROM delivery_tasks WHERE authorization_id = ?",
            (pending_auth["authorization_id"],),
        )[0] == {"status": "pending", "attempts": 0}
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 1

        # Server-confirmed material damage may block the task, but the response
        # must not also claim success via ok=true.
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "UPDATE contents SET text = text || ' (tampered after authorization)' "
                "WHERE content_id = (SELECT content_id FROM delivery_tasks WHERE authorization_id = ?)",
                (pending_auth["authorization_id"],),
            )
            connection.commit()
        finally:
            connection.close()
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/%s/execute" % pending_auth["task_ref"],
            {"actor": "human", "confirm": True},
            credential=handle.credential(),
        )
        assert status == 409, (status, answer)
        assert answer.get("ok") is not True and answer["error"] == "delivery_blocked"
        task_after = rows(
            handle,
            "SELECT status, attempts FROM delivery_tasks WHERE authorization_id = ?",
            (pending_auth["authorization_id"],),
        )[0]
        assert task_after["status"] == "blocked" and task_after["attempts"] == 1
        assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 1
    finally:
        handle.stop()


def test_risk_guard_read_is_side_effect_free_and_abnormal_resume_is_409(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        client = handle.client()
        guard = gates.RiskGuard(handle.context)
        guard.configure(daily_limit=5, cooldown_s=0)
        guard.record_round(datetime.now().astimezone())
        risk_file = handle.context.base_dir / "run" / "risk.json"
        before = risk_file.read_bytes()
        before_mtime = risk_file.stat().st_mtime_ns
        time.sleep(0.02)
        readiness = client.v1_readiness()
        assert readiness["risk"]["status"] == "closed"
        assert risk_file.read_bytes() == before
        assert risk_file.stat().st_mtime_ns == before_mtime
        # A syntactically valid file with a wrong field type is abnormal; both
        # corrupt JSON and wrong-typed fields stay byte-for-byte unchanged when
        # manual resume is refused.
        for abnormal in (
            b'{"cooldown_s": 0, "daily_limit": 5, "risk_hits": 1, "wall": "yes"}',
            b"{corrupt-risk-state",
        ):
            risk_file.write_bytes(abnormal)
            status, answer = raw(
                handle.port,
                "POST",
                "/api/v1/risk/resume",
                {"actor": "human"},
                credential=handle.credential(),
            )
            assert status == 409 and answer["error"] == "risk_state_abnormal", (status, answer)
            assert risk_file.read_bytes() == abnormal
            status, answer = raw(
                handle.port,
                "POST",
                "/api/v1/runs",
                {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"},
                credential=handle.credential(),
            )
            assert status == 409 and answer["error"] == "risk_blocked"
    finally:
        handle.stop()


def test_noise_custom_rejects_are_not_suggestions_and_product_codes_work(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        for index, (code, text) in enumerate(
            (("human_reject", "过期"), ("custom", "竞争太激烈"))
        ):
            lead = pending[index]
            client.v1_review(
                lead["lead_code"],
                {
                    "actor": "human",
                    "decision": "reject",
                    "task_id": lead["task_id"],
                    "content_revision": lead["content_revision"],
                    "reason_code": code,
                    "reason_text": text,
                },
            )
        doc = client.v1_pack_preferences("design", version="1.0.0")
        assert doc["suggestions"] == [], doc["suggestions"]
    finally:
        handle.stop()


def test_reconfirm_updates_single_hint_and_cap_reports_actual_ids(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run_one = run_sample(client, "design", "1.0.0", goal="复现批一", marker="SUG-R1")
        lead_pair = pending_leads(client, task_id=run_one["task_id"])
        for lead in lead_pair:
            client.v1_review(
                lead["lead_code"],
                {
                    "actor": "human",
                    "decision": "reject",
                    "task_id": lead["task_id"],
                    "content_revision": lead["content_revision"],
                    "reason_code": "advertising",
                    "reason_text": "同行广告",
                },
            )
        suggestion = client.v1_pack_preferences("design", version="1.0.0")["suggestions"][0]
        first = client.v1_confirm_suggestions(
            "design",
            {
                "actor": "human",
                "confirm": True,
                "selected_suggestions": [suggestion["suggestion_id"]],
            },
            version="1.0.0",
        )
        assert first["applied"] is True and len(first["overrides"]["feedback_hints"]) == 1
        assert first["applied_suggestions"] == [suggestion["suggestion_id"]]
        assert first["unapplied_suggestions"] == []
        run_two = run_sample(client, "design", "1.0.0", goal="复现批二", marker="SUG-R2")
        for lead in pending_leads(client, task_id=run_two["task_id"]):
            client.v1_review(
                lead["lead_code"],
                {
                    "actor": "human",
                    "decision": "reject",
                    "task_id": lead["task_id"],
                    "content_revision": lead["content_revision"],
                    "reason_code": "advertising",
                    "reason_text": "同行广告",
                },
            )
        again = client.v1_confirm_suggestions(
            "design",
            {
                "actor": "human",
                "confirm": True,
                "selected_suggestions": [suggestion["suggestion_id"]],
            },
            version="1.0.0",
        )
        hints = again["overrides"]["feedback_hints"]
        assert len(hints) == 1, hints
        assert "出现 4 次" in hints[0], hints
    finally:
        handle.stop()


def test_hint_cap_reports_applied_and_unapplied_suggestion_ids(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        for index in range(6):
            run = run_sample(
                client, "design", "1.0.0", goal="上限批%d" % index, marker="CAP-%d" % index
            )
            for lead in pending_leads(client, task_id=run["task_id"]):
                client.v1_review(
                    lead["lead_code"],
                    {
                        "actor": "human",
                        "decision": "reject",
                        "task_id": lead["task_id"],
                        "content_revision": lead["content_revision"],
                        "reason_code": "other",
                        "reason_text": "品类限制%02d" % index,
                    },
                )
        suggestions = client.v1_pack_preferences("design", version="1.0.0")["suggestions"]
        assert len(suggestions) == 6
        saved = client.v1_save_pack_preferences(
            "design",
            {
                "actor": "human",
                "confirm": True,
                "preferences": {
                    "work_mode": "remote_only",
                    "contract_entity": "individual_only",
                    "excluded_subtypes": ["限制品类"],
                    "min_budget_note": "预算低于3000元",
                    "extra_exclusions": ["硬性资质"],
                },
            },
            version="1.0.0",
        )
        assert len(saved["overrides"]["feedback_hints"]) == 5
        store = service_module.Store.open(handle.context)
        try:
            from deepsale.feedback_profile import apply_feedback_calibration

            seeded = apply_feedback_calibration(
                store,
                "design",
                actor="human",
                confirm=True,
                feedback_hints=["已有提示1", "已有提示2"],
            )
            assert seeded["applied"] is True
        finally:
            store.close()
        profile_doc = client.v1_pack_preferences("design", version="1.0.0")
        assert len(profile_doc["overrides"]["feedback_hints"]) == 7
        selected_ids = [
            item["suggestion_id"] for item in profile_doc["suggestions"] if item.get("suggestion_id")
        ][:6]
        assert len(selected_ids) == 6
        result = client.v1_confirm_suggestions(
            "design",
            {"actor": "human", "confirm": True, "selected_suggestions": selected_ids},
            version="1.0.0",
        )
        assert len(result["overrides"]["feedback_hints"]) == 8
        assert len(result["applied_suggestions"]) == 1, result
        assert len(result["unapplied_suggestions"]) == 5, result
        assert set(result["applied_suggestions"]) | set(result["unapplied_suggestions"]) == set(selected_ids)
        # Baseline compiled hints stay pinned at the head; only one new
        # suggestion fits behind them and the two existing hints.
        assert all(
            hint.startswith("客户私有偏好（显式命中才排除）：")
            for hint in result["overrides"]["feedback_hints"][:5]
        )
    finally:
        handle.stop()


def test_offline_explicit_preference_prompt_and_decision_contrast(tmp_path) -> None:
    """Paired synthetic contrast using the real prompt and decision entry.

    Boundary: this is an offline, controlled synthetic judge material probe; it
    does not call a real model and does not claim production model accuracy.
    """
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        saved = client.v1_save_pack_preferences(
            "design",
            {
                "actor": "human",
                "confirm": True,
                "preferences": {
                    "work_mode": "remote_only",
                    "contract_entity": "individual_only",
                    "excluded_subtypes": [],
                    "min_budget_note": "",
                    "extra_exclusions": [],
                },
            },
            version="1.0.0",
        )
        assert saved["applied"] is True
        pack = PackRegistry(
            handle.context, builtin_packs_dir=service_module.REPO_PACKS_DIR
        ).load("design", "1.0.0")
        assert pack.feedback_exclude == ()
        assert any("仅接远程" in hint for hint in pack.feedback_hints)
        assert any("仅个人接单" in hint for hint in pack.feedback_hints)
        task = {
            "task_id": "task-contrast",
            "workspace_id": handle.context.workspace,
            "client_id": handle.context.client,
            "goal": "离线显式偏好对照",
            "platforms": ["xiaohongshu"],
            "pack": {"name": "design", "version": "1.0.0"},
            "time_window_days": 7,
        }
        spec = extract_task_spec(task, pack, clock=datetime.now().astimezone())

        def signal(stable_id: str, text: str) -> LeadSignal:
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            return LeadSignal(
                locator=SourceLocator("xiaohongshu", "post", stable_id),
                canonical_url="https://example.invalid/sample_feed/post/%s" % stable_id,
                text=text,
                author_id="sample_author",
                author_display="SAMPLE AUTHOR",
                published_at=now,
                observed_at=now,
                city="杭州",
                parent_stable_source_id=None,
                extended={},
                driver_id="sim-sample",
                observation_id="obs-" + stable_id,
            )

        explicit_text = "品牌升级求远程设计团队，预算充足，必须公对公结算，必须驻场"
        unspecified_text = "品牌升级求远程设计团队，预算充足，带案例报价"
        explicit_signal = signal("CONTRAST-EXPLICIT", explicit_text)
        unspecified_signal = signal("CONTRAST-UNSPECIFIED", unspecified_text)
        # Real prompt entry: both hints and the EXPLICIT-ONLY guard are present.
        for item in (explicit_signal, unspecified_signal):
            messages = build_judge_messages(spec, item)
            system_prompt = messages[0]["content"]
            assert "仅接远程" in system_prompt and "仅个人接单" in system_prompt
            assert "EXPLICIT-ONLY" in system_prompt
            assert "绝不拒单" in system_prompt
            # No keyword hard-kill: the deterministic prefilter does not reject
            # either text merely because the preference words appear.
            assert prefilter_list_item(spec, item) is None

        def material(quote: str, *, worth_following: bool, missing: list[str], reason: str) -> dict:
            return {
                "task_match": True,
                "classification": "buyer_active",
                "side": "client",
                "window": "open",
                "worth_following": worth_following,
                "confidence": 0.9,
                "evidence_quote": quote,
                "reason": reason,
                "missing_fields": missing,
            }

        # Controlled synthetic model material contrasts explicit conflict vs
        # unspecified. The real decision entry consumes it; no external call.
        explicit_packet = build_evidence_packet(
            explicit_signal,
            material(
                "必须公对公结算，必须驻场",
                worth_following=False,
                missing=[],
                reason="作者明确写出公对公与驻场要求，命中客户仅个人/远程显式底线。",
            ),
        )
        unspecified_packet = build_evidence_packet(
            unspecified_signal,
            material(
                "品牌升级求远程设计团队",
                worth_following=True,
                missing=["工作方式/是否远程未知", "是否要求公对公未知"],
                reason="作者未提及签约主体或驻场要求，仅保留人工复核缺失项。",
            ),
        )
        explicit_decision = decide_disposition(explicit_signal, spec, explicit_packet, "valid")
        unspecified_decision = decide_disposition(
            unspecified_signal, spec, unspecified_packet, "valid"
        )
        assert explicit_decision[0] == "rejected" and explicit_decision[1] == "not_worth_following"
        assert unspecified_decision == ("pending_review", None, None)
        assert "工作方式/是否远程未知" in unspecified_packet["missing_fields"]
        assert "是否要求公对公未知" in unspecified_packet["missing_fields"]
        assert handle.client().v1_readiness()["judge"]["boundary"]
    finally:
        handle.stop()


def test_export_scope_declares_workspace_wide_approved_set(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        design = run_sample(client, "design", "1.0.0", marker="SCOPE-EXP-D")
        travel = run_sample(client, "travel", "1.0.0", marker="SCOPE-EXP-T")
        for run in (design, travel):
            lead = pending_leads(client, task_id=run["task_id"])[0]
            client.v1_review(
                lead["lead_code"],
                {
                    "actor": "human",
                    "decision": "pass",
                    "task_id": lead["task_id"],
                    "content_revision": lead["content_revision"],
                },
            )
        exported = client.v1_export({"format": "both", "basename": "scope-all-approved"})
        assert exported["scope"] == "workspace_all_approved"
        assert "不受" in exported["scope_notice"] and "已通过" in exported["scope_notice"]
        csv_text = Path(exported["exports"][0]["path"]).read_text(encoding="utf-8")
        for lead in client.v1_leads(state="approved")["leads"]:
            assert lead["lead_code"] in csv_text
        assert len([lead for lead in client.v1_leads(state="approved")["leads"]]) == 2
    finally:
        handle.stop()
