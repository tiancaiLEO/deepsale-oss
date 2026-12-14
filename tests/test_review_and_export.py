"""1D review and export: one sample loop, extended fields, injection and replay."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from d_harness import (
    CMT1,
    CMT2,
    POST1,
    add_changed_revision,
    alpha,
    custom,
    judge_reply,
    lead,
    observation,
)
from deepsale.delivery import (
    authorize_delivery,
    delivery_counts,
    execute_delivery,
    request_confirmation,
)
from deepsale.errors import (
    AmbiguousReply,
    AuthorizationInvalid,
    HumanApprovalRequired,
    ReviewConflict,
    UnauthorizedActor,
)
from deepsale.export import _safe_cell, export_both, export_count
from deepsale.review import ReviewChannel, review_state
from deepsale.sinks import SimulatedIMCardSink


def _csv_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_sample_review_and_export_loop(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    summary = channel.send_review_summary(
        batch_id="batch-alpha-0001", message_id="MSG-SAMPLE-1"
    )
    assert summary["created"] is True
    assert summary["workspace_id"] == "alpha"
    assert [entry["object_key"] for entry in summary["entries"]] == [POST1, CMT1, CMT2]
    assert {entry["content_revision"] for entry in summary["entries"]} == {"rev-1"}

    post = lead(store, task["task_id"], POST1)
    comment_a = lead(store, task["task_id"], CMT1)
    comment_b = lead(store, task["task_id"], CMT2)
    passed = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_only",
        lead_id=post["lead_id"],
        batch_id="batch-alpha-0001",
    )
    assert passed["authorization_id"] is None
    channel.apply_decision(
        actor="human",
        decision="reject",
        scope="review_only",
        lead_id=comment_a["lead_id"],
        batch_id="batch-alpha-0001",
        reason_code="human_not_actionable",
        reason_text="Comment reads as a request for a recommendation thread.",
    )

    state = review_state(store)
    assert state["pending_review"] == 1
    assert state["passed_not_pushed"] == 1
    assert state["rejected_total"] == 3
    assert state["needs_rejudge"] == 1
    assert state["decisions_recorded"] == 2
    assert state["state_total"] == 6
    assert state["outbound_tasks"] == 0
    assert state["execution_cards"] == 0
    assert state["delivery_authorizations"] == 0
    assert state["pending_without_decision"] == [comment_b["code"]]
    assert store.decision_row(comment_b["lead_id"], comment_b["content_id"]) is None

    out = tmp_path / "export"
    result = export_both(store, out, task_id=task["task_id"])
    assert result["export_count_delta"] == 2
    assert result["csv"]["execution_card_delta"] == 0
    assert result["html"]["execution_card_delta"] == 0
    assert result["csv"]["item_keys"] == [POST1]
    assert result["html"]["item_keys"] == [POST1]

    rows = _csv_rows(out / "pipeline-export.csv")
    assert len(rows) == 1
    assert rows[0]["object_key"] == POST1
    for column in (
        "lead_ref",
        "lead_code",
        "batch_id",
        "object_type",
        "platform",
        "quote",
        "source_url",
    ):
        assert rows[0][column]
    assert rows[0]["batch_id"] == "batch-alpha-0001"
    assert rows[0]["object_type"] == "post"
    assert rows[0]["platform"] == "xiaohongshu"
    assert "packaging design is still up in the air" in rows[0]["quote"]
    assert rows[0]["source_url"].startswith("https://example.invalid/")

    document = (out / "pipeline-export.html").read_text(encoding="utf-8")
    assert document.count('class="lead"') == 1
    assert document.count('data-object-key=') == 1
    assert POST1 in document
    assert "packaging design is still up in the air" in document
    assert "We are also looking for packaging design" not in document
    assert "outsourcing packaging design right now" not in document
    assert "taking new orders" not in document
    assert "Full-time office role" not in document
    assert "<script" not in document
    assert "cdn" not in document.casefold()
    assert "offline sample" in document.casefold()

    assert export_count(store) == 2
    after = review_state(store)
    assert after["execution_cards"] == 0
    assert after["export_count"] == 2
    assert after["outbound_tasks"] == 0


def test_extended_fields_render_in_csv_and_html(tmp_path) -> None:
    text = (
        "We run our own store and need a packaging design team. "
        "City SAMPLE-CITY-A, salary 20-30K, contract engagement."
    )
    key = "xiaohongshu|post|SRC-EXT-0001"
    root, context, store, spec, task = custom(
        tmp_path,
        [
            observation(
                "obs-ext",
                "SRC-EXT-0001",
                text,
                extended={
                    "city": "SAMPLE-CITY-A",
                    "salary": "20-30K",
                    "employment_type": "contract",
                },
            )
        ],
        replies={key: judge_reply("packaging design team", "our own store")},
        directory="extended",
    )
    item = lead(store, task["task_id"], key)
    ReviewChannel(store).apply_decision(
        actor="human", decision="pass", scope="review_only", lead_id=item["lead_id"]
    )
    out = tmp_path / "extended-export"
    result = export_both(store, out, task_id=task["task_id"])
    assert result["csv"]["rows"] == 1

    rows = _csv_rows(out / "pipeline-export.csv")
    assert rows[0]["city"] == "SAMPLE-CITY-A"
    assert rows[0]["salary"] == "20-30K"
    assert rows[0]["employment_type"] == "contract"
    assert json.loads(rows[0]["extended"])["salary"] == "20-30K"
    document = (out / "pipeline-export.html").read_text(encoding="utf-8")
    assert "SAMPLE-CITY-A" in document
    assert "20-30K" in document
    assert "salary" in document


def test_safe_cell_escapes_formula_injection() -> None:
    for value in (
        "=1+1",
        "+SUM(A1)",
        "-2+3",
        "@cmd",
        "\t=1+1",
        "\r=1+1",
        "  =1+1",
    ):
        assert _safe_cell(value).startswith("'"), value
        assert _safe_cell(value).startswith("'" + value[0]) or _safe_cell(value)[1:] == value
    assert _safe_cell("ordinary text") == "ordinary text"
    assert _safe_cell("") == ""
    assert _safe_cell(None) == ""


def test_formula_and_xss_are_neutralized_in_export(tmp_path) -> None:
    text = "=packaging design team for our store and <script>alert(1)</script>"
    key = "xiaohongshu|post|SRC-XSS-0001"
    root, context, store, spec, task = custom(
        tmp_path,
        [observation("obs-xss", "SRC-XSS-0001", text, extended={"city": "SAMPLE-CITY-A"})],
        replies={key: judge_reply("packaging design")},
        directory="xss",
    )
    item = lead(store, task["task_id"], key)
    ReviewChannel(store).apply_decision(
        actor="human", decision="pass", scope="review_only", lead_id=item["lead_id"]
    )
    out = tmp_path / "xss-export"
    export_both(store, out, task_id=task["task_id"])
    rows = _csv_rows(out / "pipeline-export.csv")
    assert rows[0]["quote"].startswith("'=")
    document = (out / "pipeline-export.html").read_text(encoding="utf-8")
    assert "<script>alert" not in document
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in document


def test_review_only_replay_never_creates_an_authorization(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    result = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_only",
        lead_id=post["lead_id"],
        batch_id="batch-alpha-0001",
        target="exec_group_alpha",
        delivery_scope="im_card",
    )
    assert result["authorization_id"] is None
    replay = channel.replay(
        {
            "actor": "human",
            "decision": "pass",
            "scope": "review_only",
            "lead_id": post["lead_id"],
            "batch_id": "batch-alpha-0001",
            "target": "exec_group_alpha",
            "delivery_scope": "im_card",
        }
    )
    assert replay["authorization_id"] is None
    assert replay["idempotent"] is True
    counts = delivery_counts(store)
    assert counts["active_authorizations"] == 0
    assert counts["outbound_tasks"] == 0
    assert counts["execution_cards"] == 0
    assert store.stats()["delivery_tasks"] == 0
    assert store.stats()["table_outbox"] == 0


def test_forged_non_human_actions_are_refused(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    with pytest.raises(UnauthorizedActor):
        channel.apply_decision(
            actor="agent",
            decision="pass",
            approved=True,
            lead_id=post["lead_id"],
        )
    assert store.decision_row(post["lead_id"], post["content_id"]) is None
    with pytest.raises(HumanApprovalRequired):
        channel.apply_decision(
            actor="human",
            decision="pass",
            approved=False,
            lead_id=post["lead_id"],
        )
    with pytest.raises(UnauthorizedActor):
        authorize_delivery(
            store,
            actor="agent",
            lead_id=post["lead_id"],
            scope="im_card",
            target="exec_group_alpha",
        )
    with pytest.raises(UnauthorizedActor):
        channel.replay(
            {
                "actor": "agent",
                "decision": "pass",
                "approved": True,
                "lead_id": post["lead_id"],
            }
        )
    with pytest.raises(UnauthorizedActor):
        channel.replay(
            {
                "decision": "pass",
                "approved": True,
                "lead_id": post["lead_id"],
            }
        )
    pending = request_confirmation(
        store,
        lead_id=post["lead_id"],
        scope="im_card",
        target="exec_group_alpha",
        actor="agent",
    )
    assert pending["status"] == "pending"
    assert store.stats()["authorizations"] == 0
    assert store.stats()["delivery_tasks"] == 0


def test_conflicting_decision_is_explicit(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    channel.apply_decision(actor="human", decision="pass", lead_id=post["lead_id"])
    with pytest.raises(ReviewConflict):
        channel.apply_decision(actor="human", decision="reject", lead_id=post["lead_id"])
    decision = store.decision_row(post["lead_id"], post["content_id"])
    assert decision["decision"] == "pass"


def test_changed_revision_invalidates_the_old_authorization(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    channel.apply_decision(actor="human", decision="pass", lead_id=post["lead_id"])
    authorization = authorize_delivery(
        store,
        actor="human",
        lead_id=post["lead_id"],
        content_revision="rev-1",
        scope="im_card",
        target="exec_group_alpha",
        authorization_id="auth-rev-1",
        batch_id="batch-alpha-0001",
        message_id="MSG-REV-1",
    )
    sink = SimulatedIMCardSink()
    add_changed_revision(store, spec, task)
    current = lead(store, task["task_id"], POST1)
    assert current["content_revision"] == "rev-2"
    result = execute_delivery(store, authorization["task_ref"], sink)
    assert result["status"] == "refused"
    assert result["reason"] == "content_revision_changed"
    assert result["dispatches"] == 0
    assert sink.card_count == 0
    with pytest.raises(AuthorizationInvalid):
        authorize_delivery(
            store,
            actor="human",
            lead_id=post["lead_id"],
            content_revision="rev-1",
            scope="im_card",
            target="exec_group_alpha",
            authorization_id="auth-rev-1b",
        )
    export = export_both(store, tmp_path / "rev-export", task_id=task["task_id"])
    assert export["csv"]["rows"] == 0
    assert export["html"]["documents"] == 0


def test_no_external_credentials_are_needed(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    assert not context.secrets_path.exists()
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    channel.apply_decision(actor="human", decision="pass", lead_id=post["lead_id"])
    out = tmp_path / "no-credentials"
    export_both(store, out, task_id=task["task_id"])
    assert (out / "pipeline-export.csv").is_file()
    assert (out / "pipeline-export.html").is_file()
    assert not context.secrets_path.exists()


def test_phone_reply_is_bound_to_the_original_message(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    channel.send_review_summary(
        batch_id="batch-alpha-0001", message_id="MSG-PHONE-1"
    )
    before = store.stats()["decisions"]
    # All three entries share rev-1: a bare revision is ambiguous and writes nothing.
    with pytest.raises(AmbiguousReply):
        channel.respond(
            message_id="MSG-PHONE-1",
            batch_id="batch-alpha-0001",
            content_revision="rev-1",
            reply="Y",
        )
    # A message id from another batch is not guessed either.
    with pytest.raises(AmbiguousReply):
        channel.respond(
            message_id="MSG-PHONE-1",
            batch_id="batch-alpha-0002",
            content_revision="rev-1",
            reply="Y",
            code=post["code"],
        )
    assert store.stats()["decisions"] == before

    result = channel.respond(
        message_id="MSG-PHONE-1",
        batch_id="batch-alpha-0001",
        content_revision="rev-1",
        reply="Y",
        code=post["code"],
    )
    assert result["decision"] == "pass"
    assert result["authorization_id"] is None
    assert result["scope"] == "review_only"
    assert store.stats()["authorizations"] == 0
    assert store.stats()["delivery_tasks"] == 0

    replay = channel.respond(
        message_id="MSG-PHONE-1",
        batch_id="batch-alpha-0001",
        content_revision="rev-1",
        reply="Y",
        code=post["code"],
    )
    assert replay["idempotent"] is True
    assert replay["authorization_id"] is None
    assert store.stats()["authorizations"] == 0

    # A summary that explicitly names the target may authorize on Y.
    channel.send_review_summary(
        batch_id="batch-alpha-0001",
        task_id=task["task_id"],
        message_id="MSG-PHONE-2",
        entries=[post],
        authorization_target="exec_group_alpha",
        authorization_scope="im_card",
    )
    authorized = channel.respond(
        message_id="MSG-PHONE-2",
        batch_id="batch-alpha-0001",
        content_revision="rev-1",
        reply="Y",
        code=post["code"],
    )
    assert authorized["scope"] == "review_and_authorize"
    assert authorized["authorization_id"] is not None
    assert authorized["target"] == "exec_group_alpha"
    assert store.stats()["authorizations"] == 1
    assert store.stats()["delivery_tasks"] == 1
    assert delivery_counts(store)["execution_cards"] == 0
