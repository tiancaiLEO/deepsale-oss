"""Freeze a task's effective conditions into one immutable snapshot.

The snapshot is what the prefilter, judge, cache and rejudge all share, so every
stage reads the same pack version, rules fingerprint, city, time window and
injected clock. Nothing here reads the wall clock unless the caller supplies
one, and nothing here reads the process environment or a global industry.
"""

from __future__ import annotations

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


def _optional_str(value, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise InvalidPack("%s must be a non-empty string when present" % name)
    return value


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
    return TaskSpec(
        task_id=task_id,
        workspace_id=wsid,
        client_id=client_id,
        goal=goal,
        platforms=platform_tuple,
        pack=pack,
        pack_name=pack.name,
        pack_version=pack.version,
        rules_fingerprint=pack.rules_fingerprint,
        city=city,
        time_window_days=window,
        timezone=pack.timezone,
        urgency_hours=pack.urgency_hours,
        exclude_signals=pack.exclude_signals,
        review_required=bool(task.get("review_required", False)),
        now=clock,
    )
