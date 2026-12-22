"""Bounded retry timing reserved for Phase 2C (no scheduler lives here).

Phase 2B records the failure count and the next eligible retry timestamp on
technical judge failures. Phase 2C may read them to drive a bounded backoff
queue; nothing in 2B schedules or retries automatically.
"""

from __future__ import annotations

from datetime import datetime, timedelta

BASE_DELAY_S = 30
MAX_DELAY_S = 900


def bounded_delay_s(failure_count: int) -> int:
    """Exponential backoff capped at ``MAX_DELAY_S`` seconds."""
    if isinstance(failure_count, bool) or not isinstance(failure_count, int):
        failure_count = 1
    count = max(1, min(failure_count, 10))
    return min(MAX_DELAY_S, BASE_DELAY_S * (2 ** (count - 1)))


def next_retry_at(failure_count: int, now: datetime) -> str:
    """ISO timestamp at which a failed item becomes eligible for retry."""
    if not isinstance(now, datetime):
        raise TypeError("now_must_be_a_datetime")
    return (now + timedelta(seconds=bounded_delay_s(failure_count))).isoformat(
        timespec="seconds"
    )
