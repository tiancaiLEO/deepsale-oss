"""Time-window evaluation with an injected clock and an explicit timezone.

``compute`` never reads the wall clock: the caller passes ``now``. A publication
time may be an absolute ISO-8601 timestamp (naive timestamps are interpreted in
the task/pack timezone), a simple relative expression (English or Chinese list
format) or a partial Chinese date. When the date cannot be determined the status
is ``unknown``; when the demand deadline or the time window has passed it is
``expired``; when the latest sales-action hour has passed but the window has
not, it is ``urgent``; otherwise ``valid``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo

_OFFSET = re.compile(r"^([+-])(\d{2}):?(\d{2})$")
_RELATIVE = re.compile(r"^(\d+)\s+(minute|hour|day|week)s?\s+ago$", re.IGNORECASE)
_CN_RELATIVE = re.compile(r"^(\d+)\s*(分钟|小时|天|周)前$")
_CN_DAY = re.compile(r"^(今天|昨天|前天)(?:\s+(\d{1,2})[:：](\d{2}))?$")
_MD_HYPHEN = re.compile(r"^(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2})[:：](\d{2}))?$")
_EDIT_PREFIX = re.compile(r"^编辑于[\s:：]*")
_CN_LOCATION_SUFFIX = re.compile(r"\s+[\u4e00-\u9fff·]{2,10}$")
_EXPLICIT_DATE = re.compile(
    r"^(?P<y>\d{4})(?P<sep>[-/])(?P<m>\d{1,2})(?P=sep)(?P<d>\d{1,2})"
    r"(?:\s+(?P<hh>\d{1,2})[:：](?P<mm>\d{2}))?$"
)
_CN_EXPLICIT_DATE = re.compile(
    r"^(?P<y>\d{4})年(?P<m>\d{1,2})月(?P<d>\d{1,2})[日号]?"
    r"(?:\s+(?P<hh>\d{1,2})[:：](?P<mm>\d{2}))?$"
)

_EVENT_DATE = re.compile(
    r"(?P<range_full>(?<!\d)\d{8}-\d{8}(?!\d))"
    r"|(?P<range_short>(?<!\d)\d{8}-\d{4}(?!\d))"
    r"|(?P<cn_ymd>(?<!\d)\d{4}年\d{1,2}月\d{1,2}[日号]?(?!\d))"
    r"|(?P<dash_ymd>(?<!\d)\d{4}-\d{1,2}-\d{1,2}(?!\d))"
    r"|(?P<slash_ymd>(?<!\d)\d{4}/\d{1,2}/\d{1,2}(?!\d))"
    r"|(?P<cn_md>(?<!\d)\d{1,2}月\d{1,2}[日号])"
    r"|(?P<dot_md>(?<![\dA-Za-z¥￥$€£])\d{1,2}\.\d{1,2}(?!\d)(?!\.))"
    r"|(?P<slash_md>(?<![\dA-Za-z./:-])\d{1,2}/\d{1,2}(?![\d/]))"
)

_NUMERIC_DATE = re.compile(r"(\d{1,4})[-/年](\d{1,2})[-/月](\d{1,2})")
_CN_NUMERIC_DATE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})")
_RANGE_FULL = re.compile(r"^(\d{4})(\d{2})(\d{2})-(\d{4})(\d{2})(\d{2})$")
_RANGE_SHORT = re.compile(r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})$")
_MD_DIGITS = re.compile(r"^(\d{1,2})[./月](\d{1,2})")

_BUDGET_CUES = (
    "预算",
    "价格",
    "报价",
    "费用",
    "成本",
    "总价",
    "单价",
    "均价",
    "定金",
    "首付",
    "月薪",
    "工资",
    "薪资",
    "收入",
    "预算约",
    "价格约",
    "报价约",
    "大概",
    "大约",
    "约",
)
_PRICE_SUFFIXES = (
    "w",
    "W",
    "k",
    "K",
    "万",
    "千",
    "百",
    "元",
    "块",
    "折",
    "分",
    "星",
    "倍",
    "%",
    "％",
    "角",
    "毛",
    "rmb",
    "RMB",
)
_CURRENCY_SYMBOLS = frozenset("¥￥$€£")
_PRICE_RANGE_AFTER = re.compile(
    r"^\s*[-~～到至]\s*\d+(?:\.\d+)?\s*[万千wWkK元块]"
)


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


def _clean_time_text(text: str) -> str:
    cleaned = _EDIT_PREFIX.sub("", text.strip())
    cleaned = _CN_LOCATION_SUFFIX.sub("", cleaned).strip()
    return cleaned


def _valid_time(hour: int, minute: int) -> bool:
    return 0 <= hour <= 23 and 0 <= minute <= 59


def _parse_absolute(text: str, tz: tzinfo) -> datetime | None:
    normalized = text.replace("Z", "+00:00")
    try:
        value = datetime.fromisoformat(normalized)
    except ValueError:
        value = None
    if value is not None:
        return _as_aware(value, tz)
    for pattern in (_EXPLICIT_DATE, _CN_EXPLICIT_DATE):
        match = pattern.match(text)
        if not match:
            continue
        try:
            hour = int(match.group("hh")) if match.group("hh") is not None else 0
            minute = int(match.group("mm")) if match.group("mm") is not None else 0
            if not _valid_time(hour, minute):
                return None
            return datetime(
                int(match.group("y")),
                int(match.group("m")),
                int(match.group("d")),
                hour,
                minute,
                tzinfo=tz,
            )
        except ValueError:
            return None
    return None


def _bare_year(month: int, now: datetime) -> int:
    if month < now.month - 6:
        return now.year + 1
    if month > now.month + 6:
        return now.year - 1
    return now.year


def _parse_relative(text: str, now: datetime) -> datetime | None:
    lowered = text.strip().lower()
    if lowered in ("just now", "now"):
        return now
    if lowered == "yesterday":
        return now - timedelta(days=1)
    match = _RELATIVE.match(lowered)
    if match:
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

    cleaned = _clean_time_text(text)
    if not cleaned:
        return None
    if cleaned == "刚刚":
        return now
    match = _CN_RELATIVE.match(cleaned)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if unit == "分钟":
            return now - timedelta(minutes=amount)
        if unit == "小时":
            return now - timedelta(hours=amount)
        if unit == "天":
            return now - timedelta(days=amount)
        if unit == "周":
            return now - timedelta(weeks=amount)
        return None
    match = _CN_DAY.match(cleaned)
    if match:
        word = match.group(1)
        offset = {"今天": 0, "昨天": 1, "前天": 2}[word]
        base_day = now - timedelta(days=offset)
        if match.group(2) is None:
            return base_day if offset else now
        hour = int(match.group(2))
        minute = int(match.group(3))
        if not _valid_time(hour, minute):
            return None
        return base_day.replace(hour=hour, minute=minute, second=0, microsecond=0)
    match = _MD_HYPHEN.match(cleaned)
    if match:
        month = int(match.group(1))
        day = int(match.group(2))
        hour = int(match.group(3)) if match.group(3) is not None else 0
        minute = int(match.group(4)) if match.group(4) is not None else 0
        if not _valid_time(hour, minute):
            return None
        year = now.year
        try:
            candidate = datetime(year, month, day, hour, minute, tzinfo=now.tzinfo)
        except ValueError:
            return None
        if candidate > now:
            try:
                candidate = datetime(
                    year - 1, month, day, hour, minute, tzinfo=now.tzinfo
                )
            except ValueError:
                return None
        return candidate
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
    cleaned = _clean_time_text(text)
    if not cleaned:
        return None
    relative = _parse_relative(cleaned, now)
    if relative is not None:
        return relative
    return _parse_absolute(cleaned, tz)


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


def _coerce_now(now) -> datetime:
    if isinstance(now, str):
        return datetime.fromisoformat(now)
    if not isinstance(now, datetime):
        raise TimeValueError("now_must_be_a_datetime")
    return now


def list_time_age_days(list_time, *, now, timezone: str | None = None) -> float | None:
    """Age in days of a list/publish time; unparseable values fail open (None)."""
    try:
        tz = resolve_timezone(timezone)
        current = _as_aware(_coerce_now(now), tz)
        published = _resolve(list_time, current, tz)
    except (TimeValueError, ValueError, TypeError):
        return None
    if published is None:
        return None
    return (current - published).total_seconds() / 86400.0


def normalize_publish_time(
    value, *, now, timezone: str | None = "+08:00"
) -> str | None:
    """Normalize raw list/detail publish text to an ISO timestamp, or None."""
    try:
        tz = resolve_timezone(timezone)
        current = _as_aware(_coerce_now(now), tz).astimezone(tz)
        published = _resolve(value, current, tz)
    except (TimeValueError, ValueError, TypeError):
        return None
    if published is None:
        return None
    return published.astimezone(tz).isoformat(timespec="seconds")


def _dot_like_allowed(text: str, start: int, end: int) -> bool:
    prefix = re.sub(r"[\s:：]+$", "", text[:start])
    if prefix:
        if prefix[-1] in _CURRENCY_SYMBOLS:
            return False
        if any(prefix.endswith(cue) for cue in _BUDGET_CUES):
            return False
    rest = text[end:].lstrip()
    if rest:
        if any(rest.startswith(suffix) for suffix in _PRICE_SUFFIXES):
            return False
        if _PRICE_RANGE_AFTER.match(text[end:]):
            return False
    return True


def _validate_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def extract_event_dates(text: str, *, now: datetime) -> list[date]:
    """Extract explicit and bare event dates from free text, ignoring prices."""
    if not isinstance(text, str) or not text:
        return []
    current = _coerce_now(now)
    found: list[date] = []
    for match in _EVENT_DATE.finditer(text):
        token = match.group(0)
        kind = match.lastgroup
        parsed: date | None = None
        if kind == "range_full":
            parts = _RANGE_FULL.match(token)
            if parts:
                first = _validate_date(
                    int(parts.group(1)), int(parts.group(2)), int(parts.group(3))
                )
                second = _validate_date(
                    int(parts.group(4)), int(parts.group(5)), int(parts.group(6))
                )
                if first:
                    found.append(first)
                if second:
                    found.append(second)
            continue
        if kind == "range_short":
            parts = _RANGE_SHORT.match(token)
            if parts:
                year = int(parts.group(1))
                first = _validate_date(year, int(parts.group(2)), int(parts.group(3)))
                end_month = int(parts.group(4))
                end_day = int(parts.group(5))
                second = _validate_date(year, end_month, end_day)
                if first is not None and second is not None and second < first:
                    second = _validate_date(year + 1, end_month, end_day)
                if first:
                    found.append(first)
                if second:
                    found.append(second)
            continue
        if kind in ("cn_ymd", "dash_ymd", "slash_ymd"):
            parts = _CN_NUMERIC_DATE.match(token) if kind == "cn_ymd" else _NUMERIC_DATE.match(token)
            if parts:
                parsed = _validate_date(
                    int(parts.group(1)), int(parts.group(2)), int(parts.group(3))
                )
        elif kind == "cn_md":
            parts = _MD_DIGITS.match(token)
            if parts:
                month, day = int(parts.group(1)), int(parts.group(2))
                parsed = _validate_date(_bare_year(month, current), month, day)
        elif kind in ("dot_md", "slash_md"):
            if not _dot_like_allowed(text, match.start(), match.end()):
                continue
            parts = _MD_DIGITS.match(token)
            if parts:
                month, day = int(parts.group(1)), int(parts.group(2))
                parsed = _validate_date(_bare_year(month, current), month, day)
        if parsed is not None:
            found.append(parsed)
    return list(dict.fromkeys(found))


def check_text_dates(title: str, body: str, *, now: datetime) -> dict:
    """Compare event dates in title/body against the injected clock."""
    current = _coerce_now(now)
    title_dates = extract_event_dates(title or "", now=current)
    body_dates = extract_event_dates(body or "", now=current)
    all_dates = list(dict.fromkeys([*title_dates, *body_dates]))
    expired = bool(all_dates) and max(all_dates) < current.date()
    conflict = (
        bool(title_dates)
        and bool(body_dates)
        and set(title_dates).isdisjoint(set(body_dates))
    )
    return {
        "title_dates": title_dates,
        "body_dates": body_dates,
        "all_dates": all_dates,
        "expired": expired,
        "conflict": conflict,
    }
