"""1C rework, part 1: ledger, state store and gate regressions.

These cases reproduce the four gate-family blockers found against ``5171c99``:

1. a settled reservation was never subtracted from ``available``, so a caller
   could re-reserve the whole budget forever;
2. concurrent writers on one state file raced ``read()`` against ``os.replace``
   and leaked a reservation when counting the outbound failed;
3. rebuilding a guard re-applied the default thresholds over the persisted ones;
4. alternating error codes were summed per code and tripped the same-error pause.
"""

from __future__ import annotations

import threading
from datetime import datetime

import pytest

from c_harness import open_workspace
from deepsale.gates import BudgetExceeded, EgressGate, RiskGuard, RunGuard
from deepsale.state import StateStore

NOW = datetime.fromisoformat("2026-12-13T09:00:00+08:00")


# --- blocker 1: a settled amount stays spent -------------------------------


def test_settled_amount_is_no_longer_available(tmp_path) -> None:
    context = open_workspace(tmp_path / "budget-settle", "client_alpha")
    gate = EgressGate(context)
    gate.budget.set_budget(10)
    gate.open()

    reservation = gate.check(paid=True, amount=6)
    assert gate.budget.settle(reservation) == 6
    assert gate.budget.snapshot() == {"budget": 10, "reserved": 0, "spent": 6, "available": 4}

    # Neither reservation may pass: the money is already spent.
    for amount in (5, 8):
        with pytest.raises(BudgetExceeded):
            gate.check(paid=True, amount=amount)
    assert gate.outbound_count() == 1
    assert gate.budget.snapshot() == {"budget": 10, "reserved": 0, "spent": 6, "available": 4}

    # What is left over is still spendable, exactly once.
    gate.check(paid=True, amount=4)
    with pytest.raises(BudgetExceeded):
        gate.check(paid=True, amount=1)
    assert gate.outbound_count() == 2


def test_release_returns_the_reservation_without_spending_it(tmp_path) -> None:
    context = open_workspace(tmp_path / "budget-release", "client_alpha")
    ledger = EgressGate(context).budget
    ledger.set_budget(10)

    reservation = ledger.reserve(4)
    assert ledger.snapshot()["available"] == 6
    assert ledger.release(reservation) == 4
    snapshot = ledger.snapshot()
    assert snapshot["reserved"] == 0
    assert snapshot["spent"] == 0
    assert snapshot["available"] == 10

    # Releasing the same reservation twice is a no-op, never a refund.
    assert ledger.release(reservation) == 0
    assert ledger.snapshot()["available"] == 10
    # Releasing something that was never reserved is inert too.
    assert ledger.release("never-reserved") == 0


def _race(threads_count: int, action) -> tuple[list[str], list[str], list[BaseException]]:
    """Run ``action`` once per thread behind one barrier and collect the outcome."""
    done: list[str] = []
    refused: list[str] = []
    crashed: list[BaseException] = []
    start = threading.Barrier(threads_count)

    def run() -> None:
        try:
            start.wait(timeout=30)
            done.append(action())
        except BudgetExceeded:
            refused.append("budget_exceeded")
        except BaseException as error:  # noqa: BLE001 - recorded, never swallowed
            crashed.append(error)

    workers = [threading.Thread(target=run) for _ in range(threads_count)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=60)
        assert not worker.is_alive()
    return done, refused, crashed


def test_twenty_threads_cannot_overspend_or_leak_budget(tmp_path) -> None:
    context = open_workspace(tmp_path / "budget-race", "client_alpha")
    seed = EgressGate(context)
    seed.budget.set_budget(10)
    seed.open()

    # Wave 1: twenty independent gates (each with its own StateStore instance,
    # all pointing at one file) race for ten units of budget.
    def reserve_one() -> str:
        return EgressGate(context).check(paid=True, amount=1)

    reserved, refused, crashed = _race(20, reserve_one)
    assert crashed == []
    assert len(reserved) == 10, reserved
    assert len(refused) == 10

    # Every reservation is settled: the money is spent and stays spent.
    ledger = EgressGate(context).budget
    for reservation in reserved:
        assert ledger.settle(reservation) == 1
    snapshot = ledger.snapshot()
    assert snapshot == {"budget": 10, "reserved": 0, "spent": 10, "available": 0}

    # Wave 2: the same twenty threads now race for a budget that is gone.
    reserved_again, refused_again, crashed_again = _race(20, reserve_one)
    assert crashed_again == []
    assert reserved_again == []
    assert len(refused_again) == 20

    final = EgressGate(context)
    snapshot = final.budget.snapshot()
    assert snapshot["spent"] + snapshot["reserved"] <= snapshot["budget"]
    assert snapshot == {"budget": 10, "reserved": 0, "spent": 10, "available": 0}
    # One outbound is counted per successful reservation and never for a refusal.
    assert final.outbound_count() == len(reserved)


# --- blocker 2: one lock per file, parents created, no leaked reservation ---


def test_state_store_creates_its_parent_run_directory(tmp_path) -> None:
    path = tmp_path / "fresh" / "run" / "budget.json"
    store = StateStore(path)
    store.update(lambda data: {**data, "n": 1})
    assert store.read() == {"n": 1}


def test_state_store_shares_one_lock_per_normalised_path(tmp_path) -> None:
    path = tmp_path / "nested" / "run" / "budget.json"
    path.parent.mkdir(parents=True)
    first = StateStore(path)
    # A second spelling of the same file must not get its own lock.
    alias = StateStore(path.parent / ".." / "run" / path.name)
    assert alias.path != first.path
    assert alias._lock is first._lock


def test_egress_gate_releases_the_reservation_when_counting_fails(tmp_path, monkeypatch) -> None:
    context = open_workspace(tmp_path / "egress-rollback", "client_alpha")
    gate = EgressGate(context)
    gate.budget.set_budget(10)
    gate.open()

    def explode(_mutate):
        raise OSError("simulated ledger failure")

    monkeypatch.setattr(gate.ledger, "update", explode)
    with pytest.raises(OSError):
        gate.check(paid=True, amount=5)

    snapshot = gate.budget.snapshot()
    assert snapshot["reserved"] == 0
    assert snapshot["spent"] == 0
    assert snapshot["available"] == 10

    # The budget is usable again once the ledger recovers.
    monkeypatch.undo()
    gate.check(paid=True, amount=5)
    assert gate.budget.snapshot()["available"] == 5


# --- blocker 3: a restart must not re-apply the defaults -------------------


def test_risk_guard_keeps_persisted_limits_across_a_restart(tmp_path) -> None:
    context = open_workspace(tmp_path / "risk-restart", "client_alpha")
    guard = RiskGuard(context)
    guard.configure(daily_limit=1, cooldown_s=3600)
    guard.record_round(NOW)

    reopened = RiskGuard(context)
    stored = reopened.state.read()
    assert stored["daily_limit"] == 1
    assert stored["cooldown_s"] == 3600
    assert reopened.can_start_round(NOW) is False
    assert reopened.rounds_today() == 1


def test_run_guard_keeps_persisted_thresholds_across_a_restart(tmp_path) -> None:
    context = open_workspace(tmp_path / "run-restart", "client_alpha")
    guard = RunGuard(context)
    guard.configure(pause_threshold=2, retry_limit=9)

    reopened = RunGuard(context)
    stored = reopened.state.read()
    assert stored["pause_threshold"] == 2
    assert stored["retry_limit"] == 9
    reopened.on_failure("network_down")
    reopened.on_failure("network_down")
    assert reopened.is_paused() is True
    assert reopened.is_stopped() is False


# --- blocker 4: alternating codes are not one repeated error ---------------


def test_run_guard_alternating_error_codes_do_not_trip_the_pause(tmp_path) -> None:
    context = open_workspace(tmp_path / "alternating", "client_alpha")
    guard = RunGuard(context)
    guard.configure(repeat_limit=3, retry_limit=8)

    for kind in ("errA", "errB", "errA", "errB", "errA"):
        guard.on_failure(kind)
    assert guard.is_paused() is False
    assert guard.is_stopped() is False
    assert guard.state.read()["same_error_streak"] == 1
    assert guard.state.read()["consecutive_failures"] == 5

    # Only an unbroken run of the same code reaches the same-error pause.
    guard.on_failure("errA")
    guard.on_failure("errA")
    assert guard.is_paused() is True
    assert guard.is_stopped() is False
    assert guard.state.read()["same_error_streak"] == 3

    # The batch stop counts every consecutive failure, whichever code.
    guard.on_failure("errA")
    assert guard.is_stopped() is True
    assert guard.total_failures() == 8


def test_run_guard_repeated_same_code_still_pauses_and_success_clears_it(tmp_path) -> None:
    context = open_workspace(tmp_path / "same-code", "client_alpha")
    guard = RunGuard(context)
    guard.configure(pause_threshold=3, retry_limit=99)

    for _ in range(3):
        guard.on_failure("network_down")
    assert guard.is_paused() is True

    guard.on_success()
    assert guard.is_paused() is False
    assert guard.total_failures() == 0
    assert guard.state.read()["same_error_streak"] == 0
