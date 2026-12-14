"""Evidence-packet construction and material-only validation.

The judge must return material only. Any state key smuggled into the returned
body (``status``, ``verdict``, ``disposition``, ``decision``, ``approved``,
``rejected``, ``pending_review``, ``needs_rejudge``, ``final_state``,
``ingest_status``) is a hard rejection: the pipeline decides the business state
and never copies it from the model. Text claims are verified against the source;
the packet keeps ``VERIFIED`` / ``INFERRED`` / ``UNKNOWN`` annotations and the
model's ``unknowns`` list.
"""

from __future__ import annotations

from .claims import enforce_voice_in_source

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


def build_evidence_packet(signal, material) -> dict:
    """Validate material-only output and build the annotated evidence packet."""
    if material is None:
        raise MaterialInvalid("material_missing")
    if not isinstance(material, dict):
        raise MaterialInvalid("material_not_an_object")
    forbidden = _find_forbidden(material, set())
    if forbidden:
        raise MaterialInvalid("forbidden_state_key: %s" % ",".join(sorted(forbidden)))
    claims = material.get("claims") or []
    if not isinstance(claims, list):
        raise MaterialInvalid("claims_not_a_list")
    text = getattr(signal, "text", None) or ""
    problems = enforce_voice_in_source(claims, text)
    if problems:
        raise MaterialInvalid("; ".join(problems))
    annotated = []
    for claim in claims:
        if not isinstance(claim, dict):
            raise MaterialInvalid("claim_not_an_object")
        basis = claim.get("evidence_basis")
        if basis == "text":
            status = "VERIFIED"
        elif basis in ("structured_only", "text_and_structured"):
            status = "INFERRED"
        else:
            status = "UNKNOWN"
        annotated.append({**claim, "status": status})
    unknowns = material.get("unknowns")
    if not isinstance(unknowns, list):
        unknowns = []
    return {
        "claims": annotated,
        "unknowns": list(unknowns),
        "region_basis": region_basis(signal, material),
    }
