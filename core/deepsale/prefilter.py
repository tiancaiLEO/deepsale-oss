"""Cheap, model-free screening driven only by the frozen task snapshot.

The prefilter never calls the judge. It runs the pack's hard rule (if any), its
declarative hard rules, its exclusion tokens and feedback exclusions, stale
list-time checks, closed-demand checks and the pack's declarative supply /
middleman cues. It returns a queryable :class:`RejectReason` for every dropped
item. The same text under a different pack can therefore reach a different
conclusion with no model call at all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from .models import LeadSignal
from .timeval import list_time_age_days

_HASHTAG = re.compile(r"#[^\s#]{1,32}#?")
_COVER_POINTERS = ("见图", "如图", "看图", "如下")
_SHARE_DEFAULT = ()

_CLOSURE_TERMS = (
    "已找到",
    "已经找到",
    "找到了",
    "已定",
    "已经定",
    "已订",
    "已经订",
    "已约好",
    "已合作",
    "已经合作",
    "不招了",
    "已解决",
    "不用了",
    "已成交",
    "已签约",
)
_CLOSURE_NEGATIONS = (
    "还没找到",
    "未找到",
    "没找到",
    "还没定",
    "未定",
    "没订",
    "还没约",
    "还没解决",
    "还没合作",
    "不用谢",
)
_MIDDLEMAN_REFUSALS = ("勿扰", "不要", "拒绝", "谢绝", "免扰")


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


def strip_hashtags(text: str) -> str:
    """Replace platform hashtag tokens with a space before matching."""
    return _HASHTAG.sub(" ", text or "")


def _comment_text(item) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in ("text", "content", "body"):
            value = item.get(key)
            if isinstance(value, str):
                return value
    return ""


def _comment_is_author(item, signal: LeadSignal) -> bool:
    if not isinstance(item, dict):
        return False
    explicit = [key for key in ("by_author", "by_note_author", "is_author") if key in item]
    if explicit:
        if any(bool(item.get(key)) for key in explicit):
            return True
        if all(not bool(item.get(key)) for key in explicit):
            return False
    for key in ("by_author", "by_note_author", "is_author"):
        if key in item and bool(item.get(key)):
            return True
    if item.get("role") == "author":
        return True
    if item.get("role") in ("bystander", "other", "viewer"):
        return False
    raw_display = getattr(signal, "author_display", None)
    display = raw_display.strip() if isinstance(raw_display, str) else ""
    for key in ("author", "name", "author_display", "nickname"):
        value = item.get(key)
        if isinstance(value, str) and display and value.strip() == display:
            return True
    raw_author_id = getattr(signal, "author_id", None)
    author_id = raw_author_id.strip() if isinstance(raw_author_id, str) else ""
    for key in ("author_id", "user_id", "handle"):
        value = item.get(key)
        if isinstance(value, str) and author_id and value.strip() == author_id:
            return True
    return False


def extract_signal_parts(signal: LeadSignal) -> dict:
    """Extract title/body/cover/author comments, strictly separating bystanders.

    ``author_text`` includes only the author's own material: title, body, cover
    text and the author's own comments. Bystander comments are kept apart and
    are never part of author evidence.
    """
    extended = getattr(signal, "extended", None)
    if not isinstance(extended, dict):
        extended = {}
    raw_title = extended.get("title")
    title = raw_title.strip() if isinstance(raw_title, str) else ""
    raw_body = extended.get("body")
    if not isinstance(raw_body, str) or not raw_body:
        raw_body = extended.get("full_text")
    body = raw_body if isinstance(raw_body, str) else ""
    raw_text = getattr(signal, "text", None) or ""
    if not title and not body:
        body = raw_text
    elif title and not body and "body" not in extended and "full_text" not in extended:
        if raw_text.strip() != title.strip():
            body = raw_text
    raw_cover = extended.get("cover_text")
    if not isinstance(raw_cover, str):
        raw_cover = extended.get("cover")
    cover = raw_cover.strip() if isinstance(raw_cover, str) else ""
    author = getattr(signal, "author_display", None) or ""

    author_comments: list[str] = []
    bystander_comments: list[str] = []

    explicit_author = extended.get("author_comments")
    if isinstance(explicit_author, (list, tuple)):
        for item in explicit_author:
            text = _comment_text(item).strip()
            if text:
                author_comments.append(text)
    explicit_bystander = extended.get("bystander_comments")
    if isinstance(explicit_bystander, (list, tuple)):
        for item in explicit_bystander:
            text = _comment_text(item).strip()
            if text:
                bystander_comments.append(text)

    comments = extended.get("comments")
    if isinstance(comments, (list, tuple)):
        for item in comments:
            text = _comment_text(item).strip()
            if not text:
                continue
            if _comment_is_author(item, signal):
                author_comments.append(text)
            else:
                bystander_comments.append(text)

    author_parts = [part for part in (title, body, cover, *author_comments) if part]
    return {
        "title": title,
        "body": body,
        "cover": cover,
        "author": author,
        "author_comments": author_comments,
        "bystander_comments": bystander_comments,
        "author_text": "\n".join(author_parts),
    }


def has_closure_signal(text: str) -> str | None:
    """Return a generic buyer-closed signal token, with negation protection."""
    if not isinstance(text, str) or not text:
        return None
    negated_spans: list[tuple[int, int]] = []
    for negation in _CLOSURE_NEGATIONS:
        start = 0
        while True:
            index = text.find(negation, start)
            if index < 0:
                break
            negated_spans.append((index, index + len(negation)))
            start = index + len(negation)
    for term in sorted(_CLOSURE_TERMS, key=len, reverse=True):
        start = 0
        while True:
            index = text.find(term, start)
            if index < 0:
                break
            end = index + len(term)
            negated = False
            for neg_start, neg_end in negated_spans:
                if neg_start <= index < neg_end or neg_start <= end <= neg_end:
                    negated = True
                    break
                if neg_start <= index and end <= neg_end:
                    negated = True
                    break
            if not negated:
                before = text[max(0, index - 3) : index]
                if any(before.endswith(prefix) for prefix in ("没", "未", "不", "还没", "没有")):
                    negated = True
            if not negated:
                return term
            start = end
    return None


def _target_text(rule, parts: dict) -> str:
    target = rule.target
    if target == "title":
        return parts["title"]
    if target == "body":
        return parts["body"]
    if target == "cover":
        return parts["cover"]
    if target == "author":
        return parts["author"]
    if target == "author_comments":
        return "\n".join(parts["author_comments"])
    if target == "all":
        return parts["author_text"] + "\n" + parts["author"]
    return "\n".join(
        part for part in (parts["title"], parts["body"], parts["cover"]) if part
    )


def _contains(text: str, token: str) -> bool:
    return token.casefold() in text.casefold()


def _regex_matches(patterns, text: str) -> list[str]:
    matched = []
    for pattern in patterns:
        if re.search(pattern, text, re.IGNORECASE):
            matched.append(pattern)
    return matched


def evaluate_declarative_rules(pack, signal: LeadSignal, *, stage: str) -> RejectReason | None:
    """Evaluate the pack's declarative hard rules for one stage."""
    rules = getattr(pack, "hard_rules", ()) or ()
    if not rules:
        return None
    parts = extract_signal_parts(signal)
    for rule in rules:
        if rule.stage not in (stage, "both"):
            continue
        text = _target_text(rule, parts)
        if rule.strip_hashtags:
            text = strip_hashtags(text)
        if not text:
            continue
        match_any = rule.match_any
        mask_phrases = [
            phrase
            for phrase in rule.unless_any
            if any(_contains(phrase, term) for term in match_any)
            or any(_contains(phrase, term) for term in rule.match_all)
            or bool(_regex_matches(rule.match_regex, phrase))
        ]
        guard_phrases = [
            phrase
            for phrase in rule.unless_any
            if phrase not in mask_phrases
        ]
        for phrase in sorted(mask_phrases, key=len, reverse=True):
            text = re.sub(re.escape(phrase), " ", text, flags=re.IGNORECASE)
        if any(_contains(text, phrase) for phrase in guard_phrases):
            continue
        if rule.unless_regex and _regex_matches(rule.unless_regex, text):
            continue
        if rule.match_all and not all(_contains(text, term) for term in rule.match_all):
            continue
        has_positive = bool(rule.match_any or rule.match_regex)
        matched: list[str] = []
        if has_positive:
            matched.extend(term for term in rule.match_any if _contains(text, term))
            matched.extend(_regex_matches(rule.match_regex, text))
            if not matched:
                continue
        else:
            matched.extend(rule.match_all)
        return RejectReason(
            code=rule.reject_code,
            source="pipeline_exclusion",
            stage=stage,
            text=rule.reject_text,
            matched=tuple(matched),
            evidence=matched[0] if matched else None,
        )
    return None


def _first_match(text: str, tokens) -> str | None:
    folded = text.casefold()
    for token in tokens:
        if token.casefold() in folded:
            return token
    return None


def _has_middleman_with_refusal(text: str, tokens) -> str | None:
    folded = text.casefold()
    for token in tokens:
        needle = token.casefold()
        if not needle:
            continue
        start = 0
        while True:
            index = folded.find(needle, start)
            if index < 0:
                break
            end = index + len(needle)
            after = text[end:].lstrip(" \t\r\n，,。.;；:：!！")
            before = text[:index].rstrip(" \t\r\n，,。.;；:：!！")
            if any(after.startswith(refusal) for refusal in _MIDDLEMAN_REFUSALS):
                start = end
                continue
            if any(before.endswith(refusal) for refusal in ("不要", "拒绝", "谢绝")):
                start = end
                continue
            return token
    return None


def prefilter_list_item(spec, signal: LeadSignal, *, check_time: bool = True) -> RejectReason | None:
    """Screen one signal; ``None`` means keep, a reason means drop."""
    text = signal.text or ""
    lowered = text.lower()
    pack = spec.pack
    hard_rule = getattr(pack, "hard_rule", None)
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
    reason = evaluate_declarative_rules(pack, signal, stage="prefilter")
    if reason is not None:
        return reason
    for token in pack.exclude:
        if token.lower() in lowered:
            code = pack.exclude_codes.get(token, "excluded")
            return RejectReason(
                code=code,
                source="pipeline_exclusion",
                stage="prefilter",
                text="Exclusion token matched in source text.",
                matched=(token,),
                evidence=token,
            )

    parts = extract_signal_parts(signal)
    title = parts["title"]
    body = parts["body"]
    cover = parts["cover"]
    stripped_title = strip_hashtags(title)
    stripped_body = strip_hashtags(body)
    stripped_cover = strip_hashtags(cover)
    stripped_text = "\n".join(
        part for part in (stripped_title, stripped_body, stripped_cover) if part
    )

    feedback_tokens = getattr(pack, "feedback_exclude", ()) or ()
    feedback_hit = _first_match(stripped_text, feedback_tokens)
    if feedback_hit is not None:
        return RejectReason(
            code="feedback_excluded",
            source="pipeline_exclusion",
            stage="prefilter",
            text="Feedback exclusion token matched in source text.",
            matched=(feedback_hit,),
            evidence=feedback_hit,
        )

    if check_time:
        candidates: list = []
        extended = getattr(signal, "extended", None)
        if isinstance(extended, dict):
            list_time = extended.get("list_time")
            if list_time not in (None, ""):
                candidates.append(list_time)
        published_at = getattr(signal, "published_at", None)
        if published_at not in (None, ""):
            candidates.append(published_at)
        age = None
        used_value = None
        for candidate in candidates:
            parsed_age = list_time_age_days(
                candidate,
                now=spec.now,
                timezone=getattr(spec, "timezone", None),
            )
            if parsed_age is not None:
                age = parsed_age
                used_value = candidate
                break
        window = getattr(spec, "time_window_days", None)
        if window is None:
            window = getattr(pack, "time_window_days", 30)
        if age is not None:
            if age > window:
                return RejectReason(
                    code="stale_in_list",
                    source="pipeline_exclusion",
                    stage="prefilter",
                    text="List or publish time is older than the task time window.",
                    matched=(str(used_value),),
                    evidence=str(used_value),
                )
        elif bool(getattr(spec, "strict_time_window", False)):
            return RejectReason(
                code="publish_time_unknown",
                source="pipeline_exclusion",
                stage="prefilter",
                text="Publish time is unknown or unparseable; task requires a strict time window.",
                matched=tuple(str(item) for item in candidates),
                evidence=str(candidates[0]) if candidates else None,
            )

    if stripped_title:
        closed = has_closure_signal(stripped_title)
        if closed is None and stripped_body:
            closed = has_closure_signal(stripped_body)
    else:
        closed = has_closure_signal(stripped_body)
    if closed is not None:
        return RejectReason(
            code="closed_in_title",
            source="pipeline_exclusion",
            stage="prefilter",
            text="Demand appears to be closed in the source title or body.",
            matched=(closed,),
            evidence=closed,
        )

    cues = getattr(pack, "supply_and_middleman_cues", None) or {}
    author_display = signal.author_display or ""
    for key, code in (("merchant_nick", "merchant_nick"), ("middleman_nick", "middleman_nick")):
        cue_list = cues.get(key) or ()
        nick_hit = _first_match(author_display, cue_list)
        if nick_hit is not None:
            return RejectReason(
                code=code,
                source="pipeline_exclusion",
                stage="prefilter",
                text="Author nickname matches a declarative supply-side cue.",
                matched=(nick_hit,),
                evidence=nick_hit,
            )

    has_structured_title = bool(stripped_title.strip())
    title_cues_text = stripped_title if has_structured_title else stripped_body
    body_text = stripped_body if has_structured_title else ""
    effective_title = re.sub(r"\s+", "", title_cues_text)
    cover_pointer = any(pointer in title_cues_text for pointer in _COVER_POINTERS)
    if len(effective_title) < 4 or (cover_pointer and not body_text.strip()):
        return None

    ask_cues = getattr(pack, "buyer_ask_cues", ()) or ()
    buyer_asking_text = "\n".join(part for part in (stripped_title, stripped_body, stripped_cover) if part)
    buyer_asking = _first_match(buyer_asking_text, ask_cues) is not None

    if not buyer_asking:
        price_hit = _first_match(title_cues_text, cues.get("price_table") or ())
        if price_hit is not None:
            return RejectReason(
                code="price_in_title",
                source="pipeline_exclusion",
                stage="prefilter",
                text="Price-table cue in title without a buyer ask.",
                matched=(price_hit,),
                evidence=price_hit,
            )
        guide_hit = _first_match(title_cues_text, cues.get("guide_or_recap") or ())
        if guide_hit is not None:
            return RejectReason(
                code="guide_in_title",
                source="pipeline_exclusion",
                stage="prefilter",
                text="Guide or recap cue in title without a buyer ask.",
                matched=(guide_hit,),
                evidence=guide_hit,
            )
        seller_hit = _first_match(title_cues_text, cues.get("seller_voice") or ())
        if seller_hit is not None:
            return RejectReason(
                code="seller_voice_in_title",
                source="pipeline_exclusion",
                stage="prefilter",
                text="Seller voice cue in title without a buyer ask.",
                matched=(seller_hit,),
                evidence=seller_hit,
            )

    middleman_hit = _has_middleman_with_refusal(
        buyer_asking_text, cues.get("middleman") or ()
    )
    if middleman_hit is not None:
        return RejectReason(
            code="middleman_in_title",
            source="pipeline_exclusion",
            stage="prefilter",
            text="Middleman cue in title or text.",
            matched=(middleman_hit,),
            evidence=middleman_hit,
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


def prefilter_priority(signal: LeadSignal, spec=None) -> int:
    """Open-order priority: buyer ask, short/cover, other, share/reco."""
    parts = extract_signal_parts(signal)
    stripped_title = strip_hashtags(parts["title"])
    stripped_body = strip_hashtags(parts["body"])
    stripped_text = strip_hashtags(
        "\n".join(part for part in (parts["title"], parts["body"], parts["cover"]) if part)
    )
    pack = getattr(spec, "pack", None) if spec is not None else None
    ask_cues = getattr(pack, "buyer_ask_cues", ()) if pack is not None else ()
    effective_title = stripped_title if stripped_title.strip() else stripped_body
    buyer_ask_title = _first_match(effective_title, ask_cues) is not None
    buyer_ask_text = _first_match(stripped_text, ask_cues) is not None
    if buyer_ask_title:
        return 0
    if not effective_title.strip():
        effective_title = strip_hashtags(signal.text or "")
    compact = re.sub(r"\s+", "", effective_title)
    if len(compact) < 6 or any(pointer in effective_title for pointer in _COVER_POINTERS):
        return 1
    cues = getattr(pack, "supply_and_middleman_cues", {}) if pack is not None else {}
    share_cues = (cues or {}).get("share_reco") or _SHARE_DEFAULT
    if not buyer_ask_text and _first_match(stripped_text, share_cues) is not None:
        return 3
    return 2


def _order_now(signal: LeadSignal, spec, now):
    if now is not None:
        return now
    spec_now = getattr(spec, "now", None) if spec is not None else None
    if spec_now is not None:
        return spec_now
    observed = getattr(signal, "observed_at", None)
    if isinstance(observed, str) and observed.strip():
        try:
            return datetime.fromisoformat(observed.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def prefilter_order(signal: LeadSignal, spec=None, *, now=None) -> tuple:
    """Sort key: freshness bucket, open priority, then negative age."""
    reference = _order_now(signal, spec, now)
    extended = getattr(signal, "extended", None)
    time_candidates: list = []
    list_time = extended.get("list_time") if isinstance(extended, dict) else None
    if list_time not in (None, ""):
        time_candidates.append(list_time)
    published_at = getattr(signal, "published_at", None)
    if published_at not in (None, ""):
        time_candidates.append(published_at)
    timezone_name = getattr(spec, "timezone", None) if spec is not None else None
    window = getattr(spec, "time_window_days", None) if spec is not None else None
    if window is None:
        pack = getattr(spec, "pack", None) if spec is not None else None
        window = getattr(pack, "time_window_days", 30) if pack is not None else 30
    age = None
    if reference is not None:
        for candidate in time_candidates:
            parsed_age = list_time_age_days(
                candidate, now=reference, timezone=timezone_name
            )
            if parsed_age is not None:
                age = parsed_age
                break
    if age is None:
        strict = bool(getattr(spec, "strict_time_window", False)) if spec is not None else False
        bucket = 5 if strict else 3
    elif age < 1:
        bucket = 0
    elif age < 2:
        bucket = 1
    elif age < 4:
        bucket = 2
    elif age < 8:
        bucket = 3
    elif age <= window:
        bucket = 4
    else:
        bucket = 5
    return (
        bucket,
        prefilter_priority(signal, spec),
        age if age is not None else float("inf"),
    )
