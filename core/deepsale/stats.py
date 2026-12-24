"""One local funnel over the 1B-1D tables; no external table and no network.

The sidebar, the read-only command, the HTTP surface and the CLI all read the
same numbers from here. Every number is derived from this workspace's SQLite
records only: nothing is read from a spreadsheet, a model reply or a cache of
some earlier rendering, so two surfaces that ask at the same moment cannot
disagree.

The two feedback letters that matter are kept apart: ``A`` means contacted and
``D`` means a deal. ``A`` never contributes to the deal count, and a delivery
that answered only ``A`` therefore shows ``contacted == 1`` with ``deal == 0``.
"""

from __future__ import annotations

import json

# A funnel key set is part of the 1E contract: the sidebar, the command and the
# tests all name the same twelve numbers.
FUNNEL_KEYS = (
    "total_leads",
    "pending_review",
    "needs_rejudge",
    "rejected_auto",
    "approved",
    "rejected_human",
    "pending_push",
    "delivered_cards",
    "pending_delivery_tasks",
    "table_rows_synced",
    "feedback",
)

# A lead is "waiting" only while the latest judgment says so and no human has
# decided the current revision. Once a human decides, the lead leaves every
# automatic bucket and appears in exactly one human bucket.
JUDGMENT_STATES = ("pending_review", "needs_rejudge", "rejected")

# Which delivery task states mean "still to send or being sent". A failed task
# is retryable, but it is not pending, so it is counted in neither bucket.
PENDING_TASK_STATES = ("pending", "sending")

FEEDBACK_STATES = {
    "contacted": "A",
    "not_contacted": "B",
    "not_interested": "C",
    "deal": "D",
}


def _scope(task_id, batch_id, *, lead_column: str = "l") -> tuple[str, list]:
    """One WHERE fragment that scopes leads to a task and/or an observed batch.

    A batch touches a lead when it observed that lead's source object under the
    task that owns the batch; the lead row itself may predate the batch.
    """
    clauses = []
    params: list = []
    if task_id is not None:
        clauses.append("%s.task_id = ?" % lead_column)
        params.append(str(task_id))
    if batch_id is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM observations ob JOIN batches b ON b.batch_id = ob.batch_id "
            "WHERE ob.batch_id = ? AND ob.source_id = %s.source_id "
            "AND %s.task_id = b.task_id)" % (lead_column, lead_column)
        )
        params.append(str(batch_id))
    return (" AND ".join(clauses), params)


def _latest_judgments(store, scoped_leads: list[tuple[int, int]]) -> dict:
    """Latest judgment per (lead, content) without relying on row order luck."""
    if not scoped_leads:
        return {}
    wanted = {(int(lead), int(content)) for lead, content in scoped_leads}
    rows = store._connection.execute(
        "SELECT j.lead_id, j.content_id, j.disposition, j.reject_code, j.reject_text, "
        "j.timeval_status, j.error_code, j.failure_reason, j.judged_at, j.evidence_json, "
        "j.retryable, j.attempts, j.judgment_id, j.failure_count, j.next_retry_at, "
        "j.last_failure_at FROM judgments j ORDER BY j.judgment_id"
    ).fetchall()
    latest: dict = {}
    for row in rows:
        key = (int(row["lead_id"]), int(row["content_id"]))
        if key in wanted:
            latest[key] = dict(row)
    return latest


def _decisions(store, scoped_leads: list[tuple[int, int]]) -> dict:
    if not scoped_leads:
        return {}
    wanted = {(int(lead), int(content)) for lead, content in scoped_leads}
    rows = store._connection.execute(
        "SELECT lead_id, content_id, decision, note, decided_at, scope, actor, "
        "reason_code, reason_text, batch_id, content_revision, decision_ref FROM decisions"
    ).fetchall()
    decisions: dict = {}
    for row in rows:
        key = (int(row["lead_id"]), int(row["content_id"]))
        if key in wanted:
            decisions[key] = dict(row)
    return decisions


def _delivery_counts(store, scoped_leads: list[tuple[int, int]]) -> dict:
    """Successful IM cards, table rows and their pending tasks, per scope."""
    wanted = {(int(lead), int(content)) for lead, content in scoped_leads}
    cards: dict = {}
    for row in store._connection.execute(
        "SELECT lead_id, content_id, delivery_id, delivery_ref, channel "
        "FROM deliveries ORDER BY delivery_id"
    ).fetchall():
        if str(row["channel"] or "im_card") != "im_card":
            continue
        key = (int(row["lead_id"]), int(row["content_id"]))
        if key in wanted:
            cards.setdefault(key, []).append(
                {
                    "delivery_row_id": int(row["delivery_id"]),
                    "delivery_ref": row["delivery_ref"]
                    or ("delivery-%d" % int(row["delivery_id"])),
                }
            )
    pending_tasks = 0
    marks = ",".join("?" for _ in PENDING_TASK_STATES)
    for row in store._connection.execute(
        "SELECT lead_id, content_id FROM delivery_tasks WHERE status IN (%s)" % marks,
        list(PENDING_TASK_STATES),
    ).fetchall():
        if (int(row["lead_id"]), int(row["content_id"])) in wanted:
            pending_tasks += 1
    table_rows = 0
    for row in store._connection.execute(
        "SELECT lead_id, content_id FROM table_outbox WHERE status = 'sent'"
    ).fetchall():
        if (int(row["lead_id"]), int(row["content_id"])) in wanted:
            table_rows += 1
    return {"cards": cards, "pending_tasks": pending_tasks, "table_rows": table_rows}


def _withdrawn_delivery_pairs(store) -> set[tuple[int, int]]:
    rows = store._connection.execute(
        "SELECT lead_id, content_id FROM delivery_withdrawals"
    ).fetchall()
    return {(int(row["lead_id"]), int(row["content_id"])) for row in rows}


def _feedback_by_delivery(store, cards: dict) -> dict:
    """Map one delivery row id to its latest recorded feedback state."""
    wanted = {
        delivery["delivery_row_id"]
        for entries in cards.values()
        for delivery in entries
    }
    if not wanted:
        return {}
    events: dict = {}
    for row in store._connection.execute(
        "SELECT delivery_row_id, state, reply FROM feedback_events ORDER BY event_id"
    ).fetchall():
        row_id = int(row["delivery_row_id"])
        if row_id in wanted:
            events[row_id] = {"state": row["state"], "reply": row["reply"]}
    return events


def _scoped_leads(store, *, task_id=None, batch_id=None) -> list[dict]:
    """Every stored lead in scope, with the current revision and its owner."""
    where, params = _scope(task_id, batch_id)
    query = (
        "SELECT l.lead_id, l.code, l.task_id, l.content_id, l.first_batch_id, "
        "l.source_id FROM leads l"
    )
    if where:
        query += " WHERE " + where
    query += " ORDER BY l.lead_id"
    return [dict(row) for row in store._connection.execute(query, params).fetchall()]


def _bucket(judgment, decision) -> str:
    """The one state a lead is in right now, for a human or for a machine."""
    if decision is not None:
        if decision.get("decision") == "pass" and decision.get("actor") == "human":
            return "approved"
        if decision.get("decision") == "reject" and decision.get("actor") == "human":
            return "rejected_human"
        return "decided_other"
    if judgment is None:
        return "unresolved"
    disposition = judgment.get("disposition")
    if disposition == "pending_review":
        return "pending_review"
    if disposition == "needs_rejudge":
        return "needs_rejudge"
    if disposition == "rejected":
        return "rejected_auto"
    return "unresolved"


def funnel(store, *, task_id=None, batch_id=None) -> dict:
    """The twelve locked counters for one task or batch of this workspace."""
    leads = _scoped_leads(store, task_id=task_id, batch_id=batch_id)
    pairs = [(lead["lead_id"], lead["content_id"]) for lead in leads]
    judgments = _latest_judgments(store, pairs)
    decisions = _decisions(store, pairs)
    deliveries = _delivery_counts(store, pairs)
    withdrawn = _withdrawn_delivery_pairs(store)
    feedback = _feedback_by_delivery(store, deliveries["cards"])

    counts = {
        "total_leads": len(leads),
        "pending_review": 0,
        "needs_rejudge": 0,
        "unresolved": 0,
        "rejected_auto": 0,
        "approved": 0,
        "rejected_human": 0,
        "pending_push": 0,
    }
    for lead in leads:
        key = (lead["lead_id"], lead["content_id"])
        bucket = _bucket(judgments.get(key), decisions.get(key))
        if bucket in ("unresolved", "decided_other"):
            counts["unresolved"] += 1
        elif bucket in counts:
            counts[bucket] += 1
        if (
            bucket == "approved"
            and not deliveries["cards"].get(key)
            and key not in withdrawn
        ):
            counts["pending_push"] += 1

    card_rows = [delivery for entries in deliveries["cards"].values() for delivery in entries]
    states = {state: 0 for state in FEEDBACK_STATES}
    for delivery in card_rows:
        recorded = feedback.get(delivery["delivery_row_id"])
        if recorded is None:
            continue
        for state in states:
            if recorded["state"] == state:
                states[state] += 1

    return {
        **counts,
        "delivered_cards": len(card_rows),
        "pending_delivery_tasks": deliveries["pending_tasks"],
        "table_rows_synced": deliveries["table_rows"],
        "feedback": {
            "contacted": states["contacted"],
            "not_contacted": states["not_contacted"],
            "not_interested": states["not_interested"],
            "deal": states["deal"],
            "pending_feedback": len(
                [
                    delivery
                    for delivery in card_rows
                    if delivery["delivery_row_id"] not in feedback
                ]
            ),
            "A": states["contacted"],
            "B": states["not_contacted"],
            "C": states["not_interested"],
            "D": states["deal"],
            "deal_counts_on": "D",
            "a_counts_as_deal": False,
        },
    }


def batches_summary(store, *, task_id=None) -> list[dict]:
    """One row per stored batch: what it observed and where its leads stand."""
    query = "SELECT batch_id, task_id, trigger, run_at, created_at FROM batches"
    params: list = []
    if task_id is not None:
        query += " WHERE task_id = ?"
        params.append(str(task_id))
    query += " ORDER BY rowid"
    rows = [dict(row) for row in store._connection.execute(query, params).fetchall()]
    summary = []
    for row in rows:
        batch_id = row["batch_id"]
        observed = int(
            store._connection.execute(
                "SELECT COUNT(*) FROM observations WHERE batch_id = ?", (batch_id,)
            ).fetchone()[0]
        )
        touched = int(
            store._connection.execute(
                "SELECT COUNT(DISTINCT l.lead_id) FROM observations o "
                "JOIN leads l ON l.source_id = o.source_id AND l.task_id = ? "
                "WHERE o.batch_id = ?",
                (row["task_id"], batch_id),
            ).fetchone()[0]
        )
        scoped = funnel(store, batch_id=batch_id)
        summary.append(
            {
                "batch_id": batch_id,
                "task_id": row["task_id"],
                "started_at": row["run_at"] or row["created_at"],
                "run_at": row["run_at"],
                "created_at": row["created_at"],
                "trigger": row["trigger"],
                "observations": observed,
                "leads_touched": touched,
                "pending_review": scoped["pending_review"],
                "needs_rejudge": scoped["needs_rejudge"],
                "rejected_auto": scoped["rejected_auto"],
                "approved": scoped["approved"],
                "rejected_human": scoped["rejected_human"],
                "pending_push": scoped["pending_push"],
                "delivered_cards": scoped["delivered_cards"],
            }
        )
    return summary


def _batches_for_lead(store, task_id: str, source_id: int) -> list[str]:
    rows = store._connection.execute(
        "SELECT o.batch_id FROM observations o "
        "JOIN leads l ON l.source_id = o.source_id AND l.task_id = ? "
        "JOIN batches b ON b.batch_id = o.batch_id AND b.task_id = ? "
        "WHERE o.source_id = ? ORDER BY o.rowid",
        (task_id, task_id, source_id),
    ).fetchall()
    seen = []
    for row in rows:
        if row["batch_id"] not in seen:
            seen.append(row["batch_id"])
    return seen


def _batch_pack_map(store) -> dict:
    """Resolve each stored batch to the pack identity frozen in its snapshot."""
    mapping: dict = {}
    rows = store._connection.execute(
        "SELECT batch_id, snapshot_json FROM batches"
    ).fetchall()
    for row in rows:
        try:
            snapshot = json.loads(row["snapshot_json"])
        except (TypeError, ValueError):
            continue
        task = snapshot.get("task") if isinstance(snapshot, dict) else None
        pack = task.get("pack") if isinstance(task, dict) else None
        if isinstance(pack, dict):
            name = pack.get("name")
            version = pack.get("version")
            if isinstance(name, str) and name:
                mapping[row["batch_id"]] = (
                    name,
                    version if isinstance(version, str) else None,
                )
        elif isinstance(pack, str) and pack:
            name, _, version = pack.partition("@")
            mapping[row["batch_id"]] = (name, version or None)
    return mapping


def lead_list(
    store,
    *,
    task_id=None,
    batch_id=None,
    state=None,
    pack=None,
    limit: int = 100,
) -> list[dict]:
    """Redacted lead views for the sidebar, the command and the HTTP surface."""
    if limit is None:
        limit = 100
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 100
    if limit < 1:
        limit = 1
    leads = _scoped_leads(store, task_id=task_id, batch_id=batch_id)
    pairs = [(lead["lead_id"], lead["content_id"]) for lead in leads]
    judgments = _latest_judgments(store, pairs)
    decisions = _decisions(store, pairs)
    deliveries = _delivery_counts(store, pairs)
    withdrawn = _withdrawn_delivery_pairs(store)
    feedback = _feedback_by_delivery(store, deliveries["cards"])
    wanted_state = str(state) if state not in (None, "", "all", "any") else None
    pack_filter_name = None
    pack_filter_version = None
    if isinstance(pack, str) and pack.strip():
        wanted_pack = pack.strip()
        if "@" in wanted_pack:
            pack_filter_name, _, raw_version = wanted_pack.partition("@")
            pack_filter_version = raw_version or None
        else:
            pack_filter_name = wanted_pack
    pack_map = _batch_pack_map(store)

    documents = []
    for lead in leads:
        key = (lead["lead_id"], lead["content_id"])
        judgment = judgments.get(key)
        decision = decisions.get(key)
        bucket = _bucket(judgment, decision)
        cards = deliveries["cards"].get(key, [])
        # Old rows keep their decision for an older revision; the current funnel
        # counts only the current revision, and so does this list.
        if wanted_state is not None:
            if wanted_state == "unresolved":
                matched = bucket in ("unresolved", "decided_other")
            else:
                matched = bucket == wanted_state
            if wanted_state == "pending_push":
                matched = (
                    bucket == "approved"
                    and not cards
                    and key not in withdrawn
                )
            if not matched:
                continue
        document = store.lead_context(lead["lead_id"])
        if document is None:
            continue
        lead_batches = _batches_for_lead(store, document["task_id"], document["source_id"])
        lead_pack = None
        pack_matched = False
        for batch_ref in reversed(lead_batches):
            candidate = pack_map.get(batch_ref)
            if candidate is None:
                continue
            if lead_pack is None:
                lead_pack = candidate
            if pack_filter_name is None or (
                candidate[0] == pack_filter_name
                and (pack_filter_version is None or candidate[1] == pack_filter_version)
            ):
                pack_matched = True
                lead_pack = candidate
                break
        if pack_filter_name is not None and not pack_matched:
            continue
        recorded = None
        for card in cards:
            if card["delivery_row_id"] in feedback:
                recorded = feedback[card["delivery_row_id"]]
                break
        evidence = {}
        if judgment is not None and judgment.get("evidence_json"):
            try:
                evidence = json.loads(judgment["evidence_json"])
            except ValueError:
                evidence = {}
        claims = evidence.get("claims") or []
        reject_reason = evidence.get("reject_reason")
        if reject_reason is None and judgment is not None and judgment.get("reject_code"):
            reject_reason = {
                "code": judgment.get("reject_code"),
                "text": judgment.get("reject_text"),
            }
        documents.append(
            {
                "lead_id": document["lead_id"],
                "lead_code": document["code"],
                "task_id": document["task_id"],
                "object_key": document["object_key"],
                "platform": document["platform"],
                "object_type": document["object_type"],
                "stable_source_id": document["stable_source_id"],
                "parent_stable_source_id": document["parent_stable_source_id"],
                "author_display": document["author_display"],
                "source_url": document["source_url"],
                "parent_source_url": document["parent_source_url"],
                "comment_locator": document["comment_locator"],
                "text": document["text"],
                "city": document["city"],
                "extended": document["extended"],
                "published_at": document["published_at"],
                "content_revision": document["content_revision"],
                "disposition": judgment.get("disposition") if judgment else None,
                "disposition_at": judgment.get("judged_at") if judgment else None,
                "reject_reason": reject_reason,
                "timeval_status": judgment.get("timeval_status") if judgment else None,
                "error_code": judgment.get("error_code") if judgment else None,
                "failure_reason": judgment.get("failure_reason") if judgment else None,
                "failure_count": (
                    int(judgment.get("failure_count") or 0) if judgment else 0
                ),
                "next_retry_at": judgment.get("next_retry_at") if judgment else None,
                "last_failure_at": judgment.get("last_failure_at") if judgment else None,
                "claims": {
                    "claims": claims,
                    "unknowns": evidence.get("unknowns") or [],
                    "region_basis": evidence.get("region_basis"),
                },
                "decision": decision,
                "decision_actor": decision.get("actor") if decision else None,
                "decision_scope": decision.get("scope") if decision else None,
                "state": bucket,
                "delivery_count": len(cards),
                "delivery_refs": [card["delivery_ref"] for card in cards],
                "feedback_code": (
                    FEEDBACK_STATES.get(recorded["state"], recorded["reply"])
                    if recorded
                    else None
                ),
                "feedback_state": recorded["state"] if recorded else None,
                "batches": lead_batches,
                "pack": (
                    {"name": lead_pack[0], "version": lead_pack[1]}
                    if lead_pack is not None
                    else None
                ),
                "pack_name": lead_pack[0] if lead_pack is not None else None,
                "pack_version": lead_pack[1] if lead_pack is not None else None,
            }
        )
        if len(documents) >= limit:
            break
    return documents


def workspace_status(store, *, task_id=None, batch_id=None) -> dict:
    """The one status document shared by CLI, HTTP, sidebar and command."""
    return {
        "mode": store.context.mode,
        "client": store.context.client,
        "workspace": store.context.workspace,
        "task_id": task_id,
        "batch_id": batch_id,
        "funnel": funnel(store, task_id=task_id, batch_id=batch_id),
        "batches": batches_summary(store, task_id=task_id),
        "recent_leads": lead_list(store, task_id=task_id, batch_id=batch_id, limit=20),
    }
