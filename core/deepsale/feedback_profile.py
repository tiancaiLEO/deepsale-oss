"""Workspace- and pack-isolated feedback aggregation and calibration override.

Human review decisions (pass/reject) and execution feedback (A/B/C/D) are
aggregated strictly inside one workspace database and one pack identity. Only
human review and C/D execution states affect scores: A (contacted) and B (not
contacted) are progress counters with zero scoring or hint effect.

Calibration never writes unless an explicit human actor confirms it. The only
artifact written is ``<workspace>/config/feedback_overrides/<pack>.json`` via an
owned path and an atomic replace; no ledger table or builtin pack is touched.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import time
import hashlib
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path

from .packs.base import InvalidPack
from .packs.registry import _validated

_EXPLICIT_EXCLUDE_RE = re.compile(r"(?i)(?:exclude|排除)\s*[:：]\s*([^\n;；]+)")
_EXPLICIT_SPLIT_RE = re.compile(r"[,，、;；|]+")
_UNCATEGORIZED = "uncategorized"
_CLIENT_PREF_EXPLICIT_PREFIX = "客户私有偏好（显式命中才排除）："
_EXPLICIT_ONLY_TAIL = (
    "仅当作者本人原文明确写出该条件时排除；若作者未提及，绝不拒单，"
    "仅标入 missing_fields 提醒人工复核；严禁以路人评论数量多、竞争激烈"
    "或路人发言为由拒单。"
)
_MAX_PATH_LEN = 259
_SCRATCH_ATTEMPTS = 10
_HUMAN_PREFIX_RE = re.compile(
    r"(?i)^\s*human\s*[:：]\s*[yn](?![A-Za-z0-9_])[\s:：,，;；|\-–—]*"
)
_METADATA_REASONS = frozenset(
    {
        "人工审核：拒绝",
        "人工审核:拒绝",
        "人工审核拒绝",
        "人工不通过",
        "人工通过",
        "unspecified",
        "n",
        "y",
    }
)
_COMPETITION_PHRASES = (
    "竞争太激烈",
    "竞争激烈",
    "竞争太大",
    "竞争大",
    "太多人留言",
    "留言太多",
    "评论区",
    "回复太多",
    "回复太多了",
    "评论太多",
    "评论太多了",
    "私信太多",
    "问的人太多",
    "同行太多",
    "太多同行",
    "太卷了",
    "太卷",
)
_STRUCTURAL_ASCII_TOKENS = (
    "seller_ad",
    "middleman",
    "agency",
    "headhunter",
    "author_closed",
    "closed",
    "expired",
    "stale",
    "deleted",
    "duplicate",
    "onsite",
    "low_ticket",
    "budget",
    "qualification",
    "region",
)
_STRUCTURAL_CUES = (
    "过期",
    "打不开",
    "已删",
    "重复",
    "非远程",
    "坐班",
    "公对公",
    "只和公司",
    "年龄",
    "年限",
    "经验",
    "大厂",
    "报价太低",
    "客单价",
    "预算",
    "竞争",
    "地域",
    "中介",
    "同行",
    "自荐",
    "广告",
)
_LIFECYCLE_CUES = (
    "过期",
    "过时",
    "打不开",
    "找不到了",
    "已删",
    "已删除",
    "重复",
    "expired",
    "stale",
    "deleted",
    "duplicate",
)
_BARE_NOISE_REASONS = frozenset(
    {"n", "y", "unspecified", "none", "null", "无", "未写原因", "-", "—", "/"}
)
_GENERIC_REASON_CODES = frozenset(
    {
        "human_reject",
        "human_pass",
        "reject",
        "pass",
        "agent_only",
        "unspecified",
        "custom",
    }
)
_NO_REASON_NOTE_RE = re.compile(
    r"^人工(?:不通过|驳回)[（(](?:[ny]|未写原因|[ny][，,]未写原因)[）)]$"
)
_SENTENCE_PUNCT = frozenset("，。！？；：,.!?;:、\n\r\t…—")
_RESERVED_WINDOWS_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {"com%d" % index for index in range(1, 10)}
    | {"lpt%d" % index for index in range(1, 10)}
)


class FeedbackCalibrationError(RuntimeError):
    """Feedback aggregation or calibration failure."""

    code = "feedback_calibration_error"

    def __init__(self, reason: str = "feedback_calibration_error") -> None:
        self.reason = reason
        super().__init__(reason)


class FeedbackCalibrationDenied(FeedbackCalibrationError):
    """A calibration request refused by the human-in-the-loop gate."""

    code = "feedback_calibration_denied"


def _validated_pack_name(value) -> str:
    name = _validated("name", value)
    base = name.split(".", 1)[0].rstrip(" ").casefold()
    if base in _RESERVED_WINDOWS_NAMES:
        raise InvalidPack("reserved_pack_name")
    return name


def _author_text_from_row(text, extended_json) -> str:
    parts: list[str] = []
    if isinstance(text, str) and text:
        parts.append(text)
    extended = None
    if isinstance(extended_json, str) and extended_json.strip():
        try:
            extended = json.loads(extended_json)
        except (ValueError, TypeError):
            extended = None
    if isinstance(extended, Mapping):
        for key in ("title", "body", "full_text", "cover_text", "cover"):
            value = extended.get(key)
            if isinstance(value, str) and value:
                parts.append(value)
    return "\n".join(parts)


def match_service_categories(text: str, taxonomy: Mapping[str, tuple[str, ...]]) -> list[str]:
    """Match text against a pack's service taxonomy; fall back to uncategorized."""
    if not isinstance(taxonomy, Mapping):
        return [_UNCATEGORIZED]
    if not isinstance(text, str) or not text.strip():
        return [_UNCATEGORIZED]
    folded = text.casefold()
    matched: list[str] = []
    for category, synonyms in taxonomy.items():
        if not isinstance(category, str) or not category.strip():
            continue
        name = category.strip()
        hit = name.casefold() in folded
        if not hit:
            if isinstance(synonyms, str):
                synonyms = (synonyms,)
            if isinstance(synonyms, Sequence):
                for synonym in synonyms:
                    if (
                        isinstance(synonym, str)
                        and synonym.strip()
                        and synonym.casefold() in folded
                    ):
                        hit = True
                        break
        if hit and name not in matched:
            matched.append(name)
    return matched or [_UNCATEGORIZED]


def _empty_stats() -> dict:
    return {
        "approved": 0,
        "rejected": 0,
        "contacted": 0,
        "not_contacted": 0,
        "not_interested": 0,
        "deal": 0,
        "score": 0,
    }


def _pack_names_in_value(value) -> list[str]:
    if isinstance(value, Mapping):
        name = value.get("name")
        if isinstance(name, str) and name.strip():
            return [name.strip()]
        alt = value.get("pack_name")
        if isinstance(alt, str) and alt.strip():
            return _pack_names_in_value(alt)
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if "@" in text:
            text = text.split("@", 1)[0].strip()
        return [text] if text else []
    return []


def _snapshot_pack_names(snapshot) -> set[str]:
    names: set[str] = set()
    stack = [(snapshot, 0)]
    while stack:
        current, level = stack.pop()
        if level > 6:
            continue
        if isinstance(current, Mapping):
            for key in ("pack", "pack_name"):
                if key in current:
                    names.update(_pack_names_in_value(current.get(key)))
            for value in current.values():
                if isinstance(value, (Mapping, list, tuple)):
                    stack.append((value, level + 1))
        elif isinstance(current, (list, tuple)):
            for item in current:
                if isinstance(item, (Mapping, list, tuple)):
                    stack.append((item, level + 1))
    return names


def _row_pack_names(snapshot_json) -> set[str]:
    if not isinstance(snapshot_json, str) or not snapshot_json.strip():
        return set()
    try:
        snapshot = json.loads(snapshot_json)
    except (ValueError, TypeError):
        return set()
    return _snapshot_pack_names(snapshot)


def _snapshot_pack_pairs(snapshot) -> set[tuple[str, str | None]]:
    pairs: set[tuple[str, str | None]] = set()
    stack = [(snapshot, 0)]
    while stack:
        current, level = stack.pop()
        if level > 6:
            continue
        if isinstance(current, Mapping):
            for key in ("pack", "pack_name"):
                if key not in current:
                    continue
                value = current.get(key)
                if isinstance(value, Mapping):
                    name = value.get("name")
                    version = value.get("version")
                    if isinstance(name, str) and name.strip():
                        pairs.add(
                            (
                                name.strip(),
                                str(version).strip() if version is not None else None,
                            )
                        )
                elif isinstance(value, str) and value.strip():
                    text = value.strip()
                    if "@" in text:
                        name, _, version = text.partition("@")
                        pairs.add((name.strip(), version.strip() or None))
                    else:
                        pairs.add((text, None))
            for value in current.values():
                if isinstance(value, (Mapping, list, tuple)):
                    stack.append((value, level + 1))
        elif isinstance(current, (list, tuple)):
            for item in current:
                if isinstance(item, (Mapping, list, tuple)):
                    stack.append((item, level + 1))
    return pairs


def _row_matches_pack(
    snapshot_json, pack_name: str, pack_version: str | None
) -> bool:
    if not isinstance(snapshot_json, str) or not snapshot_json.strip():
        return False
    try:
        snapshot = json.loads(snapshot_json)
    except (ValueError, TypeError):
        return False
    if not pack_version:
        return pack_name in _snapshot_pack_names(snapshot)
    for name, version in _snapshot_pack_pairs(snapshot):
        if name == pack_name and version == str(pack_version):
            return True
    return False


def _first_text(*values) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _explicit_exclude_tokens(text: str) -> list[str]:
    if not isinstance(text, str) or not text:
        return []
    tokens: list[str] = []
    for match in _EXPLICIT_EXCLUDE_RE.finditer(text):
        group = match.group(1)
        for part in _EXPLICIT_SPLIT_RE.split(group):
            cleaned = part.strip().strip("'\"“”‘’").strip()
            if cleaned:
                tokens.append(cleaned)
    return tokens


def _normalized_phrase(text: str) -> str:
    return " ".join(text.strip().split()).casefold()


def _is_lifecycle_noise(text) -> bool:
    """Return True for post-lifecycle or bare no-reason rejection noise."""
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped:
        return False
    if not _HUMAN_PREFIX_RE.sub("", stripped).strip():
        return True
    folded = " ".join(stripped.split()).casefold()
    if folded in _BARE_NOISE_REASONS:
        return True
    if folded in _METADATA_REASONS:
        return True
    cleaned_folded = _HUMAN_PREFIX_RE.sub("", folded).strip()
    if cleaned_folded in _METADATA_REASONS or cleaned_folded in _BARE_NOISE_REASONS:
        return True
    compact = "".join(folded.split())
    if compact in _BARE_NOISE_REASONS:
        return True
    if _NO_REASON_NOTE_RE.match(compact):
        return True
    return any(cue in folded for cue in _LIFECYCLE_CUES)


def _is_competition_noise(text) -> bool:
    """Return True only for pure competitor/comment-count emotional noise."""
    if not isinstance(text, str):
        return False
    compact = re.sub(
        r"[\s，。！？；：,.!?;:、…\-–—（）()\[\]【】]+", "", text
    ).casefold()
    if not compact:
        return False
    for filler in ("真的", "实在", "现在", "这边", "了", "的", "啊", "呀", "吧", "呢"):
        compact = compact.replace(filler, "")
    for phrase in _COMPETITION_PHRASES:
        compact = compact.replace(phrase, "")
    return compact == ""


def _is_metadata_noise(text) -> bool:
    if not isinstance(text, str):
        return False
    stripped = _HUMAN_PREFIX_RE.sub("", text.strip()).strip()
    if not stripped:
        return True
    folded = " ".join(stripped.split()).casefold()
    compact = "".join(folded.split())
    if folded in _METADATA_REASONS or compact in _METADATA_REASONS:
        return True
    return bool(_NO_REASON_NOTE_RE.match(compact))


def _is_hint_noise(text) -> bool:
    return (
        _is_lifecycle_noise(text)
        or _is_metadata_noise(text)
        or _is_competition_noise(text)
    )


def _clean_reason_lines(value) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        return []
    lines: list[str] = []
    for raw_line in value.splitlines():
        stripped = _HUMAN_PREFIX_RE.sub("", raw_line.strip()).strip()
        line = stripped.strip("，,。；;、|")
        if not line or _EXPLICIT_EXCLUDE_RE.search(line) or _is_hint_noise(line):
            continue
        lines.append(line)
    return lines


def _explicit_only_hint(label: str, count: int) -> str:
    return (
        "客户历史明确拒收偏好（显式命中才排除）：「%s」（出现 %d 次）。%s"
        % (label, count, _EXPLICIT_ONLY_TAIL)
    )


_SUGGESTION_HINT_PREFIX = "客户历史明确拒收偏好（显式命中才排除）：「"


def _parse_suggestion_hint(hint):
    if not isinstance(hint, str) or not hint.startswith(_SUGGESTION_HINT_PREFIX):
        return None
    body = hint[len(_SUGGESTION_HINT_PREFIX):]
    label, marker, rest = body.partition("」（出现 ")
    if not marker:
        return None
    count_text, closing, _ = rest.partition(" 次）")
    if not closing or not count_text.isdigit():
        return None
    return label, int(count_text)


def _suggestion_identity_from_hint(hint):
    parsed = _parse_suggestion_hint(hint)
    if parsed is None:
        return None
    return _normalized_phrase(parsed[0])


def _empty_client_preferences() -> dict:
    return {
        "work_mode": "any",
        "contract_entity": "any",
        "excluded_subtypes": [],
        "min_budget_note": "",
        "extra_exclusions": [],
    }


def _client_preferences_active(preferences: Mapping) -> bool:
    return bool(
        preferences.get("work_mode", "any") != "any"
        or preferences.get("contract_entity", "any") != "any"
        or preferences.get("excluded_subtypes")
        or preferences.get("min_budget_note")
        or preferences.get("extra_exclusions")
    )


def _normalize_client_preferences(
    *,
    work_mode="any",
    contract_entity="any",
    excluded_subtypes=(),
    min_budget_note="",
    extra_exclusions=(),
) -> dict:
    if not isinstance(work_mode, str) or work_mode.strip() not in (
        "any",
        "remote_only",
    ):
        raise FeedbackCalibrationError("invalid_work_mode")
    if not isinstance(contract_entity, str) or contract_entity.strip() not in (
        "any",
        "individual_only",
        "company_only",
    ):
        raise FeedbackCalibrationError("invalid_contract_entity")
    if min_budget_note is None:
        budget = ""
    elif not isinstance(min_budget_note, str):
        raise FeedbackCalibrationError("invalid_min_budget_note")
    else:
        budget = " ".join(min_budget_note.strip().split())
    return {
        "work_mode": work_mode.strip(),
        "contract_entity": contract_entity.strip(),
        "excluded_subtypes": _validated_terms(
            excluded_subtypes, "excluded_subtypes"
        ),
        "min_budget_note": budget,
        "extra_exclusions": _validated_terms(
            extra_exclusions, "extra_exclusions"
        ),
    }


def _compile_client_preference_hints(preferences: Mapping) -> list[str]:
    hints: list[str] = []
    work_mode = preferences.get("work_mode", "any")
    if work_mode == "remote_only":
        hints.append(
            _CLIENT_PREF_EXPLICIT_PREFIX
            + "仅接远程（禁忌条件：必须坐班/驻场/线下办公/仅限本地线下；"
            "缺失字段：工作方式/是否远程未知）。"
            + _EXPLICIT_ONLY_TAIL
        )
    entity = preferences.get("contract_entity", "any")
    if entity == "individual_only":
        hints.append(
            _CLIENT_PREF_EXPLICIT_PREFIX
            + "仅个人接单（禁忌条件：必须公对公/只和公司合作/不接个人；"
            "缺失字段：是否要求公对公未知）。"
            + _EXPLICIT_ONLY_TAIL
        )
    elif entity == "company_only":
        hints.append(
            _CLIENT_PREF_EXPLICIT_PREFIX
            + "仅公司主体对接（禁忌条件：只要个人不找公司；"
            "缺失字段：签约主体未知）。"
            + _EXPLICIT_ONLY_TAIL
        )
    subtypes = preferences.get("excluded_subtypes", ())
    if subtypes:
        hints.append(
            _CLIENT_PREF_EXPLICIT_PREFIX
            + "明确不接的细分品类或服务形态：%s（禁忌条件：求购上述细分项"
            "之一；缺失字段：细分需求）。" % "、".join(subtypes)
            + _EXPLICIT_ONLY_TAIL
        )
    budget = preferences.get("min_budget_note", "")
    if budget:
        hints.append(
            _CLIENT_PREF_EXPLICIT_PREFIX
            + "最低客单价红线：%s（禁忌条件：明确写出低于该预算；"
            "缺失字段：预算未知）。" % budget
            + _EXPLICIT_ONLY_TAIL
        )
    exclusions = preferences.get("extra_exclusions", ())
    if exclusions:
        hints.append(
            _CLIENT_PREF_EXPLICIT_PREFIX
            + "额外硬性资质或地域红线：%s（禁忌条件：上述资质或地域限制）。"
            % "、".join(exclusions)
            + _EXPLICIT_ONLY_TAIL
        )
    return hints


def build_onboarding_preferences(
    *,
    work_mode="any",
    contract_entity="any",
    excluded_subtypes=(),
    min_budget_note="",
    extra_exclusions=(),
) -> dict:
    """Build the normalized 5-item onboarding client preference card."""
    preferences = _normalize_client_preferences(
        work_mode=work_mode,
        contract_entity=contract_entity,
        excluded_subtypes=excluded_subtypes,
        min_budget_note=min_budget_note,
        extra_exclusions=extra_exclusions,
    )
    hints = _compile_client_preference_hints(preferences)
    active = _client_preferences_active(preferences)
    return {
        "client_preferences": preferences,
        "feedback_exclude": [],
        "feedback_hints": hints,
        "active": active,
        "empty": not active,
    }


def _is_structural_reason(reason_code, reason_text, note) -> bool:
    """Classify structural/lifecycle/constraint rejections that must not
    penalize a post's matched service categories."""
    fields = [
        value.strip()
        for value in (reason_code, reason_text, note)
        if isinstance(value, str) and value.strip()
    ]
    if not fields:
        return False
    if all(_is_lifecycle_noise(value) for value in fields):
        return True
    combined = " ".join(fields).casefold()
    if any(token in combined for token in _STRUCTURAL_ASCII_TOKENS):
        return True
    if any(cue in combined for cue in _STRUCTURAL_CUES):
        return True
    return any(_is_lifecycle_noise(value) for value in fields)


def _is_excludable_keyword(token) -> bool:
    if not isinstance(token, str):
        return False
    cleaned = token.strip()
    if not cleaned or len(cleaned) > 12:
        return False
    if any(ch in _SENTENCE_PUNCT for ch in cleaned):
        return False
    if _is_lifecycle_noise(cleaned):
        return False
    return True


def _is_generic_reason_code(value) -> bool:
    return isinstance(value, str) and value.strip().casefold() in _GENERIC_REASON_CODES


def build_feedback_profile(
    store,
    pack,
    *,
    min_exclude_count: int = 2,
    min_hint_count: int = 2,
    task_id: str | None = None,
    pack_version: str | None = None,
) -> dict:
    """Aggregate one pack's feedback inside the current workspace store."""
    if isinstance(min_exclude_count, bool) or not isinstance(min_exclude_count, int):
        raise FeedbackCalibrationError("invalid_min_exclude_count")
    if min_exclude_count < 1:
        raise FeedbackCalibrationError("invalid_min_exclude_count")
    if isinstance(min_hint_count, bool) or not isinstance(min_hint_count, int):
        raise FeedbackCalibrationError("invalid_min_hint_count")
    if min_hint_count < 1:
        raise FeedbackCalibrationError("invalid_min_hint_count")
    context = store.context
    client = context.client
    connection = store._connection
    pack_name = pack.name
    taxonomy = getattr(pack, "service_taxonomy", {}) or {}

    categories: list[str] = []
    if isinstance(taxonomy, Mapping):
        for category in taxonomy:
            if isinstance(category, str) and category.strip():
                categories.append(category.strip())
    service_scores: dict[str, int] = {category: 0 for category in categories}
    per_service: dict[str, dict] = {
        category: _empty_stats() for category in categories
    }
    counts = {
        "human_pass": 0,
        "human_reject": 0,
        "feedback_a_contacted": 0,
        "feedback_b_not_contacted": 0,
        "feedback_c_not_interested": 0,
        "feedback_d_deal": 0,
    }
    reject_reason_histogram: dict[str, int] = {}
    reason_label_counts: dict[str, list] = {}
    candidate_tokens: dict[str, str] = {}
    positive_texts: list[str] = []

    def stats_for(category: str) -> dict:
        if category not in per_service:
            per_service[category] = _empty_stats()
        return per_service[category]

    def score_category(category: str, delta: int) -> None:
        service_scores[category] = service_scores.get(category, 0) + delta
        stats_for(category)["score"] += delta

    def add_candidate(token: str) -> None:
        cleaned = token.strip()
        if not cleaned:
            return
        key = cleaned.casefold()
        if key not in candidate_tokens:
            candidate_tokens[key] = cleaned

    decision_rows = connection.execute(
        "SELECT d.decision, d.reason_code, d.reason_text, d.note, "
        "l.task_id AS lead_task_id, "
        "c.text AS text, c.extended_json AS extended_json, "
        "b.snapshot_json AS snapshot_json "
        "FROM decisions d "
        "JOIN leads l ON l.lead_id = d.lead_id "
        "JOIN contents c ON c.content_id = d.content_id "
        "JOIN batches b ON b.batch_id = COALESCE(d.batch_id, l.first_batch_id) "
        "WHERE d.actor = 'human' AND l.client = ? AND b.client = ? "
        + ("AND l.task_id = ? " if task_id is not None else "")
        + "ORDER BY d.lead_id, d.content_id",
        (client, client) + ((str(task_id),) if task_id is not None else ()),
    ).fetchall()

    for row in decision_rows:
        if not _row_matches_pack(row["snapshot_json"], pack_name, pack_version):
            continue
        decision = row["decision"]
        author_text = _author_text_from_row(row["text"], row["extended_json"])
        categories_hit = match_service_categories(author_text, taxonomy)
        if decision == "pass":
            counts["human_pass"] += 1
            for category in categories_hit:
                if category == _UNCATEGORIZED:
                    continue
                score_category(category, 2)
                stats_for(category)["approved"] += 1
            if author_text:
                positive_texts.append(author_text)
        elif decision == "reject":
            counts["human_reject"] += 1
            reason_code = row["reason_code"]
            reason_text = row["reason_text"]
            note = row["note"]
            structural = _is_structural_reason(reason_code, reason_text, note)
            if not structural:
                for category in categories_hit:
                    if category == _UNCATEGORIZED:
                        continue
                    score_category(category, -2)
                    stats_for(category)["rejected"] += 1
            reason = _first_text(reason_code, reason_text, note)
            if not reason:
                reason = "unspecified"
            reject_reason_histogram[reason] = reject_reason_histogram.get(reason, 0) + 1
            for field_value in (reason_text, note):
                for token in _explicit_exclude_tokens(field_value):
                    add_candidate(token)
            row_labels: list[tuple[str, str]] = []
            seen_row_labels: set[str] = set()
            had_reason_text = any(
                isinstance(value, str) and value.strip()
                for value in (reason_text, note)
            )
            for field_value in (reason_text, note):
                for line in _clean_reason_lines(field_value):
                    normalized = _normalized_phrase(line)
                    if not normalized or normalized in seen_row_labels:
                        continue
                    seen_row_labels.add(normalized)
                    row_labels.append((normalized, line))
            # A non-empty reason that reduces to lifecycle/generic noise is not
            # a business rejection label; never fall back to the code in that
            # case (which would manufacture "custom x2" suggestions).
            if not row_labels and not had_reason_text and isinstance(reason_code, str):
                for code_text in _clean_reason_lines(reason_code):
                    if _is_generic_reason_code(code_text):
                        continue
                    normalized = _normalized_phrase(code_text)
                    if not normalized or normalized in seen_row_labels:
                        continue
                    seen_row_labels.add(normalized)
                    row_labels.append((normalized, code_text))
            for normalized, stripped in row_labels:
                entry = reason_label_counts.setdefault(normalized, [stripped, 0])
                entry[1] += 1

    feedback_rows = connection.execute(
        "SELECT fe.state AS state, l.task_id AS lead_task_id, c.text AS text, "
        "c.extended_json AS extended_json, b.snapshot_json AS snapshot_json "
        "FROM feedback_events fe "
        "JOIN deliveries d ON d.delivery_id = fe.delivery_row_id "
        "JOIN leads l ON l.lead_id = d.lead_id "
        "JOIN contents c ON c.content_id = d.content_id "
        "JOIN batches b ON b.batch_id = COALESCE(fe.batch_id, d.batch_id, l.first_batch_id) "
        "WHERE fe.client_id = ? AND l.client = ? AND b.client = ? "
        + ("AND l.task_id = ? " if task_id is not None else "")
        + "ORDER BY fe.event_id",
        (client, client, client) + ((str(task_id),) if task_id is not None else ()),
    ).fetchall()

    for row in feedback_rows:
        if not _row_matches_pack(row["snapshot_json"], pack_name, pack_version):
            continue
        state = row["state"]
        author_text = _author_text_from_row(row["text"], row["extended_json"])
        if state == "contacted":
            counts["feedback_a_contacted"] += 1
            for category in match_service_categories(author_text, taxonomy):
                if category == _UNCATEGORIZED:
                    continue
                stats_for(category)["contacted"] += 1
        elif state == "not_contacted":
            counts["feedback_b_not_contacted"] += 1
            for category in match_service_categories(author_text, taxonomy):
                if category == _UNCATEGORIZED:
                    continue
                stats_for(category)["not_contacted"] += 1
        elif state == "not_interested":
            counts["feedback_c_not_interested"] += 1
            for category in match_service_categories(author_text, taxonomy):
                if category == _UNCATEGORIZED:
                    continue
                score_category(category, -3)
                stats_for(category)["not_interested"] += 1
        elif state == "deal":
            counts["feedback_d_deal"] += 1
            for category in match_service_categories(author_text, taxonomy):
                if category == _UNCATEGORIZED:
                    continue
                score_category(category, 5)
                stats_for(category)["deal"] += 1
            if author_text:
                positive_texts.append(author_text)

    for normalized, (original, count) in reason_label_counts.items():
        if (
            count >= min_exclude_count
            and _is_excludable_keyword(original)
            and not _is_structural_reason(None, original, None)
        ):
            add_candidate(original)

    folded_positive = [positive.casefold() for positive in positive_texts]
    candidate_exclude: list[str] = []
    for token in candidate_tokens.values():
        if _is_lifecycle_noise(token):
            continue
        folded = token.casefold()
        compact = "".join(folded.split())
        if any(
            folded in positive or (compact and compact in "".join(positive.split()))
            for positive in folded_positive
        ):
            continue
        candidate_exclude.append(token)

    preferred_services: list[str] = []
    suppressed_services: list[str] = []
    for category, score in service_scores.items():
        if category == _UNCATEGORIZED:
            continue
        stats = stats_for(category)
        if score > 0:
            preferred_services.append(category)
        if (
            score < 0
            and stats["rejected"] + stats["not_interested"] >= 2
            and stats["approved"] == 0
            and stats["deal"] == 0
        ):
            suppressed_services.append(category)

    ordered_labels = sorted(
        reason_label_counts.items(),
        key=lambda item: (-item[1][1], item[0]),
    )
    pending_suggestions: list[dict] = []
    suggestion_catalog: dict[str, dict] = {}
    for normalized, (original, count) in ordered_labels:
        if _is_hint_noise(original):
            continue
        suggestion = {
            "suggestion_id": "sug_%s"
            % hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:12],
            "label": original,
            "count": count,
            "apply_mode": "explicit_only",
            "hint_text": _explicit_only_hint(original, count),
        }
        suggestion_catalog[normalized] = dict(suggestion)
        if count >= min_hint_count and len(pending_suggestions) < 8:
            pending_suggestions.append(dict(suggestion))

    screening_hints: list[str] = [
        suggestion["hint_text"] for suggestion in pending_suggestions
    ]
    if suppressed_services:
        screening_hints.append(
            "以下服务被持续负反馈抑制：%s" % "、".join(suppressed_services)
        )
    c_count = counts["feedback_c_not_interested"]
    if c_count > 0:
        screening_hints.append("执行反馈中有 %d 条明确不感兴趣" % c_count)

    return {
        "applied": False,
        "pack_name": pack_name,
        "pack_version": getattr(pack, "version", ""),
        "workspace": context.workspace,
        "client": client,
        "counts": counts,
        "service_scores": service_scores,
        "preferred_services": preferred_services,
        "suppressed_services": suppressed_services,
        "candidate_exclude": candidate_exclude,
        "pending_suggestions": pending_suggestions,
        "suggestion_catalog": suggestion_catalog,
        "screening_hints": screening_hints,
        "reject_reason_histogram": reject_reason_histogram,
        "per_service": per_service,
        "min_exclude_count": min_exclude_count,
        "min_hint_count": min_hint_count,
    }


def _override_path(context, pack_name: str):
    return (
        context.base_dir
        / "config"
        / "feedback_overrides"
        / ("%s.json" % pack_name)
    )


def _prepare_override_dir(context):
    base = context.base_dir
    config_dir = base / "config"
    override_dir = config_dir / "feedback_overrides"
    for directory in (config_dir, override_dir):
        if not directory.is_absolute() or not directory.is_relative_to(base):
            raise FeedbackCalibrationError("feedback_override_dir_invalid")
        try:
            info = os.lstat(directory)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & 0x400
        ):
            raise FeedbackCalibrationError("feedback_override_dir_link")
        if not stat.S_ISDIR(info.st_mode):
            raise FeedbackCalibrationError("feedback_override_dir_invalid")
    base_real = Path(os.path.realpath(base))
    if not Path(os.path.realpath(override_dir)).is_relative_to(base_real):
        raise FeedbackCalibrationError("feedback_override_dir_invalid")
    if not override_dir.exists():
        try:
            override_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise FeedbackCalibrationError("feedback_override_dir_invalid") from None
    info = os.lstat(override_dir)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise FeedbackCalibrationError("feedback_override_dir_invalid")
    if not Path(os.path.realpath(override_dir)).is_relative_to(base_real):
        raise FeedbackCalibrationError("feedback_override_dir_invalid")
    return override_dir


def _validated_terms(value, name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise FeedbackCalibrationError("invalid_%s" % name)
    ordered: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise FeedbackCalibrationError("invalid_%s" % name)
        cleaned = item.strip()
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(cleaned)
    return ordered


def load_feedback_override(context, pack_name: str) -> dict:
    """Load one workspace override after validating the pack identifier."""
    name = _validated_pack_name(pack_name)
    path = _override_path(context, name)
    owned = context.require_owned(path)
    default_prefs = _empty_client_preferences()
    empty = {
        "pack_name": name,
        "workspace": context.workspace,
        "feedback_exclude": [],
        "feedback_hints": [],
        "client_preferences": default_prefs,
    }
    if not owned.exists():
        return empty
    try:
        payload = json.loads(owned.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise FeedbackCalibrationError("feedback_override_unreadable") from None
    if not isinstance(payload, dict):
        raise FeedbackCalibrationError("feedback_override_invalid")
    exclude = payload.get("feedback_exclude", [])
    hints = payload.get("feedback_hints", [])
    if not isinstance(exclude, (list, tuple)) or not isinstance(hints, (list, tuple)):
        raise FeedbackCalibrationError("feedback_override_invalid")
    prefs = default_prefs
    raw_prefs = payload.get("client_preferences")
    if raw_prefs is not None:
        if not isinstance(raw_prefs, Mapping):
            raise FeedbackCalibrationError("feedback_override_invalid")
        try:
            prefs = _normalize_client_preferences(
                work_mode=raw_prefs.get("work_mode", "any"),
                contract_entity=raw_prefs.get("contract_entity", "any"),
                excluded_subtypes=raw_prefs.get("excluded_subtypes", ()),
                min_budget_note=raw_prefs.get("min_budget_note", ""),
                extra_exclusions=raw_prefs.get("extra_exclusions", ()),
            )
        except FeedbackCalibrationError:
            raise FeedbackCalibrationError("feedback_override_invalid") from None
    result = {
        "pack_name": name,
        "workspace": context.workspace,
        "feedback_exclude": _validated_terms(exclude, "feedback_overrides_exclude"),
        "feedback_hints": _validated_terms(hints, "feedback_overrides_hints"),
        "client_preferences": prefs,
    }
    if isinstance(payload.get("confirmed_by"), str):
        result["confirmed_by"] = payload["confirmed_by"]
    if isinstance(payload.get("confirmed_at"), str):
        result["confirmed_at"] = payload["confirmed_at"]
    return result


def _is_compiled_onboarding_hint(hint) -> bool:
    return isinstance(hint, str) and hint.startswith(_CLIENT_PREF_EXPLICIT_PREFIX)


def _write_override(
    context,
    name: str,
    *,
    feedback_exclude: Sequence[str],
    feedback_hints: Sequence[str],
    client_preferences: Mapping | None,
) -> tuple[Path, str]:
    owned_dir = _prepare_override_dir(context)
    target = context.require_owned(_override_path(context, name))
    if target.exists() and not target.is_file():
        raise FeedbackCalibrationError("feedback_override_target_invalid")
    confirmed_at = datetime.now().astimezone().isoformat(timespec="seconds")
    payload = {
        "pack_name": name,
        "workspace": context.workspace,
        "feedback_exclude": list(feedback_exclude),
        "feedback_hints": list(feedback_hints),
        "confirmed_by": "human",
        "confirmed_at": confirmed_at,
    }
    if client_preferences is not None:
        payload["client_preferences"] = dict(client_preferences)
    scratch = None
    handle = None
    try:
        text = (
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        )
        for _ in range(_SCRATCH_ATTEMPTS):
            candidate = context.require_owned(
                owned_dir / _override_scratch_name(target)
            )
            try:
                handle = os.open(
                    str(candidate),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                )
            except FileExistsError:
                continue
            except OSError:
                raise FeedbackCalibrationError("feedback_override_write_failed") from None
            scratch = candidate
            break
        if handle is None or scratch is None:
            raise FeedbackCalibrationError("feedback_override_write_failed")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            handle = None
            stream.write(text)
        os.replace(scratch, target)
    except BaseException as error:
        if handle is not None:
            try:
                os.close(handle)
            except OSError:
                pass
        if scratch is not None:
            try:
                scratch.unlink()
            except OSError:
                pass
        if isinstance(error, FeedbackCalibrationError):
            raise
        if isinstance(error, Exception):
            raise FeedbackCalibrationError("feedback_override_write_failed") from None
        raise
    return target, confirmed_at


def _override_scratch_name(target: Path) -> str:
    """Short random same-directory scratch name within the Windows path budget."""
    budget = _MAX_PATH_LEN - len(str(target.parent)) - 1
    if budget >= 20:
        return "%s.tmp" % secrets.token_hex(8)
    if budget < 6:
        raise FeedbackCalibrationError("feedback_override_write_failed")
    hex_len = budget - 4
    raw = secrets.token_hex((hex_len + 1) // 2)[:hex_len]
    return "%s.tmp" % raw


def _resolve_selected_suggestions(profile, selected) -> list[str]:
    return [
        entry["hint_text"]
        for entry in _resolve_selected_suggestion_entries(profile, selected)
    ]


def _resolve_selected_suggestion_entries(profile, selected) -> list[dict]:
    if profile is None or not isinstance(profile, Mapping):
        raise FeedbackCalibrationError("selected_suggestions_require_profile")
    if isinstance(selected, (str, bytes)) or not isinstance(selected, Sequence):
        raise FeedbackCalibrationError("invalid_selected_suggestions")
    suggestions = profile.get("pending_suggestions", ())
    if not isinstance(suggestions, Sequence) or isinstance(suggestions, (str, bytes)):
        raise FeedbackCalibrationError("invalid_selected_suggestions")
    by_id: dict[str, Mapping] = {}
    by_label: dict[str, Mapping] = {}
    for suggestion in suggestions:
        if not isinstance(suggestion, Mapping):
            continue
        sid = suggestion.get("suggestion_id")
        label = suggestion.get("label")
        if isinstance(sid, str):
            by_id[sid.casefold()] = suggestion
        if isinstance(label, str):
            by_label[_normalized_phrase(label)] = suggestion
    resolved: list[dict] = []
    for token in selected:
        if not isinstance(token, str) or not token.strip():
            raise FeedbackCalibrationError("invalid_selected_suggestions")
        key = token.strip().casefold()
        match = by_id.get(key) or by_label.get(_normalized_phrase(token))
        if match is None or not isinstance(match.get("hint_text"), str):
            raise FeedbackCalibrationError("unknown_selected_suggestion")
        hint_text = match["hint_text"]
        label = match.get("label")
        if not isinstance(label, str) or not label.strip():
            parsed = _parse_suggestion_hint(hint_text)
            label = parsed[0] if parsed is not None else token.strip()
        identity = _normalized_phrase(label)
        if not identity:
            raise FeedbackCalibrationError("unknown_selected_suggestion")
        count = match.get("count")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            parsed = _parse_suggestion_hint(hint_text)
            count = parsed[1] if parsed is not None else 0
        sid = match.get("suggestion_id")
        if not isinstance(sid, str) or not sid.strip():
            sid = "sug_%s" % hashlib.sha1(identity.encode("utf-8")).hexdigest()[:12]
        resolved.append(
            {
                "suggestion_id": sid.strip(),
                "label": label,
                "identity": identity,
                "count": int(count),
                "hint_text": hint_text,
            }
        )
    return resolved


def _merge_hints_with_selected(
    compiled,
    existing_hints,
    incoming_hints,
    selected_entries,
    *,
    profile=None,
    limit: int = 8,
):
    """Merge/de-dupe suggestions by stable identity, baseline-first, count desc.

    Returns (hints, applied_suggestion_ids, unapplied_suggestion_ids). Replaying
    the same suggestion ID updates its count in place instead of appending a
    synonymous second hint; suggestions that do not fit the 8-hint cap are
    reported as unapplied rather than silently claimed as applied.
    """
    manual: list[str] = []
    suggestions: dict[str, dict] = {}
    order = 0
    for hint in existing_hints:
        parsed = _parse_suggestion_hint(hint)
        if parsed is None:
            manual.append(hint)
            continue
        label, count = parsed
        identity = _normalized_phrase(label)
        if not identity:
            manual.append(hint)
            continue
        previous = suggestions.get(identity)
        entry = {
            "label": label,
            "identity": identity,
            "count": int(count),
            "hint_text": hint,
            "order": previous["order"] if previous is not None else order,
        }
        entry = _refresh_existing_suggestion_entry(entry, profile)
        if previous is None:
            order += 1
        if previous is None or entry["count"] >= previous["count"]:
            suggestions[identity] = entry
    manual.extend(incoming_hints)
    for entry in selected_entries:
        identity = entry["identity"]
        previous = suggestions.get(identity)
        suggestions[identity] = {
            "label": entry["label"],
            "identity": identity,
            "count": int(entry["count"]),
            "hint_text": entry["hint_text"],
            "order": previous["order"] if previous is not None else order,
        }
        if previous is None:
            order += 1
    ordered_suggestions = sorted(
        suggestions.values(),
        key=lambda item: (-int(item["count"]), int(item["order"]), item["identity"]),
    )
    raw = [
        *compiled,
        *manual,
        *[entry["hint_text"] for entry in ordered_suggestions],
    ]
    terms = _validated_terms(raw, "feedback_hints")[:limit]
    final_identities = {
        identity
        for hint in terms
        for identity in (_suggestion_identity_from_hint(hint),)
        if identity
    }
    applied: list[str] = []
    unapplied: list[str] = []
    for entry in selected_entries:
        target = applied if entry["identity"] in final_identities else unapplied
        if entry["suggestion_id"] not in target:
            target.append(entry["suggestion_id"])
    applied_set = set(applied)
    unapplied = [sid for sid in unapplied if sid not in applied_set]
    return terms, applied, unapplied


def _refresh_existing_suggestion_entry(entry: dict, profile) -> dict:
    """Refresh a confirmed suggestion's count/hint from current valid stats."""
    if not isinstance(profile, Mapping):
        return entry
    catalog = profile.get("suggestion_catalog")
    if not isinstance(catalog, Mapping):
        return entry
    current = catalog.get(entry["identity"])
    if not isinstance(current, Mapping):
        return entry
    label = current.get("label")
    count = current.get("count")
    hint_text = current.get("hint_text")
    if (
        isinstance(label, str)
        and label
        and isinstance(count, int)
        and not isinstance(count, bool)
        and count >= 0
        and isinstance(hint_text, str)
        and hint_text
    ):
        return {
            **entry,
            "label": label,
            "count": int(count),
            "hint_text": hint_text,
        }
    return entry


def _compose_onboarding_hints(
    compiled, base_hints, *, profile=None, limit: int = 8
) -> list[str]:
    """Keep compiled baseline hints first; rank any suggestion hints by count."""
    manual: list[str] = []
    suggestions: dict[str, dict] = {}
    order = 0
    for hint in base_hints:
        parsed = _parse_suggestion_hint(hint)
        if parsed is None:
            manual.append(hint)
            continue
        label, count = parsed
        identity = _normalized_phrase(label)
        if not identity:
            manual.append(hint)
            continue
        previous = suggestions.get(identity)
        entry = {
            "label": label,
            "identity": identity,
            "count": int(count),
            "hint_text": hint,
            "order": previous["order"] if previous is not None else order,
        }
        entry = _refresh_existing_suggestion_entry(entry, profile)
        if previous is None:
            order += 1
        if previous is None or entry["count"] >= previous["count"]:
            suggestions[identity] = entry
    ordered_suggestions = sorted(
        suggestions.values(),
        key=lambda item: (-int(item["count"]), int(item["order"]), item["identity"]),
    )
    raw = [
        *compiled,
        *manual,
        *[entry["hint_text"] for entry in ordered_suggestions],
    ]
    return _validated_terms(raw, "feedback_hints")[:limit]


def _preferences_from_mapping(value) -> dict:
    if not isinstance(value, Mapping):
        raise FeedbackCalibrationError("invalid_client_preferences")
    return _normalize_client_preferences(
        work_mode=value.get("work_mode", "any"),
        contract_entity=value.get("contract_entity", "any"),
        excluded_subtypes=value.get("excluded_subtypes", ()),
        min_budget_note=value.get("min_budget_note", ""),
        extra_exclusions=value.get("extra_exclusions", ()),
    )


def apply_feedback_calibration(
    store,
    pack_name: str,
    *,
    actor: str,
    confirm: bool = False,
    feedback_exclude: Sequence[str] = (),
    feedback_hints: Sequence[str] = (),
    profile: dict | None = None,
    merge_existing: bool = True,
    selected_suggestions: Sequence[str] | None = None,
    client_preferences: Mapping | None = None,
) -> dict:
    """Preview or atomically apply one human-confirmed pack override."""
    if actor != "human":
        raise FeedbackCalibrationDenied("human_actor_required")
    if not isinstance(confirm, bool):
        raise FeedbackCalibrationDenied("confirm_must_be_bool")
    name = _validated_pack_name(pack_name)
    context = store.context
    if profile is not None:
        if not isinstance(profile, Mapping):
            raise FeedbackCalibrationError("profile_scope_mismatch")
        if (
            profile.get("pack_name") != name
            or profile.get("workspace") != context.workspace
            or profile.get("client") != context.client
        ):
            raise FeedbackCalibrationError("profile_scope_mismatch")
    selected_entries = None
    if selected_suggestions is not None:
        selected_entries = _resolve_selected_suggestion_entries(
            profile, selected_suggestions
        )
        if selected_entries:
            _validated_terms(
                [entry["hint_text"] for entry in selected_entries], "feedback_hints"
            )
    exclude_source = feedback_exclude
    hints_source = feedback_hints
    if selected_suggestions is None and not exclude_source and isinstance(profile, Mapping):
        exclude_source = profile.get("candidate_exclude", ())
    if selected_suggestions is None and not hints_source and isinstance(profile, Mapping):
        hints_source = profile.get("screening_hints", ())
    terms_exclude = _validated_terms(exclude_source, "feedback_exclude")
    incoming_hints = _validated_terms(hints_source, "feedback_hints")
    preferences = None
    if client_preferences is not None:
        preferences = _preferences_from_mapping(client_preferences)
    existing_hints: list[str] = []
    if merge_existing:
        existing = load_feedback_override(context, name)
        terms_exclude = _validated_terms(
            [*existing["feedback_exclude"], *terms_exclude], "feedback_exclude"
        )
        existing_hints = list(existing["feedback_hints"])
        if preferences is None and _client_preferences_active(
            existing["client_preferences"]
        ):
            preferences = existing["client_preferences"]
    compiled_hints: list[str] = []
    if preferences is not None:
        existing_hints = [
            hint
            for hint in existing_hints
            if not _is_compiled_onboarding_hint(hint)
        ]
        compiled_hints = _compile_client_preference_hints(preferences)
    applied_suggestions = None
    unapplied_suggestions = None
    if selected_entries is not None:
        terms_hints, applied_suggestions, unapplied_suggestions = (
            _merge_hints_with_selected(
                compiled_hints,
                existing_hints,
                incoming_hints,
                selected_entries,
                profile=profile,
            )
        )
    else:
        terms_hints = _validated_terms(
            [*compiled_hints, *existing_hints, *incoming_hints], "feedback_hints"
        )[:8]
    if confirm is not True:
        result = {
            "applied": False,
            "preview": True,
            "pack_name": name,
            "workspace": context.workspace,
            "feedback_exclude": terms_exclude,
            "feedback_hints": terms_hints,
        }
        if preferences is not None:
            result["client_preferences"] = preferences
        if selected_entries is not None:
            result["applied_suggestions"] = list(applied_suggestions)
            result["unapplied_suggestions"] = list(unapplied_suggestions)
            result["hint_limit"] = 8
        return result
    target, confirmed_at = _write_override(
        context,
        name,
        feedback_exclude=terms_exclude,
        feedback_hints=terms_hints,
        client_preferences=preferences,
    )
    result = {
        "applied": True,
        "pack_name": name,
        "workspace": context.workspace,
        "path": str(target),
        "feedback_exclude": terms_exclude,
        "feedback_hints": terms_hints,
        "confirmed_by": "human",
        "confirmed_at": confirmed_at,
    }
    if preferences is not None:
        result["client_preferences"] = preferences
    if selected_entries is not None:
        result["applied_suggestions"] = list(applied_suggestions)
        result["unapplied_suggestions"] = list(unapplied_suggestions)
        result["hint_limit"] = 8
    return result


def apply_onboarding_preferences(
    store,
    pack_name: str,
    *,
    actor: str = "human",
    confirm: bool = False,
    work_mode="any",
    contract_entity="any",
    excluded_subtypes=(),
    min_budget_note="",
    extra_exclusions=(),
    clear: bool = False,
    merge_existing: bool = True,
    profile: dict | None = None,
) -> dict:
    """Preview or atomically apply the 5-item onboarding client bottom line."""
    if actor != "human":
        raise FeedbackCalibrationDenied("human_actor_required")
    if not isinstance(confirm, bool):
        raise FeedbackCalibrationDenied("confirm_must_be_bool")
    name = _validated_pack_name(pack_name)
    context = store.context
    if clear:
        work_mode = "any"
        contract_entity = "any"
        excluded_subtypes = ()
        min_budget_note = ""
        extra_exclusions = ()
    built = build_onboarding_preferences(
        work_mode=work_mode,
        contract_entity=contract_entity,
        excluded_subtypes=excluded_subtypes,
        min_budget_note=min_budget_note,
        extra_exclusions=extra_exclusions,
    )
    preferences = built["client_preferences"]
    compiled = list(built["feedback_hints"])
    if merge_existing:
        existing = load_feedback_override(context, name)
        base_exclude = list(existing["feedback_exclude"])
        base_hints = [
            hint
            for hint in existing["feedback_hints"]
            if not _is_compiled_onboarding_hint(hint)
        ]
    else:
        base_exclude = []
        base_hints = []
    terms_hints = _compose_onboarding_hints(compiled, base_hints, profile=profile)
    terms_exclude = _validated_terms(base_exclude, "feedback_exclude")
    target = context.require_owned(_override_path(context, name))
    if confirm is not True:
        return {
            "applied": False,
            "preview": True,
            "pack_name": name,
            "workspace": context.workspace,
            "client_preferences": preferences,
            "feedback_exclude": terms_exclude,
            "feedback_hints": terms_hints,
            "active": built["active"],
        }
    if not built["active"] and not terms_exclude and not terms_hints:
        if target.exists():
            _prepare_override_dir(context)
            if target.exists() and not target.is_file():
                raise FeedbackCalibrationError("feedback_override_target_invalid")
            try:
                target.unlink()
            except OSError:
                raise FeedbackCalibrationError("feedback_override_write_failed") from None
            return {
                "applied": True,
                "cleared": True,
                "pack_name": name,
                "workspace": context.workspace,
                "path": str(target),
                "client_preferences": preferences,
                "feedback_exclude": [],
                "feedback_hints": [],
                "confirmed_by": "human",
                "confirmed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
        return {
            "applied": False,
            "no_op": True,
            "pack_name": name,
            "workspace": context.workspace,
            "path": str(target),
            "client_preferences": preferences,
            "feedback_exclude": terms_exclude,
            "feedback_hints": terms_hints,
        }
    target, confirmed_at = _write_override(
        context,
        name,
        feedback_exclude=terms_exclude,
        feedback_hints=terms_hints,
        client_preferences=preferences,
    )
    return {
        "applied": True,
        "pack_name": name,
        "workspace": context.workspace,
        "path": str(target),
        "client_preferences": preferences,
        "feedback_exclude": terms_exclude,
        "feedback_hints": terms_hints,
        "confirmed_by": "human",
        "confirmed_at": confirmed_at,
    }
