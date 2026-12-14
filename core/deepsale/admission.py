"""Content-addressed admission cache, scoped per workspace and rule version.

A cached verdict is reused only when the whole effective input matches: the same
workspace, the same object identity (platform and object type, not just the text),
the same rules fingerprint and the same judge version. Only then is the time
window re-checked with the injected clock.

Hashing the object identity matters: a ``post`` and a ``job`` that happen to
carry identical text are different objects with different rules, so one may never
answer for the other. A technical failure is never a valid hit and is never
written into the cache.
"""

from __future__ import annotations

import hashlib
import json

from .models import content_hash
from .prefilter import extract_signal_parts
from .timeval import check_text_dates, compute


def cache_key(workspace: str, digest: str, rules_fingerprint: str, judge_version: str) -> tuple:
    """The composite identity of one cached verdict."""
    return (workspace, digest, rules_fingerprint, judge_version)


def signal_digest(signal) -> str:
    """An opaque identity for the *object* whose verdict may be reused.

    The material content is only half of it: the platform and object type are
    part of what the verdict is about, so they are part of the key.
    """
    locator = signal.locator
    document = {
        "content": content_hash(signal.text, signal.city, signal.extended),
        "platform": locator.platform,
        "object_type": locator.object_type,
    }
    payload = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cache_lookup(
    store,
    *,
    workspace: str,
    digest: str,
    rules_fingerprint: str,
    judge_version: str,
    spec,
    published_at,
    signal=None,
    title: str | None = None,
    body: str | None = None,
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
    if signal is not None:
        parts = extract_signal_parts(signal)
        title = parts["title"]
        body = parts["body"]
    if title is not None or body is not None:
        dates = check_text_dates(title or "", body or "", now=spec.now)
        if dates["expired"]:
            return None
    return cached
