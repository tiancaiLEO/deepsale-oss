"""1D feedback, sinks and cross-client attribution; 1C closing cases."""

from __future__ import annotations

import pytest

from c_harness import (
    DESIGN_PACK,
    RecordingJudgeClient,
    inbox,
    load_spec,
    open_workspace,
    registry_for,
    write_pack,
)
from d_harness import (
    CMT2,
    POST1,
    alpha,
    beta,
    custom,
    custom_task,
    judge_reply,
    lead,
    observation,
)
from deepsale.delivery import (
    authorize_delivery,
    delivery_counts,
    execute_delivery,
    revoke_authorization,
)
from deepsale.errors import AmbiguousReply, FeedbackInvalid, WorkspaceMismatch
from deepsale.feedback import (
    feedback_for_delivery,
    feedback_summary,
    parse_feedback,
    record_feedback,
)
from deepsale.judge import decide_disposition, exclusion_reason
from deepsale.models import LeadSignal, SourceLocator
from deepsale.rejudge import apply as rejudge_apply, queue
from deepsale.review import ReviewChannel, review_state
from deepsale.sinks import SimulatedIMCardSink


def _signal(text: str) -> LeadSignal:
    return LeadSignal(
        locator=SourceLocator("xiaohongshu", "post", "SRC-COUNTER-1"),
        canonical_url="https://example.invalid/xhs/post/SRC-COUNTER-1",
        text=text,
        author_id="sample_author",
        author_display="SAMPLE AUTHOR",
        published_at="2026-12-10T10:00:00+08:00",
        observed_at="2026-12-13T08:00:00+08:00",
        city="SAMPLE-CITY-A",
        parent_stable_source_id=None,
        extended={},
        driver_id="sim-x",
        observation_id="obs-x",
    )


def _spec(tmp_path):
    root = tmp_path / "spec-workspace"
    context = open_workspace(root)
    write_pack(context, DESIGN_PACK)
    pack = registry_for(context).load("design", "0.1.0")
    return load_spec(inbox()["task"], pack)


def test_parse_feedback_supports_the_four_states() -> None:
    assert parse_feedback("A") == {"reply": "A", "state": "contacted"}
    assert parse_feedback("b") == {"reply": "B", "state": "not_contacted"}
    assert parse_feedback("C") == {"reply": "C", "state": "not_interested"}
    assert parse_feedback("d") == {"reply": "D", "state": "deal"}
    assert parse_feedback("已联系")["state"] == "contacted"
    assert parse_feedback("未联系")["state"] == "not_contacted"
    assert parse_feedback("不感兴趣")["state"] == "not_interested"
    assert parse_feedback("已成单")["state"] == "deal"
    with pytest.raises(FeedbackInvalid):
        parse_feedback("")


def test_feedback_a_is_contacted_only_and_revoke_keeps_it(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    ReviewChannel(store).apply_decision(
        actor="human", decision="pass", lead_id=post["lead_id"]
    )
    authorization = authorize_delivery(
        store,
        actor="human",
        lead_id=post["lead_id"],
        content_revision="rev-1",
        scope="im_card",
        target="exec_group_alpha",
        authorization_id="auth-1",
        batch_id="batch-alpha-0001",
        message_id="MSG-FEEDBACK-1",
    )
    sink = SimulatedIMCardSink()
    delivery = execute_delivery(store, authorization["task_ref"], sink)
    assert delivery["status"] == "delivered"

    first = record_feedback(
        store,
        delivery_id=delivery["delivery_id"],
        reply="A",
        original_message_id="MSG-FEEDBACK-1",
        batch_id="batch-alpha-0001",
        content_revision="rev-1",
    )
    assert first["recorded"] is True and first["duplicate"] is False
    summary = feedback_summary(store)
    assert summary["contacted"] == 1
    assert summary["deals"] == 0
    assert summary["not_contacted"] == 0
    assert summary["not_interested"] == 0
    assert summary["feedback_rows"] == 1
    assert summary["a_counts_as_deal"] is False

    replay = record_feedback(
        store,
        delivery_id=delivery["delivery_id"],
        reply="A",
    )
    assert replay["duplicate"] is True
    assert feedback_summary(store)["feedback_rows"] == 1

    revoked = revoke_authorization(store, "auth-1", actor="human")
    assert revoked["feedback_changed"] is False
    assert feedback_summary(store)["contacted"] == 1
    assert feedback_for_delivery(store, delivery["delivery_id"])["state"] == "contacted"
    assert sink.card_count == 1
    blocked = execute_delivery(store, authorization["task_ref"], sink)
    assert blocked["dispatches"] == 0
    assert sink.card_count == 1
    assert delivery_counts(store)["successful_deliveries"] == 1


def test_d_branch_is_the_only_deal(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    comment = lead(store, task["task_id"], CMT2)
    ReviewChannel(store).apply_decision(
        actor="human", decision="pass", lead_id=comment["lead_id"]
    )
    authorization = authorize_delivery(
        store,
        actor="human",
        lead_id=comment["lead_id"],
        content_revision="rev-1",
        scope="im_card",
        target="exec_group_alpha",
        authorization_id="auth-2",
        batch_id="batch-alpha-0001",
        message_id="MSG-D-1",
    )
    delivery = execute_delivery(store, authorization["task_ref"], SimulatedIMCardSink())
    assert delivery["status"] == "delivered"
    assert feedback_summary(store)["deals"] == 0

    result = record_feedback(
        store,
        delivery_id=delivery["delivery_id"],
        reply="D",
        original_message_id="MSG-D-1",
        batch_id="batch-alpha-0001",
        content_revision="rev-1",
    )
    assert result["state"] == "deal"
    summary = feedback_summary(store)
    assert summary["deals"] == 1
    assert summary["contacted"] == 0
    assert summary["deal_reply"] == "D"
    assert store.decision_row(comment["lead_id"], comment["content_id"])["decision"] == "pass"
    assert len(store.delivery_rows(comment["lead_id"], comment["content_id"])) == 1


def test_cross_client_late_reply_updates_alpha_only(tmp_path) -> None:
    alpha_key = "xiaohongshu|post|SRC-POST-0005"
    alpha_text = (
        "Opening a second store and we need a full packaging design system. "
        "We have no in-house designer."
    )
    alpha_task = custom_task(task_id="task-alpha-design", workspace_id="alpha")
    root, alpha_context, alpha_store, alpha_spec, task = custom(
        tmp_path,
        [observation("obs-alpha-cc", "SRC-POST-0005", alpha_text, driver_id="sim-xhs-a")],
        replies={alpha_key: judge_reply("need a full packaging design system", "no in-house designer")},
        task=alpha_task,
        directory="alpha-cc",
    )
    alpha_post = lead(alpha_store, task["task_id"], alpha_key)
    ReviewChannel(alpha_store).apply_decision(
        actor="human", decision="pass", lead_id=alpha_post["lead_id"]
    )
    authorization = authorize_delivery(
        alpha_store,
        actor="human",
        lead_id=alpha_post["lead_id"],
        content_revision="rev-1",
        scope="im_card",
        target="exec_group_alpha",
        authorization_id="auth-3",
        batch_id="batch-alpha-0002",
        message_id="MSG-ALPHA-0001",
    )
    sink = SimulatedIMCardSink()
    alpha_delivery = execute_delivery(alpha_store, authorization["task_ref"], sink)
    assert alpha_delivery["status"] == "delivered"

    beta_context, beta_store, beta_spec, beta_task = beta(tmp_path, root)
    alpha_code = alpha_store.lead_by_code("DS-000001")
    beta_code = beta_store.lead_by_code("DS-000001")
    assert alpha_code["code"] == beta_code["code"] == "DS-000001"
    assert alpha_code["object_key"] != beta_code["object_key"]
    beta_before = {
        "counts": beta_store.stats(),
        "review": review_state(beta_store, beta_task["task_id"]),
        "feedback": feedback_summary(beta_store),
        "deliveries": beta_store.delivery_rows(),
        "cards": sink.card_count,
        "secrets": beta_context.secrets_path.exists(),
        "schedules": sorted(path.name for path in (beta_context.base_dir / "schedules").iterdir()),
    }

    with pytest.raises(AmbiguousReply):
        ReviewChannel(beta_store).respond(
            message_id="MSG-ALPHA-0001",
            batch_id="batch-alpha-0002",
            content_revision="rev-1",
            reply="A",
        )
    with pytest.raises(FeedbackInvalid):
        record_feedback(
            beta_store,
            delivery_id=alpha_delivery["delivery_id"],
            reply="A",
            original_message_id="MSG-ALPHA-0001",
            batch_id="batch-alpha-0002",
            content_revision="rev-1",
        )
    with pytest.raises(WorkspaceMismatch):
        record_feedback(
            alpha_store,
            delivery_id=alpha_delivery["delivery_id"],
            reply="A",
            workspace_id="beta",
            original_message_id="MSG-ALPHA-0001",
            batch_id="batch-alpha-0002",
            content_revision="rev-1",
        )
    beta_after = {
        "counts": beta_store.stats(),
        "review": review_state(beta_store, beta_task["task_id"]),
        "feedback": feedback_summary(beta_store),
        "deliveries": beta_store.delivery_rows(),
        "cards": sink.card_count,
        "secrets": beta_context.secrets_path.exists(),
        "schedules": sorted(path.name for path in (beta_context.base_dir / "schedules").iterdir()),
    }
    assert beta_after == beta_before
    assert beta_after["feedback"] == feedback_summary(beta_store)

    recorded = record_feedback(
        alpha_store,
        delivery_id=alpha_delivery["delivery_id"],
        reply="A",
        workspace_id="alpha",
        original_message_id="MSG-ALPHA-0001",
        batch_id="batch-alpha-0002",
        content_revision="rev-1",
    )
    assert recorded["recorded"] is True
    replayed = record_feedback(
        alpha_store,
        delivery_id=alpha_delivery["delivery_id"],
        reply="A",
        workspace_id="alpha",
        original_message_id="MSG-ALPHA-0001",
        batch_id="batch-alpha-0002",
        content_revision="rev-1",
    )
    assert replayed["duplicate"] is True
    alpha_summary = feedback_summary(alpha_store)
    assert alpha_summary["contacted"] == 1
    assert alpha_summary["deals"] == 0
    assert alpha_summary["feedback_rows"] == 1
    assert feedback_summary(beta_store)["feedback_rows"] == 0
    assert beta_store.stats() == beta_before["counts"]
    assert sink.card_count == 1


def test_counter_identity_rejects_beside_ordinary_evidence(tmp_path) -> None:
    spec = _spec(tmp_path)
    signal = _signal("We are outsourcing packaging design and need a design team.")
    packet = {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "buyer_identity",
                "value": "seller",
                "quote": "We are outsourcing packaging design",
                "status": "VERIFIED",
            },
            {
                "claim_id": "c2",
                "kind": "need_evidence",
                "value": "packaging_design_outsource",
                "quote": "need a design team",
                "status": "VERIFIED",
            },
        ],
        "unknowns": [],
        "region_basis": "unknown",
    }
    reason = exclusion_reason(signal, spec, packet)
    assert reason is not None
    assert reason[0] == "seller_self_promotion"
    disposition, code, _text = decide_disposition(signal, spec, packet, "valid")
    assert disposition == "rejected"
    assert code == "seller_self_promotion"

    employer = {
        "claims": [
            {
                "claim_id": "c3",
                "kind": "buyer_identity",
                "value": "employer",
                "quote": "We are outsourcing packaging design",
                "status": "VERIFIED",
            },
            {
                "claim_id": "c4",
                "kind": "need_evidence",
                "value": "packaging_design_outsource",
                "quote": "need a design team",
                "status": "VERIFIED",
            },
        ],
        "unknowns": [],
        "region_basis": "unknown",
    }
    assert exclusion_reason(signal, spec, employer)[0] == "fulltime_onsite_position"


def test_rejudge_still_failing_advances_attempts_in_place(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    item = queue(store)[0]
    assert item["attempts"] == 3
    judgement_id = item["judgment_id"]
    failing = RecordingJudgeClient({})
    first = rejudge_apply(store, item, spec, failing)
    assert first["status"] == "still_failing"
    assert first["attempts"] == 4
    judgment = store.judgment_for(
        item["lead_id"], item["content_id"], spec.rules_fingerprint, "sim-1"
    )
    assert judgment["judgment_id"] == judgement_id
    assert judgment["disposition"] == "needs_rejudge"
    assert judgment["attempts"] == 4
    assert "transport" in judgment["failure_reason"]

    second = rejudge_apply(store, item, spec, failing)
    assert second["status"] == "still_failing"
    assert store.judgment_for(
        item["lead_id"], item["content_id"], spec.rules_fingerprint, "sim-1"
    )["attempts"] == 5
    assert len(queue(store)) == 1

    timeout_lead = store.lead_context(item["lead_id"])
    ReviewChannel(store).apply_decision(
        actor="human", decision="pass", lead_id=timeout_lead["lead_id"]
    )
    protected = rejudge_apply(store, item, spec, failing)
    assert protected["status"] == "protected"
    assert queue(store) == []
    assert store.judgment_for(
        item["lead_id"], item["content_id"], spec.rules_fingerprint, "sim-1"
    )["attempts"] == 5
