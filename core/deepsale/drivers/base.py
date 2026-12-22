"""Read-only synthetic drivers: raw items in, no network and no writes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Protocol

from ..errors import UntrustedField
from ..models import validate_identifier

# Fields that would let input data pretend to be a human decision, a paid-source
# opt-in or a write action. They must never enter through a raw feed record.
FORBIDDEN_FIELDS = frozenset(
    {"approved", "decision", "reviewed", "human_approved", "delivered", "deliver", "write"}
)


def _identifier(value, field_name: str) -> str:
    try:
        return validate_identifier(value, field_name)
    except ValueError as failure:
        raise UntrustedField(str(failure)) from None


def _text(value, field_name: str) -> str:
    if not isinstance(value, str):
        raise UntrustedField("%s must be a string" % field_name)
    return value


@dataclass(frozen=True)
class SourceItem:
    """One raw observation exactly as a read-only driver returned it."""

    observation_id: str
    driver_id: str
    platform: str
    object_type: str
    stable_source_id: str
    parent_stable_source_id: str | None
    canonical_url: str
    author_handle: str
    author_display: str
    published_at: str | None
    structured_city: str | None
    text: str
    extended: dict = field(default_factory=dict)
    collected_at: str = ""
    source_url: str = ""

    @classmethod
    def from_record(cls, driver_id: str, record: dict) -> "SourceItem":
        if not isinstance(record, dict):
            raise UntrustedField("record_not_an_object")
        fetch = record.get("fetch")
        if not isinstance(fetch, dict):
            raise UntrustedField("fetch_missing")
        forbidden = FORBIDDEN_FIELDS & set(fetch)
        if forbidden:
            raise UntrustedField("forbidden_feed_field: %s" % ",".join(sorted(forbidden)))
        observation_id = _identifier(record.get("observation_id"), "observation_id")
        platform = _identifier(fetch.get("platform"), "platform")
        object_type = _identifier(fetch.get("object_type"), "object_type")
        stable_source_id = _identifier(fetch.get("stable_source_id"), "stable_source_id")
        parent = fetch.get("parent_stable_source_id")
        if parent is not None:
            parent = _identifier(parent, "parent_stable_source_id")
        author_handle = _identifier(fetch.get("author_handle"), "author_handle")
        canonical_url = _text(fetch.get("canonical_url"), "canonical_url")
        if not canonical_url.strip():
            raise UntrustedField("canonical_url must not be empty")
        collected_at = _identifier(record.get("collected_at"), "collected_at")
        display = fetch.get("author_display")
        display = author_handle if display in (None, "") else _text(display, "author_display")
        published_at = fetch.get("published_at")
        if published_at is not None:
            published_at = _text(published_at, "published_at")
        city = fetch.get("structured_city")
        if city is not None:
            city = _text(city, "structured_city")
        extended = fetch.get("extended") or {}
        if not isinstance(extended, dict):
            raise UntrustedField("extended must be an object")
        source_url = fetch.get("source_url")
        if source_url is None or source_url == "":
            source_url = ""
        else:
            source_url = _text(source_url, "source_url").strip()
            if len(source_url) > 4096:
                raise UntrustedField("source_url is too long")
            if any(ord(character) < 32 for character in source_url):
                raise UntrustedField("source_url must not contain control characters")
            folded = source_url.casefold()
            if not (
                folded.startswith("https://") or folded.startswith("http://")
            ):
                raise UntrustedField("source_url must be an http(s) URL")
        return cls(
            observation_id=observation_id,
            driver_id=_identifier(driver_id, "driver_id"),
            platform=platform,
            object_type=object_type,
            stable_source_id=stable_source_id,
            parent_stable_source_id=parent,
            canonical_url=canonical_url,
            author_handle=author_handle,
            author_display=display,
            published_at=published_at,
            structured_city=city,
            text=_text(fetch.get("text"), "text"),
            extended=dict(extended),
            collected_at=collected_at,
            source_url=source_url,
        )


class FetchDriver(Protocol):
    driver_id: str
    platform: str
    read_only: bool
    paid: bool

    def fetch(self) -> Iterable[SourceItem]: ...


class StaticDriver:
    """A read-only driver that replays records already in hand (offline runs)."""

    read_only = True
    paid = False
    synthetic = True

    def __init__(self, driver_id: str, platform: str, records: Iterable[dict]) -> None:
        self.driver_id = driver_id
        self.platform = platform
        self._records = list(records)

    def fetch(self):
        for record in self._records:
            yield SourceItem.from_record(self.driver_id, record)
