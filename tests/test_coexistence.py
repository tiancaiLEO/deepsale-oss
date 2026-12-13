"""1B / B1: real service lifecycle next to a simulated legacy instance.

A test double that stands in for the running private installation serves a
temporary loopback port and keeps a local timing task writing a monotonic
sequence. The new instance is started in its own Python process, exercised,
stopped, crashed, restarted and mis-connected while that double keeps running.
Protected files are hashed before and after; the legacy port must never appear
in a connect log.
"""

from __future__ import annotations

import os
import socket
import stat
import sys
import time
from pathlib import Path

import pytest

import b1_harness as H
from deepsale import runtime as R
from deepsale import service as S
from deepsale import workspace as W

SELF = W.SELF_HOSTED
AGENCY = W.AGENCY
HOST = "127.0.0.1"


def new_instance(root: Path, *, instance_id: str, mode: str = SELF, clients=(), client: str = "default"):
    return R.start_instance(
        root=root,
        mode=mode,
        clients=clients,
        client=client,
        instance_id=instance_id,
        timeout=25.0,
    )


def test_failed_start_releases_the_lock_and_its_own_files(tmp_path: Path) -> None:
    root = tmp_path / "aborted"
    ctx = W.WorkspaceContext.open(root, mode=SELF)
    with pytest.raises(R.StartupFailed) as failed:
        R.start_instance(root=root, instance_id="b1-aborted", timeout=0.0)
    aborted_exit = getattr(failed.value, "aborted_exit_code", None)
    assert aborted_exit == 0
    assert not ctx.session_path.exists()
    assert not ctx.service_path.exists()
    assert not ctx.stop_path.exists()
    left_behind = {
        "session_left": ctx.session_path.exists(),
        "service_left": ctx.service_path.exists(),
        "stop_flag_left": ctx.stop_path.exists(),
    }
    recovered = new_instance(root, instance_id="b1-after-abort")
    try:
        assert recovered.client().handshake()["verified"] is True
        holder = H.read_json(ctx.lock_path)
        assert holder["instance_id"] == "b1-after-abort"
        assert holder["pid"] == recovered.process.pid
        H.record(
            "failed_start",
            {
                "aborted_exit_code": aborted_exit,
                **left_behind,
                "recovered_instance": holder["instance_id"],
                "recovered_pid_matches": holder["pid"] == recovered.process.pid,
            },
        )
    finally:
        assert recovered.stop() == 0


def test_instance_identity_and_the_reusable_close_entry(tmp_path: Path) -> None:
    with pytest.raises(R.InstanceError) as blank:
        R.new_identity(mode=SELF, client="default", instance_id="")
    with pytest.raises(R.InstanceError):
        R.new_identity(mode=SELF, client="default", instance_id="bad id")
    root = tmp_path / "identity"
    instance = new_instance(root, instance_id="b1-entry")
    foreign_run = instance.context.base_dir / "run" / "owned-by-someone-else.json"
    foreign_root = instance.context.root / "notes.txt"
    foreign_run.write_text("keep", encoding="utf-8")
    foreign_root.write_text("keep", encoding="utf-8")
    session = H.read_json(instance.context.session_path)
    identity = instance.identity.public()
    code = R.stop_instance(instance)
    assert code == 0
    assert foreign_run.is_file() and foreign_root.is_file()
    H.record(
        "identity_and_close",
        {
            "blank_instance_id_error": type(blank.value).__name__,
            "instance_id": identity["instance_id"],
            "workspace": identity["workspace"],
            "start_nonce_length": len(identity["start_nonce"]),
            "session_token_length": len(session["token"]),
            "close_exit_code": code,
            "foreign_files_kept": [foreign_run.is_file(), foreign_root.is_file()],
        },
    )


def test_new_instance_runs_alongside_the_legacy_double(legacy, tmp_path: Path) -> None:
    before = legacy.observe()
    instance = new_instance(tmp_path / "alpha", instance_id="b1-alpha")
    try:
        client = instance.client()
        peer = client.identity()
        assert peer["instance_id"] == "b1-alpha"
        assert peer["workspace"] == "%s/default" % SELF
        assert peer["pid"] == instance.process.pid
        assert instance.port != legacy.port
        handshake = client.handshake()
        assert handshake["verified"] is True
        first = client.business(1)
        second = client.business(2)
        stats = client.stats()
        assert first["business_count"] == 1
        assert second["business_count"] == 2
        assert stats["business_count"] == 2
        assert stats["pid"] == instance.process.pid
        time.sleep(0.1)
        after = legacy.observe()
        assert after["alive"] is True
        assert after["contiguous"] is True
        assert after["gaps"] == 0
        assert after["ticks"] > before["ticks"]
        assert after["hashes"] == before["hashes"]
        assert after["requests"] == before["requests"] == 0
        H.record(
            "parallel_start",
            {
                "instance_port": instance.port,
                "legacy_port": legacy.port,
                "peer": {k: peer[k] for k in ("instance_id", "workspace", "pid")},
                "handshake_verified": handshake["verified"],
                "business_after_two": stats["business_count"],
                "legacy_ticks_before": before["ticks"],
                "legacy_ticks_after": after["ticks"],
                "legacy_first_last": [after["first_index"], after["last_index"]],
                "legacy_monotonic": [after["first_monotonic"], after["last_monotonic"]],
                "legacy_gaps": after["gaps"],
                "legacy_hashes_equal": after["hashes"] == before["hashes"],
                "legacy_alive": after["alive"],
                "legacy_requests": after["requests"],
            },
        )
    finally:
        assert instance.stop() == 0


def test_normal_stop_exits_cleanly_and_releases_the_port(legacy, tmp_path: Path) -> None:
    before = legacy.observe()
    instance = new_instance(tmp_path / "stopped", instance_id="b1-stop")
    assert instance.client().handshake()["verified"] is True
    port = instance.port
    code = instance.stop()
    assert code == 0
    assert instance.alive() is False
    with pytest.raises((S.PeerRejected, OSError)) as closed:
        S.probe_identity(HOST, port)
    time.sleep(0.1)
    after = legacy.observe()
    assert after["alive"] is True and after["contiguous"] is True
    assert after["hashes"] == before["hashes"]
    H.record(
        "normal_stop",
        {
            "exit_code": code,
            "alive_after_stop": instance.alive(),
            "port_error": type(closed.value).__name__,
            "legacy_alive": after["alive"],
            "legacy_ticks_before": before["ticks"],
            "legacy_ticks_after": after["ticks"],
            "legacy_monotonic": [after["first_monotonic"], after["last_monotonic"]],
            "legacy_hashes_equal": after["hashes"] == before["hashes"],
            "legacy_requests": after["requests"],
        },
    )


def test_conflicting_start_is_refused_without_disturbing_the_running_one(legacy, tmp_path: Path) -> None:
    root = tmp_path / "conflict"
    first = new_instance(root, instance_id="b1-owner")
    try:
        baseline = first.client().stats()
        with pytest.raises(R.InstanceBusy) as busy:
            new_instance(root, instance_id="b1-second")
        assert busy.value.holder["pid"] == first.process.pid
        assert getattr(busy.value, "exit_code", None) == R.EXIT_BUSY
        after = first.client().stats()
        assert after["business_count"] == baseline["business_count"]
        assert first.alive() is True
        H.record(
            "start_conflict",
            {
                "holder_pid": busy.value.holder["pid"],
                "owner_pid": first.process.pid,
                "loser_exit_code": getattr(busy.value, "exit_code", None),
                "business_before": baseline["business_count"],
                "business_after": after["business_count"],
                "owner_alive": first.alive(),
            },
        )
    finally:
        assert first.stop() == 0


def test_crash_of_our_own_child_leaves_a_reclaimable_lock(legacy, scripts: Path, tmp_path: Path) -> None:
    root = tmp_path / "crash"
    ctx = W.WorkspaceContext.open(root, mode=SELF)
    holder_script = H.write_script(scripts, "lock_holder_session.py", H.LOCK_HOLDER)
    holder = H.spawn(holder_script, H.CORE_DIR, root, SELF, "default", "crashed-holder", cwd=tmp_path)
    try:
        ready = H.wait_until(lambda: H.read_json(root / "holder-ready.json"))
        assert ready["busy"] is False
        contender = R.new_identity(mode=SELF, client="default", instance_id="probe", pid=os.getpid())
        with pytest.raises(R.InstanceBusy):
            R.InstanceLock.acquire(ctx.lock_path, contender)
        crash_code = H.finish(holder, "crash")
        assert crash_code == 3
        recovered = new_instance(root, instance_id="b1-recovered")
        try:
            assert recovered.client().handshake()["verified"] is True
            H.record(
                "crash_recovery",
                {
                    "crash_exit_code": crash_code,
                    "holder_pid": ready["pid"],
                    "recovered_instance": recovered.identity.instance_id,
                    "recovered_port": recovered.port,
                    "legacy_alive": legacy.proc.poll() is None,
                },
            )
        finally:
            assert recovered.stop() == 0
    finally:
        if holder.poll() is None:
            H.finish(holder, "crash")


def test_wrong_connect_only_reaches_the_handshake(legacy, scripts: Path, tmp_path: Path) -> None:
    fake_script = H.write_script(scripts, "fake_server.py", H.FAKE_SERVER)
    ports: dict[str, int] = {}
    procs = {}
    for mode in ("plain_ok", "impostor"):
        state = tmp_path / ("fake-" + mode)
        proc = H.spawn(fake_script, mode, state, cwd=state.parent)
        procs[mode] = proc
        ready = H.wait_until(lambda state=state: H.read_json(state / "ready.json"))
        ports[mode] = int(ready["port"])
    try:
        with pytest.raises(S.PeerRejected):
            S.probe_identity(HOST, ports["plain_ok"])
        expected = {
            "instance_id": "b1-expected",
            "workspace": "%s/default" % SELF,
            "start_nonce": "fictional-nonce",
            "pid": 1,
            "port": ports["plain_ok"],
        }
        with pytest.raises(S.PeerRejected):
            S.InstanceClient(HOST, ports["plain_ok"], expected, "fictional-token").handshake()
        impostor = dict(expected)
        impostor["port"] = ports["impostor"]
        with pytest.raises(S.IdentityMismatch):
            S.InstanceClient(HOST, ports["impostor"], impostor, "fictional-token").handshake()

        real = new_instance(tmp_path / "real", instance_id="b1-real")
        try:
            peer = real.client().identity()
            wrong = dict(peer)
            wrong["instance_id"] = "b1-somebody-else"
            with pytest.raises(S.IdentityMismatch):
                S.InstanceClient(HOST, real.port, wrong, "fictional-token").handshake()
            real_stats = real.client().stats()
            assert real_stats["business_count"] == 0
        finally:
            assert real.stop() == 0

        lines = {
            mode: (tmp_path / ("fake-" + mode) / "requests.txt").read_text(encoding="utf-8").splitlines()
            for mode in procs
        }
        for mode, rows in lines.items():
            for row in rows:
                method, path, code, auth = row.split()
                assert path in ("/identity", "/challenge"), (mode, row)
                assert code == "200"
                assert auth == "auth=0"
        H.record(
            "wrong_connect",
            {
                "plain_health_body": "ok",
                "identity_requests_plain": lines["plain_ok"],
                "identity_requests_impostor": lines["impostor"],
                "business_requests": 0,
                "credential_requests": 0,
                "real_business_after_mismatch": real_stats["business_count"],
            },
        )
    finally:
        for proc in procs.values():
            if proc.poll() is None:
                H.finish(proc, "stop")


def test_restart_rejects_reused_credentials(legacy, tmp_path: Path) -> None:
    root = tmp_path / "restart"
    first = new_instance(root, instance_id="b1-first")
    previous = H.read_json(first.context.session_path)
    previous_identity = first.expected_identity()
    assert first.stop() == 0
    second = new_instance(root, instance_id="b1-second")
    try:
        expected = second.expected_identity()
        with pytest.raises(S.ServiceError) as rejected:
            S.InstanceClient(HOST, second.port, expected, previous["token"]).handshake()
        assert "proof_invalid" in str(rejected.value)
        stale = {
            "instance_id": previous_identity["instance_id"],
            "workspace": previous_identity["workspace"],
            "start_nonce": previous_identity["start_nonce"],
            "pid": previous_identity["pid"],
            "port": previous_identity["port"],
        }
        with pytest.raises(S.IdentityMismatch):
            S.InstanceClient(HOST, second.port, stale, previous["token"]).identity()
        stats = second.client().stats()
        assert stats["business_count"] == 0
        H.record(
            "restart",
            {
                "first_instance": previous_identity["instance_id"],
                "second_instance": second.identity.instance_id,
                "reused_token_error": str(rejected.value),
                "stale_identity_rejected": True,
                "business_after_reuse": stats["business_count"],
            },
        )
    finally:
        assert second.stop() == 0


def test_forbidden_addresses_are_refused_before_any_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list = []

    def tripwire(*args, **kwargs):
        calls.append(args)
        raise AssertionError("a network call was attempted")

    monkeypatch.setattr(socket, "create_connection", tripwire)
    cases = [
        ("127.0.0.1", 8520),
        ("127.0.0.1", 0),
        ("127.0.0.1", 65536),
        ("0.0.0.0", 9000),
        ("localhost", 9000),
        ("192.0.2.1", 9000),
        ("::1", 9000),
        ("example.invalid", 9000),
    ]
    refused = []
    for host, port in cases:
        with pytest.raises(S.ForbiddenAddress) as error:
            S.probe_identity(host, port)
        refused.append([host, port, error.value.code])
    assert calls == []
    with pytest.raises(S.ForbiddenAddress):
        S.check_bind("0.0.0.0", 0)
    with pytest.raises(S.ForbiddenAddress):
        S.check_bind(HOST, 8520)
    with pytest.raises(S.ForbiddenAddress):
        S.check_endpoint(HOST, 8520)
    H.record("forbidden_addresses", {"refused": refused, "socket_calls": len(calls)})


def test_proxy_settings_are_ignored_and_redirects_are_not_followed(
    legacy, scripts: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    instance = new_instance(tmp_path / "direct", instance_id="b1-direct")
    redirect_script = H.write_script(scripts, "redirect_server.py", H.FAKE_SERVER)
    state = tmp_path / "fake-redirect"
    redirect = H.spawn(redirect_script, "redirect", state, cwd=state.parent)
    try:
        assert instance.client().handshake()["verified"] is True
        assert instance.client().business(1)["business_count"] == 1
        ready = H.wait_until(lambda: H.read_json(state / "ready.json"))
        with pytest.raises(S.PeerRejected) as rejected:
            S.probe_identity(HOST, int(ready["port"]))
        assert rejected.value.status == 302
        rows = (state / "requests.txt").read_text(encoding="utf-8").splitlines()
        assert len(rows) == 1, rows
        assert rows[0].split()[2] == "302"
        assert rows[0].split()[3] == "auth=0"
        H.record(
            "proxy_and_redirect",
            {
                "proxy_variables_set": 6,
                "direct_handshake": True,
                "direct_business": 1,
                "redirect_status": rejected.value.status,
                "redirect_requests": rows,
            },
        )
    finally:
        assert instance.stop() == 0
        if redirect.poll() is None:
            H.finish(redirect, "stop")


def test_two_clients_run_in_parallel_and_stay_isolated(legacy, tmp_path: Path) -> None:
    root = tmp_path / "console"
    clients = ("acme", "globex")
    acme = new_instance(root, mode=AGENCY, clients=clients, client="acme", instance_id="b1-acme")
    globex = new_instance(root, mode=AGENCY, clients=clients, client="globex", instance_id="b1-globex")
    try:
        assert acme.port != globex.port
        assert acme.context.base_dir != globex.context.base_dir
        acme.client().handshake()
        globex.client().handshake()
        acme.client().business(1)
        acme.client().business(2)
        assert acme.client().stats()["business_count"] == 2
        assert globex.client().stats()["business_count"] == 0

        acme_token = H.read_json(acme.context.session_path)["token"]
        with pytest.raises(S.ServiceError) as crossed:
            S.InstanceClient(HOST, globex.port, globex.expected_identity(), acme_token).handshake()
        assert "proof_invalid" in str(crossed.value)
        assert globex.client().stats()["business_count"] == 0

        globex_before = H.snapshot_tree(globex.context.base_dir)
        acme_lock_holder = H.read_json(acme.context.lock_path)
        assert acme_lock_holder["pid"] == acme.process.pid
        assert acme.stop() == 0
        assert globex.alive() is True
        assert globex.client().handshake()["verified"] is True
        assert globex.client().stats()["business_count"] == 0
        globex_after = H.snapshot_tree(globex.context.base_dir)
        assert globex_after == globex_before
        assert legacy.proc.poll() is None
        H.record(
            "two_clients",
            {
                "acme_port": acme.port,
                "globex_port": globex.port,
                "acme_business": 2,
                "globex_business": 0,
                "crossed_token_error": str(crossed.value),
                "globex_unchanged": globex_after == globex_before,
                "globex_survived_peer_stop": globex.alive(),
                "legacy_alive": legacy.proc.poll() is None,
            },
        )
    finally:
        if acme.alive():
            acme.stop()
        if globex.alive():
            assert globex.stop() == 0


def test_credential_stays_in_the_workspace_and_out_of_the_output(legacy, tmp_path: Path) -> None:
    instance = new_instance(tmp_path / "credential", instance_id="b1-credential")
    session_path = instance.context.session_path
    session = H.read_json(session_path)
    token = session["token"]
    mode_bits = stat.S_IMODE(os.stat(session_path).st_mode)
    public_blob = str(instance.identity.public())
    handshake = instance.client().handshake()
    assert handshake["verified"] is True
    code = instance.stop()
    out, err = instance.output()
    H.record(
        "credential_handling",
        {
            "token_length": len(token),
            "session_mode": oct(mode_bits),
            "token_in_stdout": out.count(token),
            "token_in_stderr": err.count(token),
            "token_in_identity": public_blob.count(token),
            "token_in_repr": repr(instance).count(token),
            "exit_code": code,
        },
    )
    assert out.count(token) == 0
    assert err.count(token) == 0
    assert public_blob.count(token) == 0
    assert repr(instance).count(token) == 0
    assert not session_path.exists()


def test_no_connection_reaches_the_legacy_service_or_blocked_ports(legacy) -> None:
    guard_root = os.environ.get("OSS_TEST_ROOT")
    if not guard_root:
        H.record("network_escape", {"guard": False})
        pytest.skip("the isolated runner was not active, so no audit log exists")
    base = Path(os.environ["TEMP"]).resolve().parent
    blocked_path = base / "blocked.log"
    sockets_path = base / "sockets.log"
    blocked = blocked_path.read_text(encoding="utf-8").splitlines() if blocked_path.is_file() else []
    lines = sockets_path.read_text(encoding="utf-8").splitlines() if sockets_path.is_file() else []
    connects = [int(line.split()[1]) for line in lines if line.startswith("socket.connect ")]
    binds = [int(line.split()[1]) for line in lines if line.startswith("socket.bind ")]
    listeners = {int(path.name.split("-")[1]) for path in base.glob("listener-*")}
    H.record(
        "network_escape",
        {
            "guard": True,
            "blocked_events": blocked,
            "connect_ports": sorted(set(connects)),
            "bind_ports": sorted(set(binds)),
            "listener_ports": sorted(listeners),
            "legacy_port": legacy.port,
            "legacy_port_contacted": legacy.port in connects,
            "reserved_port_seen": 8520 in connects or 8520 in binds or 8520 in listeners,
        },
    )
    assert blocked == []
    assert legacy.port not in connects
    assert 8520 not in connects and 8520 not in binds and 8520 not in listeners
    assert set(connects) <= listeners
