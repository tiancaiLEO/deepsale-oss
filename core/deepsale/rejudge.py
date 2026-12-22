"""Technical-failure rejudgement: queue, apply and write-back with a protection lock.

Only ``needs_rejudge`` entries are picked up; normal ``rejected`` /
``pending_review`` rows and anything a human already decided or delivered are
never touched. Every one of those checks runs *before* the model is called, so a
protected or stale item costs nothing and cannot be re-labelled with a verdict
produced by a different rule set or judge version.

A successful re-run writes the new disposition back in place under the same
``(workspace, task, object, revision)`` identity, and the transaction re-checks
the rule identity, the judge version and the human/delivery lock a second time.
"""

from __future__ import annotations

from datetime import datetime

from .admission import signal_digest
from .backoff import next_retry_at as compute_next_retry_at
from .errors import JudgmentProtected
from .evidence import MaterialInvalid, build_evidence_packet
from .judge import decide_disposition
from .timeval import compute


def queue(store) -> list[dict]:
    """Select only technical failures that are not yet protected."""
    return store.queue_needs_rejudge()


def _outcome(judgment_id: int, status: str, *, model_calls: int = 0, **extra) -> dict:
    return {"judgment_id": judgment_id, "status": status, "model_calls": model_calls, **extra}


def _refresh_failure(
    store,
    judgment_id: int,
    *,
    error_code: str,
    failure_reason: str,
    evidence: dict | None = None,
    now=None,
    previous_failures: int = 0,
    claim_id: str | None = None,
) -> tuple[dict | None, int | None]:
    """Advance the failure counter in place, or report a newly found protection."""
    try:
        attempts = store.record_rejudge_failure(
            judgment_id=judgment_id,
            error_code=error_code,
            failure_reason=failure_reason,
            evidence=evidence,
            last_failure_at=(
                now.isoformat(timespec="seconds") if hasattr(now, "isoformat") else None
            ),
            next_retry_at=(
                compute_next_retry_at(int(previous_failures or 0) + 1, now)
                if now is not None
                else None
            ),
            expected_claim_id=claim_id,
        )
    except JudgmentProtected as protected:
        return (
            _outcome(judgment_id, "protected", model_calls=1, reason=str(protected)),
            None,
        )
    return None, attempts


def apply(store, item: dict, spec, judge_client, *, claim_id: str | None = None) -> dict:
    """Re-run the judge and evidence check for one queued failure, then write back."""
    judgment_id = item["judgment_id"]
    lead_id = item["lead_id"]
    content_id = item["content_id"]

    recorded_rules = item.get("rules_fingerprint")
    recorded_judge = item.get("judge_version")
    # Never answer an old verdict with a different rule set or judge version.
    if recorded_rules is not None and recorded_rules != spec.rules_fingerprint:
        return _outcome(judgment_id, "skipped", reason="rules_fingerprint_mismatch")
    if recorded_judge is not None and recorded_judge != judge_client.version:
        return _outcome(judgment_id, "skipped", reason="judge_version_mismatch")

    current = store.judgment_for(lead_id, content_id, spec.rules_fingerprint, judge_client.version)
    if current is None or current["judgment_id"] != judgment_id:
        return _outcome(judgment_id, "skipped", reason="judgment_missing")
    if current["disposition"] != "needs_rejudge":
        return _outcome(judgment_id, "protected", reason="not_needs_rejudge")
    if store.has_human_decision(lead_id, content_id) or store.has_delivery(lead_id, content_id):
        return _outcome(judgment_id, "protected", reason="human_decision_or_delivery_exists")

    signal = store.signal_for_lead(lead_id, content_id)
    if signal is None:
        return _outcome(judgment_id, "skipped", reason="signal_missing")

    reply = judge_client.judge(signal, spec)
    transport = reply.get("transport") or {}
    if transport.get("outcome") != "ok":
        error_code = transport.get("error_code") or "JUDGE_ERROR"
        failure_reason = "transport: %s" % transport.get("outcome")
        failure_at = datetime.now().astimezone()
        protected, attempts = _refresh_failure(
            store,
            judgment_id,
            error_code=error_code,
            failure_reason=failure_reason,
            evidence={"transport": transport},
            now=failure_at,
            previous_failures=item.get("failure_count") or 0,
            claim_id=claim_id,
        )
        if protected is not None:
            return protected
        return _outcome(
            judgment_id,
            "still_failing",
            model_calls=1,
            error_code=error_code,
            failure_reason=failure_reason,
            attempts=attempts,
        )
    try:
        packet = build_evidence_packet(signal, reply.get("material"))
    except MaterialInvalid as failure:
        failure_reason = str(failure)
        failure_at = datetime.now().astimezone()
        protected, attempts = _refresh_failure(
            store,
            judgment_id,
            error_code="MATERIAL_UNVERIFIABLE",
            failure_reason=failure_reason,
            evidence={"material_error": failure_reason},
            now=failure_at,
            previous_failures=item.get("failure_count") or 0,
            claim_id=claim_id,
        )
        if protected is not None:
            return protected
        return _outcome(
            judgment_id,
            "still_failing",
            model_calls=1,
            error_code="MATERIAL_UNVERIFIABLE",
            failure_reason=failure_reason,
            attempts=attempts,
        )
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
            expected_rules_fingerprint=spec.rules_fingerprint,
            expected_judge_version=judge_client.version,
            expected_claim_id=claim_id,
        )
    except JudgmentProtected as protected:
        return _outcome(judgment_id, "protected", model_calls=1, reason=str(protected))
    if disposition in ("pending_review", "rejected"):
        store.cache_put(
            store.context.workspace,
            signal_digest(signal),
            spec.rules_fingerprint,
            judge_client.version,
            disposition,
            timeval_status,
            packet,
            reject_code=reject_code,
            reject_text=reject_text,
        )
    return _outcome(judgment_id, "rewritten", model_calls=1, disposition=disposition)


def run_rejudge(store, spec, judge_client) -> dict:
    """Rejudge every queued technical failure and report each outcome."""
    items = queue(store)
    results = [apply(store, item, spec, judge_client) for item in items]
    return {"processed": len(items), "results": results}
