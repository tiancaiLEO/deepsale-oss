"""Technical-failure rejudgement: queue, apply and write-back with a protection lock.

Only ``needs_rejudge`` entries are picked up; normal ``rejected`` /
``pending_review`` rows and anything a human already decided or delivered are
never touched. A successful re-run writes the new disposition back in place
under the same ``(workspace, task, object, revision)`` identity, after re-checking
inside the transaction that no human decision or delivery exists.
"""

from __future__ import annotations

from .admission import signal_digest
from .errors import JudgmentProtected
from .evidence import MaterialInvalid, build_evidence_packet
from .judge import decide_disposition
from .timeval import compute


def queue(store) -> list[dict]:
    """Select only technical failures that are not yet protected."""
    return store.queue_needs_rejudge()


def apply(store, item: dict, spec, judge_client) -> dict:
    """Re-run the judge and evidence check for one queued failure, then write back."""
    judgment_id = item["judgment_id"]
    lead_id = item["lead_id"]
    content_id = item["content_id"]
    signal = store.signal_for_lead(lead_id, content_id)
    if signal is None:
        return {"judgment_id": judgment_id, "status": "skipped", "reason": "signal_missing"}

    reply = judge_client.judge(signal, spec)
    transport = reply.get("transport") or {}
    if transport.get("outcome") != "ok":
        return {
            "judgment_id": judgment_id,
            "status": "still_failing",
            "error_code": transport.get("error_code") or "JUDGE_ERROR",
        }
    try:
        packet = build_evidence_packet(signal, reply.get("material"))
    except MaterialInvalid as failure:
        return {
            "judgment_id": judgment_id,
            "status": "still_failing",
            "error_code": "MATERIAL_UNVERIFIABLE",
            "failure_reason": str(failure),
        }
    timeval_status = compute(
        signal.published_at,
        now=spec.now,
        timezone=spec.timezone,
        time_window_days=spec.time_window_days,
        urgency_hours=spec.urgency_hours,
    ).status
    disposition, reject_code, reject_text = decide_disposition(signal, spec, packet, timeval_status)
    try:
        store.rejudge_writeback(
            judgment_id=judgment_id,
            disposition=disposition,
            timeval_status=timeval_status,
            evidence=packet,
            reject_code=reject_code,
            reject_text=reject_text,
        )
    except JudgmentProtected as protected:
        return {"judgment_id": judgment_id, "status": "protected", "reason": str(protected)}
    if disposition in ("pending_review", "rejected"):
        store.cache_put(
            store.context.workspace,
            signal_digest(signal),
            spec.rules_fingerprint,
            judge_client.version,
            disposition,
            timeval_status,
            packet,
        )
    return {"judgment_id": judgment_id, "status": "rewritten", "disposition": disposition}


def run_rejudge(store, spec, judge_client) -> dict:
    """Rejudge every queued technical failure and report each outcome."""
    items = queue(store)
    results = [apply(store, item, spec, judge_client) for item in items]
    return {"processed": len(items), "results": results}
