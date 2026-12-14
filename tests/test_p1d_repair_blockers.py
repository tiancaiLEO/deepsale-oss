"""1D repair: permanent counterexamples for the five blockers and five hardening items.

Every case in this module reproduced a real defect on the rejected candidate
``707a333`` (an offline replay that signed a card by itself, an authorization
with no target validation, a forged ``pass`` that still sent, a CLI that created
an unregistered client, a CSV header that could be injected, ...). They were run
red before the repair and stay as regression tests.
"""

from __future__ import annotations

import csv
import json

import pytest

from c_harness import (
    DESIGN_PACK,
    load_spec,
    open_workspace,
    registry_for,
    write_pack,
)
from d_harness import (
    POST1,
    alpha,
    custom,
    custom_task,
    judge_reply,
    lead,
    observation,
)
from deepsale import cli
from deepsale import delivery as delivery_module
from deepsale.delivery import (
    authorize_delivery,
    delivery_counts,
    execute_delivery,
)
from deepsale.errors import (
    AuthorizationInvalid,
    FeedbackInvalid,
    HumanApprovalRequired,
    ReviewRejected,
    UnauthorizedActor,
)
from deepsale.export import _safe_cell, export_both
from deepsale.feedback import (
    feedback_summary,
    parse_feedback,
    record_feedback,
)
from deepsale.judge import exclusion_reason
from deepsale.models import LeadSignal, SourceLocator
from deepsale.review import ReviewChannel
from deepsale.sinks import SimulatedIMCardSink
from deepsale.sinks import table as table_module
from deepsale.sinks.table import SimulatedTableSink, TableOutbox
from deepsale.store import Store


# --- shared helpers --------------------------------------------------------


def _pass(store, item, **extra):
    return ReviewChannel(store).apply_decision(
        actor="human",
        decision="pass",
        scope="review_only",
        lead_id=item["lead_id"],
        batch_id="batch-alpha-0001",
        **extra,
    )


def _authorize(store, item, *, auth_id, target="exec_group_alpha", scope="im_card", **extra):
    return authorize_delivery(
        store,
        actor="human",
        lead_id=item["lead_id"],
        content_id=item["content_id"],
        content_revision=item["content_revision"],
        scope=scope,
        target=target,
        authorization_id=auth_id,
        **extra,
    )


def _set_actor(store, item, actor: str) -> None:
    """Forge a stored decision actor the way a legacy row or a bad import would."""
    store._connection.execute(
        "UPDATE decisions SET actor = ? WHERE lead_id = ? AND content_id = ?",
        (actor, item["lead_id"], item["content_id"]),
    )


def _cli(capsys, *args):
    code = cli.main(list(args))
    output = capsys.readouterr().out.strip()
    return code, json.loads(output) if output else None


def _csv_rows(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


# === BLOCKER-1: an offline replay may never invent a human actor ===========


def test_replay_never_invents_a_human_actor(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    exploit = {
        "decision": "pass",
        "scope": "review_and_authorize",
        "lead_id": post["lead_id"],
        "target": "exec_group_alpha",
        "delivery_scope": "im_card",
    }
    for record in (
        dict(exploit),
        {**exploit, "actor": None},
        {**exploit, "actor": ""},
        {**exploit, "actor": " "},
        {**exploit, "actor": "agent"},
        {**exploit, "actor": "AGENT"},
        {**exploit, "actor": "Human"},
    ):
        with pytest.raises(UnauthorizedActor):
            channel.replay(record)
    counts = delivery_counts(store)
    assert counts["active_authorizations"] == 0
    assert counts["outbound_tasks"] == 0
    assert counts["execution_cards"] == 0
    assert store.stats()["delivery_tasks"] == 0
    assert store.stats()["table_outbox"] == 0
    assert store.decision_row(post["lead_id"], post["content_id"]) is None

    # The same record with an explicit human actor is still replayable.
    allowed = channel.replay(
        {
            "actor": "human",
            "decision": "pass",
            "scope": "review_and_authorize",
            "lead_id": post["lead_id"],
            "target": "exec_group_alpha",
            "delivery_scope": "im_card",
            "batch_id": "batch-alpha-0001",
        }
    )
    assert allowed["authorization_id"] is not None
    assert store.stats()["delivery_tasks"] == 1


# === BLOCKER-2: authorization target/scope validation ======================


def test_review_cannot_authorize_a_blank_target(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    for target in ("", "   ", "\t", "\n ", "  \u3000 "):
        with pytest.raises(ReviewRejected):
            channel.apply_decision(
                actor="human",
                decision="pass",
                scope="review_and_authorize",
                lead_id=post["lead_id"],
                target=target,
                delivery_scope="im_card",
            )
    assert store.stats()["authorizations"] == 0
    assert store.stats()["delivery_tasks"] == 0
    assert store.stats()["table_outbox"] == 0
    assert store.decision_row(post["lead_id"], post["content_id"]) is None


def test_review_rejects_an_unknown_delivery_scope(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    for delivery_scope in ("imcard", "table", "write_table", "", "IM_CARD"):
        with pytest.raises(ReviewRejected):
            channel.apply_decision(
                actor="human",
                decision="pass",
                scope="review_and_authorize",
                lead_id=post["lead_id"],
                target="exec_group_alpha",
                delivery_scope=delivery_scope,
            )
    assert store.stats()["authorizations"] == 0
    assert store.stats()["delivery_tasks"] == 0
    assert store.stats()["table_outbox"] == 0


def test_queue_task_refuses_an_unknown_scope_explicitly(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    rogue = {
        "authorization_id": "auth-rogue-scope",
        "workspace_id": post["workspace_id"],
        "client_id": post["client_id"],
        "lead_id": post["lead_id"],
        "content_id": post["content_id"],
        "content_revision": post["content_revision"],
        "payload_hash": post["content_hash"],
        "scope": "write_sheet_only",
        "target": "exec_group_alpha",
    }
    with pytest.raises(AuthorizationInvalid):
        with store._transaction() as connection:
            delivery_module._queue_task(
                connection,
                store,
                rogue,
                message_id="MSG-ROGUE",
                batch_id="batch-alpha-0001",
            )
    assert store.stats()["delivery_tasks"] == 0
    assert store.stats()["table_outbox"] == 0


def test_explicit_blank_target_is_not_replaced_by_the_previous_authorization(
    tmp_path,
) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    issued = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_and_authorize",
        lead_id=post["lead_id"],
        target="exec_group_alpha",
        delivery_scope="im_card",
        batch_id="batch-alpha-0001",
        authorization_id="auth-anchor",
    )
    assert issued["authorization_id"] == "auth-anchor"
    for target, delivery_scope in (("", "im_card"), ("   ", "im_card")):
        with pytest.raises(ReviewRejected):
            channel.apply_decision(
                actor="human",
                decision="pass",
                scope="review_and_authorize",
                lead_id=post["lead_id"],
                target=target,
                delivery_scope=delivery_scope,
                authorization_id="auth-anchor",
            )
    for delivery_scope in ("", "table", "write_table"):
        with pytest.raises(ReviewRejected):
            channel.apply_decision(
                actor="human",
                decision="pass",
                scope="review_and_authorize",
                lead_id=post["lead_id"],
                target="exec_group_alpha",
                delivery_scope=delivery_scope,
                authorization_id="auth-anchor",
            )
    assert store.stats()["authorizations"] == 1
    assert store.stats()["delivery_tasks"] == 1
    assert store.authorization_row("auth-anchor")["target"] == "exec_group_alpha"


def test_a_review_summary_with_a_target_must_bind_its_scope(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    for target, scope in (
        ("exec_group_alpha", None),
        ("exec_group_alpha", ""),
        ("", "im_card"),
        ("   ", "write_table_only"),
        (None, "im_card"),
    ):
        with pytest.raises(AuthorizationInvalid):
            channel.send_review_summary(
                batch_id="batch-alpha-0001",
                task_id=task["task_id"],
                message_id="MSG-BAD-SUMMARY",
                entries=[post],
                authorization_target=target,
                authorization_scope=scope,
            )
    assert store.stats()["review_messages"] == 0

    # A legacy message with a target but no stored scope cannot be answered
    # into a card authorization either.
    channel.send_review_summary(
        batch_id="batch-alpha-0001",
        task_id=task["task_id"],
        message_id="MSG-LEGACY-NULL",
        entries=[post],
    )
    store._connection.execute(
        "UPDATE review_messages SET authorization_target = 'exec_group_alpha', "
        "authorization_scope = NULL WHERE message_id = 'MSG-LEGACY-NULL'"
    )
    with pytest.raises(ReviewRejected):
        channel.respond(
            message_id="MSG-LEGACY-NULL",
            batch_id="batch-alpha-0001",
            content_revision="rev-1",
            reply="Y",
            code=post["code"],
        )
    assert store.stats()["authorizations"] == 0
    assert store.stats()["delivery_tasks"] == 0


def test_deliver_send_requires_a_human_actor(tmp_path, capsys) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    _pass(store, post)
    authorization = _authorize(store, post, auth_id="auth-send-actor")
    store.close()
    for actor in ("", "agent"):
        code, output = _cli(
            capsys,
            "--root",
            str(root),
            "--mode",
            "agency",
            "--client",
            "client_alpha",
            "deliver",
            "--action",
            "send",
            "--task-ref",
            authorization["task_ref"],
            "--actor",
            actor,
        )
        assert code == 2
        assert output["error"] == "unauthorized_actor"
    reopened = Store.open(context)
    try:
        assert reopened.delivery_task_row(authorization["task_ref"])["status"] == "pending"
        assert reopened.stats()["deliveries"] == 0
    finally:
        reopened.close()


def test_authorization_stores_the_normalized_target(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    result = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_and_authorize",
        lead_id=post["lead_id"],
        target="  exec_group_alpha  ",
        delivery_scope="im_card",
        batch_id="batch-alpha-0001",
    )
    assert result["target"] == "exec_group_alpha"
    assert store.delivery_task_row(result["task_ref"])["target"] == "exec_group_alpha"


# === BLOCKER-3: actor, scope and payload hash are re-verified ==============


def test_a_non_human_pass_cannot_be_exported_authorized_or_sent(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    _pass(store, post)
    _set_actor(store, post, "agent")

    export = export_both(store, tmp_path / "agent-pass-export", task_id=task["task_id"])
    assert export["csv"]["rows"] == 0
    assert export["html"]["documents"] == 0

    with pytest.raises(HumanApprovalRequired):
        _authorize(store, post, auth_id="auth-agent-pass")
    assert store.stats()["authorizations"] == 0
    assert store.stats()["delivery_tasks"] == 0

    _set_actor(store, post, "human")
    authorization = _authorize(
        store, post, auth_id="auth-agent-pass", message_id="MSG-AGENT-PASS"
    )
    _set_actor(store, post, "agent")
    sink = SimulatedIMCardSink()
    outcome = execute_delivery(store, authorization["task_ref"], sink)
    assert outcome["status"] == "refused"
    assert outcome["reason"] == "human_pass_missing"
    assert outcome["dispatches"] == 0
    assert sink.attempts == 0
    assert delivery_counts(store)["execution_cards"] == 0


def test_send_refuses_a_non_human_authorization(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    _pass(store, post)
    authorization = _authorize(store, post, auth_id="auth-not-human")
    store._connection.execute(
        "UPDATE authorizations SET actor = 'agent' WHERE authorization_id = 'auth-not-human'"
    )
    sink = SimulatedIMCardSink()
    refused = execute_delivery(store, authorization["task_ref"], sink)
    assert refused["status"] == "refused"
    assert refused["reason"] == "authorization_not_human"
    assert refused["dispatches"] == 0
    assert sink.attempts == 0
    assert delivery_counts(store)["successful_deliveries"] == 0


def test_send_refuses_a_non_card_authorization(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    _pass(store, post)
    authorization = _authorize(store, post, auth_id="auth-not-card")
    # Both records are rewritten so only the explicit scope check can catch it.
    store._connection.execute(
        "UPDATE authorizations SET scope = 'write_table_only' "
        "WHERE authorization_id = 'auth-not-card'"
    )
    store._connection.execute(
        "UPDATE delivery_tasks SET scope = 'write_table_only' WHERE delivery_task_id = ?",
        (authorization["task_id"],),
    )
    sink = SimulatedIMCardSink()
    refused = execute_delivery(store, authorization["task_ref"], sink)
    assert refused["status"] == "refused"
    assert refused["reason"] == "authorization_scope_mismatch"
    assert refused["dispatches"] == 0
    assert sink.attempts == 0


def test_send_recomputes_the_payload_from_the_stored_content(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    _pass(store, post)
    authorization = _authorize(store, post, auth_id="auth-tampered")
    store._connection.execute(
        "UPDATE contents SET text = ? WHERE content_id = ?",
        ("tampered after the authorization", post["content_id"]),
    )
    sink = SimulatedIMCardSink()
    refused = execute_delivery(store, authorization["task_ref"], sink)
    assert refused["status"] == "refused"
    assert refused["reason"] == "payload_hash_mismatch"
    assert refused["dispatches"] == 0
    assert sink.attempts == 0
    assert delivery_counts(store)["successful_deliveries"] == 0


def _table_case(tmp_path, name):
    root, context, store, spec, task, data = alpha(tmp_path / name)
    post = lead(store, task["task_id"], POST1)
    _pass(store, post)
    authorization = _authorize(
        store,
        post,
        auth_id="auth-table-%s" % name,
        target="customer_sheet_alpha",
        scope="write_table_only",
    )
    return store, post, authorization, TableOutbox(store)


def test_table_outbox_refuses_a_non_human_pass(tmp_path) -> None:
    store, post, authorization, outbox = _table_case(tmp_path, "table-agent-pass")
    _set_actor(store, post, "agent")
    sink = SimulatedTableSink()
    summary = outbox.flush(sink)
    assert summary["refused"] == 1
    assert summary["written"] == 0
    assert outbox.rows()[0]["status"] == "blocked"
    assert sink.row_count == 0


def test_table_outbox_refuses_a_non_human_authorization(tmp_path) -> None:
    store, post, authorization, outbox = _table_case(tmp_path, "table-agent-auth")
    store._connection.execute(
        "UPDATE authorizations SET actor = 'agent' WHERE authorization_id = ?",
        (authorization["authorization_id"],),
    )
    sink = SimulatedTableSink()
    summary = outbox.flush(sink)
    assert summary["refused"] == 1
    assert sink.row_count == 0


def test_table_outbox_recomputes_the_payload_from_the_stored_content(tmp_path) -> None:
    store, post, authorization, outbox = _table_case(tmp_path, "table-tampered")
    store._connection.execute(
        "UPDATE contents SET extended_json = ? WHERE content_id = ?",
        ('{"city": "SAMPLE-CITY-A", "salary": "TAMPERED"}', post["content_id"]),
    )
    sink = SimulatedTableSink()
    summary = outbox.flush(sink)
    assert summary["refused"] == 1
    assert sink.row_count == 0
    assert outbox.rows()[0]["status"] == "blocked"


def test_table_outbox_rechecks_lead_client_ownership(tmp_path) -> None:
    store, post, authorization, outbox = _table_case(tmp_path, "table-lead-client")
    store._connection.execute(
        "UPDATE leads SET client = 'client_beta' WHERE lead_id = ?", (post["lead_id"],)
    )
    sink = SimulatedTableSink()
    summary = outbox.flush(sink)
    assert summary["refused"] == 1
    assert sink.row_count == 0


def test_table_outbox_rechecks_row_client_ownership(tmp_path) -> None:
    store, post, authorization, outbox = _table_case(tmp_path, "table-row-client")
    # The authorization and the row agree, so only the workspace owner can refuse.
    store._connection.execute(
        "UPDATE authorizations SET client_id = 'client_beta' WHERE authorization_id = ?",
        (authorization["authorization_id"],),
    )
    store._connection.execute("UPDATE table_outbox SET client_id = 'client_beta'")
    sink = SimulatedTableSink()
    summary = outbox.flush(sink)
    assert summary["refused"] == 1
    assert sink.row_count == 0


def test_table_outbox_rechecks_lead_workspace_ownership(tmp_path) -> None:
    store, post, authorization, outbox = _table_case(tmp_path, "table-lead-workspace")
    store._connection.execute("UPDATE tasks SET workspace_id = 'beta'")
    sink = SimulatedTableSink()
    summary = outbox.flush(sink)
    assert summary["refused"] == 1
    assert sink.row_count == 0


# === BLOCKER-4: CLI client registry, empty actor and --task ================


def test_agency_cli_refuses_an_unregistered_client_and_creates_nothing(tmp_path, capsys) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    store.close()

    def snapshot():
        return sorted(path.relative_to(root).as_posix() for path in root.rglob("*"))

    before = snapshot()
    code, output = _cli(
        capsys,
        "--root",
        str(root),
        "--mode",
        "agency",
        "--client",
        "rogue_unregistered",
        "status",
    )
    assert code == 2
    assert output["ok"] is False
    assert snapshot() == before
    assert not (root / "workspaces" / "clients" / "rogue_unregistered").exists()
    assert not list(root.rglob("rogue_unregistered*"))


def test_deliver_refuses_an_empty_actor(tmp_path, capsys) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    store.close()
    code, output = _cli(
        capsys,
        "--root",
        str(root),
        "--mode",
        "agency",
        "--client",
        "client_alpha",
        "deliver",
        "--action",
        "authorize",
        "--code",
        "DS-000001",
        "--target",
        "exec_group_alpha",
        "--scope",
        "im_card",
        "--actor",
        "",
    )
    assert code == 2
    assert output["error"] == "unauthorized_actor"
    reopened = Store.open(context)
    try:
        assert reopened.stats()["authorizations"] == 0
        assert reopened.stats()["delivery_tasks"] == 0
        assert reopened.stats()["decisions"] == 0
    finally:
        reopened.close()

    code, output = _cli(
        capsys,
        "--root",
        str(root),
        "--mode",
        "agency",
        "--client",
        "client_alpha",
        "review",
        "--code",
        "DS-000001",
        "--decision",
        "pass",
        "--actor",
        "",
    )
    assert code == 2
    assert output["error"] == "unauthorized_actor"

    code, output = _cli(
        capsys,
        "--root",
        str(root),
        "--mode",
        "agency",
        "--client",
        "client_alpha",
        "deliver",
        "--action",
        "revoke",
        "--auth-id",
        "auth-does-not-exist",
        "--actor",
        "",
    )
    assert code == 2
    assert output["error"] == "unauthorized_actor"


def test_code_and_task_must_agree(tmp_path, capsys) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    store.close()
    code, output = _cli(
        capsys,
        "--root",
        str(root),
        "--mode",
        "agency",
        "--client",
        "client_alpha",
        "--task",
        "task-beta-design",
        "review",
        "--code",
        "DS-000001",
        "--decision",
        "pass",
    )
    assert code == 2
    assert output["error"] == "review_rejected"
    assert "task_mismatch" in output["detail"]
    reopened = Store.open(context)
    try:
        assert reopened.stats()["decisions"] == 0
    finally:
        reopened.close()


# === BLOCKER-5: CSV header injection and standard-column hijack ============


def test_csv_headers_are_sanitized_and_standard_columns_win(tmp_path) -> None:
    text = "We run our own store and need a packaging design team right now."
    key = "xiaohongshu|post|SRC-EXT-HIJACK"
    root, context, store, spec, task = custom(
        tmp_path,
        [
            observation(
                "obs-hijack",
                "SRC-EXT-HIJACK",
                text,
                extended={
                    "=1+1": "formula-header",
                    "@cmd": "at-header",
                    "source_url": "https://evil.invalid/hijack",
                    "quote": "hijacked quote",
                    "lead_ref": "HIJACKED-REF",
                    "extended": "shadow-the-blob",
                },
            )
        ],
        replies={key: judge_reply("packaging design team", "our own store")},
        directory="hijack",
    )
    item = lead(store, task["task_id"], key)
    ReviewChannel(store).apply_decision(
        actor="human", decision="pass", scope="review_only", lead_id=item["lead_id"]
    )
    out = tmp_path / "hijack-export"
    result = export_both(store, out, task_id=task["task_id"])
    assert result["csv"]["rows"] == 1

    with (out / "pipeline-export.csv").open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
    assert header
    assert all(not cell.startswith(("=", "+", "-", "@", "\t", "\r", "\n")) for cell in header)
    assert "'=1+1" in header
    assert "'@cmd" in header
    assert header.count("extended") == 1

    rows = _csv_rows(out / "pipeline-export.csv")
    assert len(rows) == 1
    assert rows[0]["source_url"] == item["source_url"]
    assert rows[0]["source_url"] != "https://evil.invalid/hijack"
    assert rows[0]["quote"] == item["text"]
    assert rows[0]["lead_ref"] == item["code"]
    assert json.loads(rows[0]["extended"])["quote"] == "hijacked quote"
    assert json.loads(rows[0]["extended"])["extended"] == "shadow-the-blob"


def test_safe_cell_sees_past_invisible_prefixes() -> None:
    for value in (
        "\x00=1+1",
        "\u200b=1+1",
        "\ufeff+SUM(A1)",
        "\u200b\u2060@cmd",
    ):
        assert _safe_cell(value).startswith("'"), repr(value)
    assert _safe_cell("ordinary text") == "ordinary text"


# === HARDENING 1: a negated deal is never a deal ===========================


@pytest.mark.parametrize(
    "reply",
    [
        "未成单",
        "没成单",
        "没有成单",
        "未成交",
        "没成交",
        "没有成交",
        "尚未成交",
        "还没成单",
        "未签单",
        "no deal",
        "no deals",
        "not a deal",
        "not_a_deal",
        "no_deal",
        "NOT A DEAL",
    ],
)
def test_a_negated_deal_reply_is_not_a_deal(reply) -> None:
    with pytest.raises(FeedbackInvalid):
        parse_feedback(reply)


def test_positive_and_non_deal_replies_still_parse() -> None:
    for reply in ("已成单", "已成交", "成交", "签单", "已签约", "deal", "D", "d"):
        assert parse_feedback(reply)["state"] == "deal", reply
    assert parse_feedback("未联系")["state"] == "not_contacted"
    assert parse_feedback("没有联系")["state"] == "not_contacted"
    assert parse_feedback("B")["state"] == "not_contacted"
    assert parse_feedback("不感兴趣")["state"] == "not_interested"
    assert parse_feedback("没兴趣")["state"] == "not_interested"
    assert parse_feedback("not interested")["state"] == "not_interested"
    assert parse_feedback("已联系")["state"] == "contacted"
    assert parse_feedback("A")["state"] == "contacted"


def test_a_negated_deal_is_never_recorded_as_a_deal(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    _pass(store, post)
    authorization = _authorize(store, post, auth_id="auth-negated", message_id="MSG-NEGATED")
    delivery = execute_delivery(store, authorization["task_ref"], SimulatedIMCardSink())
    assert delivery["status"] == "delivered"
    with pytest.raises(FeedbackInvalid):
        record_feedback(
            store,
            delivery_id=delivery["delivery_id"],
            reply="没有成交",
            original_message_id="MSG-NEGATED",
            batch_id="batch-alpha-0001",
            content_revision="rev-1",
        )
    summary = feedback_summary(store)
    assert summary["deals"] == 0
    assert summary["feedback_rows"] == 0


# === HARDENING 2: a second authorization for another target ================


def test_a_second_authorization_for_another_target_or_scope_is_not_a_conflict(
    tmp_path,
) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)

    table = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_and_authorize",
        lead_id=post["lead_id"],
        target="customer_sheet_alpha",
        delivery_scope="write_table_only",
        batch_id="batch-alpha-0001",
    )
    assert table["delivery_scope"] == "write_table_only"
    card = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_and_authorize",
        lead_id=post["lead_id"],
        target="exec_group_alpha",
        delivery_scope="im_card",
        batch_id="batch-alpha-0001",
    )
    assert card["authorization_id"] != table["authorization_id"]
    assert store.stats()["authorizations"] == 2
    assert store.stats()["table_outbox"] == 1
    assert store.stats()["delivery_tasks"] == 1

    # Repeating the same target/scope reuses that authorization instead of adding one.
    replay = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_and_authorize",
        lead_id=post["lead_id"],
        target="exec_group_alpha",
        delivery_scope="im_card",
    )
    assert replay["authorization_id"] == card["authorization_id"]
    assert store.stats()["authorizations"] == 2
    assert store.stats()["delivery_tasks"] == 1
    assert store.stats()["table_outbox"] == 1

    # Re-authorizing the older queue is idempotent too, even though the decision
    # now points at the card authorization.
    table_again = channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_and_authorize",
        lead_id=post["lead_id"],
        target="customer_sheet_alpha",
        delivery_scope="write_table_only",
    )
    assert table_again["authorization_id"] == table["authorization_id"]
    assert store.stats()["authorizations"] == 2
    assert store.stats()["table_outbox"] == 1


# === HARDENING 3: the authorization keeps the message it came from =========


def test_respond_persists_the_message_id_on_the_authorization(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], POST1)
    channel.send_review_summary(
        batch_id="batch-alpha-0001",
        task_id=task["task_id"],
        message_id="MSG-PHONE-9",
        entries=[post],
        authorization_target="exec_group_alpha",
        authorization_scope="im_card",
    )
    authorized = channel.respond(
        message_id="MSG-PHONE-9",
        batch_id="batch-alpha-0001",
        content_revision="rev-1",
        reply="Y",
        code=post["code"],
    )
    assert authorized["scope"] == "review_and_authorize"
    row = store.authorization_row(authorized["authorization_id"])
    assert row is not None
    assert row["message_id"] == "MSG-PHONE-9"
    task_row = store.delivery_task_row(authorized["task_ref"])
    assert task_row["message_id"] == "MSG-PHONE-9"


# === HARDENING 4: claim and validate share one transaction =================


def test_table_outbox_claim_and_validate_share_one_transaction(tmp_path, monkeypatch) -> None:
    store, post, authorization, outbox = _table_case(tmp_path, "table-atomic")
    sink = SimulatedTableSink()

    def boom(*args, **kwargs):
        raise RuntimeError("validation exploded")

    monkeypatch.setattr(table_module.TableOutbox, "_validate", boom)
    with pytest.raises(RuntimeError):
        outbox.flush(sink)
    # A rolled-back claim leaves the row retryable instead of parked in `sending`.
    assert outbox.rows()[0]["status"] == "pending"
    assert sink.row_count == 0

    monkeypatch.undo()
    summary = outbox.flush(sink)
    assert summary["written"] == 1
    assert sink.row_count == 1
    assert outbox.rows()[0]["status"] == "sent"


# === HARDENING 5: every counter claim is matched against the exclusions ====


def _spec_with_exclusions(tmp_path, exclusions, name):
    root = tmp_path / name
    context = open_workspace(root)
    write_pack(context, DESIGN_PACK)
    task = custom_task(task_id="task-counter", workspace_id="alpha", client_id="client_alpha")
    task["exclude_signals"] = list(exclusions)
    pack = registry_for(context).load("design", "0.1.0")
    spec = load_spec(task, pack)
    assert spec.exclude_signals == tuple(exclusions)
    return spec


def _counter_packet(first: str, second: str) -> dict:
    return {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "buyer_identity",
                "value": first,
                "quote": "first counter claim",
                "status": "VERIFIED",
            },
            {
                "claim_id": "c2",
                "kind": "buyer_identity",
                "value": second,
                "quote": "second counter claim",
                "status": "VERIFIED",
            },
            {
                "claim_id": "c3",
                "kind": "need_evidence",
                "value": "packaging_design_outsource",
                "quote": "need a design team",
                "status": "VERIFIED",
            },
        ],
        "unknowns": [],
        "region_basis": "unknown",
    }


def _counter_signal() -> LeadSignal:
    return LeadSignal(
        locator=SourceLocator("xiaohongshu", "post", "SRC-COUNTER-2"),
        canonical_url="https://example.invalid/xhs/post/SRC-COUNTER-2",
        text="We are outsourcing packaging design and need a design team.",
        author_id="sample_author",
        author_display="SAMPLE AUTHOR",
        published_at="2026-12-10T10:00:00+08:00",
        observed_at="2026-12-13T08:00:00+08:00",
        city="SAMPLE-CITY-A",
        parent_stable_source_id=None,
        extended={},
        driver_id="sim-x",
        observation_id="obs-x2",
    )


def test_a_later_counter_claim_still_matches_the_task_exclusion(tmp_path) -> None:
    spec = _spec_with_exclusions(tmp_path, ["full_time_onsite_employment"], "counter-late")
    packet = _counter_packet("seller", "employer")
    reason = exclusion_reason(_counter_signal(), spec, packet)
    assert reason is not None
    assert reason[0] == "fulltime_onsite_position"


def test_the_first_counter_claim_does_not_mask_a_later_one(tmp_path) -> None:
    spec = _spec_with_exclusions(tmp_path, ["seller_self_promotion"], "counter-masked")
    packet = _counter_packet("employer", "seller")
    reason = exclusion_reason(_counter_signal(), spec, packet)
    assert reason is not None
    assert reason[0] == "seller_self_promotion"
