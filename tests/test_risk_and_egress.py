"""1C gates and ledger: egress, budget, risk, run guard and note ledger."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta

import pytest

from c_harness import open_workspace
from deepsale.gates import (
    BudgetExceeded,
    EgressBlocked,
    EgressGate,
    RiskGuard,
    RunGuard,
)
from deepsale.ledger import NoteLedger

NOW = datetime.fromisoformat("2026-12-13T09:00:00+08:00")


def test_egress_gate_is_fail_closed_by_default(tmp_path) -> None:
    context = open_workspace(tmp_path / "egress", "client_alpha")
    gate = EgressGate(context)
    with pytest.raises(EgressBlocked):
        gate.check()
    assert gate.outbound_count() == 0
    gate.open()
    gate.check()
    assert gate.outbound_count() == 1


def test_paid_budget_reserves_atomically_and_reconciles_after_restart(tmp_path) -> None:
    context = open_workspace(tmp_path / "budget", "client_alpha")
    gate = EgressGate(context)
    gate.budget.set_budget(10)
    gate.open()
    token = gate.check(paid=True, amount=6)
    assert token is not None
    assert gate.budget.snapshot() == {"budget": 10, "reserved": 6, "spent": 0, "available": 4}

    # Reopen (restart): the reservation is still accounted for.
    reopened = EgressGate(context)
    assert reopened.budget.snapshot()["reserved"] == 6
    assert reopened.budget.snapshot()["available"] == 4
    settled = reopened.budget.settle(token)
    assert settled == 6
    # The settled amount is spent: it is gone from the available balance even
    # though no reservation is outstanding any more.
    assert reopened.budget.snapshot() == {"budget": 10, "reserved": 0, "spent": 6, "available": 4}
    with pytest.raises(BudgetExceeded):
        gate.check(paid=True, amount=5)
    with pytest.raises(BudgetExceeded):
        gate.check(paid=True, amount=8)
    assert gate.outbound_count() == 1


def test_paid_budget_shortfall_blocks_before_any_outbound(tmp_path) -> None:
    context = open_workspace(tmp_path / "shortfall", "client_alpha")
    gate = EgressGate(context)
    gate.budget.set_budget(5)
    gate.open()
    with pytest.raises(BudgetExceeded):
        gate.check(paid=True, amount=0)
    with pytest.raises(BudgetExceeded):
        gate.check(paid=True, amount=6)
    assert gate.outbound_count() == 0
    gate.check(paid=True, amount=3)
    with pytest.raises(BudgetExceeded):
        gate.check(paid=True, amount=3)
    assert gate.outbound_count() == 1


def test_risk_guard_daily_limit_cooldown_and_wall(tmp_path) -> None:
    context = open_workspace(tmp_path / "risk", "client_alpha")
    guard = RiskGuard(context)
    guard.configure(daily_limit=2, cooldown_s=0)
    assert guard.can_start_round(NOW) is True
    guard.record_round(NOW)
    guard.record_round(NOW)
    assert guard.can_start_round(NOW) is False
    assert guard.can_start_round(NOW + timedelta(days=1)) is True

    cooldown = RiskGuard(context)
    cooldown.configure(daily_limit=100, cooldown_s=3600)
    cooldown.record_round(NOW)
    assert cooldown.can_start_round(NOW) is False
    assert cooldown.can_start_round(NOW + timedelta(seconds=3601)) is True

    cooldown.mark_wall("simulated risk hit")
    assert cooldown.walled() is True
    assert cooldown.can_start_round(NOW + timedelta(days=2)) is False


def test_risk_hits_never_reset_on_restart_or_concurrent_writes(tmp_path) -> None:
    context = open_workspace(tmp_path / "risk-hits", "client_alpha")
    guard = RiskGuard(context)
    guard.mark_wall("first")
    assert guard.risk_hits() == 1

    # Concurrent writers share the same atomic ledger; none may clobber the count.
    errors: list[str] = []

    def hit() -> None:
        try:
            guard.mark_wall("concurrent")
        except BaseException as error:  # noqa: BLE001 - recorded, not swallowed
            errors.append(repr(error))

    threads = [threading.Thread(target=hit) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []

    # Restart: the wall and the monotonic hit count both survive.
    reopened = RiskGuard(context)
    assert reopened.walled() is True
    assert reopened.risk_hits() == 9


def test_run_guard_separates_environmental_failures_and_stops_at_limit(tmp_path) -> None:
    context = open_workspace(tmp_path / "run-guard", "client_alpha")
    guard = RunGuard(context)
    guard.configure(pause_threshold=3, retry_limit=4)
    for _ in range(3):
        guard.on_failure("network_down")
    assert guard.is_paused() is True
    assert guard.is_stopped() is False
    guard.on_failure("network_down")
    assert guard.is_stopped() is True

    other = open_workspace(tmp_path / "run-guard-env", "client_beta")
    environment = RunGuard(other)
    environment.configure(pause_threshold=3, retry_limit=4)
    environment.on_failure("service_restart", environmental=True)
    assert environment.is_paused() is False
    assert environment.is_stopped() is False
    assert environment.environmental_failures() == 1


def test_note_ledger_read_cooldown_and_invalidation(tmp_path) -> None:
    context = open_workspace(tmp_path / "notes", "client_alpha")
    ledger = NoteLedger(context)
    assert ledger.should_skip("s1", NOW) is False
    ledger.mark_read("s1", NOW, ttl_s=3600)
    assert ledger.should_skip("s1", NOW) is True
    assert ledger.should_skip("s1", NOW + timedelta(seconds=3601)) is False

    ledger.mark_failed("s2", NOW, cooldown_s=600)
    assert ledger.should_skip("s2", NOW) is True
    assert ledger.should_skip("s2", NOW + timedelta(seconds=601)) is False

    ledger.invalidate("s3")
    assert ledger.should_skip("s3", NOW) is True
    assert ledger.should_skip("s3", NOW + timedelta(days=10)) is True


def test_manual_timed_and_retry_share_the_same_gate(tmp_path) -> None:
    context = open_workspace(tmp_path / "shared-gate", "client_alpha")
    guard = RiskGuard(context)
    guard.configure(daily_limit=1, cooldown_s=0)

    def run_round(entry: str) -> str:
        if not guard.can_start_round(NOW):
            return "blocked"
        guard.record_round(NOW)
        return "ran:%s" % entry

    assert run_round("manual") == "ran:manual"
    assert run_round("timed") == "blocked"
    assert run_round("retry") == "blocked"


def test_gates_are_physically_isolated_per_client(tmp_path) -> None:
    root = tmp_path / "clients"
    alpha = open_workspace(root, "client_alpha")
    beta = open_workspace(root, "client_beta")

    alpha_gate = EgressGate(alpha)
    alpha_gate.open()
    alpha_gate.check()
    beta_gate = EgressGate(beta)
    assert beta_gate.is_open() is False
    with pytest.raises(EgressBlocked):
        beta_gate.check()
    assert alpha_gate.outbound_count() == 1
    assert beta_gate.outbound_count() == 0

    alpha_risk = RiskGuard(alpha)
    alpha_risk.mark_wall("alpha wall")
    beta_risk = RiskGuard(beta)
    assert beta_risk.walled() is False
    assert beta_risk.risk_hits() == 0
