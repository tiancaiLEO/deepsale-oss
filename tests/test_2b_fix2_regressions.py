"""2B second-review regressions: isolation, gates, signals, paid cache, claims."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from deepsale import query_planner
from deepsale import source_runs
from deepsale import state as state_module
from deepsale.drivers import xhs_bsk as bsk
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate, GateError, RiskGuard
from deepsale.workspace import WorkspaceContext
from p2a_harness import raw, rows, scalar, settings, start_single, wait_run
from p2b_harness import (
    AUTHOR_B,
    COMMENT_B,
    NOTE_A,
    NOTE_B,
    FakeBsk,
    FakeLLM,
    FakeTikHub,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
    rewind_bsk_batch_clock,
    app_v2_detail_data,
)

REPO = Path(__file__).resolve().parent.parent


def _bsk_workspace(root, *, extra=(), interval="0", max_total_loads=10):
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root)
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(
                home,
                max_total_loads=max_total_loads,
                min_interval=interval,
                extra=list(extra),
            )
        )
        + "\n",
        encoding="utf-8",
    )
    return context, home


def _bsk_driver(context, exec_fn, **kwargs):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=exec_fn,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner, **kwargs)


def _paid_workspace(root, *, budget=10):
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    context.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=synthetic\n", encoding="utf-8"
    )
    gate = EgressGate(context)
    gate.budget.set_budget(budget)
    gate.open()
    return context, gate


def _start_service(tmp_path, *, fake_bsk=None, fake_tikhub=None, fake_llm=None,
                   bsk_extra=(), budget=None):
    handle = start_single(
        tmp_path / "inst",
        settings=settings(
            bsk_exec_fn=fake_bsk or FakeBsk(),
            llm_opener=fake_llm or FakeLLM(),
            tikhub_transport=fake_tikhub or FakeTikHub(),
        ),
    )
    home = make_bsk_home(tmp_path, name="bsk-home")
    handle.context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=10, extra=list(bsk_extra))
            + llm_secrets_lines()
            + ["DEEPSALE_TIKHUB_API_KEY=synthetic"]
        )
        + "\n",
        encoding="utf-8",
    )
    client = handle.client()
    if budget:
        client.v1_configure_source(
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget_cents": budget,
            }
        )
    return handle, client


def _started_run(client, source, pack="design", *, task_id=None, options=None,
                 goal=None, city=None):
    payload = {"pack": {"name": pack, "version": "1.0.0"}, "source": source}
    if task_id is not None:
        payload["task_id"] = task_id
    if options is not None:
        payload["options"] = options
    if goal is not None:
        payload["goal"] = goal
    if city is not None:
        payload["city"] = city
    started = client.v1_start_run(payload)
    return wait_run(client, started["run_id"], timeout=15)


def _post_run(handle, payload):
    return raw(
        handle.port,
        "POST",
        "/api/v1/runs",
        payload,
        credential=handle.credential(),
    )


def test_state_scratch_is_short_exclusive_cleaned_and_near_limit_writable(
    tmp_path, monkeypatch
):
    name = state_module._scratch_name(tmp_path / "cache-target.json")
    assert name.endswith(".tmp") and len(name) == 20
    assert all(ch in "0123456789abcdef" for ch in name[:-4])
    assert "cache-target" not in name
    target_name = "a" * 24 + ".json"
    pad = 239 - len(str(tmp_path)) - 2 - len(target_name)
    assert pad > 0
    deep = tmp_path / ("d" * pad)
    deep.mkdir()
    target = deep / target_name
    assert len(str(target)) == 239
    assert len(str(deep / ("%s.tmp-%s" % (target.name, "0" * 16)))) > 259
    assert len(str(target.with_name(target.name + ".lock"))) <= 259
    state_module.StateStore(target).update(lambda data: {**data, "v": 1})
    assert state_module.StateStore(target).read() == {"v": 1}
    assert list(deep.iterdir()) == [target]
    assert state_module._lock_path_for(tmp_path / "short.json").name == (
        "short.json.lock"
    )
    pad_lock = 227 - len(str(tmp_path)) - 1
    assert pad_lock > 0
    deep_lock = tmp_path / ("l" * pad_lock)
    deep_lock.mkdir()
    target_lock = deep_lock / ("b" * 24 + ".json")
    assert len(str(target_lock)) == 257
    assert len(str(target_lock.with_name(target_lock.name + ".lock"))) > 259
    lock_a = state_module._lock_path_for(target_lock)
    lock_b = state_module._lock_path_for(target_lock)
    assert lock_a == lock_b
    assert len(str(lock_a)) <= 259 and target_lock.name not in lock_a.name
    state_module.StateStore(target_lock).update(lambda data: {**data, "w": 1})
    assert state_module.StateStore(target_lock).read() == {"w": 1}
    assert sorted(item.name for item in deep_lock.iterdir()) == [target_lock.name]

    values = iter(["0" * 16, "0" * 16, "1" * 16])
    monkeypatch.setattr(state_module.secrets, "token_hex", lambda size=8: next(values))
    occupied = deep / ("0" * 16 + ".tmp")
    occupied.write_text("occupied", encoding="utf-8")
    target2 = deep / "b.json"
    state_module.StateStore(target2).update(lambda data: {**data, "ok": True})
    assert state_module.StateStore(target2).read() == {"ok": True}
    assert occupied.read_text(encoding="utf-8") == "occupied"
    assert not list(deep.glob("1" * 16 + ".tmp"))
    occupied.unlink()
    monkeypatch.undo()

    target3 = deep / "c.json"
    target3.write_text('{"old": 1}', encoding="utf-8")

    def guard(path):
        if target3.exists() and any(item.suffix == ".tmp" for item in deep.iterdir()):
            raise RuntimeError("guard_stop")

    with pytest.raises(RuntimeError):
        state_module.StateStore(target3, guard=guard).update(
            lambda data: {**data, "new": 1}
        )
    assert target3.read_text(encoding="utf-8") == '{"old": 1}'
    assert not list(deep.glob("*.tmp"))


# --- P0: cache physical ownership, stop/wait recheck, incomplete ledgers ----


def test_paid_cache_junction_and_workspace_binding_reject_cross_client(tmp_path):
    root = tmp_path / "cache"
    clients = ("client_alpha", "client_beta")
    contexts = [
        WorkspaceContext.open(
            root, mode="agency", client=name, clients=clients, create=True
        )
        for name in clients
    ]
    drivers = []
    for index, context in enumerate(contexts):
        context.secrets_path.write_text(
            "DEEPSALE_TIKHUB_API_KEY=synthetic\n", encoding="utf-8"
        )
        gate = EgressGate(context)
        gate.budget.set_budget(6)
        gate.open()
        drivers.append(
            tikhub.TikHubDriver(
                context,
                transport=FakeTikHub(body="LOCAL_BODY_%d" % index),
            )
        )
    beta = drivers[1]
    beta.bind_task_scope("shared")
    beta.fetch_note(NOTE_A, include_comments=False)
    beta_file = next((contexts[1].base_dir / "cache" / "tikhub_paid").glob("*.json"))
    beta_before = beta_file.read_bytes()
    link, target = [c.base_dir / "cache" / "tikhub_paid" for c in contexts]
    assert target.is_dir() and not os.path.lexists(link)
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    try:
        alpha = drivers[0]
        alpha.bind_task_scope("shared")
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            alpha.fetch_note(NOTE_A, include_comments=False)
        assert caught.value.reason == "cache_state_abnormal"
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            alpha.fetch_note(NOTE_A, include_comments=True)
        assert caught.value.reason == "cache_state_abnormal"
        assert alpha.transport.calls == []
        assert beta_file.read_bytes() == beta_before
    finally:
        if os.name == "nt":
            os.rmdir(link)
        else:
            link.unlink()

    # A cache file copied from another workspace is rejected by workspace
    # binding even without a junction.
    alpha_dir = contexts[0].base_dir / "cache" / "tikhub_paid"
    alpha_dir.mkdir(parents=True, exist_ok=True)
    alpha_file = alpha_dir / beta_file.name
    alpha_file.write_bytes(beta_before)
    alpha.bind_task_scope("shared")
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        alpha.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == "cache_state_abnormal"
    assert alpha.transport.calls == []


class _StateLockWaitBarrier:
    """Test-local proxy for ``state_module.time`` that parks the first retry."""

    def __init__(self, real_time, expected_lock) -> None:
        self._real_time = real_time
        self.expected_lock = Path(expected_lock)
        self.interval = float(state_module._ACQUIRE_INTERVAL_S)
        self.armed = False
        self.entered = threading.Event()
        self.release = threading.Event()
        self.waits = 0

    def arm(self) -> None:
        self.armed = True

    def __getattr__(self, name):
        return getattr(self._real_time, name)

    def sleep(self, seconds) -> None:
        caller = sys._getframe(1).f_locals.get("self")
        lock_path = getattr(caller, "_lock_path", None)
        if (
            self.armed
            and not self.entered.is_set()
            and lock_path is not None
            and Path(lock_path) == self.expected_lock
            and isinstance(seconds, (int, float))
            and abs(float(seconds) - self.interval) < 1e-12
        ):
            self.armed = False
            self.waits += 1
            self.entered.set()
            if not self.release.wait(timeout=10.0):
                raise AssertionError("state lock wait barrier release timeout")
            return
        self._real_time.sleep(seconds)


def _install_lock_wait_barrier(monkeypatch, real_time, expected_lock):
    barrier = _StateLockWaitBarrier(real_time, expected_lock)
    monkeypatch.setattr(state_module, "time", barrier)
    barrier.arm()
    return barrier


def test_stop_and_close_after_ledger_lock_wait_do_not_send_or_charge(
    tmp_path, monkeypatch
):
    transport = FakeTikHub()
    handle, client = _start_service(
        tmp_path / "stopgap", fake_tikhub=transport, budget=42
    )
    try:
        gate = EgressGate(handle.context)
        lock = handle.context.base_dir / "run" / "egress.json.lock"
        lock.touch(exist_ok=False)
        barrier = _install_lock_wait_barrier(monkeypatch, time, lock)
        lock_released = False
        started = None
        try:
            started = client.v1_start_run(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "options": {"include_comments": False},
                }
            )
            assert barrier.entered.wait(5.0)
            assert barrier.waits == 1
            assert lock.exists()
            assert gate.budget.snapshot()["reserved"] == 1
            assert transport.calls == []
            stop = client.v1_stop_run(started["run_id"])
            assert stop["stop_requested"] is True
            # Stop is requested and recorded while the worker is parked after
            # the first real O_EXCL FileExistsError, before its retry open.
            assert lock.exists()
            lock.unlink()
            lock_released = True
            barrier.release.set()
        finally:
            if not lock_released and lock.exists():
                lock.unlink()
            barrier.release.set()
        assert started is not None
        run = wait_run(client, started["run_id"], timeout=10)
        assert run["status"] == "stopped"
        assert transport.calls == []
        assert gate.budget.snapshot() == {
            "budget": 42,
            "reserved": 0,
            "spent": 0,
            "available": 42,
        }
        assert gate.outbound_count() == 0
    finally:
        handle.stop()

    context, gate = _paid_workspace(tmp_path / "closestop", budget=42)
    transport = FakeTikHub()
    lock = context.base_dir / "run" / "egress.json.lock"
    lock.touch(exist_ok=False)
    barrier = _install_lock_wait_barrier(monkeypatch, time, lock)
    errors = []
    close_errors = []

    def send():
        try:
            tikhub.TikHubDriver(context, transport=transport).search_notes("本地")
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    def do_close():
        try:
            gate.close()
        except Exception as error:  # noqa: BLE001
            close_errors.append(error)

    closer = threading.Thread(target=do_close)
    worker = threading.Thread(target=send)
    lock_released = False
    try:
        worker.start()
        assert barrier.entered.wait(5.0)
        assert barrier.waits == 1
        assert lock.exists()
        assert gate.budget.snapshot()["reserved"] == 1
        assert transport.calls == []
        closer.start()
        deadline = time.monotonic() + 5.0
        while not gate._is_closing() and time.monotonic() < deadline:
            time.sleep(0.005)
        assert gate._is_closing() is True
        assert closer.is_alive()  # waiting behind the ledger lock wait
        lock.unlink()
        lock_released = True
        barrier.release.set()
    finally:
        if not lock_released and lock.exists():
            lock.unlink()
        barrier.release.set()
        if worker.is_alive():
            worker.join(5)
        if closer.is_alive():
            closer.join(5)
    assert not closer.is_alive() and not worker.is_alive()
    assert close_errors == []
    assert len(errors) == 1
    assert isinstance(errors[0], tikhub.TikHubBlocked)
    assert errors[0].reason in ("egress_closed", "stopped")
    assert transport.calls == []
    assert gate.is_open() is False
    assert gate.budget.snapshot()["spent"] == 0
    assert gate.budget.snapshot()["reserved"] == 0
    assert gate.outbound_count() == 0


def test_incomplete_existing_ledgers_lock_closed_and_preserve_files(tmp_path):
    context, gate = _paid_workspace(tmp_path / "budget-missing", budget=1)
    transport = FakeTikHub()
    driver = tikhub.TikHubDriver(context, transport=transport)
    driver.search_notes("本地")
    budget_file = context.base_dir / "run" / "budget.json"
    data = json.loads(budget_file.read_text(encoding="utf-8"))
    del data["spent"]
    budget_file.write_text(json.dumps(data), encoding="utf-8")
    before = budget_file.read_bytes()
    tikhub.reconcile_on_startup(context)
    snapshot = gate.budget.snapshot()
    assert snapshot["available"] == 0 and snapshot.get("abnormal") is True
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        tikhub.TikHubDriver(context, transport=transport).search_notes("本地")
    assert caught.value.reason == "budget_state_abnormal"
    assert len(transport.calls) == 1
    assert budget_file.read_bytes() == before

    # Egress ledger missing outbound is locked closed and preserved too.
    egress_file = context.base_dir / "run" / "egress.json"
    ego = json.loads(egress_file.read_text(encoding="utf-8"))
    del ego["outbound"]
    egress_file.write_text(json.dumps(ego), encoding="utf-8")
    ego_before = egress_file.read_bytes()
    assert gate.is_open() is False
    with pytest.raises(GateError):
        gate.outbound_count()
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        tikhub.TikHubDriver(context, transport=transport).search_notes("本地")
    assert caught.value.reason == "egress_state_abnormal"
    assert len(transport.calls) == 1
    assert egress_file.read_bytes() == ego_before

    # BSK usage file missing required fields is abnormal, not a fresh counter.
    bsk_context, _ = _bsk_workspace(tmp_path / "usage-missing")
    fake = FakeBsk()
    with _bsk_driver(bsk_context, fake) as driver:
        driver.search_notes("设计")
        driver.fetch_note(NOTE_A, include_comments=False)
    usage_file = bsk_context.base_dir / "run" / "bsk_usage.json"
    usage = json.loads(usage_file.read_text(encoding="utf-8"))
    usage.pop("loads")
    usage.pop("last_batch_at")
    usage_file.write_text(json.dumps(usage), encoding="utf-8")
    usage_before = usage_file.read_bytes()
    view = bsk.bsk_status(bsk_context)
    assert view["available"] is False and view["status"] == "state_abnormal"
    assert view["reason"] == "usage_state_abnormal"
    commands_before = len(fake.calls)
    with pytest.raises(bsk.BskBlocked) as caught:
        _bsk_driver(bsk_context, fake).search_notes("新批")
    assert caught.value.reason == "usage_state_abnormal"
    assert len(fake.calls) == commands_before
    assert usage_file.read_bytes() == usage_before


# --- P0: BSK login/risk/page/identity precedence ----------------------------


def test_bsk_login_risk_and_identity_signals_beat_ordinary_errors(tmp_path):
    def run_case(name, mutate):
        context, _ = _bsk_workspace(tmp_path / name)
        fake = FakeBsk()

        def replay(argv, *args):
            result = fake(argv, *args)
            if result.returncode:
                return result
            payload = json.loads(result.stdout)
            mutate(argv, payload, fake)
            return fake._ok(payload)

        try:
            with _bsk_driver(context, replay) as driver:
                driver.search_notes("本地")
                driver.fetch_note(NOTE_A, include_comments=True)
        except bsk.BskHumanRequired as caught:
            reason = caught.reason
        else:
            raise AssertionError("signal did not stop: %s" % name)
        assert reason == expected_reason[name]
        assert RiskGuard(context).walled() is True
        assert not any(
            ".comments-container .comment-item" in call["argv"]
            for call in fake.calls
        )
        return fake

    expected_reason = {
        "browser_loggedout": "login_required",
        "status_root_logged_out": "login_required",
        "status_title_logged_out": "login_required",
        "read_ref_logged_out": "login_required",
        "read_ref_title": "login_required",
        "read_ref_error_login": "login_required",
        "read_ref_error_tab_changed": "session_identity_changed",
        "swapped_query": "page_identity_changed",
        "click_logged_out": "login_required",
        "body_logged_out": "login_required",
        "author_title_signed_out": "login_required",
        "author_error_login": "login_required",
        "frame_other_note": "page_identity_changed",
    }

    def on(cmd, target):
        return lambda argv: argv[1] == cmd if target is None else (
            argv[1] == cmd and target in argv
        )

    cases = {
        "browser_loggedout": lambda argv, payload, fake: (
            payload["browsers"][0].update(logged_in=False)
            if argv[1] == "status"
            else None
        ),
        "status_root_logged_out": lambda argv, payload, fake: (
            payload.update(logged_in=False) if argv[1] == "status" else None
        ),
        "status_title_logged_out": lambda argv, payload, fake: (
            payload.update(title="未登录") if argv[1] == "status" else None
        ),
        "read_ref_logged_out": lambda argv, payload, fake: (
            payload.update(logged_in=False)
            if argv[1] == "read" and "--ref" in argv
            else None
        ),
        "read_ref_title": lambda argv, payload, fake: (
            payload.update(title="未登录")
            if argv[1] == "read" and "--ref" in argv
            else None
        ),
        "read_ref_error_login": lambda argv, payload, fake: (
            payload.update(
                error="ref missing",
                page_url="https://www.xiaohongshu.com/login",
            )
            if argv[1] == "read" and "--ref" in argv and "@e316" in argv
            else None
        ),
        "read_ref_error_tab_changed": lambda argv, payload, fake: (
            payload.update(error="ref missing", tab_id=2)
            if argv[1] == "read" and "--ref" in argv and "@e316" in argv
            else None
        ),
        "swapped_query": lambda argv, payload, fake: (
            payload.update(
                page_url="https://www.xiaohongshu.com/search_result?keyword=other"
            )
            if argv[1] == "read" and "--ref" in argv
            else None
        ),
        "click_logged_out": lambda argv, payload, fake: (
            payload.update(logged_in=False) if argv[1] == "click" else None
        ),
        "body_logged_out": lambda argv, payload, fake: (
            payload.update(logged_in=False)
            if argv[1] == "read" and "body" in argv
            else None
        ),
        "author_title_signed_out": lambda argv, payload, fake: (
            payload.update(title="未登录")
            if argv[1] == "read" and ".author-container a" in argv
            else None
        ),
        "author_error_login": lambda argv, payload, fake: (
            payload.update(
                error="selector missing",
                page_url="https://www.xiaohongshu.com/login",
            )
            if argv[1] == "read" and ".author-container a" in argv
            else None
        ),
        "frame_other_note": lambda argv, payload, fake: (
            payload.update(frame_url=fake.detail_url(NOTE_B))
            if argv[1] == "read" and ".author-container a" in argv
            else None
        ),
    }
    for name, mutate in cases.items():
        fake = run_case(name, mutate)
        if name.startswith("read_ref"):
            assert "click" not in fake.commands()
        if name in ("browser_loggedout", "status_root_logged_out", "status_title_logged_out"):
            assert fake.commands() == ["status"]
        if name == "click_logged_out":
            commands = fake.commands()
            assert commands[-1] == "click"
            assert "read" not in commands[commands.index("click") + 1 :]

    # navigate only changes the integer tab with no new context/observation.
    context, _ = _bsk_workspace(tmp_path / "navigate_tab")
    fake = FakeBsk()
    with _bsk_driver(context, fake) as driver:
        driver.search_notes("本地")
    rewind_bsk_batch_clock(context)
    fake.calls.clear()

    def replay_navigate(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if argv[1] == "navigate":
            payload.pop("context_id", None)
            payload.pop("observation_id", None)
            payload["tab_id"] = 2
        return fake._ok(payload)

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with _bsk_driver(context, replay_navigate) as driver:
            driver.search_notes("本地")
    assert caught.value.reason == "session_identity_changed"
    assert fake.commands()[-1] == "navigate"
    assert "read" not in fake.commands()
    assert RiskGuard(context).walled() is True

    # The normal 0.6.0 contract path is not sacrificed.
    normal_context, _ = _bsk_workspace(tmp_path / "normal-contract")
    normal_fake = FakeBsk()
    with _bsk_driver(normal_context, normal_fake) as driver:
        notes = driver.search_notes("本地")
        fetched = driver.fetch_note(NOTE_A, include_comments=True)
    assert [item["note_id"] for item in notes] == [NOTE_A]
    assert fetched["note"]["note_id"] == NOTE_A
    assert len(fetched["comments"]) == 1
    assert all(
        "--observation" not in call["argv"]
        for call in normal_fake.calls
        if call["argv"][0] == "read"
    )


# --- P1: paid identity, cache minimization, task/pack freeze, claims -------


def test_paid_detail_and_comment_identity_reject_conflicts_and_bad_shapes(tmp_path):
    def mutated(change):
        detail = app_v2_detail_data(NOTE_A)
        change(detail)
        return detail

    cases = {
        "nested_other": (
            mutated(
                lambda d: d["data"][0].update(id=NOTE_B)
            ),
            "note_identity_mismatch",
            1,
        ),
        "parent_other": (
            mutated(
                lambda d: d["data"][0].update(note_id=NOTE_B)
            ),
            "note_identity_mismatch",
            1,
        ),
        "mixed": (
            mutated(
                lambda d: d["data"][0].update(noteId=NOTE_B)
            ),
            "note_identity_mismatch",
            1,
        ),
        "old_echo_payload": (
            {
                "params": {"note_id": NOTE_A},
                "items": [
                    {
                        "id": NOTE_B,
                        "title": "B",
                        "desc": "B_ONLY",
                        "user": {"user_id": "other"},
                    }
                ],
            },
            "detail_unparseable",
            1,
        ),
    }
    for name, (detail_data, reason, expected_calls) in cases.items():
        context, gate = _paid_workspace(tmp_path / ("shape-" + name), budget=20)
        calls = []

        def handler(path, params, headers, timeout, detail_data=detail_data):
            calls.append(path)
            if path == tikhub.DETAIL_PATH:
                return {
                    "status": 200,
                    "json": {"code": 200, "data": detail_data},
                    "error": None,
                }
            return FakeTikHub().get(path, params, headers, timeout)

        driver = tikhub.TikHubDriver(
            context, transport=FakeTikHub(handler=handler)
        )
        driver.bind_task_scope(name)
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            driver.fetch_note(NOTE_A, include_comments=False)
        assert caught.value.reason == reason and caught.value.fatal is True
        assert len(calls) == expected_calls
        assert gate.budget.snapshot()["spent"] == 1
        assert gate.budget.snapshot()["reserved"] == 0

    comment_cases = {
        "comment_id": (
            {
                "note_id": NOTE_B,
                "comments": [{"id": COMMENT_B, "content": "B_ONLY"}],
            },
            "comment_identity_mismatch",
        ),
        "comment_other": (
            {"comments": [{"id": COMMENT_B, "noteId": NOTE_B, "content": "B_ONLY"}]},
            "comment_identity_mismatch",
        ),
        "bad_comment": (
            {"message": "synthetic unparseable"},
            "comment_unparseable",
        ),
    }
    valid_detail = app_v2_detail_data(NOTE_A)
    for name, (comment_data, reason) in comment_cases.items():
        context, gate = _paid_workspace(tmp_path / ("cshape-" + name), budget=20)
        calls = []

        def handler(path, params, headers, timeout, comment_data=comment_data):
            calls.append(path)
            if path == tikhub.DETAIL_PATH:
                return {
                    "status": 200,
                    "json": {"code": 200, "data": dict(valid_detail)},
                    "error": None,
                }
            if path == tikhub.COMMENTS_PATH:
                return {
                    "status": 200,
                    "json": {"code": 200, "data": comment_data},
                    "error": None,
                }
            return FakeTikHub().get(path, params, headers, timeout)

        driver = tikhub.TikHubDriver(
            context, transport=FakeTikHub(handler=handler)
        )
        driver.bind_task_scope(name)
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            driver.fetch_note(NOTE_A, include_comments=True)
        assert caught.value.reason == reason
        assert len(calls) == 2
        assert gate.budget.snapshot()["spent"] == 2
        assert gate.budget.snapshot()["reserved"] == 0

    context, gate = _paid_workspace(tmp_path / "valid-echo", budget=20)
    driver = tikhub.TikHubDriver(
        context,
        transport=FakeTikHub(
            handler=lambda path, params, headers, timeout: {
                "status": 200,
                "json": {
                    "code": 200,
                    "data": app_v2_detail_data(NOTE_A),
                },
                "error": None,
            }
        ),
    )
    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    assert fetched["note"]["note_id"] == NOTE_A
    assert fetched["note"]["body"] == "想找靠谱团队做方案，预算充足，欢迎推荐。"
    assert fetched["note"]["interactions"]["liked_count"] == "12"
    assert gate.budget.snapshot()["spent"] == 1


def test_paid_cache_minimizes_fields_and_refuses_bad_refresh_before_spend(tmp_path):
    context, gate = _paid_workspace(tmp_path / "cache-shape", budget=10)
    tag_key = "xsec_" + "token"

    def handler(path, params, headers, timeout):
        result = FakeTikHub().get(path, params, headers, timeout)
        if path == tikhub.DETAIL_PATH:
            card = result["json"]["data"]["data"][0]
            card["comments"] = [
                {"content": "SYNTHETIC_EMBEDDED", tag_key: "SYNTHETIC_TAG"}
            ]
            card["content"] = "SYNTHETIC_EMBEDDED"
            card["user"][tag_key] = "SYNTHETIC_TAG"
        if path == tikhub.COMMENTS_PATH:
            result["json"]["data"]["data"]["comments"][0][tag_key] = (
                "SYNTHETIC_COMMENT_TAG"
            )
        return result

    transport = FakeTikHub(handler=handler)
    driver = tikhub.TikHubDriver(context, transport=transport)
    driver.bind_task_scope("task")
    first = driver.fetch_note(NOTE_A, include_comments=False)
    assert first["comments"] == []
    cache_file = next(
        (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    text = cache_file.read_text(encoding="utf-8")
    assert "SYNTHETIC_TAG" not in text and "SYNTHETIC_EMBEDDED" not in text
    assert len(transport.calls) == 1
    second = driver.fetch_note(NOTE_A, include_comments=True)
    assert len(second["comments"]) == 1
    text = cache_file.read_text(encoding="utf-8")
    assert "SYNTHETIC_COMMENT_TAG" not in text
    assert len(transport.calls) == 2
    cached = json.loads(text)
    cached["notes"][NOTE_A]["note"].update(
        note_id=NOTE_B, body="OTHER_SYNTHETIC"
    )
    cache_file.write_text(json.dumps(cached), encoding="utf-8")
    calls_before = len(transport.calls)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == "cache_state_abnormal"
    assert len(transport.calls) == calls_before
    assert gate.budget.snapshot()["spent"] == 2

    # Corrupt cache with refresh=true fails closed before any new paid request.
    context2, gate2 = _paid_workspace(tmp_path / "cache-refresh", budget=5)
    transport2 = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": {"code": 200, "data": {"items": []}},
            "error": None,
        }
    )
    driver2 = tikhub.TikHubDriver(context2, transport=transport2)
    driver2.bind_task_scope("demo")
    driver2.search_notes("本地")
    cache2 = next(
        (context2.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    cache2.write_text("{", encoding="utf-8")
    before = cache2.read_bytes()
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver2.search_notes("本地")
    assert caught.value.reason == "cache_state_abnormal"
    driver2.bind_task_scope("demo", refresh=True)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver2.search_notes("本地")
    assert caught.value.reason == "cache_state_abnormal"
    assert len(transport2.calls) == 1
    assert gate2.budget.snapshot()["spent"] == 1
    assert cache2.read_bytes() == before


def test_task_pack_freeze_rejects_cross_pack_start_and_resume_before_cost(tmp_path):
    fake_bsk = FakeBsk()
    fake_tikhub = FakeTikHub()
    handle, client = _start_service(
        tmp_path / "actual",
        fake_bsk=fake_bsk,
        fake_tikhub=fake_tikhub,
        fake_llm=FakeLLM(quote="想找靠谱团队做方案"),
        budget=42,
    )
    try:
        first = _started_run(
            client,
            "bsk",
            task_id=None,
            options={"include_comments": False},
        )
        assert first["status"] == "completed"
        task_id = first["task_id"]
        code, doc = raw(
            handle.port,
            "GET",
            "/api/v1/query-plan?pack=travel&version=1.0.0&task_id=" + task_id,
            credential=handle.credential(),
        )
        assert code == 400 and doc.get("error") == "task_pack_mismatch"
        code, doc = _post_run(
            handle,
            {
                "pack": {"name": "travel", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": task_id,
                "options": {"include_comments": False},
            },
        )
        assert code == 400 and "task_pack_mismatch" in json.dumps(doc)
        assert fake_tikhub.calls == []
        assert EgressGate(handle.context).budget.snapshot()["spent"] == 0
        preview = client.v1_query_plan(
            pack="design", version="1.0.0", task_id=task_id, max_queries=2
        )
        assert preview["ok"] is True
        travel_preview = client.v1_query_plan(
            pack="travel", version="1.0.0", max_queries=1
        )
        assert travel_preview["ok"] is True
    finally:
        handle.stop()

    waiting = threading.Event()
    go = threading.Event()
    blocking_bsk = FakeBsk()
    fake_tikhub2 = FakeTikHub()

    def blocking_exec(argv, *args):
        if ".author-container a" in argv:
            waiting.set()
            assert go.wait(8)
        return blocking_bsk(argv, *args)

    handle2, client2 = _start_service(
        tmp_path / "stopped",
        fake_bsk=blocking_exec,
        fake_tikhub=fake_tikhub2,
        fake_llm=FakeLLM(),
        budget=42,
    )
    try:
        started = client2.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {"include_comments": False},
            }
        )
        assert waiting.wait(8)
        client2.v1_stop_run(started["run_id"])
        go.set()
        stopped = wait_run(client2, started["run_id"], timeout=10)
        assert stopped["status"] == "stopped"
        assert stopped["counts"]["judged_total"] == 0
        task_id2 = stopped["task_id"]
        code, doc = _post_run(
            handle2,
            {
                "pack": {"name": "travel", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": task_id2,
                "options": {"include_comments": False},
            },
        )
        assert code == 400 and "task_pack_mismatch" in json.dumps(doc)
        assert fake_tikhub2.calls == []
        assert scalar(handle2, "SELECT COUNT(*) FROM judgments") == 0
        rewind_bsk_batch_clock(handle2)
        resumed = _started_run(
            client2,
            "bsk",
            task_id=task_id2,
            options={"include_comments": False},
        )
        assert resumed["status"] == "completed"
        assert resumed["counts"]["judged_total"] == 1
        assert resumed["counts"]["skipped_reads"] == 1
        assert client2.v1_rejudge_queue()["count"] == 0
        lead = client2.v1_leads()["leads"][0]
        assert lead["state"] == "pending_review"
    finally:
        handle2.stop()


def test_query_planner_isolates_chinese_tasks_and_counts_consecutive_zero(tmp_path):
    context = WorkspaceContext.open(
        tmp_path / "planner", mode="self-hosted", client="default", create=True
    )
    from deepsale.packs.registry import PackRegistry

    registry = PackRegistry(context, builtin_packs_dir=REPO / "packs")
    design = registry.load("design", "1.0.0")
    zero = {"discovered": 1, "fetched": 1, "kept": 0, "rejected": 1}
    for _ in range(2):
        query_planner.record_run(
            context, design, task_id="客户甲", outcomes={"查询甲": zero}
        )
    query_planner.record_run(
        context,
        design,
        task_id="客户乙",
        outcomes={"查询甲": {"discovered": 1, "fetched": 1, "kept": 1, "rejected": 0}},
    )
    plan_a = query_planner.build_plan(
        context,
        design,
        {"task_id": "客户甲", "goal": "海报设计"},
        histogram={},
        max_queries=2,
    )
    plan_b = query_planner.build_plan(
        context,
        design,
        {"task_id": "客户乙", "goal": "海报设计"},
        histogram={},
        max_queries=2,
    )
    assert "查询甲" in plan_a["word_audit"]["suggested_drops"]
    assert "查询甲" not in plan_b["word_audit"]["suggested_drops"]
    files = sorted(
        path.name
        for path in (context.base_dir / "config" / "query_plans").glob("*.json")
    )
    assert len(files) == 2 and len(set(files)) == 2
    identities = set()
    for path in (context.base_dir / "config" / "query_plans").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["version"] == 1
        assert data["pack"] == {"name": "design", "version": "1.0.0"}
        identities.add(data["task_id"])
    assert identities == {"客户甲", "客户乙"}

    # Consecutive zero runs, not a lifetime kept counter, drive suggestions.
    consecutive = "task-consecutive"
    for outcome in (
        {"discovered": 1, "fetched": 1, "kept": 1, "rejected": 0},
        zero,
    ):
        query_planner.record_run(
            context, design, task_id=consecutive, outcomes={"查询甲": outcome}
        )
    plan = query_planner.build_plan(
        context,
        design,
        {"task_id": consecutive, "goal": "海报设计"},
        histogram={},
        max_queries=2,
    )
    assert "查询甲" not in plan["word_audit"]["suggested_drops"]
    query_planner.record_run(
        context, design, task_id=consecutive, outcomes={"查询甲": zero}
    )
    plan = query_planner.build_plan(
        context,
        design,
        {"task_id": consecutive, "goal": "海报设计"},
        histogram={},
        max_queries=2,
    )
    assert "查询甲" in plan["word_audit"]["suggested_drops"]


class _BlockingLLM:
    def __init__(self, quote="假引用"):
        self.inner = FakeLLM(quote=quote)
        self.calls = 0
        self.block = False
        self.entered = threading.Event()
        self.resume = threading.Event()
        self.ends = []

    def __call__(self, request, timeout=None):
        self.calls += 1
        if self.block and not self.entered.is_set():
            self.entered.set()
            assert self.resume.wait(8)
        response = self.inner(request, timeout)
        self.ends.append(datetime.now().astimezone())
        return response


def test_concurrent_rejudge_and_source_rerun_claim_once_either_order(tmp_path):
    for order in ("manual_first", "rerun_first"):
        model = _BlockingLLM()
        handle, client = _start_service(
            tmp_path / order,
            fake_bsk=FakeBsk(),
            fake_tikhub=FakeTikHub(),
            fake_llm=model,
            budget=10,
        )
        try:
            first = _started_run(
                client,
                "tikhub",
                options={"include_comments": False},
            )
            assert first["status"] == "completed"
            assert first["counts"]["needs_rejudge"] == 1
            task_id = first["task_id"]
            assert model.calls == 1
            assert client.v1_rejudge_queue()["count"] == 1
            model.block = True
            payload = {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": task_id,
                "options": {"include_comments": False},
            }
            if order == "manual_first":
                with ThreadPoolExecutor(1) as pool:
                    manual_future = pool.submit(
                        client.v1_rejudge_run, {"actor": "human"}
                    )
                    assert model.entered.wait(8)
                    assert model.calls == 2
                    code, doc = _post_run(handle, payload)
                    assert code == 200
                    rerun = wait_run(client, doc["run_id"], timeout=10)
                    assert rerun["status"] == "completed"
                    assert model.calls == 2
                    model.resume.set()
                    manual = manual_future.result(timeout=10)
                assert manual["results"][0]["status"] == "still_failing"
            else:
                code, doc = _post_run(handle, payload)
                assert code == 200
                assert model.entered.wait(8)
                assert model.calls == 2
                manual = client.v1_rejudge_run({"actor": "human"})
                assert manual["results"][0]["status"] == "skipped"
                assert manual["model_calls"] == 0
                assert model.calls == 2
                model.resume.set()
                rerun = wait_run(client, doc["run_id"], timeout=10)
                assert rerun["status"] == "completed"
            assert model.calls == 2
            rows_after = rows(
                handle, "SELECT failure_count FROM judgments ORDER BY judgment_id"
            )
            assert [row["failure_count"] for row in rows_after] == [2]
        finally:
            handle.stop()


def test_failure_timestamps_and_backoff_use_actual_failure_moment(
    tmp_path, monkeypatch
):
    from deepsale import judge as judge_module
    from deepsale import rejudge as rejudge_module

    # Controlled clock: both responses return just before a second boundary and
    # the product handles each failure just after it. The stored timestamps have
    # second granularity, so the stored failure second may legitimately be
    # slightly later than the simulated response-return time.
    real_now = datetime.now().astimezone()
    base = real_now.replace(microsecond=0) + timedelta(minutes=5)
    first_end = base + timedelta(seconds=0, microseconds=992218)
    first_failure = base + timedelta(seconds=1, microseconds=7218)
    second_end = base + timedelta(seconds=60, microseconds=992218)
    second_failure = base + timedelta(seconds=61, microseconds=7218)
    clock = {"now": None}
    ends = []

    class ControlledDateTime:
        @staticmethod
        def now():
            assert clock["now"] is not None
            return clock["now"]

    class ControlledFailureLLM:
        def __init__(self):
            self.inner = FakeLLM(quote="假引用")
            self.calls = 0

        def __call__(self, request, timeout=None):
            self.calls += 1
            response = self.inner(request, timeout)
            if self.calls == 1:
                ends.append(first_end)
                clock["now"] = first_failure
            elif self.calls == 2:
                ends.append(second_end)
                clock["now"] = second_failure
            else:
                raise AssertionError("unexpected extra model call")
            return response

    monkeypatch.setattr(judge_module, "datetime", ControlledDateTime)
    monkeypatch.setattr(rejudge_module, "datetime", ControlledDateTime)
    model = ControlledFailureLLM()
    handle, client = _start_service(
        tmp_path / "timing",
        fake_bsk=FakeBsk(),
        fake_tikhub=FakeTikHub(),
        fake_llm=model,
    )
    try:
        first = _started_run(
            client, "bsk", options={"include_comments": False}
        )
        assert first["status"] == "completed"
        assert first["counts"]["needs_rejudge"] == 1
        assert model.calls == 1
        row = rows(
            handle,
            "SELECT failure_count, last_failure_at, next_retry_at FROM judgments",
        )[0]
        last = datetime.fromisoformat(row["last_failure_at"])
        nxt = datetime.fromisoformat(row["next_retry_at"])
        assert row["failure_count"] == 1
        assert ends == [first_end]
        assert first_end < first_failure  # response returned before processing
        assert last <= first_failure  # stored value is truncated to seconds
        assert first_failure - last < timedelta(seconds=1)
        assert last == first_failure.replace(microsecond=0)
        assert last > first_end  # deterministic cross-second boundary case
        assert nxt == last + timedelta(seconds=30)
        assert nxt == (first_failure + timedelta(seconds=30)).replace(microsecond=0)
        manual = client.v1_rejudge_run({"actor": "human"})
        assert manual["results"][0]["status"] == "still_failing"
        assert model.calls == 2
        row = rows(
            handle,
            "SELECT failure_count, last_failure_at, next_retry_at FROM judgments",
        )[0]
        last = datetime.fromisoformat(row["last_failure_at"])
        nxt = datetime.fromisoformat(row["next_retry_at"])
        assert row["failure_count"] == 2
        assert ends == [first_end, second_end]
        assert second_end < second_failure
        assert last <= second_failure
        assert second_failure - last < timedelta(seconds=1)
        assert last == second_failure.replace(microsecond=0)
        assert last > second_end
        assert nxt == last + timedelta(seconds=60)
        assert nxt == (second_failure + timedelta(seconds=60)).replace(microsecond=0)
    finally:
        handle.stop()


def test_detail_failures_accumulate_until_whole_batch_success_resets(tmp_path):
    fake = FakeBsk(fail_env_on={"click": "offline failure"})
    handle, client = _start_service(
        tmp_path / "detail-streak",
        fake_bsk=fake,
        bsk_extra=("DEEPSALE_BSK_COOLDOWN_S=0",),
    )
    try:
        first = _started_run(
            client, "bsk", options={"include_comments": False}
        )
        assert first["status"] == "failed"
        assert first["error"] == "environment_error: bsk_cli_exit [command=click exit=1]"
        assert "offline failure" not in first["error"]
        assert bsk.EnvironmentGuard(handle.context).status()["streak"] == 1
        assert RiskGuard(handle.context).walled() is False
        rewind_bsk_batch_clock(handle)
        second = _started_run(
            client, "bsk", options={"include_comments": False}
        )
        assert second["status"] == "failed"
        assert second["stage"] == "circuit_open"
        assert bsk.EnvironmentGuard(handle.context).status()["streak"] == 2
        assert RiskGuard(handle.context).walled() is True
    finally:
        handle.stop()

    fake2 = FakeBsk(fail_env_on={"click": "offline failure"})
    handle2, client2 = _start_service(
        tmp_path / "detail-reset",
        fake_bsk=fake2,
        bsk_extra=("DEEPSALE_BSK_COOLDOWN_S=0",),
    )
    try:
        failed = _started_run(
            client2, "bsk", options={"include_comments": False}
        )
        assert failed["status"] == "failed"
        assert bsk.EnvironmentGuard(handle2.context).status()["streak"] == 1
        rewind_bsk_batch_clock(handle2)
        fake2.fail_env_on = {}
        ok = _started_run(client2, "bsk", options={"include_comments": False})
        assert ok["status"] == "completed"
        assert bsk.EnvironmentGuard(handle2.context).status()["streak"] == 0
        rewind_bsk_batch_clock(handle2)
        fake2.note_id = NOTE_B
        fake2.fail_env_on = {"click": "offline failure"}
        failed_again = _started_run(
            client2, "bsk", options={"include_comments": False}
        )
        assert failed_again["status"] == "failed"
        assert bsk.EnvironmentGuard(handle2.context).status()["streak"] == 1
        assert RiskGuard(handle2.context).walled() is False
    finally:
        handle2.stop()


def test_bsk_cli_diagnostic_whitelist_and_fallback(tmp_path) -> None:
    good = bsk.BskCliError(
        "bsk_cli_exit", cli_command="status", exit_code=7
    )
    assert source_runs._bsk_cli_diagnostic(good) == " [command=status exit=7]"
    assert source_runs._bsk_cli_diagnostic(bsk.BskCliError("bsk_cli_exit")) == ""
    for bad_command in ("status --json", "rm -rf /", "", "STATUS", None):
        bad = bsk.BskCliError(
            "bsk_cli_exit", cli_command=bad_command, exit_code=7
        )
        assert source_runs._bsk_cli_diagnostic(bad) == ""
    for bad_exit in (True, -1, 256, "7", 999999999999, None):
        bad = bsk.BskCliError(
            "bsk_cli_exit", cli_command="status", exit_code=bad_exit
        )
        assert source_runs._bsk_cli_diagnostic(bad) == ""

    fake = FakeBsk(fail_env_on={"status": "SECRET_STDERR_TOKEN --api-key=LEAK"})
    handle, client = _start_service(tmp_path / "bsk-diag", fake_bsk=fake)
    try:
        run = _started_run(client, "bsk", options={"include_comments": False})
        assert run["status"] == "failed"
        assert run["error"] == "environment_error: bsk_cli_exit [command=status exit=1]"
        assert "SECRET_STDERR_TOKEN" not in run["error"]
        assert "LEAK" not in run["error"]
        assert "DEEPSALE" not in run["error"]
    finally:
        handle.stop()


# --- P1: trial 42 scope, normal budget lifetime, cross-process atomicity ----


def test_normal_workspace_keeps_budget_history_beyond_42_and_trial_cap_is_atomic(
    tmp_path,
):
    context, gate = _paid_workspace(tmp_path / "normal", budget=80)
    empty = lambda path, params, headers, timeout: {
        "status": 200,
        "json": {"code": 200, "data": {"items": []}},
        "error": None,
    }
    fake = FakeTikHub(handler=empty)
    for batch in range(2):
        driver = tikhub.TikHubDriver(context, transport=fake)
        for index in range(21):
            driver.search_notes("离线-%d-%d" % (batch, index))
    assert len(fake.calls) == 42
    assert gate.budget.snapshot()["spent"] == 42
    gate.budget.set_budget(100)
    gate.open()
    status = tikhub.tikhub_status(context)
    assert status["status"] == "ready" and status["available"] is True
    assert status["trial"] is None
    tikhub.TikHubDriver(context, transport=fake).search_notes("额外")
    assert len(fake.calls) == 43
    assert gate.budget.snapshot() == {
        "budget": 100,
        "reserved": 0,
        "spent": 43,
        "available": 57,
    }

    trial_root = tmp_path / "trial-race" / "inst"
    trial_context = WorkspaceContext.open(
        trial_root, mode="self-hosted", client="default", create=True
    )
    trial_context.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=synthetic\n", encoding="utf-8"
    )
    trial_gate = EgressGate(trial_context)
    trial_gate.budget.set_budget(70)
    trial_gate.open()
    tikhub.ensure_trial_setting(
        trial_context, max_requests=42, budget_cents=42
    )
    trial_fake = FakeTikHub(handler=empty)
    for index in range(41):
        tikhub.TikHubDriver(trial_context, transport=trial_fake).search_notes(
            "试用-%d" % index
        )
    assert trial_gate.outbound_count() == 41
    script = (
        "import sys\n"
        "from deepsale.workspace import WorkspaceContext\n"
        "from deepsale.drivers import xhs_tikhub as T\n"
        "x=WorkspaceContext.open(sys.argv[1], mode='self-hosted', client='default')\n"
        "class Empty:\n"
        "    def get(self, *a):\n"
        "        return {'status':200,'json':{'code':200,'data':{'items':[]}},'error':None}\n"
        "try:\n"
        "    T.TikHubDriver(x, transport=Empty()).search_notes('race-'+sys.argv[2])\n"
        "    print('ok')\n"
        "except T.TikHubBlocked as error:\n"
        "    print('blocked:'+error.reason)\n"
    )
    children = [
        subprocess.Popen(
            [sys.executable, "-B", "-c", script, str(trial_context.root), str(i)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i in range(2)
    ]
    results = [child.communicate(timeout=30) for child in children]
    outputs = [out.strip() for out, _err in results]
    errors = [err.strip() for _out, err in results]
    assert all(child.returncode == 0 for child in children), (outputs, errors)
    assert sorted(outputs) in (
        ["blocked:budget_exhausted", "ok"],
        ["blocked:request_limit_reached", "ok"],
    )
    assert trial_gate.outbound_count() == 42
    assert trial_gate.budget.snapshot()["spent"] == 42
    assert trial_gate.budget.snapshot()["reserved"] == 0
