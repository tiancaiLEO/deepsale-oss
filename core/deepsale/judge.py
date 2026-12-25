"""The single judge flow: prefilter, cache, judge call, evidence check, decision.

A :class:`JudgeClient` returns only ``transport`` and ``material``; the business
disposition is decided here. The flow is: cheap prefilter (no model), admission
cache (re-checked against the time window), one judge call, material-only
evidence validation, then the disposition. A transport failure or an
unverifiable output becomes ``needs_rejudge`` (a technical failure, never a
quality rejection and never a cache entry).

A cached verdict is reused as a *judgment too*: when a repeat observation hits the
cache, the reused disposition is written into the judgment table (unless a human
decision or a delivery already protects that lead) and its reject reason is
carried through, so a cached rejection never comes back as an unexplained
``None``.

``pending_review`` is never reached on body keywords alone. The task's named
signal exclusions (on-site employment, seller self-promotion) and the pack's hard
rule run first, and the packet must then contain at least one verified,
substantive claim about a buyer's own demand. ``worth_promoting`` is the only
place a borderline rejection may be promoted, and it lives here, in the judge
layer, never in the storage/ingest split.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Protocol

from .admission import cache_lookup, signal_digest
from .backoff import next_retry_at as compute_next_retry_at
from .claims import enforce_voice_in_source
from .evidence import MaterialInvalid, build_evidence_packet
from .errors import JudgmentProtected
from .models import LeadSignal
from .prefilter import (
    RejectReason,
    evaluate_declarative_rules,
    extract_signal_parts,
    has_closure_signal,
    prefilter_list_item,
    strip_hashtags,
)
from .timeval import check_text_dates, compute

# Generic buyer-help language; it is not tied to any platform or sample. "no
# in-house" is a buyer's problem statement, while a bare "in-house" is just as
# often a seller boasting about capacity, so only the negated form is a signal.
_BUYER_HELP = (
    "looking for",
    "who to ask",
    "recommend",
    "any suggestions",
    "asking here",
    "outsourc",
    "outside team",
    "no in-house",
    "we need",
    "we want",
    "need a",
    "want to",
)

# Claim kinds that can carry a buyer's own demand. A region, a compensation band
# or an employment type is evidence *about* an object, not of a purchase intent.
_SUBSTANTIVE_CLAIM_KINDS = frozenset({"buyer_identity", "need_evidence", "task_match", "intent"})
_SELLER_CLAIM_KINDS = frozenset({"seller_self_promotion", "service_offer", "advertising"})
_EMPLOYMENT_CLAIM_KINDS = frozenset({"employment_type", "attendance_required"})
# Values only a seller, an employer or a recruiter would produce.
_COUNTER_VALUES = frozenset(
    {"seller", "vendor", "employer", "recruiter", "self_promotion", "service_provider", "job_seeker"}
)
_ONSITE_TOKENS = (
    "full_time",
    "fulltime",
    "full-time",
    "onsite",
    "on_site",
    "on-site",
    "in_office",
    "in-office",
)
_SIGNAL_CODES = {
    "full_time_onsite_employment": (
        "fulltime_onsite_position",
        "Full-time on-site employment, not an outsourcing purchase.",
    ),
    "seller_self_promotion": (
        "seller_self_promotion",
        "Seller self-promotion rather than buyer demand.",
    ),
}


class JudgeClient(Protocol):
    version: str

    def judge(self, signal: LeadSignal, spec) -> dict: ...


def _reject_reason_dict(reason: RejectReason | None) -> dict | None:
    return reason.as_dict() if isinstance(reason, RejectReason) else None


def _reject_reason(reject_code: str | None, reject_text: str | None) -> dict | None:
    if not reject_code:
        return None
    return {"code": reject_code, "source": "pipeline_exclusion", "stage": "judge", "text": reject_text}


def _claims_of(packet: dict) -> list[dict]:
    claims = (packet or {}).get("claims")
    if not isinstance(claims, list):
        return []
    return [claim for claim in claims if isinstance(claim, dict)]


def _is_counter_value(value) -> bool:
    if not isinstance(value, str):
        return False
    folded = value.strip().casefold()
    return any(marker in folded for marker in _COUNTER_VALUES)


def verified_demand_claims(packet: dict) -> list[dict]:
    """Verified claims that are about a buyer's own need, not about anything else."""
    verified = []
    for claim in _claims_of(packet):
        if claim.get("status") != "VERIFIED":
            continue
        if claim.get("kind") not in _SUBSTANTIVE_CLAIM_KINDS:
            continue
        if _is_counter_value(claim.get("value")):
            continue
        verified.append(claim)
    return verified


def _looks_like_onsite_employment(value) -> bool:
    if not isinstance(value, str):
        return False
    folded = value.strip().casefold()
    return any(token in folded for token in _ONSITE_TOKENS)


def _counter_signal(claims: list[dict], names=None) -> str | None:
    """A model-supplied counter-identity claim, even beside ordinary evidence.

    A packet may contain a normal ``need_evidence`` claim *and* a verified
    ``buyer_identity`` whose value says seller, vendor, employer or recruiter.
    The counter-claim is not a second opinion to be filtered out: it names the
    author as the wrong side of the transaction, so the named task exclusion
    must reject the object before any demand claim can promote it.

    Every counter claim is scanned, not only the first one: a packet can name a
    seller identity *and* an employer identity, and the earlier claim must never
    mask a later exclusion the task actually enables.
    """
    for claim in claims:
        if not _is_counter_value(claim.get("value")):
            continue
        folded = str(claim.get("value") or "").strip().casefold()
        signal = (
            "full_time_onsite_employment"
            if any(marker in folded for marker in ("employer", "recruiter", "job_seeker"))
            else "seller_self_promotion"
        )
        if names is None or signal in names:
            return signal
    return None


def _looks_like_self_promotion(extended: dict, claims: list[dict]) -> bool:
    for key in ("self_promotion", "seller_self_promotion"):
        if extended.get(key) is True:
            return True
    for key in ("author_role", "intent"):
        value = extended.get(key)
        if isinstance(value, str) and value.strip().casefold() in {
            "seller",
            "vendor",
            "service_provider",
        }:
            return True
    return any(claim.get("kind") in _SELLER_CLAIM_KINDS for claim in claims)


def _signal_code(spec, name: str) -> tuple[str, str]:
    default_code, default_text = _SIGNAL_CODES[name]
    return str(spec.pack.exclude_codes.get(name, default_code)), default_text


def exclusion_reason(signal: LeadSignal, spec, packet: dict) -> tuple[str, str] | None:
    """Named task exclusions that a body-keyword match must never override."""
    names = {str(name) for name in spec.exclude_signals or ()}
    if not names:
        return None
    extended = signal.extended or {}
    claims = _claims_of(packet)
    counter = _counter_signal(claims, names)
    if counter is not None:
        return _signal_code(spec, counter)
    if "full_time_onsite_employment" in names:
        claim_employment = any(
            claim.get("kind") in _EMPLOYMENT_CLAIM_KINDS
            and _looks_like_onsite_employment(claim.get("value"))
            for claim in claims
        )
        if (
            signal.locator.object_type == "job"
            or _looks_like_onsite_employment(extended.get("employment_type"))
            or claim_employment
        ):
            return _signal_code(spec, "full_time_onsite_employment")
    if "seller_self_promotion" in names and _looks_like_self_promotion(extended, claims):
        return _signal_code(spec, "seller_self_promotion")
    return None


def _pack_hard_rule_reason(signal: LeadSignal, spec) -> tuple[str, str] | None:
    hard_rule = getattr(spec.pack, "hard_rule", None)
    if hard_rule is None:
        return None
    reason = hard_rule(signal, spec)
    if reason is None:
        return None
    if isinstance(reason, RejectReason):
        return reason.code, reason.text
    if isinstance(reason, dict):
        return str(reason.get("code") or "excluded"), str(reason.get("text") or "")
    return "excluded", ""


def worth_promoting(signal: LeadSignal, spec, packet: dict) -> bool:
    """Borderline promotion for a soft reason plus clear buyer-help language.

    Any exclusion token, a job object, an employment-type feed field, a named
    task exclusion or a pack hard-rule hit blocks promotion. The packet must also
    carry a verified substantive claim, so an empty claim list can never be
    promoted by "no problems found". The promotion must still pass quote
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
    if exclusion_reason(signal, spec, packet) is not None:
        return False
    if _pack_hard_rule_reason(signal, spec) is not None:
        return False
    soft = any(token.lower() in text for token in spec.pack.indirect_intent)
    direct = any(token.lower() in text for token in spec.pack.direct_demand)
    if not (soft or direct):
        return False
    if not any(marker in text for marker in _BUYER_HELP):
        return False
    claims = _claims_of(packet)
    if not verified_demand_claims(packet):
        return False
    return not enforce_voice_in_source(claims, signal.text)


def _semantic_decide(signal: LeadSignal, spec, packet: dict, timeval_status: str) -> tuple[str, str | None, str | None]:
    if getattr(spec, "strict_time_window", False) and timeval_status == "unknown":
        return (
            "rejected",
            "publish_time_unknown",
            "Publish time is unknown; task requires a strict time window.",
        )
    if timeval_status == "expired":
        return "rejected", "expired", "Past the task time window."
    parts = extract_signal_parts(signal)
    dates = check_text_dates(parts["title"], parts["body"], now=spec.now)
    if dates["expired"]:
        return "rejected", "event_date_expired", "Event date in source text has already passed."
    if dates["conflict"]:
        packet["date_conflict"] = True
    for comment in parts["author_comments"]:
        if has_closure_signal(comment) is not None:
            return "rejected", "author_comment_closed", "Author closed the demand in comments."
    named = exclusion_reason(signal, spec, packet)
    if named is not None:
        return "rejected", named[0], named[1]
    text = (signal.text or "").lower()
    exclude = [token for token in spec.pack.exclude if token.lower() in text]
    if exclude:
        return "rejected", spec.pack.exclude_codes.get(exclude[0], "excluded"), "Excluded by pack rule."
    feedback_tokens = getattr(spec.pack, "feedback_exclude", ()) or ()
    if feedback_tokens:
        stripped = strip_hashtags(
            "\n".join(part for part in (parts["title"], parts["body"], parts["cover"]) if part)
        ).casefold()
        for token in feedback_tokens:
            if token.casefold() in stripped:
                return "rejected", "feedback_excluded", "Feedback exclusion token matched in source text."
    hard = _pack_hard_rule_reason(signal, spec)
    if hard is not None:
        return "rejected", hard[0], hard[1]
    declarative = evaluate_declarative_rules(spec.pack, signal, stage="judge")
    if declarative is not None:
        return "rejected", declarative.code, declarative.text
    side = packet.get("side")
    if side in (getattr(spec.pack, "excluded_sides", ()) or ()):
        return "rejected", "excluded_side:%s" % side, "Excluded demand side: %s." % side
    classification = packet.get("classification")
    if classification != "buyer_active":
        return (
            "rejected",
            "semantic_classification:%s" % classification,
            "Semantic classification is not buyer_active: %s." % classification,
        )
    window = packet.get("window")
    if window != "open":
        return (
            "rejected",
            "semantic_window:%s" % window,
            "Demand window is not open: %s." % window,
        )
    if packet.get("task_match") is False:
        return "rejected", "task_mismatch", "Task does not match the pack task."
    if packet.get("worth_following") is not True:
        return "rejected", "not_worth_following", "Semantic verdict says not worth following."

    author_text = parts["author_text"]
    folded_author = author_text.casefold()
    hits: list[str] = []
    missing_fields = list(packet.get("missing_fields") or [])
    unknowns = list(packet.get("unknowns") or [])
    for preference in getattr(spec.pack, "soft_preferences", ()) or ():
        matched = any(cue.casefold() in folded_author for cue in preference.boost_any)
        if matched:
            if preference.id not in hits:
                hits.append(preference.id)
        elif preference.missing_field:
            if preference.missing_field not in missing_fields:
                missing_fields.append(preference.missing_field)
            if preference.missing_field not in unknowns:
                unknowns.append(preference.missing_field)
    for field in getattr(spec.pack, "required_fields", ()) or ():
        if field.casefold() in folded_author:
            continue
        if field not in missing_fields:
            missing_fields.append(field)
        if field not in unknowns:
            unknowns.append(field)
    packet["missing_fields"] = missing_fields
    packet["unknowns"] = unknowns
    packet["soft_preference_hits"] = hits
    packet["intent_tier"] = "high" if hits else "standard"
    return "pending_review", None, None


def decide_disposition(signal: LeadSignal, spec, packet: dict, timeval_status: str) -> tuple[str, str | None, str | None]:
    """Return (disposition, reject_code, reject_text)."""
    if isinstance(packet, dict) and packet.get("schema") == "high_ticket_v1":
        return _semantic_decide(signal, spec, packet, timeval_status)
    if getattr(spec, "strict_time_window", False) and timeval_status == "unknown":
        return (
            "rejected",
            "publish_time_unknown",
            "Publish time is unknown; task requires a strict time window.",
        )
    if timeval_status == "expired":
        return "rejected", "expired", "Past the task time window."
    # The task's named exclusions and the pack's own rules are checked before any
    # body keyword can promote the object to review.
    named = exclusion_reason(signal, spec, packet)
    if named is not None:
        return "rejected", named[0], named[1]
    text = (signal.text or "").lower()
    exclude = [token for token in spec.pack.exclude if token.lower() in text]
    if exclude:
        return "rejected", spec.pack.exclude_codes.get(exclude[0], "excluded"), "Excluded by pack rule."
    hard = _pack_hard_rule_reason(signal, spec)
    if hard is not None:
        return "rejected", hard[0], hard[1]
    # Body keywords alone are not demand: without a verified substantive claim
    # the object cannot be promoted to review.
    if not verified_demand_claims(packet):
        return "rejected", "no_verified_demand_evidence", "No verified buyer or demand evidence in the packet."
    direct = [token for token in spec.pack.direct_demand if token.lower() in text]
    if direct:
        return "pending_review", None, None
    if worth_promoting(signal, spec, packet):
        return "pending_review", None, "Promoted borderline: clear buyer request."
    return "rejected", "no_demand", "No direct demand and not promotable."


def _signal_time_candidates(signal: LeadSignal) -> list:
    extended = getattr(signal, "extended", None)
    candidates: list = []
    if isinstance(extended, dict):
        list_time = extended.get("list_time")
        if list_time not in (None, ""):
            candidates.append(list_time)
    published = getattr(signal, "published_at", None)
    if published not in (None, "") and published not in candidates:
        candidates.append(published)
    return candidates


def _signal_time_value(signal: LeadSignal):
    candidates = _signal_time_candidates(signal)
    return candidates[0] if candidates else None


def _timeval(signal: LeadSignal, spec) -> str:
    candidates = _signal_time_candidates(signal)
    if not candidates:
        candidates = [None]
    last_status = "unknown"
    for value in candidates:
        status = compute(
            value,
            now=spec.now,
            timezone=spec.timezone,
            time_window_days=spec.time_window_days,
            urgency_hours=spec.urgency_hours,
        ).status
        if status != "unknown":
            return status
        last_status = status
    return last_status


def _judge_model_object(
    store,
    spec,
    judge_client,
    signal,
    lead,
    code,
    *,
    timeval_status: str,
    previous,
) -> dict:
    """Claim one judgment identity, call the model, then write back safely."""
    lead_id = lead["lead_id"]
    content_id = lead["content_id"]
    claim_judgment_id = None
    claim_id = None
    if previous is not None and previous.get("disposition") == "needs_rejudge":
        claim_judgment_id = int(previous["judgment_id"])
        claim_id = "judge-%s" % secrets.token_hex(8)
        moment = datetime.now().astimezone()
        claimed = store.claim_rejudge_item(
            claim_judgment_id,
            claim_id,
            moment.isoformat(timespec="seconds"),
            (moment - timedelta(minutes=5)).isoformat(timespec="seconds"),
        )
        if not claimed:
            return {
                "model_calls": 0,
                "quality_rejection_count_delta": 0,
                "failure_count_delta": 0,
                "object": {
                    "code": code,
                    "disposition": "needs_rejudge",
                    "model_calls": 0,
                    "from_cache": False,
                    "reject_reason": None,
                    "timeval_status": timeval_status,
                    "error_code": previous.get("error_code"),
                    "attempts": previous.get("attempts"),
                    "failure_reason": previous.get("failure_reason"),
                    "failure_count": int(previous.get("failure_count") or 0),
                    "retryable": True,
                    "concurrent_skip": True,
                },
            }
    try:
        reply = judge_client.judge(signal, spec)
        transport = reply.get("transport") or {}
        outcome = transport.get("outcome")
        previous_count = (
            int(previous.get("failure_count") or 0)
            if previous is not None
            and previous.get("disposition") == "needs_rejudge"
            else 0
        )
        if outcome != "ok":
            error_code = transport.get("error_code") or "JUDGE_ERROR"
            failure_at = datetime.now().astimezone()
            failure_count = previous_count + 1
            failure_reason = "transport: %s" % outcome
            try:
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
                    failure_reason=failure_reason,
                    retryable=True,
                    failure_count=failure_count,
                    last_failure_at=failure_at.isoformat(timespec="seconds"),
                    next_retry_at=compute_next_retry_at(
                        failure_count, failure_at
                    ),
                    expected_claim_id=claim_id,
                )
            except JudgmentProtected as protected:
                return {
                    "model_calls": 1,
                    "quality_rejection_count_delta": 0,
                    "failure_count_delta": 0,
                    "object": {
                        "code": code,
                        "disposition": "needs_rejudge",
                        "model_calls": 1,
                        "from_cache": False,
                        "reject_reason": None,
                        "timeval_status": timeval_status,
                        "protected": True,
                        "reason": str(protected),
                    },
                }
            return {
                "model_calls": 1,
                "quality_rejection_count_delta": 0,
                "failure_count_delta": 1,
                "object": {
                    "code": code,
                    "disposition": "needs_rejudge",
                    "model_calls": 1,
                    "from_cache": False,
                    "reject_reason": None,
                    "timeval_status": timeval_status,
                    "error_code": error_code,
                    "attempts": transport.get("attempts"),
                    "failure_reason": failure_reason,
                    "failure_count": failure_count,
                    "retryable": True,
                },
            }
        try:
            packet = build_evidence_packet(signal, reply.get("material"))
        except MaterialInvalid as failure:
            failure_at = datetime.now().astimezone()
            failure_count = previous_count + 1
            failure_reason = str(failure)
            try:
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
                    failure_reason=failure_reason,
                    retryable=True,
                    failure_count=failure_count,
                    last_failure_at=failure_at.isoformat(timespec="seconds"),
                    next_retry_at=compute_next_retry_at(
                        failure_count, failure_at
                    ),
                    expected_claim_id=claim_id,
                )
            except JudgmentProtected as protected:
                return {
                    "model_calls": 1,
                    "quality_rejection_count_delta": 0,
                    "failure_count_delta": 0,
                    "object": {
                        "code": code,
                        "disposition": "needs_rejudge",
                        "model_calls": 1,
                        "from_cache": False,
                        "reject_reason": None,
                        "timeval_status": timeval_status,
                        "protected": True,
                        "reason": str(protected),
                    },
                }
            return {
                "model_calls": 1,
                "quality_rejection_count_delta": 0,
                "failure_count_delta": 1,
                "object": {
                    "code": code,
                    "disposition": "needs_rejudge",
                    "model_calls": 1,
                    "from_cache": False,
                    "reject_reason": None,
                    "timeval_status": timeval_status,
                    "error_code": "MATERIAL_UNVERIFIABLE",
                    "attempts": transport.get("attempts"),
                    "failure_reason": failure_reason,
                    "failure_count": failure_count,
                    "retryable": True,
                },
            }

        disposition, reject_code, reject_text = decide_disposition(
            signal, spec, packet, timeval_status
        )
        item_model_calls = 1
        borderline_failed = False
        if (
            disposition == "rejected"
            and reject_code == "task_mismatch"
            and packet.get("classification") == "buyer_active"
            and packet.get("window") == "open"
        ):
            review_hook = getattr(judge_client, "review_borderline", None)
            if callable(review_hook):
                review_skipped = False
                try:
                    reviewed = review_hook(signal, spec)
                except MaterialInvalid:
                    reviewed = None
                else:
                    review_skipped = reviewed is None
                if not review_skipped:
                    item_model_calls = 2
                    reviewed_material = None
                    review_ok = False
                    if isinstance(reviewed, dict):
                        if "transport" in reviewed or "material" in reviewed:
                            review_transport = reviewed.get("transport") or {}
                            reviewed_material = reviewed.get("material")
                            review_ok = (
                                not review_transport
                                or review_transport.get("outcome") == "ok"
                            )
                        else:
                            reviewed_material = reviewed
                            review_ok = True
                    if review_ok and reviewed_material is not None:
                        try:
                            reviewed_packet = build_evidence_packet(
                                signal, reviewed_material
                            )
                        except MaterialInvalid:
                            reviewed_packet = None
                            borderline_failed = True
                        if reviewed_packet is not None:
                            packet = reviewed_packet
                            disposition, reject_code, reject_text = decide_disposition(
                                signal, spec, packet, timeval_status
                            )
                    else:
                        borderline_failed = True
        try:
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
                expected_claim_id=claim_id,
            )
        except JudgmentProtected as protected:
            return {
                "model_calls": item_model_calls,
                "quality_rejection_count_delta": 0,
                "failure_count_delta": 0,
                "object": {
                    "code": code,
                    "disposition": "needs_rejudge",
                    "model_calls": item_model_calls,
                    "from_cache": False,
                    "reject_reason": None,
                    "timeval_status": timeval_status,
                    "protected": True,
                    "reason": str(protected),
                },
            }
        if not borderline_failed:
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
        return {
            "model_calls": item_model_calls,
            "quality_rejection_count_delta": 1 if disposition == "rejected" else 0,
            "failure_count_delta": 0,
            "object": {
                "code": code,
                "disposition": disposition,
                "model_calls": item_model_calls,
                "from_cache": False,
                "reject_reason": _reject_reason(reject_code, reject_text),
                "timeval_status": timeval_status,
            },
        }
    finally:
        if claim_judgment_id is not None and claim_id is not None:
            try:
                store.release_rejudge_claim(claim_judgment_id, claim_id)
            except Exception:
                pass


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
            published_at=_signal_time_value(signal),
            signal=signal,
        )
        timeval_status = _timeval(signal, spec)
        if cached is not None:
            cache_hits += 1
            cached_disposition = cached["disposition"]
            cached_code = cached.get("reject_code")
            cached_text = cached.get("reject_text")
            # Reuse the verdict as a judgment too, unless a human decision or a
            # delivery already covers this lead and content revision.
            if store.judgment_for(
                lead_id, content_id, spec.rules_fingerprint, judge_client.version
            ) is None and not (
                store.has_human_decision(lead_id, content_id) or store.has_delivery(lead_id, content_id)
            ):
                store.record_judgment(
                    lead_id=lead_id,
                    content_id=content_id,
                    disposition=cached_disposition,
                    reject_code=cached_code,
                    reject_text=cached_text,
                    rules_fingerprint=spec.rules_fingerprint,
                    judge_version=judge_client.version,
                    timeval_status=timeval_status,
                    evidence=cached.get("evidence") or {},
                )
            objects[object_key] = {
                "code": code,
                "disposition": cached_disposition,
                "model_calls": 0,
                "from_cache": True,
                "reject_reason": _reject_reason(cached_code, cached_text),
                "timeval_status": timeval_status,
            }
            continue

        previous_failure = store.judgment_for(
            lead_id, content_id, spec.rules_fingerprint, judge_client.version
        )
        result = _judge_model_object(
            store,
            spec,
            judge_client,
            signal,
            lead,
            code,
            timeval_status=timeval_status,
            previous=previous_failure,
        )
        model_calls += int(result["model_calls"])
        quality_rejection_count_delta += int(
            result["quality_rejection_count_delta"]
        )
        failure_count_delta += int(result["failure_count_delta"])
        objects[object_key] = result["object"]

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
