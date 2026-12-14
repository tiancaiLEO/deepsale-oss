"""1D delivery: table outbox, atomic claim, revalidation and rerun protection."""

from __future__ import annotations

import threading

import pytest

from c_harness import RecordingJudgeClient, ingest, replies_by_key, signals_from_batch
from d_harness import CMT1, CMT2, POST1, alpha, lead
from deepsale.delivery import (
    authorize_delivery,
    claim_delivery_task,
    delivery_counts,
    execute_delivery,
    request_confirmation,
    revoke_authorization,
)
from deepsale.errors import (
    AuthorizationInvalid,
    HumanApprovalRequired,
    ReviewRejected,
)
from deepsale.judge import judge_batch
from deepsale.review import ReviewChannel, review_state
from deepsale.sinks import SimulatedIMCardSink
from deepsale.sinks.table import SimulatedTableSink, TableOutbox
from deepsale.store import Store


def _pass(store, task_id: str, object_key: str = POST1) -> dict:
    item = lead(store, task_id, object_key)
    ReviewChannel(store).apply_decision(
        actor="human",
        decision="pass",
        scope="review_only",
        lead_id=item["lead_id"],
        batch_id="batch-alpha-0001",
    )
    return item


def _authorize(store, item: dict, *, auth_id="auth-1", target="exec_group_alpha", scope="im_card", **extra):
    return authorize_delivery(
        store,
        actor="human",
        lead_id=item["lead_id"],
        content_id=item["content_id"],
        content_revision=item["content_revision"],
        scope=scope,
        target=target,
        authorization_id=auth_id,
        batch_id=extra.pop("batch_id", "batch-alpha-0001"),
        message_id=extra.pop("message_id", None),
        **extra,
    )


def test_table_scenario_authorize_fail_recover_and_manual_edits(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = _pass(store, task["task_id"])
    sink = SimulatedTableSink(fail_times=1)
    im = SimulatedIMCardSink()
    outbox = TableOutbox(store)

    assert sink.row_count == 0
    authorization = _authorize(
        store,
        post,
        auth_id="auth-table-1",
        target="customer_sheet_alpha",
        scope="write_table_only",
    )
    assert authorization["scope"] == "write_table_only"
    assert authorization["queue"] == "table"
    assert sink.row_count == 0
    assert len(outbox.rows()) == 1
    assert outbox.rows()[0]["status"] == "pending"

    first = outbox.flush(sink)
    assert first == {
        "attempted": 1,
        "written": 0,
        "failed": 1,
        "ambiguous": 0,
        "refused": 0,
        "skipped": 0,
    }
    assert sink.row_count == 0
    assert outbox.rows()[0]["status"] == "failed"
    assert im.card_count == 0

    second = outbox.flush(sink)
    assert second["written"] == 1
    assert second["attempted"] == 1
    assert sink.row_count == 1
    assert outbox.rows()[0]["status"] == "sent"
    assert sink.rows[0]["object_key"] == POST1
    assert sink.rows[0]["target"] == "customer_sheet_alpha"
    assert im.card_count == 0
    assert delivery_counts(store)["execution_cards"] == 0

    decision_before = store.decision_row(post["lead_id"], post["content_id"])
    quote_before = store.lead_context(post["lead_id"])["quote"]
    sink.edit_text(0, "manually retyped in the customer sheet")
    assert store.decision_row(post["lead_id"], post["content_id"])["decision"] == "pass"
    assert store.lead_context(post["lead_id"])["quote"] == quote_before
    sink.delete_row(0)
    assert sink.row_count == 0
    outbox.flush(sink)
    assert sink.row_count == 0
    assert store.decision_row(post["lead_id"], post["content_id"]) == decision_before
    assert delivery_counts(store)["execution_cards"] == 0


def test_concurrent_double_click_delivers_exactly_once(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = _pass(store, task["task_id"])
    authorization = _authorize(
        store,
        post,
        auth_id="auth-1",
        target="exec_group_alpha",
        message_id="MSG-CLICK-1",
    )
    sink = SimulatedIMCardSink()
    parties = 10
    barrier = threading.Barrier(parties)
    results: list[dict] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        worker_store = Store.open(context)
        try:
            barrier.wait(timeout=15)
            outcome = execute_delivery(
                worker_store,
                authorization["task_ref"],
                sink,
                sender_id="operator-%d" % index,
            )
            with lock:
                results.append(outcome)
        finally:
            worker_store.close()

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(parties)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive()
    assert len(results) == parties
    delivered = [result for result in results if result["status"] == "delivered"]
    suppressed = [result for result in results if result["status"] == "suppressed"]
    assert len(delivered) == 1
    assert len(suppressed) == parties - 1
    assert sink.attempts == 1
    assert sink.card_count == 1
    counts = delivery_counts(store)
    assert counts["successful_deliveries"] == 1
    assert counts["execution_cards"] == 1
    assert counts["pending_push"] == 0
    decisions = store.decision_row(post["lead_id"], post["content_id"])
    assert decisions["decision"] == "pass"
    rows = store.delivery_rows(post["lead_id"], post["content_id"])
    assert len(rows) == 1 and rows[0]["target"] == "exec_group_alpha"


def test_review_and_authorize_is_atomic(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    channel = ReviewChannel(store)
    with pytest.raises(ReviewRejected):
        channel.apply_decision(
            actor="human",
            decision="pass",
            scope="review_and_authorize",
            lead_id=post["lead_id"],
            delivery_scope="im_card",
            authorization_id="auth-broken",
        )
    assert store.decision_row(post["lead_id"], post["content_id"]) is None
    assert store.stats()["authorizations"] == 0
    assert store.stats()["delivery_tasks"] == 0

    result = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_and_authorize",
        lead_id=post["lead_id"],
        batch_id="batch-alpha-0001",
        content_revision="rev-1",
        target="exec_group_alpha",
        delivery_scope="im_card",
        authorization_id="auth-atomic",
        message_id="MSG-ATOMIC-1",
    )
    assert result["authorization_id"] == "auth-atomic"
    assert result["task_ref"].startswith("task-")
    assert store.decision_row(post["lead_id"], post["content_id"])["scope"] == "review_and_authorize"
    replay = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_and_authorize",
        lead_id=post["lead_id"],
        target="exec_group_alpha",
        delivery_scope="im_card",
    )
    assert replay["authorization_id"] == "auth-atomic"
    assert store.stats()["authorizations"] == 1
    assert store.stats()["delivery_tasks"] == 1
    sink = SimulatedIMCardSink()
    outcome = execute_delivery(store, result["task_ref"], sink)
    assert outcome["status"] == "delivered"
    assert sink.card_count == 1


def test_unapproved_wrong_target_and_revoke_are_refused(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    untouched = lead(store, task["task_id"], CMT2)
    with pytest.raises(HumanApprovalRequired):
        _authorize(store, untouched, auth_id="auth-no-pass")
    assert store.stats()["authorizations"] == 0

    post = _pass(store, task["task_id"])
    with pytest.raises(AuthorizationInvalid):
        _authorize(store, post, auth_id="auth-bad-hash", payload_hash="deadbeef")
    assert store.stats()["authorizations"] == 0

    authorization = _authorize(store, post, auth_id="auth-1")
    sink = SimulatedIMCardSink()
    wrong_target = execute_delivery(
        store, authorization["task_ref"], sink, target="exec_group_beta"
    )
    assert wrong_target["status"] == "refused"
    assert wrong_target["reason"] == "target_changed"
    assert sink.card_count == 0

    revoked = revoke_authorization(store, "auth-1", actor="human")
    assert revoked["status"] == "revoked"
    blocked = execute_delivery(store, authorization["task_ref"], sink)
    assert blocked["dispatches"] == 0
    assert blocked["status"] in {"refused", "suppressed"}
    assert sink.card_count == 0
    assert delivery_counts(store)["successful_deliveries"] == 0


def test_explicit_failure_retries_and_ambiguous_never_resends(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = _pass(store, task["task_id"])
    authorization = _authorize(store, post, auth_id="auth-retry")
    sink = SimulatedIMCardSink(fail_times=1)
    first = execute_delivery(store, authorization["task_ref"], sink)
    assert first["status"] == "failed"
    assert first["retryable"] is True
    assert sink.card_count == 0
    second = execute_delivery(store, authorization["task_ref"], sink)
    assert second["status"] == "delivered"
    assert sink.attempts == 2
    assert sink.card_count == 1
    assert delivery_counts(store)["successful_deliveries"] == 1

    from d_harness import alpha as alpha_again

    _, _, ambiguous_store, _, ambiguous_task, _ = alpha_again(tmp_path / "ambiguous-src")
    ambiguous_post = _pass(ambiguous_store, ambiguous_task["task_id"])
    ambiguous_auth = _authorize(
        ambiguous_store, ambiguous_post, auth_id="auth-ambiguous"
    )
    ambiguous_sink = SimulatedIMCardSink(ambiguous_times=1)
    outcome = execute_delivery(
        ambiguous_store, ambiguous_auth["task_ref"], ambiguous_sink
    )
    assert outcome["status"] == "ambiguous"
    assert ambiguous_sink.attempts == 1
    assert ambiguous_sink.card_count == 0
    retry = execute_delivery(
        ambiguous_store, ambiguous_auth["task_ref"], ambiguous_sink
    )
    assert retry["status"] == "suppressed"
    assert retry["reason"] == "needs_reconcile"
    assert ambiguous_sink.attempts == 1
    task_row = ambiguous_store.delivery_task_row(ambiguous_auth["task_ref"])
    assert task_row["status"] == "needs_reconcile"


def test_rerun_batch_two_does_not_reopen_or_resend(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = _pass(store, task["task_id"])
    authorization = _authorize(store, post, auth_id="auth-1", message_id="MSG-RERUN-1")
    sink = SimulatedIMCardSink()
    assert execute_delivery(store, authorization["task_ref"], sink)["status"] == "delivered"
    comment_a = lead(store, task["task_id"], CMT1)
    ReviewChannel(store).apply_decision(
        actor="human", decision="reject", lead_id=comment_a["lead_id"]
    )

    ingest(store, task, data["batches"][1])
    judge_batch(
        store,
        spec,
        RecordingJudgeClient(replies_by_key()),
        signals=signals_from_batch(data["batches"][1]),
    )
    state = review_state(store, task["task_id"])
    assert state["delivered"] == 1
    assert state["passed_not_pushed"] == 0
    assert state["pending_review"] == 2
    assert state["rejected_total"] == 3
    assert state["needs_rejudge"] == 1
    assert state["state_total"] == 7
    current = lead(store, task["task_id"], POST1)
    assert current["content_revision"] == "rev-1"
    assert store.decision_row(post["lead_id"], post["content_id"])["decision"] == "pass"
    again = execute_delivery(store, authorization["task_ref"], sink)
    assert again["status"] == "suppressed"
    assert again["dispatches"] == 0
    assert sink.card_count == 1
    assert len(store.delivery_rows(post["lead_id"], post["content_id"])) == 1
    assert store.stats()["delivery_tasks"] == 1


def test_claim_delivery_task_allows_one_sender(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = _pass(store, task["task_id"])
    authorization = _authorize(store, post, auth_id="auth-claim")
    parties = 6
    barrier = threading.Barrier(parties)
    claims: list[dict] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        worker_store = Store.open(context)
        try:
            barrier.wait(timeout=15)
            result = claim_delivery_task(
                worker_store, authorization["task_ref"], sender_id="sender-%d" % index
            )
            with lock:
                claims.append(result)
        finally:
            worker_store.close()

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(parties)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive()
    assert sum(1 for claim in claims if claim["claimed"]) == 1
    assert sum(1 for claim in claims if not claim["claimed"]) == parties - 1
    assert store.delivery_task_row(authorization["task_ref"])["status"] == "sending"


def test_payload_hash_override_is_refused_before_any_dispatch(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = _pass(store, task["task_id"])
    authorization = _authorize(store, post, auth_id="auth-hash")
    sink = SimulatedIMCardSink()
    result = execute_delivery(
        store, authorization["task_ref"], sink, payload_hash="not-the-authorized-hash"
    )
    assert result["status"] == "refused"
    assert result["reason"] == "payload_hash_changed"
    assert result["dispatches"] == 0
    assert sink.attempts == 0
    assert delivery_counts(store)["successful_deliveries"] == 0


def test_request_confirmation_is_pending_only_then_human_authorizes(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = _pass(store, task["task_id"])
    confirmation = request_confirmation(
        store,
        lead_id=post["lead_id"],
        content_id=post["content_id"],
        content_revision="rev-1",
        scope="im_card",
        target="exec_group_alpha",
        actor="agent",
        confirmation_id="confirm-1",
    )
    assert confirmation["status"] == "pending"
    assert store.stats()["authorizations"] == 0
    assert store.stats()["delivery_tasks"] == 0
    assert delivery_counts(store)["execution_cards"] == 0

    authorization = authorize_delivery(
        store,
        actor="human",
        lead_id=post["lead_id"],
        content_revision="rev-1",
        scope="im_card",
        target="exec_group_alpha",
        authorization_id="auth-confirmed",
        confirmation_id="confirm-1",
        batch_id="batch-alpha-0001",
        message_id="MSG-CONFIRM-1",
    )
    assert authorization["confirmation_id"] == "confirm-1"
    sink = SimulatedIMCardSink()
    assert execute_delivery(store, authorization["task_ref"], sink)["status"] == "delivered"
    assert sink.card_count == 1
