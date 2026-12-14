"""Immutable industry pack definition and its deterministic rules fingerprint.

A pack is data plus an optional hard-rule hook. The data fields describe the
buyer profile, the demand and intent tokens, the exclusion tokens and signals,
the city/local-life constraints and the time rules. The hard-rule hook is a
plain callable supplied by the pack author; it returns a :class:`RejectReason`
or ``None`` and is the single place a pack may encode detection that cannot be
expressed as substrings.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable


class PackError(RuntimeError):
    code = "pack_error"


class PackNotFound(PackError):
    code = "pack_not_found"


class InvalidPack(PackError):
    code = "invalid_pack"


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
        }
        payload = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @classmethod
    def from_dict(cls, payload: dict, *, hard_rule: Callable | None = None) -> "IndustryPack":
        """Build a pack from a JSON object; unknown keys are ignored, hard rules
        must be supplied by the caller (JSON never carries executable code)."""
        if not isinstance(payload, dict):
            raise InvalidPack("pack_must_be_an_object")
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
        )
