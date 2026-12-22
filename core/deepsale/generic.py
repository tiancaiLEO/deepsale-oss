"""The platform-neutral adapter: one raw item in, one generic signal out.

Nothing here names a platform: the platform is whatever string the read-only
driver reported, and this adapter only copies the fields every source object
has. A platform that needs its own URL or field interpretation supplies its own
adapter through the ``adapters`` package, which re-exports this type.
"""

from __future__ import annotations

from typing import Protocol

from .models import LeadSignal, SourceLocator


class PlatformAdapter(Protocol):
    def to_signal(self, item) -> LeadSignal: ...


class GenericAdapter:
    """Pass-through adapter for a plain feed: keeps the URL as published."""

    def to_signal(self, item) -> LeadSignal:
        canonical_url = item.canonical_url.strip()
        return LeadSignal(
            locator=SourceLocator(item.platform, item.object_type, item.stable_source_id),
            canonical_url=canonical_url,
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
            source_url=item.source_url.strip() or canonical_url,
        )


__all__ = ["GenericAdapter", "PlatformAdapter"]
