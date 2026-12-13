"""1B / B1: workspace ownership, physical isolation and the single-writer lock.

Each assertion reads a real result: a refused path, a real junction, a real
hard link, a lock actually held by another process. No expected value is copied
from the implementation.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import b1_harness as H
from deepsale import runtime as R
from deepsale import workspace as W

SELF = W.SELF_HOSTED
AGENCY = W.AGENCY

LOCK_HOLDER = H.LOCK_HOLDER


def test_repository_baseline_is_recorded() -> None:
    facts = H.git_provenance()
    if not facts:
        pytest.skip("Git facts unavailable in this environment")
    assert len(facts["head"]) == 40
    H.record("git", facts)


def test_self_hosted_accepts_only_the_default_workspace(tmp_path: Path) -> None:
    root = tmp_path / "instance"
    ctx = W.WorkspaceContext.open(root, mode=SELF, client="default")
    assert ctx.client == "default"
    assert ctx.workspace == "%s/default" % SELF
    assert ctx.base_dir.is_dir()

    with pytest.raises(W.UnknownClient) as named:
        W.WorkspaceContext.open(root, mode=SELF, client="acme")
    with pytest.raises(W.InvalidWorkspace) as registered:
        W.WorkspaceContext.open(root, mode=SELF, clients=("default", "acme"), client="default")
    H.record(
        "self_hosted_clients",
        {
            "accepted": ctx.workspace,
            "named_client_code": named.value.code,
            "extra_registration_code": registered.value.code,
        },
    )


def test_agency_requires_a_registered_client(tmp_path: Path) -> None:
    root = tmp_path / "consoles"
    clients = ("acme", "globex")
    ctx = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    assert ctx.client == "globex"
    assert ctx.clients == tuple(sorted(clients))
    with pytest.raises(W.UnknownClient) as unknown:
        W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="initech")
    with pytest.raises(W.UnknownClient):
        W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="default")
    H.record(
        "agency_clients",
        {"accepted": ctx.workspace, "registered": list(ctx.clients), "unknown_code": unknown.value.code},
    )


@pytest.mark.parametrize(
    "name",
    [
        "",
        " ",
        "..",
        "../acme",
        "acme/..",
        "a/b",
        "a\\b",
        "acme.",
        "acme ",
        " acme",
        "ACME",
        "Acme",
        "acme~1",
        "con",
        "CON",
        "con.",
        "nul",
        "com1",
        "lpt9",
        "a" * 33,
        "acme:stream",
        "%2e%2e",
    ],
)
def test_unsafe_client_names_are_refused(tmp_path: Path, name: str) -> None:
    root = tmp_path / "names"
    with pytest.raises(W.WorkspaceError) as refused:
        W.WorkspaceContext.open(root, mode=AGENCY, clients=("acme",), client=name)
    H.record(
        "client_name_" + "".join(ch if ch.isalnum() else "_" for ch in name) or "client_name_empty",
        {"name": repr(name), "code": refused.value.code, "root_created": root.exists()},
    )


def test_duplicate_registration_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "dupes"
    with pytest.raises(W.InvalidWorkspace) as exact:
        W.WorkspaceContext.open(root, mode=AGENCY, clients=("acme", "acme"), client="acme")
    H.record("duplicate_registration", {"code": exact.value.code, "reason": exact.value.reason})


def test_each_client_gets_its_own_tree(tmp_path: Path) -> None:
    root = tmp_path / "trees"
    clients = ("acme", "globex")
    acme = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="acme")
    globex = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    single = W.WorkspaceContext.open(root, mode=SELF)

    assert single.base_dir == root / "workspaces" / "default"
    assert acme.base_dir == root / "workspaces" / "clients" / "acme"
    assert globex.base_dir == root / "workspaces" / "clients" / "globex"
    assert acme.base_dir != globex.base_dir
    assert acme.db_path != globex.db_path
    assert acme.lock_path != globex.lock_path
    assert acme.session_path != globex.session_path
    for ctx in (acme, globex, single):
        assert ctx.base_dir.is_relative_to(ctx.root)
        assert ctx.db_path == ctx.base_dir / "deepsale.db"
        assert ctx.secrets_path == ctx.base_dir / "secrets.env"
        assert ctx.lock_path.parent == ctx.base_dir / "run"
        assert ctx.session_path.parent == ctx.base_dir / "run"
        for directory in ctx.dirs:
            assert directory.is_dir(), directory
            assert directory.is_relative_to(ctx.base_dir)
        assert not ctx.db_path.exists(), "opening a workspace must not create a database"
        assert not ctx.secrets_path.exists(), "opening a workspace must not create credentials"
    observed = {
        "self_base": single.base_dir.relative_to(root).as_posix(),
        "acme_base": acme.base_dir.relative_to(root).as_posix(),
        "globex_base": globex.base_dir.relative_to(root).as_posix(),
        "db_names": sorted({ctx.db_path.name for ctx in (acme, globex, single)}),
        "secrets_names": sorted({ctx.secrets_path.name for ctx in (acme, globex, single)}),
        "dirs": [path.name for path in acme.dirs],
        "public": sorted(acme.public()),
    }
    H.record("client_tree", observed)


@pytest.mark.parametrize(
    "root_kind",
    ["relative", "dotdot", "unc", "file", "protocol"],
)
def test_explicit_root_is_enforced(tmp_path: Path, root_kind: str) -> None:
    if root_kind == "relative":
        candidate = Path("relative-instance")
    elif root_kind == "dotdot":
        candidate = tmp_path / "inside" / ".." / "escaped"
    elif root_kind == "unc":
        candidate = Path("//server/share/instance")
    elif root_kind == "protocol":
        candidate = Path("file:///instance")
    else:
        candidate = tmp_path / "a-file"
        candidate.write_text("not a directory", encoding="utf-8")
    expected = W.UnsafePath if root_kind == "file" else W.InvalidWorkspace
    with pytest.raises(expected) as refused:
        W.WorkspaceContext.open(candidate, mode=SELF)
    H.record("root_" + root_kind, {"code": refused.value.code, "reason": refused.value.reason})


def test_junction_root_is_refused_and_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("untouched", encoding="utf-8")
    link = H.make_junction(tmp_path / "linked-instance", outside)
    if link is None:
        H.record("junction_root", {"created": False})
        pytest.skip("this host refuses to create a directory reparse point")
    with pytest.raises(W.UnsafePath) as refused:
        W.WorkspaceContext.open(link, mode=SELF)
    assert sorted(path.name for path in outside.iterdir()) == ["keep.txt"]
    H.record(
        "junction_root",
        {
            "created": True,
            "isjunction": os.path.isjunction(link),
            "code": refused.value.code,
            "reason": refused.value.reason,
            "outside_entries": sorted(path.name for path in outside.iterdir()),
        },
    )


def test_junction_at_the_client_slot_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = tmp_path / "elsewhere"
    (root / "workspaces" / "clients").mkdir(parents=True)
    outside.mkdir()
    (outside / "keep.txt").write_text("untouched", encoding="utf-8")
    link = H.make_junction(root / "workspaces" / "clients" / "acme", outside)
    assert link is not None and os.path.isjunction(link)
    try:
        with pytest.raises(W.UnsafePath) as refused:
            W.WorkspaceContext.open(root, mode=AGENCY, clients=("acme",), client="acme")
        real = Path(os.path.realpath(root / "workspaces" / "clients" / "acme"))
        observations = {
            "rel_path": "workspaces/clients/acme",
            "code": refused.value.code,
            "reason": refused.value.reason,
            "resolved_outside_root": not real.is_relative_to(Path(os.path.realpath(root))),
            "outside_entries": sorted(path.name for path in outside.iterdir()),
        }
        assert sorted(path.name for path in outside.iterdir()) == ["keep.txt"]
        assert observations["resolved_outside_root"] is True
        H.record("junction_client_slot", observations)
    finally:
        link.unlink()


def test_junction_elsewhere_is_not_mistaken_for_the_workspace(tmp_path: Path) -> None:
    root = tmp_path / "roots"
    outside = tmp_path / "decoy-target"
    (root / "workspaces").mkdir(parents=True)
    outside.mkdir()
    (outside / "keep.txt").write_text("untouched", encoding="utf-8")
    decoy = H.make_junction(root / "workspaces" / "other", outside)
    assert decoy is not None and os.path.isjunction(decoy)
    try:
        acme = W.WorkspaceContext.open(root, mode=AGENCY, clients=("acme",), client="acme")
        assert acme.base_dir == root / "workspaces" / "clients" / "acme"
        assert os.path.isjunction(acme.base_dir) is False
        assert os.path.isjunction(acme.base_dir.parent) is False
        assert acme.db_path.name == "deepsale.db"
        assert sorted(path.name for path in outside.iterdir()) == ["keep.txt"]
        H.record(
            "junction_decoy",
            {
                "decoy_path": "workspaces/other",
                "base_path": acme.base_dir.relative_to(root).as_posix(),
                "base_is_reparse": os.path.isjunction(acme.base_dir),
                "decoy_entries": sorted(path.name for path in outside.iterdir()),
                "db_name": acme.db_path.name,
            },
        )
    finally:
        decoy.unlink()


def test_junction_replacing_tmp_creates_nothing_outside(tmp_path: Path) -> None:
    root = tmp_path / "tmp-slot"
    context = W.WorkspaceContext.open(root, mode=SELF)
    outside = tmp_path / "outside"
    outside.mkdir()
    (context.base_dir / "tmp" / "process").rmdir()
    (context.base_dir / "tmp").rmdir()
    link = H.make_junction(context.base_dir / "tmp", outside)
    assert link is not None and os.path.isjunction(link)
    try:
        with pytest.raises(W.UnsafePath) as refused:
            W.WorkspaceContext.open(root, mode=SELF)
        entries = sorted(path.name for path in outside.iterdir())
        assert entries == [], entries
        assert refused.value.reason == "link_in_path"
        H.record(
            "junction_tmp_slot",
            {
                "slot": "workspaces/default/tmp",
                "code": refused.value.code,
                "reason": refused.value.reason,
                "outside_entries": entries,
                "process_created_outside": (outside / "process").exists(),
                "database_created": context.db_path.exists(),
                "secrets_created": context.secrets_path.exists(),
            },
        )
    finally:
        link.unlink()


def test_dangling_junction_below_the_workspace_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "dangling"
    context = W.WorkspaceContext.open(root, mode=SELF)
    target = tmp_path / "target-that-goes-away"
    target.mkdir()
    (context.base_dir / "tmp" / "process").rmdir()
    link = H.make_junction(context.base_dir / "tmp" / "process", target)
    assert link is not None and os.path.isjunction(link)
    target.rmdir()
    assert not target.exists()
    assert os.path.isjunction(link)
    try:
        with pytest.raises(W.UnsafePath) as refused:
            W.WorkspaceContext.open(root, mode=SELF)
        assert not target.exists()
        assert sorted(path.name for path in (context.base_dir / "tmp").iterdir()) == ["process"]
        H.record(
            "dangling_junction",
            {
                "slot": "workspaces/default/tmp/process",
                "code": refused.value.code,
                "reason": refused.value.reason,
                "target_created": target.exists(),
                "entries_below_tmp": sorted(path.name for path in (context.base_dir / "tmp").iterdir()),
            },
        )
    finally:
        target.mkdir(exist_ok=True)
        link.unlink()
        target.rmdir()


def test_hardlinked_database_is_shared_storage(tmp_path: Path) -> None:
    root = tmp_path / "shared"
    clients = ("acme", "globex")
    acme = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="acme")
    globex = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    acme.db_path.write_bytes(b"B1FIXTURE")
    os.link(acme.db_path, globex.db_path)
    observed_links = os.lstat(globex.db_path).st_nlink

    with pytest.raises(W.SharedStorage) as refused:
        W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    H.record(
        "hardlinked_database",
        {
            "nlink": observed_links,
            "same_inode": os.lstat(acme.db_path).st_ino == os.lstat(globex.db_path).st_ino,
            "code": refused.value.code,
            "reason": refused.value.reason,
        },
    )


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_plain_sqlite_sidecars_are_accepted_for_concurrent_writers(tmp_path: Path, suffix: str) -> None:
    root = tmp_path / ("sidecar" + suffix.strip("-"))
    ctx = W.WorkspaceContext.open(root, mode=SELF)
    sidecar = ctx.db_path.parent / (ctx.db_path.name + suffix)
    sidecar.write_bytes(b"B1SIDECAR")
    reopened = W.WorkspaceContext.open(root, mode=SELF)
    assert reopened.db_path == ctx.db_path
    H.record(
        "sidecar" + suffix,
        {"present": sidecar.is_file(), "accepted": True, "db_name": reopened.db_path.name},
    )


def test_hardlinked_sidecar_reports_its_link_count(tmp_path: Path) -> None:
    root = tmp_path / "sharedsidecar"
    clients = ("acme", "globex")
    acme = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="acme")
    globex = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    source = acme.db_path.parent / (acme.db_path.name + "-wal")
    source.write_bytes(b"B1WAL")
    shared = globex.db_path.parent / (globex.db_path.name + "-wal")
    os.link(source, shared)
    with pytest.raises(W.SharedStorage) as refused:
        W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")
    H.record(
        "hardlinked_sidecar",
        {"nlink": os.lstat(shared).st_nlink, "code": refused.value.code, "reason": refused.value.reason},
    )


def test_environment_and_legacy_directories_are_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    legacy = tmp_path / "legacy-default"
    (legacy / "data").mkdir(parents=True)
    legacy_db = legacy / "data" / "deepsale.sqlite3"
    legacy_db.write_bytes(b"LEGACY")
    legacy_credential = legacy / "credentials.json"
    legacy_credential.write_text('{"marker": "fictional-legacy-value"}', encoding="utf-8")
    before = H.snapshot_tree(legacy)

    for name in (
        "DEEPSALE_ROOT",
        "DEEPSALE_HOME",
        "DEEPSALE_DATA_DIR",
        "DEEPSALE_DB_PATH",
        "DEEPSALE_WORKSPACE",
        "DEEPSALE_API_KEY",
        "APPDATA",
        "LOCALAPPDATA",
        "HOME",
        "USERPROFILE",
    ):
        monkeypatch.setenv(name, str(legacy))

    ctx = W.WorkspaceContext.open(tmp_path / "fresh", mode=SELF)
    after = H.snapshot_tree(legacy)
    source = Path(W.__file__).read_text(encoding="utf-8")

    assert ctx.db_path.is_relative_to(ctx.root)
    assert str(legacy) not in json.dumps(ctx.public(), default=str)
    assert "os.environ" not in source and "getenv(" not in source
    assert after == before, "the legacy directory must not be read or written"
    assert ctx.db_path != legacy_db
    H.record(
        "environment_isolation",
        {
            "legacy_files": sorted(before),
            "legacy_unchanged": after == before,
            "module_reads_environment": ("os.environ" in source or "getenv(" in source),
            "reported_path_contains_legacy": str(legacy) in json.dumps(ctx.public(), default=str),
        },
    )


def test_single_writer_lock_blocks_a_second_process(tmp_path: Path) -> None:
    root = tmp_path / "mutex"
    ctx = W.WorkspaceContext.open(root, mode=SELF)
    script = H.write_script(tmp_path, "lock_holder.py", LOCK_HOLDER)
    holder = H.spawn(script, H.CORE_DIR, root, SELF, "default", "holder", cwd=tmp_path)
    try:
        ready = H.wait_until(lambda: H.read_json(root / "holder-ready.json"))
        assert ready["pid"] == holder.pid and ready["busy"] is False

        contender = R.new_identity(mode=SELF, client="default", instance_id="contender", pid=os.getpid())
        with pytest.raises(R.InstanceBusy) as busy:
            R.InstanceLock.acquire(ctx.lock_path, contender)
        assert busy.value.holder["pid"] == holder.pid
        assert busy.value.holder["instance_id"] == "holder"
        holder_alive = holder.poll() is None
        H.record(
            "lock_conflict",
            {
                "holder_pid": ready["pid"],
                "contender_pid": os.getpid(),
                "holder_reported": busy.value.holder.get("instance_id"),
                "holder_alive": holder_alive,
                "busy": True,
            },
        )
    finally:
        if holder.poll() is None:
            H.finish(holder, "release")


def test_case_variant_root_reaches_the_same_lock(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("case-insensitive path aliases are a Windows property")
    root = tmp_path / "CaseRoot"
    ctx = W.WorkspaceContext.open(root, mode=SELF)
    alias = Path(str(root).upper())
    assert str(alias) != str(root)
    script = H.write_script(tmp_path, "lock_holder_alias.py", LOCK_HOLDER)
    holder = H.spawn(script, H.CORE_DIR, alias, SELF, "default", "alias-holder", cwd=tmp_path)
    try:
        ready = H.wait_until(lambda: H.read_json(root / "holder-ready.json"))
        assert ready["busy"] is False
        contender = R.new_identity(mode=SELF, client="default", instance_id="alias-contender", pid=os.getpid())
        with pytest.raises(R.InstanceBusy) as busy:
            R.InstanceLock.acquire(ctx.lock_path, contender)
        H.record(
            "root_case_alias",
            {
                "distinct_spellings": str(alias) != str(root),
                "same_directory": os.path.samefile(alias, root),
                "holder_pid": ready["pid"],
                "contender_blocked_by": busy.value.holder.get("pid"),
            },
        )
    finally:
        if holder.poll() is None:
            H.finish(holder, "release")


def test_cross_client_parallelism_and_crash_reclaim(tmp_path: Path) -> None:
    root = tmp_path / "parallel"
    clients = ("acme", "globex")
    acme = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="acme")
    globex = W.WorkspaceContext.open(root, mode=AGENCY, clients=clients, client="globex")

    script = H.write_script(tmp_path, "lock_holder_agency.py", LOCK_HOLDER)
    registry = json.dumps(sorted(clients))
    holder = H.spawn(script, H.CORE_DIR, root, AGENCY, "acme", "acme-holder", registry, cwd=tmp_path)
    try:
        ready = H.wait_until(lambda: H.read_json(root / "holder-ready.json"))
        assert ready["busy"] is False

        other = R.new_identity(mode=AGENCY, client="globex", instance_id="globex-owner", pid=os.getpid())
        parallel = R.InstanceLock.acquire(globex.lock_path, other)
        assert parallel.owned_by(other)
        parallel.release()

        contender = R.new_identity(mode=AGENCY, client="acme", instance_id="acme-second", pid=os.getpid())
        with pytest.raises(R.InstanceBusy):
            R.InstanceLock.acquire(acme.lock_path, contender)

        crash_code = H.finish(holder, "crash")
        assert crash_code == 3

        reclaimed = R.InstanceLock.acquire(acme.lock_path, contender)
        assert reclaimed.owned_by(contender)
        reclaimed.release()
        H.record(
            "crash_reclaim",
            {
                "holder_pid": ready["pid"],
                "holder_exit_code": crash_code,
                "reclaimed_instance": contender.instance_id,
                "cross_client_parallel": True,
            },
        )
    finally:
        if holder.poll() is None:
            H.finish(holder, "crash")
