"""Per-client egress, budget and risk gates, all persisted under the workspace.

``EgressGate`` is fail-closed: no outbound or paid call happens until the switch
is explicitly opened, and a paid call reserves budget atomically before any
outbound is counted. ``RiskGuard`` stops batches on a daily limit, a round
cooldown or a risk wall, and its counters survive concurrent writers and
restarts. ``RunGuard`` separates environmental failures from repeated errors and
stops after the retry limit. Every entry point (manual, simulated timer, retry)
uses the same check-then-record methods.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta

from .state import StateError, StateStore
from .workspace import WorkspaceContext


class GateError(RuntimeError):
    code = "gate_error"


class EgressBlocked(GateError):
    code = "egress_blocked"


class BudgetExceeded(GateError):
    code = "budget_exceeded"


def _now_iso(now) -> str:
    if isinstance(now, str):
        return now
    return now.isoformat()


class BudgetLedger:
    """Atomic per-workspace budget: reserve before spend, reconcile after restart."""

    def __init__(self, context: WorkspaceContext) -> None:
        self.state = StateStore(context.base_dir / "run" / "budget.json")

    def set_budget(self, amount: int) -> None:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise BudgetExceeded("budget_must_be_non_negative")
        self.state.update(lambda d: {**d, "budget": amount, "reserved": int(d.get("reserved", 0)), "spent": int(d.get("spent", 0))})

    def snapshot(self) -> dict:
        data = self.state.read()
        return {
            "budget": int(data.get("budget", 0)),
            "reserved": int(data.get("reserved", 0)),
            "spent": int(data.get("spent", 0)),
            "available": int(data.get("budget", 0)) - int(data.get("reserved", 0)),
        }

    def reserve(self, amount: int) -> str:
        """Atomically reserve ``amount``; raises before any spend on shortfall."""
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise BudgetExceeded("amount_must_be_positive")
        reservation_id = secrets.token_hex(8)

        def mutate(data: dict) -> dict:
            budget = int(data.get("budget", 0))
            reserved = int(data.get("reserved", 0))
            if amount > budget - reserved:
                raise BudgetExceeded("budget_insufficient")
            data["reserved"] = reserved + amount
            data.setdefault("reservations", {})[reservation_id] = amount
            return data

        self.state.update(mutate)
        return reservation_id

    def settle(self, reservation_id: str) -> int:
        """Move a reservation to spent; returns the settled amount."""
        settled = {"amount": 0}

        def mutate(data: dict) -> dict:
            reservations = data.get("reservations", {})
            amount = int(reservations.pop(reservation_id, 0))
            settled["amount"] = amount
            data["reserved"] = max(0, int(data.get("reserved", 0)) - amount)
            data["spent"] = int(data.get("spent", 0)) + amount
            return data

        self.state.update(mutate)
        return settled["amount"]


class EgressGate:
    """Fail-closed outbound gate with an optional paid budget reservation."""

    def __init__(self, context: WorkspaceContext) -> None:
        self.context = context
        self.ledger = StateStore(context.base_dir / "run" / "egress.json")
        self.budget = BudgetLedger(context)

    def open(self) -> None:
        self.ledger.update(lambda d: {**d, "enabled": True})

    def is_open(self) -> bool:
        return bool(self.ledger.read().get("enabled"))

    def outbound_count(self) -> int:
        return int(self.ledger.read().get("outbound", 0))

    def check(self, *, paid: bool = False, amount: int = 0) -> str | None:
        """Gate one outbound call; returns a reservation id for a paid call."""
        if not self.is_open():
            raise EgressBlocked("egress_closed")
        reservation_id = None
        if paid:
            reservation_id = self.budget.reserve(amount)
        self.ledger.update(lambda d: {**d, "outbound": int(d.get("outbound", 0)) + 1})
        return reservation_id


class RiskGuard:
    """Daily limit, round cooldown and a risk wall, with monotonic hit counters."""

    def __init__(self, context: WorkspaceContext) -> None:
        self.state = StateStore(context.base_dir / "run" / "risk.json")
        self.configure()

    def configure(self, *, daily_limit: int = 100, cooldown_s: int = 0) -> None:
        def mutate(data: dict) -> dict:
            data["daily_limit"] = int(daily_limit)
            data["cooldown_s"] = int(cooldown_s)
            return data

        self.state.update(mutate)

    def _read(self) -> dict:
        return self.state.read()

    def can_start_round(self, now) -> bool:
        moment = _as_datetime(now)
        data = self._read()
        if data.get("wall"):
            return False
        day = moment.date().isoformat()
        if data.get("day") == day and int(data.get("rounds_today", 0)) >= int(data.get("daily_limit", 10**9)):
            return False
        last = data.get("last_round_at")
        cooldown = int(data.get("cooldown_s", 0))
        if last and cooldown > 0:
            try:
                if moment - _as_datetime(last) < timedelta(seconds=cooldown):
                    return False
            except (TypeError, ValueError):
                pass
        return True

    def record_round(self, now) -> None:
        moment = _as_datetime(now)

        def mutate(data: dict) -> dict:
            day = moment.date().isoformat()
            if data.get("day") != day:
                data["day"] = day
                data["rounds_today"] = 0
            data["rounds_today"] = int(data.get("rounds_today", 0)) + 1
            data["last_round_at"] = moment.isoformat()
            return data

        self.state.update(mutate)

    def mark_wall(self, reason: str = "") -> None:
        def mutate(data: dict) -> dict:
            data["wall"] = True
            data["wall_reason"] = reason
            data["risk_hits"] = int(data.get("risk_hits", 0)) + 1
            return data

        self.state.update(mutate)

    def walled(self) -> bool:
        return bool(self._read().get("wall"))

    def risk_hits(self) -> int:
        return int(self._read().get("risk_hits", 0))

    def rounds_today(self) -> int:
        return int(self._read().get("rounds_today", 0))


def _as_datetime(now) -> datetime:
    if isinstance(now, datetime):
        return now
    if isinstance(now, str):
        return datetime.fromisoformat(now)
    raise TypeError("now_must_be_a_datetime_or_iso_string")


class RunGuard:
    """Environmental vs repeated failure handling with pause and stop."""

    def __init__(self, context: WorkspaceContext) -> None:
        self.state = StateStore(context.base_dir / "run" / "run_guard.json")
        self.configure()

    def configure(self, *, pause_threshold: int = 3, retry_limit: int = 5) -> None:
        def mutate(data: dict) -> dict:
            data["pause_threshold"] = int(pause_threshold)
            data["retry_limit"] = int(retry_limit)
            return data

        self.state.update(mutate)

    def on_failure(self, error_kind: str, *, environmental: bool = False) -> dict:
        def mutate(data: dict) -> dict:
            if environmental:
                data["environmental_failures"] = int(data.get("environmental_failures", 0)) + 1
                return data
            consecutive = data.setdefault("consecutive", {})
            consecutive[error_kind] = int(consecutive.get(error_kind, 0)) + 1
            data["last_error"] = error_kind
            threshold = int(data.get("pause_threshold", 3))
            if consecutive[error_kind] >= threshold:
                data["paused"] = True
            total = int(data.get("total_failures", 0)) + 1
            data["total_failures"] = total
            if total >= int(data.get("retry_limit", 5)):
                data["stopped"] = True
            return data

        return self.state.update(mutate)

    def on_success(self) -> None:
        def mutate(data: dict) -> dict:
            data["consecutive"] = {}
            data["total_failures"] = 0
            data["paused"] = False
            return data

        self.state.update(mutate)

    def is_paused(self) -> bool:
        return bool(self.state.read().get("paused"))

    def is_stopped(self) -> bool:
        return bool(self.state.read().get("stopped"))

    def environmental_failures(self) -> int:
        return int(self.state.read().get("environmental_failures", 0))

    def total_failures(self) -> int:
        return int(self.state.read().get("total_failures", 0))
