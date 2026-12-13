"""Platform adapters: turn a generic raw item into a generic LeadSignal.

The core never names a platform. Adapters are looked up by the platform string a
driver reports, and each adapter only interprets its own fields.
"""

from __future__ import annotations

from typing import Protocol

from ..drivers.base import SourceItem
from ..models import LeadSignal, SourceLocator


class PlatformAdapter(Protocol):
    def to_signal(self, item: SourceItem) -> LeadSignal: ...


class GenericAdapter:
    """Pass-through adapter for a plain feed: keeps the URL as published."""

    def to_signal(self, item: SourceItem) -> LeadSignal:
        return LeadSignal(
            locator=SourceLocator(item.platform, item.object_type, item.stable_source_id),
            canonical_url=item.canonical_url.strip(),
            text=item.text,
            author_id=item.author_handle,
            author_display=item.author_display,
            published_at=item.published_at,
            observed_at=item.collected_at,
            city=item.structured_city,
            parent_stable_source_id=item.parent_stable_source_id,
            extended=dict(item.extended),
            driver_id=item.driver_id,
            observation_id=item.observation_id,
        )


__all__ = ["GenericAdapter", "PlatformAdapter"]
