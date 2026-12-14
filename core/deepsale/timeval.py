"""Time-window evaluation with an injected clock and an explicit timezone.

``compute`` never reads the wall clock: the caller passes ``now``. A publication
time may be an absolute ISO-8601 timestamp (naive timestamps are interpreted in
the task/pack timezone) or a simple relative expression. When the date cannot be
determined the status is ``unknown``; when the demand deadline or the time
window has passed it is ``expired``; when the latest sales-action hour has
passed but the window has not, it is ``urgent``; otherwise ``valid``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo

_OFFSET = re.compile(r"^([+-])(\d{2}):?(\d{2})$")
_RELATIVE = re.compile(r"^(\d+)\s+(minute|hour|day|week)s?\s+ago$", re.IGNORECASE)


class TimeValueError(ValueError):
    code = "time_value_error"


@dataclass(frozen=True)
class TimeValue:
    status: str  # valid | urgent | expired | unknown
    published: datetime | None
    age_hours: float | None


def resolve_timezone(name: str | None) -> tzinfo:
    """Resolve a fixed offset, ``UTC``/``Z`` or an IANA name to a ``tzinfo``."""
    if name is None:
        return timezone.utc
    text = str(name).strip()
    if not text:
        return timezone.utc
    if text.upper() in ("Z", "UTC"):
        return timezone.utc
    match = _OFFSET.match(text)
    if match:
        sign = 1 if match.group(1) == "+" else -1
        hours = int(match.group(2))
        minutes = int(match.group(3))
        if hours > 23 or minutes > 59:
            raise TimeValueError("offset_out_of_range")
        return timezone(sign * timedelta(hours=hours, minutes=minutes))
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(text)
    except Exception as error:  # noqa: BLE001 - an unresolvable name is a typed error
        raise TimeValueError("unknown_timezone: %s" % type(error).__name__) from None


def _as_aware(value: datetime, tz: tzinfo) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=tz)
    return value


def _parse_absolute(text: str, tz: tzinfo) -> datetime | None:
    normalized = text.replace("Z", "+00:00")
    try:
        value = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return _as_aware(value, tz)


def _parse_relative(text: str, now: datetime) -> datetime | None:
    lowered = text.strip().lower()
    if lowered in ("just now", "now"):
        return now
    if lowered == "yesterday":
        return now - timedelta(days=1)
    match = _RELATIVE.match(lowered)
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2).lower()
    if unit == "minute":
        return now - timedelta(minutes=amount)
    if unit == "hour":
        return now - timedelta(hours=amount)
    if unit == "day":
        return now - timedelta(days=amount)
    if unit == "week":
        return now - timedelta(weeks=amount)
    return None


def _resolve(value, now: datetime, tz: tzinfo) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _as_aware(value, tz)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    relative = _parse_relative(text, now)
    if relative is not None:
        return relative
    return _parse_absolute(text, tz)


def compute(
    published_at,
    *,
    now,
    timezone: str | None,
    time_window_days: int,
    urgency_hours: int,
    deadline=None,
) -> TimeValue:
    """Classify one signal against the task's time rules and injected clock."""
    if isinstance(now, str):
        now = datetime.fromisoformat(now)
    if not isinstance(now, datetime):
        raise TimeValueError("now_must_be_a_datetime")
    tz = resolve_timezone(timezone)
    now = _as_aware(now, tz)
    published = _resolve(published_at, now, tz)
    if published is None:
        return TimeValue("unknown", None, None)
    if deadline is not None:
        resolved_deadline = _resolve(deadline, now, tz)
        if resolved_deadline is not None and now > resolved_deadline:
            age = (now - published).total_seconds() / 3600.0
            return TimeValue("expired", published, age)
    age_seconds = (now - published).total_seconds()
    age_hours = age_seconds / 3600.0
    if age_seconds > time_window_days * 86400:
        return TimeValue("expired", published, age_hours)
    if age_hours > urgency_hours:
        return TimeValue("urgent", published, age_hours)
    return TimeValue("valid", published, age_hours)
