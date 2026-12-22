"""Per-workspace read/failure ledger, independent of the admission cache.

A source that was already read is skipped while its read remains valid, a source
that failed is skipped during its cooldown, and an invalidated source is never
reopened. Every record lives under the workspace's own ``run/`` directory, so one
client's ledger can never affect another's.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .state import StateError, owned_state_store
from .workspace import WorkspaceContext, WorkspaceError


def _as_datetime(now) -> datetime:
    if isinstance(now, datetime):
        return now
    if isinstance(now, str):
        return datetime.fromisoformat(now)
    raise TypeError("now_must_be_a_datetime_or_iso_string")


class NoteLedger:
    def __init__(self, context: WorkspaceContext) -> None:
        self.state = owned_state_store(context, context.base_dir / "run" / "notes.json")

    def _update(self, mutate) -> dict:
        try:
            return self.state.update(mutate)
        except (StateError, WorkspaceError, OSError):
            raise ValueError("ledger_state_abnormal") from None

    def mark_read(self, source_id: str, now, *, ttl_s: int) -> None:
        moment = _as_datetime(now)
        valid_until = (moment + timedelta(seconds=ttl_s)).isoformat()

        def mutate(data: dict) -> dict:
            entry = data.setdefault(source_id, {})
            entry["read_until"] = valid_until
            return data

        self._update(mutate)

    def mark_failed(self, source_id: str, now, *, cooldown_s: int) -> None:
        moment = _as_datetime(now)
        until = (moment + timedelta(seconds=cooldown_s)).isoformat()

        def mutate(data: dict) -> dict:
            entry = data.setdefault(source_id, {})
            entry["failed_until"] = until
            return data

        self._update(mutate)

    def invalidate(self, source_id: str) -> None:
        def mutate(data: dict) -> dict:
            entry = data.setdefault(source_id, {})
            entry["invalidated"] = True
            return data

        self._update(mutate)

    def should_skip(self, source_id: str, now) -> bool:
        moment = _as_datetime(now)
        entry = self.state.read().get(source_id)
        if not isinstance(entry, dict):
            return False
        if entry.get("invalidated"):
            return True
        failed_until = entry.get("failed_until")
        if failed_until:
            try:
                if moment < datetime.fromisoformat(failed_until):
                    return True
            except ValueError:
                pass
        read_until = entry.get("read_until")
        if read_until:
            try:
                if moment < datetime.fromisoformat(read_until):
                    return True
            except ValueError:
                pass
        return False
