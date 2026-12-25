"""Phase 2C-2: workspace scheduler, adaptive BSK pacing and bounded rejudge."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from deepsale import drivers as drivers_module
from deepsale import query_planner
from deepsale import rejudge as rejudge_module
from deepsale import runs as runs_module
from deepsale import scheduler as scheduler_module
from deepsale import service as service_module
from deepsale import source_runs
from deepsale.drivers import xhs_bsk as bsk
from deepsale.env_guard import EnvironmentGuard
from deepsale.gates import EgressGate, RiskGuard
from deepsale.service import ApiError
from deepsale.store import Store
from deepsale.workspace import WorkspaceContext
from p2a_harness import (
    pending_leads,
    raw,
    rows,
    run_sample,
    scalar,
    settings,
    start_agency,
    start_single,
    wait_run,
)
from p2b_harness import (
    AUTHOR_A,
    NOTE_A,
    FakeBsk,
    FakeLLM,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
)


def _t0() -> datetime:
    return datetime(2026, 3, 1, 0, 0, 0, tzinfo=timezone(timedelta(hours=8)))


class Clock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value

    def advance(self, **kwargs) -> datetime:
        self.value = self.value + timedelta(**kwargs)
        return self.value


def _context(root, *, client="default", mode="self-hosted", clients=()) -> WorkspaceContext:
    return WorkspaceContext.open(
        Path(root) / "inst",
        mode=mode,
        clients=tuple(clients),
        client=client,
        create=True,
    )


def _rule_payload(**overrides) -> dict:
    payload = {
        "pack": {"name": "design", "version": "1.0.0"},
        "source": "bsk",
        "schedule_type": "every_1h",
        "name": "hourly design",
        "goal": "设计需求",
        "city": "上海",
    }
    payload.update(overrides)
    return payload


class RecordingRunner:
    def __init__(self, status="completed", run_id="run-0123456789ab") -> None:
        self.calls: list[dict] = []
        self.status = status
        self.run_id = run_id

    def __call__(self, rule, stop_event=None):
        self.calls.append(dict(rule))
        return {"status": self.status, "run_id": self.run_id}


def _write_bsk_secrets(context, home, *, extra=None, max_total_loads=10, min_interval="0"):
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(
                home,
                max_total_loads=max_total_loads,
                min_interval=min_interval,
                extra=extra,
            )
        )
        + "\n",
        encoding="utf-8",
    )


def _bsk_workspace(root, *, extra=None, max_total_loads=None, min_interval="0"):
    context = _context(root)
    home = make_bsk_home(Path(root))
    _write_bsk_secrets(
        context,
        home,
        extra=extra,
        max_total_loads=max_total_loads,
        min_interval=min_interval,
    )
    return context, home


def _write_usage(context, **fields) -> None:
    payload = {
        "loads": 0,
        "last_batch_at": None,
        "read_notes": {},
        "session": None,
        "login_status": "not_checked",
    }
    payload.update(fields)
    path = context.base_dir / "run" / "bsk_usage.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _usage_file(context) -> dict:
    return json.loads(
        (context.base_dir / "run" / "bsk_usage.json").read_text(encoding="utf-8")
    )


# ---------------------------------------------------------------------------
# 1. Zero host-level Windows task registration and workspace-only persistence
# ---------------------------------------------------------------------------

def test_2c_scheduler_zero_host_windows_task_and_workspace_state(tmp_path, monkeypatch) -> None:
    source = Path(scheduler_module.__file__).read_text(encoding="utf-8")
    for forbidden in (
        "schtasks",
        "taskschd",
        "TaskScheduler",
        "winreg",
        "crontab",
        "subprocess",
        "os.system",
        "os.startfile",
    ):
        assert forbidden not in source
    context = _context(tmp_path / "host")
    before = {
        p.relative_to(context.base_dir).as_posix()
        for p in context.base_dir.rglob("*")
        if p.is_file()
    }
    clock = Clock(_t0())
    scheduler = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=RecordingRunner()
    )
    rule = scheduler.create_rule(_rule_payload())
    scheduler.trigger_rule(rule["id"])
    path = context.base_dir / "schedules" / "schedules.json"
    assert scheduler._store.path == path
    assert os.path.normcase(str(context.require_owned(path))) == os.path.normcase(
        str(path)
    )
    after = {
        p.relative_to(context.base_dir).as_posix()
        for p in context.base_dir.rglob("*")
        if p.is_file()
    }
    assert after - before == {"schedules/schedules.json"}
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["rules"][0]["id"] == rule["id"]
    assert "schtasks" not in path.read_text(encoding="utf-8").lower()
    # No Windows task command is ever spawned even if a host command runner exists.
    import subprocess

    def blocked(*args, **kwargs):
        raise AssertionError("host process spawned by scheduler")

    monkeypatch.setattr(subprocess, "Popen", blocked)
    monkeypatch.setattr(subprocess, "run", blocked)
    scheduler.tick(_t0() + timedelta(hours=1))
    assert len(scheduler.list_rules()) == 1


# ---------------------------------------------------------------------------
# 2. Four cadences, explicit timezones and immediate trigger
# ---------------------------------------------------------------------------

def test_2c_four_cadences_timezone_trigger_and_validation(tmp_path) -> None:
    context = _context(tmp_path / "cadence")
    clock = Clock(_t0())
    runner = RecordingRunner()
    scheduler = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=runner
    )
    hourly = scheduler.create_rule(_rule_payload(schedule_type="every_1h"))
    assert hourly["next_run_at"] == "2026-03-01T01:00:00+08:00"
    two_hourly = scheduler.create_rule(_rule_payload(schedule_type="every_2h"))
    assert two_hourly["next_run_at"] == "2026-03-01T02:00:00+08:00"
    daily_utc = scheduler.create_rule(
        _rule_payload(
            schedule_type="daily",
            time="09:30",
            timezone="Z",
        )
    )
    assert daily_utc["timezone"] == "+00:00"
    assert daily_utc["next_run_at"] == "2026-03-01T09:30:00+00:00"
    daily_offset = scheduler.create_rule(
        _rule_payload(
            schedule_type="daily",
            time="09:30",
            timezone="-05:30",
        )
    )
    assert daily_offset["timezone"] == "-05:30"
    assert daily_offset["next_run_at"] == "2026-03-01T09:30:00-05:30"
    once = scheduler.create_rule(
        _rule_payload(
            schedule_type="once",
            run_at="2026-03-01T03:00:00+08:00",
        )
    )
    assert once["next_run_at"] == "2026-03-01T03:00:00+08:00"

    # Immediate manual trigger runs now without shifting a future repeating rule.
    triggered = scheduler.trigger_rule(hourly["id"])
    assert triggered["triggered"] is True
    assert triggered["status"] == "completed"
    assert [c["id"] for c in runner.calls] == [hourly["id"]]
    refreshed_hourly = scheduler.get_rule(hourly["id"])
    assert refreshed_hourly["next_run_at"] == "2026-03-01T01:00:00+08:00"
    assert refreshed_hourly["last_run_id"] == "run-0123456789ab"

    clock.value = _t0() + timedelta(hours=1)
    summary = scheduler.tick()
    statuses = {item["rule_id"]: item["status"] for item in summary["processed"]}
    assert statuses == {hourly["id"]: "completed"}
    assert scheduler.get_rule(hourly["id"])["next_run_at"] == "2026-03-01T02:00:00+08:00"

    clock.value = _t0() + timedelta(hours=2)
    summary = scheduler.tick()
    statuses = {item["rule_id"]: item["status"] for item in summary["processed"]}
    assert statuses[two_hourly["id"]] == "completed"
    assert statuses[hourly["id"]] == "completed"
    assert scheduler.get_rule(two_hourly["id"])["next_run_at"] == "2026-03-01T04:00:00+08:00"

    clock.value = _t0() + timedelta(hours=3)
    summary = scheduler.tick()
    statuses = {item["rule_id"]: item["status"] for item in summary["processed"]}
    assert statuses[once["id"]] == "completed"
    assert statuses[hourly["id"]] == "completed"
    closed_once = scheduler.get_rule(once["id"])
    assert closed_once["enabled"] is False
    assert closed_once["completed"] is True
    assert closed_once["next_run_at"] is None

    # Daily uses the rule's explicit timezone and advances one local day.
    clock.value = datetime(2026, 3, 1, 9, 30, 0, tzinfo=timezone.utc)
    summary = scheduler.tick()
    assert any(item["rule_id"] == daily_utc["id"] for item in summary["processed"])
    assert scheduler.get_rule(daily_utc["id"])["next_run_at"] == "2026-03-02T09:30:00+00:00"
    # A completed once rule never fires again even after more time passes.
    clock.value = _t0() + timedelta(days=2)
    scheduler.tick()
    assert len([c for c in runner.calls if c["id"] == once["id"]]) == 1

    # Validation: strict whitelist, tz, time, pack, options and paid-source gate.
    with pytest.raises(scheduler_module.ScheduleValidationError):
        scheduler.create_rule(_rule_payload(evil="1"))
    with pytest.raises(scheduler_module.ScheduleValidationError):
        scheduler.create_rule(_rule_payload(timezone="+25:00"))
    with pytest.raises(scheduler_module.ScheduleValidationError):
        scheduler.create_rule(_rule_payload(timezone="Asia/Shanghai"))
    with pytest.raises(scheduler_module.ScheduleValidationError):
        scheduler.create_rule(_rule_payload(schedule_type="daily", time="25:00"))
    with pytest.raises(scheduler_module.ScheduleValidationError):
        scheduler.create_rule(_rule_payload(schedule_type="once"))
    with pytest.raises(scheduler_module.ScheduleValidationError):
        scheduler.create_rule(
            _rule_payload(pack={"name": "design"})
        )
    with pytest.raises(scheduler_module.ScheduleValidationError):
        scheduler.create_rule(_rule_payload(options={"unknown": 1}))
    with pytest.raises(scheduler_module.ScheduleBlocked) as paid_closed:
        scheduler.create_rule(_rule_payload(source="tikhub"))
    assert paid_closed.value.reason == "paid_source_not_enabled"
    gate = EgressGate(context)
    gate.open()
    with pytest.raises(scheduler_module.ScheduleBlocked) as paid_budget:
        scheduler.create_rule(_rule_payload(source="tikhub"))
    assert paid_budget.value.reason == "paid_source_budget_required"
    gate.budget.set_budget(3)
    paid_rule = scheduler.create_rule(_rule_payload(source="tikhub"))
    assert paid_rule["source"] == "tikhub"
    # Closing the gate later fails closed at due time with zero runner calls.
    gate.close()
    clock.value = datetime.fromisoformat(paid_rule["next_run_at"])
    before = len(runner.calls)
    scheduler.tick()
    assert scheduler.get_rule(paid_rule["id"])["last_status"] == "skipped_paid_source_closed"
    assert not any(call["id"] == paid_rule["id"] for call in runner.calls[before:])


def test_2c_update_rule_cadence_switch_clears_inapplicable_fields(tmp_path) -> None:
    context = _context(tmp_path / "switch")
    clock = Clock(_t0())
    scheduler = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=RecordingRunner()
    )
    daily = scheduler.create_rule(
        _rule_payload(schedule_type="daily", time="09:30")
    )
    switched = scheduler.update_rule(daily["id"], {"schedule_type": "every_1h"})
    assert switched["schedule_type"] == "every_1h"
    assert switched["type"] == "every_1h"
    assert switched["time"] is None
    assert switched["run_at"] is None
    assert switched["next_run_at"] == "2026-03-01T01:00:00+08:00"
    once = scheduler.create_rule(
        _rule_payload(
            schedule_type="once",
            run_at="2026-03-01T03:00:00+08:00",
        )
    )
    switched_once = scheduler.update_rule(once["id"], {"type": "every_2h"})
    assert switched_once["schedule_type"] == "every_2h"
    assert switched_once["time"] is None
    assert switched_once["run_at"] is None
    assert switched_once["next_run_at"] == "2026-03-01T02:00:00+08:00"
    # Switching to daily still requires the applicable time explicitly.
    with pytest.raises(scheduler_module.ScheduleValidationError):
        scheduler.update_rule(once["id"], {"schedule_type": "daily"})
    # Explicitly switching to once still requires run_at.
    with pytest.raises(scheduler_module.ScheduleValidationError):
        scheduler.update_rule(once["id"], {"schedule_type": "once"})


def test_2c_future_once_trigger_busy_keeps_schedule(tmp_path) -> None:
    context = _context(tmp_path / "once-busy")
    clock = Clock(_t0())
    runner = RecordingRunner()
    scheduler = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=runner
    )
    once = scheduler.create_rule(
        _rule_payload(
            schedule_type="once",
            run_at="2026-03-01T03:00:00+08:00",
        )
    )
    original_next = once["next_run_at"]
    assert scheduler._trigger_lock.acquire(blocking=False) is True
    try:
        result = scheduler.trigger_rule(once["id"])
        assert result["status"] == "skipped_busy"
        assert result["triggered"] is False
        unchanged = scheduler.get_rule(once["id"])
        assert unchanged["next_run_at"] == original_next
        assert unchanged["run_at"] == "2026-03-01T03:00:00+08:00"
        assert unchanged["enabled"] is True
        assert unchanged["completed"] is False
        assert unchanged["last_status"] == "skipped_busy"
        assert runner.calls == []
        # Due tick busy still defers a once rule to now + 60s as before.
        clock.value = datetime.fromisoformat(original_next)
        summary = scheduler.tick()
        assert summary["processed"][0]["status"] == "skipped_busy"
        deferred = scheduler.get_rule(once["id"])
        assert deferred["next_run_at"] == (
            clock.value + timedelta(seconds=60)
        ).isoformat(timespec="seconds")
        assert deferred["run_at"] == "2026-03-01T03:00:00+08:00"
        assert runner.calls == []
    finally:
        scheduler._trigger_lock.release()


# ---------------------------------------------------------------------------
# 3. Restart never replays batches missed while offline
# ---------------------------------------------------------------------------

def test_2c_restart_does_not_replay_missed_batches(tmp_path) -> None:
    context = _context(tmp_path / "restart")
    clock = Clock(_t0())
    first_runner = RecordingRunner()
    scheduler = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=first_runner
    )
    hourly = scheduler.create_rule(_rule_payload(schedule_type="every_1h"))
    once = scheduler.create_rule(
        _rule_payload(
            schedule_type="once",
            run_at="2026-03-01T01:00:00+08:00",
        )
    )
    clock.value = _t0() + timedelta(hours=5)
    second_runner = RecordingRunner()
    restarted = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=second_runner
    )
    recovered_hourly = restarted.get_rule(hourly["id"])
    assert recovered_hourly["enabled"] is True
    assert recovered_hourly["next_run_at"] == "2026-03-01T06:00:00+08:00"
    recovered_once = restarted.get_rule(once["id"])
    assert recovered_once["enabled"] is False
    assert recovered_once["last_status"] == "missed_while_offline"
    assert recovered_once["next_run_at"] is None
    summary = restarted.tick()
    assert summary["processed"] == []
    assert second_runner.calls == []
    assert first_runner.calls == []


# ---------------------------------------------------------------------------
# 4. Manual and scheduled runs share one workspace mutex (zero collisions)
# ---------------------------------------------------------------------------

def test_2c_manual_and_scheduled_mutual_exclusion(tmp_path) -> None:
    context = _context(tmp_path / "mutex")
    clock = Clock(_t0())
    runner = RecordingRunner()
    scheduler = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=runner
    )
    rule = scheduler.create_rule(_rule_payload(schedule_type="every_1h"))
    store = Store.open(context)
    try:
        runs_module.create_run(
            store,
            run_id="run-aaaaaaaaaaaa",
            workspace=context.workspace,
            client=context.client,
            task={"task_id": "task-active", "pack": {"name": "design", "version": "1.0.0"}},
            batch={},
            pack_document={},
            marker=None,
        )
    finally:
        store.close()
    clock.value = _t0() + timedelta(hours=1)
    summary = scheduler.tick()
    assert summary["processed"][0]["status"] == "skipped_busy"
    assert runner.calls == []
    skipped = scheduler.get_rule(rule["id"])
    assert skipped["last_status"] == "skipped_busy"
    assert skipped["next_run_at"] == "2026-03-01T02:00:00+08:00"
    triggered = scheduler.trigger_rule(rule["id"])
    assert triggered["status"] == "skipped_busy"
    assert triggered["triggered"] is False
    assert runner.calls == []
    store = Store.open(context)
    try:
        runs_module.update_run(
            store, "run-aaaaaaaaaaaa", context.workspace, status="completed"
        )
    finally:
        store.close()

    # A scheduled run in progress blocks every concurrent trigger.
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def blocking_runner(rule_arg, stop_event=None):
        calls.append(rule_arg["id"])
        entered.set()
        assert release.wait(5)
        return {"status": "completed", "run_id": "run-bbbbbbbbbbbb"}

    concurrent = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=blocking_runner
    )
    results = []
    worker = threading.Thread(
        target=lambda: results.append(concurrent.trigger_rule(rule["id"]))
    )
    worker.start()
    assert entered.wait(5)
    second = concurrent.trigger_rule(rule["id"])
    assert second["status"] == "skipped_busy"
    assert second["triggered"] is False
    release.set()
    worker.join(5)
    assert results and results[0]["status"] == "completed"
    assert calls == [rule["id"]]


def test_2c_service_manual_run_blocks_scheduled_trigger_and_vice_versa(tmp_path) -> None:
    handle = start_single(
        tmp_path / "service-mutex",
        settings=settings(run_step_delay=0.6),
    )
    try:
        client = handle.client()
        manual = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"}
        )
        created = client.v1_create_schedule(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "schedule_type": "every_1h",
            }
        )
        schedule_id = created["schedule"]["id"]
        triggered = client.v1_trigger_schedule(schedule_id)
        assert triggered["status"] == "skipped_busy"
        assert triggered["triggered"] is False
        assert wait_run(client, manual["run_id"], timeout=10)["status"] == "completed"
        assert len(client.v1_runs()["runs"]) == 1
    finally:
        handle.stop()

    scheduled_handle = start_single(
        tmp_path / "service-mutex-reverse",
        settings=settings(
            run_step_delay=0.9,
            scheduler_poll_interval=0.05,
            scheduler_rejudge_interval_s=60.0,
        ),
    )
    try:
        client = scheduled_handle.client()
        run_at = (datetime.now(timezone.utc) + timedelta(seconds=3.0)).replace(
            microsecond=0
        )
        created = client.v1_create_schedule(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "schedule_type": "once",
                "run_at": run_at.isoformat(timespec="seconds"),
            }
        )
        schedule_id = created["schedule"]["id"]
        deadline = time.monotonic() + 8.0
        active_run = None
        while time.monotonic() < deadline:
            runs_list = client.v1_runs()["runs"]
            active = [
                item
                for item in runs_list
                if item.get("status") in ("queued", "running")
            ]
            if active:
                active_run = active[0]
                break
            time.sleep(0.03)
        assert active_run is not None
        with pytest.raises(ApiError) as blocked:
            client.v1_start_run(
                {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"}
            )
        assert blocked.value.code == "run_in_progress"
        wait_run(client, active_run["run_id"], timeout=10)
        deadline = time.monotonic() + 5.0
        schedule = client.v1_schedules()["schedules"][0]
        while time.monotonic() < deadline and (
            schedule["completed"] is not True or schedule["enabled"] is not False
        ):
            time.sleep(0.03)
            schedule = client.v1_schedules()["schedules"][0]
        assert schedule["id"] == schedule_id
        assert schedule["enabled"] is False and schedule["completed"] is True
    finally:
        scheduled_handle.stop()


# ---------------------------------------------------------------------------
# 5. Dual-client agency concurrency is physically isolated
# ---------------------------------------------------------------------------

def test_2c_agency_dual_client_concurrent_schedules_and_bsk_isolation(tmp_path) -> None:
    root = tmp_path / "agency"
    context_a = _context(
        root, client="client_a", mode="agency", clients=("client_a", "client_b")
    )
    context_b = _context(
        root, client="client_b", mode="agency", clients=("client_a", "client_b")
    )
    assert context_a.base_dir != context_b.base_dir
    assert context_a.db_path != context_b.db_path
    home_a = make_bsk_home(tmp_path, name="bsk-a")
    home_b = make_bsk_home(tmp_path, name="bsk-b")
    _write_bsk_secrets(context_a, home_a, max_total_loads=None)
    _write_bsk_secrets(context_b, home_b, max_total_loads=None)

    # DB isolation: a run recorded in A never appears in B.
    store_a = Store.open(context_a)
    try:
        runs_module.create_run(
            store_a,
            run_id="run-aaaaaaaaaaaa",
            workspace=context_a.workspace,
            client=context_a.client,
            task={"task_id": "task-a", "pack": {"name": "design", "version": "1.0.0"}},
            batch={},
            pack_document={},
            marker=None,
        )
        assert len(runs_module.list_runs(store_a, context_a.workspace)) == 1
        runs_module.update_run(
            store_a,
            "run-aaaaaaaaaaaa",
            context_a.workspace,
            status="completed",
        )
    finally:
        store_a.close()
    store_b = Store.open(context_b)
    try:
        assert runs_module.list_runs(store_b, context_b.workspace) == []
    finally:
        store_b.close()

    clock = Clock(_t0())
    calls_a: list[str] = []
    calls_b: list[str] = []

    def runner_a(rule, stop_event=None):
        calls_a.append(rule["id"])
        time.sleep(0.02)
        return {"status": "completed", "run_id": "run-a00000000001"}

    def runner_b(rule, stop_event=None):
        calls_b.append(rule["id"])
        time.sleep(0.02)
        return {"status": "completed", "run_id": "run-b00000000001"}

    scheduler_a = scheduler_module.WorkspaceScheduler(
        context_a, clock=clock, runner=runner_a
    )
    scheduler_b = scheduler_module.WorkspaceScheduler(
        context_b, clock=clock, runner=runner_b
    )
    rule_a = scheduler_a.create_rule(_rule_payload(name="A"))
    rule_b = scheduler_b.create_rule(_rule_payload(name="B"))
    assert scheduler_a._store.path != scheduler_b._store.path
    assert rule_a["id"] != rule_b["id"]
    clock.value = _t0() + timedelta(hours=1)
    threads = [
        threading.Thread(target=scheduler_a.tick),
        threading.Thread(target=scheduler_b.tick),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert calls_a == [rule_a["id"]]
    assert calls_b == [rule_b["id"]]

    # BSK adaptive quota, cooldown and risk wall are isolated per client.
    _write_usage(
        context_a,
        adaptive_daily_limit=200,
        day=_t0().date().isoformat(),
        loads_today=10,
        day_real_wall_hits=0,
    )
    guard_a = EnvironmentGuard(context_a, clock=lambda: _t0())
    guard_a.record_human_required("captcha_required")
    assert RiskGuard(context_a).walled() is True
    assert RiskGuard(context_b).walled() is False
    usage_a = bsk.BskUsage(context_a).snapshot()
    usage_b = bsk.BskUsage(context_b).snapshot()
    assert usage_a["adaptive_daily_limit"] == 160
    assert usage_a["day_real_wall_hits"] == 1
    assert usage_a["real_wall_cooldown_until"] is not None
    assert usage_b["adaptive_daily_limit"] == 120
    assert usage_b["day_real_wall_hits"] == 0
    assert usage_b["real_wall_cooldown_until"] is None
    paused_a = scheduler_a.get_rule(rule_a["id"])
    untouched_b = scheduler_b.get_rule(rule_b["id"])
    assert paused_a["enabled"] is False
    assert paused_a["auto_paused_reason"] == "risk_wall"
    assert untouched_b["enabled"] is True
    assert untouched_b["auto_paused_reason"] is None
    # B still runs after A is walled.
    before_b = len(calls_b)
    scheduler_b.trigger_rule(rule_b["id"])
    assert len(calls_b) == before_b + 1

    # Service API isolation in agency mode.
    alpha = start_agency(
        tmp_path / "agency-api",
        "client_alpha",
        settings=settings(scheduler_enabled=False),
    )
    beta = start_agency(
        tmp_path / "agency-api",
        "client_beta",
        settings=settings(scheduler_enabled=False),
    )
    try:
        alpha.client().v1_create_schedule(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "schedule_type": "every_1h",
            }
        )
        assert alpha.client().v1_schedules()["count"] == 1
        assert beta.client().v1_schedules()["count"] == 0
    finally:
        alpha.stop()
        beta.stop()


# ---------------------------------------------------------------------------
# 6. Scheduled runs never auto-authorize and never push cards
# ---------------------------------------------------------------------------

def test_2c_timed_trigger_never_auto_authorizes_or_pushes(tmp_path) -> None:
    sink_calls: list[dict] = []

    def forbidden_sink(request, timeout=None):
        sink_calls.append({"url": getattr(request, "full_url", "")})
        raise AssertionError("sink called by scheduler")

    handle = start_single(
        tmp_path / "no-push",
        settings=settings(
            run_step_delay=0.0,
            feishu_opener=forbidden_sink,
            wecom_opener=forbidden_sink,
        ),
    )
    try:
        client = handle.client()
        first = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=first["task_id"])
        assert pending
        approved = client.v1_review(
            pending[0]["lead_code"], {"actor": "human", "decision": "pass"}
        )
        approved_state = approved["lead"]["state"]
        assert approved_state in ("approved", "pending_push")
        assert scalar(handle, "SELECT COUNT(*) FROM decisions") == 1
        for table in (
            "authorizations",
            "deliveries",
            "delivery_tasks",
            "table_outbox",
        ):
            assert scalar(handle, "SELECT COUNT(*) FROM %s" % table) == 0

        created = client.v1_create_schedule(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "schedule_type": "every_1h",
                "name": "timed sample",
            }
        )
        schedule_id = created["schedule"]["id"]
        assert created["schedule"]["enabled"] is True
        assert created["schedule"]["next_run_at"]
        listed = client.v1_schedules()
        assert listed["count"] == 1 and listed["scheduler_running"] is True

        # Strict field whitelist and timezone validation on the API.
        with pytest.raises(ApiError) as unknown:
            client.v1_create_schedule(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "sample",
                    "schedule_type": "every_1h",
                    "evil": True,
                }
            )
        assert unknown.value.code == "field_not_allowed"
        with pytest.raises(ApiError) as bad_tz:
            client.v1_create_schedule(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "sample",
                    "schedule_type": "daily",
                    "time": "09:00",
                    "timezone": "+99:00",
                }
            )
        assert bad_tz.value.code == "invalid_schedule"

        updated = client.v1_update_schedule(
            schedule_id, {"name": "renamed timed", "enabled": False}
        )
        assert updated["schedule"]["name"] == "renamed timed"
        assert updated["schedule"]["enabled"] is False
        # PUT and POST on the detail route both update the same rule.
        put_status, put_answer = raw(
            handle.port,
            "PUT",
            "/api/v1/schedules/%s" % schedule_id,
            {"enabled": True},
            credential=handle.credential(),
        )
        assert put_status == 200 and put_answer["schedule"]["enabled"] is True
        post_status, post_answer = raw(
            handle.port,
            "POST",
            "/api/v1/schedules/%s" % schedule_id,
            {"name": "post renamed"},
            credential=handle.credential(),
        )
        assert post_status == 200 and post_answer["schedule"]["name"] == "post renamed"

        triggered = client.v1_trigger_schedule(schedule_id)
        assert triggered["triggered"] is True
        assert triggered["status"] == "completed"
        assert triggered["run_id"]
        run = client.v1_run(triggered["run_id"])["run"]
        assert run["status"] == "completed"
        assert run["counts"]["pending_review"] >= 1
        # Even with an already-approved lead, zero authorization and zero card.
        for table in (
            "authorizations",
            "deliveries",
            "delivery_tasks",
            "table_outbox",
        ):
            assert scalar(handle, "SELECT COUNT(*) FROM %s" % table) == 0
        assert scalar(handle, "SELECT COUNT(*) FROM decisions") == 1
        assert sink_calls == []
        approved_again = next(
            lead
            for lead in client.v1_leads()["leads"]
            if lead["lead_code"] == pending[0]["lead_code"]
        )
        assert approved_again["state"] == approved_state

        deleted = client.v1_delete_schedule(schedule_id)
        assert deleted["deleted"] is True
        assert client.v1_schedules()["count"] == 0
        with pytest.raises(ApiError) as missing:
            client.v1_delete_schedule(schedule_id)
        assert missing.value.code == "schedule_not_found"

        # Risk wall rejects re-enable until human resume; resume does not auto-enable.
        disabled = client.v1_create_schedule(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "schedule_type": "every_1h",
                "enabled": False,
            }
        )["schedule"]
        RiskGuard(handle.context).mark_wall("captcha_required")
        with pytest.raises(ApiError) as walled:
            client.v1_update_schedule(disabled["id"], {"enabled": True})
        assert walled.value.code == "risk_walled"
        resumed = client.v1_risk_resume({"actor": "human"})
        assert resumed["changed"] is True and resumed["schedules_auto_reenabled"] is False
        assert client.v1_schedules()["schedules"][0]["enabled"] is False
        reenabled = client.v1_update_schedule(disabled["id"], {"enabled": True})
        assert reenabled["schedule"]["enabled"] is True
        assert reenabled["schedule"]["auto_paused_reason"] is None
    finally:
        handle.stop()


# ---------------------------------------------------------------------------
# 7. Stop converges with zero new driver/LLM calls
# ---------------------------------------------------------------------------

def test_2c_stop_converges_zero_new_calls_and_forwards_stop(tmp_path) -> None:
    context = _context(tmp_path / "stop-poll")
    clock = Clock(_t0())
    counts = {"driver": 0, "llm": 0, "stop_calls": 0}

    def runner(rule, stop_event=None):
        counts["driver"] += 1
        return {"status": "completed"}

    def rejudge_runner(now, limit, stop_event=None):
        counts["llm"] += 1
        return {"status": "completed", "processed": 0, "model_calls": 0}

    scheduler = scheduler_module.WorkspaceScheduler(
        context,
        clock=clock,
        runner=runner,
        rejudge_runner=rejudge_runner,
        poll_interval=0.02,
        rejudge_interval_s=0.0,
        stop_run=lambda run_id=None: counts.__setitem__(
            "stop_calls", counts["stop_calls"] + 1
        ),
    )
    rule = scheduler.create_rule(
        _rule_payload(schedule_type="every_1h")
    )
    scheduler.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and counts["llm"] < 2:
        time.sleep(0.02)
    assert counts["llm"] >= 2
    stopped = scheduler.stop()
    assert stopped["stopped"] is True
    assert stopped["running"] is False
    assert counts["stop_calls"] >= 1
    snapshot = dict(counts)
    time.sleep(0.15)
    assert counts == snapshot
    # Manual trigger/tick after stop do not start new driver or LLM calls.
    clock.value = _t0() + timedelta(hours=1)
    after_stop = scheduler.trigger_rule(rule["id"])
    assert after_stop["triggered"] is False
    scheduler.tick()
    assert counts == snapshot

    # Stopping while a scheduled run is active forwards stop to the run.
    active_context = _context(tmp_path / "stop-active")
    active_clock = Clock(_t0())
    entered = threading.Event()
    stop_seen = threading.Event()
    active_counts = {"driver": 0, "stop_calls": 0}

    def active_runner(rule, stop_event=None):
        active_counts["driver"] += 1
        entered.set()
        stop_event.wait(5)
        stop_seen.set()
        return {"status": "stopped" if stop_event.is_set() else "completed"}

    active_scheduler = scheduler_module.WorkspaceScheduler(
        active_context,
        clock=active_clock,
        runner=active_runner,
        rejudge_runner=lambda now, limit, stop_event=None: {
            "status": "completed",
            "processed": 0,
            "model_calls": 0,
        },
        poll_interval=0.02,
        stop_run=lambda run_id=None: active_counts.__setitem__(
            "stop_calls", active_counts["stop_calls"] + 1
        ),
    )
    active_scheduler.create_rule(_rule_payload(schedule_type="every_1h"))
    active_clock.value = _t0() + timedelta(hours=1)
    active_scheduler.start()
    assert entered.wait(5)
    active_scheduler.stop()
    assert stop_seen.wait(2)
    assert active_counts["stop_calls"] >= 1
    assert active_counts["driver"] == 1


def test_2c_service_stop_stops_active_scheduled_run(tmp_path) -> None:
    handle = start_single(
        tmp_path / "stop-service",
        settings=settings(
            run_step_delay=1.2,
            scheduler_poll_interval=0.05,
            scheduler_rejudge_interval_s=60.0,
        ),
    )
    try:
        client = handle.client()
        run_at = (datetime.now(timezone.utc) + timedelta(seconds=3.0)).replace(
            microsecond=0
        )
        client.v1_create_schedule(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "schedule_type": "once",
                "run_at": run_at.isoformat(timespec="seconds"),
            }
        )
        deadline = time.monotonic() + 8.0
        active = None
        while time.monotonic() < deadline:
            active_rows = [
                item
                for item in client.v1_runs()["runs"]
                if item.get("status") in ("queued", "running")
            ]
            if active_rows:
                active = active_rows[0]
                break
            time.sleep(0.03)
        assert active is not None
        run_id = active["run_id"]
        started = time.monotonic()
        handle.stop()
        assert time.monotonic() - started < 10.0
        assert handle.alive() is False
        rows_after = rows(
            handle,
            "SELECT status FROM runs WHERE run_id = ?",
            (run_id,),
        )
        assert rows_after and rows_after[0]["status"] in (
            "stopped",
            "interrupted",
            "completed",
            "failed",
        )
        count_after = scalar(handle, "SELECT COUNT(*) FROM runs")
        time.sleep(0.15)
        assert scalar(handle, "SELECT COUNT(*) FROM runs") == count_after
    finally:
        handle.stop()


# ---------------------------------------------------------------------------
# 8. Adaptive BSK pacing and strict true-wall vs jitter separation
# ---------------------------------------------------------------------------

def test_2c_adaptive_daily_limit_raise_clamp_and_config_adoption(tmp_path) -> None:
    context, _ = _bsk_workspace(
        tmp_path / "adaptive", max_total_loads=None
    )
    cfg = bsk.BskConfig.from_workspace(context)
    assert cfg.uses_adaptive_daily is True
    assert cfg.explicit_total_cap is False
    assert cfg.max_daily_loads == 120
    t0 = _t0()
    yesterday = (t0 - timedelta(days=1)).date().isoformat()
    _write_usage(
        context,
        day=yesterday,
        loads_today=108,
        adaptive_daily_limit=120,
        day_real_wall_hits=0,
        last_adjusted_day=None,
        real_wall_day=yesterday,
        real_wall_cooldown_until=None,
        query_last_run_at={},
    )
    usage = bsk.BskUsage(context)
    assert usage.begin_batch(cfg, now=t0)["started"] is True
    assert usage.snapshot()["adaptive_daily_limit"] == 140
    assert usage.snapshot()["loads_today"] == 0
    adopted = bsk.BskConfig.from_workspace(context)
    assert adopted.max_daily_loads == 140

    # Upper clamp 800.
    _write_usage(
        context,
        day=yesterday,
        loads_today=720,
        adaptive_daily_limit=790,
        day_real_wall_hits=0,
        last_adjusted_day=None,
        real_wall_day=yesterday,
        real_wall_cooldown_until=None,
        query_last_run_at={},
    )
    usage = bsk.BskUsage(context)
    usage.begin_batch(bsk.BskConfig.from_workspace(context), now=t0)
    assert usage.snapshot()["adaptive_daily_limit"] == 800
    _write_usage(
        context,
        day=yesterday,
        loads_today=720,
        adaptive_daily_limit=800,
        day_real_wall_hits=0,
        last_adjusted_day=None,
        real_wall_day=yesterday,
        real_wall_cooldown_until=None,
        query_last_run_at={},
    )
    usage = bsk.BskUsage(context)
    usage.begin_batch(bsk.BskConfig.from_workspace(context), now=t0)
    assert usage.snapshot()["adaptive_daily_limit"] == 800

    # Intra-day 90% usage never raises the ceiling; only next-day settlement does.
    context2, _ = _bsk_workspace(
        tmp_path / "intraday", max_total_loads=None
    )
    today = t0.date().isoformat()
    _write_usage(
        context2,
        day=today,
        loads_today=107,
        adaptive_daily_limit=120,
        day_real_wall_hits=0,
        last_adjusted_day=None,
        real_wall_day=today,
        real_wall_cooldown_until=None,
        query_last_run_at={},
    )
    usage2 = bsk.BskUsage(context2)
    cfg2 = bsk.BskConfig.from_workspace(context2)
    usage2.consume_load(cfg2, "search", round_loads=0, now=t0)
    data = _usage_file(context2)
    assert data["adaptive_daily_limit"] == 120
    assert data["last_adjusted_day"] is None
    usage2.consume_load(cfg2, "search", round_loads=1, now=t0)
    data = _usage_file(context2)
    assert data["adaptive_daily_limit"] == 120
    # On the next day the previous day's >=90% zero-wall result raises +20.
    usage2.begin_batch(cfg2, now=t0 + timedelta(days=1))
    data = _usage_file(context2)
    assert data["adaptive_daily_limit"] == 140
    assert data["last_adjusted_day"] == today
    # A later day cannot count that same adjusted day a second time.
    _write_usage(
        context2,
        **{
            **data,
            "day": (t0 + timedelta(days=1)).date().isoformat(),
            "loads_today": 126,
            "last_adjusted_day": (t0 + timedelta(days=1)).date().isoformat(),
            "real_wall_cooldown_until": None,
        },
    )
    usage2.begin_batch(
        bsk.BskConfig.from_workspace(context2), now=t0 + timedelta(days=2)
    )
    assert _usage_file(context2)["adaptive_daily_limit"] == 140
    # Existing 2B explicit caps keep their old semantics.
    explicit = _context(tmp_path / "explicit")
    home = make_bsk_home(tmp_path / "explicit")
    _write_bsk_secrets(
        explicit,
        home,
        extra=["DEEPSALE_BSK_MAX_DAILY_LOADS=2"],
        max_total_loads=None,
    )
    explicit_cfg = bsk.BskConfig.from_workspace(explicit)
    assert explicit_cfg.explicit_daily_limit is True
    assert explicit_cfg.max_daily_loads == 2


def test_2c_manual_bsk_preserves_query_cooldown_secret(tmp_path) -> None:
    context, _ = _bsk_workspace(
        tmp_path / "manual-secret",
        max_total_loads=20,
        extra=["DEEPSALE_BSK_QUERY_COOLDOWN_S=7200"],
    )
    manual_settings = service_module._Settings(bsk_exec_fn=FakeBsk())
    options = source_runs.parse_options(None, "bsk")
    assert options["query_cooldown_s"] is None
    driver = drivers_module.build_driver(
        "bsk", context, settings=manual_settings, options=options
    )
    assert driver.query_cooldown_s == 7200
    explicit_options = source_runs.parse_options(
        {"query_cooldown_s": 3600}, "bsk"
    )
    assert explicit_options["query_cooldown_s"] == 3600
    driver_explicit = drivers_module.build_driver(
        "bsk", context, settings=manual_settings, options=explicit_options
    )
    assert driver_explicit.query_cooldown_s == 3600
    zero_options = source_runs.parse_options({"query_cooldown_s": 0}, "bsk")
    assert zero_options["query_cooldown_s"] == 0
    driver_zero = drivers_module.build_driver(
        "bsk", context, settings=manual_settings, options=zero_options
    )
    assert driver_zero.query_cooldown_s == 0
    context2, _ = _bsk_workspace(
        tmp_path / "manual-off", max_total_loads=20
    )
    driver_default = drivers_module.build_driver(
        "bsk",
        context2,
        settings=manual_settings,
        options=source_runs.parse_options(None, "bsk"),
    )
    assert driver_default.query_cooldown_s == 0


def test_2c_scheduled_runner_forces_bsk_query_cooldown_into_driver(
    tmp_path, monkeypatch
) -> None:
    fake_llm = FakeLLM(quote="想找靠谱团队做方案")
    fake_bsk = FakeBsk()
    context, state = _offline_state(
        tmp_path / "scheduled-cool",
        llm_opener=fake_llm,
        bsk_exec_fn=fake_bsk,
    )
    home = make_bsk_home(tmp_path / "scheduled-cool", name="bsk-scheduled")
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=20, min_interval="0")
            + llm_secrets_lines(base_url="http://127.0.0.1:9/v1")
            + ["DEEPSALE_BSK_QUERY_COOLDOWN_S=30"]
        )
        + "\n",
        encoding="utf-8",
    )

    def fixed_plan(*args, **kwargs):
        return {
            "queries": ["设计 团队"],
            "max_queries": 1,
            "early_stop": {},
            "pack": {"name": "design", "version": "1.0.0"},
        }

    monkeypatch.setattr(query_planner, "build_plan", fixed_plan)
    monkeypatch.setattr(
        service_module,
        "_query_planner_llm_context",
        lambda state, llm_config=None: (False, None, None),
    )
    rule = {
        "id": "sch-cooldown",
        "pack": {"name": "design", "version": "1.0.0"},
        "source": "bsk",
        "goal": None,
        "city": None,
        "options": {
            "max_queries": 1,
            "max_notes": 1,
            "include_comments": False,
            "query_cooldown_s": None,
        },
    }
    first = service_module._service_scheduler_runner(state, rule)
    assert first["status"] == "completed"
    assert first["run_id"]
    assert first["counts"]["skipped_query_cooldown"] == 0
    connection = sqlite3.connect(str(context.db_path))
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute(
            "SELECT config_json FROM runs WHERE run_id = ?",
            (first["run_id"],),
        ).fetchone()
        run_options = json.loads(row["config_json"])["options"]
        assert run_options["query_cooldown_s"] == 7200
    finally:
        connection.close()
    usage_path = context.base_dir / "run" / "bsk_usage.json"
    usage = json.loads(usage_path.read_text(encoding="utf-8"))
    assert "设计 团队" in usage["query_last_run_at"]
    recorded_query_at = usage["query_last_run_at"]["设计 团队"]
    # Only open the 45s batch cooldown; the query timestamp stays within 2h.
    usage["last_batch_at"] = (
        datetime.now().astimezone() - timedelta(minutes=60)
    ).isoformat(timespec="seconds")
    usage_path.write_text(
        json.dumps(usage, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
    calls_before_second = len(fake_bsk.calls)
    second = service_module._service_scheduler_runner(state, rule)
    assert second["status"] == "completed"
    assert second["run_id"] != first["run_id"]
    assert second["counts"]["skipped_query_cooldown"] >= 1
    assert second["counts"]["loads_used"] == first["counts"]["loads_used"]
    assert len(fake_bsk.calls) == calls_before_second
    usage_after = json.loads(usage_path.read_text(encoding="utf-8"))
    assert usage_after["query_last_run_at"]["设计 团队"] == recorded_query_at


def test_2c_real_wall_downshifts_cooldown_pauses_and_never_revives(tmp_path) -> None:
    context, _ = _bsk_workspace(tmp_path / "wall", max_total_loads=None)
    t0 = _t0()
    today = t0.date().isoformat()
    _write_usage(
        context,
        day=today,
        loads_today=10,
        adaptive_daily_limit=200,
        day_real_wall_hits=0,
        last_adjusted_day=None,
        real_wall_day=today,
        real_wall_cooldown_until=None,
        query_last_run_at={},
    )
    clock = Clock(t0)
    scheduler = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=RecordingRunner()
    )
    rule = scheduler.create_rule(_rule_payload(source="bsk"))
    fake = FakeBsk(human_on={"open": "请完成滑块验证"})
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    guard = EnvironmentGuard(context, clock=clock)
    driver = bsk.BskDriver(
        context,
        cfg,
        runner=runner,
        env_guard=guard,
        now_fn=clock,
    )
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "captcha_required"
    usage = bsk.BskUsage(context)
    snapshot = usage.snapshot()
    assert snapshot["adaptive_daily_limit"] == 160
    assert snapshot["day_real_wall_hits"] == 1
    cooldown_until = datetime.fromisoformat(snapshot["real_wall_cooldown_until"])
    assert cooldown_until == t0 + timedelta(seconds=bsk.REAL_WALL_COOLDOWN_S)
    assert bsk.REAL_WALL_COOLDOWN_S == 21600
    assert RiskGuard(context).walled() is True
    assert "captcha_required" in (RiskGuard(context).status()["wall_reason"] or "")
    paused = scheduler.get_rule(rule["id"])
    assert paused["enabled"] is False
    assert paused["auto_paused_reason"] == "risk_wall"
    with pytest.raises(scheduler_module.ScheduleBlocked) as blocked_trigger:
        scheduler.trigger_rule(rule["id"])
    assert blocked_trigger.value.reason == "risk_wall"

    # Restart keeps the auto-pause; it never revives without a human.
    clock.value = t0 + timedelta(hours=1)
    restarted_runner = RecordingRunner()
    restarted = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=restarted_runner
    )
    after_restart = restarted.get_rule(rule["id"])
    assert after_restart["enabled"] is False
    assert after_restart["auto_paused_reason"] == "risk_wall"
    restarted.tick()
    assert restarted_runner.calls == []
    with pytest.raises(scheduler_module.ScheduleBlocked) as blocked:
        restarted.update_rule(rule["id"], {"enabled": True})
    assert blocked.value.reason == "risk_walled"

    # Cross-day settlement resets wall hits but never rewards a wall day.
    _write_usage(context, **{**_usage_file(context), "day": today})
    usage.begin_batch(cfg, now=t0 + timedelta(days=1))
    landed = usage.snapshot()
    assert landed["adaptive_daily_limit"] == 160
    assert landed["day_real_wall_hits"] == 0
    assert landed["day"] == (t0 + timedelta(days=1)).date().isoformat()

    # Floor 120 and direct penalty behavior.
    floor_context, _ = _bsk_workspace(
        tmp_path / "floor", max_total_loads=None
    )
    _write_usage(
        floor_context,
        day=today,
        loads_today=0,
        adaptive_daily_limit=140,
        day_real_wall_hits=0,
    )
    dropped = bsk.BskUsage(floor_context).record_real_wall("rate_limited", now=t0)
    assert dropped["adaptive_daily_limit"] == 120
    dropped_again = bsk.BskUsage(floor_context).record_real_wall(
        "captcha_required", now=t0
    )
    assert dropped_again["adaptive_daily_limit"] == 120

    # Explicit human resume clears only the cooldown, then manual enable works.
    RiskGuard(context).manual_resume(actor="human")
    EnvironmentGuard(context).reset()
    drivers_module.clear_human_wall_cooldowns(context)
    assert bsk.BskUsage(context).snapshot()["real_wall_cooldown_until"] is None
    assert usage.real_wall_cooldown_remaining(t0 + timedelta(hours=7)) == 0
    clock.value = t0 + timedelta(hours=7)
    with pytest.raises(scheduler_module.ScheduleBlocked) as still_paused:
        restarted.trigger_rule(rule["id"])
    assert still_paused.value.reason == "risk_wall"
    reenabled = restarted.update_rule(rule["id"], {"enabled": True})
    assert reenabled["enabled"] is True
    assert reenabled["auto_paused_reason"] is None
    assert datetime.fromisoformat(reenabled["next_run_at"]) > clock.value
    triggered = restarted.trigger_rule(rule["id"])
    assert triggered["triggered"] is True
    assert [call["id"] for call in restarted_runner.calls] == [rule["id"]]


def test_2c_jitter_is_not_a_true_wall_and_pacing_rhythm(tmp_path) -> None:
    t0 = _t0()
    today = t0.date().isoformat()
    context, _ = _bsk_workspace(tmp_path / "jitter", max_total_loads=None)
    _write_usage(
        context,
        day=today,
        loads_today=5,
        adaptive_daily_limit=120,
        day_real_wall_hits=0,
        real_wall_day=today,
        real_wall_cooldown_until=None,
        query_last_run_at={},
    )
    clock = Clock(t0)
    scheduler = scheduler_module.WorkspaceScheduler(
        context, clock=clock, runner=RecordingRunner()
    )
    rule = scheduler.create_rule(_rule_payload(source="bsk"))
    fake = FakeBsk(fail_env_on={"open": "boom"})
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    guard = EnvironmentGuard(context, cooldown_s=60, clock=clock)
    driver = bsk.BskDriver(
        context,
        cfg,
        runner=runner,
        env_guard=guard,
        now_fn=clock,
    )
    with pytest.raises(bsk.BskCliError):
        driver.search_notes("设计")
    first = guard.record_environment_error("bsk_cli_exit")
    assert first["tripped"] is False
    assert 0 < guard.cooldown_remaining() <= 60
    assert RiskGuard(context).walled() is False
    snapshot = bsk.BskUsage(context).snapshot()
    assert snapshot["adaptive_daily_limit"] == 120
    assert snapshot["day_real_wall_hits"] == 0
    assert snapshot["real_wall_cooldown_until"] is None
    assert scheduler.get_rule(rule["id"])["enabled"] is True
    assert scheduler.get_rule(rule["id"])["auto_paused_reason"] is None

    # Two consecutive jitter hits trip only the environment breaker; no 6h wall,
    # no adaptive penalty, no scheduler auto-pause.
    clock.value = t0 + timedelta(seconds=61)
    second = guard.record_environment_error("bsk_cli_exit")
    assert second["tripped"] is True
    wall_reason = RiskGuard(context).status()["wall_reason"]
    assert wall_reason == "environment_error:bsk_cli_exit"
    snapshot = bsk.BskUsage(context).snapshot()
    assert snapshot["adaptive_daily_limit"] == 120
    assert snapshot["day_real_wall_hits"] == 0
    assert snapshot["real_wall_cooldown_until"] is None
    clock.value = t0 + timedelta(hours=1)
    summary = scheduler.tick()
    assert summary["processed"][0]["status"] == "skipped_risk_wall"
    after_tick = scheduler.get_rule(rule["id"])
    assert after_tick["enabled"] is True
    assert after_tick["auto_paused_reason"] is None

    # Navigation timeout is likewise a minute-level environment error.
    nav_context, _ = _bsk_workspace(
        tmp_path / "navigation", max_total_loads=20
    )
    nav_fake = FakeBsk(
        navigate_reached="timeout",
        search_card_items=[
            {
                "values": {
                    "title_href": "/explore/%s?xsec_token=token" % NOTE_A,
                    "title": "设计需求",
                    "author": "作者",
                }
            }
        ],
        search_links=[],
    )
    nav_cfg = bsk.BskConfig.from_workspace(nav_context)
    nav_runner = bsk.BskCliRunner(
        nav_context,
        nav_cfg,
        exec_fn=nav_fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    nav_driver = bsk.BskDriver(
        nav_context,
        nav_cfg,
        runner=nav_runner,
        env_guard=EnvironmentGuard(nav_context, cooldown_s=60, clock=clock),
        now_fn=clock,
    )
    assert [n["note_id"] for n in nav_driver.search_notes("设计")] == [NOTE_A]
    with pytest.raises(bsk.BskEnvironmentError) as nav_error:
        nav_driver.fetch_note(NOTE_A)
    assert nav_error.value.reason == "navigation_not_reached"
    nav_driver.env_guard.record_environment_error("navigation_not_reached")
    nav_snapshot = bsk.BskUsage(nav_context).snapshot()
    assert nav_snapshot["adaptive_daily_limit"] == 120
    assert nav_snapshot["day_real_wall_hits"] == 0
    assert nav_snapshot["real_wall_cooldown_until"] is None
    assert nav_driver.env_guard.cooldown_remaining() > 0
    assert RiskGuard(nav_context).walled() is False

    # Pacing constants: 25 pages/round, 45s batch, 2.5-4.5s page jitter.
    pace_context, _ = _bsk_workspace(
        tmp_path / "pace", max_total_loads=20, min_interval=None
    )
    pace_cfg = bsk.BskConfig.from_workspace(pace_context)
    assert pace_cfg.max_round_loads == 25
    assert pace_cfg.min_batch_interval_s == 45
    assert pace_cfg.min_interval_s == 3.0
    bounds = []

    def rng(low, high):
        bounds.append((low, high))
        return low if len(bounds) == 1 else high

    sleeps = []
    pace_runner = bsk.BskCliRunner(
        pace_context,
        pace_cfg,
        exec_fn=FakeBsk(),
        clock=lambda: 1.0,
        sleep_fn=sleeps.append,
        rng_fn=rng,
    )
    pace_runner._last_call = 0.0
    pace_runner._throttle()
    assert bounds == [(2.5, 4.5)]
    assert sleeps == [1.5]
    pace_runner._last_call = 0.0
    pace_runner._throttle()
    assert bounds == [(2.5, 4.5), (2.5, 4.5)]
    assert sleeps == [1.5, 3.5]

    # Same normalized query within 2h is skipped with zero CLI/load and counted.
    query_context, _ = _bsk_workspace(
        tmp_path / "query", max_total_loads=50
    )
    qclock = Clock(t0)
    qcfg = bsk.BskConfig.from_workspace(query_context)
    qfake = FakeBsk()
    qrunner = bsk.BskCliRunner(
        query_context,
        qcfg,
        exec_fn=qfake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    qdriver = bsk.BskDriver(
        query_context,
        qcfg,
        runner=qrunner,
        now_fn=qclock,
        query_cooldown_s=7200,
    )
    assert [n["note_id"] for n in qdriver.search_notes("Design   Team")] == [NOTE_A]
    usage_after_first = _usage_file(query_context)
    assert "design team" in usage_after_first["query_last_run_at"]
    calls_before = len(qfake.calls)
    qclock.value = t0 + timedelta(seconds=7199)
    assert qdriver.search_notes("design team") == []
    assert qdriver.skipped_query_cooldown == 1
    assert qdriver.last_search_status == "skipped_query_cooldown"
    assert qdriver.stats()["skipped_query_cooldown"] == 1
    assert len(qfake.calls) == calls_before
    qclock.value = t0 + timedelta(seconds=7200)
    assert [n["note_id"] for n in qdriver.search_notes("design team")] == [NOTE_A]
    assert qdriver.searches_made == 2
    assert len(qfake.calls) > calls_before


# ---------------------------------------------------------------------------
# 9. Scheduled bounded digestion of due needs_rejudge rows
# ---------------------------------------------------------------------------

def _offline_state(root, *, llm_opener=None, bsk_exec_fn=None):
    context = WorkspaceContext.open(
        Path(root) / "inst",
        mode="self-hosted",
        client="default",
        create=True,
    )
    identity = {
        "instance_id": "inst-2c-test",
        "workspace": context.workspace,
        "client": context.client,
        "mode": context.mode,
        "start_nonce": "nonce-2c",
        "pid": os.getpid(),
        "port": 0,
        "started_at": time.time(),
    }
    state = service_module._State(
        "token-2c",
        identity,
        context=context,
        settings=service_module._Settings(
            run_step_delay=0.0,
            llm_opener=llm_opener,
            bsk_exec_fn=bsk_exec_fn,
            scheduler_enabled=False,
        ),
    )
    return context, state


def _wait_offline_run(context, run_id, timeout=10.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        connection = sqlite3.connect(str(context.db_path), timeout=15.0)
        connection.row_factory = sqlite3.Row
        try:
            row = connection.execute(
                "SELECT status, counts_json FROM runs WHERE run_id = ? AND workspace_id = ?",
                (run_id, context.workspace),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            last = None
        else:
            try:
                counts = json.loads(row["counts_json"] or "{}")
            except (TypeError, ValueError):
                counts = {}
            last = {"status": row["status"], "counts": counts}
        if last is not None and last["status"] in (
            "completed",
            "stopped",
            "failed",
            "interrupted",
        ):
            return last
        time.sleep(0.02)
    raise AssertionError("offline run did not finish: %r" % (last,))


def _backdate_rejudge(context, when: str) -> None:
    connection = sqlite3.connect(str(context.db_path))
    try:
        connection.execute(
            "UPDATE judgments SET next_retry_at = ? WHERE disposition = 'needs_rejudge'",
            (when,),
        )
        connection.commit()
    finally:
        connection.close()


def test_2c_scheduled_rejudge_is_bounded_and_unconfigured_or_walled_costs_zero(
    tmp_path,
) -> None:
    context, state = _offline_state(tmp_path / "bounded")
    for index in range(7):
        started = service_module.start_run(
            state,
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "marker": "BOUNDED-%d" % index,
            },
        )
        assert _wait_offline_run(context, started["run_id"])["status"] == "completed"
    store = Store.open(context)
    try:
        queue_now = rejudge_module.queue(store)
    finally:
        store.close()
    assert len(queue_now) == 7
    future = (datetime.now().astimezone() + timedelta(hours=1)).isoformat(
        timespec="seconds"
    )
    not_due = service_module.scheduled_rejudge_tick(
        state, now=datetime.now().astimezone(), limit=5
    )
    assert not_due["processed"] == 0 and not_due["model_calls"] == 0
    assert len(queue_now) == 7
    _backdate_rejudge(context, (datetime.now().astimezone() - timedelta(minutes=5)).isoformat(timespec="seconds"))
    tick1 = service_module.scheduled_rejudge_tick(
        state, now=datetime.now().astimezone(), limit=5
    )
    assert tick1["processed"] == 5
    assert tick1["remaining"] == 2
    tick2 = service_module.scheduled_rejudge_tick(
        state, now=datetime.now().astimezone() + timedelta(hours=1), limit=5
    )
    assert tick2["processed"] == 2
    assert tick2["remaining"] == 0


def test_2c_bounded_rejudge_protection_exhaustion_and_zero_llm_calls(
    tmp_path, monkeypatch
) -> None:
    fake_llm = FakeLLM(quote="想找靠谱团队做方案", timeout_times=100)
    context, state = _offline_state(
        tmp_path / "protected", llm_opener=fake_llm
    )
    for index in range(2):
        started = service_module.start_run(
            state,
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "marker": "PROTECT-%d" % index,
            },
        )
        assert _wait_offline_run(context, started["run_id"])["status"] == "completed"
    store = Store.open(context)
    try:
        items = rejudge_module.queue(store)
        assert len(items) == 2
        first, second = items
        # One item protected by a human decision, one by a delivery record.
        connection = sqlite3.connect(str(context.db_path))
        try:
            connection.execute(
                "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    first["lead_id"],
                    first["content_id"],
                    "approved",
                    "protected by test",
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                ),
            )
            connection.commit()
        finally:
            connection.close()
        store.record_delivery(
            second["lead_id"], second["content_id"], "exec_group_test"
        )
    finally:
        store.close()
    _backdate_rejudge(
        context,
        (datetime.now().astimezone() - timedelta(minutes=5)).isoformat(timespec="seconds"),
    )
    result = service_module.scheduled_rejudge_tick(
        state, now=datetime.now().astimezone(), limit=5
    )
    assert result["processed"] == 0 and result["model_calls"] == 0
    assert fake_llm.calls == 0
    connection = sqlite3.connect(str(context.db_path))
    connection.row_factory = sqlite3.Row
    try:
        protected_rows = [
            dict(row)
            for row in connection.execute(
                "SELECT disposition, failure_count FROM judgments "
                "WHERE disposition = 'needs_rejudge' ORDER BY judgment_id"
            )
        ]
        assert len(protected_rows) == 2
        assert all(row["disposition"] == "needs_rejudge" for row in protected_rows)
    finally:
        connection.close()

    # Real LLM item: walled workspace and unconfigured LLM cause zero model calls.
    fake_bsk = FakeBsk()
    bsk_context, bsk_state = _offline_state(
        tmp_path / "llm", llm_opener=fake_llm, bsk_exec_fn=fake_bsk
    )
    home = make_bsk_home(tmp_path / "llm", name="bsk-llm")
    bsk_context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=10)
            + llm_secrets_lines(base_url="http://127.0.0.1:9/v1")
        )
        + "\n",
        encoding="utf-8",
    )
    started = service_module.start_run(
        bsk_state,
        {
            "pack": {"name": "design", "version": "1.0.0"},
            "source": "bsk",
            "options": {
                "max_queries": 1,
                "max_notes": 1,
                "include_comments": False,
            },
        },
    )
    run = _wait_offline_run(bsk_context, started["run_id"], timeout=15)
    assert run["status"] == "completed"
    assert run["counts"]["needs_rejudge"] == 1
    calls_after_run = fake_llm.calls
    assert calls_after_run >= 1
    _backdate_rejudge(
        bsk_context,
        (datetime.now().astimezone() - timedelta(minutes=5)).isoformat(timespec="seconds"),
    )
    # Workspace wall blocks automatic rejudge with zero model calls.
    RiskGuard(bsk_context).mark_wall("captcha_required")
    walled = service_module.scheduled_rejudge_tick(
        bsk_state, now=datetime.now().astimezone() + timedelta(hours=1), limit=5
    )
    assert walled["processed"] == 0 and walled["model_calls"] == 0
    assert fake_llm.calls == calls_after_run
    RiskGuard(bsk_context).manual_resume(actor="human")

    # LLM unconfigured: real item is skipped with zero model calls.
    bsk_context.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(home, max_total_loads=10)) + "\n",
        encoding="utf-8",
    )
    missing = service_module.scheduled_rejudge_tick(
        bsk_state, now=datetime.now().astimezone() + timedelta(hours=1), limit=5
    )
    assert missing["processed"] == 1
    assert missing["model_calls"] == 0
    assert missing["results"][0]["status"] == "skipped"
    assert missing["results"][0]["reason"] == "judge_not_configured"
    assert fake_llm.calls == calls_after_run

    # Restore LLM config and fail repeatedly until the automatic attempt cap.
    bsk_context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=10)
            + llm_secrets_lines(base_url="http://127.0.0.1:9/v1")
        )
        + "\n",
        encoding="utf-8",
    )
    captured_stop = {}
    real_factory = service_module.build_judge_client_from_workspace

    def capture_factory(
        context, *, opener=None, feedback_hints=(), should_stop=None
    ):
        captured_stop["should_stop"] = should_stop
        return real_factory(
            context,
            opener=opener,
            feedback_hints=feedback_hints,
            should_stop=should_stop,
        )

    monkeypatch.setattr(
        service_module, "build_judge_client_from_workspace", capture_factory
    )
    stop_event = threading.Event()
    stop_event.set()
    calls_before_stopped_tick = fake_llm.calls
    stopped_tick = service_module.scheduled_rejudge_tick(
        bsk_state,
        now=datetime.now().astimezone() + timedelta(hours=2),
        limit=5,
        stop_event=stop_event,
    )
    assert stopped_tick["processed"] == 0
    assert stopped_tick["model_calls"] == 0
    assert fake_llm.calls == calls_before_stopped_tick
    assert callable(captured_stop.get("should_stop"))
    assert captured_stop["should_stop"].__self__ is stop_event
    assert captured_stop["should_stop"]() is True
    stop_event.clear()
    assert captured_stop["should_stop"]() is False
    now = datetime.now().astimezone() + timedelta(hours=2)
    calls_before_loop = fake_llm.calls
    for _ in range(6):
        _backdate_rejudge(
            bsk_context,
            (now - timedelta(minutes=5)).isoformat(timespec="seconds"),
        )
        outcome = service_module.scheduled_rejudge_tick(
            bsk_state, now=now, limit=5, stop_event=stop_event
        )
        if outcome["model_calls"] == 0:
            break
        now = now + timedelta(hours=2)
    calls_after_loop = fake_llm.calls
    assert calls_after_loop > calls_before_loop
    store = Store.open(bsk_context)
    try:
        item = rejudge_module.queue(store)[0]
        assert item["failure_count"] >= rejudge_module.MAX_AUTO_REJUDGE_ATTEMPTS
        assert bool(item.get("auto_rejudge_exhausted")) is True
    finally:
        store.close()
    exhausted_calls = fake_llm.calls
    _backdate_rejudge(
        bsk_context,
        (now - timedelta(minutes=5)).isoformat(timespec="seconds"),
    )
    exhausted = service_module.scheduled_rejudge_tick(
        bsk_state, now=now + timedelta(days=1), limit=5
    )
    assert exhausted["processed"] == 0
    assert exhausted["model_calls"] == 0
    assert fake_llm.calls == exhausted_calls
    queue_payload = service_module.rejudge_queue_payload(bsk_state)
    assert queue_payload["count"] == 1
    assert queue_payload["queue"][0]["auto_rejudge_exhausted"] is True


def test_2c_scheduler_passes_bounded_rejudge_limit(tmp_path) -> None:
    context = _context(tmp_path / "heartbeat")
    clock = Clock(_t0())
    seen = []

    def rejudge_runner(now, limit, stop_event=None):
        seen.append((now, limit))
        return {"status": "completed", "processed": 0, "model_calls": 0}

    scheduler = scheduler_module.WorkspaceScheduler(
        context,
        clock=clock,
        runner=RecordingRunner(),
        rejudge_runner=rejudge_runner,
        rejudge_interval_s=0.0,
        max_rejudge_per_tick=5,
    )
    scheduler.tick()
    clock.advance(minutes=1)
    scheduler.tick()
    assert [limit for _, limit in seen] == [5, 5]
    assert seen[0][0] == _t0()
    assert seen[1][0] == _t0() + timedelta(minutes=1)
