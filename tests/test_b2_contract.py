"""B2 contract regressions from the coordinator's five failing counterexamples."""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest

from b2_harness import (
    batch_meta,
    batch_of,
    build_adapters,
    build_drivers,
    counts,
    counter,
    drivers_for,
    inbox,
    ingest,
    open_store,
    read_only,
    record,
    record_b2,
    task,
)
from deepsale.drivers.base import SourceItem, StaticDriver
from deepsale.ingest import ingest_batch
from deepsale.models import SourceLocator
from deepsale.store import (
    BatchReplayConflict,
    StorageUnsafe,
    Store,
    UnknownTask,
    UnsupportedPlatform,
    UntrustedField,
    WorkspaceMismatch,
)
from deepsale.workspace import WorkspaceContext

CLIENTS = ("client_alpha", "client_beta")


def test_one_workspace_binds_two_tasks_independently(tmp_path: Path) -> None:
    store = open_store(tmp_path / "two-tasks")
    store.bind_task("task-a", "alpha")
    store.bind_task("task-b", "alpha")
    records_a = [record("o-1", "S1", "one shared source text")]
    records_b = [record("o-b", "S2", "another source text")]
    first = ingest(store, batch_of("batch-a"), records_a, task_document=task(task_id="task-a"))
    second = ingest(store, batch_of("batch-b"), records_b, task_document=task(task_id="task-b"))
    assert first["new_codes"] != second["new_codes"]
    assert store.trace(first["new_codes"][0])["task_id"] == "task-a"
    assert store.trace(second["new_codes"][0])["task_id"] == "task-b"

    store.bind_task("task-a", "alpha")  # idempotent
    with pytest.raises(WorkspaceMismatch):
        store.bind_task("task-a", "beta")  # a task never moves workspace
    with pytest.raises(UnknownTask):
        ingest(store, batch_of("batch-c"), records_a, task_document=task(task_id="task-c"))

    missing_client = task(task_id="task-b")
    missing_client.pop("client_id")
    with pytest.raises(WorkspaceMismatch):
        ingest(store, batch_of("batch-d"), records_a, task_document=missing_client)

    database = read_only(store.path)
    try:
        bindings = [
            list(row)
            for row in database.execute(
                "SELECT workspace_id, task_id FROM task_binding ORDER BY workspace_id, task_id"
            )
        ]
        tasks = [row[0] for row in database.execute("SELECT task_id FROM tasks ORDER BY task_id")]
    finally:
        database.close()
    assert bindings == [["alpha", "task-a"], ["alpha", "task-b"]]
    assert tasks == ["task-a", "task-b"]
    record_b2(
        "b2_two_tasks_one_workspace",
        {
            "bindings": bindings,
            "codes": [first["new_codes"], second["new_codes"]],
            "rebind_refused": True,
            "missing_client_refused": True,
        },
    )
    store.close()


def test_two_connections_open_one_fresh_database_concurrently(tmp_path: Path) -> None:
    import time

    rounds = 5
    observations = []
    for index in range(rounds):
        root = tmp_path / ("round-%d" % index)
        context = WorkspaceContext.open(root, mode="agency", clients=CLIENTS, client="client_alpha")
        assert not context.db_path.exists()
        barrier = threading.Barrier(2, timeout=15)
        release = threading.Event()
        opened: list[str] = []
        errors: list[str] = []

        def worker(round_index: int) -> None:
            try:
                barrier.wait(timeout=15)
                store = Store.open(context)
            except BaseException as error:  # noqa: BLE001 - recorded for the receipt
                errors.append(repr(error))
                return
            try:
                opened.append("%s-%s" % (round_index, store.context.client))
                release.wait(timeout=30)
            finally:
                store.close()

        threads = [threading.Thread(target=worker, args=(index,)) for _ in range(2)]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and len(opened) + len(errors) < 2:
            time.sleep(0.01)
        database = read_only(context.db_path)
        try:
            owners = database.execute(
                "SELECT COUNT(*) FROM schema_meta WHERE key = 'owner_client'"
            ).fetchone()[0]
            versions = database.execute(
                "SELECT COUNT(*) FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()[0]
            tables = sorted(
                row[0]
                for row in database.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                )
            )
            owner = database.execute(
                "SELECT value FROM schema_meta WHERE key = 'owner_client'"
            ).fetchone()[0]
        finally:
            database.close()
        release.set()
        for thread in threads:
            thread.join(timeout=30)
        assert not any(thread.is_alive() for thread in threads), "concurrent open did not finish"
        assert errors == [], (index, errors)
        assert len(opened) == 2
        assert owners == 1 and versions == 1
        assert owner == "client_alpha"
        assert "leads" in tables and "schema_meta" in tables
        observations.append({"round": index, "tables": len(tables), "owners": owners})
    record_b2(
        "b2_concurrent_first_open",
        {"rounds": rounds, "observations": observations},
    )


def test_header_only_database_is_initialized_on_retry(tmp_path: Path) -> None:
    context = WorkspaceContext.open(tmp_path / "retry", mode="agency", clients=CLIENTS, client="client_alpha")
    connection = sqlite3.connect(str(context.db_path))
    try:
        connection.execute("PRAGMA user_version = 1")
        connection.commit()
    finally:
        connection.close()
    assert context.db_path.exists() and context.db_path.stat().st_size > 0
    store = Store.open(context)
    try:
        store.bind_task("task-x", "alpha")
        database = read_only(store.path)
        try:
            tables = [
                row[0]
                for row in database.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                )
            ]
            owner = database.execute(
                "SELECT value FROM schema_meta WHERE key = 'owner_client'"
            ).fetchone()[0]
        finally:
            database.close()
        assert "leads" in tables and owner == "client_alpha"
        record_b2("b2_init_retry", {"tables": len(tables), "owner": owner, "bytes": context.db_path.stat().st_size})
    finally:
        store.close()


def test_unowned_database_with_tables_is_refused_before_writing(tmp_path: Path) -> None:
    context = WorkspaceContext.open(tmp_path / "foreign", mode="agency", clients=CLIENTS, client="client_alpha")
    connection = sqlite3.connect(str(context.db_path))
    try:
        connection.execute("CREATE TABLE foreign_rows(value TEXT)")
        connection.commit()
    finally:
        connection.close()
    before = context.db_path.read_bytes()
    with pytest.raises(StorageUnsafe):
        Store.open(context)
    assert context.db_path.read_bytes() == before
    record_b2("b2_foreign_table_refused", {"refused": True, "bytes_unchanged": True})


def test_direct_write_batch_cannot_cross_clients(tmp_path: Path) -> None:
    root = tmp_path / "direct-write"
    alpha_context = WorkspaceContext.open(root, mode="agency", clients=CLIENTS, client="client_alpha")
    beta_context = WorkspaceContext.open(root, mode="agency", clients=CLIENTS, client="client_beta")
    alpha = Store.open(alpha_context)
    alpha.bind_task("task-alpha-design", "alpha")
    data = inbox()
    task_document = data["task"]
    batch = data["batches"][0]
    adapters = build_adapters()
    signals = [
        adapters[item.platform].to_signal(item)
        for driver in build_drivers(batch)
        for item in driver.fetch()
    ]
    assert len(signals) == 7
    ingest_batch(alpha, task_document, batch_meta(batch), build_drivers(batch), adapters)
    tampered = dict(task_document)
    tampered["client_id"] = "client_beta"
    with pytest.raises(WorkspaceMismatch):
        alpha.write_batch(task=tampered, batch=batch_meta(batch), signals=signals)
    assert counts(alpha)["observations"] == 7
    alpha.close()

    beta = Store.open(beta_context)
    try:
        with pytest.raises(WorkspaceMismatch):
            beta.write_batch(task=task_document, batch=batch_meta(batch), signals=signals)
        beta.bind_task("task-alpha-design", "alpha")  # same names, but this database belongs to beta
        before = counts(beta)
        with pytest.raises(WorkspaceMismatch):
            beta.write_batch(task=task_document, batch=batch_meta(batch), signals=signals)
        assert counts(beta) == before
        unbound = task(task_id="task-unknown", workspace_id="alpha", client_id="client_beta")
        with pytest.raises(UnknownTask):
            beta.write_batch(task=unbound, batch=batch_meta(batch), signals=signals)
        with pytest.raises(TypeError):
            beta.write_batch(task=task_document, batch=batch_meta(batch), signals=signals, manifest="test")
        with pytest.raises(UntrustedField):
            beta.write_batch(task=task_document, batch=batch_meta(batch), signals=[{"observation_id": "o"}])
        assert counts(beta) == before
        database = read_only(beta.path)
        try:
            rows = database.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        finally:
            database.close()
        assert rows == 0
        record_b2(
            "b2_direct_write_guard",
            {
                "declared_client_mismatch": "WorkspaceMismatch",
                "same_named_binding": "WorkspaceMismatch",
                "replay_with_tampered_client": "WorkspaceMismatch",
                "unbound_task": "UnknownTask",
                "manifest_kwarg": "TypeError",
                "non_signal": "UntrustedField",
                "beta_observations": rows,
                "beta_counts": before,
            },
        )
    finally:
        beta.close()


def test_concurrent_binding_is_idempotent(tmp_path: Path) -> None:
    import threading

    root = tmp_path / "bind-concurrent"
    setup = open_store(root)
    setup.close()
    barrier = threading.Barrier(2)
    errors: list[str] = []

    def worker() -> None:
        try:
            shop = open_store(root)
            try:
                barrier.wait(timeout=10)
                shop.bind_task("task-a", "alpha")
            finally:
                shop.close()
        except BaseException as error:  # noqa: BLE001 - recorded for the receipt
            errors.append(repr(error))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    inspection = open_store(root)
    try:
        database = read_only(inspection.path)
        try:
            rows = database.execute(
                "SELECT COUNT(*) FROM task_binding WHERE workspace_id = 'alpha' AND task_id = 'task-a'"
            ).fetchone()[0]
        finally:
            database.close()
    finally:
        inspection.close()
    assert errors == []
    assert rows == 1
    record_b2("b2_bind_concurrent", {"errors": errors, "rows": rows})


def test_foreign_database_is_refused_before_any_write(tmp_path: Path) -> None:
    alpha = open_store(tmp_path / "alpha", "client_alpha")
    alpha.bind_task("task-a", "alpha")
    ingest(alpha, batch_of("batch-a"), [record("o-1", "S1", "alpha owned")], task_document=task(task_id="task-a"))
    alpha_db = alpha.path
    alpha.close()

    beta_context = WorkspaceContext.open(
        tmp_path / "beta", mode="agency", clients=CLIENTS, client="client_beta"
    )
    shutil.copyfile(alpha_db, beta_context.db_path)  # a real copy: one link, valid SQLite
    before = beta_context.db_path.read_bytes()
    with pytest.raises(WorkspaceMismatch):
        Store.open(beta_context)
    assert beta_context.db_path.read_bytes() == before

    reopened = open_store(tmp_path / "alpha", "client_alpha")
    try:
        assert reopened.trace("DS-000001")["client"] == "client_alpha"
    finally:
        reopened.close()
    record_b2(
        "b2_foreign_database",
        {
            "owner_refused": True,
            "bytes_unchanged": True,
            "copied_size": len(before),
        },
    )


def test_decision_belongs_to_one_task_lead(tmp_path: Path) -> None:
    store = open_store(tmp_path / "decision-scope")
    store.bind_task("task-a", "alpha")
    store.bind_task("task-b", "alpha")
    first = ingest(store, batch_of("batch-a"), [record("o-a", "S1", "shared text")], task_document=task(task_id="task-a"))
    second = ingest(store, batch_of("batch-b"), [record("o-b", "S1", "shared text")], task_document=task(task_id="task-b"))
    code_a = first["new_codes"][0]
    # One source object is one lead per workspace: the second task reuses the
    # same lead code instead of issuing a duplicate that points at the same post.
    assert second["new_codes"] == []
    assert second["reused_codes"] == [code_a]
    assert second["objects"]["xiaohongshu|post|S1"] == code_a
    code_b = code_a
    database = sqlite3.connect(str(store.path))
    try:
        database.execute(
            "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at) "
            "SELECT lead_id, content_id, ?, ?, ? FROM leads WHERE code = ?",
            ("approved", "prepared by test SQL", "2026-12-13T09:30:00+08:00", code_a),
        )
        database.commit()
    finally:
        database.close()
    trace = store.trace(code_a)
    assert trace["decision"] == "approved"
    assert trace["task_id"] == "task-b"
    assert trace["batches"] == ["batch-a", "batch-b"]
    assert trace["observations"] == ["o-a", "o-b"]

    changed = ingest(store, batch_of("batch-c"), [record("o-c", "S1", "shared text v2")], task_document=task(task_id="task-b"))
    assert changed["reused_codes"] == [code_b]
    trace_changed = store.trace(code_b)
    assert trace_changed["decision"] is None
    assert trace_changed["content"]["revision"] == 2
    assert store._connection.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
    assert store._connection.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 1
    record_b2(
        "b2_decision_scope",
        {
            "codes": [code_a, code_b],
            "task_a": {"decision": trace["decision"], "batches": trace["batches"], "observations": trace["observations"]},
            "task_b": {"decision": trace_changed["decision"], "batch": trace_changed["batches"], "observations": trace_changed["observations"]},
            "changed_revision": trace_changed["content"]["revision"],
        },
    )
    store.close()


def test_retry_fingerprint_covers_task_batch_and_observation(tmp_path: Path) -> None:
    store = open_store(tmp_path / "fingerprint")
    store.bind_task("task-x", "alpha")
    base_task = task(task_id="task-x")
    base_records = [record("o-1", "S1", "fingerprint text")]
    base_batch = batch_of("batch-1")
    ingest(store, base_batch, base_records, task_document=base_task)
    replay = ingest(store, base_batch, base_records, task_document=base_task)
    assert replay["replayed"] is True
    baseline = counts(store)
    baseline_counter = counter(store)

    variants = {
        "goal": (task(task_id="task-x", goal="changed goal"), base_batch, base_records, "sim-x"),
        "lexicon": (task(task_id="task-x", lexicon={"direct_demand": ["changed token"]}), base_batch, base_records, "sim-x"),
        "city": (task(task_id="task-x", city="SAMPLE-CITY-B"), base_batch, base_records, "sim-x"),
        "pack": (task(task_id="task-x", pack={"name": "design", "version": "0.2.0"}), base_batch, base_records, "sim-x"),
        "platforms": (task(task_id="task-x", platforms=["xiaohongshu"]), base_batch, base_records, "sim-x"),
        "run_at": (base_task, batch_of("batch-1", run_at="2026-12-13T09:30:00+08:00"), base_records, "sim-x"),
        "trigger": (base_task, batch_of("batch-1", trigger="manual_rerun"), base_records, "sim-x"),
        "url": (
            base_task,
            base_batch,
            [record("o-1", "S1", "fingerprint text", url="https://example.invalid/post/changed")],
            "sim-x",
        ),
        "author": (
            base_task,
            base_batch,
            [record("o-1", "S1", "fingerprint text", author="other_author")],
            "sim-x",
        ),
        "published_at": (
            base_task,
            base_batch,
            [record("o-1", "S1", "fingerprint text", published_at="2026-12-11T10:00:00+08:00")],
            "sim-x",
        ),
        "collected_at": (
            base_task,
            base_batch,
            [record("o-1", "S1", "fingerprint text", collected_at="2026-12-13T08:30:00+08:00")],
            "sim-x",
        ),
        "driver": (base_task, base_batch, base_records, "sim-other"),
        "text": (base_task, base_batch, [record("o-1", "S1", "fingerprint text changed")], "sim-x"),
    }
    refused = []
    for label, (task_document, batch_document, records, driver_id) in variants.items():
        with pytest.raises(BatchReplayConflict):
            ingest(store, batch_document, records, task_document=task_document, driver_id=driver_id)
        assert counts(store) == baseline, label
        assert counter(store) == baseline_counter, label
        refused.append(label)
    record_b2(
        "b2_fingerprint",
        {
            "refused": refused,
            "counts_after_each": baseline,
            "counter_after_each": baseline_counter,
            "replay_ok": replay["replayed"],
        },
    )
    store.close()


def test_observation_evidence_is_kept_per_batch(tmp_path: Path) -> None:
    store = open_store(tmp_path / "evidence")
    store.bind_task("task-x", "alpha")
    first_url = "https://example.invalid/xhs/post/S1"
    second_url = "https://example.invalid/xhs/post/S1-mirrored"
    first = [record("o-1", "S1", "same material text", url=first_url, author="author_one")]
    second = [
        record(
            "o-2",
            "S1",
            "same material text",
            url=second_url,
            author="author_two",
            collected_at="2026-12-13T09:10:00+08:00",
            published_at="2026-12-11T10:00:00+08:00",
        )
    ]
    ingest(store, batch_of("batch-1"), first, task_document=task(task_id="task-x"))
    ingest(store, batch_of("batch-2"), second, task_document=task(task_id="task-x"))
    code = store.trace("DS-000001")["code"]
    trace = store.trace(code)
    assert trace["content"]["revision"] == 1
    assert trace["batches"] == ["batch-1", "batch-2"]
    database = read_only(store.path)
    try:
        rows = [
            list(row)
            for row in database.execute(
                "SELECT o.batch_id, o.evidence_json FROM observations o "
                "JOIN leads l ON l.source_id = o.source_id ORDER BY o.rowid"
            )
        ]
    finally:
        database.close()
    first_evidence = json.loads(rows[0][1])
    second_evidence = json.loads(rows[1][1])
    assert first_evidence["canonical_url"] == first_url
    assert second_evidence["canonical_url"] == second_url
    assert (first_evidence["author_id"], second_evidence["author_id"]) == ("author_one", "author_two")
    assert first_evidence["published_at"] != second_evidence["published_at"]
    assert first_evidence["text"] == second_evidence["text"]
    record_b2(
        "b2_evidence_history",
        {
            "revision": trace["content"]["revision"],
            "batches": trace["batches"],
            "first": {key: first_evidence[key] for key in ("canonical_url", "author_id", "published_at")},
            "second": {key: second_evidence[key] for key in ("canonical_url", "author_id", "published_at")},
        },
    )
    store.close()


@pytest.mark.parametrize("bad", [None, "", "   ", "a|b", "None", "null"])
def test_identifiers_reject_empty_null_and_pipe(tmp_path: Path, bad) -> None:
    with pytest.raises(ValueError):
        SourceLocator("xiaohongshu", "post", bad)
    store = open_store(tmp_path / "identifiers")
    store.bind_task("task-x", "alpha")
    records = [record("o-1", "S1", "text")]
    records[0]["observation_id"] = bad
    with pytest.raises(UntrustedField):
        ingest(store, batch_of("batch-1"), records, task_document=task(task_id="task-x"))
    with pytest.raises(UntrustedField):
        ingest(store, batch_of(bad), [record("o-2", "S2", "text")], task_document=task(task_id="task-x"))
    with pytest.raises(WorkspaceMismatch):
        ingest(store, batch_of("batch-3"), [record("o-3", "S3", "text")], task_document=task(task_id="task-x", workspace_id=bad))
    assert counts(store)["batches"] == 0
    store.close()


def test_driver_and_task_platform_must_agree(tmp_path: Path) -> None:
    store = open_store(tmp_path / "platforms")
    store.bind_task("task-x", "alpha")
    mismatched = record("o-1", "S1", "text", platform="generic_jobs")
    with pytest.raises(UntrustedField):
        ingest_batch(
            store,
            task(task_id="task-x"),
            batch_of("batch-1"),
            [StaticDriver("sim-x", "xiaohongshu", [mismatched])],
            build_adapters(),
        )
    jobs_only = task(task_id="task-x", platforms=["generic_jobs"])
    with pytest.raises(UnsupportedPlatform):
        ingest_batch(
            store,
            jobs_only,
            batch_of("batch-2"),
            drivers_for([record("o-2", "S2", "text")]),
            build_adapters(),
        )
    assert counts(store)["batches"] == 0
    record_b2(
        "b2_platform_agreement",
        {"driver_mismatch": "UntrustedField", "task_platform_mismatch": "UnsupportedPlatform", "batches": 0},
    )
    store.close()


def test_source_item_rejects_uncoerced_identifiers() -> None:
    bad_record = {
        "observation_id": None,
        "collected_at": "2026-12-13T08:00:00+08:00",
        "fetch": {
            "platform": "xiaohongshu",
            "object_type": "post",
            "stable_source_id": "S1",
            "canonical_url": "https://example.invalid/p/S1",
            "author_handle": "a",
            "text": "t",
        },
    }
    with pytest.raises(UntrustedField):
        SourceItem.from_record("sim-x", bad_record)
    pipe_record = json.loads(json.dumps(bad_record))
    pipe_record["observation_id"] = "o|1"
    with pytest.raises(UntrustedField):
        SourceItem.from_record("sim-x", pipe_record)
