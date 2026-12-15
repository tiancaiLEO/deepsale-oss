"""Phase 2A variant regressions: revision origin, live rank, blank task ids,
cross-pack rejudge material, strict task refs, risk day validation and export scope.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from p2a_harness import (  # noqa: E402
    pending_leads,
    raw,
    rows,
    run_sample,
    scalar,
    settings,
    start_run,
    start_single,
    wait_run,
)


def _review(client, lead, decision, **extra):
    payload = {
        "actor": "human",
        "decision": decision,
        "task_id": lead["task_id"],
        "content_revision": lead["content_revision"],
    }
    payload.update(extra)
    return client.v1_review(lead["lead_code"], payload)


def _baseline_preferences(client):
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
    assert saved["applied"] is True and len(saved["overrides"]["feedback_hints"]) == 5
    return saved


def _reject_label(client, label: str, count: int, *, marker_prefix: str) -> None:
    remaining = count
    index = 0
    while remaining > 0:
        run = run_sample(
            client,
            "design",
            "1.0.0",
            goal="变体-%s-%d" % (label, index),
            marker="%s-%d" % (marker_prefix, index),
            task_id="task-var-%s-%d" % (marker_prefix, index),
        )
        leads = pending_leads(client, task_id=run["task_id"])
        for lead_index, lead in enumerate(leads):
            if remaining > 0:
                _review(
                    client,
                    lead,
                    "reject",
                    reason_code="other",
                    reason_text=label,
                )
                remaining -= 1
            else:
                _review(
                    client,
                    lead,
                    "reject",
                    reason_code="human_reject",
                    reason_text="过期",
                )
        index += 1


def test_p1_revision_origin_batch_bound_at_review_and_reused(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        task_id = "task-rev-origin"
        first = start_run(
            client,
            "design",
            "1.0.0",
            task_id=task_id,
            marker="ORIGIN-OLD",
            goal="改版来源",
        )
        old_run = wait_run(client, first["run_id"])
        old_batch = old_run["batch_id"]
        second = start_run(
            client,
            "design",
            "1.0.0",
            task_id=task_id,
            marker="ORIGIN-NEW",
            goal="改版来源",
        )
        new_run = wait_run(client, second["run_id"])
        new_batch = new_run["batch_id"]
        assert new_batch != old_batch
        pending = pending_leads(client, task_id=task_id)
        target = next(lead for lead in pending if "ORIGIN-NEW" in lead["text"])
        assert target["content_revision"] == "rev-2", target
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/leads/%s/review" % target["lead_code"],
            {
                "actor": "human",
                "scope": "review_only",
                "decision": "pass",
                "task_id": task_id,
                "content_revision": "rev-2",
                "batch_id": old_batch,
            },
            credential=handle.credential(),
        )
        assert status == 409, (status, answer)
        reviewed = client.v1_review(
            target["lead_code"],
            {
                "actor": "human",
                "scope": "review_only",
                "decision": "pass",
                "task_id": task_id,
                "content_revision": "rev-2",
            },
        )
        assert reviewed["decision"]["decision"] == "pass"
        content_id = int(reviewed["decision"]["content_id"])
        stored = rows(
            handle,
            "SELECT batch_id FROM decisions WHERE lead_id = ? AND content_id = ?",
            (target["lead_id"], content_id),
        )[0]
        assert stored["batch_id"] == new_batch, (stored, new_batch, old_batch)
        previews = client.v1_deliveries()["items"]
        item = next(entry for entry in previews if entry["lead_code"] == target["lead_code"])
        assert item["preview"]["batch_id"] == new_batch, item["preview"]
        delivered = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": target["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": "rev-2",
            }
        )
        assert delivered["delivery"]["batch_id"] == new_batch, delivered
        assert delivered["preview"]["batch_id"] == new_batch, delivered["preview"]
        joined = sqlite3.connect(str(handle.context.db_path))
        try:
            count = joined.execute(
                "SELECT COUNT(*) FROM deliveries d JOIN observations o "
                "ON o.batch_id = d.batch_id AND o.content_id = d.content_id "
                "WHERE d.lead_id = ?",
                (target["lead_id"],),
            ).fetchone()[0]
        finally:
            joined.close()
        assert count >= 1, count
        exported = client.v1_export({"format": "csv", "basename": "origin-batch"})
        csv_text = Path(exported["exports"][0]["path"]).read_text(encoding="utf-8")
        assert new_batch in csv_text, csv_text
        assert old_batch not in csv_text, csv_text
    finally:
        handle.stop()


def test_p1_live_rank_refreshes_confirmed_and_caps_without_auto_adding(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        _baseline_preferences(client)
        _reject_label(client, "只限省内驻场", 2, marker_prefix="VAR-A")
        doc = client.v1_pack_preferences("design", version="1.0.0")
        a_suggestion = next(item for item in doc["suggestions"] if item["label"] == "只限省内驻场")
        assert a_suggestion["count"] == 2
        first = client.v1_confirm_suggestions(
            "design",
            {
                "actor": "human",
                "confirm": True,
                "selected_suggestions": [a_suggestion["suggestion_id"]],
            },
            version="1.0.0",
        )
        assert len(first["overrides"]["feedback_hints"]) == 6
        # The confirmed suggestion's underlying rejection count rises 2 -> 6.
        _reject_label(client, "只限省内驻场", 4, marker_prefix="VAR-A2")
        # Three candidate labels with count 3 and one unselected label with count 4.
        for code, label, count in (
            ("VAR-B", "必须提供本地案例", 3),
            ("VAR-C", "只接个人工作室", 3),
            ("VAR-D", "需要现场提案", 3),
            ("VAR-E", "只做公益项目", 4),
        ):
            _reject_label(client, label, count, marker_prefix=code)
        doc = client.v1_pack_preferences("design", version="1.0.0")
        by_label = {item["label"]: item for item in doc["suggestions"]}
        assert "只限省内驻场" not in by_label, by_label
        assert "只做公益项目" in by_label and by_label["只做公益项目"]["count"] == 4
        selected = [
            by_label["必须提供本地案例"]["suggestion_id"],
            by_label["只接个人工作室"]["suggestion_id"],
            by_label["需要现场提案"]["suggestion_id"],
        ]
        result = client.v1_confirm_suggestions(
            "design",
            {
                "actor": "human",
                "confirm": True,
                "selected_suggestions": selected,
            },
            version="1.0.0",
        )
        hints = result["overrides"]["feedback_hints"]
        assert len(hints) == 8, hints
        assert all(
            hint.startswith("客户私有偏好（显式命中才排除）：") for hint in hints[:5]
        )
        assert "只限省内驻场" in hints[5] and "出现 6 次" in hints[5], hints
        assert sum("（出现 3 次）" in hint for hint in hints[6:]) == 2, hints
        assert all("只做公益项目" not in hint for hint in hints), hints
        assert len(result["applied_suggestions"]) == 2, result
        assert len(result["unapplied_suggestions"]) == 1, result
        after = client.v1_pack_preferences("design", version="1.0.0")
        after_labels = {item["label"] for item in after["suggestions"]}
        assert "只限省内驻场" not in after_labels, after_labels
        assert "只做公益项目" in after_labels, after_labels
        assert len(after_labels) == 2, after_labels
    finally:
        handle.stop()


def test_p1_blank_or_null_task_id_rejected_without_rewrites(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run_sample(client, "design", "1.0.0", marker="BLANK-A", goal="空白A")
        run_sample(client, "travel", "1.0.0", marker="BLANK-B", goal="空白B")
        queue_before = client.v1_rejudge_queue()
        assert queue_before["count"] == 2
        pending_before = scalar(
            handle,
            "SELECT COUNT(*) FROM judgments WHERE disposition = 'pending_review'",
        )
        for payload in ({"task_id": "   "}, {"task_id": None}, {"task_id": ""}):
            status, answer = raw(
                handle.port,
                "POST",
                "/api/v1/rejudge/run",
                payload,
                credential=handle.credential(),
            )
            assert status == 400, (payload, status, answer)
            assert answer["error"] == "invalid_task_id", (payload, answer)
            assert client.v1_rejudge_queue()["count"] == 2
            assert (
                scalar(
                    handle,
                    "SELECT COUNT(*) FROM judgments WHERE disposition = 'pending_review'",
                )
                == pending_before
            )
        full = client.v1_rejudge_run({})
        assert full["processed"] == 2 and full["remaining"] == 0
    finally:
        handle.stop()


def test_p2_two_packs_same_task_rejudge_uses_original_batch(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        task_id = "task-cross-pack"
        design_start = start_run(
            client, "design", "1.0.0", task_id=task_id, marker="PACK-DESIGN"
        )
        design_run = wait_run(client, design_start["run_id"])
        travel_start = start_run(
            client, "travel", "1.0.0", task_id=task_id, marker="PACK-TRAVEL"
        )
        travel_run = wait_run(client, travel_start["run_id"])
        assert design_run["status"] == "completed" and travel_run["status"] == "completed"
        queue = client.v1_rejudge_queue()
        assert queue["count"] == 2, queue
        assert {item["pack"]["name"] for item in queue["queue"]} == {"design", "travel"}
        result = client.v1_rejudge_run({"task_id": task_id})
        assert result["processed"] == 2, result
        assert [entry["status"] for entry in result["results"]] == ["rewritten", "rewritten"], result
        assert all(
            entry["disposition"] == "pending_review" for entry in result["results"]
        ), result
        assert result["remaining"] == 0
    finally:
        handle.stop()


def test_p2_malformed_task_ref_alias_rejected_before_claim(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        lead = pending_leads(client, task_id=run["task_id"])[0]
        _review(client, lead, "pass")
        approved = client.v1_leads(state="approved")["leads"][0]
        pending = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": approved["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": approved["content_revision"],
                "execute": False,
            }
        )
        task_ref = pending["task_ref"]
        numeric = int(task_ref.split("-", 1)[1])
        for malformed in (
            "task-0_%d" % numeric,
            "task-+%d" % numeric,
            "task-%d " % numeric,
            "task- %d" % numeric,
        ):
            status, answer = raw(
                handle.port,
                "POST",
                "/api/v1/deliveries/%s/execute" % malformed.replace(" ", "%20"),
                {"actor": "human", "confirm": True},
                credential=handle.credential(),
            )
            assert 400 <= status < 500, (malformed, status, answer)
            assert scalar(handle, "SELECT COUNT(*) FROM deliveries") == 0
            task_row = rows(
                handle,
                "SELECT status, attempts FROM delivery_tasks WHERE authorization_id = ?",
                (pending["authorization_id"],),
            )[0]
            assert task_row == {"status": "pending", "attempts": 0}, task_row
        delivered = client.v1_execute_delivery(task_ref, {"actor": "human", "confirm": True})
        assert delivered["status"] == "delivered"
    finally:
        handle.stop()


def test_p2_risk_invalid_day_is_abnormal_and_resume_refused(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        risk_file = handle.context.base_dir / "run" / "risk.json"
        risk_file.parent.mkdir(parents=True, exist_ok=True)
        abnormal = (
            b'{"wall": true, "day": "not-a-day", "rounds_today": 1, "daily_limit": 1}'
        )
        risk_file.write_bytes(abnormal)
        readiness = client.v1_readiness()
        risk = readiness["risk"]
        assert risk["abnormal"] is True and risk["walled"] is True
        assert risk["can_start_round"] is False and risk["can_resume"] is False
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/risk/resume",
            {"actor": "human"},
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "risk_state_abnormal"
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


def test_p2_export_subset_reports_actual_filtered_scope(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        design = run_sample(client, "design", "1.0.0", marker="EXPORT-SUB-D")
        travel = run_sample(client, "travel", "1.0.0", marker="EXPORT-SUB-T")
        approved_codes = []
        for run in (design, travel):
            for lead in pending_leads(client, task_id=run["task_id"]):
                _review(client, lead, "pass")
                approved_codes.append(lead["lead_code"])
        assert len(client.v1_leads(state="approved")["leads"]) == 4
        exported = client.v1_export(
            {
                "format": "both",
                "basename": "subset-scope",
                "task_id": design["task_id"],
            }
        )
        assert [entry["rows"] for entry in exported["exports"]] == [2, 2], exported
        assert exported["scope"] != "workspace_all_approved", exported
        assert design["task_id"] in str(exported.get("scope_notice", "")), exported
        assert "不受" not in str(exported.get("scope_notice", "")), exported
        csv_text = Path(exported["exports"][0]["path"]).read_text(encoding="utf-8")
        design_codes = [code for code in approved_codes if code in csv_text]
        assert len(design_codes) == 2, csv_text
        all_codes = {lead["lead_code"] for lead in client.v1_leads()["leads"]}
        travel_codes = [
            lead["lead_code"]
            for lead in client.v1_leads(task_id=travel["task_id"])["leads"]
            if lead["lead_code"] in csv_text
        ]
        assert travel_codes == [], (all_codes, travel_codes)
    finally:
        handle.stop()
