"""Human review: decisions, message binding and replay-safe actions.

Every decision is an explicit human action for one still-current content
revision. A pass with ``scope="review_only"`` records the review and nothing
else: no authorization, no outbound task and no execution card, even when an
offline queue replays the same record. Only a separate
``scope="review_and_authorize"`` action, with a target and delivery scope, may
create the authorization and its pending outbound task in the same transaction.

A summary sent to a phone persists its workspace, message id, batch id and
ordered entries. A late reply is resolved only through that exact tuple. It is
never guessed from the latest batch, a duplicate title or the client currently
selected in the UI; an ambiguous reply returns a re-selection request and writes
nothing.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime

from .delivery import (
    AUTHORIZATION_SCOPES,
    HUMAN,
    _authorization_row,
    _authorize_in_transaction,
    _content_row,
    _decision_row,
    _lead_row,
    delivery_counts,
    require_human,
    revision_label,
)
from .errors import (
    AmbiguousReply,
    AuthorizationInvalid,
    ReviewConflict,
    ReviewRejected,
    WorkspaceMismatch,
)

REVIEW_ONLY = "review_only"
REVIEW_AND_AUTHORIZE = "review_and_authorize"
REVIEW_SCOPES = (REVIEW_ONLY, REVIEW_AND_AUTHORIZE)
_DECISION_ALIASES = {
    "pass": "pass",
    "approved": "pass",
    "approve": "pass",
    "reject": "reject",
    "rejected": "reject",
}
_YES = frozenset({"y", "yes", "pass", "approve", "approved", "通过"})
_NO = frozenset({"n", "no", "reject", "rejected", "拒绝", "不通过"})


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def normalize_decision(value: str) -> str:
    if not isinstance(value, str) or value.strip().lower() not in _DECISION_ALIASES:
        raise ReviewRejected("decision_invalid")
    return _DECISION_ALIASES[value.strip().lower()]


def _normalize_scope(value: str) -> str:
    if value not in REVIEW_SCOPES:
        raise ReviewRejected("review_scope_invalid")
    return value


def _reply_decision(reply) -> str:
    if not isinstance(reply, str):
        raise AmbiguousReply("reply_invalid")
    folded = reply.strip().casefold()
    if folded in _YES:
        return "pass"
    if folded in _NO:
        return "reject"
    raise AmbiguousReply("reply_unrecognized")


def _resolve_lead_id(connection, *, lead_id=None, code=None, object_key=None, task_id=None):
    if lead_id is not None:
        return int(lead_id)
    if code is not None:
        row = connection.execute(
            "SELECT lead_id FROM leads WHERE code = ?", (code,)
        ).fetchone()
        return int(row["lead_id"]) if row is not None else None
    if object_key is not None:
        if task_id is None:
            raise ReviewRejected("task_required_for_object_key")
        parts = str(object_key).split("|")
        if len(parts) != 3:
            raise ReviewRejected("object_key_malformed")
        row = connection.execute(
            "SELECT l.lead_id FROM leads l JOIN sources s USING(source_id) "
            "WHERE l.task_id = ? AND s.platform = ? AND s.object_type = ? AND s.stable_source_id = ?",
            (task_id, parts[0], parts[1], parts[2]),
        ).fetchone()
        return int(row["lead_id"]) if row is not None else None
    return None


def _batch_contains(connection, lead: dict, batch_id: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM batches b JOIN observations o ON o.batch_id = b.batch_id "
        "WHERE b.batch_id = ? AND b.task_id = ? AND b.client = ? AND b.workspace_id = ? "
        "AND o.source_id = ? AND o.content_id = ? LIMIT 1",
        (
            batch_id,
            lead["task_id"],
            lead["client"],
            lead["workspace_id"],
            lead["source_id"],
            int(lead["content_id"]),
        ),
    ).fetchone()
    return row is not None


def _entry(store, lead: dict) -> dict:
    return {
        "code": lead["code"],
        "lead_id": lead["lead_id"],
        "content_id": lead["content_id"],
        "content_revision": lead["content_revision"],
        "revision": lead["content_revision"],
        "object_key": lead["object_key"],
        "quote": lead["quote"],
        "platform": lead["platform"],
        "object_type": lead["object_type"],
        "batch_id": store.matching_batch_for_lead(
            int(lead["lead_id"]), int(lead["content_id"])
        ),
        "workspace_id": lead["workspace_id"],
    }


def pending_entries(store, *, task_id: str | None = None, batch_id: str | None = None) -> list[dict]:
    """Current-revision leads still waiting for a human decision."""
    query = (
        "SELECT l.lead_id, l.content_id, l.code, l.task_id, l.client, l.source_id, "
        "l.first_batch_id, t.workspace_id, "
        "s.platform, s.object_type, s.stable_source_id, s.canonical_url, s.source_url, "
        "s.parent_stable_source_id, s.author_id, s.author_display, "
        "c.revision, c.content_hash, c.text, c.city, c.published_at, c.observed_at, "
        "c.extended_json "
        "FROM leads l JOIN tasks t ON t.task_id = l.task_id "
        "JOIN sources s ON s.source_id = l.source_id "
        "JOIN contents c ON c.content_id = l.content_id "
        "WHERE (? IS NULL OR l.task_id = ?) "
        "AND (? IS NULL OR EXISTS (SELECT 1 FROM observations o WHERE o.batch_id = ? "
        "AND o.source_id = l.source_id)) "
        "AND NOT EXISTS (SELECT 1 FROM decisions d WHERE d.lead_id = l.lead_id "
        "AND d.content_id = l.content_id) "
        "AND COALESCE((SELECT j.disposition FROM judgments j WHERE j.lead_id = l.lead_id "
        "AND j.content_id = l.content_id ORDER BY j.judgment_id DESC LIMIT 1), '') "
        "= 'pending_review' "
        "ORDER BY l.lead_id"
    )
    rows = store._connection.execute(
        query, (task_id, task_id, batch_id, batch_id)
    ).fetchall()
    entries = []
    for row in rows:
        document = store._lead_document(row)
        entries.append(_entry(store, document))
    return entries


class ReviewChannel:
    """The single human review entry used by the sidebar, CLI and phone reply."""

    def __init__(self, store) -> None:
        self.store = store

    # --- summaries and exact reply attribution ---------------------------

    def send_review_summary(
        self,
        *,
        batch_id: str,
        task_id: str | None = None,
        message_id: str | None = None,
        entries: list[dict] | None = None,
        authorization_target: str | None = None,
        authorization_scope: str | None = None,
        actor: str = "operator",
    ) -> dict:
        """Persist the message and the exact ordered entries it names."""
        chosen = entries if entries is not None else pending_entries(
            self.store, task_id=task_id, batch_id=batch_id
        )
        if not chosen:
            raise ReviewRejected("summary_has_no_pending_entries")
        normalized = []
        lead_workspace = None
        for entry in chosen:
            if isinstance(entry, (tuple, list)):
                if len(entry) != 4:
                    raise ReviewRejected("summary_entry_malformed")
                entry = {
                    "code": entry[0],
                    "lead_id": entry[1],
                    "content_id": entry[2],
                    "content_revision": entry[3],
                }
            lead_id = _resolve_lead_id(
                self.store._connection,
                lead_id=entry.get("lead_id"),
                code=entry.get("code"),
                object_key=entry.get("object_key"),
                task_id=task_id or entry.get("task_id"),
            )
            if lead_id is None:
                raise ReviewRejected("summary_entry_unknown")
            lead = self.store.lead_context(lead_id)
            if lead is None:
                raise ReviewRejected("summary_entry_unknown")
            if lead_workspace is None:
                lead_workspace = lead["workspace_id"]
            elif lead_workspace != lead["workspace_id"]:
                raise WorkspaceMismatch("summary_mixes_workspaces")
            if entry.get("content_revision") not in (None, lead["content_revision"]):
                raise ReviewRejected("summary_revision_stale")
            normalized.append(_entry(self.store, lead))
        if authorization_target is None:
            # A queue with nowhere to go could never be authorized.
            if authorization_scope is not None:
                raise AuthorizationInvalid("authorization_target_missing")
        else:
            # A target with no scope would leave the reply path to invent one.
            if not isinstance(authorization_target, str) or not authorization_target.strip():
                raise AuthorizationInvalid("target_missing")
            if authorization_scope not in AUTHORIZATION_SCOPES:
                raise AuthorizationInvalid("authorization_scope_invalid")
            authorization_target = authorization_target.strip()
        chosen_message = message_id or ("MSG-%s" % uuid.uuid4().hex)
        document = {
            "workspace_id": lead_workspace,
            "client_id": self.store.context.client,
            "message_id": chosen_message,
            "batch_id": batch_id,
            "entries": normalized,
            "authorization_target": authorization_target,
            "authorization_scope": authorization_scope,
            "created_by": actor,
        }
        with self.store._transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM review_messages WHERE workspace_id = ? AND message_id = ?",
                (lead_workspace, chosen_message),
            ).fetchone()
            if existing is not None:
                if existing["batch_id"] != batch_id or json.loads(
                    existing["ordered_entries_json"]
                ) != normalized:
                    raise ReviewConflict("review_message_conflict")
                return {
                    "message_id": chosen_message,
                    "workspace_id": lead_workspace,
                    "client_id": self.store.context.client,
                    "batch_id": batch_id,
                    "entries": normalized,
                    "created": False,
                }
            connection.execute(
                "INSERT INTO review_messages(workspace_id, client_id, message_id, batch_id, "
                "ordered_entries_json, authorization_target, authorization_scope, created_by, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    lead_workspace,
                    self.store.context.client,
                    chosen_message,
                    batch_id,
                    json.dumps(normalized, ensure_ascii=False, sort_keys=True),
                    authorization_target,
                    authorization_scope,
                    actor,
                    now(),
                ),
            )
        return {**document, "created": True}

    def respond(
        self,
        *,
        message_id: str | None = None,
        batch_id: str,
        content_revision,
        reply: str,
        code: str | None = None,
        actor: str | None = HUMAN,
        approved=None,
        original_message_id: str | None = None,
        workspace_id: str | None = None,
    ) -> dict:
        """Resolve a phone/late reply only through its original message binding."""
        require_human(actor, approved=approved)
        chosen_message = message_id or original_message_id
        if not chosen_message:
            raise AmbiguousReply("message_not_found_for_this_client")
        rows = self.store._connection.execute(
            "SELECT * FROM review_messages WHERE message_id = ? AND client_id = ?",
            (chosen_message, self.store.context.client),
        ).fetchall()
        if workspace_id is not None:
            rows = [row for row in rows if row["workspace_id"] == workspace_id]
        if len(rows) != 1:
            raise AmbiguousReply("message_not_found_for_this_client")
        message = rows[0]
        if message["batch_id"] != batch_id:
            raise AmbiguousReply("batch_does_not_match_message")
        label = revision_label(content_revision)
        entries = json.loads(message["ordered_entries_json"])
        candidates = [entry for entry in entries if entry.get("content_revision") == label]
        if code is not None:
            candidates = [entry for entry in candidates if entry.get("code") == code]
        if len(candidates) != 1:
            raise AmbiguousReply(
                "reply_needs_reselection"
                if candidates
                else "entry_not_in_message_or_revision"
            )
        entry = candidates[0]
        decision = _reply_decision(reply)
        target = message["authorization_target"] if decision == "pass" else None
        if target is not None:
            # A reply may only act on a target and queue the human saw together.
            if not str(target).strip():
                raise ReviewRejected("authorization_target_missing")
            if message["authorization_scope"] not in AUTHORIZATION_SCOPES:
                raise ReviewRejected("delivery_scope_missing")
        scope = REVIEW_AND_AUTHORIZE if target else REVIEW_ONLY
        result = self.apply_decision(
            actor=actor,
            decision=decision,
            scope=scope,
            lead_id=entry["lead_id"],
            content_id=entry["content_id"],
            content_revision=entry["content_revision"],
            batch_id=message["batch_id"],
            target=target,
            delivery_scope=message["authorization_scope"],
            message_id=chosen_message,
        )
        return {
            "message_id": chosen_message,
            "batch_id": batch_id,
            "content_revision": entry["content_revision"],
            "entry": entry,
            **result,
        }

    # --- the decision itself ---------------------------------------------

    def apply_decision(
        self,
        *,
        actor: str | None = None,
        decision: str,
        scope: str = REVIEW_ONLY,
        approved=None,
        lead_id: int | None = None,
        code: str | None = None,
        object_key: str | None = None,
        task_id: str | None = None,
        content_id: int | None = None,
        content_revision=None,
        batch_id: str | None = None,
        target: str | None = None,
        delivery_scope: str | None = None,
        authorization_id: str | None = None,
        payload_hash: str | None = None,
        reason_code: str | None = None,
        reason_text: str | None = None,
        decision_ref: str | None = None,
        message_id: str | None = None,
    ) -> dict:
        require_human(actor, approved=approved)
        chosen_decision = normalize_decision(decision)
        chosen_scope = _normalize_scope(scope)
        if chosen_scope == REVIEW_AND_AUTHORIZE and chosen_decision != "pass":
            raise ReviewRejected("authorization_requires_a_pass")
        with self.store._transaction() as connection:
            chosen_lead_id = _resolve_lead_id(
                connection,
                lead_id=lead_id,
                code=code,
                object_key=object_key,
                task_id=task_id,
            )
            if chosen_lead_id is None:
                raise ReviewRejected("lead_missing")
            lead = _lead_row(connection, chosen_lead_id)
            if lead is None:
                raise ReviewRejected("lead_missing")
            if content_id is not None and int(content_id) != int(lead["content_id"]):
                raise ReviewRejected("content_revision_stale")
            current_label = revision_label(int(lead["revision"]))
            if content_revision is not None and revision_label(content_revision) != current_label:
                raise ReviewRejected("content_revision_stale")
            if batch_id is not None:
                if not _batch_contains(connection, lead, batch_id):
                    raise ReviewRejected("batch_not_associated_with_lead")
                chosen_batch = batch_id
            else:
                # Bind the actual observation batch for the current revision
                # inside this transaction; never fall back to first_batch_id.
                chosen_batch = self.store.matching_batch_for_lead(
                    chosen_lead_id, int(lead["content_id"]), connection=connection
                )
            existing = _decision_row(
                connection, chosen_lead_id, int(lead["content_id"])
            )
            if (
                existing is not None
                and existing["batch_id"]
                and _batch_contains(connection, lead, existing["batch_id"])
            ):
                # A persisted batch that still holds this exact task/source/
                # content is the stable origin for every later delivery/export.
                chosen_batch = existing["batch_id"]
            if existing is not None and existing["decision"] != chosen_decision:
                raise ReviewConflict(
                    "decision_conflict: existing=%s requested=%s"
                    % (existing["decision"], chosen_decision)
                )
            if (
                existing is not None
                and existing["decision"] == chosen_decision
                and chosen_scope == REVIEW_ONLY
            ):
                if existing["batch_id"] != chosen_batch and chosen_batch is not None:
                    connection.execute(
                        "UPDATE decisions SET batch_id = ? "
                        "WHERE lead_id = ? AND content_id = ?",
                        (chosen_batch, chosen_lead_id, int(lead["content_id"])),
                    )
                return {
                    "lead_id": chosen_lead_id,
                    "content_id": int(lead["content_id"]),
                    "content_revision": current_label,
                    "decision": chosen_decision,
                    "scope": existing["scope"] or REVIEW_ONLY,
                    "authorization_id": None,
                    "batch_id": chosen_batch,
                    "created": False,
                    "idempotent": True,
                }
            if existing is None:
                connection.execute(
                    "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at, "
                    "scope, actor, reason_code, reason_text, batch_id, content_revision, "
                    "decision_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        chosen_lead_id,
                        int(lead["content_id"]),
                        chosen_decision,
                        reason_text,
                        now(),
                        chosen_scope,
                        HUMAN,
                        reason_code,
                        reason_text,
                        chosen_batch,
                        current_label,
                        decision_ref,
                    ),
                )
            else:
                connection.execute(
                    "UPDATE decisions SET scope = ?, actor = ?, reason_code = ?, "
                    "reason_text = ?, batch_id = ?, decision_ref = ? "
                    "WHERE lead_id = ? AND content_id = ?",
                    (
                        chosen_scope,
                        HUMAN,
                        reason_code,
                        reason_text,
                        chosen_batch,
                        decision_ref,
                        chosen_lead_id,
                        int(lead["content_id"]),
                    ),
                )
            result = {
                "lead_id": chosen_lead_id,
                "content_id": int(lead["content_id"]),
                "content_revision": current_label,
                "decision": chosen_decision,
                "scope": chosen_scope,
                "actor": HUMAN,
                "authorization_id": None,
                "batch_id": chosen_batch,
                "created": existing is None,
                "idempotent": existing is not None,
            }
            if chosen_scope == REVIEW_AND_AUTHORIZE:
                chosen_auth_id = authorization_id
                previous = (
                    _authorization_row(connection, chosen_auth_id)
                    if chosen_auth_id is not None
                    else None
                )
                if (
                    previous is None
                    and existing is not None
                    and existing["decision_ref"]
                ):
                    # Reuse the stored authorization only for the exact same
                    # (target, delivery_scope) pair. A second explicit human
                    # authorization for another queue is a new record, not a
                    # conflict with the previous one.
                    candidate = _authorization_row(connection, existing["decision_ref"])
                    if candidate is not None and (
                        (target is None or target == candidate["target"])
                        and (
                            delivery_scope is None
                            or delivery_scope == candidate["scope"]
                        )
                    ):
                        chosen_auth_id = existing["decision_ref"]
                        previous = candidate
                # An explicitly blank target or queue is a refusal, never an
                # invitation to substitute the previous authorization's pair.
                if target is not None and not str(target).strip():
                    raise ReviewRejected("authorization_target_missing")
                if delivery_scope is not None and delivery_scope not in AUTHORIZATION_SCOPES:
                    raise ReviewRejected("delivery_scope_invalid")
                if previous is not None:
                    target = target or previous["target"]
                    delivery_scope = delivery_scope or previous["scope"]
                if target is None or not str(target).strip():
                    raise ReviewRejected("authorization_target_missing")
                if delivery_scope is None:
                    raise ReviewRejected("delivery_scope_missing")
                target = str(target).strip()
                content = _content_row(connection, int(lead["content_id"]))
                if content is None:
                    raise ReviewRejected("content_missing")
                chosen_hash = payload_hash or (
                    previous["payload_hash"] if previous is not None else content["content_hash"]
                )
                if chosen_auth_id is None:
                    # The same human authorization for the same queue is
                    # idempotent even when an intervening authorization moved
                    # `decisions.decision_ref` to another target.
                    stored = connection.execute(
                        "SELECT authorization_id FROM authorizations WHERE "
                        "lead_id = ? AND content_id = ? AND client_id = ? "
                        "AND workspace_id = ? AND scope = ? AND target = ? "
                        "AND payload_hash = ? AND actor = ? AND revoked_at IS NULL "
                        "ORDER BY created_at, authorization_id LIMIT 1",
                        (
                            chosen_lead_id,
                            int(lead["content_id"]),
                            lead["client"],
                            lead["workspace_id"],
                            delivery_scope,
                            target,
                            chosen_hash,
                            HUMAN,
                        ),
                    ).fetchone()
                    if stored is not None:
                        chosen_auth_id = stored["authorization_id"]
                authorization = _authorize_in_transaction(
                    connection,
                    self.store,
                    lead_id=chosen_lead_id,
                    content_id=int(lead["content_id"]),
                    content_revision=current_label,
                    workspace_id=lead["workspace_id"],
                    client_id=lead["client"],
                    scope=delivery_scope,
                    target=target,
                    payload_hash=chosen_hash,
                    actor=HUMAN,
                    authorization_id=chosen_auth_id,
                    batch_id=chosen_batch,
                    message_id=message_id,
                )
                connection.execute(
                    "UPDATE decisions SET scope = ?, decision_ref = ? "
                    "WHERE lead_id = ? AND content_id = ?",
                    (
                        REVIEW_AND_AUTHORIZE,
                        authorization["authorization_id"],
                        chosen_lead_id,
                        int(lead["content_id"]),
                    ),
                )
                result.update(
                    {
                        "scope": REVIEW_AND_AUTHORIZE,
                        "authorization_id": authorization["authorization_id"],
                        "target": authorization["target"],
                        "delivery_scope": authorization["scope"],
                        "task_ref": authorization["task_ref"],
                        "payload_hash": authorization["payload_hash"],
                    }
                )
            return result

    def replay(self, record: dict) -> dict:
        """Replay an offline review record without ever widening its scope.

        The record must carry an explicit ``actor == "human"``. An offline file
        that omits the actor is not a human action, and filling it in here would
        turn a stored document into an execution card on its own.
        """
        document = dict(record)
        document.setdefault("scope", REVIEW_ONLY)
        allowed = {
            "actor",
            "decision",
            "scope",
            "approved",
            "lead_id",
            "code",
            "object_key",
            "task_id",
            "content_id",
            "content_revision",
            "batch_id",
            "target",
            "delivery_scope",
            "authorization_id",
            "payload_hash",
            "reason_code",
            "reason_text",
            "decision_ref",
            "message_id",
        }
        return self.apply_decision(
            **{key: value for key, value in document.items() if key in allowed}
        )


def review_state(store, task_id: str | None = None) -> dict:
    """One funnel for list, conversation and CLI; A is never counted as a deal."""
    connection = store._connection
    rows = connection.execute(
        "SELECT l.lead_id, l.content_id, l.task_id, l.code FROM leads l "
        "WHERE (? IS NULL OR l.task_id = ?) ORDER BY l.lead_id",
        (task_id, task_id),
    ).fetchall()
    state = {
        "pending_review": 0,
        "passed_not_pushed": 0,
        "delivered": 0,
        "rejected_total": 0,
        "needs_rejudge": 0,
        "unresolved": 0,
        "decisions_recorded": 0,
        "state_total": 0,
        "pending_without_decision": [],
        "company": store.context.client,
        "workspace": store.context.workspace,
    }
    for row in rows:
        lead_id = int(row["lead_id"])
        content_id = int(row["content_id"])
        decision = connection.execute(
            "SELECT decision FROM decisions WHERE lead_id = ? AND content_id = ?",
            (lead_id, content_id),
        ).fetchone()
        judgment = connection.execute(
            "SELECT disposition FROM judgments WHERE lead_id = ? AND content_id = ? "
            "ORDER BY judgment_id DESC LIMIT 1",
            (lead_id, content_id),
        ).fetchone()
        delivered = connection.execute(
            "SELECT 1 FROM deliveries WHERE lead_id = ? AND content_id = ? LIMIT 1",
            (lead_id, content_id),
        ).fetchone()
        state["state_total"] += 1
        if delivered is not None:
            state["delivered"] += 1
        elif decision is not None and decision["decision"] == "pass":
            state["passed_not_pushed"] += 1
        elif decision is not None and decision["decision"] == "reject":
            state["rejected_total"] += 1
        elif judgment is None:
            state["unresolved"] += 1
        elif judgment["disposition"] == "pending_review":
            state["pending_review"] += 1
            state["pending_without_decision"].append(row["code"])
        elif judgment["disposition"] == "rejected":
            state["rejected_total"] += 1
        elif judgment["disposition"] == "needs_rejudge":
            state["needs_rejudge"] += 1
        else:
            state["unresolved"] += 1
    state["decisions_recorded"] = int(
        connection.execute(
            "SELECT COUNT(*) FROM decisions d JOIN leads l USING(lead_id) "
            "WHERE (? IS NULL OR l.task_id = ?)",
            (task_id, task_id),
        ).fetchone()[0]
    )
    state["delivery_authorizations"] = int(
        connection.execute("SELECT COUNT(*) FROM authorizations").fetchone()[0]
    )
    state["outbound_tasks"] = delivery_counts(store)["outbound_tasks"]
    state["pending_push"] = delivery_counts(store)["pending_push"]
    state["execution_cards"] = delivery_counts(store)["execution_cards"]
    state["successful_deliveries"] = delivery_counts(store)["successful_deliveries"]
    state["export_count"] = int(
        connection.execute("SELECT COUNT(*) FROM export_logs").fetchone()[0]
    )
    return state
