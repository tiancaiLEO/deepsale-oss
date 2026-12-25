"""Freeze a task's effective conditions into one immutable snapshot.

The snapshot is what the prefilter, judge, cache and rejudge all share, so every
stage reads the same pack version, rules fingerprint, city, time window and
injected clock. The fingerprint covers both the pack rules and the task's own
effective conditions (platforms, city, time window, excluded signals, goal), so
two tasks that differ in any of them can never share a cached verdict.

Nothing here reads the wall clock unless the caller supplies one, and nothing
here reads the process environment or a global industry.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime

from .models import validate_identifier
from .packs.base import IndustryPack, InvalidPack


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    workspace_id: str
    client_id: str
    goal: str | None
    platforms: tuple[str, ...]
    pack: IndustryPack
    pack_name: str
    pack_version: str
    rules_fingerprint: str
    city: str | None
    time_window_days: int
    timezone: str
    urgency_hours: int
    exclude_signals: tuple[str, ...]
    review_required: bool
    now: datetime
    strict_time_window: bool = False


def _optional_str(value, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise InvalidPack("%s must be a non-empty string when present" % name)
    return value


def _optional_tokens(value, name: str) -> tuple[str, ...] | None:
    """A declared signal exclusion list, or ``None`` when the task omits it."""
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        raise InvalidPack("%s must be a list" % name)
    tokens = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InvalidPack("%s must contain non-empty strings" % name)
        tokens.append(item.strip())
    return tuple(tokens)


def effective_rules_fingerprint(
    pack: IndustryPack,
    *,
    goal: str | None,
    platforms: tuple[str, ...],
    city: str | None,
    time_window_days: int,
    exclude_signals: tuple[str, ...],
    review_required: bool,
    strict_time_window: bool = False,
) -> str:
    """Fingerprint the pack rules *and* the task conditions they run under.

    A cache entry is only reusable when both halves match: the same pack can
    produce a different verdict for a different city, window, platform set or
    exclusion list, so those belong in the key rather than beside it.
    """
    document = {
        "pack": pack.rules_fingerprint,
        "pack_name": pack.name,
        "pack_version": pack.version,
        "goal": goal,
        "platforms": list(platforms),
        "city": city,
        "time_window_days": int(time_window_days),
        "timezone": pack.timezone,
        "urgency_hours": int(pack.urgency_hours),
        "exclude_signals": list(exclude_signals),
        "review_required": bool(review_required),
        "strict_time_window": bool(strict_time_window),
    }
    payload = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def extract_task_spec(task: dict, pack: IndustryPack, *, clock: datetime) -> TaskSpec:
    """Build the frozen snapshot a task shares across every downstream stage."""
    if not isinstance(task, dict):
        raise InvalidPack("task_must_be_an_object")
    if not isinstance(pack, IndustryPack):
        raise InvalidPack("pack_must_be_an_industry_pack")
    task_id = validate_identifier(task.get("task_id"), "task_id")
    wsid = validate_identifier(task.get("workspace_id"), "workspace_id")
    declared = task.get("client_id")
    if not isinstance(declared, str) or not declared.strip():
        raise InvalidPack("client_id_missing")
    client_id = validate_identifier(declared, "client_id")
    platforms = task.get("platforms")
    if platforms is None:
        platform_tuple = ()
    elif isinstance(platforms, list) and all(isinstance(item, str) for item in platforms):
        platform_tuple = tuple(platforms)
    else:
        raise InvalidPack("platforms_invalid")
    goal = _optional_str(task.get("goal"), "goal")
    city = _optional_str(task.get("city"), "city")
    window = task.get("time_window_days")
    if window is None:
        window = pack.time_window_days
    if isinstance(window, bool) or not isinstance(window, int) or window < 0:
        raise InvalidPack("time_window_days_invalid")
    if not isinstance(clock, datetime):
        raise InvalidPack("clock_must_be_a_datetime")
    # A task may narrow (or widen) the pack's named signal exclusions; the pack
    # stays the default so an existing task keeps its behaviour.
    declared_exclusions = _optional_tokens(task.get("exclude_signals"), "exclude_signals")
    exclude_signals = pack.exclude_signals if declared_exclusions is None else declared_exclusions
    review_required = bool(task.get("review_required", False))
    strict_time_window = bool(task.get("strict_time_window", False))
    return TaskSpec(
        task_id=task_id,
        workspace_id=wsid,
        client_id=client_id,
        goal=goal,
        platforms=platform_tuple,
        pack=pack,
        pack_name=pack.name,
        pack_version=pack.version,
        rules_fingerprint=effective_rules_fingerprint(
            pack,
            goal=goal,
            platforms=platform_tuple,
            city=city,
            time_window_days=window,
            exclude_signals=exclude_signals,
            review_required=review_required,
            strict_time_window=strict_time_window,
        ),
        city=city,
        time_window_days=window,
        timezone=pack.timezone,
        urgency_hours=pack.urgency_hours,
        exclude_signals=exclude_signals,
        review_required=review_required,
        now=clock,
        strict_time_window=strict_time_window,
    )
