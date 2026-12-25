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
import os
import re
from datetime import datetime, timezone
from pathlib import Path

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


def _scope(task_id, batch_id, *, lead_column: str = "l", ran_only: bool = False) -> tuple[str, list]:
    """One WHERE fragment that scopes leads to a task and/or an observed batch.

    A batch touches a lead when it observed that lead's source object under the
    task that owns the batch; the lead row itself may predate the batch.
    ``ran_only`` keeps only leads first seen by a batch that an actual run
    produced (``runs.batch_id``), which is the sidebar's "只看跑过的批次"
    range; seeded/historical batches without a run record stay in "全部历史".
    """
    clauses = []
    params: list = []
    if task_id is not None:
        clauses.append("%s.task_id = ?" % lead_column)
        params.append(str(task_id))
    if batch_id is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM observations ob "
            "WHERE ob.batch_id = ? AND ob.source_id = %s.source_id)" % lead_column
        )
        params.append(str(batch_id))
    if ran_only:
        clauses.append(
            "%s.first_batch_id IN (SELECT batch_id FROM runs "
            "WHERE batch_id IS NOT NULL AND batch_id <> '')" % lead_column
        )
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


def _scoped_leads(store, *, task_id=None, batch_id=None, ran_only: bool = False) -> list[dict]:
    """Every stored lead in scope, with the current revision and its owner."""
    where, params = _scope(task_id, batch_id, ran_only=ran_only)
    query = (
        "SELECT l.lead_id, l.code, l.task_id, l.content_id, l.first_batch_id, "
        "l.source_id, l.created_at FROM leads l"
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


def funnel(store, *, task_id=None, batch_id=None, ran_only: bool = False) -> dict:
    """The twelve locked counters for one task or batch of this workspace."""
    leads = _scoped_leads(store, task_id=task_id, batch_id=batch_id, ran_only=ran_only)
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
                "JOIN leads l ON l.source_id = o.source_id "
                "WHERE o.batch_id = ?",
                (batch_id,),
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
    del task_id
    rows = store._connection.execute(
        "SELECT o.batch_id FROM observations o "
        "WHERE o.source_id = ? ORDER BY o.rowid",
        (source_id,),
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
    ran_only: bool = False,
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
    leads = _scoped_leads(store, task_id=task_id, batch_id=batch_id, ran_only=ran_only)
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
        extended = document.get("extended") if isinstance(document.get("extended"), dict) else {}
        analysis = {
            "classification": evidence.get("classification"),
            "intent_tier": evidence.get("intent_tier"),
            "task_match": evidence.get("task_match"),
            "worth_following": evidence.get("worth_following"),
            "confidence": evidence.get("confidence"),
            "reason": evidence.get("reason"),
            "evidence_quote": evidence.get("evidence_quote"),
            "missing_fields": evidence.get("missing_fields") or [],
            "window": evidence.get("window"),
            "side": evidence.get("side"),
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
                "title": extended.get("title") if isinstance(extended.get("title"), str) else "",
                "created_at": lead.get("created_at") or document.get("observed_at") or "",
                "analysis": analysis,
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
                "decision_at": decision.get("decided_at") if decision else None,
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
                "first_batch_id": lead.get("first_batch_id") or "",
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



# --- read-only library view (线索库) -----------------------------------------
def _lead_time_key(doc: dict) -> tuple:
    raw = doc.get("created_at") or doc.get("published_at") or ""
    epoch = 0.0
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        try:
            parsed = datetime.fromisoformat(
                text[:-1] + "+00:00" if text.endswith("Z") else text
            )
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            epoch = parsed.timestamp()
        except ValueError:
            epoch = 0.0
    try:
        lead_id = int(doc.get("lead_id") or 0)
    except (TypeError, ValueError):
        lead_id = 0
    return (epoch, lead_id)


def _library_document_matches(
    doc: dict, *, pack_name: str, include_pending: bool, include_rejected: bool
) -> bool:
    state = doc.get("state")
    if not include_pending and state == "pending_review":
        return False
    if not include_rejected and state in ("rejected_human", "rejected_auto"):
        return False
    if pack_name:
        pack = doc.get("pack") if isinstance(doc.get("pack"), dict) else {}
        name = pack.get("name") if pack else None
        name = name or doc.get("pack_name") or ""
        if name != pack_name:
            return False
    return True


def lead_library(
    store,
    *,
    task_id=None,
    batch_id=None,
    pack=None,
    include_pending: bool = True,
    include_rejected: bool = True,
    limit: int = 200,
    offset: int = 0,
    ran_only: bool = False,
    pack_names=None,
) -> dict:
    """Newest-first library page with exact totals and pack counts (read-only).

    Uses the same scoped, redacted lead documents as ``lead_list``; never
    touches raw source tables differently, so the library cannot disagree with
    the funnel for the same scope. ``pack_names`` is supplied by the caller
    from the workspace pack registry (core stays free of per-industry literals).
    """
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 200
    try:
        offset = int(offset)
    except (TypeError, ValueError):
        offset = 0
    limit = max(1, min(500, limit))
    offset = max(0, offset)
    documents = lead_list(
        store,
        task_id=task_id,
        batch_id=batch_id,
        state=None,
        limit=1_000_000,
        ran_only=ran_only,
    )
    known_packs = []
    for name in pack_names or ():
        if isinstance(name, str) and name and name not in known_packs:
            known_packs.append(name)
    pack_counts = {"all": len(documents)}
    for name in known_packs:
        pack_counts[name] = 0
    pack_counts["other"] = 0
    state_counts = {
        "pending_review": 0,
        "needs_rejudge": 0,
        "unresolved": 0,
        "rejected_auto": 0,
        "approved": 0,
        "rejected_human": 0,
    }
    feedback_counts = {"A": 0, "B": 0, "C": 0, "D": 0}
    for doc in documents:
        name = doc.get("pack_name") or ""
        if name in known_packs:
            pack_counts[name] += 1
        else:
            pack_counts["other"] += 1
        state = doc.get("state")
        if state in state_counts:
            state_counts[state] += 1
        elif state == "decided_other":
            state_counts["unresolved"] += 1
        code = doc.get("feedback_code")
        if code in feedback_counts:
            feedback_counts[code] += 1
    want_pack = pack.strip() if isinstance(pack, str) and pack.strip() else ""
    if "@" in want_pack:
        want_pack = want_pack.partition("@")[0]
    filtered = [
        doc
        for doc in documents
        if _library_document_matches(
            doc,
            pack_name=want_pack,
            include_pending=include_pending,
            include_rejected=include_rejected,
        )
    ]
    filtered.sort(key=_lead_time_key, reverse=True)
    total = len(filtered)
    page = filtered[offset : offset + limit]
    return {
        "leads": page,
        "total": total,
        "library_total": len(documents),
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(page) < total,
        "counts": dict(
            state_counts,
            feedback=feedback_counts,
            deal=feedback_counts["D"],
        ),
        "pack_counts": pack_counts,
    }


# --- human labels for rejection reasons (mirrors the client-side map) ------

CLASSIFICATION_LABELS = {
    "buyer_active": "买家主动需求",
    "seller_ad": "商家/同行广告",
    "past_recap": "过往复盘/已结束",
    "guide_share": "攻略分享/非买家",
    "peer_or_job_seeker": "同行/求职者",
    "noise": "非买家需求（噪声）",
}

WINDOW_LABELS = {
    "open": "需求时间有效",
    "closed": "需求时间未开放",
    "expired": "需求已过期",
    "unknown": "需求时间不明确",
}

REJECT_CODE_LABELS = {
    "expired": "已超出任务时间范围",
    "event_date_expired": "活动时间已过期",
    "author_comment_closed": "作者已在评论区说明结束",
    "feedback_excluded": "命中客户反馈排除词",
    "guide_in_title": "标题为攻略/复盘，无买家诉求",
    "task_mismatch": "与任务需求不匹配",
    "not_worth_following": "跟进价值不足",
    "no_verified_demand_evidence": "缺少可核实的购买需求证据",
    "no_demand": "未发现明确购买需求",
    "human_reject": "人工拒绝",
    "excluded": "命中行业包排除条件",
    "stale_in_list": "列表信息已过期",
    "publish_time_unknown": "发布时间未知，无法确认时效",
    "closed_in_title": "标题显示已结束",
    "price_in_title": "标题为价格/报价类内容",
    "seller_voice_in_title": "标题为商家/同行口吻",
    "middleman_in_title": "标题为中介/渠道口吻",
    "fulltime_onsite_position": "全职坐班岗位，非外包需求",
    "seller_self_promotion": "商家自我推广",
}

_RAW_REASON_CODE_RE = re.compile(r"^[a-z][a-z0-9_.:-]*$")


def reject_code_label(code) -> str:
    """Map a backend reject code to a short Chinese label; never raw codes."""
    raw = "" if code is None else str(code).strip()
    if not raw:
        return ""
    if raw in REJECT_CODE_LABELS:
        return REJECT_CODE_LABELS[raw]
    if raw.startswith("semantic_classification:"):
        key = raw.split(":", 1)[1]
        return CLASSIFICATION_LABELS.get(key, "非买家需求（其他）")
    if raw.startswith("semantic_window:"):
        key = raw.split(":", 1)[1]
        return WINDOW_LABELS.get(key, "需求时间不符")
    if raw.startswith("excluded_side:"):
        return "不属于目标需求方"
    return "其他原因"


def _human_reject_label(decision) -> str:
    if not isinstance(decision, dict):
        return "人工拒绝"
    text = decision.get("reason_text")
    if isinstance(text, str):
        cleaned = " ".join(text.split()).strip()
        if cleaned:
            if _RAW_REASON_CODE_RE.match(cleaned):
                return reject_code_label(cleaned) or "人工拒绝"
            return cleaned[:24]
    code = decision.get("reason_code")
    if isinstance(code, str) and code.strip():
        label = reject_code_label(code.strip())
        if label:
            return label
    return "人工拒绝"


def _reject_label(bucket, judgment, decision) -> str:
    if bucket == "rejected_human":
        return _human_reject_label(decision)
    if bucket == "rejected_auto":
        code = judgment.get("reject_code") if isinstance(judgment, dict) else None
        return reject_code_label(code) or "其他原因"
    return ""


def _reject_reason_rows(entries: list[tuple]) -> list[dict]:
    counts: dict[str, int] = {}
    for bucket, judgment, decision in entries:
        label = _reject_label(bucket, judgment, decision)
        if not label:
            continue
        counts[label] = counts.get(label, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [{"label": label, "count": count} for label, count in ordered]


def _scoped_reject_entries(store, *, task_id=None, batch_id=None, ran_only=False) -> list[tuple]:
    leads = _scoped_leads(store, task_id=task_id, batch_id=batch_id, ran_only=ran_only)
    pairs = [(lead["lead_id"], lead["content_id"]) for lead in leads]
    judgments = _latest_judgments(store, pairs)
    decisions = _decisions(store, pairs)
    entries: list[tuple] = []
    for lead in leads:
        key = (lead["lead_id"], lead["content_id"])
        judgment = judgments.get(key)
        decision = decisions.get(key)
        bucket = _bucket(judgment, decision)
        if bucket in ("rejected_human", "rejected_auto"):
            entries.append((bucket, judgment, decision))
    return entries


def batch_lead_count(store, batch_id) -> int:
    """How many distinct leads were observed in one stored batch (and its task)."""
    if not isinstance(batch_id, str) or not batch_id.strip():
        return 0
    try:
        row = store._connection.execute(
            "SELECT COUNT(DISTINCT l.lead_id) FROM observations o "
            "JOIN batches b ON b.batch_id = o.batch_id "
            "JOIN leads l ON l.source_id = o.source_id AND l.task_id = b.task_id "
            "WHERE o.batch_id = ?",
            (batch_id.strip(),),
        ).fetchone()
        return int(row[0] or 0) if row is not None else 0
    except Exception:
        return 0


def batch_reject_reasons(store, batch_id, limit: int = 5) -> list[dict]:
    """Top human-readable rejection reasons for one batch's touched leads."""
    if not isinstance(batch_id, str) or not batch_id.strip():
        return []
    try:
        entries = _scoped_reject_entries(store, batch_id=batch_id.strip())
        return _reject_reason_rows(entries)[: max(1, int(limit))]
    except Exception:
        return []


def _rate(num, den):
    try:
        numerator = int(num or 0)
        denominator = int(den or 0)
    except (TypeError, ValueError):
        return None
    if denominator <= 0:
        return None
    return round(numerator / denominator, 4)


def _extract_json(raw, fallback=None):
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {} if fallback is None else fallback
    return parsed if isinstance(parsed, dict) else ({} if fallback is None else fallback)


def _run_metrics(run_row) -> dict:
    counts = _extract_json(run_row.get("counts_json"))
    observations = max(0, int(counts.get("observations_total") or 0))
    discovered_raw = max(0, int(counts.get("discovered_total") or 0))
    discovered = discovered_raw if discovered_raw > 0 else observations
    cards = observations
    qualified = max(0, int(counts.get("pending_review") or 0))
    leads_total = max(0, int(counts.get("leads_total") or 0))
    ingested = leads_total if leads_total > 0 else max(0, int(counts.get("observations_ingested") or 0))
    return {
        "discovered": discovered,
        "cards": cards,
        "qualified": qualified,
        "ingested": ingested,
    }


def _workspace_run_rows(store, *, task_id=None, batch_id=None) -> list[dict]:
    query = "SELECT * FROM runs WHERE workspace_id = ?"
    params: list = [store.context.workspace]
    client = getattr(store.context, "client", None)
    if client:
        query += " AND client_id = ?"
        params.append(str(client))
    if task_id is not None:
        query += " AND task_id = ?"
        params.append(str(task_id))
    if batch_id is not None:
        query += " AND batch_id = ?"
        params.append(str(batch_id))
    query += " ORDER BY created_at ASC, rowid ASC"
    return [dict(row) for row in store._connection.execute(query, params).fetchall()]


def _daily_runs(store, *, task_id=None, batch_id=None) -> dict:
    rows_by_date: dict[str, dict] = {}
    for run in _workspace_run_rows(store, task_id=task_id, batch_id=batch_id):
        stamp = run.get("started_at") or run.get("created_at") or ""
        date = str(stamp)[:10] if len(str(stamp)) >= 10 else "未记录日期"
        bucket = rows_by_date.setdefault(
            date,
            {"date": date, "runs": 0, "discovered": 0, "cards": 0, "qualified": 0, "ingested": 0},
        )
        metrics = _run_metrics(run)
        bucket["runs"] += 1
        for key in ("discovered", "cards", "qualified", "ingested"):
            bucket[key] += metrics[key]
    ordered = sorted(rows_by_date.values(), key=lambda item: (item["date"] == "未记录日期", item["date"]))
    rows = []
    totals = {"runs": 0, "discovered": 0, "cards": 0, "qualified": 0, "ingested": 0}
    for bucket in ordered:
        row = dict(bucket)
        row["pass_rate"] = _rate(row["qualified"], row["cards"])
        row["ingest_rate"] = _rate(row["ingested"], row["cards"])
        rows.append(row)
        for key in totals:
            totals[key] += bucket[key]
    totals["pass_rate"] = _rate(totals["qualified"], totals["cards"])
    totals["ingest_rate"] = _rate(totals["ingested"], totals["cards"])
    return {"rows": rows, "totals": totals}


def _batch_compare(store, *, task_id=None, batch_id=None) -> list[dict]:
    tasks: dict[str, dict] = {}
    order: list[str] = []
    for run in _workspace_run_rows(store, task_id=task_id, batch_id=batch_id):
        key = str(run.get("task_id") or "")
        if key not in tasks:
            task = _extract_json(run.get("task_json"))
            goal = task.get("goal") if isinstance(task.get("goal"), str) else ""
            tasks[key] = {
                "task_id": key,
                "goal": goal,
                "pack": {
                    "name": run.get("pack_name"),
                    "version": run.get("pack_version"),
                },
                "batches": [],
                "_latest": str(run.get("created_at") or ""),
            }
            order.append(key)
        entry = tasks[key]
        entry["_latest"] = str(run.get("created_at") or entry["_latest"])
        metrics = _run_metrics(run)
        entry["batches"].append(
            {
                "index": len(entry["batches"]) + 1,
                "label": "第 %d 批" % (len(entry["batches"]) + 1),
                "start": run.get("started_at") or run.get("created_at") or "",
                "discovered": metrics["discovered"],
                "cards": metrics["cards"],
                "qualified": metrics["qualified"],
                "ingested": metrics["ingested"],
            }
        )
    result = []
    for key in sorted(order, key=lambda item: tasks[item]["_latest"], reverse=True):
        entry = tasks[key]
        batches = entry["batches"]
        first = batches[0] if batches else None
        for batch in batches:
            batch["delta"] = {
                field: (batch[field] - first[field]) if first is not None else 0
                for field in ("discovered", "cards", "qualified", "ingested")
            }
        result.append(
            {
                "task_id": entry["task_id"],
                "goal": entry["goal"],
                "pack": entry["pack"],
                "batches": batches,
            }
        )
    return result


def _keyword_effects(store) -> list[dict]:
    context = getattr(store, "context", None)
    base_dir = getattr(context, "base_dir", None)
    if context is None or base_dir is None:
        return []
    directory = Path(base_dir) / "config" / "query_plans"
    try:
        base_real = os.path.realpath(base_dir)
        directory_real = os.path.realpath(directory)
        if os.path.commonpath([base_real, directory_real]) != base_real:
            return []
        if not os.path.isdir(directory_real):
            return []
        names = sorted(os.listdir(directory_real))
    except (OSError, ValueError):
        return []
    totals: dict[str, dict] = {}
    for name in names:
        if not name.startswith("qp-") or not name.endswith(".json"):
            continue
        try:
            owned = context.require_owned(directory / name)
            payload = json.loads(owned.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict) or payload.get("version") != 1:
            continue
        queries = payload.get("queries")
        if not isinstance(queries, dict):
            continue
        for keyword, stats in queries.items():
            if not isinstance(keyword, str) or not keyword.strip() or not isinstance(stats, dict):
                continue
            cleaned = keyword.strip()
            entry = totals.setdefault(
                cleaned,
                {"keyword": cleaned, "runs": 0, "discovered": 0, "kept": 0, "rejected": 0},
            )
            for field in ("runs", "discovered", "kept", "rejected"):
                try:
                    entry[field] += max(0, int(stats.get(field, 0) or 0))
                except (TypeError, ValueError):
                    continue
    return sorted(
        totals.values(),
        key=lambda item: (-item["kept"], -item["discovered"], -item["runs"], item["keyword"]),
    )


def _pack_distribution(store, leads: list[dict]) -> list[dict]:
    pack_map = _batch_pack_map(store)
    batches_by_source: dict[int, list[str]] = {}
    for row in store._connection.execute(
        "SELECT source_id, batch_id FROM observations ORDER BY rowid"
    ).fetchall():
        batches_by_source.setdefault(int(row["source_id"]), []).append(row["batch_id"])
    counts: dict = {}
    for lead in leads:
        pack_name = None
        for batch_ref in reversed(batches_by_source.get(int(lead["source_id"]), [])):
            candidate = pack_map.get(batch_ref)
            if candidate is not None:
                pack_name = candidate[0]
                break
        counts[pack_name] = counts.get(pack_name, 0) + 1
    ordered = sorted(
        counts.items(),
        key=lambda item: (-item[1], item[0] is None, item[0] or ""),
    )
    return [{"pack": name, "count": count} for name, count in ordered]


def _empty_dashboard_extras() -> dict:
    return {
        "overview": {},
        "conversion": {},
        "details": {},
        "pack_distribution": [],
        "daily_runs": {"rows": [], "totals": {}},
        "batch_compare": [],
        "keyword_effects": [],
        "top_reject_reasons": [],
    }


def dashboard_extras(store, *, task_id=None, batch_id=None, ran_only: bool = False) -> dict:
    """Read-only dashboard aggregates beyond the locked funnel counters.

    The locked ``funnel`` object keeps its exact twelve-key contract; these
    extras live beside it (``status.dashboard`` / ``funnel`` response
    ``dashboard``) so existing consumers and tests stay untouched. Every
    number here shares the same scoped SQLite source as ``funnel``.
    """
    try:
        leads = _scoped_leads(store, task_id=task_id, batch_id=batch_id, ran_only=ran_only)
        base = funnel(store, task_id=task_id, batch_id=batch_id, ran_only=ran_only)
        feedback = base.get("feedback") or {}
        contacted = int(feedback.get("A") or 0)
        not_contacted = int(feedback.get("B") or 0)
        not_interested = int(feedback.get("C") or 0)
        deal = int(feedback.get("D") or 0)
        feedback_total = contacted + not_contacted + not_interested + deal
        rejected_auto = int(base.get("rejected_auto") or 0)
        rejected_human = int(base.get("rejected_human") or 0)
        approved = int(base.get("approved") or 0)
        delivered = int(base.get("delivered_cards") or 0)
        total = int(base.get("total_leads") or 0)
        entered_manual = max(0, total - rejected_auto)
        archived = rejected_human + rejected_auto + not_contacted + not_interested + deal
        overview = {
            "total_leads": total,
            "rejected_auto": rejected_auto,
            "entered_manual": entered_manual,
            "approved": approved,
            "delivered_cards": delivered,
            "feedback_total": feedback_total,
            "archived": archived,
            "pending_review": int(base.get("pending_review") or 0),
            "needs_rejudge": int(base.get("needs_rejudge") or 0),
            "unresolved": int(base.get("unresolved") or 0),
            "rejected_human": rejected_human,
            "pending_push": int(base.get("pending_push") or 0),
        }
        conversion = {
            "manual_pass": {"num": approved, "den": entered_manual},
            "push": {"num": delivered, "den": approved},
            "feedback": {"num": feedback_total, "den": delivered},
            "deal": {"num": deal, "den": delivered},
        }
        details = {
            "pending_review": overview["pending_review"],
            "needs_rejudge": overview["needs_rejudge"],
            "unresolved": overview["unresolved"],
            "pending_push": overview["pending_push"],
            "delivered_cards": delivered,
            "pending_feedback": int(feedback.get("pending_feedback") or 0),
            "feedback_total": feedback_total,
            "feedback_breakdown": {
                "A": contacted,
                "B": not_contacted,
                "C": not_interested,
                "D": deal,
            },
            "rejected_human": rejected_human,
            "rejected_auto": rejected_auto,
            "approved": approved,
            # Tencent-sheet numbering is a 2C capability. Expose the fields as
            # honest nulls so clients render "—" instead of inventing numbers.
            "numbered": None,
            "unnumbered": None,
            "numbering_available": False,
        }
        try:
            top_reject_reasons = _reject_reason_rows(_scoped_reject_entries(
                store, task_id=task_id, batch_id=batch_id, ran_only=ran_only
            ))[:12]
        except Exception:
            top_reject_reasons = []
        try:
            pack_distribution = _pack_distribution(store, leads)
        except Exception:
            pack_distribution = []
        try:
            daily_runs = _daily_runs(store, task_id=task_id, batch_id=batch_id)
        except Exception:
            daily_runs = {"rows": [], "totals": {}}
        try:
            batch_compare = _batch_compare(store, task_id=task_id, batch_id=batch_id)
        except Exception:
            batch_compare = []
        try:
            keyword_effects = _keyword_effects(store)
        except Exception:
            keyword_effects = []
        return {
            "overview": overview,
            "conversion": conversion,
            "details": details,
            "pack_distribution": pack_distribution,
            "daily_runs": daily_runs,
            "batch_compare": batch_compare,
            "keyword_effects": keyword_effects,
            "top_reject_reasons": top_reject_reasons,
        }
    except Exception:
        return _empty_dashboard_extras()


def workspace_status(
    store, *, task_id=None, batch_id=None, ran_only: bool = False, include_dashboard: bool = False
) -> dict:
    """The one status document shared by CLI, HTTP, sidebar and command."""
    document = {
        "mode": store.context.mode,
        "client": store.context.client,
        "workspace": store.context.workspace,
        "task_id": task_id,
        "batch_id": batch_id,
        "funnel": funnel(store, task_id=task_id, batch_id=batch_id, ran_only=ran_only),
        "batches": batches_summary(store, task_id=task_id),
        "recent_leads": lead_list(
            store, task_id=task_id, batch_id=batch_id, limit=20, ran_only=ran_only
        ),
    }
    if include_dashboard:
        document["dashboard"] = dashboard_extras(
            store, task_id=task_id, batch_id=batch_id, ran_only=ran_only
        )
    return document
