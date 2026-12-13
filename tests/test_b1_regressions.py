"""B1 regressions for the four counterexamples the coordinator reproduced.

Each case asserts the concrete refusal or measurement: a sibling client's
database is not "owned", a hard-linked lock cannot truncate a foreign file, the
service child does not inherit the launcher's environment, and no business call
is sent before the complete instance identity is verified on that connection.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sys
import threading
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


def test_require_owned_is_scoped_to_the_client(tmp_path: Path) -> None:
    root = tmp_path / "scoped"
    clients = ("acme", "globex")
    acme = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="acme")
    globex = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    globex.db_path.write_bytes(b"B1FIXTURE")

    with pytest.raises(W.UnsafePath) as other_client:
        acme.require_owned(globex.db_path)
    inside = acme.require_owned(acme.base_dir / "config" / "missing.json")

    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"victim")
    hard = acme.base_dir / "config" / "hard.txt"
    os.link(victim, hard)
    with pytest.raises(W.SharedStorage) as hardlinked:
        acme.require_owned(hard)

    target = tmp_path / "junction-target"
    target.mkdir()
    junction = H.make_junction(acme.base_dir / "config" / "joined", target)
    assert junction is not None, "the host must be able to create a junction"
    with pytest.raises(W.UnsafePath) as reparse:
        acme.require_owned(junction / "inside.txt")

    H.record(
        "require_owned_scope",
        {
            "other_client_code": other_client.value.code,
            "other_client_reason": other_client.value.reason,
            "hardlink_code": hardlinked.value.code,
            "hardlink_reason": hardlinked.value.reason,
            "reparse_code": reparse.value.code,
            "reparse_reason": reparse.value.reason,
            "inside_owned": inside.is_relative_to(acme.base_dir) and inside.parents[0] == acme.base_dir / "config",
        },
    )


def test_require_owned_rejects_lexically_before_foreign_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "lexical"
    clients = ("acme", "globex")
    acme = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="acme")
    globex = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    globex.db_path.write_bytes(b"B1FIXTURE")
    foreign = os.path.normcase(str(globex.db_path))
    seen: list[str] = []

    def spy(label: str, original):
        def wrapper(path, *args, **kwargs):
            try:
                text = os.fspath(path)
            except TypeError:
                text = str(path)
            if isinstance(text, str) and os.path.normcase(text) == foreign:
                seen.append(label)
            return original(path, *args, **kwargs)

        return wrapper

    for name in ("stat", "lstat"):
        monkeypatch.setattr(os, name, spy(name, getattr(os, name)))
    monkeypatch.setattr(os.path, "realpath", spy("realpath", os.path.realpath))

    with pytest.raises(W.UnsafePath) as refused:
        acme.require_owned(globex.db_path)
    assert seen == []
    assert refused.value.reason == "outside_client_base"

    cases = [
        (Path("//server/share/instance/private.db"), "unc_or_device_path"),
        (acme.base_dir / "aux", "device_name_in_path"),
        (acme.base_dir / "note.txt:stream", "alternate_stream_or_device"),
        (acme.base_dir / "a" / ".." / "b", "path_has_traversal"),
    ]
    refusals = []
    for candidate, expected in cases:
        with pytest.raises(W.UnsafePath) as error:
            acme.require_owned(candidate)
        assert error.value.reason == expected, (candidate, error.value.reason)
        refusals.append([str(candidate).replace(str(tmp_path), "<tmp>"), error.value.reason])
    H.record(
        "lexical_ownership",
        {
            "foreign_metadata_calls": seen,
            "foreign_reason": refused.value.reason,
            "refusals": refusals,
        },
    )


def test_scratch_name_is_short_and_keeps_a_near_limit_path_writable(tmp_path: Path) -> None:
    target = tmp_path / "session.json"
    name = S._scratch_name(target)
    assert re.fullmatch(r"[0-9a-f]{16}\.tmp", name), name
    assert target.name not in name

    pad = 239 - len(str(tmp_path)) - 2 - len("session.json")
    deep = tmp_path / ("d" * pad)
    deep.mkdir()
    deep_target = deep / "session.json"
    assert len(str(deep_target)) == 239
    # Compare against the previous shape that also carried the target name.
    previous_name = ".%s.%s.tmp" % (deep_target.name, "0123456789abcdef")
    parent_length = len(str(deep_target.parent))
    previous_scratch_len = parent_length + 1 + len(previous_name)
    scratch_len = parent_length + 1 + len(name)
    assert previous_scratch_len > 259
    assert scratch_len <= 259
    S.write_json(deep_target, {"ok": True})
    assert H.read_json(deep_target) == {"ok": True}
    H.record(
        "scratch_length",
        {
            "scratch_name": name,
            "scratch_name_length": len(name),
            "target_path_length": len(str(deep_target)),
            "previous_scratch_path_length": previous_scratch_len,
            "scratch_path_length": scratch_len,
            "written": H.read_json(deep_target) == {"ok": True},
        },
    )


def test_scratch_collision_is_retried_with_exclusive_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "session.json"
    name_length = len(S._scratch_name(target))
    values = iter(["0" * 16, "0" * 16, "1" * 16])
    monkeypatch.setattr(S.secrets, "token_hex", lambda size=8: next(values))
    occupied = tmp_path / ("%s.tmp" % ("0" * 16))
    occupied.write_text("occupied", encoding="utf-8")
    S.write_json(target, {"ok": True})
    assert H.read_json(target) == {"ok": True}
    assert occupied.read_text(encoding="utf-8") == "occupied"
    H.record(
        "scratch_collision",
        {
            "scratch_name_length": name_length,
            "target_written": H.read_json(target) == {"ok": True},
            "foreign_scratch_kept": occupied.read_text(encoding="utf-8") == "occupied",
        },
    )


def test_hardlinked_records_cannot_clobber_another_client(tmp_path: Path) -> None:
    root = tmp_path / "linked-records"
    clients = ("acme", "globex")
    acme = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="acme")
    globex = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    victim = globex.base_dir / "config" / "settings.json"
    victim.write_text('{"keep": true}', encoding="utf-8")
    before = victim.read_bytes()

    observations: dict[str, object] = {}
    for label, path in (
        ("lock", acme.lock_path),
        ("session", acme.session_path),
        ("service", acme.service_path),
        ("stop", acme.stop_path),
    ):
        if path.exists():
            path.unlink()
        os.link(victim, path)
        with pytest.raises((W.WorkspaceError, R.InstanceError)) as refused:
            new_instance(root, mode=AGENCY, clients=clients, client="acme", instance_id="b1-attacker")
        observations[label] = type(refused.value).__name__
        assert victim.read_bytes() == before, label
        path.unlink()
        assert victim.read_bytes() == before

    H.record(
        "linked_records",
        {
            "refusals": observations,
            "victim": str(victim.name),
            "victim_hash_after": H.digest(victim),
            "victim_unchanged": victim.read_bytes() == before,
            "lock_absent": not acme.lock_path.exists(),
        },
    )


def test_exclusive_temp_names_do_not_collide(tmp_path: Path) -> None:
    target = tmp_path / "record.json"
    payloads = [{"writer": index, "value": "x" * (index + 1)} for index in range(8)]
    errors: list = []

    def write(payload):
        try:
            S.write_json(target, payload)
        except BaseException as error:  # noqa: BLE001 - recorded, not swallowed
            errors.append(repr(error))

    threads = [threading.Thread(target=write, args=(payload,)) for payload in payloads]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    final = H.read_json(target)
    leftovers = sorted(path.name for path in tmp_path.glob("*.tmp")) + sorted(
        path.name for path in tmp_path.glob(".*.tmp")
    )
    assert errors == []
    assert final in payloads
    assert leftovers == [], leftovers
    H.record(
        "temp_writes",
        {
            "writers": len(payloads),
            "errors": errors,
            "surviving_scratch_files": leftovers,
            "final_writer": final["writer"],
        },
    )


def test_child_environment_is_a_minimal_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    poison = tmp_path / "poison"
    poison.mkdir()
    monkeypatch.setenv("DEEPSALE_PRIVATE_PROBE", "fictional-marker")
    monkeypatch.setenv("PYTHONPATH", str(poison))
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    context = W.WorkspaceContext.open(tmp_path / "env-workspace", mode=SELF)

    environment = R.child_environment(context)
    command = R.child_command(sys.executable, {"root": str(context.root)})

    forbidden = {"DEEPSALE_PRIVATE_PROBE", "PYTHONPATH", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy"}
    assert forbidden & set(environment) == set()
    assert "DEEPSALE_PRIVATE_PROBE" not in command
    assert "-B" in command and "-s" in command and "-P" in command
    assert not any(flag in command for flag in ("-I", "-E", "-S"))
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        assert Path(environment[name]).is_relative_to(context.base_dir)
    assert Path(environment["HOME"]) == context.process_dir
    H.record(
        "child_environment",
        {
            "inherited_names": sorted(environment),
            "marker_present": "DEEPSALE_PRIVATE_PROBE" in environment,
            "pythonpath_present": "PYTHONPATH" in environment,
            "proxy_names_present": sorted(forbidden & set(environment)),
            "flags": [part for part in command if part.startswith("-")],
            "home_inside_base": Path(environment["HOME"]).is_relative_to(context.base_dir),
            "temp_inside_base": Path(environment["TEMP"]).is_relative_to(context.base_dir),
        },
    )


def test_poisoned_import_directories_are_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    poison = tmp_path / "poison"
    poison.mkdir()
    tripwire = tmp_path / "tripwire.txt"
    for name in ("sitecustomize.py", "json.py"):
        (poison / name).write_text(
            "open(%r, 'a', encoding='utf-8').write(%r)\nraise RuntimeError('poisoned')\n"
            % (str(tripwire), name + "\n"),
            encoding="utf-8",
        )
    monkeypatch.setenv("PYTHONPATH", str(poison))

    root = tmp_path / "poisoned"
    context = W.WorkspaceContext.open(root, mode=SELF)
    (context.process_dir / "json.py").write_text("raise RuntimeError('cwd shadow')\n", encoding="utf-8")
    instance = new_instance(root, instance_id="b1-clean-env")
    try:
        assert instance.client().handshake()["verified"] is True
        assert instance.client().business(1)["business_count"] == 1
        H.record(
            "poisoned_imports",
            {
                "poison_entries": sorted(path.name for path in poison.iterdir()),
                "tripwire_hits": tripwire.read_text(encoding="utf-8").splitlines() if tripwire.exists() else [],
                "handshake": True,
                "business": 1,
                "still_running_at_measure": instance.alive(),
            },
        )
        assert not tripwire.exists()
    finally:
        assert instance.stop() == 0


def test_client_refuses_an_incomplete_identity_before_any_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []

    def tripwire(*args, **kwargs):
        calls.append(args)
        raise AssertionError("a network call was attempted")

    monkeypatch.setattr(socket, "create_connection", tripwire)
    complete = {"instance_id": "x", "workspace": "self-hosted/default", "start_nonce": "n", "pid": 1, "port": 5000}
    for expected in ({}, {"instance_id": "x"}, {key: complete[key] for key in ("instance_id", "workspace", "start_nonce")}):
        with pytest.raises(S.IdentityMismatch):
            S.InstanceClient(HOST, 5000, expected, "fictional-token")
    wrong_port = dict(complete)
    wrong_port["port"] = 5001
    with pytest.raises(S.IdentityMismatch):
        S.InstanceClient(HOST, 5000, wrong_port, "fictional-token")
    assert calls == []
    H.record("incomplete_identity", {"attempts": 4, "socket_calls": len(calls)})


def test_business_is_verified_on_the_same_connection(legacy, tmp_path: Path) -> None:
    first = new_instance(tmp_path / "verified", instance_id="b1-verified")
    try:
        client = first.client()
        before = client.stats()["requests"]
        client.business(101)
        client.business(102)
        after = client.stats()["requests"]
        per_business = (after - before - 2) // 2
        assert per_business == 2
        stats = client.stats()
        assert stats["business_count"] == 2
        assert stats["instance_id"] == "b1-verified"

        wrong = dict(first.expected_identity())
        wrong["workspace"] = "self-hosted/other"
        before_wrong = client.stats()["business_count"]
        with pytest.raises(S.IdentityMismatch) as refused:
            S.InstanceClient(HOST, first.port, wrong, H.read_json(first.context.session_path)["token"]).business(103)
        unchanged = client.stats()["business_count"]
        H.record(
            "same_connection_verification",
            {
                "requests_before": before,
                "requests_after_two_business": after,
                "per_business_requests": per_business,
                "business_calls": 2,
                "business_before_wrong_workspace": before_wrong,
                "business_after_wrong_workspace": unchanged,
                "wrong_workspace_error": type(refused.value).__name__,
            },
        )
        assert unchanged == before_wrong == 2
    finally:
        assert first.stop() == 0


def test_wrong_workspace_never_receives_the_credential(legacy, tmp_path: Path, scripts: Path) -> None:
    fake_script = H.write_script(scripts, "fake_auth_server.py", H.FAKE_SERVER)
    state = tmp_path / "fake-auth"
    fake = H.spawn(fake_script, "impostor", state, cwd=state.parent)
    try:
        ready = H.wait_until(lambda: H.read_json(state / "ready.json"))
        fake_port = int(ready["port"])
        expected = {
            "instance_id": "b1-expected",
            "workspace": "%s/default" % SELF,
            "start_nonce": "fictional-nonce",
            "pid": int(ready["pid"]),
            "port": fake_port,
        }
        with pytest.raises(S.IdentityMismatch):
            S.InstanceClient(HOST, fake_port, expected, "fictional-token").business(101)
        rows = (state / "requests.txt").read_text(encoding="utf-8").splitlines()
        assert all(len(row.split()) == 4 for row in rows), rows
        assert all(row.split()[3] == "auth=0" for row in rows), rows
        assert all(row.split()[1] == "/challenge" for row in rows), rows
        H.record(
            "credential_not_sent",
            {
                "identity_requests": rows,
                "credential_requests": 0,
                "business_requests": 0,
            },
        )
    finally:
        if fake.poll() is None:
            H.finish(fake, "stop")


def test_a_stale_stop_flag_cannot_stop_another_start(tmp_path: Path) -> None:
    root = tmp_path / "stop-flag"
    instance = new_instance(root, instance_id="b1-flag")
    try:
        foreign_flag = {"instance_id": "someone-else", "start_nonce": "f" * 16}
        S.write_json(instance.context.stop_path, foreign_flag)
        time.sleep(0.4)
        assert instance.alive() is True
        assert instance.client().stats()["instance_id"] == "b1-flag"
        H.record(
            "stop_flag_binding",
            {
                "foreign_nonce": foreign_flag["start_nonce"],
                "service_alive_after_flag": instance.alive(),
                "flag_file": str(instance.context.stop_path.name),
            },
        )
        assert instance.alive() is True
    finally:
        assert instance.stop() == 0


def test_service_holds_the_lock_and_exits_with_its_launcher(legacy, scripts: Path, tmp_path: Path) -> None:
    root = tmp_path / "orphan"
    report = tmp_path / "launcher-report.json"
    launcher_script = H.write_script(scripts, "launcher.py", H.LAUNCHER)
    launcher = H.spawn(launcher_script, H.CORE_DIR, root, SELF, "default", "b1-orphan", report, cwd=tmp_path)
    try:
        facts = H.wait_until(lambda: H.read_json(report), timeout=30.0)
        context = W.WorkspaceContext.open(root, mode=SELF)
        holder = H.read_json(context.lock_path)
        assert holder["pid"] == facts["service_pid"]
        assert holder["instance_id"] == "b1-orphan"

        with pytest.raises(R.InstanceBusy) as busy:
            new_instance(root, instance_id="b1-second")
        assert busy.value.holder["pid"] == facts["service_pid"]
        assert getattr(busy.value, "exit_code", None) != 0

        code = H.finish(launcher, "die")
        assert code == 0

        def stopped_serving() -> bool:
            try:
                S.probe_identity(HOST, facts["port"])
            except (S.ServiceError, OSError):
                return True
            return False

        H.wait_until(stopped_serving, timeout=20.0)
        H.wait_until(lambda: not context.session_path.exists() and not context.service_path.exists(), timeout=20.0)

        recovered = new_instance(root, instance_id="b1-recovered")
        try:
            assert recovered.client().handshake()["verified"] is True
            H.record(
                "launcher_death",
                {
                    "launcher_pid": facts["launcher_pid"],
                    "service_pid": facts["service_pid"],
                    "service_port": facts["port"],
                    "lock_holder_pid": holder["pid"],
                    "second_start_refused_by": busy.value.holder["pid"],
                    "second_start_exit_code": getattr(busy.value, "exit_code", None),
                    "launcher_exit_code": code,
                    "port_stopped": True,
                    "records_removed": True,
                    "recovered_instance": recovered.identity.instance_id,
                },
            )
        finally:
            assert recovered.stop() == 0
    finally:
        if launcher.poll() is None:
            H.finish(launcher, "die")


def test_conflicting_start_changes_no_peer_record(legacy, tmp_path: Path) -> None:
    root = tmp_path / "no-clobber"
    first = new_instance(root, instance_id="b1-owner")
    try:
        session_before = first.context.session_path.read_bytes()
        service_before = first.context.service_path.read_bytes()
        lock_before = first.context.lock_path.read_bytes()
        with pytest.raises(R.InstanceBusy):
            new_instance(root, instance_id="b1-loser")
        assert first.context.session_path.read_bytes() == session_before
        assert first.context.service_path.read_bytes() == service_before
        assert first.context.lock_path.read_bytes() == lock_before
        assert first.client().business(1)["business_count"] == 1
        H.record(
            "conflict_no_clobber",
            {
                "session_unchanged": True,
                "service_unchanged": True,
                "lock_unchanged": True,
                "owner_business": 1,
                "session_bytes": len(session_before),
            },
        )
    finally:
        assert first.stop() == 0


def test_stale_records_from_a_dead_start_are_replaced_not_fatal(tmp_path: Path) -> None:
    root = tmp_path / "stale"
    context = W.WorkspaceContext.open(root, mode=SELF)
    stale_nonce = "d" * 16
    stale = {
        "instance_id": "dead-start",
        "workspace": context.workspace,
        "start_nonce": stale_nonce,
        "pid": 999999,
        "port": 1234,
        "started_at": 0.0,
    }
    S.write_json(context.service_path, stale)
    S.write_json(
        context.session_path,
        {
            **stale,
            "mode": context.mode,
            "client": context.client,
            "token": "stale-token",
            "created_at": 0.0,
        },
    )
    S.write_json(
        context.stop_path,
        {"reason": "stop", "instance_id": "dead-start", "start_nonce": stale_nonce},
    )

    instance = new_instance(root, instance_id="b1-stale-recovery")
    try:
        assert instance.client().handshake()["verified"] is True
        live = H.read_json(context.service_path)
        assert live["instance_id"] == "b1-stale-recovery"
        assert live["start_nonce"] == instance.identity.start_nonce
        assert live["pid"] == instance.process.pid
        H.record(
            "stale_records",
            {
                "stale_nonce": stale_nonce,
                "stale_port": stale["port"],
                "started_after_stale": True,
                "service_record_replaced": live["instance_id"] == "b1-stale-recovery",
                "service_pid": live["pid"],
                "session_nonce": H.read_json(context.session_path)["start_nonce"],
            },
        )
    finally:
        assert instance.stop() == 0
    assert not context.service_path.exists()
    assert not context.session_path.exists()
    foreign_flag = H.read_json(context.stop_path)
    assert foreign_flag["instance_id"] == "dead-start"
    assert foreign_flag["start_nonce"] == stale_nonce
    H.record(
        "stale_records_cleanup",
        {
            "own_service_removed": not context.service_path.exists(),
            "own_session_removed": not context.session_path.exists(),
            "foreign_stop_flag_kept": isinstance(foreign_flag, dict),
            "foreign_stop_flag_owner": foreign_flag.get("instance_id"),
        },
    )


def test_lock_is_released_when_the_holder_raises(tmp_path: Path, scripts: Path) -> None:
    root = tmp_path / "holder-raises"
    context = W.WorkspaceContext.open(root, mode=SELF)
    script = H.write_script(scripts, "lock_holder_raise.py", H.LOCK_HOLDER)
    holder = H.spawn(script, H.CORE_DIR, root, SELF, "default", "raising-holder", cwd=tmp_path)
    try:
        ready = H.wait_until(lambda: H.read_json(root / "holder-ready.json"))
        assert ready["busy"] is False
        code = H.finish(holder, "raise")
        assert code != 0
        contender = R.new_identity(mode=SELF, client="default", instance_id="after-raise", pid=os.getpid())
        reclaimed = R.InstanceLock.acquire(context.lock_path, contender)
        assert reclaimed.owned_by(contender)
        reclaimed.release()
        H.record(
            "lock_release_on_error",
            {
                "holder_pid": ready["pid"],
                "holder_exit_code": code,
                "reclaimed_instance": contender.instance_id,
            },
        )
    finally:
        if holder.poll() is None:
            H.finish(holder, "crash")


def test_task_binding_never_falls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "bindings"
    context = W.WorkspaceContext.open(root, mode=AGENCY, clients=("acme",), client="acme")
    monkeypatch.setenv("DEEPSALE_TABLE", "fictional-table-from-env")

    with pytest.raises(W.MissingBinding) as missing:
        context.binding_for("task-a")
    bindings = {"tasks": {"task-a": {"table": "fictional-sheet-1"}, "task-b": {"table": ""}}}
    (context.base_dir / "config" / "bindings.json").write_text(json.dumps(bindings), encoding="utf-8")
    assert context.binding_for("task-a")["table"] == "fictional-sheet-1"
    with pytest.raises(W.MissingBinding):
        context.binding_for("task-b")
    with pytest.raises(W.MissingBinding):
        context.binding_for("task-unknown")

    H.record(
        "task_binding",
        {
            "missing_binding_code": missing.value.code,
            "task_a_table": context.binding_for("task-a")["table"],
            "env_table_used": False,
            "incomplete_binding_rejected": True,
        },
    )


def test_secrets_env_is_the_only_credential_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "secrets"
    clients = ("acme", "globex")
    acme = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="acme")
    globex = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    assert acme.secrets_path == acme.base_dir / "secrets.env"

    monkeypatch.setenv("SHEET_KEY", "fictional-env-value")
    assert acme.read_credential("SHEET_KEY") is None
    acme.secrets_path.write_text(
        "# synthetic fixture\nSHEET_KEY=fictional-value\nOTHER_KEY=second-value\n",
        encoding="utf-8",
    )
    globex.secrets_path.write_text("SHEET_KEY=other-value\n", encoding="utf-8")

    value = acme.read_credential("SHEET_KEY")
    assert value == "fictional-value"
    absent = acme.read_credential("ABSENT_KEY")
    assert absent is None
    assert globex.read_credential("SHEET_KEY") == "other-value"
    assert value != "fictional-env-value"

    decoy_dir = acme.base_dir / "credentials"
    decoy_dir.mkdir()
    (decoy_dir / "SHEET_KEY").write_text("decoy-value\n", encoding="utf-8")
    decoy_ignored = acme.read_credential("SHEET_KEY") == "fictional-value"
    cross_client_distinct = globex.read_credential("SHEET_KEY") != value

    with pytest.raises(W.InvalidWorkspace):
        acme.read_credential("../escape")

    outside = tmp_path / "outside.env"
    outside.write_text("SHEET_KEY=outside-value\n", encoding="utf-8")
    acme.secrets_path.unlink()
    os.link(outside, acme.secrets_path)
    with pytest.raises(W.SharedStorage) as linked:
        acme.read_credential("SHEET_KEY")

    H.record(
        "secrets_env",
        {
            "file_name": acme.secrets_path.name,
            "matches_fixture": value == "fictional-value",
            "value_sha256_12": hashlib.sha256(value.encode("utf-8")).hexdigest()[:12],
            "env_value_reused": value == "fictional-env-value",
            "cross_client_distinct": cross_client_distinct,
            "decoy_ignored": decoy_ignored,
            "absent_key_is_none": absent is None,
            "linked_code": linked.value.code,
            "linked_reason": linked.value.reason,
            "linked_nlink": os.lstat(acme.secrets_path).st_nlink,
        },
    )
