"""Phase 2A: human review, rejudge, simulated delivery, feedback and exports."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from p2a_harness import (
    pending_leads,
    raw,
    rows,
    run_sample,
    scalar,
    settings,
    start_single,
)


@pytest.fixture
def service(tmp_path):
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        yield handle
    finally:
        handle.stop()


def _timeout_reply(item):
    return {
        item["object_key"]: {
            "transport": {"outcome": "timeout", "attempts": 3, "error_code": "JUDGE_TIMEOUT"},
            "material": None,
        }
    }


def test_review_evidence_quick_and_custom_reasons_and_review_only(service) -> None:
    client = service.client()
    run = run_sample(client, "design", "1.0.0")
    pending = pending_leads(client, task_id=run["task_id"])
    assert len(pending) == 2
    for lead in pending:
        assert lead["claims"]["claims"]
        assert isinstance(lead["claims"]["unknowns"], list)
        assert lead["source_url"]
        assert any(claim["quote"] in lead["text"] for claim in lead["claims"]["claims"])

    quick_target, pass_target = pending[0], pending[1]
    quick = client.v1_review(
        quick_target["lead_code"],
        {
            "actor": "human",
            "decision": "reject",
            "reason_code": "advertising",
            "reason_text": "同行广告",
        },
    )
    assert quick["decision"]["decision"] == "reject"
    assert quick["lead"]["state"] == "rejected_human"
    stored = rows(
        service,
        "SELECT decision, actor, reason_code, reason_text FROM decisions WHERE lead_id = ?",
        (quick_target["lead_id"],),
    )[0]
    assert stored == {
        "decision": "reject",
        "actor": "human",
        "reason_code": "advertising",
        "reason_text": "同行广告",
    }

    passed = client.v1_review(pass_target["lead_code"], {"actor": "human", "decision": "pass"})
    assert passed["decision"]["scope"] == "review_only"
    assert passed["decision"]["authorization_id"] is None
    funnel = passed["funnel"]
    assert funnel["approved"] == 1 and funnel["pending_push"] == 1
    assert funnel["pending_delivery_tasks"] == 0 and funnel["delivered_cards"] == 0
    assert scalar(service, "SELECT COUNT(*) FROM delivery_tasks") == 0
    assert scalar(service, "SELECT COUNT(*) FROM authorizations") == 0
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0
    deliveries = client.v1_deliveries()
    item = next(entry for entry in deliveries["items"] if entry["lead_code"] == pass_target["lead_code"])
    assert item["status"] == "awaiting_authorize"
    assert item["review_only"] is True
    assert item["delivery_ref"] is None and item["authorization_id"] is None
    assert item["simulated"] is True and item["real_outbound"] is False
    assert deliveries["simulated_only"] is True
    assert [entry["id"] for entry in deliveries["targets"]] == ["simulated_local"]

    # Custom reject reason on a second lead is stored via reason_code/reason_text.
    other = client.v1_start_run({"pack": {"name": "travel", "version": "1.0.0"}, "source": "sample"})
    travel_run = None
    from p2a_harness import wait_run

    travel_run = wait_run(client, other["run_id"])
    travel_pending = pending_leads(client, task_id=travel_run["task_id"])
    custom = client.v1_review(
        travel_pending[0]["lead_code"],
        {
            "actor": "human",
            "decision": "reject",
            "task_id": travel_pending[0]["task_id"],
            "content_revision": travel_pending[0]["content_revision"],
            "reason_code": "human_reject",
            "reason_text": "客户自定义拒因：需要本地驻场发票",
        },
    )
    assert custom["lead"]["decision"]["reason_code"] == "human_reject"
    stored_custom = rows(
        service,
        "SELECT reason_code, reason_text FROM decisions WHERE lead_id = ?",
        (travel_pending[0]["lead_id"],),
    )[0]
    assert stored_custom["reason_code"] == "human_reject"
    assert stored_custom["reason_text"] == "客户自定义拒因：需要本地驻场发票"

    listed = client.v1_leads(state="rejected_human", pack="design@1.0.0")["leads"]
    assert [lead["lead_code"] for lead in listed] == [quick_target["lead_code"]]
    assert listed[0]["decision"]["reason_code"] == "advertising"


def test_rejudge_only_technical_failures_success_failure_and_protection(service) -> None:
    client = service.client()
    first_run = run_sample(client, "design", "1.0.0", marker="REJUDGE-ONE")
    queue = client.v1_rejudge_queue()
    assert queue["count"] == 1
    item = queue["queue"][0]
    assert item["lead_code"].startswith("DS-")
    assert item["error_code"] == "JUDGE_TIMEOUT"
    assert item["attempts"] == 3
    assert item["pack"] == {"name": "design", "version": "1.0.0"}
    assert item["rules_fingerprint"] and item["judge_version"] == "sim-1"
    assert item["object_key"].endswith("-F1")

    # Explicit failed reply keeps the technical failure in place.
    failing = client.v1_rejudge_run({"replies": _timeout_reply(item)})
    assert failing["processed"] == 1 and failing["remaining"] == 1
    outcome = failing["results"][0]
    assert outcome["status"] == "still_failing"
    assert outcome["model_calls"] == 1
    assert outcome["attempts"] == 4
    assert failing["model_calls"] == 1
    after_fail = client.v1_rejudge_queue()["queue"][0]
    assert after_fail["attempts"] == 4
    assert after_fail["failure_reason"] == "transport: timeout"
    failed_lead = next(
        lead
        for lead in client.v1_leads(task_id=first_run["task_id"])["leads"]
        if lead["state"] == "needs_rejudge"
    )
    assert failed_lead["error_code"] == "JUDGE_TIMEOUT"

    # Default offline recovery material writes the verdict back in place.
    recovered = client.v1_rejudge_run({"actor": "human"})
    assert recovered["processed"] == 1 and recovered["remaining"] == 0
    assert recovered["results"][0]["status"] == "rewritten"
    assert recovered["results"][0]["disposition"] == "pending_review"
    assert client.v1_rejudge_queue()["count"] == 0
    refreshed = client.v1_leads(task_id=first_run["task_id"])["leads"]
    recovered_lead = next(lead for lead in refreshed if lead["lead_id"] == item["lead_id"])
    assert recovered_lead["state"] == "pending_review"
    assert recovered_lead["error_code"] is None

    # A human decision protects a technical failure: zero model calls.
    second_run = run_sample(client, "design", "1.0.0", marker="REJUDGE-TWO", goal="第二批判定隔离")
    queue_two = client.v1_rejudge_queue()
    assert queue_two["count"] == 1
    protected_item = queue_two["queue"][0]
    assert protected_item["lead_id"] != item["lead_id"]
    client.v1_review(
        protected_item["lead_code"],
        {
            "actor": "human",
            "decision": "reject",
            "task_id": protected_item["task_id"],
            "content_revision": protected_item["content_revision"],
            "reason_code": "advertising",
            "reason_text": "同行广告",
        },
    )
    assert client.v1_rejudge_queue()["count"] == 0
    protected = client.v1_rejudge_run({"replies": _timeout_reply(protected_item)})
    assert protected["processed"] == 0
    assert protected["results"] == []
    assert protected["model_calls"] == 0
    disposition = scalar(
        service,
        "SELECT disposition FROM judgments WHERE judgment_id = ?",
        (protected_item["judgment_id"],),
    )
    assert disposition == "needs_rejudge"
    assert scalar(
        service,
        "SELECT COUNT(*) FROM decisions WHERE lead_id = ?",
        (protected_item["lead_id"],),
    ) == 1


def test_delivery_authorize_validation_simulated_delivery_and_double_click(service) -> None:
    client = service.client()
    run = run_sample(client, "design", "1.0.0")
    pending = pending_leads(client, task_id=run["task_id"])
    target = pending[0]
    revision = target["content_revision"]

    # Unreviewed lead cannot be authorized.
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/authorize",
        {
            "actor": "human",
            "confirm": True,
            "lead_code": target["lead_code"],
            "target": "simulated_local",
            "scope": "im_card",
            "content_revision": revision,
        },
        credential=service.credential(),
    )
    assert status == 409 and answer["error"] == "human_approval_required"
    assert scalar(service, "SELECT COUNT(*) FROM authorizations") == 0
    assert scalar(service, "SELECT COUNT(*) FROM delivery_tasks") == 0
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0

    client.v1_review(pending[0]["lead_code"], {"actor": "human", "decision": "pass"})
    client.v1_review(pending[1]["lead_code"], {"actor": "human", "decision": "pass"})
    target = next(
        entry
        for entry in client.v1_leads(state="approved")["leads"]
        if entry["lead_code"] == pending[0]["lead_code"]
    )
    revision = target["content_revision"]

    invalid_cases = [
        ({"confirm": True, "lead_code": target["lead_code"], "target": "simulated_local"}, 403, "unauthorized_actor"),
        ({"actor": "agent", "confirm": True, "lead_code": target["lead_code"], "target": "simulated_local"}, 403, "unauthorized_actor"),
        ({"actor": "human", "lead_code": target["lead_code"], "target": "simulated_local"}, 400, "invalid_confirm"),
        ({"actor": "human", "confirm": "true", "lead_code": target["lead_code"], "target": "simulated_local"}, 400, "invalid_confirm"),
        ({"actor": "human", "confirm": False, "lead_code": target["lead_code"], "target": "simulated_local"}, 409, "human_approval_required"),
        ({"actor": "human", "confirm": True, "lead_code": target["lead_code"]}, 400, "target_required"),
        ({"actor": "human", "confirm": True, "lead_code": target["lead_code"], "target": "wecom"}, 400, "target_not_available"),
        ({"actor": "human", "confirm": True, "lead_code": target["lead_code"], "target": "feishu"}, 400, "target_not_available"),
        ({"actor": "human", "confirm": True, "lead_code": target["lead_code"], "target": "simulated_local", "scope": "write_table_only"}, 400, "scope_not_available"),
        ({"actor": "human", "confirm": True, "lead_code": target["lead_code"], "target": "simulated_local", "content_revision": "rev-999"}, 409, "authorization_invalid"),
        ({"actor": "human", "confirm": True, "lead_code": target["lead_code"], "target": "simulated_local", "payload_hash": "0" * 64}, 409, "authorization_invalid"),
        ({"actor": "human", "confirm": True, "lead_code": "DS-999999", "target": "simulated_local"}, 404, "lead_missing"),
        ({"actor": "human", "confirm": True, "lead_code": target["lead_code"], "target": "simulated_local", "channel": "wecom"}, 400, "field_not_allowed"),
        (
            {
                "actor": "human",
                "confirm": True,
                "lead_code": target["lead_code"],
                "target": "simulated_local",
                "workspace": "agency/other",
            },
            403,
            "workspace_mismatch",
        ),
    ]
    for payload, expected_status, expected_code in invalid_cases:
        status, answer = raw(
            service.port,
            "POST",
            "/api/v1/deliveries/authorize",
            payload,
            credential=service.credential(),
        )
        assert status == expected_status, (payload, status, answer)
        assert answer["error"] == expected_code, (payload, answer)
    assert scalar(service, "SELECT COUNT(*) FROM authorizations") == 0
    assert scalar(service, "SELECT COUNT(*) FROM delivery_tasks") == 0
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0

    valid_payload = {
        "actor": "human",
        "confirm": True,
        "lead_code": target["lead_code"],
        "target": "simulated_local",
        "scope": "im_card",
        "content_revision": revision,
    }
    delivered = client.v1_authorize_delivery(valid_payload)
    assert delivered["ok"] is True and delivered["status"] == "delivered"
    assert delivered["dispatches"] == 1
    assert delivered["simulated"] is True and delivered["real_outbound"] is False
    assert delivered["simulated_only"] is True
    assert "模拟" in delivered["notice"] and "未向" in delivered["notice"]
    assert delivered["delivery_ref"] == "delivery-1"
    assert delivered["delivery"]["target"] == "simulated_local"
    assert delivered["delivery"]["simulated"] is True
    assert delivered["delivery"]["real_outbound"] is False
    assert delivered["preview"]["quote"] == target["text"]
    assert delivered["preview"]["source_url"] == target["source_url"]
    assert delivered["preview"]["content_revision"] == revision
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 1
    assert scalar(service, "SELECT COUNT(*) FROM delivery_tasks") == 1
    assert scalar(service, "SELECT COUNT(*) FROM authorizations") == 1
    task = rows(service, "SELECT status, target, sender_id FROM delivery_tasks")[0]
    assert task["status"] == "sent" and task["target"] == "simulated_local"

    funnel = client.v1_funnel()["funnel"]
    assert funnel["delivered_cards"] == 1
    assert funnel["pending_push"] == 1
    assert funnel["pending_delivery_tasks"] == 0
    assert funnel["feedback"]["pending_feedback"] == 1
    assert funnel["feedback"]["A"] == 0 and funnel["feedback"]["D"] == 0

    # Second click is suppressed and never creates a second delivery.
    duplicate = client.v1_authorize_delivery(valid_payload)
    assert duplicate["ok"] is True and duplicate["duplicate"] is True
    assert duplicate["dispatches"] == 0 and duplicate["status"] == "already_delivered"
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 1
    assert scalar(service, "SELECT COUNT(*) FROM delivery_tasks") == 1
    deliveries = client.v1_deliveries()
    assert len(deliveries["delivery_records"]) == 1
    record = deliveries["delivery_records"][0]
    assert record["simulated"] is True and record["real_outbound"] is False
    assert record["target"] == "simulated_local"

    # Concurrent double-click on the second approved lead produces one delivery.
    second = next(
        entry
        for entry in client.v1_leads(state="approved")["leads"]
        if entry["lead_code"] == pending[1]["lead_code"]
    )
    payload_two = {
        "actor": "human",
        "confirm": True,
        "lead_code": second["lead_code"],
        "target": "simulated_local",
        "scope": "im_card",
        "content_revision": second["content_revision"],
    }
    results = []
    barrier = threading.Barrier(4)

    def click():
        barrier.wait()
        results.append(client.v1_authorize_delivery(payload_two))

    threads = [threading.Thread(target=click) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert len(results) == 4
    delivered_results = [item for item in results if item["status"] == "delivered"]
    assert len(delivered_results) == 1
    assert delivered_results[0]["dispatches"] == 1
    assert all(item["ok"] and item["real_outbound"] is False for item in results)
    assert sum(item.get("dispatches", 0) for item in results) == 1
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 2
    assert scalar(service, "SELECT COUNT(*) FROM delivery_tasks") == 2


def test_pending_execute_cancel_revoke_and_simulated_only_gate(service) -> None:
    client = service.client()
    run = run_sample(client, "travel", "1.0.0")
    pending = pending_leads(client, task_id=run["task_id"])
    client.v1_review(pending[0]["lead_code"], {"actor": "human", "decision": "pass"})
    client.v1_review(pending[1]["lead_code"], {"actor": "human", "decision": "pass"})
    approved = {lead["lead_code"]: lead for lead in client.v1_leads(state="approved")["leads"]}

    # Authorize without automatic execute creates one pending simulated task.
    first = approved[pending[0]["lead_code"]]
    authorized = client.v1_authorize_delivery(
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
    assert authorized["status"] == "authorized"
    assert authorized["task_ref"].startswith("task-")
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0
    view = client.v1_deliveries()
    item = next(entry for entry in view["items"] if entry["lead_code"] == first["lead_code"])
    assert item["status"] == "pending_execute"
    assert item["can_execute"] is True and item["can_cancel"] is True

    # /execute always requires actor=human and boolean confirm=true; every
    # refusal writes nothing (task stays pending, attempts unchanged, no card).
    for payload, expected_status, expected_code in (
        ({}, 403, "unauthorized_actor"),
        ({"confirm": True}, 403, "unauthorized_actor"),
        ({"actor": "model", "confirm": True}, 403, "unauthorized_actor"),
        ({"actor": "human"}, 400, "confirm_required"),
        ({"actor": "human", "confirm": False}, 409, "human_approval_required"),
        ({"actor": "human", "confirm": "true"}, 400, "invalid_confirm"),
        ({"actor": "human", "confirm": 1}, 400, "invalid_confirm"),
        ({"actor": "human", "confirm": True, "content_revision": "rev-999"}, 409, "content_revision_stale"),
        ({"actor": "human", "confirm": True, "content_revision": "bad"}, 400, "content_revision_invalid"),
        ({"actor": "human", "confirm": True, "workspace": "agency/other"}, 403, "workspace_mismatch"),
        ({"actor": "human", "confirm": True, "client": "client_other"}, 403, "client_mismatch"),
        ({"actor": "human", "confirm": True, "channel": "wecom"}, 400, "field_not_allowed"),
    ):
        status, answer = raw(
            service.port,
            "POST",
            "/api/v1/deliveries/%s/execute" % authorized["task_ref"],
            payload,
            credential=service.credential(),
        )
        assert status == expected_status, (payload, status, answer)
        assert answer["error"] == expected_code, (payload, answer)
    pending_row = rows(
        service,
        "SELECT status, attempts, sender_id FROM delivery_tasks WHERE authorization_id = ?",
        (authorized["authorization_id"],),
    )[0]
    assert pending_row == {"status": "pending", "attempts": 0, "sender_id": None}
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0
    assert scalar(service, "SELECT COUNT(*) FROM feedback_events") == 0

    # Non-simulated targets can never execute.
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/execute" % authorized["task_ref"],
        {"actor": "human", "confirm": True, "target": "wecom"},
        credential=service.credential(),
    )
    assert status == 400 and answer["error"] == "target_not_available"
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0

    # Cancel revokes the authorization; execution afterwards is suppressed.
    assert raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/cancel" % authorized["task_ref"],
        {"actor": "agent"},
        credential=service.credential(),
    )[0] == 403
    cancelled = client.v1_cancel_delivery(authorized["task_ref"], {"actor": "human", "reason": "test_cancel"})
    assert cancelled["cancelled"] is True and cancelled["status"] == "revoked"
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0
    revoked_row = rows(
        service,
        "SELECT status FROM delivery_tasks WHERE delivery_task_id = 1",
    )[0]
    assert revoked_row["status"] == "revoked"
    suppressed = client.v1_execute_delivery(authorized["task_ref"], {"actor": "human", "confirm": True})
    assert suppressed["ok"] is True and suppressed["status"] == "suppressed"
    assert suppressed["dispatches"] == 0
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/feedback" % authorized["task_ref"],
        {"actor": "human", "reply": "A"},
        credential=service.credential(),
    )
    assert status == 400 and answer["error"] == "invalid_delivery_id"
    assert scalar(service, "SELECT COUNT(*) FROM feedback_events") == 0
    again = client.v1_cancel_delivery(authorized["task_ref"], {"actor": "human"})
    assert again["status"] == "already_revoked"

    # Payload hash tampering is refused before any dispatch.
    second = approved[pending[1]["lead_code"]]
    second_auth = client.v1_authorize_delivery(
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
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/execute" % second_auth["task_ref"],
        {"actor": "human", "confirm": True, "payload_hash": "f" * 64},
        credential=service.credential(),
    )
    assert status == 409 and answer["error"] == "payload_hash_changed"
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0
    assert rows(
        service,
        "SELECT status, attempts FROM delivery_tasks WHERE authorization_id = ?",
        (second_auth["authorization_id"],),
    )[0] == {"status": "pending", "attempts": 0}

    # Legacy review_and_authorize with a simulated target can still execute locally.
    third_run = run_sample(client, "design", "1.0.0")
    third_pending = pending_leads(client, task_id=third_run["task_id"])
    legacy = client.v1_review(
        third_pending[0]["lead_code"],
        {
            "actor": "human",
            "decision": "pass",
            "scope": "review_and_authorize",
            "target": "simulated_local",
            "delivery_scope": "im_card",
        },
    )
    legacy_task = legacy["decision"]["task_ref"]
    # Legacy review compatibility is preserved, but execute still requires the
    # explicit human boolean confirmation.
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/execute" % legacy_task,
        {"actor": "human"},
        credential=service.credential(),
    )
    assert status == 400 and answer["error"] == "confirm_required"
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 0
    assert rows(
        service,
        "SELECT status, attempts FROM delivery_tasks WHERE authorization_id = ?",
        (legacy["decision"]["authorization_id"],),
    )[0] == {"status": "pending", "attempts": 0}
    executed = client.v1_execute_delivery(legacy_task, {"actor": "human", "confirm": True})
    assert executed["status"] == "delivered"
    assert executed["simulated"] is True and executed["real_outbound"] is False
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 1

    # A real-looking non-simulated target can never execute through the API.
    legacy_real = client.v1_review(
        third_pending[1]["lead_code"],
        {
            "actor": "human",
            "decision": "pass",
            "scope": "review_and_authorize",
            "target": "sample_im_target",
            "delivery_scope": "im_card",
        },
    )
    real_task = legacy_real["decision"]["task_ref"]
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/execute" % real_task,
        {"actor": "human", "confirm": True},
        credential=service.credential(),
    )
    assert status == 400 and answer["error"] == "target_not_available"
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 1

    # A delivered card cannot be cancelled; the delivery record stays and feedback works.
    delivery_ref = executed["delivery_ref"]
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/cancel" % delivery_ref,
        {"actor": "human"},
        credential=service.credential(),
    )
    assert status == 400 and answer["error"] == "invalid_delivery_id"
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/cancel" % legacy_task,
        {"actor": "human"},
        credential=service.credential(),
    )
    assert status == 409 and answer["error"] == "already_delivered"
    assert scalar(service, "SELECT COUNT(*) FROM deliveries") == 1


def test_delivery_feedback_abcd_dedupe_and_funnel(service) -> None:
    client = service.client()
    run = run_sample(client, "design", "1.0.0")
    pending = pending_leads(client, task_id=run["task_id"])
    client.v1_review(pending[0]["lead_code"], {"actor": "human", "decision": "pass"})
    client.v1_review(pending[1]["lead_code"], {"actor": "human", "decision": "pass"})
    first = next(
        lead
        for lead in client.v1_leads(state="approved")["leads"]
        if lead["lead_code"] == pending[0]["lead_code"]
    )
    delivered = client.v1_authorize_delivery(
        {
            "actor": "human",
            "confirm": True,
            "lead_code": first["lead_code"],
            "target": "simulated_local",
            "scope": "im_card",
            "content_revision": first["content_revision"],
        }
    )
    delivery_ref = delivered["delivery_ref"]
    task_ref = delivered["task_ref"]
    funnel = client.v1_funnel()["funnel"]
    assert funnel["delivered_cards"] == 1
    assert funnel["feedback"]["pending_feedback"] == 1
    assert funnel["feedback"]["A"] == 0 and funnel["feedback"]["D"] == 0

    assert raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/feedback" % delivery_ref,
        {"actor": "model", "reply": "D"},
        credential=service.credential(),
    )[0] == 403
    assert scalar(service, "SELECT COUNT(*) FROM feedback_events") == 0

    first_event = client.v1_delivery_feedback(delivery_ref, {"actor": "human", "reply": "A"})
    assert first_event["feedback"]["recorded"] is True
    assert first_event["feedback"]["state"] == "contacted"
    assert first_event["funnel"]["feedback"]["A"] == 1
    assert first_event["funnel"]["feedback"]["contacted"] == 1
    assert first_event["funnel"]["feedback"]["D"] == 0
    assert first_event["funnel"]["feedback"]["deal"] == 0
    assert first_event["funnel"]["feedback"]["pending_feedback"] == 0
    assert scalar(service, "SELECT COUNT(*) FROM feedback_events") == 1

    duplicate = client.v1_delivery_feedback(delivery_ref, {"actor": "human", "reply": "A"})
    assert duplicate["feedback"]["duplicate"] is True
    assert duplicate["feedback"]["recorded"] is False
    assert duplicate["funnel"]["feedback"]["A"] == 1
    assert scalar(service, "SELECT COUNT(*) FROM feedback_events") == 1

    updated = client.v1_delivery_feedback(delivery_ref, {"actor": "human", "reply": "D"})
    assert updated["feedback"]["updated"] is True
    assert updated["feedback"]["state"] == "deal"
    assert updated["funnel"]["feedback"]["D"] == 1
    assert updated["funnel"]["feedback"]["deal"] == 1
    assert updated["funnel"]["feedback"]["A"] == 0
    assert scalar(service, "SELECT COUNT(*) FROM feedback_events") == 1
    duplicate_d = client.v1_delivery_feedback(delivery_ref, {"actor": "human", "reply": "D"})
    assert duplicate_d["feedback"]["duplicate"] is True
    assert duplicate_d["funnel"]["feedback"]["D"] == 1

    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/feedback" % delivery_ref,
        {"actor": "human", "reply": "未成交"},
        credential=service.credential(),
    )
    assert status == 400 and answer["error"] == "feedback_invalid"
    assert client.v1_funnel()["funnel"]["feedback"]["D"] == 1

    # Feedback resolves delivery identifiers only; task refs are refused
    # without touching the existing record, while delivery_ref supports B/C.
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/%s/feedback" % task_ref,
        {"actor": "human", "reply": "B"},
        credential=service.credential(),
    )
    assert status == 400 and answer["error"] == "invalid_delivery_id"
    assert client.v1_funnel()["funnel"]["feedback"]["D"] == 1
    via_delivery = client.v1_delivery_feedback(delivery_ref, {"actor": "human", "reply": "B"})
    assert via_delivery["feedback"]["state"] == "not_contacted"
    assert via_delivery["funnel"]["feedback"]["B"] == 1
    assert via_delivery["funnel"]["feedback"]["D"] == 0
    lead_doc = next(
        lead
        for lead in client.v1_leads()["leads"]
        if lead["lead_code"] == first["lead_code"]
    )
    assert lead_doc["feedback_code"] == "B"
    assert lead_doc["feedback_state"] == "not_contacted"

    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/deliveries/delivery-999/feedback",
        {"actor": "human", "reply": "C"},
        credential=service.credential(),
    )
    assert status == 404 and answer["error"] == "delivery_not_found"


def test_export_csv_html_and_workspace_history_and_filters(service) -> None:
    client = service.client()
    design_run = run_sample(client, "design", "1.0.0", marker="EXPORT-DESIGN")
    travel_run = run_sample(client, "travel", "1.0.0", marker="EXPORT-TRAVEL")
    design_pending = pending_leads(client, task_id=design_run["task_id"])
    travel_pending = pending_leads(client, task_id=travel_run["task_id"])
    client.v1_review(design_pending[0]["lead_code"], {"actor": "human", "decision": "pass"})
    client.v1_review(
        travel_pending[0]["lead_code"],
        {"actor": "human", "decision": "reject", "reason_code": "city_mismatch", "reason_text": "非目标城市"},
    )
    approved = next(
        lead
        for lead in client.v1_leads(state="approved")["leads"]
        if lead["lead_code"] == design_pending[0]["lead_code"]
    )
    client.v1_authorize_delivery(
        {
            "actor": "human",
            "confirm": True,
            "lead_code": approved["lead_code"],
            "target": "simulated_local",
            "scope": "im_card",
            "content_revision": approved["content_revision"],
        }
    )
    exported = client.v1_export({"format": "both", "basename": "2a-export"})
    assert exported["ok"] is True and exported["execution_card_delta"] == 0
    assert {entry["relative_path"] for entry in exported["exports"]} == {
        "exports/2a-export.csv",
        "exports/2a-export.html",
    }
    for entry in exported["exports"]:
        assert entry["rows"] == 1
        path = Path(entry["path"])
        assert path.is_file() and path.is_relative_to(service.context.base_dir)
    csv_text = (service.context.base_dir / "exports" / "2a-export.csv").read_text(encoding="utf-8")
    html_text = (service.context.base_dir / "exports" / "2a-export.html").read_text(encoding="utf-8")
    assert approved["lead_code"] in csv_text
    assert approved["text"] in csv_text
    assert approved["source_url"] in csv_text
    assert approved["lead_code"] in html_text
    assert "<script" not in html_text.lower()
    assert "javascript:" not in html_text.lower()
    assert scalar(service, "SELECT COUNT(*) FROM export_logs") == 2

    workspace = client.v1_workspace()
    assert workspace["storage"]["export_count"] == 2
    assert workspace["storage"]["db_size_bytes"] > 0
    history = workspace["exports"]
    assert len(history) == 2
    assert {entry["kind"] for entry in history} == {"csv", "html"}
    for entry in history:
        assert entry["exists"] is True and entry["size_bytes"] > 0
        assert entry["item_count"] == 1 and entry["execution_card_delta"] == 0
        assert entry["relative_path"].startswith("exports/")
        assert Path(entry["path"]).is_file()

    # Lead library filters: state + task + pack.
    assert len(client.v1_leads(pack="design@1.0.0")["leads"]) == 5
    assert len(client.v1_leads(pack="travel@1.0.0")["leads"]) == 5
    assert len(client.v1_leads(task_id=design_run["task_id"])["leads"]) == 5
    assert len(client.v1_leads(task_id=travel_run["task_id"])["leads"]) == 5
    rejected_travel = client.v1_leads(pack="travel@1.0.0", state="rejected_human")["leads"]
    assert len(rejected_travel) == 1
    assert rejected_travel[0]["decision"]["reason_code"] == "city_mismatch"
    approved_design = client.v1_leads(pack="design@1.0.0", state="approved")["leads"]
    assert len(approved_design) == 1
    assert len(client.v1_leads(pack="design@1.0.0", state="pending_review")["leads"]) == 1
    assert len(client.v1_leads(limit=2)["leads"]) == 2
