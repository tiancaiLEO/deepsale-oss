"""Explicit ledger maintenance utilities.

The post-lead dedup rule (one post = one lead; comments are context only) was
introduced after some local databases already contained comment rows created as
independent leads. New runs never create them, so old rows are left untouched
until an operator explicitly retires them with this helper (after taking a
backup copy of the database file).
"""

from __future__ import annotations

_LEAD_CHILD_TABLES = (
    "judgments",
    "decisions",
    "deliveries",
    "delivery_withdrawals",
    "table_outbox",
    "delivery_tasks",
    "confirmations",
    "authorizations",
)


def retire_comment_leads(store, *, dry_run: bool = False) -> dict:
    """Remove legacy comment-object leads and rows bound to them.

    Post/job leads, their decisions, deliveries and the historical sources,
    contents and observations are preserved. Returns what would be (or was)
    removed; with ``dry_run=True`` nothing is changed.
    """
    connection = store._connection
    rows = connection.execute(
        "SELECT l.lead_id, l.code, l.task_id, s.platform, s.stable_source_id, "
        "s.parent_stable_source_id FROM leads l JOIN sources s USING(source_id) "
        "WHERE s.object_type = 'comment' ORDER BY l.lead_id"
    ).fetchall()
    lead_ids = [int(row["lead_id"]) for row in rows]
    result = {
        "dry_run": bool(dry_run),
        "leads": len(lead_ids),
        "codes": [row["code"] for row in rows],
        "table": "leads",
        "removed": {},
    }
    if not lead_ids:
        result["removed"] = {"leads": 0}
        return result
    marks = ",".join("?" for _ in lead_ids)
    feedback = int(
        connection.execute(
            "SELECT COUNT(*) FROM feedback_events WHERE delivery_row_id IN "
            "(SELECT delivery_id FROM deliveries WHERE lead_id IN (%s))" % marks,
            lead_ids,
        ).fetchone()[0]
    )
    removed = {"feedback_events": feedback}
    for table in _LEAD_CHILD_TABLES:
        removed[table] = int(
            connection.execute(
                "SELECT COUNT(*) FROM %s WHERE lead_id IN (%s)" % (table, marks),
                lead_ids,
            ).fetchone()[0]
        )
    removed["leads"] = len(lead_ids)
    result["removed"] = removed
    if dry_run:
        return result
    with store._transaction() as transaction:
        transaction.execute(
            "DELETE FROM feedback_events WHERE delivery_row_id IN "
            "(SELECT delivery_id FROM deliveries WHERE lead_id IN (%s))" % marks,
            lead_ids,
        )
        for table in _LEAD_CHILD_TABLES:
            transaction.execute(
                "DELETE FROM %s WHERE lead_id IN (%s)" % (table, marks),
                lead_ids,
            )
        cursor = transaction.execute(
            "DELETE FROM leads WHERE lead_id IN (%s)" % marks, lead_ids
        )
        result["removed"]["leads"] = int(cursor.rowcount or 0)
    return result