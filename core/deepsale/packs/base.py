"""Immutable industry pack definition and its deterministic rules fingerprint.

A pack is data plus an optional hard-rule hook. The data fields describe the
buyer profile, the demand and intent tokens, the exclusion tokens and signals,
the city/local-life constraints and the time rules. The hard-rule hook is a
plain callable supplied by the pack author; it returns a :class:`RejectReason`
or ``None`` and is the single place a pack may encode detection that cannot be
expressed as substrings.

Phase 1.1 extends the pack with purely declarative fields: structured hard
rules with negation protection, soft preferences that never reject, buyer
profile and service taxonomy, supply/middleman cues, boundary examples and
feedback overrides. Every field participates in :meth:`rules_fingerprint`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Callable


class PackError(RuntimeError):
    code = "pack_error"


class PackNotFound(PackError):
    code = "pack_not_found"


class InvalidPack(PackError):
    code = "invalid_pack"


_STAGES = frozenset({"prefilter", "judge", "both"})
_TARGETS = frozenset(
    {"text", "title", "body", "cover", "author", "author_comments", "all"}
)
_SIDES = frozenset({"client", "agency", "headhunter", "unknown"})


def _tokens(value, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise InvalidPack("%s must be a list" % name)
    out = []
    for item in value:
        if not isinstance(item, str) or not item or not item.strip():
            raise InvalidPack("%s must contain non-empty strings" % name)
        out.append(item.strip())
    return tuple(out)


def _optional_int(value, name: str, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidPack("%s must be a non-negative integer" % name)
    return value


def _optional_text(value, name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidPack("%s must be a string" % name)
    return value


def _regex_tokens(value, name: str) -> tuple[str, ...]:
    out = _tokens(value, name)
    for pattern in out:
        try:
            re.compile(pattern)
        except re.error:
            raise InvalidPack("%s contains an invalid regex: %s" % (name, pattern)) from None
    return out


def _cue_mapping(value, name: str) -> Mapping[str, tuple[str, ...]]:
    if value is None:
        return MappingProxyType({})
    if not isinstance(value, Mapping):
        raise InvalidPack("%s must be an object" % name)
    normalized: dict[str, tuple[str, ...]] = {}
    for key, items in value.items():
        if not isinstance(key, str) or not key.strip():
            raise InvalidPack("%s keys must be non-empty strings" % name)
        normalized[key.strip()] = _tokens(items, "%s.%s" % (name, key))
    return MappingProxyType(normalized)



def _text_mapping(value, name: str) -> Mapping[str, str]:
    if value is None:
        return MappingProxyType({})
    if not isinstance(value, Mapping):
        raise InvalidPack("%s must be an object" % name)
    normalized: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip():
            raise InvalidPack("%s keys must be non-empty strings" % name)
        if not isinstance(item, str) or not item.strip():
            raise InvalidPack("%s.%s must be a non-empty string" % (name, key))
        normalized[key.strip()] = item.strip()
    return MappingProxyType(normalized)


def _optional_copy_text(value, name: str) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        return json.dumps(
            {str(key): item for key, item in value.items()},
            ensure_ascii=False,
            sort_keys=True,
        )
    if isinstance(value, (list, tuple)):
        return json.dumps(list(value), ensure_ascii=False, sort_keys=True)
    raise InvalidPack("%s must be a string, list or object" % name)


def _optional_copy_rules(value, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        text = value.strip()
        return (text,) if text else ()
    if isinstance(value, Mapping):
        return tuple(
            json.dumps(
                {str(key): item},
                ensure_ascii=False,
                sort_keys=True,
            )
            for key, item in value.items()
        )
    out: list[str] = []
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str):
                if item.strip():
                    out.append(item.strip())
            elif isinstance(item, Mapping):
                out.append(json.dumps(dict(item), ensure_ascii=False, sort_keys=True))
            else:
                raise InvalidPack("%s must contain strings or objects" % name)
        return tuple(out)
    raise InvalidPack("%s must be a string, list or object" % name)


def _boundary_examples(value) -> tuple[Mapping[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise InvalidPack("boundary_examples must be a list")
    out = []
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise InvalidPack("boundary_examples[%d] must be an object" % index)
        text = item.get("text")
        expected = item.get("expected")
        why = item.get("why", "")
        if not isinstance(text, str) or not text.strip():
            raise InvalidPack("boundary_examples[%d].text must be a non-empty string" % index)
        if not isinstance(expected, str) or not expected.strip():
            raise InvalidPack("boundary_examples[%d].expected must be a non-empty string" % index)
        if not isinstance(why, str):
            raise InvalidPack("boundary_examples[%d].why must be a string" % index)
        out.append(
            MappingProxyType(
                {"text": text.strip(), "expected": expected.strip(), "why": why.strip()}
            )
        )
    return tuple(out)


def _focus_shape_tokens(value, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise InvalidPack("%s must be a list or tuple of strings" % name)
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise InvalidPack("%s must contain strings" % name)
        token = item.strip()
        if token and token not in out:
            out.append(token)
    return tuple(out)


def _focus_shapes(value) -> Mapping[str, tuple[Mapping[str, tuple[str, ...]], ...]]:
    if value is None:
        return MappingProxyType({})
    if not isinstance(value, Mapping):
        raise InvalidPack("service_focus_shapes must be an object")
    normalized: dict[str, tuple[Mapping[str, tuple[str, ...]], ...]] = {}
    for raw_key, raw_rules in value.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise InvalidPack("service_focus_shapes keys must be non-empty strings")
        key = raw_key.strip()
        if not isinstance(raw_rules, (list, tuple)):
            raise InvalidPack("service_focus_shapes.%s must be a list" % key)
        rules = []
        for index, raw_rule in enumerate(raw_rules):
            label = "service_focus_shapes.%s[%d]" % (key, index)
            if not isinstance(raw_rule, Mapping):
                raise InvalidPack("%s must be an object" % label)
            unknown = [item for item in raw_rule if item not in ("all_of", "any_of")]
            if unknown:
                raise InvalidPack("%s only allows all_of and any_of" % label)
            all_of = _focus_shape_tokens(raw_rule.get("all_of"), label + ".all_of")
            any_of = _focus_shape_tokens(raw_rule.get("any_of"), label + ".any_of")
            if not all_of and not any_of:
                raise InvalidPack("%s must declare all_of or any_of" % label)
            rules.append(
                MappingProxyType({"all_of": all_of, "any_of": any_of})
            )
        normalized[key] = tuple(rules)
    return MappingProxyType(normalized)


def focus_shapes_document(shapes) -> dict:
    return {
        key: [
            {"all_of": list(rule["all_of"]), "any_of": list(rule["any_of"])}
            for rule in rules
        ]
        for key, rules in shapes.items()
    }


@dataclass(frozen=True)
class DeclarativeRule:
    """One declarative hard gate evaluated by the prefilter and/or judge.

    ``unless_any`` provides two-tier negation protection: phrases that wrap a
    ``match_any`` term are masked out of the target text before matching, while
    other phrases (and ``unless_regex`` matches) guard the whole target.
    """

    id: str
    stage: str = "both"
    target: str = "text"
    match_any: tuple[str, ...] = ()
    match_all: tuple[str, ...] = ()
    match_regex: tuple[str, ...] = ()
    unless_any: tuple[str, ...] = ()
    unless_regex: tuple[str, ...] = ()
    strip_hashtags: bool = True
    reject_code: str = "hard_rule_excluded"
    reject_text: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise InvalidPack("rule id must be a non-empty string")
        if self.stage not in _STAGES:
            raise InvalidPack("rule stage must be one of %s" % sorted(_STAGES))
        if self.target not in _TARGETS:
            raise InvalidPack("rule target must be one of %s" % sorted(_TARGETS))
        object.__setattr__(self, "id", self.id.strip())
        object.__setattr__(self, "match_any", _tokens(self.match_any, "match_any"))
        object.__setattr__(self, "match_all", _tokens(self.match_all, "match_all"))
        object.__setattr__(self, "match_regex", _regex_tokens(self.match_regex, "match_regex"))
        object.__setattr__(self, "unless_any", _tokens(self.unless_any, "unless_any"))
        object.__setattr__(self, "unless_regex", _regex_tokens(self.unless_regex, "unless_regex"))
        if not isinstance(self.strip_hashtags, bool):
            raise InvalidPack("strip_hashtags must be a boolean")
        if not isinstance(self.reject_code, str) or not self.reject_code.strip():
            raise InvalidPack("reject_code must be a non-empty string")
        object.__setattr__(self, "reject_code", self.reject_code.strip())
        if not isinstance(self.reject_text, str):
            raise InvalidPack("reject_text must be a string")
        if not (self.match_any or self.match_all or self.match_regex):
            raise InvalidPack("rule must declare match_any, match_all or match_regex")

    @classmethod
    def from_dict(cls, payload) -> "DeclarativeRule":
        if isinstance(payload, DeclarativeRule):
            return payload
        if not isinstance(payload, Mapping):
            raise InvalidPack("hard_rules entries must be objects")
        return cls(
            id=payload.get("id"),
            stage=payload.get("stage") or "both",
            target=payload.get("target") or "text",
            match_any=payload.get("match_any"),
            match_all=payload.get("match_all"),
            match_regex=payload.get("match_regex"),
            unless_any=payload.get("unless_any"),
            unless_regex=payload.get("unless_regex"),
            strip_hashtags=payload.get("strip_hashtags", True),
            reject_code=payload.get("reject_code") or "hard_rule_excluded",
            reject_text=payload.get("reject_text") or "",
        )

    def document(self) -> dict:
        return {
            "id": self.id,
            "stage": self.stage,
            "target": self.target,
            "match_any": list(self.match_any),
            "match_all": list(self.match_all),
            "match_regex": list(self.match_regex),
            "unless_any": list(self.unless_any),
            "unless_regex": list(self.unless_regex),
            "strip_hashtags": self.strip_hashtags,
            "reject_code": self.reject_code,
            "reject_text": self.reject_text,
        }


@dataclass(frozen=True)
class SoftPreference:
    """One ranking preference; an unmatched preference NEVER rejects."""

    id: str
    description: str = ""
    boost_any: tuple[str, ...] = ()
    missing_field: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise InvalidPack("soft preference id must be a non-empty string")
        object.__setattr__(self, "id", self.id.strip())
        if not isinstance(self.description, str):
            raise InvalidPack("soft preference description must be a string")
        object.__setattr__(self, "boost_any", _tokens(self.boost_any, "boost_any"))
        if self.missing_field is not None:
            if not isinstance(self.missing_field, str) or not self.missing_field.strip():
                raise InvalidPack("missing_field must be a non-empty string when present")
            object.__setattr__(self, "missing_field", self.missing_field.strip())

    @classmethod
    def from_dict(cls, payload) -> "SoftPreference":
        if isinstance(payload, SoftPreference):
            return payload
        if not isinstance(payload, Mapping):
            raise InvalidPack("soft_preferences entries must be objects")
        missing = payload.get("missing_field")
        if isinstance(missing, str):
            missing = missing.strip() or None
        return cls(
            id=payload.get("id"),
            description=payload.get("description") or "",
            boost_any=payload.get("boost_any"),
            missing_field=missing,
        )

    def document(self) -> dict:
        return {
            "id": self.id,
            "description": self.description,
            "boost_any": list(self.boost_any),
            "missing_field": self.missing_field,
        }


def _hard_rules(value) -> tuple[DeclarativeRule, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise InvalidPack("hard_rules must be a list")
    rules = []
    for item in value:
        if isinstance(item, DeclarativeRule):
            rules.append(item)
        elif isinstance(item, Mapping):
            rules.append(DeclarativeRule.from_dict(item))
        else:
            raise InvalidPack("hard_rules entries must be objects")
    return tuple(rules)


def _soft_preferences(value) -> tuple[SoftPreference, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise InvalidPack("soft_preferences must be a list")
    prefs = []
    for item in value:
        if isinstance(item, SoftPreference):
            prefs.append(item)
        elif isinstance(item, Mapping):
            prefs.append(SoftPreference.from_dict(item))
        else:
            raise InvalidPack("soft_preferences entries must be objects")
    return tuple(prefs)


@dataclass(frozen=True)
class IndustryPack:
    """One immutable ``name@version`` rule set.

    ``exclude_codes`` maps an exclusion token (or a hard-rule signal name) to the
    queryable reject code the prefilter must emit when that rule fires. It is
    exposed read-only: an in-place edit would silently drift the rules
    fingerprint away from the data a cache entry was keyed on. Every field
    participates in :meth:`rules_fingerprint`, so a changed rule or a changed
    version invalidates any cache keyed on that fingerprint.
    """

    name: str
    version: str
    direct_demand: tuple[str, ...] = ()
    indirect_intent: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    exclude_signals: tuple[str, ...] = ()
    exclude_codes: dict = field(default_factory=dict)
    city_terms: tuple[str, ...] = ()
    time_window_days: int = 30
    timezone: str = "+08:00"
    urgency_hours: int = 96
    hard_rule: Callable | None = field(default=None, compare=False, repr=False)
    display_name: str = ""
    buyer_profile: str = ""
    service_taxonomy: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    supply_and_middleman_cues: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    buyer_ask_cues: tuple[str, ...] = ()
    hard_rules: tuple[DeclarativeRule, ...] = ()
    soft_preferences: tuple[SoftPreference, ...] = ()
    excluded_sides: tuple[str, ...] = ("agency", "headhunter")
    required_fields: tuple[str, ...] = ()
    boundary_examples: tuple[Mapping[str, str], ...] = ()
    feedback_exclude: tuple[str, ...] = ()
    feedback_hints: tuple[str, ...] = ()
    search_seeds: tuple[str, ...] = ()
    service_search_seeds: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    service_focus_notes: Mapping[str, str] = field(default_factory=dict)
    service_focus_shapes: Mapping[str, tuple[Mapping[str, tuple[str, ...]], ...]] = field(
        default_factory=dict
    )
    copy_persona: str = ""
    outreach_rules: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidPack("name must be a non-empty string")
        if not isinstance(self.version, str) or not self.version.strip():
            raise InvalidPack("version must be a non-empty string")
        if "|" in self.name or "|" in self.version:
            raise InvalidPack("name and version must not contain '|'")
        object.__setattr__(self, "direct_demand", _tokens(self.direct_demand, "direct_demand"))
        object.__setattr__(self, "indirect_intent", _tokens(self.indirect_intent, "indirect_intent"))
        object.__setattr__(self, "exclude", _tokens(self.exclude, "exclude"))
        object.__setattr__(self, "exclude_signals", _tokens(self.exclude_signals, "exclude_signals"))
        object.__setattr__(self, "city_terms", _tokens(self.city_terms, "city_terms"))
        if not isinstance(self.exclude_codes, Mapping):
            raise InvalidPack("exclude_codes must be an object")
        object.__setattr__(self, "exclude_codes", MappingProxyType(dict(self.exclude_codes)))
        if not isinstance(self.timezone, str) or not self.timezone.strip():
            raise InvalidPack("timezone must be a non-empty string")
        object.__setattr__(self, "time_window_days", _optional_int(self.time_window_days, "time_window_days", 30))
        object.__setattr__(self, "urgency_hours", _optional_int(self.urgency_hours, "urgency_hours", 96))
        object.__setattr__(self, "display_name", _optional_text(self.display_name, "display_name"))
        object.__setattr__(self, "buyer_profile", _optional_text(self.buyer_profile, "buyer_profile"))
        object.__setattr__(
            self,
            "service_taxonomy",
            _cue_mapping(self.service_taxonomy, "service_taxonomy"),
        )
        object.__setattr__(
            self,
            "supply_and_middleman_cues",
            _cue_mapping(self.supply_and_middleman_cues, "supply_and_middleman_cues"),
        )
        object.__setattr__(self, "buyer_ask_cues", _tokens(self.buyer_ask_cues, "buyer_ask_cues"))
        object.__setattr__(self, "hard_rules", _hard_rules(self.hard_rules))
        object.__setattr__(self, "soft_preferences", _soft_preferences(self.soft_preferences))
        sides = _tokens(self.excluded_sides, "excluded_sides")
        unknown_sides = [side for side in sides if side not in _SIDES]
        if unknown_sides:
            raise InvalidPack("excluded_sides must contain only %s" % sorted(_SIDES))
        object.__setattr__(self, "excluded_sides", sides)
        object.__setattr__(self, "required_fields", _tokens(self.required_fields, "required_fields"))
        object.__setattr__(
            self, "boundary_examples", _boundary_examples(self.boundary_examples)
        )
        object.__setattr__(
            self, "feedback_exclude", _tokens(self.feedback_exclude, "feedback_exclude")
        )
        object.__setattr__(
            self, "feedback_hints", _tokens(self.feedback_hints, "feedback_hints")
        )
        object.__setattr__(self, "search_seeds", _tokens(self.search_seeds, "search_seeds"))
        object.__setattr__(
            self,
            "service_search_seeds",
            _cue_mapping(self.service_search_seeds, "service_search_seeds"),
        )
        object.__setattr__(
            self,
            "service_focus_notes",
            _text_mapping(self.service_focus_notes, "service_focus_notes"),
        )
        object.__setattr__(
            self,
            "service_focus_shapes",
            _focus_shapes(self.service_focus_shapes),
        )
        object.__setattr__(
            self,
            "copy_persona",
            _optional_copy_text(self.copy_persona, "copy_persona"),
        )
        object.__setattr__(
            self,
            "outreach_rules",
            _optional_copy_rules(self.outreach_rules, "outreach_rules"),
        )

    @property
    def rules_fingerprint(self) -> str:
        """Deterministic fingerprint over every rule-affecting field."""
        document = {
            "name": self.name,
            "version": self.version,
            "direct_demand": list(self.direct_demand),
            "indirect_intent": list(self.indirect_intent),
            "exclude": list(self.exclude),
            "exclude_signals": list(self.exclude_signals),
            "exclude_codes": dict(self.exclude_codes),
            "city_terms": list(self.city_terms),
            "time_window_days": self.time_window_days,
            "timezone": self.timezone,
            "urgency_hours": self.urgency_hours,
            "display_name": self.display_name,
            "buyer_profile": self.buyer_profile,
            "service_taxonomy": {
                key: list(value) for key, value in self.service_taxonomy.items()
            },
            "supply_and_middleman_cues": {
                key: list(value) for key, value in self.supply_and_middleman_cues.items()
            },
            "buyer_ask_cues": list(self.buyer_ask_cues),
            "hard_rules": [rule.document() for rule in self.hard_rules],
            "soft_preferences": [pref.document() for pref in self.soft_preferences],
            "excluded_sides": list(self.excluded_sides),
            "required_fields": list(self.required_fields),
            "boundary_examples": [
                {"text": example["text"], "expected": example["expected"], "why": example["why"]}
                for example in self.boundary_examples
            ],
            "feedback_exclude": list(self.feedback_exclude),
            "feedback_hints": list(self.feedback_hints),
            "search_seeds": list(self.search_seeds),
            "service_search_seeds": {
                key: list(value) for key, value in self.service_search_seeds.items()
            },
            "service_focus_notes": dict(self.service_focus_notes),
            "service_focus_shapes": focus_shapes_document(self.service_focus_shapes),
        }
        payload = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def with_feedback_overrides(
        self,
        *,
        feedback_exclude=(),
        feedback_hints=(),
    ) -> "IndustryPack":
        """Return a new immutable pack with deduplicated feedback overrides merged."""
        extra_exclude = _tokens(feedback_exclude, "feedback_exclude")
        extra_hints = _tokens(feedback_hints, "feedback_hints")
        merged_exclude = tuple(dict.fromkeys((*self.feedback_exclude, *extra_exclude)))
        merged_hints = tuple(dict.fromkeys((*self.feedback_hints, *extra_hints)))
        return replace(
            self,
            feedback_exclude=merged_exclude,
            feedback_hints=merged_hints,
        )

    @classmethod
    def from_dict(cls, payload: dict, *, hard_rule: Callable | None = None) -> "IndustryPack":
        """Build a pack from a JSON object; unknown keys are ignored, hard rules
        must be supplied by the caller (JSON never carries executable code)."""
        if not isinstance(payload, dict):
            raise InvalidPack("pack_must_be_an_object")
        excluded_sides = payload.get("excluded_sides")
        if excluded_sides is None:
            excluded_sides = ("agency", "headhunter")
        return cls(
            name=payload.get("name"),
            version=payload.get("version"),
            direct_demand=payload.get("direct_demand"),
            indirect_intent=payload.get("indirect_intent"),
            exclude=payload.get("exclude"),
            exclude_signals=payload.get("exclude_signals"),
            exclude_codes=payload.get("exclude_codes") or {},
            city_terms=payload.get("city_terms"),
            time_window_days=payload.get("time_window_days"),
            timezone=payload.get("timezone") or "+08:00",
            urgency_hours=payload.get("urgency_hours"),
            hard_rule=hard_rule,
            display_name=payload.get("display_name") or "",
            buyer_profile=payload.get("buyer_profile") or "",
            service_taxonomy=payload.get("service_taxonomy") or {},
            supply_and_middleman_cues=payload.get("supply_and_middleman_cues") or {},
            buyer_ask_cues=payload.get("buyer_ask_cues"),
            hard_rules=payload.get("hard_rules"),
            soft_preferences=payload.get("soft_preferences"),
            excluded_sides=excluded_sides,
            required_fields=payload.get("required_fields"),
            boundary_examples=payload.get("boundary_examples"),
            feedback_exclude=payload.get("feedback_exclude"),
            feedback_hints=payload.get("feedback_hints"),
            search_seeds=payload.get("search_seeds"),
            service_search_seeds=payload.get("service_search_seeds"),
            service_focus_notes=payload.get("service_focus_notes"),
            service_focus_shapes=payload.get("service_focus_shapes"),
            copy_persona=payload.get("copy_persona"),
            outreach_rules=payload.get("outreach_rules"),
        )
