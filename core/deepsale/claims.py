"""Voice-in-source verification for judge material.

Every claim whose ``evidence_basis`` is ``"text"`` must carry a non-empty
``quote`` that is a verbatim substring of the signal's source text. Deleting or
tampering with that fragment makes the claim fail. Platform-structured fields
are not text evidence: a claim relying on a feed field must use a different
``evidence_basis`` and is never treated as a quote here.
"""

from __future__ import annotations


def enforce_voice_in_source(claims, text: str) -> list[str]:
    """Return the list of problems; an empty list means the claims pass."""
    source = text if isinstance(text, str) else ""
    problems: list[str] = []
    for index, claim in enumerate(claims or [], start=1):
        if not isinstance(claim, dict):
            problems.append("claim_not_an_object#%d" % index)
            continue
        basis = claim.get("evidence_basis")
        if basis != "text":
            continue
        quote = claim.get("quote")
        if not isinstance(quote, str) or not quote:
            problems.append("text_claim_missing_quote#%d" % index)
            continue
        if quote not in source:
            problems.append("quote_not_in_source#%d" % index)
    return problems


def quotes_verified(signal, packet: dict) -> bool:
    """True when every text claim in a built packet still traces to the source."""
    text = getattr(signal, "text", None) or ""
    claims = (packet or {}).get("claims") or []
    return not enforce_voice_in_source(claims, text)
