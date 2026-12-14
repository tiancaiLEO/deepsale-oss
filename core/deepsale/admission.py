"""Content-addressed admission cache, scoped per workspace and rule version.

A cached verdict is reused only when the content hash, the rules fingerprint and
the judge version all match, and only after the time window has been re-checked
with the injected clock. A technical failure is never a valid hit and is never
written into the cache.
"""

from __future__ import annotations

from .models import content_hash
from .timeval import compute


def cache_key(workspace: str, digest: str, rules_fingerprint: str, judge_version: str) -> tuple:
    """The composite identity of one cached verdict."""
    return (workspace, digest, rules_fingerprint, judge_version)


def signal_digest(signal) -> str:
    return content_hash(signal.text, signal.city, signal.extended)


def cache_lookup(
    store,
    *,
    workspace: str,
    digest: str,
    rules_fingerprint: str,
    judge_version: str,
    spec,
    published_at,
) -> dict | None:
    """Return a reusable cached verdict, or ``None`` on miss or expiry."""
    cached = store.cache_get(workspace, digest, rules_fingerprint, judge_version)
    if cached is None:
        return None
    timeval = compute(
        published_at,
        now=spec.now,
        timezone=spec.timezone,
        time_window_days=spec.time_window_days,
        urgency_hours=spec.urgency_hours,
    )
    if timeval.status == "expired" or cached.get("timeval_status") == "expired":
        return None
    return cached
