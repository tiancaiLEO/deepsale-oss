"""Per-client egress, budget and risk gates, all persisted under the workspace.

``EgressGate`` is fail-closed: no outbound or paid call happens until the switch
is explicitly opened, and a paid call reserves budget atomically before any
outbound is counted. A reservation that cannot be turned into an outbound call is
released again, so a failed ledger write never strands budget.

``RiskGuard`` stops batches on a daily limit, a round cooldown or a risk wall, and
its counters survive concurrent writers and restarts. ``RunGuard`` separates
environmental failures from repeated errors: the same-error pause needs an
unbroken run of one code, while the batch stop counts every consecutive failure.

No guard re-applies its defaults on construction: a rebuild only fills in the
keys a fresh workspace does not have yet, so the operator's persisted limits
survive a restart. Every entry point (manual, simulated timer, retry) uses the
same check-then-record methods.
"""

from __future__ import annotations

import secrets
import re
import os
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from .state import StateError, StateStore, owned_state_store
from .workspace import WorkspaceContext, WorkspaceError


class GateError(RuntimeError):
    code = "gate_error"


class EgressBlocked(GateError):
    code = "egress_blocked"


class EgressLimitExceeded(GateError):
    code = "egress_limit_exceeded"


class BudgetExceeded(GateError):
    code = "budget_exceeded"


RISK_DEFAULTS = {"daily_limit": 100, "cooldown_s": 0}
RUN_DEFAULTS = {"pause_threshold": 3, "repeat_limit": 3, "retry_limit": 5}


def _now_iso(now) -> str:
    if isinstance(now, str):
        return now
    return now.isoformat()


def _seed_missing(**defaults):
    """A mutation that fills in missing keys and never overwrites a stored one."""

    def mutate(data: dict) -> dict:
        for key, value in defaults.items():
            data.setdefault(key, value)
        return data

    return mutate


# One process-wide lock per persisted egress ledger. ``open``/``close`` and the
# final commit of one outbound call take it, so closing the gate cannot complete
# while a call is being admitted, and no call can be admitted after it closes.
_EGRESS_LOCKS_GUARD = threading.Lock()
_EGRESS_LOCKS: dict[str, threading.RLock] = {}
_EGRESS_CLOSING: set[str] = set()


def _egress_key(path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _egress_lock(path) -> threading.RLock:
    key = _egress_key(path)
    with _EGRESS_LOCKS_GUARD:
        lock = _EGRESS_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _EGRESS_LOCKS[key] = lock
        return lock


def _int_field(data: dict, key: str, *, default: int = 0, minimum: int = 0) -> int:
    if key not in data:
        return default
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(key)
    return value


def _validate_budget_state(data) -> tuple[bool, dict]:
    """Strict shape and book-consistency check for the paid budget ledger."""
    if not isinstance(data, dict):
        return False, {}
    required = {"budget", "reserved", "spent", "reservations"}
    if not required <= set(data):
        return False, {}
    try:
        budget = _int_field(data, "budget")
        reserved = _int_field(data, "reserved")
        spent = _int_field(data, "spent")
        raw_reservations = data.get("reservations")
        if not isinstance(raw_reservations, dict):
            return False, {}
        reservations: dict[str, int] = {}
        for key, value in (raw_reservations or {}).items():
            if not isinstance(key, str) or not key:
                return False, {}
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                return False, {}
            reservations[key] = value
        if sum(reservations.values()) != reserved:
            return False, {}
    except (TypeError, ValueError):
        return False, {}
    return True, {
        "budget": budget,
        "reserved": reserved,
        "spent": spent,
        "reservations": reservations,
    }


def _abnormal_budget_snapshot(data) -> dict:
    budget = reserved = spent = 0
    if isinstance(data, dict):
        for key in ("budget", "reserved", "spent"):
            value = data.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                if key == "budget":
                    budget = value
                elif key == "reserved":
                    reserved = value
                else:
                    spent = value
    return {
        "budget": budget,
        "reserved": reserved,
        "spent": spent,
        "available": 0,
        "abnormal": True,
    }


class BudgetLedger:
    """Atomic per-workspace budget: reserve before spend, reconcile after restart.

    ``available`` is what has never been committed: the budget minus what is
    already spent and minus what is currently reserved. A settled reservation
    moves into ``spent`` and stays there, so it can never be reserved twice.
    """

    def __init__(self, context: WorkspaceContext) -> None:
        self.state = owned_state_store(context, context.base_dir / "run" / "budget.json")

    def _validated(self, data) -> dict:
        ok, normalized = _validate_budget_state(data)
        if not ok:
            raise BudgetExceeded("budget_state_abnormal")
        return normalized

    def _update(self, mutate):
        def apply(data: dict) -> dict:
            if not self.state.path.exists():
                data = {"budget": 0, "reserved": 0, "spent": 0, "reservations": {}}
            return mutate(data)

        try:
            return self.state.update(apply, strict=True)
        except BudgetExceeded:
            raise
        except (StateError, WorkspaceError):
            raise BudgetExceeded("budget_state_abnormal") from None

    def set_budget(self, amount: int) -> None:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise BudgetExceeded("budget_must_be_non_negative")

        def mutate(d: dict) -> dict:
            normalized = self._validated(d)
            d["budget"] = amount
            d["reserved"] = normalized["reserved"]
            d["spent"] = normalized["spent"]
            d["reservations"] = dict(normalized["reservations"])
            return d

        self._update(mutate)

    def snapshot(self) -> dict:
        try:
            probe = self.state.inspect()
        except (StateError, WorkspaceError, OSError):
            return _abnormal_budget_snapshot({})
        if not probe["exists"]:
            return {
                "budget": 0,
                "reserved": 0,
                "spent": 0,
                "available": 0,
            }
        if not probe["valid"]:
            return _abnormal_budget_snapshot(probe["data"])
        ok, data = _validate_budget_state(probe["data"])
        if not ok:
            return _abnormal_budget_snapshot(probe["data"])
        budget = data["budget"]
        reserved = data["reserved"]
        spent = data["spent"]
        return {
            "budget": budget,
            "reserved": reserved,
            "spent": spent,
            "available": budget - spent - reserved,
        }

    def is_abnormal(self) -> bool:
        return bool(self.snapshot().get("abnormal"))

    def reserve(self, amount: int, *, max_committed: int | None = None) -> str:
        """Atomically reserve ``amount``; raises before any spend on shortfall."""
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise BudgetExceeded("amount_must_be_positive")
        if max_committed is not None and (
            isinstance(max_committed, bool)
            or not isinstance(max_committed, int)
            or max_committed < 0
        ):
            raise BudgetExceeded("budget_state_abnormal")
        reservation_id = secrets.token_hex(8)

        def mutate(data: dict) -> dict:
            normalized = self._validated(data)
            budget = normalized["budget"]
            reserved = normalized["reserved"]
            spent = normalized["spent"]
            available = budget - spent - reserved
            if amount > available:
                raise BudgetExceeded("budget_insufficient")
            if max_committed is not None and spent + reserved + amount > max_committed:
                raise BudgetExceeded("budget_insufficient")
            data["reserved"] = reserved + amount
            data["reservations"] = {
                **normalized["reservations"],
                reservation_id: amount,
            }
            data["budget"] = budget
            data["spent"] = spent
            return data

        self._update(mutate)
        return reservation_id

    def settle(self, reservation_id: str) -> int:
        """Move a reservation to spent; returns the settled amount."""
        if not isinstance(reservation_id, str) or not reservation_id:
            raise BudgetExceeded("reservation_invalid")
        settled = {"amount": 0}

        def mutate(data: dict) -> dict:
            normalized = self._validated(data)
            reservations = dict(normalized["reservations"])
            amount = int(reservations.pop(reservation_id, 0))
            if amount <= 0:
                # Unknown/already closed reservation: never mutate the ledger
                # into an inconsistent negative balance.
                settled["amount"] = 0
                return data
            settled["amount"] = amount
            data["budget"] = normalized["budget"]
            data["reserved"] = normalized["reserved"] - amount
            data["spent"] = normalized["spent"] + amount
            data["reservations"] = reservations
            return data

        self._update(mutate)
        return settled["amount"]

    def release(self, reservation_id: str) -> int:
        """Drop a reservation without spending it; returns the released amount.

        This is the rollback path: a reservation that never became an outbound
        call must go back to ``available`` and must not appear in ``spent``.
        """
        if not isinstance(reservation_id, str) or not reservation_id:
            raise BudgetExceeded("reservation_invalid")
        released = {"amount": 0}

        def mutate(data: dict) -> dict:
            normalized = self._validated(data)
            reservations = dict(normalized["reservations"])
            amount = int(reservations.pop(reservation_id, 0))
            if amount <= 0:
                released["amount"] = 0
                return data
            released["amount"] = amount
            data["budget"] = normalized["budget"]
            data["reserved"] = normalized["reserved"] - amount
            data["spent"] = normalized["spent"]
            data["reservations"] = reservations
            return data

        self._update(mutate)
        return released["amount"]

    def reconcile_outstanding(self) -> int:
        """Conservatively turn every outstanding reservation into spent.

        Called once at service startup while the single-instance lock is held:
        any reservation still on disk belongs to a previous, dead process and
        may already have reached the provider, so it is never returned to
        ``available``. Returns the total amount reconciled.
        """
        settled = {"total": 0}

        def mutate(data: dict) -> dict:
            normalized = self._validated(data)
            total = sum(normalized["reservations"].values())
            data["budget"] = normalized["budget"]
            data["reserved"] = 0
            data["reservations"] = {}
            if total:
                data["spent"] = normalized["spent"] + total
            else:
                data["spent"] = normalized["spent"]
            settled["total"] = total
            return data

        try:
            self._update(mutate)
        except BudgetExceeded:
            # Preserve an abnormal ledger exactly as found; callers see it as
            # locked/abnormal rather than silently resetting it.
            return 0
        return settled["total"]


class EgressGate:
    """Fail-closed outbound gate with an optional paid budget reservation."""

    def __init__(self, context: WorkspaceContext) -> None:
        self.context = context
        self.ledger = owned_state_store(
            context, context.base_dir / "run" / "egress.json"
        )
        self.budget = BudgetLedger(context)
        self._lock = _egress_lock(self.ledger.path)

    def _key(self) -> str:
        return _egress_key(self.ledger.path)

    def _mark_closing(self, value: bool) -> None:
        key = self._key()
        with _EGRESS_LOCKS_GUARD:
            if value:
                _EGRESS_CLOSING.add(key)
            else:
                _EGRESS_CLOSING.discard(key)

    def _is_closing(self) -> bool:
        key = self._key()
        with _EGRESS_LOCKS_GUARD:
            return key in _EGRESS_CLOSING

    @staticmethod
    def _validate_ledger_data(data) -> dict:
        if not isinstance(data, dict):
            raise GateError("egress_state_abnormal")
        if "enabled" not in data or not isinstance(data.get("enabled"), bool):
            raise GateError("egress_state_abnormal")
        if "outbound" not in data:
            raise GateError("egress_state_abnormal")
        EgressGate._safe_outbound(data)
        return data

    def open(self) -> None:
        with self._lock:
            def mutate(d: dict) -> dict:
                if not self.ledger.path.exists():
                    return {"enabled": True, "outbound": 0}
                self._validate_ledger_data(d)
                return {**d, "enabled": True}

            try:
                self.ledger.update(mutate, strict=True)
            except (StateError, WorkspaceError):
                raise GateError("egress_state_abnormal") from None
            self._mark_closing(False)

    def close(self) -> None:
        self._mark_closing(True)
        with self._lock:
            def mutate(d: dict) -> dict:
                if not self.ledger.path.exists():
                    return {"enabled": False, "outbound": 0}
                self._validate_ledger_data(d)
                return {**d, "enabled": False}

            try:
                self.ledger.update(mutate, strict=True)
            except (StateError, WorkspaceError):
                raise GateError("egress_state_abnormal") from None

    def is_open(self) -> bool:
        try:
            probe = self.ledger.inspect()
        except (StateError, WorkspaceError, OSError):
            return False
        if not probe["exists"] or not probe["valid"]:
            return False
        try:
            data = self._validate_ledger_data(probe["data"])
        except GateError:
            return False
        return data.get("enabled") is True

    def outbound_count(self) -> int:
        try:
            probe = self.ledger.inspect()
        except (StateError, WorkspaceError, OSError):
            raise GateError("egress_state_abnormal") from None
        if not probe["exists"]:
            return 0
        if not probe["valid"]:
            raise GateError("egress_state_abnormal")
        data = self._validate_ledger_data(probe["data"])
        return self._safe_outbound(data)

    @staticmethod
    def _normalize_max_outbound(value) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise GateError("egress_state_abnormal")
        return value

    def _bump_outbound(self, data: dict, max_outbound: int | None) -> dict:
        self._validate_ledger_data(data)
        current = self._safe_outbound(data)
        if max_outbound is not None and current >= max_outbound:
            raise EgressLimitExceeded("outbound_limit_reached")
        return {**data, "outbound": current + 1}

    def _rollback_outbound(self) -> None:
        def mutate(d: dict) -> dict:
            self._validate_ledger_data(d)
            current = self._safe_outbound(d)
            if current <= 0:
                raise GateError("egress_state_abnormal")
            return {**d, "outbound": current - 1}

        try:
            self.ledger.update(mutate)
        except (StateError, WorkspaceError):
            raise GateError("egress_state_abnormal") from None

    def check(
        self,
        *,
        paid: bool = False,
        amount: int = 0,
        pre_send=None,
        max_outbound: int | None = None,
        max_committed: int | None = None,
    ) -> str | None:
        """Gate one outbound call; returns a reservation id for a paid call."""
        outbound_limit = self._normalize_max_outbound(max_outbound)
        if self._is_closing() or not self.is_open():
            raise EgressBlocked("egress_closed")
        reservation_id = None
        if paid:
            if max_committed is None:
                reservation_id = self.budget.reserve(amount)
            else:
                reservation_id = self.budget.reserve(
                    amount, max_committed=max_committed
                )
        bumped = False
        try:
            with self._lock:
                if self._is_closing() or not self.is_open():
                    raise EgressBlocked("egress_closed")
                if callable(pre_send):
                    pre_send()
                try:
                    probe = self.ledger.inspect()
                except (StateError, WorkspaceError, OSError):
                    raise GateError("egress_state_abnormal") from None
                if not probe["valid"]:
                    raise GateError("egress_state_abnormal")
                self._validate_ledger_data(probe["data"])
                try:
                    self.ledger.update(
                        lambda d: self._bump_outbound(d, outbound_limit)
                    )
                except (StateError, WorkspaceError):
                    raise GateError("egress_state_abnormal") from None
                bumped = True
                if self._is_closing() or not self.is_open():
                    raise EgressBlocked("egress_closed")
                if callable(pre_send):
                    pre_send()
                bumped = False
        except BaseException:
            if bumped:
                try:
                    self._rollback_outbound()
                except Exception:
                    pass
            # The outbound was never counted, so the reservation must not stay
            # claimed: release it before surfacing the failure.
            if reservation_id is not None:
                try:
                    self.budget.release(reservation_id)
                except Exception:
                    pass
            raise
        return reservation_id

    @staticmethod
    def _safe_outbound(data) -> int:
        if not isinstance(data, dict) or "outbound" not in data:
            raise GateError("egress_state_abnormal")
        value = data.get("outbound")
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise GateError("egress_state_abnormal")
        return value

    @contextmanager
    def guard_send(
        self,
        *,
        paid: bool = False,
        amount: int = 0,
        pre_send=None,
        post_wait_check=None,
        max_outbound: int | None = None,
        max_committed: int | None = None,
    ):
        """Admit one outbound call and hold the gate while it is in flight.

        ``close()`` takes the same lock, so it cannot return while a send is
        being admitted or is in flight. A reservation is released when the
        final check fails before any transport call; once the transport call is
        entered the reservation is the caller's to settle conservatively.
        """
        outbound_limit = self._normalize_max_outbound(max_outbound)
        if self._is_closing() or not self.is_open():
            raise EgressBlocked("egress_closed")
        reservation_id = None
        if paid:
            if max_committed is None:
                reservation_id = self.budget.reserve(amount)
            else:
                reservation_id = self.budget.reserve(
                    amount, max_committed=max_committed
                )
        committed = False
        try:
            with self._lock:
                if self._is_closing() or not self.is_open():
                    raise EgressBlocked("egress_closed")
                if callable(pre_send):
                    pre_send()
                try:
                    probe = self.ledger.inspect()
                except (StateError, WorkspaceError, OSError):
                    raise GateError("egress_state_abnormal") from None
                if not probe["valid"]:
                    raise GateError("egress_state_abnormal")
                self._validate_ledger_data(probe["data"])
                bumped = False
                try:
                    try:
                        self.ledger.update(
                            lambda d: self._bump_outbound(d, outbound_limit)
                        )
                    except (StateError, WorkspaceError):
                        raise GateError("egress_state_abnormal") from None
                    bumped = True
                    # The ledger update may have waited on another writer's
                    # lock file. Re-check stop/close/limits only after every
                    # wait has finished and immediately before the transport.
                    if self._is_closing() or not self.is_open():
                        raise EgressBlocked("egress_closed")
                    if callable(post_wait_check):
                        post_wait_check()
                    elif callable(pre_send):
                        pre_send()
                    committed = True
                    yield reservation_id
                except BaseException:
                    if bumped and not committed:
                        try:
                            self._rollback_outbound()
                        except Exception:
                            pass
                    raise
        except BaseException:
            if reservation_id is not None and not committed:
                try:
                    self.budget.release(reservation_id)
                except Exception:
                    pass
            raise


class RiskGuard:
    """Daily limit, round cooldown and a risk wall, with monotonic hit counters."""

    def __init__(self, context: WorkspaceContext) -> None:
        self.state = owned_state_store(context, context.base_dir / "run" / "risk.json")

    def configure(self, *, daily_limit: int = 100, cooldown_s: int = 0) -> None:
        def mutate(data: dict) -> dict:
            data["daily_limit"] = int(daily_limit)
            data["cooldown_s"] = int(cooldown_s)
            return data

        try:
            self.state.update(mutate)
        except (StateError, WorkspaceError):
            raise GateError("risk_state_abnormal") from None

    def _read(self) -> dict:
        return self.state.read()

    def _inspect_valid(self) -> tuple[bool, dict]:
        try:
            probe = self.state.inspect()
        except (StateError, WorkspaceError, OSError):
            return False, {}
        if not probe["valid"]:
            return False, {}
        return self._normalize_valid(probe["data"])

    @staticmethod
    def _normalize_valid(raw) -> tuple[bool, dict]:
        if not isinstance(raw, dict):
            return False, {}
        data = dict(raw)
        for key, value in RISK_DEFAULTS.items():
            data.setdefault(key, value)
        # Expected scalar types must be sane; a malformed stored value blocks
        # the gate instead of letting a comparison raise or pass silently.
        for key in ("daily_limit", "cooldown_s", "rounds_today", "risk_hits"):
            value = data.get(key, 0)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return False, {}
        if "wall" in data and not isinstance(data.get("wall"), bool):
            return False, {}
        if data.get("wall_reason") is not None and not isinstance(data.get("wall_reason"), str):
            return False, {}
        if data.get("day") is not None:
            day_value = data.get("day")
            if not isinstance(day_value, str) or not re.fullmatch(
                r"\d{4}-\d{2}-\d{2}", day_value
            ):
                return False, {}
            try:
                date.fromisoformat(day_value)
            except ValueError:
                return False, {}
        if data.get("resumed_by") is not None and not isinstance(data.get("resumed_by"), str):
            return False, {}
        if data.get("resumed_at") is not None and not isinstance(data.get("resumed_at"), str):
            return False, {}
        if data.get("resumed_at") not in (None, ""):
            try:
                _as_datetime(data["resumed_at"])
            except (TypeError, ValueError):
                return False, {}
        if data.get("last_round_at") not in (None, ""):
            try:
                _as_datetime(data["last_round_at"])
            except (TypeError, ValueError):
                return False, {}
        return True, data

    def _blocked_reason(self, moment: datetime, data: dict) -> str | None:
        if data.get("wall"):
            return "wall"
        day = moment.date().isoformat()
        if data.get("day") == day and int(data.get("rounds_today", 0)) >= int(
            data.get("daily_limit", 10**9)
        ):
            return "daily_limit"
        last = data.get("last_round_at")
        cooldown = int(data.get("cooldown_s", 0))
        if last and cooldown > 0:
            try:
                if moment - _as_datetime(last) < timedelta(seconds=cooldown):
                    return "cooldown"
            except (TypeError, ValueError):
                return "state_abnormal"
        return None

    def status(self, now=None) -> dict:
        """Read-only, fail-closed breaker view with the current block reason."""
        moment = _as_datetime(now if now is not None else datetime.now().astimezone())
        valid, data = self._inspect_valid()
        if not valid:
            return {
                "status": "abnormal",
                "tripped": True,
                "walled": True,
                "wall": True,
                "wall_reason": "state_abnormal",
                "risk_hits": 0,
                "daily_limit": RISK_DEFAULTS["daily_limit"],
                "cooldown_s": RISK_DEFAULTS["cooldown_s"],
                "rounds_today": 0,
                "day": None,
                "last_round_at": None,
                "can_start_round": False,
                "blocked_reason": "state_abnormal",
                "abnormal": True,
                "can_resume": False,
            }
        walled = bool(data.get("wall"))
        reason = self._blocked_reason(moment, data)
        return {
            "status": "open" if walled else ("blocked" if reason else "closed"),
            "tripped": walled,
            "walled": walled,
            "wall": walled,
            "wall_reason": data.get("wall_reason") if walled else None,
            "last_wall_reason": data.get("wall_reason"),
            "risk_hits": int(data.get("risk_hits", 0)),
            "daily_limit": int(data.get("daily_limit", RISK_DEFAULTS["daily_limit"])),
            "cooldown_s": int(data.get("cooldown_s", RISK_DEFAULTS["cooldown_s"])),
            "rounds_today": int(data.get("rounds_today", 0)),
            "day": data.get("day"),
            "last_round_at": data.get("last_round_at"),
            "can_start_round": reason is None,
            "blocked_reason": reason,
            "abnormal": False,
            "can_resume": walled,
            "resumed_at": data.get("resumed_at"),
            "resumed_by": data.get("resumed_by"),
        }

    def manual_resume(self, *, actor) -> dict:
        """Clear only the risk wall on an explicit human action.

        Daily quota, cooldown, the day's round counter and the monotonic risk
        hit count are preserved exactly. An abnormal stored state is refused
        rather than overwritten.
        """
        if actor != "human":
            raise GateError("human_actor_required")
        changed = False

        class _NoChange(Exception):
            pass

        def mutate(data: dict) -> dict:
            nonlocal changed
            valid, normalized = self._normalize_valid(data)
            if not valid:
                raise GateError("risk_state_abnormal")
            # Validate inside the same atomic update as the wall clear, then
            # mutate only the wall and audit markers so every other stored
            # field stays byte-for-byte semantically intact.
            if not normalized.get("wall"):
                raise _NoChange()
            changed = True
            data["wall"] = False
            data["resumed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            data["resumed_by"] = "human"
            return data

        try:
            self.state.update(mutate, strict=True)
        except _NoChange:
            changed = False
        except (StateError, WorkspaceError):
            raise GateError("risk_state_abnormal") from None
        return {"changed": changed, "risk": self.status()}

    def can_start_round(self, now) -> bool:
        moment = _as_datetime(now)
        valid, data = self._inspect_valid()
        if not valid:
            return False
        return self._blocked_reason(moment, data) is None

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

        try:
            self.state.update(mutate)
        except (StateError, WorkspaceError):
            raise GateError("risk_state_abnormal") from None

    def mark_wall(self, reason: str = "") -> None:
        def mutate(data: dict) -> dict:
            data["wall"] = True
            data["wall_reason"] = reason
            data["risk_hits"] = int(data.get("risk_hits", 0)) + 1
            return data

        try:
            self.state.update(mutate)
        except (StateError, WorkspaceError):
            raise GateError("risk_state_abnormal") from None

    def walled(self) -> bool:
        valid, data = self._inspect_valid()
        return (not valid) or bool(data.get("wall"))

    def risk_hits(self) -> int:
        valid, data = self._inspect_valid()
        return int(data.get("risk_hits", 0)) if valid else 0

    def rounds_today(self) -> int:
        valid, data = self._inspect_valid()
        return int(data.get("rounds_today", 0)) if valid else 0


def _as_datetime(now) -> datetime:
    if isinstance(now, datetime):
        return now
    if isinstance(now, str):
        return datetime.fromisoformat(now)
    raise TypeError("now_must_be_a_datetime_or_iso_string")


class RunGuard:
    """Environmental vs repeated failure handling with pause and stop.

    Two different questions, two different counters:

    * ``same_error_streak`` counts an unbroken run of one error code and drives
      the same-error pause. A different code resets it to one, so an alternating
      ``errA``/``errB`` feed is a wobbling service, not one repeating fault.
    * ``consecutive_failures`` counts every consecutive failure whatever its code
      and drives the batch stop at ``retry_limit``.
    """

    def __init__(self, context: WorkspaceContext) -> None:
        self.state = owned_state_store(
            context, context.base_dir / "run" / "run_guard.json"
        )
        self.state.update(_seed_missing(**RUN_DEFAULTS))

    def configure(
        self,
        *,
        pause_threshold: int | None = None,
        retry_limit: int = 5,
        repeat_limit: int | None = None,
    ) -> None:
        threshold = repeat_limit if repeat_limit is not None else (3 if pause_threshold is None else pause_threshold)

        def mutate(data: dict) -> dict:
            data["pause_threshold"] = int(threshold)
            data["repeat_limit"] = int(threshold)
            data["retry_limit"] = int(retry_limit)
            return data

        self.state.update(mutate)

    def on_failure(self, error_kind: str, *, environmental: bool = False) -> dict:
        def mutate(data: dict) -> dict:
            if environmental:
                data["environmental_failures"] = int(data.get("environmental_failures", 0)) + 1
                return data
            kind = str(error_kind)
            legacy = data.setdefault("consecutive", {})
            legacy[kind] = int(legacy.get(kind, 0)) + 1
            data["last_error"] = kind
            if data.get("last_error_code") == kind:
                data["same_error_streak"] = int(data.get("same_error_streak", 0)) + 1
            else:
                data["last_error_code"] = kind
                data["same_error_streak"] = 1
            threshold = int(
                data.get("repeat_limit")
                or data.get("pause_threshold")
                or RUN_DEFAULTS["repeat_limit"]
            )
            if data["same_error_streak"] >= max(1, threshold):
                data["paused"] = True
            total = int(data.get("total_failures", 0)) + 1
            data["total_failures"] = total
            data["consecutive_failures"] = total
            if total >= int(data.get("retry_limit") or RUN_DEFAULTS["retry_limit"]):
                data["stopped"] = True
            return data

        return self.state.update(mutate)

    def on_success(self) -> None:
        def mutate(data: dict) -> dict:
            data["consecutive"] = {}
            data["total_failures"] = 0
            data["consecutive_failures"] = 0
            data["same_error_streak"] = 0
            data["last_error_code"] = None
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
        """Consecutive (non-environmental) failures since the last success."""
        return int(self.state.read().get("total_failures", 0))

    def consecutive_failures(self) -> int:
        return self.total_failures()

    def same_error_streak(self) -> int:
        return int(self.state.read().get("same_error_streak", 0))
