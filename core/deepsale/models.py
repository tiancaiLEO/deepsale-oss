"""Generic signal model shared by every platform adapter."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

_NULLISH = frozenset({"none", "null"})


def validate_identifier(value, field: str) -> str:
    """Identifiers are opaque strings: no coercion, no empties, no separators."""
    if not isinstance(value, str):
        raise ValueError("%s must be a string" % field)
    if not value or not value.strip():
        raise ValueError("%s must not be empty" % field)
    if value != value.strip():
        raise ValueError("%s must not have surrounding whitespace" % field)
    if "|" in value:
        raise ValueError("%s must not contain '|'" % field)
    if value.casefold() in _NULLISH:
        raise ValueError("%s must not be a null literal" % field)
    if any(ord(character) < 32 for character in value):
        raise ValueError("%s must not contain control characters" % field)
    return value


@dataclass(frozen=True)
class SourceLocator:
    """Stable identity of one source object, independent of its content."""

    platform: str
    object_type: str
    stable_source_id: str

    def __post_init__(self) -> None:
        validate_identifier(self.platform, "platform")
        validate_identifier(self.object_type, "object_type")
        validate_identifier(self.stable_source_id, "stable_source_id")

    @property
    def key(self) -> str:
        return "%s|%s|%s" % (self.platform, self.object_type, self.stable_source_id)

    @classmethod
    def parse(cls, key: str) -> "SourceLocator":
        parts = key.split("|")
        if len(parts) != 3:
            raise ValueError("object key must be platform|object_type|stable_source_id")
        return cls(*parts)


@dataclass(frozen=True)
class LeadSignal:
    """One observation of one source object, normalised by a platform adapter."""

    locator: SourceLocator
    canonical_url: str
    text: str
    author_id: str
    author_display: str
    published_at: str | None
    observed_at: str
    city: str | None
    parent_stable_source_id: str | None
    extended: dict
    driver_id: str
    observation_id: str
    # Deliverable/open URL. It may carry a source-scoped search token while
    # canonical_url stays query-free for identity and dedup. For a comment
    # this is the parent post's openable URL as context, never a fabricated
    # comment-level permalink; review surfaces resolve it as parent_source_url.
    source_url: str = ""

    def __post_init__(self) -> None:
        validate_identifier(self.observation_id, "observation_id")
        validate_identifier(self.driver_id, "driver_id")
        if not isinstance(self.extended, dict):
            raise TypeError("extended must be a dict")
        if not isinstance(self.source_url, str):
            raise TypeError("source_url must be a string")
        if any(ord(character) < 32 for character in self.source_url):
            raise ValueError("source_url must not contain control characters")

    @property
    def object_key(self) -> str:
        return self.locator.key


def content_hash(text: str, city: str | None, extended: dict) -> str:
    """Hash the material content of one revision.

    A changed text, city or extended feed field is a new revision; a repeat of
    the same material keeps the revision. ``list_time`` is display/freshness
    metadata carried for the prefilter, not material content, so it is
    excluded to keep the same post from two sources on one content revision.
    """
    material = extended
    if isinstance(extended, dict) and "list_time" in extended:
        material = {key: value for key, value in extended.items() if key != "list_time"}
    document = json.dumps(
        {"text": text, "city": city, "extended": material},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(document.encode("utf-8")).hexdigest()


def resolve_lead_links(
    *,
    object_type: str,
    stable_source_id: str,
    parent_stable_source_id: str | None,
    canonical_url: str,
    source_url: str,
) -> dict:
    """Split one stored object's link material into honest review fields.

    ``source_url`` is kept only when it actually opens this object. When a
    comment record carries its parent post's URL (Xiaohongshu has no verified
    web comment permalink), that URL is exposed as ``parent_source_url``
    context and ``comment_locator`` names the parent object and comment id so
    a human can find the comment inside the parent post without inventing a
    query parameter or deeplink.
    """
    canonical = canonical_url if isinstance(canonical_url, str) else ""
    stored = (source_url or "").strip() if isinstance(source_url, str) else ""
    candidate = stored or canonical
    parent = (
        parent_stable_source_id
        if isinstance(parent_stable_source_id, str) and parent_stable_source_id
        else None
    )
    comment_locator = None
    comment_id = None
    if object_type == "comment":
        stable = stable_source_id if isinstance(stable_source_id, str) else ""
        if parent and stable.startswith(parent + ":"):
            comment_id = stable[len(parent) + 1 :] or stable
        else:
            comment_id = stable
        comment_locator = {
            "parent_stable_source_id": parent,
            "comment_id": comment_id,
            "stable_source_id": stable,
        }
    parent_context = False
    if object_type == "comment" and parent and candidate:
        try:
            segments = {
                unquote(segment)
                for segment in urlsplit(candidate).path.split("/")
                if segment
            }
        except ValueError:
            segments = set()
        own_ids = {
            value
            for value in (comment_id, stable_source_id if isinstance(stable_source_id, str) else None)
            if value
        }
        if parent in segments and not (segments & own_ids):
            parent_context = True
    return {
        "source_url": "" if parent_context else candidate,
        "parent_source_url": candidate if parent_context else "",
        "comment_locator": comment_locator,
    }
