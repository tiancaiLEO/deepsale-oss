"""Evidence-packet construction and material-only validation.

The judge must return material only. Any state key smuggled into the returned
body (``status``, ``verdict``, ``disposition``, ``decision``, ``approved``,
``rejected``, ``pending_review``, ``needs_rejudge``, ``final_state``,
``ingest_status``) is a hard rejection: the pipeline decides the business state
and never copies it from the model. Text claims are verified against the source;
the packet keeps ``VERIFIED`` / ``INFERRED`` / ``UNKNOWN`` annotations and the
model's ``unknowns`` list.

Phase 1.1 adds a structured 8-field semantic path (``high_ticket_v1``) while
preserving the Phase 1 ``claims`` path byte-for-byte when the material does not
carry the semantic schema.
"""

from __future__ import annotations

from .claims import enforce_voice_in_source
from .prefilter import extract_signal_parts

FORBIDDEN_MATERIAL_KEYS = frozenset(
    {
        "status",
        "verdict",
        "disposition",
        "decision",
        "approved",
        "rejected",
        "pending_review",
        "needs_rejudge",
        "final_state",
        "ingest_status",
    }
)

SEMANTIC_CLASSIFICATIONS = frozenset(
    {
        "buyer_active",
        "seller_ad",
        "past_recap",
        "guide_share",
        "peer_or_job_seeker",
        "noise",
    }
)
SEMANTIC_WINDOWS = frozenset({"open", "closed", "unknown"})
SEMANTIC_SIDES = frozenset({"client", "agency", "headhunter", "unknown"})
SEMANTIC_REQUIRED_FIELDS = (
    "task_match",
    "classification",
    "side",
    "window",
    "worth_following",
    "confidence",
    "evidence_quote",
    "reason",
)


class MaterialInvalid(RuntimeError):
    code = "material_invalid"


def _find_forbidden(node, found: set) -> set:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in FORBIDDEN_MATERIAL_KEYS:
                found.add(key)
            _find_forbidden(value, found)
    elif isinstance(node, list):
        for item in node:
            _find_forbidden(item, found)
    return found


def region_basis(signal, material) -> str:
    """Classify how a region is evidenced: text_and_structured, structured_only or unknown."""
    if material is None or not isinstance(material, dict):
        return "unknown"
    claims = material.get("claims") or []
    region_claims = [claim for claim in claims if isinstance(claim, dict) and claim.get("kind") == "region"]
    city = getattr(signal, "city", None)
    text = getattr(signal, "text", None) or ""
    has_text_region = any(claim.get("evidence_basis") == "text" for claim in region_claims)
    if city and city in text and has_text_region:
        return "text_and_structured"
    if city:
        return "structured_only"
    return "unknown"


def verify_evidence_quote(quote: str, author_source: str) -> tuple[bool, str, bool]:
    """Verify a quote against author-only source text.

    Returns ``(ok, repaired_quote, repaired)``. Never falls back to title or
    bystander comments; the caller supplies the author-only source.
    """
    if not isinstance(quote, str) or not quote.strip():
        return False, "", False
    if not isinstance(author_source, str):
        author_source = ""
    if quote in author_source:
        return True, quote, False
    normalized_quote = "".join(quote.split())
    normalized_source = "".join(author_source.split())
    if normalized_quote and normalized_quote in normalized_source:
        return True, quote.strip(), False
    cleaned = quote.strip().strip("“”\"'").strip()
    if cleaned:
        for length in (30, 20, 12, 8):
            if len(cleaned) < length:
                continue
            fragment = cleaned[:length]
            normalized_fragment = "".join(fragment.split())
            if len(normalized_fragment) < 8:
                continue
            if fragment in author_source:
                return True, fragment, True
            if normalized_fragment and normalized_fragment in normalized_source:
                return True, fragment, True
    return False, "", False


def _semantic_flag(material: dict) -> bool:
    return any(field_name in material for field_name in SEMANTIC_REQUIRED_FIELDS)


def _validate_semantic_material(signal, material: dict) -> dict:
    for field_name in SEMANTIC_REQUIRED_FIELDS:
        if field_name not in material:
            raise MaterialInvalid("semantic_missing_field:%s" % field_name)
    task_match = material["task_match"]
    worth_following = material["worth_following"]
    classification = material["classification"]
    side = material["side"]
    window = material["window"]
    confidence = material["confidence"]
    quote = material["evidence_quote"]
    reason = material["reason"]
    if not isinstance(task_match, bool):
        raise MaterialInvalid("semantic_invalid_field:task_match")
    if not isinstance(worth_following, bool):
        raise MaterialInvalid("semantic_invalid_field:worth_following")
    if not isinstance(classification, str) or classification not in SEMANTIC_CLASSIFICATIONS:
        raise MaterialInvalid("semantic_invalid_field:classification")
    if not isinstance(side, str) or side not in SEMANTIC_SIDES:
        raise MaterialInvalid("semantic_invalid_field:side")
    if not isinstance(window, str) or window not in SEMANTIC_WINDOWS:
        raise MaterialInvalid("semantic_invalid_field:window")
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or confidence != confidence
        or not (0.0 <= float(confidence) <= 1.0)
    ):
        raise MaterialInvalid("semantic_invalid_field:confidence")
    if not isinstance(quote, str) or not quote.strip():
        raise MaterialInvalid("semantic_invalid_field:evidence_quote")
    if not isinstance(reason, str) or not reason.strip():
        raise MaterialInvalid("semantic_invalid_field:reason")
    if worth_following and (
        classification != "buyer_active" or window != "open" or task_match is False
    ):
        raise MaterialInvalid("inconsistent_semantic_verdict")

    parts = extract_signal_parts(signal)
    verified, repaired_quote, repaired = verify_evidence_quote(
        quote, parts["author_text"]
    )
    if not verified:
        raise MaterialInvalid("evidence_quote_not_in_author_source")

    raw_missing = material.get("missing_fields", [])
    if raw_missing is None:
        raw_missing = []
    if not isinstance(raw_missing, (list, tuple)) or not all(
        isinstance(item, str) and item.strip() for item in raw_missing
    ):
        raise MaterialInvalid("semantic_invalid_field:missing_fields")
    missing_fields = list(dict.fromkeys(item.strip() for item in raw_missing))

    raw_unknowns = material.get("unknowns", [])
    if isinstance(raw_unknowns, list):
        unknowns = [item for item in raw_unknowns if isinstance(item, str)]
    else:
        unknowns = []
    for item in missing_fields:
        if item not in unknowns:
            unknowns.append(item)

    claims = []
    if classification == "buyer_active":
        claims.append(
            {
                "claim_id": "semantic-demand",
                "kind": "need_evidence",
                "value": "buyer_active",
                "quote": repaired_quote,
                "evidence_basis": "text",
                "status": "VERIFIED",
            }
        )

    return {
        "schema": "high_ticket_v1",
        "task_match": task_match,
        "classification": classification,
        "side": side,
        "window": window,
        "worth_following": worth_following,
        "confidence": float(confidence),
        "evidence_quote": repaired_quote,
        "quote_repaired": bool(repaired),
        "reason": reason,
        "missing_fields": missing_fields,
        "claims": claims,
        "unknowns": unknowns,
        "region_basis": region_basis(signal, material),
    }


def build_evidence_packet(signal, material) -> dict:
    """Validate material-only output and build the annotated evidence packet."""
    if material is None:
        raise MaterialInvalid("material_missing")
    if not isinstance(material, dict):
        raise MaterialInvalid("material_not_an_object")
    forbidden = _find_forbidden(material, set())
    if forbidden:
        raise MaterialInvalid("forbidden_state_key: %s" % ",".join(sorted(forbidden)))
    if _semantic_flag(material):
        if "claims" in material:
            raise MaterialInvalid("mixed_claims_and_semantic_material")
        return _validate_semantic_material(signal, material)
    if "claims" not in material:
        raise MaterialInvalid("material_contract_missing")
    claims = material.get("claims")
    if not isinstance(claims, list):
        raise MaterialInvalid("claims_not_a_list")
    text = getattr(signal, "text", None) or ""
    problems = enforce_voice_in_source(claims, text)
    if problems:
        raise MaterialInvalid("; ".join(problems))
    annotated = []
    for index, claim in enumerate(claims, start=1):
        if not isinstance(claim, dict):
            raise MaterialInvalid("claim_not_an_object#%d" % index)
        basis = claim.get("evidence_basis")
        if basis == "text":
            status = "VERIFIED"
        elif basis in ("structured_only", "text_and_structured"):
            status = "INFERRED"
        else:
            status = "UNKNOWN"
        sanitized = {}
        for key in ("kind", "value", "quote", "evidence_basis"):
            if key in claim:
                sanitized[key] = claim[key]
        sanitized["claim_id"] = "claim-%d" % index
        sanitized["status"] = status
        annotated.append(sanitized)
    unknowns = material.get("unknowns")
    if not isinstance(unknowns, list):
        unknowns = []
    return {
        "claims": annotated,
        "unknowns": list(unknowns),
        "region_basis": region_basis(signal, material),
    }
