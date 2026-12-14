"""Cheap, model-free screening driven only by the frozen task snapshot.

The prefilter never calls the judge. It runs the pack's hard rule (if any) and
its exclusion tokens, and returns a queryable :class:`RejectReason` for every
dropped item. The same text under a different pack can therefore reach a
different conclusion with no model call at all.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import LeadSignal


@dataclass(frozen=True)
class RejectReason:
    code: str
    source: str = "pipeline_exclusion"
    stage: str = "prefilter"
    text: str = ""
    matched: tuple[str, ...] = ()
    evidence: str | None = None

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "source": self.source,
            "stage": self.stage,
            "text": self.text,
            "matched": list(self.matched),
            "evidence": self.evidence,
        }


@dataclass(frozen=True)
class FilterOutcome:
    kept: list = field(default_factory=list)
    rejected: list = field(default_factory=list)

    @property
    def counts(self) -> dict:
        return {"kept": len(self.kept), "rejected": len(self.rejected)}


def prefilter_list_item(spec, signal: LeadSignal) -> RejectReason | None:
    """Screen one signal; ``None`` means keep, a reason means drop."""
    text = signal.text or ""
    lowered = text.lower()
    hard_rule = getattr(spec.pack, "hard_rule", None)
    if hard_rule is not None:
        reason = hard_rule(signal, spec)
        if reason is not None:
            if isinstance(reason, RejectReason):
                return reason
            if isinstance(reason, dict):
                return RejectReason(
                    code=reason.get("code", "excluded"),
                    source=reason.get("source", "pipeline_exclusion"),
                    stage=reason.get("stage", "prefilter"),
                    text=reason.get("text", ""),
                    matched=tuple(reason.get("matched") or ()),
                    evidence=reason.get("evidence"),
                )
    for token in spec.pack.exclude:
        if token.lower() in lowered:
            code = spec.pack.exclude_codes.get(token, "excluded")
            return RejectReason(
                code=code,
                source="pipeline_exclusion",
                stage="prefilter",
                text="Exclusion token matched in source text.",
                matched=(token,),
                evidence=token,
            )
    return None


def filter_items(spec, signals) -> FilterOutcome:
    """Screen a batch; kept items keep their order, rejected items carry a reason."""
    kept = []
    rejected = []
    for signal in signals:
        reason = prefilter_list_item(spec, signal)
        if reason is None:
            kept.append(signal)
        else:
            rejected.append({"signal": signal, "reason": reason})
    return FilterOutcome(kept=kept, rejected=rejected)
