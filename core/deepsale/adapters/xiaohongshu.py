"""Xiaohongshu adapter: keeps the platform's tracking noise out of the evidence URL."""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import urlsplit, urlunsplit

from ..drivers.base import SourceItem
from ..models import LeadSignal
from . import GenericAdapter


class XiaohongshuAdapter(GenericAdapter):
    def to_signal(self, item: SourceItem) -> LeadSignal:
        signal = super().to_signal(item)
        return replace(signal, canonical_url=canonical_url(signal.canonical_url))


def canonical_url(url: str) -> str:
    """Drop query/fragment tracking; keep scheme, host and path."""
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return url.strip()
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, "", ""))
