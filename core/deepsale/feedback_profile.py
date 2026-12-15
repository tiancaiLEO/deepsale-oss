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
import stat
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path

from .packs.base import InvalidPack
from .packs.registry import _validated

_EXPLICIT_EXCLUDE_RE = re.compile(r"(?i)(?:exclude|排除)\s*[:：]\s*([^\n;；]+)")
_EXPLICIT_SPLIT_RE = re.compile(r"[,，、;；|]+")
_UNCATEGORIZED = "uncategorized"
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
    "打不开",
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
    {"human_reject", "human_pass", "reject", "pass", "agent_only", "unspecified"}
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
    folded = " ".join(stripped.split()).casefold()
    if folded in _BARE_NOISE_REASONS:
        return True
    compact = "".join(folded.split())
    if compact in _BARE_NOISE_REASONS:
        return True
    if _NO_REASON_NOTE_RE.match(compact):
        return True
    return any(cue in folded for cue in _LIFECYCLE_CUES)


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


def _screening_reason_label(reason_code, reason_text, note) -> str:
    if (
        isinstance(reason_code, str)
        and reason_code.strip()
        and not _is_generic_reason_code(reason_code)
        and not _is_lifecycle_noise(reason_code)
    ):
        return reason_code.strip()
    for value in (reason_text, note):
        if isinstance(value, str) and value.strip() and not _is_lifecycle_noise(value):
            return value.strip()
    return _first_text(reason_code, reason_text, note) or "unspecified"


def build_feedback_profile(store, pack, *, min_exclude_count: int = 2) -> dict:
    """Aggregate one pack's feedback inside the current workspace store."""
    if isinstance(min_exclude_count, bool) or not isinstance(min_exclude_count, int):
        raise FeedbackCalibrationError("invalid_min_exclude_count")
    if min_exclude_count < 1:
        raise FeedbackCalibrationError("invalid_min_exclude_count")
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
    screening_reason_counts: dict[str, int] = {}
    candidate_tokens: dict[str, str] = {}
    phrase_counts: dict[str, list] = {}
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
        "c.text AS text, c.extended_json AS extended_json, "
        "b.snapshot_json AS snapshot_json "
        "FROM decisions d "
        "JOIN leads l ON l.lead_id = d.lead_id "
        "JOIN contents c ON c.content_id = d.content_id "
        "JOIN batches b ON b.batch_id = COALESCE(d.batch_id, l.first_batch_id) "
        "WHERE d.actor = 'human' AND l.client = ? AND b.client = ? "
        "ORDER BY d.lead_id, d.content_id",
        (client, client),
    ).fetchall()

    for row in decision_rows:
        if pack_name not in _row_pack_names(row["snapshot_json"]):
            continue
        decision = row["decision"]
        author_text = _author_text_from_row(row["text"], row["extended_json"])
        categories_hit = match_service_categories(author_text, taxonomy)
        if decision == "pass":
            counts["human_pass"] += 1
            for category in categories_hit:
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
                    score_category(category, -2)
                    stats_for(category)["rejected"] += 1
            reason = _first_text(reason_code, reason_text, note)
            if not reason:
                reason = "unspecified"
            reject_reason_histogram[reason] = reject_reason_histogram.get(reason, 0) + 1
            reason_fields = [
                value.strip()
                for value in (reason_text, note)
                if isinstance(value, str) and value.strip()
            ]
            if reason_fields:
                hint_eligible = not all(
                    _is_lifecycle_noise(value) for value in reason_fields
                )
            else:
                hint_eligible = bool(
                    isinstance(reason_code, str)
                    and reason_code.strip()
                    and not _is_generic_reason_code(reason_code)
                    and not _is_lifecycle_noise(reason_code)
                )
            if hint_eligible:
                label = _screening_reason_label(reason_code, reason_text, note)
                screening_reason_counts[label] = (
                    screening_reason_counts.get(label, 0) + 1
                )
            for field_value in (reason_text, note):
                for token in _explicit_exclude_tokens(field_value):
                    add_candidate(token)
            phrase_sources = [
                value
                for value in (reason_text, note)
                if isinstance(value, str) and value.strip()
            ]
            if (
                not phrase_sources
                and isinstance(reason_code, str)
                and reason_code.strip()
                and not _is_lifecycle_noise(reason_code)
                and not _is_generic_reason_code(reason_code)
            ):
                phrase_sources = [reason_code]
            row_phrases: list[tuple[str, str]] = []
            seen_row_phrases: set[str] = set()
            for field_value in phrase_sources:
                for line in field_value.splitlines():
                    stripped = line.strip()
                    if not stripped or _EXPLICIT_EXCLUDE_RE.search(stripped):
                        continue
                    if _is_lifecycle_noise(stripped):
                        continue
                    normalized = _normalized_phrase(stripped)
                    if not normalized or normalized in seen_row_phrases:
                        continue
                    seen_row_phrases.add(normalized)
                    row_phrases.append((normalized, stripped))
            for normalized, stripped in row_phrases:
                entry = phrase_counts.setdefault(normalized, [stripped, 0])
                entry[1] += 1

    for normalized, (original, count) in phrase_counts.items():
        if count >= min_exclude_count and _is_excludable_keyword(original):
            add_candidate(original)

    feedback_rows = connection.execute(
        "SELECT fe.state AS state, c.text AS text, "
        "c.extended_json AS extended_json, b.snapshot_json AS snapshot_json "
        "FROM feedback_events fe "
        "JOIN deliveries d ON d.delivery_id = fe.delivery_row_id "
        "JOIN leads l ON l.lead_id = d.lead_id "
        "JOIN contents c ON c.content_id = d.content_id "
        "JOIN batches b ON b.batch_id = COALESCE(fe.batch_id, d.batch_id, l.first_batch_id) "
        "WHERE fe.client_id = ? AND l.client = ? AND b.client = ? "
        "ORDER BY fe.event_id",
        (client, client, client),
    ).fetchall()

    for row in feedback_rows:
        if pack_name not in _row_pack_names(row["snapshot_json"]):
            continue
        state = row["state"]
        author_text = _author_text_from_row(row["text"], row["extended_json"])
        if state == "contacted":
            counts["feedback_a_contacted"] += 1
            for category in match_service_categories(author_text, taxonomy):
                stats_for(category)["contacted"] += 1
        elif state == "not_contacted":
            counts["feedback_b_not_contacted"] += 1
            for category in match_service_categories(author_text, taxonomy):
                stats_for(category)["not_contacted"] += 1
        elif state == "not_interested":
            counts["feedback_c_not_interested"] += 1
            for category in match_service_categories(author_text, taxonomy):
                score_category(category, -3)
                stats_for(category)["not_interested"] += 1
        elif state == "deal":
            counts["feedback_d_deal"] += 1
            for category in match_service_categories(author_text, taxonomy):
                score_category(category, 5)
                stats_for(category)["deal"] += 1
            if author_text:
                positive_texts.append(author_text)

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

    screening_hints: list[str] = []
    if screening_reason_counts:
        ordered_reasons = sorted(
            screening_reason_counts.items(),
            key=lambda item: (-item[1], item[0]),
        )
        for reason, count in ordered_reasons:
            screening_hints.append("人工驳回原因「%s」出现 %d 次" % (reason, count))
    if phrase_counts:
        ordered_phrases = sorted(
            phrase_counts.items(),
            key=lambda item: (-item[1][1], item[0]),
        )
        added = 0
        for _normalized, (original, count) in ordered_phrases:
            if added >= 12:
                break
            if _is_lifecycle_noise(original):
                continue
            screening_hints.append(
                "客户历史明确拒收偏好（需严格排查）：「%s」（出现 %d 次）"
                % (original, count)
            )
            added += 1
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
        "screening_hints": screening_hints,
        "reject_reason_histogram": reject_reason_histogram,
        "per_service": per_service,
        "min_exclude_count": min_exclude_count,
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
    empty = {
        "pack_name": name,
        "workspace": context.workspace,
        "feedback_exclude": [],
        "feedback_hints": [],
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
    result = {
        "pack_name": name,
        "workspace": context.workspace,
        "feedback_exclude": _validated_terms(exclude, "feedback_overrides_exclude"),
        "feedback_hints": _validated_terms(hints, "feedback_overrides_hints"),
    }
    if isinstance(payload.get("confirmed_by"), str):
        result["confirmed_by"] = payload["confirmed_by"]
    if isinstance(payload.get("confirmed_at"), str):
        result["confirmed_at"] = payload["confirmed_at"]
    return result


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
    exclude_source = feedback_exclude
    hints_source = feedback_hints
    if not exclude_source and isinstance(profile, Mapping):
        exclude_source = profile.get("candidate_exclude", ())
    if not hints_source and isinstance(profile, Mapping):
        hints_source = profile.get("screening_hints", ())
    terms_exclude = _validated_terms(exclude_source, "feedback_exclude")
    terms_hints = _validated_terms(hints_source, "feedback_hints")
    if confirm is not True:
        return {
            "applied": False,
            "preview": True,
            "pack_name": name,
            "workspace": context.workspace,
            "feedback_exclude": terms_exclude,
            "feedback_hints": terms_hints,
        }
    if merge_existing:
        existing = load_feedback_override(context, name)
        terms_exclude = _validated_terms(
            [*existing["feedback_exclude"], *terms_exclude], "feedback_exclude"
        )
        terms_hints = _validated_terms(
            [*existing["feedback_hints"], *terms_hints], "feedback_hints"
        )
    owned_dir = _prepare_override_dir(context)
    target = context.require_owned(_override_path(context, name))
    if target.exists() and not target.is_file():
        raise FeedbackCalibrationError("feedback_override_target_invalid")
    confirmed_at = datetime.now().astimezone().isoformat(timespec="seconds")
    payload = {
        "pack_name": name,
        "workspace": context.workspace,
        "feedback_exclude": terms_exclude,
        "feedback_hints": terms_hints,
        "confirmed_by": "human",
        "confirmed_at": confirmed_at,
    }
    temp_path = context.require_owned(
        owned_dir
        / (".fb.%x.%x.tmp" % (os.getpid(), time.time_ns() & 0xFFFFFFFF))
    )
    try:
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temp_path, target)
    except Exception:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        raise FeedbackCalibrationError("feedback_override_write_failed") from None
    return {
        "applied": True,
        "pack_name": name,
        "workspace": context.workspace,
        "path": str(target),
        "feedback_exclude": terms_exclude,
        "feedback_hints": terms_hints,
        "confirmed_by": "human",
        "confirmed_at": confirmed_at,
    }
