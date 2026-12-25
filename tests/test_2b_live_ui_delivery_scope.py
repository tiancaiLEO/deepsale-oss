"""2B live-UI backend contract: /deliveries display fields + read-only scope=ran.

The live 「线索处理」 UI never shows raw post text; rows use title/summary/pack
from /deliveries, and the focusbar 「只看跑过的批次」 uses scope=ran on every read
route. These tests are offline synthetic (no external services touched).
"""

from __future__ import annotations

import json
import sqlite3

from deepsale.service import _delivery_display, _delivery_summary_from_evidence
from p2a_harness import pending_leads, raw, run_sample, settings, start_single


def test_delivery_summary_uses_evidence_only_never_raw_text() -> None:
    assert _delivery_summary_from_evidence({"reason": " 理由 ", "evidence_quote": "引用"}, {}) == "理由"
    assert _delivery_summary_from_evidence({"evidence_quote": "证据引用"}, {}) == "证据引用"
    assert (
        _delivery_summary_from_evidence({"claims": [{"quote": "片段", "value": "值"}]}, {})
        == "片段"
    )
    assert _delivery_summary_from_evidence({"claims": [{"value": "值"}]}, {}) == "值"
    assert _delivery_summary_from_evidence({}, {"summary": "扩展摘要"}) == "扩展摘要"
    assert _delivery_summary_from_evidence({}, {"desc": "描述"}) == "描述"
    assert _delivery_summary_from_evidence({}, {"description": "说明"}) == "说明"
    # Raw post text is never a summary source, even when nested in extended.
    raw_text = "RAW-LONG-POST-TEXT-" * 30
    assert _delivery_summary_from_evidence({}, {"text": raw_text, "body": raw_text}) == ""
    assert _delivery_summary_from_evidence({}, {}) == ""

    judgment = {
        "evidence_json": json.dumps(
            {"reason": "买方明确求设计", "classification": "buyer_active", "claims": []},
            ensure_ascii=False,
        )
    }
    lead = {
        "text": raw_text,
        "extended": {"title": "真实标题", "summary": "扩展摘要"},
    }
    display = _delivery_display(judgment, lead)
    assert display["title"] == "真实标题"
    assert display["summary"] == "买方明确求设计"
    assert display["analysis"]["classification"] == "buyer_active"
    dumped = json.dumps(display, ensure_ascii=False)
    assert "RAW-LONG-POST-TEXT-" not in dumped
    assert raw_text not in dumped

    # No judgment: falls back to extended summary (still never text).
    fallback = _delivery_display(None, lead)
    assert fallback["summary"] == "扩展摘要"
    assert "RAW-LONG-POST-TEXT-" not in json.dumps(fallback, ensure_ascii=False)
    # Missing title stays empty; the client renders （无标题）.
    bare = _delivery_display(None, {"text": raw_text, "extended": {}})
    assert bare["title"] == ""
    assert bare["summary"] == ""


def test_deliveries_payload_includes_live_display_fields(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        assert pending
        lead = pending[0]
        code = lead["lead_code"]
        detail = [
            item
            for item in client.v1_leads(task_id=run["task_id"])["leads"]
            if item["lead_code"] == code
        ][0]
        client.v1_review(code, {"actor": "human", "decision": "pass"})
        document = client.v1_deliveries()
        assert document["scope"] == "all"
        items = [item for item in document["items"] if item["lead_code"] == code]
        assert len(items) == 1
        item = items[0]
        for key in (
            "title",
            "summary",
            "analysis",
            "extended",
            "claims",
            "created_at",
            "pack",
            "pack_name",
            "pack_version",
        ):
            assert key in item, key
        # Display fields mirror the lead/judgment evidence; summary is not raw text.
        assert item["title"] == detail["title"]
        assert item["summary"]
        assert item["summary"] == detail["analysis"]["reason"]
        assert item["summary"] != detail["text"]
        assert item["analysis"]["classification"] == detail["analysis"]["classification"]
        assert item["analysis"]["evidence_quote"] == detail["analysis"]["evidence_quote"]
        assert item["claims"]["claims"] == detail["claims"]["claims"]
        assert item["pack"] == {"name": "design", "version": "1.0.0"}
        assert item["pack_name"] == "design"
        assert item["pack_version"] == "1.0.0"
        assert item["created_at"]
        assert "RAW" not in item["summary"].upper()
    finally:
        handle.stop()


def test_scope_ran_filters_history_consistently_across_read_routes(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        credential = handle.credential()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        lead = pending[0]
        code = lead["lead_code"]
        detail = [
            item
            for item in client.v1_leads(task_id=run["task_id"])["leads"]
            if item["lead_code"] == code
        ][0]
        client.v1_review(code, {"actor": "human", "decision": "pass"})

        # While every lead's first batch is a real run batch, ran scope equals all history.
        status, all_status = raw(handle.port, "GET", "/api/v1/status", credential=credential)
        assert status == 200 and all_status["scope"] == "all"
        status, ran_status = raw(
            handle.port, "GET", "/api/v1/status?scope=ran", credential=credential
        )
        assert status == 200 and ran_status["scope"] == "ran"
        assert all_status["status"]["funnel"]["total_leads"] == 5
        assert ran_status["status"]["funnel"]["total_leads"] == 5
        # Front-end live-fallback contract: /runs batch ids + per-lead batch attribution
        # (first_batch_id/batches) let the client recompute the same ran subset natively.
        status, runs_doc = raw(handle.port, "GET", "/api/v1/runs", credential=credential)
        assert status == 200
        run_batches = {str(run.get("batch_id") or "") for run in runs_doc["runs"] if run.get("batch_id")}
        status, initial_leads = raw(
            handle.port, "GET", "/api/v1/leads?limit=50", credential=credential
        )
        assert status == 200
        for item in initial_leads["leads"]:
            assert "first_batch_id" in item and "batches" in item
            assert isinstance(item["batches"], list)
        derived_ran = [
            item["lead_code"]
            for item in initial_leads["leads"]
            if (item.get("first_batch_id") or (item["batches"][0] if item["batches"] else ""))
            in run_batches
        ]
        assert len(derived_ran) == 5
        # Delivery display enrichment fallback: /deliveries items carry lead_code that maps
        # back to approved leads with truth title/summary/pack (never raw text).
        status, approved_doc = raw(
            handle.port, "GET", "/api/v1/leads?state=approved&limit=500", credential=credential
        )
        assert status == 200
        assert code in [item["lead_code"] for item in approved_doc["leads"]]
        approved_item = [
            item for item in approved_doc["leads"] if item["lead_code"] == code
        ][0]
        assert "title" in approved_item and "analysis" in approved_item
        assert approved_item["pack"] == {"name": "design", "version": "1.0.0"}
        assert approved_item["pack_name"] == "design"
        status, all_deliveries = raw(
            handle.port, "GET", "/api/v1/deliveries", credential=credential
        )
        assert status == 200 and all_deliveries["scope"] == "all"
        status, ran_deliveries = raw(
            handle.port, "GET", "/api/v1/deliveries?scope=ran", credential=credential
        )
        assert status == 200 and ran_deliveries["scope"] == "ran"
        assert [item["lead_code"] for item in all_deliveries["items"]] == [code]
        assert [item["lead_code"] for item in ran_deliveries["items"]] == [code]
        assert ran_deliveries["items"][0]["summary"] == all_deliveries["items"][0]["summary"]

        # Move the approved lead to a historical batch not present in runs.
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "UPDATE leads SET first_batch_id = ? WHERE lead_id = ?",
                ("batch-legacy-history", int(detail["lead_id"])),
            )
            connection.commit()
        finally:
            connection.close()

        status, all_status = raw(handle.port, "GET", "/api/v1/status", credential=credential)
        status, ran_status = raw(
            handle.port, "GET", "/api/v1/status?scope=ran", credential=credential
        )
        assert all_status["status"]["funnel"]["total_leads"] == 5
        assert ran_status["status"]["funnel"]["total_leads"] == 4
        status, all_funnel = raw(
            handle.port, "GET", "/api/v1/funnel?scope=all", credential=credential
        )
        status, ran_funnel = raw(
            handle.port, "GET", "/api/v1/funnel?scope=ran", credential=credential
        )
        assert all_funnel["scope"] == "all" and all_funnel["funnel"]["total_leads"] == 5
        assert ran_funnel["scope"] == "ran" and ran_funnel["funnel"]["total_leads"] == 4
        status, all_leads = raw(
            handle.port, "GET", "/api/v1/leads?limit=50", credential=credential
        )
        status, ran_leads = raw(
            handle.port, "GET", "/api/v1/leads?limit=50&scope=ran", credential=credential
        )
        assert all_leads["scope"] == "all" and len(all_leads["leads"]) == 5
        assert ran_leads["scope"] == "ran" and len(ran_leads["leads"]) == 4
        assert code not in [item["lead_code"] for item in ran_leads["leads"]]
        assert code in [item["lead_code"] for item in all_leads["leads"]]
        # first_batch_id is the column used by native scope=ran, so a client deriving the
        # ran subset from /runs + first_batch_id matches the native result after the move.
        moved = [
            item for item in all_leads["leads"] if item["lead_code"] == code
        ][0]
        assert moved["first_batch_id"] == "batch-legacy-history"
        derived_after_move = [
            item["lead_code"]
            for item in all_leads["leads"]
            if (item.get("first_batch_id") or (item["batches"][0] if item["batches"] else ""))
            in run_batches
        ]
        assert len(derived_after_move) == 4
        assert code not in derived_after_move
        status, all_deliveries = raw(
            handle.port, "GET", "/api/v1/deliveries", credential=credential
        )
        status, ran_deliveries = raw(
            handle.port, "GET", "/api/v1/deliveries?scope=ran", credential=credential
        )
        assert status == 200 and all_deliveries["scope"] == "all"
        assert len(all_deliveries["items"]) == 1
        assert ran_deliveries["scope"] == "ran"
        assert ran_deliveries["items"] == []
        assert ran_deliveries["funnel"]["total_leads"] == 4

        # Unknown scope values are rejected explicitly (fail closed, no silent fallback).
        for path in (
            "/api/v1/status?scope=bogus",
            "/api/v1/funnel?scope=bogus",
            "/api/v1/leads?scope=bogus",
            "/api/v1/deliveries?scope=bogus",
        ):
            status, answer = raw(handle.port, "GET", path, credential=credential)
            assert status == 400, path
            assert answer["error"] == "invalid_scope", path
    finally:
        handle.stop()
