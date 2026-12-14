"""The single judge flow: prefilter, cache, judge call, evidence check, decision.

A :class:`JudgeClient` returns only ``transport`` and ``material``; the business
disposition is decided here. The flow is: cheap prefilter (no model), admission
cache (re-checked against the time window), one judge call, material-only
evidence validation, then the disposition. A transport failure or an
unverifiable output becomes ``needs_rejudge`` (a technical failure, never a
quality rejection and never a cache entry). ``worth_promoting`` is the only
place a borderline rejection may be promoted, and it lives here, in the judge
layer, never in the storage/ingest split.
"""

from __future__ import annotations

from typing import Protocol

from .admission import cache_lookup, signal_digest
from .claims import enforce_voice_in_source
from .evidence import MaterialInvalid, build_evidence_packet
from .models import LeadSignal
from .prefilter import RejectReason, prefilter_list_item
from .timeval import compute

# Generic buyer-help language; it is not tied to any platform or sample.
_BUYER_HELP = (
    "looking for",
    "who to ask",
    "recommend",
    "any suggestions",
    "asking here",
    "outsourc",
    "outside team",
    "no in-house",
    "in-house",
    "we need",
    "we want",
    "need a",
    "want to",
)


class JudgeClient(Protocol):
    version: str

    def judge(self, signal: LeadSignal, spec) -> dict: ...


def _reject_reason_dict(reason: RejectReason | None) -> dict | None:
    return reason.as_dict() if isinstance(reason, RejectReason) else None


def worth_promoting(signal: LeadSignal, spec, packet: dict) -> bool:
    """Borderline promotion for a soft reason plus clear buyer-help language.

    Any exclusion token, a job object, an employment-type feed field or a pack
    hard-rule hit blocks promotion. The promotion must still pass quote
    verification against the source text.
    """
    text = (signal.text or "").lower()
    if any(token.lower() in text for token in spec.pack.exclude):
        return False
    if signal.locator.object_type == "job":
        return False
    extended = signal.extended or {}
    if extended.get("employment_type"):
        return False
    hard_rule = getattr(spec.pack, "hard_rule", None)
    if hard_rule is not None and hard_rule(signal, spec) is not None:
        return False
    soft = any(token.lower() in text for token in spec.pack.indirect_intent)
    direct = any(token.lower() in text for token in spec.pack.direct_demand)
    if not (soft or direct):
        return False
    if not any(marker in text for marker in _BUYER_HELP):
        return False
    claims = (packet or {}).get("claims") or []
    return not enforce_voice_in_source(claims, signal.text)


def decide_disposition(signal: LeadSignal, spec, packet: dict, timeval_status: str) -> tuple[str, str | None, str | None]:
    """Return (disposition, reject_code, reject_text)."""
    if timeval_status == "expired":
        return "rejected", "expired", "Past the task time window."
    text = (signal.text or "").lower()
    exclude = [token for token in spec.pack.exclude if token.lower() in text]
    if exclude:
        return "rejected", spec.pack.exclude_codes.get(exclude[0], "excluded"), "Excluded by pack rule."
    direct = [token for token in spec.pack.direct_demand if token.lower() in text]
    if direct:
        return "pending_review", None, None
    if worth_promoting(signal, spec, packet):
        return "pending_review", None, "Promoted borderline: clear buyer request."
    return "rejected", "no_demand", "No direct demand and not promotable."


def _timeval(signal: LeadSignal, spec) -> str:
    return compute(
        signal.published_at,
        now=spec.now,
        timezone=spec.timezone,
        time_window_days=spec.time_window_days,
        urgency_hours=spec.urgency_hours,
    ).status


def judge_batch(store, spec, judge_client, *, signals) -> dict:
    """Run the single flow for every distinct object already ingested."""
    workspace = store.context.workspace
    by_key: dict[str, LeadSignal] = {}
    for signal in signals:
        by_key.setdefault(signal.object_key, signal)

    objects: dict[str, dict] = {}
    model_calls = 0
    cache_hits = 0
    prefilter_rejects = 0
    quality_rejection_count_delta = 0
    failure_count_delta = 0

    for object_key, signal in by_key.items():
        lead = store.resolve_lead(spec.task_id, object_key)
        if lead is None:
            raise LookupError("lead_missing_for_judged_object: %s" % object_key)
        lead_id = lead["lead_id"]
        content_id = lead["content_id"]
        code = lead["code"]

        reason = prefilter_list_item(spec, signal)
        if reason is not None:
            prefilter_rejects += 1
            quality_rejection_count_delta += 1
            store.record_judgment(
                lead_id=lead_id,
                content_id=content_id,
                disposition="rejected",
                reject_code=reason.code,
                reject_text=reason.text,
                rules_fingerprint=spec.rules_fingerprint,
                judge_version=judge_client.version,
                timeval_status=None,
                evidence={"reject_reason": reason.as_dict()},
            )
            objects[object_key] = {
                "code": code,
                "disposition": "rejected",
                "model_calls": 0,
                "from_cache": False,
                "reject_reason": reason.as_dict(),
                "timeval_status": None,
            }
            continue

        digest = signal_digest(signal)
        cached = cache_lookup(
            store,
            workspace=workspace,
            digest=digest,
            rules_fingerprint=spec.rules_fingerprint,
            judge_version=judge_client.version,
            spec=spec,
            published_at=signal.published_at,
        )
        timeval_status = _timeval(signal, spec)
        if cached is not None:
            cache_hits += 1
            objects[object_key] = {
                "code": code,
                "disposition": cached["disposition"],
                "model_calls": 0,
                "from_cache": True,
                "reject_reason": None,
                "timeval_status": timeval_status,
            }
            continue

        model_calls += 1
        reply = judge_client.judge(signal, spec)
        transport = reply.get("transport") or {}
        outcome = transport.get("outcome")
        if outcome != "ok":
            failure_count_delta += 1
            error_code = transport.get("error_code") or "JUDGE_ERROR"
            store.record_judgment(
                lead_id=lead_id,
                content_id=content_id,
                disposition="needs_rejudge",
                rules_fingerprint=spec.rules_fingerprint,
                judge_version=judge_client.version,
                timeval_status=timeval_status,
                evidence={"transport": transport},
                error_code=error_code,
                attempts=transport.get("attempts"),
                failure_reason="transport: %s" % outcome,
                retryable=True,
            )
            objects[object_key] = {
                "code": code,
                "disposition": "needs_rejudge",
                "model_calls": 1,
                "from_cache": False,
                "reject_reason": None,
                "timeval_status": timeval_status,
                "error_code": error_code,
                "attempts": transport.get("attempts"),
                "failure_reason": "transport: %s" % outcome,
                "retryable": True,
            }
            continue

        try:
            packet = build_evidence_packet(signal, reply.get("material"))
        except MaterialInvalid as failure:
            failure_count_delta += 1
            store.record_judgment(
                lead_id=lead_id,
                content_id=content_id,
                disposition="needs_rejudge",
                rules_fingerprint=spec.rules_fingerprint,
                judge_version=judge_client.version,
                timeval_status=timeval_status,
                evidence={},
                error_code="MATERIAL_UNVERIFIABLE",
                attempts=transport.get("attempts"),
                failure_reason=str(failure),
                retryable=True,
            )
            objects[object_key] = {
                "code": code,
                "disposition": "needs_rejudge",
                "model_calls": 1,
                "from_cache": False,
                "reject_reason": None,
                "timeval_status": timeval_status,
                "error_code": "MATERIAL_UNVERIFIABLE",
                "attempts": transport.get("attempts"),
                "failure_reason": str(failure),
                "retryable": True,
            }
            continue

        disposition, reject_code, reject_text = decide_disposition(signal, spec, packet, timeval_status)
        if disposition == "rejected":
            quality_rejection_count_delta += 1
        store.record_judgment(
            lead_id=lead_id,
            content_id=content_id,
            disposition=disposition,
            reject_code=reject_code,
            reject_text=reject_text,
            rules_fingerprint=spec.rules_fingerprint,
            judge_version=judge_client.version,
            timeval_status=timeval_status,
            evidence=packet,
        )
        store.cache_put(
            workspace,
            digest,
            spec.rules_fingerprint,
            judge_client.version,
            disposition,
            timeval_status,
            packet,
        )
        objects[object_key] = {
            "code": code,
            "disposition": disposition,
            "model_calls": 1,
            "from_cache": False,
            "reject_reason": {"code": reject_code, "source": "pipeline_exclusion", "stage": "judge", "text": reject_text}
            if reject_code
            else None,
            "timeval_status": timeval_status,
        }

    dispositions: dict[str, int] = {}
    for entry in objects.values():
        dispositions[entry["disposition"]] = dispositions.get(entry["disposition"], 0) + 1
    return {
        "objects": objects,
        "dispositions": dispositions,
        "model_calls": model_calls,
        "cache_hits": cache_hits,
        "prefilter_rejects": prefilter_rejects,
        "quality_rejection_count_delta": quality_rejection_count_delta,
        "failure_count_delta": failure_count_delta,
    }
