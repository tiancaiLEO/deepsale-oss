"""Pre-push high-value lead card copy.

The card is built from data only: the stored source post, the Phase 1.1 judge
evidence, the workspace industry pack and this workspace's historical ``D``
deal cases. No industry name, platform label or customer identity is hard-coded
here; platform wording comes from :mod:`deepsale.platforms` and industry wording
comes from the pack document. When an OpenAI-compatible gateway is configured
the LLM may polish the human-language fields, but every result still passes the
same banned-word, anti-hallucination and no-machine-field gate; any failure
falls back to a deterministic template with a plain-language reason.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from . import llm_judge
from .platforms import resolve_platform
from .workspace import WorkspaceError

FORBIDDEN_TOUCH_WORDS = (
    "您",
    "报价",
    "预算",
    "合同",
    "定金",
    "微信",
    "电话",
    "http",
)

FORBIDDEN_MACHINE_TOKENS = (
    "high_ticket_v1",
    "buyer_active",
    "pending_review",
    "needs_rejudge",
    "rejected_auto",
    "task_match",
    "seller_ad",
    "past_recap",
    "guide_share",
    "peer_or_job_seeker",
    "worth_following",
    "intent_tier",
    "classification",
    "timeval_status",
    "region_basis",
    "quote_repaired",
    "soft_preference_hits",
    "evidence_basis",
    "claims",
    "unknowns",
    "missing_fields",
    "snapshot_json",
    "evidence_json",
    "reject_code",
    "reject_reason",
)

_UNSAFE_SCHEMES = ("javascript:", "data:", "file:", "vbscript:", "blob:")
_LATIN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#]{2,}")
_ZERO_WIDTH_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u180e]"
)
_CLAIM_SEP = r"[^\u4e00-\u9fffA-Za-z0-9]*"
_CLAIM_LEAD_IN = r"(?:比如|例如|像|如)"
_BRAND_TOKEN = r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff._-]{0,31}"
_SERVED_VERB = (
    r"(?:服务过|合作过|做过|操盘过|负责过|经手过|承接过|交付过|落地过|带过|帮过|接过)"
)
_SERVED_CLAIM_PATTERNS = (
    re.compile(
        r"%s%s(?:%s%s)?(%s)"
        % (_SERVED_VERB, _CLAIM_SEP, _CLAIM_LEAD_IN, _CLAIM_SEP, _BRAND_TOKEN)
    ),
    re.compile(
        r"(?:帮|为|给|替)%s(%s)%s(?:做过|操盘过|负责过|经手过|服务过|合作过|承接过|交付过|落地过)"
        % (_CLAIM_SEP, _BRAND_TOKEN, _CLAIM_SEP)
    ),
    re.compile(
        r"(?:和|与|跟)%s(%s)%s(?:合作过|做过|服务过|操盘过|负责过|经手过|承接过)"
        % (_CLAIM_SEP, _BRAND_TOKEN, _CLAIM_SEP)
    ),
)
_NON_BRAND_PHRASES = frozenset(
    {
        "类似项目",
        "同类项目",
        "同类需求",
        "类似需求",
        "同类客户",
        "很多客户",
        "不少客户",
        "类似案例",
        "同类案例",
        "相关项目",
        "这类项目",
        "这种项目",
        "这类客户",
        "这类需求",
        "这种需求",
        "同类服务",
        "类似服务",
        "相关客户",
        "一些客户",
        "几个客户",
        "类似方案",
        "同类方案",
        "相关案例",
        "这类案例",
        "这种案例",
        "聊聊",
        "聊聊看",
        "聊聊吧",
        "聊一聊",
        "沟通",
        "沟通下",
        "沟通一下",
        "交流",
        "交流一下",
    }
)
_BRAND_STRIP_CHARS = (
    " \t\r\n\"'`“”‘’「」『』:：,，、;；!?！？()（）[]【】{}<>《》"
    "*#/\\|—–-._~。"
)
_MARKER_RE = re.compile(r"\[run-marker:[^\]]*\]", re.IGNORECASE)
_JSON_FRAGMENT_RE = re.compile(r'\{\s*"[^"]+"\s*:')

_COMMON_EN_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "you",
        "your",
        "are",
        "our",
        "can",
        "will",
        "not",
        "but",
        "have",
        "has",
        "was",
        "were",
        "from",
        "they",
        "them",
        "then",
        "than",
        "also",
        "more",
        "most",
        "very",
        "just",
        "about",
        "into",
        "over",
        "after",
        "before",
        "service",
        "services",
        "team",
        "project",
        "work",
        "need",
        "needs",
        "help",
        "want",
        "like",
        "good",
        "best",
        "new",
        "use",
        "using",
        "used",
        "all",
        "any",
        "one",
        "two",
        "how",
        "what",
        "when",
        "where",
        "who",
        "why",
        "yes",
        "could",
        "would",
        "should",
        "may",
        "might",
        "must",
        "looking",
        "looking for",
        "please",
        "thanks",
        "hello",
        "hi",
        "online",
        "remote",
        "offer",
        "offers",
        "price",
        "quote",
        "client",
        "clients",
    }
)

_MISSING_LABELS = {
    "budget": "预算范围",
    "budget_range": "预算范围",
    "delivery_deadline": "交付时间",
    "deadline": "交付时间",
    "timeline": "时间安排",
    "region": "所在城市/地区",
    "city": "所在城市/地区",
    "headcount": "出行人数",
    "date": "具体日期",
    "time": "具体时间",
}

MATERIAL_FIELDS = (
    "platform",
    "platform_label",
    "first_touch_label",
    "supports_comment",
    "comment_label",
    "source_link_label",
    "source_url",
    "source_link_text",
    "lead_code",
    "title",
    "intent_label",
    "service_label",
    "freshness_label",
    "location_label",
    "value_headline",
    "post_summary",
    "who",
    "what",
    "approach",
    "first_touch",
    "comment",
    "reference_cases_used",
    "generation_mode",
    "fallback_reason",
)

IDENTITY_FIELDS = ("lead_id", "content_revision", "content_hash")


def _strip_zero_width(value) -> str:
    if not isinstance(value, str):
        return ""
    return _ZERO_WIDTH_RE.sub("", value)


def _clean_text(value, limit: int | None = None) -> str:
    if not isinstance(value, str):
        return ""
    text = _MARKER_RE.sub(" ", _strip_zero_width(value).replace("\x00", " "))
    text = re.sub(r"\s+", " ", text).strip()
    for token in FORBIDDEN_MACHINE_TOKENS:
        text = re.sub(re.escape(token), "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    if limit is not None and len(text) > limit:
        text = text[:limit].strip()
    return text


def _strip_banned_words(text: str) -> str:
    cleaned = text
    for word in sorted(FORBIDDEN_TOUCH_WORDS, key=len, reverse=True):
        cleaned = re.sub(re.escape(word), "", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip(" ，。；、！？:：\"'“”")


def _contains_banned(text: str) -> bool:
    folded = text.casefold()
    return any(word.casefold() in folded for word in FORBIDDEN_TOUCH_WORDS)


def _has_machine_fields(text: str) -> bool:
    if not text:
        return False
    folded = text.casefold()
    if any(token in folded for token in FORBIDDEN_MACHINE_TOKENS):
        return True
    return bool(_JSON_FRAGMENT_RE.search(text))


def safe_source_url(value) -> str:
    """Return a safe http(s) link with its query string preserved, else empty."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or any(ord(character) < 32 for character in text):
        return ""
    folded = text.casefold()
    if folded.startswith(_UNSAFE_SCHEMES):
        return ""
    if not (folded.startswith("http://") or folded.startswith("https://")):
        return ""
    if any(character in text for character in ("\r", "\n", "\t", " ", '"', "'", "<", ">")):
        return ""
    if len(text) > 2048:
        return ""
    return text


def _extended_text(extended) -> str:
    if not isinstance(extended, dict):
        return ""
    parts: list[str] = []

    def visit(node, key: str = "") -> None:
        if isinstance(node, str):
            if key not in ("list_time", "url", "canonical_url"):
                parts.append(node)
        elif isinstance(node, dict):
            for child_key, value in node.items():
                visit(value, str(child_key))
        elif isinstance(node, (list, tuple)):
            for item in node:
                visit(item, key)

    visit(extended)
    return "\n".join(parts)


def _source_text(lead: dict) -> str:
    text = lead.get("text") if isinstance(lead, dict) else ""
    extended = lead.get("extended") if isinstance(lead, dict) else {}
    if not isinstance(extended, dict):
        extended = {}
    try:
        from types import SimpleNamespace

        from .prefilter import extract_signal_parts

        parts = extract_signal_parts(
            SimpleNamespace(
                text=text if isinstance(text, str) else "",
                extended=extended,
                author_display=lead.get("author_display")
                if isinstance(lead, dict)
                else None,
                author_id=lead.get("author_id") if isinstance(lead, dict) else None,
            )
        )
        author_text = str(parts.get("author_text") or "").strip()
        if author_text:
            return author_text
    except Exception:
        pass
    return text.strip() if isinstance(text, str) else ""


def _first_claim_quote(evidence: dict) -> str:
    claims = evidence.get("claims") if isinstance(evidence, dict) else None
    if not isinstance(claims, list):
        return ""
    for claim in claims:
        if isinstance(claim, dict):
            quote = claim.get("quote")
            if isinstance(quote, str) and quote.strip():
                return quote.strip()
    return ""


def _first_claim_value(evidence: dict, kind: str) -> str:
    claims = evidence.get("claims") if isinstance(evidence, dict) else None
    if not isinstance(claims, list):
        return ""
    for claim in claims:
        if isinstance(claim, dict) and claim.get("kind") == kind:
            value = claim.get("value")
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _intent_label(evidence: dict | None) -> str:
    if not isinstance(evidence, dict) or not evidence:
        return "待确认"
    tier = str(evidence.get("intent_tier") or "").strip().casefold()
    if tier == "high":
        return "高意向"
    if tier in ("standard", "medium", "mid", "middle"):
        return "中意向"
    if evidence.get("worth_following") is True:
        return "中意向"
    return "待确认"


def _service_label(text: str, taxonomy) -> str:
    if not isinstance(taxonomy, Mapping) or not text:
        return "未标注"
    folded = text.casefold()
    for category, synonyms in taxonomy.items():
        if not isinstance(category, str) or not category.strip():
            continue
        name = category.strip()
        if name.casefold() in folded:
            return name
        keywords = (synonyms,) if isinstance(synonyms, str) else (synonyms or ())
        for keyword in keywords:
            if (
                isinstance(keyword, str)
                and keyword.strip()
                and keyword.casefold() in folded
            ):
                return name
    return "未标注"


def _parse_time(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def _freshness_label(lead: dict, now: datetime | None = None) -> str:
    moment = now or datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.astimezone()
    published = _parse_time(lead.get("published_at")) or _parse_time(lead.get("observed_at"))
    if published is None:
        return "发布时间未知"
    delta = moment - published
    seconds = delta.total_seconds()
    if seconds < 0:
        return "刚刚发布"
    if seconds < 3600:
        return "刚刚发布"
    hours = int(seconds // 3600)
    if hours < 24:
        return "%d小时前发布" % hours
    days = int(seconds // 86400)
    if days < 14:
        return "%d天前发布" % days
    return published.strftime("%Y-%m-%d") + "发布"


def _location_label(lead: dict, source_text: str) -> str:
    city = lead.get("city") if isinstance(lead.get("city"), str) else ""
    city = city.strip()
    remote = any(
        cue in source_text.casefold()
        for cue in ("远程", "线上", "remote", "online")
    )
    if city and remote:
        return "%s / 可远程" % city
    if city:
        return city
    if remote:
        return "远程"
    return "地点未标注"


def _pack_vocabulary(pack, pack_document: dict | None = None) -> str:
    parts: list[str] = []
    if pack is not None:
        for name in (
            "display_name",
            "buyer_profile",
            "copy_persona",
        ):
            value = getattr(pack, name, None)
            if isinstance(value, str) and value:
                parts.append(value)
        taxonomy = getattr(pack, "service_taxonomy", None)
        if isinstance(taxonomy, Mapping):
            for category, synonyms in taxonomy.items():
                parts.append(str(category))
                if isinstance(synonyms, str):
                    parts.append(synonyms)
                elif isinstance(synonyms, (list, tuple)):
                    parts.extend(str(item) for item in synonyms)
        for name in (
            "direct_demand",
            "indirect_intent",
            "buyer_ask_cues",
            "city_terms",
            "search_seeds",
            "outreach_rules",
            "feedback_hints",
        ):
            value = getattr(pack, name, None)
            if isinstance(value, (list, tuple)):
                parts.extend(str(item) for item in value)
        focus_notes = getattr(pack, "service_focus_notes", None)
        if isinstance(focus_notes, Mapping):
            parts.extend(str(item) for item in focus_notes.values())
        cues = getattr(pack, "supply_and_middleman_cues", None)
        if isinstance(cues, Mapping):
            for values in cues.values():
                if isinstance(values, (list, tuple)):
                    parts.extend(str(item) for item in values)
    if isinstance(pack_document, dict):
        def visit(node) -> None:
            if isinstance(node, str):
                parts.append(node)
            elif isinstance(node, dict):
                for key, value in node.items():
                    parts.append(str(key))
                    visit(value)
            elif isinstance(node, (list, tuple)):
                for item in node:
                    visit(item)

        visit(pack_document)
    return "\n".join(part for part in parts if part)


def _trace_corpus(source_text: str) -> tuple[str, str]:
    """SSOT §2.1⑥: only the original post itself is a traceability source."""
    corpus = source_text if isinstance(source_text, str) else ""
    return corpus.casefold(), "".join(corpus.casefold().split())


def _snippet_from_source(source_text: str, limit: int = 18) -> str:
    cleaned = _clean_text(source_text)
    if not cleaned:
        return ""
    # Prefer a short clause; strip banned words from any candidate so the
    # generated touch never carries a forbidden token even when quoted.
    clauses = re.split(r"[，,。.;；!！?？\n]", cleaned)
    chosen = ""
    for clause in clauses:
        safe = _strip_banned_words(clause)
        if len(safe) >= 4:
            chosen = safe
            break
    if not chosen:
        chosen = _strip_banned_words(cleaned)
    if len(chosen) > limit:
        chosen = chosen[:limit].rstrip()
    return chosen


def _localized_missing(field: str) -> str:
    key = str(field).strip().casefold()
    mapped = _MISSING_LABELS.get(key)
    if mapped:
        return mapped
    cleaned = _clean_text(str(field), 20)
    return cleaned or "关键交付细节"


def _missing_fields(evidence: dict) -> list[str]:
    values: list[str] = []
    raw = evidence.get("missing_fields") if isinstance(evidence, dict) else None
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str) and item.strip():
                values.append(item.strip())
    if not values:
        unknowns = evidence.get("unknowns") if isinstance(evidence, dict) else None
        if isinstance(unknowns, (list, tuple)):
            for item in unknowns:
                if isinstance(item, str) and item.strip():
                    values.append(item.strip())
    deduped: list[str] = []
    for item in values:
        if item not in deduped:
            deduped.append(item)
    return deduped


def _buyer_who(lead: dict, evidence: dict, source_text: str, service_label: str) -> str:
    identity = _first_claim_value(evidence, "buyer_identity")
    identity_text = {
        "self_brand_owner": "品牌方负责人本人主动发帖",
        "third_party_buyer": "有明确采购需求的买方",
        "brand_owner": "品牌方负责人本人主动发帖",
        "employer": "招聘方本人",
    }.get(identity.casefold(), "主动发帖的终端买方" if evidence else "原帖作者")
    side = str(evidence.get("side") or "").strip().casefold()
    role = {
        "client": "决策角色为终端甲方",
        "agency": "代理或服务商角色，需先确认最终决策人",
        "headhunter": "第三方推荐角色，需先确认最终决策人",
        "unknown": "决策角色待确认",
    }.get(side, "决策角色待确认")
    folded = source_text.casefold()
    if any(cue in folded for cue in ("坐班", "驻场", "到岗", "线下")):
        mode = "需要坐班或驻场，沟通前先确认"
    elif any(cue in folded for cue in ("远程", "线上", "remote", "online")):
        mode = "可远程或线上沟通"
    else:
        mode = "远程或坐班未明确"
    confidence = evidence.get("confidence")
    if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
        if confidence >= 0.75:
            credibility = "判官置信度较高"
        elif confidence >= 0.5:
            credibility = "判官置信度中等"
        else:
            credibility = "判官置信度偏低，需人工复核"
    elif evidence:
        credibility = "判官已给出结构化依据"
    else:
        credibility = "尚未获得判官结论"
    scenario = (
        "寻找「%s」相关合作" % service_label
        if service_label and service_label != "未标注"
        else "寻找外部服务合作"
    )
    return "；".join((identity_text, role, scenario, mode, credibility))


def _buyer_what(lead: dict, evidence: dict, source_text: str, service_label: str) -> str:
    quote = _clean_text(evidence.get("evidence_quote") or _first_claim_quote(evidence), 80)
    excerpt = _clean_text(source_text, 90)
    detail = quote or excerpt or "原帖未提供更多细节"
    service = service_label if service_label and service_label != "未标注" else "相关服务"
    parts = ["具体诉求：%s（%s）" % (detail, service)]
    missing = [_localized_missing(item) for item in _missing_fields(evidence)]
    if missing:
        parts.append("待确认缺口：%s" % "、".join(missing))
    else:
        parts.append("待确认缺口：暂无明确标注，可先确认时间与范围")
    return "；".join(parts)


def _approach(source_text: str, service_label: str, evidence: dict, pack=None) -> str:
    snippet = _snippet_from_source(source_text, 18)
    service = service_label if service_label and service_label != "未标注" else "这类需求"
    missing = _missing_fields(evidence)
    next_item = _localized_missing(missing[0]) if missing else "时间与范围"
    pack_label = _clean_text(
        getattr(pack, "display_name", "") if pack is not None else "", 24
    )
    rules = getattr(pack, "outreach_rules", ()) if pack is not None else ()
    first_rule = ""
    if isinstance(rules, (list, tuple)) and rules:
        first_rule = _clean_text(str(rules[0]), 30)
    prefix = ""
    if pack_label and first_rule:
        prefix = "按「%s」口径（%s），" % (pack_label, first_rule)
    elif pack_label:
        prefix = "按「%s」口径，" % pack_label
    elif first_rule:
        prefix = "按行业包要求「%s」，" % first_rule
    if snippet:
        return (
            "%s围绕对方提到的「%s」先确认%s范围，再顺势问清%s，推进下一步沟通。"
            % (prefix, snippet, service, next_item)
        )
    return "%s先肯定对方需求，再确认%s范围与%s，引导对方继续沟通。" % (
        prefix,
        service,
        next_item,
    )


def _fallback_first_touch(
    source_text: str,
    service_label: str,
) -> str:
    snippet = _snippet_from_source(source_text, 16)
    service = _strip_banned_words(service_label) if service_label else ""
    if (
        not service
        or service == "未标注"
        or service.casefold() not in source_text.casefold()
    ):
        service = "这类需求"
    service = service[:10]
    if snippet:
        text = "看到你提到「%s」，我们正好做%s，想先问下你现在最想先解决哪一块？" % (
            snippet,
            service,
        )
    else:
        text = "看到你在找%s，我们正好对口，想先问下你现在最想先解决哪一块？" % service
    text = _strip_banned_words(text)
    if len(text) > 62:
        text = text[:61].rstrip("，、；") + "？"
    if len(text) < 8:
        text = "想先问下你现在最想先解决哪一块？"
    return text


def _fallback_comment(supports_comment: bool) -> str:
    if not supports_comment:
        return ""
    return "已私信你，方便时看下"


def _validate_touch_text(
    *,
    first_touch: str,
    comment: str,
    supports_comment: bool,
    source_text: str,
    pack,
    pack_document,
    cases: list,
) -> list[str]:
    problems: list[str] = []
    if isinstance(first_touch, str):
        first_touch = _strip_zero_width(first_touch).strip()
    else:
        first_touch = ""
    if not (8 <= len(first_touch) <= 62):
        problems.append("first_touch_length_invalid")
    else:
        if _contains_banned(first_touch):
            problems.append("banned_word_in_first_touch")
        if _has_machine_fields(first_touch):
            problems.append("machine_field_in_first_touch")
    if supports_comment:
        if isinstance(comment, str):
            comment = _strip_zero_width(comment).strip()
        else:
            comment = ""
        if not (3 <= len(comment) <= 26):
            problems.append("comment_length_invalid")
        else:
            if _contains_banned(comment):
                problems.append("banned_word_in_comment")
            if _has_machine_fields(comment):
                problems.append("machine_field_in_comment")
    elif comment not in ("", None):
        problems.append("comment_not_supported")

    # SSOT §2.1⑥: pack vocabulary and historical D cases never widen the
    # traceability corpus; only the original post itself counts.
    _ = (pack, pack_document, cases)
    corpus, compact_corpus = _trace_corpus(source_text)
    combined = _strip_zero_width("%s\n%s" % (first_touch or "", comment or ""))
    for word in _LATIN_TOKEN_RE.findall(combined):
        folded = word.casefold()
        if folded in _COMMON_EN_WORDS:
            continue
        if folded not in corpus and folded not in compact_corpus:
            problems.append("untraceable_term:%s" % word)
    for pattern in _SERVED_CLAIM_PATTERNS:
        for match in pattern.finditer(combined):
            brand = match.group(1).strip(_BRAND_STRIP_CHARS)
            if not brand:
                continue
            folded = brand.casefold()
            compact = "".join(folded.split())
            if folded in _NON_BRAND_PHRASES or compact in _NON_BRAND_PHRASES:
                continue
            if (
                folded not in corpus
                and compact not in compact_corpus
                and folded not in _COMMON_EN_WORDS
            ):
                problems.append("untraceable_claim:%s" % brand)
    return problems


def validate_card_copy_fields(
    card: dict,
    *,
    source_text: str,
    pack=None,
    pack_document=None,
    cases: list | None = None,
) -> list[str]:
    """Public validation used by tests and by the LLM path."""
    problems: list[str] = []
    supports_comment = bool(card.get("supports_comment"))
    problems.extend(
        _validate_touch_text(
            first_touch=card.get("first_touch") or "",
            comment=card.get("comment") or "",
            supports_comment=supports_comment,
            source_text=source_text,
            pack=pack,
            pack_document=pack_document,
            cases=cases or [],
        )
    )
    for key in MATERIAL_FIELDS:
        value = card.get(key)
        if isinstance(value, str) and key not in ("source_url", "source_link_text"):
            if _has_machine_fields(value):
                problems.append("machine_field:%s" % key)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str) and _has_machine_fields(item):
                    problems.append("machine_field:%s" % key)
                    break
    return problems


def card_material_hash(card: dict) -> str:
    """Deterministic digest covering every display field plus lead identity."""
    if not isinstance(card, dict):
        raise ValueError("card_must_be_an_object")
    document: dict = {}
    for key in MATERIAL_FIELDS:
        value = card.get(key)
        if key == "reference_cases_used" and value is None:
            value = []
        document[key] = value
    for key in IDENTITY_FIELDS:
        document[key] = card.get(key)
    canonical = json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


compute_material_hash = card_material_hash


def verify_card_material_hash(card: dict, expected: str | None = None) -> bool:
    if not isinstance(card, dict):
        return False
    actual = card.get("material_hash")
    recomputed = card_material_hash(card)
    if actual != recomputed:
        return False
    if expected is not None and expected != recomputed:
        return False
    return True


def _resolve_pack_document(context, name: str, version: str) -> dict | None:
    """Read the raw pack JSON for optional copy fields (read-only)."""
    candidates: list[Path] = []
    try:
        candidates.append(context.base_dir / "packs" / name / ("%s.json" % version))
        candidates.append(context.base_dir / "packs" / name / "pack.json")
    except Exception:
        pass
    for candidate in candidates:
        try:
            owned = context.require_owned(candidate)
            if owned.is_file():
                payload = json.loads(owned.read_text(encoding="utf-8"))
                if isinstance(payload, dict):
                    return payload
        except (WorkspaceError, OSError, ValueError):
            continue
    return None


def resolve_lead_pack(
    store,
    lead: dict,
    *,
    context=None,
    builtin_packs_dir=None,
):
    """Resolve the workspace pack frozen into the lead's batch snapshot."""
    context = context or store.context
    name = None
    version = None
    batch_id = lead.get("first_batch_id") if isinstance(lead, dict) else None
    if not batch_id:
        try:
            batch_id = store.matching_batch_for_lead(int(lead["lead_id"]), int(lead["content_id"]))
        except Exception:
            batch_id = None
    if isinstance(batch_id, str) and batch_id:
        row = store._connection.execute(
            "SELECT snapshot_json FROM batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is not None:
            try:
                snapshot = json.loads(row["snapshot_json"])
            except (TypeError, ValueError):
                snapshot = {}
            task = snapshot.get("task") if isinstance(snapshot, dict) else None
            pack_ref = task.get("pack") if isinstance(task, dict) else None
            if isinstance(pack_ref, dict):
                name = pack_ref.get("name")
                version = pack_ref.get("version")
            elif isinstance(pack_ref, str) and pack_ref:
                name, _, version = pack_ref.partition("@")
            if not name and isinstance(snapshot, dict):
                task_snapshot = snapshot.get("task_snapshot")
                if isinstance(task_snapshot, dict):
                    pack_ref = task_snapshot.get("pack")
                    if isinstance(pack_ref, str) and pack_ref:
                        name, _, version = pack_ref.partition("@")
    if not isinstance(name, str) or not name:
        return None, None, {}
    version_text = str(version) if isinstance(version, str) and version else ""
    document = _resolve_pack_document(context, name, version_text) if version_text else None
    pack = None
    try:
        from .packs.registry import (
            REPO_PACKS_DIR,
            PackRegistry,
            discover_packs,
        )

        registry = PackRegistry(
            context,
            builtin_packs_dir=builtin_packs_dir or REPO_PACKS_DIR,
        )
        if version_text:
            pack = registry.load(name, version_text)
        else:
            raw_candidates = [
                context.base_dir / "packs" / name / "pack.json",
                Path(builtin_packs_dir or REPO_PACKS_DIR) / name / "pack.json",
            ]
            for raw_path in raw_candidates:
                try:
                    payload = json.loads(raw_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                candidate_version = payload.get("version") if isinstance(payload, dict) else None
                if isinstance(candidate_version, str) and candidate_version:
                    version_text = candidate_version
                    document = payload if isinstance(payload, dict) else document
                    pack = registry.load(name, version_text)
                    break
            if pack is None:
                entries = discover_packs(
                    context,
                    Path(builtin_packs_dir or REPO_PACKS_DIR),
                    exclude_names=(),
                )
                for entry in entries:
                    if entry.get("name") == name:
                        version_text = entry.get("version") or ""
                        pack = registry.load(name, version_text)
                        break
    except Exception:
        pack = None
    if document is None and pack is not None:
        document = {
            "name": getattr(pack, "name", name),
            "version": getattr(pack, "version", version_text),
            "display_name": getattr(pack, "display_name", ""),
        }
    return pack, document, {"name": name, "version": version_text}


def _deal_cases(store, pack, pack_version: str) -> list[dict]:
    """This workspace/client's historical D cases for the exact same pack."""
    if store is None or pack is None:
        return []
    try:
        from .feedback_profile import _row_matches_pack
    except Exception:
        return []
    context = store.context
    workspace_aliases = (
        context.workspace,
        context.client,
        str(context.workspace).rsplit("/", 1)[-1],
    )
    rows = store._connection.execute(
        "SELECT fe.delivery_ref, fe.updated_at, fe.event_id, "
        "d.lead_id, d.content_id, d.workspace_id, "
        "l.code AS lead_code, c.text AS text, c.extended_json AS extended_json, "
        "b.snapshot_json AS snapshot_json "
        "FROM feedback_events fe "
        "JOIN deliveries d ON d.delivery_id = fe.delivery_row_id "
        "JOIN leads l ON l.lead_id = d.lead_id "
        "JOIN contents c ON c.content_id = d.content_id "
        "JOIN batches b ON b.batch_id = COALESCE(fe.batch_id, d.batch_id, l.first_batch_id) "
        "WHERE fe.state = 'deal' AND fe.workspace_id IN (?, ?, ?) AND fe.client_id = ? "
        "AND l.client = ? "
        "AND (d.workspace_id IS NULL OR d.workspace_id IN (?, ?, ?)) "
        "ORDER BY fe.updated_at DESC, fe.event_id DESC LIMIT 20",
        (
            workspace_aliases[0],
            workspace_aliases[1],
            workspace_aliases[2],
            context.client,
            context.client,
            workspace_aliases[0],
            workspace_aliases[1],
            workspace_aliases[2],
        ),
    ).fetchall()
    taxonomy = getattr(pack, "service_taxonomy", {}) if pack is not None else {}
    cases: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        if not _row_matches_pack(
            row["snapshot_json"],
            getattr(pack, "name", ""),
            pack_version or getattr(pack, "version", None),
        ):
            continue
        code = row["lead_code"] or ""
        if not code or code in seen:
            continue
        seen.add(code)
        try:
            extended = json.loads(row["extended_json"] or "{}")
        except (TypeError, ValueError):
            extended = {}
        text = "\n".join(
            part
            for part in (
                row["text"] if isinstance(row["text"], str) else "",
                _extended_text(extended),
            )
            if part
        )
        service = _service_label(text, taxonomy)
        excerpt = _clean_text(text, 40)
        summary = "%s · %s：%s" % (code, service, excerpt) if excerpt else "%s · %s" % (
            code,
            service,
        )
        if _has_machine_fields(summary):
            summary = "%s · %s" % (code, service)
        cases.append(
            {
                "lead_code": code,
                "service_label": service,
                "summary": summary,
            }
        )
    return cases


def _cards_match_pack(store, pack, pack_version: str, cases: list[dict]) -> list[str]:
    return [
        item["summary"] if isinstance(item, dict) else str(item)
        for item in cases
        if (isinstance(item, dict) and item.get("summary"))
    ]


def _llm_messages(
    *,
    lead: dict,
    evidence: dict,
    pack,
    pack_document: dict,
    platform_cap,
    service_label: str,
    intent_label: str,
    cases: list[str],
    source_text: str,
) -> list[dict]:
    missing = [_localized_missing(item) for item in _missing_fields(evidence)]
    context_doc = {
        "platform": platform_cap.display_name,
        "first_touch_label": platform_cap.first_touch_label,
        "supports_comment": platform_cap.supports_comment,
        "intent": intent_label,
        "service": service_label,
        "source_excerpt": _clean_text(source_text, 1800),
        "judge_reason": _clean_text(evidence.get("reason") or "", 300),
        "judge_quote": _clean_text(
            evidence.get("evidence_quote") or _first_claim_quote(evidence), 300
        ),
        "missing_fields": missing,
        "pack_name": getattr(pack, "display_name", "") if pack is not None else "",
        "buyer_profile": _clean_text(
            getattr(pack, "buyer_profile", "") if pack is not None else "", 500
        ),
        "copy_persona": _clean_text(
            getattr(pack, "copy_persona", "") if pack is not None else "", 400
        ),
        "outreach_rules": [
            _clean_text(rule, 160)
            for rule in (getattr(pack, "outreach_rules", ()) or ())
        ][:8],
        "reference_cases": cases[:5],
    }
    system = (
        "你是 DeepSale 的推送前情报卡编辑。只输出一个 JSON 对象，键为 "
        "first_touch、comment、who、what、approach、post_summary。所有字段使用"
        "简体中文口语，不得输出任何内部枚举、字段名或原始 JSON。"
        "first_touch 长度 8-62 字：用「你」不用「您」，首句引用原帖具体细节，"
        "第二句给同类经验不吹公司，低门槛问句结尾；严禁出现这些词：您、报价、预算、"
        "合同、定金、微信、电话、http。comment 仅在 supports_comment 为 true 时输出"
        "3-26 字自然评论，否则输出空字符串。英文工具名或品牌名、以及「服务过/合作过/"
        "做过」等动词后接的名称必须来自原帖正文/标题/作者评论，否则不要写。"
        "参考历史成单案例时只借鉴沟通结构与切入思路，严禁在私信或评论中冒用"
        "原帖未提及的英文工具/技术名或具体客户品牌名。"
        "不要编造原帖没有出现的数字、公司名或案例。"
    )
    user = json.dumps(context_doc, ensure_ascii=False)
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _llm_fallback_reason(error_code: str | None) -> str:
    """Map a safe llm_judge error code to a precise Chinese degradation reason."""
    code = str(error_code or "").strip().casefold()
    if code == "timeout":
        return "模型响应超时，已自动降级为本地模板"
    if code == "http_429":
        return "模型服务额度不足或触发限流，已自动降级为本地模板"
    if code in ("http_401", "http_403"):
        return "模型凭据无效或无权限，已自动降级为本地模板"
    if code == "redirect_forbidden" or code == "transport_error" or code.startswith("http_5"):
        return "模型服务连接失败，已自动降级为本地模板"
    return "模型返回格式无效，已自动降级为本地模板"


def _try_llm_polish(
    *,
    store,
    config,
    messages: list[dict],
    base_card: dict,
    supports_comment: bool,
    source_text: str,
    pack,
    pack_document,
    cases: list,
    opener=None,
) -> tuple[dict | None, str]:
    try:
        parsed, error_code = llm_judge.complete_json(
            config,
            messages,
            max_tokens=600,
            timeout_s=min(float(getattr(config, "timeout_s", 20.0)), 20.0),
            opener=opener,
        )
    except Exception:
        return None, "模型调用失败，已自动降级为本地模板"
    if not isinstance(parsed, dict):
        return None, _llm_fallback_reason(error_code)
    candidate = dict(base_card)
    allowed_fields = ("first_touch", "comment", "who", "what", "approach", "post_summary")
    for field in allowed_fields:
        value = parsed.get(field)
        if field == "comment" and not supports_comment:
            value = ""
        if not isinstance(value, str) or not value.strip():
            if field == "comment" and not supports_comment:
                candidate["comment"] = ""
                continue
            return None, "模型输出字段不完整，已自动降级为本地模板"
        candidate[field] = _clean_text(value)
    problems = validate_card_copy_fields(
        candidate,
        source_text=source_text,
        pack=pack,
        pack_document=pack_document,
        cases=cases,
    )
    if problems:
        return None, "模型输出未通过合规校验，已自动降级为本地模板"
    candidate["generation_mode"] = "llm"
    candidate["fallback_reason"] = ""
    return candidate, ""


def _build_board_card(
    *,
    lead: dict,
    evidence: dict,
    pack,
    pack_document: dict,
    pack_info: dict,
    cases: list[dict],
    now: datetime | None,
) -> tuple[dict, list[str], str, dict]:
    platform_cap = resolve_platform(lead.get("platform"))
    source_text = _source_text(lead)
    title = _clean_text(
        (lead.get("extended") or {}).get("title")
        if isinstance(lead.get("extended"), dict)
        else "",
        80,
    ) or _clean_text(lead.get("text") or "", 36) or lead.get("code") or "线索"
    taxonomy = getattr(pack, "service_taxonomy", {}) if pack is not None else {}
    service_label = _service_label(source_text, taxonomy)
    intent_label = _intent_label(evidence)
    freshness = _freshness_label(lead, now)
    location = _location_label(lead, source_text)
    source_url = safe_source_url(lead.get("source_url")) or safe_source_url(
        lead.get("canonical_url")
    )
    source_link_text = (
        "[%s](%s)" % (platform_cap.source_link_label, source_url)
        if source_url
        else "原文链接不可用"
    )
    quote = _clean_text(
        evidence.get("evidence_quote") or _first_claim_quote(evidence), 120
    )
    excerpt = _clean_text(source_text, 100)
    if quote:
        post_summary = quote
        if excerpt and quote not in excerpt and len(post_summary) < 60:
            post_summary = "%s；原帖还提到：%s" % (post_summary, excerpt[:50])
    else:
        post_summary = excerpt or "原帖内容暂不可用"
    if _has_machine_fields(post_summary):
        post_summary = _clean_text(_first_claim_quote(evidence) or excerpt, 120) or "原帖内容暂不可用"
    case_summaries = _cards_match_pack(None, pack, pack_info.get("version", ""), cases)
    supports_comment = platform_cap.supports_comment
    first_touch = _fallback_first_touch(source_text, service_label)
    comment = _fallback_comment(supports_comment)
    card = {
        "platform": lead.get("platform") or "",
        "platform_label": platform_cap.display_name,
        "first_touch_label": platform_cap.first_touch_label,
        "supports_comment": supports_comment,
        "comment_label": platform_cap.comment_label,
        "source_link_label": platform_cap.source_link_label,
        "source_url": source_url,
        "source_link_text": source_link_text,
        "lead_id": int(lead["lead_id"]),
        "lead_code": lead.get("code") or "",
        "content_revision": lead.get("content_revision") or "",
        "content_hash": lead.get("content_hash") or "",
        "title": title,
        "intent_label": intent_label,
        "service_label": service_label,
        "freshness_label": freshness,
        "location_label": location,
        "value_headline": "【%s】· %s · %s · %s"
        % (intent_label, service_label, freshness, location),
        "post_summary": post_summary,
        "who": _buyer_who(lead, evidence, source_text, service_label),
        "what": _buyer_what(lead, evidence, source_text, service_label),
        "approach": _approach(source_text, service_label, evidence, pack),
        "first_touch": first_touch,
        "comment": comment,
        "reference_cases_used": case_summaries,
        "generation_mode": "fallback",
        "fallback_reason": "",
    }
    return card, case_summaries, source_text, platform_cap


def generate_card_copy(
    store,
    lead: dict,
    *,
    pack=None,
    pack_document: dict | None = None,
    pack_info: dict | None = None,
    context=None,
    builtin_packs_dir=None,
    regenerate: bool = False,
    allow_llm: bool = True,
    llm_config=None,
    llm_opener=None,
    now: datetime | None = None,
) -> dict:
    """Build (or reuse cached) pre-push card copy for one stored lead."""
    if not isinstance(lead, dict) or not lead.get("lead_id"):
        raise ValueError("lead_required")
    if "content_id" not in lead:
        resolved_document = None
        if isinstance(lead.get("lead_code") or lead.get("code"), str):
            resolved_document = store.lead_by_code(
                str(lead.get("lead_code") or lead.get("code"))
            )
        if resolved_document is None:
            resolved_document = store.lead_context(int(lead["lead_id"]))
        if resolved_document is None:
            raise ValueError("lead_missing")
        lead = resolved_document
    context = context or store.context
    if pack is None:
        resolved_pack, resolved_document, resolved_info = resolve_lead_pack(
            store,
            lead,
            context=context,
            builtin_packs_dir=builtin_packs_dir,
        )
        pack = resolved_pack
        pack_document = pack_document or resolved_document or {}
        pack_info = pack_info or resolved_info or {}
    else:
        pack_document = pack_document or {}
        pack_info = pack_info or {
            "name": getattr(pack, "name", ""),
            "version": getattr(pack, "version", ""),
        }
    pack_version = "%s@%s" % (
        pack_info.get("name") or getattr(pack, "name", "unknown"),
        pack_info.get("version") or getattr(pack, "version", "0"),
    )
    judgment = store.latest_judgment(int(lead["lead_id"]), int(lead["content_id"]))
    evidence = (
        judgment.get("evidence")
        if isinstance(judgment, dict) and isinstance(judgment.get("evidence"), dict)
        else {}
    )
    if not evidence and isinstance(judgment, dict):
        evidence = {}
    if isinstance(judgment, dict) and judgment.get("timeval_status"):
        evidence = {**evidence, "timeval_status": judgment.get("timeval_status")}
    cases = _deal_cases(store, pack, getattr(pack, "version", pack_info.get("version"))) if pack is not None else []
    cases_hash = hashlib.sha256(
        json.dumps(cases, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    config = llm_config
    if config is None and allow_llm:
        try:
            config = llm_judge.load_llm_config(context)
        except Exception:
            config = None
    elif config is None and not allow_llm:
        # The cache key includes the configured model name even when a caller
        # forbids a new network call (e.g. the final delivery send).
        try:
            config = llm_judge.load_llm_config(context)
        except Exception:
            config = None
    model_key = (
        str(getattr(config, "model", "") or "")
        if config is not None
        else "template"
    ) or "template"
    resolved_workspace = context.workspace
    cache_args = {
        "workspace_id": resolved_workspace,
        "lead_id": int(lead["lead_id"]),
        "content_revision": lead.get("content_revision") or "",
        "pack_version": pack_version,
        "platform": lead.get("platform") or "",
        "model": model_key,
        "cases_hash": cases_hash,
    }
    if not regenerate:
        cached = store.card_copy_cache_get(**cache_args)
        if isinstance(cached, dict) and cached.get("material_hash"):
            recomputed = card_material_hash(cached)
            if cached.get("material_hash") == recomputed:
                return {**cached, "from_cache": True}
    card, case_summaries, source_text, _cap = _build_board_card(
        lead=lead,
        evidence=evidence if isinstance(evidence, dict) else {},
        pack=pack,
        pack_document=pack_document or {},
        pack_info=pack_info,
        cases=cases,
        now=now,
    )
    fallback_reason = ""
    if config is None:
        fallback_reason = "未配置可用的模型网关，已使用本地模板生成"
    elif allow_llm:
        messages = _llm_messages(
            lead=lead,
            evidence=evidence if isinstance(evidence, dict) else {},
            pack=pack,
            pack_document=pack_document or {},
            platform_cap=resolve_platform(lead.get("platform")),
            service_label=card["service_label"],
            intent_label=card["intent_label"],
            cases=case_summaries,
            source_text=source_text,
        )
        candidate, reason = _try_llm_polish(
            store=store,
            config=config,
            messages=messages,
            base_card=card,
            supports_comment=bool(card["supports_comment"]),
            source_text=source_text,
            pack=pack,
            pack_document=pack_document or {},
            cases=case_summaries,
            opener=llm_opener,
        )
        if candidate is not None:
            card = candidate
        else:
            fallback_reason = reason
    else:
        # Cache miss while a new network call is forbidden: deterministic local
        # template, never silently cached over a future LLM run.
        fallback_reason = "本次使用本地模板生成（未发起模型调用）"
    if card.get("generation_mode") != "llm":
        card["generation_mode"] = "fallback"
        card["fallback_reason"] = fallback_reason or "已使用本地模板生成"
    # Final hard gate on every field before hashing/returning.
    problems = validate_card_copy_fields(
        card,
        source_text=source_text,
        pack=pack,
        pack_document=pack_document or {},
        cases=case_summaries,
    )
    if problems:
        # Never hand a non-compliant card downstream.
        raise ValueError("card_copy_invalid:%s" % problems[0])
    card["material_hash"] = card_material_hash(card)
    if allow_llm:
        stored = {key: value for key, value in card.items() if key != "from_cache"}
        store.card_copy_cache_put(**cache_args, payload=stored)
    return {**card, "from_cache": False}


def card_for_delivery(
    store,
    lead: dict,
    *,
    context=None,
    builtin_packs_dir=None,
    pack=None,
    pack_document=None,
    pack_info=None,
    allow_llm: bool = False,
    llm_opener=None,
) -> dict:
    """Card used by the send path: cache hit first, deterministic fallback next."""
    return generate_card_copy(
        store,
        lead,
        pack=pack,
        pack_document=pack_document,
        pack_info=pack_info,
        context=context,
        builtin_packs_dir=builtin_packs_dir,
        regenerate=False,
        allow_llm=allow_llm,
        llm_opener=llm_opener,
    )


build_card_copy = generate_card_copy


__all__ = [
    "FORBIDDEN_TOUCH_WORDS",
    "FORBIDDEN_MACHINE_TOKENS",
    "MATERIAL_FIELDS",
    "safe_source_url",
    "generate_card_copy",
    "build_card_copy",
    "card_for_delivery",
    "card_material_hash",
    "compute_material_hash",
    "verify_card_material_hash",
    "validate_card_copy_fields",
    "resolve_lead_pack",
]
