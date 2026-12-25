"""Task-level demand understanding: time window and specific service focus.

The pack describes a broad service domain. A concrete user goal may narrow
that domain ("AI 生图", "品牌 VI", ...) or state its own freshness window
("一个星期内"). These helpers keep that interpretation deterministic and
pack-driven so the planner, prefilter, judge prompt and worker share one
reading of the task.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from collections.abc import Mapping
from types import MappingProxyType

_WS_RE = re.compile(r"[\s　]+")
_CN_NUMBERS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
_NUM = r"(?:\d+|[零一二两三四五六七八九十]+)"
_UNIT_DAYS = {
    "小时": 1 / 24.0,
    "日": 1.0,
    "天": 1.0,
    "周": 7.0,
    "星期": 7.0,
    "礼拜": 7.0,
    "个月": 30.0,
    "月": 30.0,
}
def _cn_number(text: str) -> int | None:
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if text == "十":
        return 10
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_NUMBERS.get(left, 1) if left else 1
        ones = _CN_NUMBERS.get(right, 0) if right else 0
        return tens * 10 + ones
    value = 0
    for char in text:
        number = _CN_NUMBERS.get(char)
        if number is None:
            return None
        value = value * 10 + number
    return value


def _window_days(amount: int, unit: str) -> int | None:
    factor = _UNIT_DAYS.get(unit)
    if factor is None or amount <= 0:
        return None
    days = amount * factor
    if days < 1:
        return 1
    return int(days + 0.999999)


def time_window_from_goal(goal, *, default: int = 30) -> tuple[int, bool]:
    """Return ``(days, explicit)`` parsed from a task goal.

    Explicit phrases like ``一个星期内``/``7天内``/``最近两周``/``within 3 days``
    override the pack default. Multiple phrases use the narrowest window.
    """
    try:
        base = int(default)
    except (TypeError, ValueError):
        base = 30
    if base < 1:
        base = 30
    if not isinstance(goal, str) or not goal.strip():
        return base, False
    text = goal.strip()
    found: list[int] = []
    if re.search(r"半个月\s*(?:内|以内|之内)?", text):
        found.append(15)

    patterns = (
        rf"(?:最近|近|过去)\s*({_NUM})\s*(个?)(小时|天|日|周|星期|礼拜|个月|月)",
        rf"({_NUM})\s*(个?)(小时|天|日|周|星期|礼拜|个月|月)\s*(?:内|以内|之内)",
        rf"({_NUM})\s*(个?)(小时|天|日|周|星期|礼拜|个月|月)\s*(?:前)?(?:发帖|发布|更新|帖子)?\s*(?:内|以内)?",
    )
    # The broad last pattern only counts when a freshness cue is nearby.
    freshness_cues = ("内", "以内", "之内", "最近", "近", "过去", "发帖", "发布", "更新", "帖子")
    for pattern_index, pattern in enumerate(patterns):
        for match in re.finditer(pattern, text):
            amount = _cn_number(match.group(1))
            unit = match.group(3)
            # Bare “N月” is a calendar month (e.g. “12月发布”, “2026年12月内”,
            # “最近3月”), not a duration. Only “N个月” (with the measure word
            # “个”) may be treated as a 30-day duration window.
            if unit == "月" and not match.group(2):
                continue
            days = _window_days(amount or 0, unit)
            if days is None:
                continue
            if pattern_index == 2:
                start, end = match.span()
                context = text[max(0, start - 4) : min(len(text), end + 4)]
                if not any(cue in context for cue in freshness_cues):
                    continue
            found.append(days)

    english = re.compile(
        r"\b(?:within|last|past)\s+(\d+)\s*(hour|hours|day|days|week|weeks|month|months)\b",
        re.IGNORECASE,
    )
    for match in english.finditer(text):
        amount = int(match.group(1))
        unit = match.group(2).lower().rstrip("s")
        unit_cn = {
            "hour": "小时",
            "day": "天",
            "week": "周",
            "month": "个月",
        }.get(unit)
        if unit_cn is None:
            continue
        days = _window_days(amount, unit_cn)
        if days is not None:
            found.append(days)

    if not found:
        return base, False
    return max(1, min(365, min(found))), True


def normalize_for_match(text) -> str:
    if not isinstance(text, str):
        return ""
    return _WS_RE.sub("", text).casefold()


@dataclass(frozen=True)
class ServiceFocus:
    categories: tuple[str, ...] = ()
    matched_terms: tuple[str, ...] = ()
    category_terms: tuple[str, ...] = ()
    seeded_categories: tuple[str, ...] = ()
    seed_terms: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    focus_shapes: tuple = ()

    @property
    def seeded(self) -> bool:
        return bool(self.seeded_categories)

    @property
    def match_vocabulary(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*self.matched_terms, *self.category_terms, *self.seed_terms)))

    def matches_query(self, query) -> bool:
        folded = normalize_for_match(query)
        if not folded:
            return False
        for term in self.match_vocabulary:
            needle = normalize_for_match(term)
            if len(needle) >= 2 and needle in folded:
                return True
        return self._shape_match(folded)

    def _shape_match(self, folded: str) -> bool:
        aliases = [normalize_for_match(term) for term in self.category_terms]
        if any(term and term in folded for term in aliases):
            return True
        for rule in self.focus_shapes:
            all_of = _shape_terms(_rule_part(rule, "all_of"))
            any_of = _shape_terms(_rule_part(rule, "any_of"))
            if not all_of and not any_of:
                continue
            if all(term in folded for term in all_of) and (
                not any_of or any(term in folded for term in any_of)
            ):
                return True
        return False

    def text_matches(self, text) -> bool:
        folded = normalize_for_match(text)
        if not folded:
            return False
        for term in self.match_vocabulary:
            needle = normalize_for_match(term)
            if len(needle) >= 2 and needle in folded:
                return True
        return False


def service_focus(pack, goal) -> ServiceFocus:
    """Match a natural-language goal against the pack's service taxonomy."""
    taxonomy = getattr(pack, "service_taxonomy", None)
    if not isinstance(taxonomy, Mapping) or not isinstance(goal, str) or not goal.strip():
        return ServiceFocus()
    folded_goal = normalize_for_match(goal)
    if not folded_goal:
        return ServiceFocus()
    categories: list[str] = []
    matched_terms: list[str] = []
    category_terms: list[str] = []
    for raw_category, raw_aliases in taxonomy.items():
        if not isinstance(raw_category, str) or not raw_category.strip():
            continue
        category = raw_category.strip()
        if isinstance(raw_aliases, str):
            raw_aliases = (raw_aliases,)
        elif not isinstance(raw_aliases, (list, tuple, set, frozenset)):
            raw_aliases = ()
        aliases = [category]
        for alias in raw_aliases:
            if isinstance(alias, str) and alias.strip():
                aliases.append(alias.strip())
        hits = []
        seen_hits: set[str] = set()
        for alias in aliases:
            needle = normalize_for_match(alias)
            if len(needle) >= 2 and needle in folded_goal and needle not in seen_hits:
                seen_hits.add(needle)
                hits.append(alias)
        if not hits:
            continue
        categories.append(category)
        hits.sort(key=lambda item: (-len(normalize_for_match(item)), item))
        for alias in hits:
            if alias not in matched_terms:
                matched_terms.append(alias)
        seen_terms: set[str] = set()
        for alias in aliases:
            needle = normalize_for_match(alias)
            if needle and needle not in seen_terms:
                seen_terms.add(needle)
                category_terms.append(alias)

    seeded_categories: list[str] = []
    seed_terms: list[str] = []
    seed_mapping = getattr(pack, "service_search_seeds", None)
    if isinstance(seed_mapping, Mapping):
        for category in categories:
            raw_seeds = seed_mapping.get(category)
            if isinstance(raw_seeds, str):
                raw_seeds = (raw_seeds,)
            elif not isinstance(raw_seeds, (list, tuple)):
                continue
            seeds = [
                item.strip()
                for item in raw_seeds
                if isinstance(item, str) and item.strip()
            ]
            if not seeds:
                continue
            seeded_categories.append(category)
            for seed in seeds:
                if seed not in seed_terms:
                    seed_terms.append(seed)
    note_mapping = getattr(pack, "service_focus_notes", None)
    notes: list[str] = []
    if isinstance(note_mapping, Mapping):
        for category in categories:
            note = note_mapping.get(category)
            if isinstance(note, str) and note.strip() and note.strip() not in notes:
                notes.append(note.strip())
    shape_mapping = getattr(pack, "service_focus_shapes", None)
    focus_shapes: list = []
    if isinstance(shape_mapping, Mapping):
        for category in categories:
            raw_rules = shape_mapping.get(category)
            if not isinstance(raw_rules, (list, tuple)):
                continue
            for raw_rule in raw_rules:
                rule = _normalize_shape_rule(raw_rule)
                if rule is None:
                    continue
                if rule not in focus_shapes:
                    focus_shapes.append(rule)
    return ServiceFocus(
        categories=tuple(categories),
        matched_terms=tuple(matched_terms),
        category_terms=tuple(category_terms),
        seeded_categories=tuple(seeded_categories),
        seed_terms=tuple(seed_terms),
        notes=tuple(notes),
        focus_shapes=tuple(focus_shapes),
    )


def _rule_part(rule, name: str):
    if isinstance(rule, Mapping):
        return rule.get(name)
    return getattr(rule, name, None)


def _shape_terms(value) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        needle = normalize_for_match(item)
        if needle and needle not in out:
            out.append(needle)
    return tuple(out)


def _normalize_shape_rule(rule):
    if not isinstance(rule, Mapping):
        all_of = _shape_terms(getattr(rule, "all_of", None))
        any_of = _shape_terms(getattr(rule, "any_of", None))
    else:
        all_of = _shape_terms(rule.get("all_of"))
        any_of = _shape_terms(rule.get("any_of"))
    if not all_of and not any_of:
        return None
    return MappingProxyType({"all_of": all_of, "any_of": any_of})
