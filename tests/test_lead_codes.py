"""B2: workspace-scoped numbering, idempotency, rollback, versions and isolation."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path

import pytest

from b2_harness import build_adapters, open_store, read_only, record_b2
from deepsale.drivers.base import StaticDriver
from deepsale.ingest import ingest_batch
from deepsale.store import (
    BatchReplayConflict,
    BatchWriteFailed,
    DriverRefused,
    PaidSourceRefused,
    UntrustedField,
)
from deepsale.workspace import SharedStorage

TASK = {
    "task_id": "task-alpha-design",
    "workspace_id": "alpha",
    "client_id": "client_alpha",
    "goal": "synthetic packaging design demand",
    "platforms": ["xiaohongshu"],
    "pack": {"name": "design", "version": "0.1.0"},
    "city": "SAMPLE-CITY-A",
    "time_window_days": 30,
    "exclude_signals": ["seller_self_promotion"],
    "review_required": True,
    "lexicon": {"direct_demand": ["packaging design"]},
}


@pytest.fixture
def store(tmp_path: Path):
    opened = open_store(tmp_path / "root")
    opened.bind_task(TASK["task_id"], TASK["workspace_id"])
    try:
        yield opened
    finally:
        opened.close()


def record(
    observation_id: str,
    stable_source_id: str,
    text: str,
    *,
    author: str = "synthetic_author",
    object_type: str = "post",
    parent: str | None = None,
    extended: dict | None = None,
    driver_id: str = "sim-x",
) -> dict:
    return {
        "observation_id": observation_id,
        "driver_id": driver_id,
        "collected_at": "2026-12-13T08:00:00+08:00",
        "fetch": {
            "platform": "xiaohongshu",
            "object_type": object_type,
            "stable_source_id": stable_source_id,
            "parent_stable_source_id": parent,
            "canonical_url": "https://example.invalid/%s/%s" % (object_type, stable_source_id),
            "author_handle": author,
            "author_display": author.upper(),
            "published_at": "2026-12-10T10:00:00+08:00",
            "structured_city": "SAMPLE-CITY-A",
            "text": text,
            "extended": extended or {},
        },
    }


def batch_of(batch_id: str) -> dict:
    return {
        "batch_id": batch_id,
        "run_at": "2026-12-13T09:00:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {"pack": "design@0.1.0", "city": "SAMPLE-CITY-A", "time_window_days": 30},
    }


def drivers_for(records: list[dict], *, driver_id: str = "sim-x"):
    return [StaticDriver(driver_id, "xiaohongshu", records)]


def ingest(shop, batch_id: str, records: list[dict], task=None):
    return ingest_batch(shop, task or TASK, batch_of(batch_id), drivers_for(records), build_adapters())


def counts(shop) -> dict:
    database = read_only(shop.path)
    try:
        return {
            table: database.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
            for table in ("batches", "observations", "sources", "contents", "leads", "decisions")
        }
    finally:
        database.close()


def counter(shop) -> int:
    database = read_only(shop.path)
    try:
        return database.execute("SELECT next_value FROM code_counter").fetchone()[0]
    finally:
        database.close()


def test_same_batch_replay_is_idempotent(store) -> None:
    records = [record("o1", "S1", "first text"), record("o2", "S2", "second text")]
    first = ingest(store, "batch-1", records)
    before = counts(store)
    second = ingest(store, "batch-1", records)
    after = counts(store)
    assert second["replayed"] is True
    assert first["codes"] == second["codes"]
    assert before == after
    assert counter(store) == 3
    record_b2(
        "b2_replay",
        {"codes": first["codes"], "counts": after, "replayed": second["replayed"], "counter": 3},
    )


def test_changed_content_under_the_same_batch_is_refused(store) -> None:
    records = [record("o1", "S1", "first text"), record("o2", "S2", "second text")]
    ingest(store, "batch-1", records)
    before = counts(store)
    changed = [record("o1", "S1", "first text, materially changed"), record("o2", "S2", "second text")]
    with pytest.raises(BatchReplayConflict):
        ingest(store, "batch-1", changed)
    assert counts(store) == before
    assert counter(store) == 3
    record_b2("b2_batch_conflict", {"before": before, "after": counts(store), "counter": 3})


def test_mid_write_failure_rolls_back_and_retry_succeeds(store) -> None:
    broken = [
        record("o1", "S1", "alpha text"),
        record("o2", "S2", "beta text"),
        record("o1", "S3", "duplicate observation id"),
    ]
    before = counts(store)
    assert counter(store) == 1
    with pytest.raises(BatchWriteFailed):
        ingest(store, "batch-bad", broken)
    rolled_back = counts(store)
    assert rolled_back == {table: 0 for table in rolled_back}
    assert counter(store) == 1
    fixed = [
        record("o1", "S1", "alpha text"),
        record("o2", "S2", "beta text"),
        record("o3", "S3", "gamma text"),
    ]
    result = ingest(store, "batch-good", fixed)
    assert result["new_codes"] == ["DS-000001", "DS-000002", "DS-000003"]
    assert counter(store) == 4
    record_b2(
        "b2_rollback",
        {
            "before": before,
            "counter_before": 1,
            "after_failure": rolled_back,
            "counter_after_failure": 1,
            "retry_codes": result["new_codes"],
        },
    )


def test_concurrent_batches_never_reuse_a_number(tmp_path: Path) -> None:
    root = tmp_path / "concurrent"
    setup = open_store(root)
    setup.bind_task(TASK["task_id"], TASK["workspace_id"])
    setup.close()
    errors: list[str] = []
    results: list[dict] = []
    barrier = threading.Barrier(2)

    def worker(index: int) -> None:
        try:
            shop = open_store(root)
            try:
                records = [
                    record(
                        "w%d-o%d" % (index, item),
                        "W%d-S%d" % (index, item),
                        "worker %d text %d" % (index, item),
                    )
                    for item in range(3)
                ]
                barrier.wait(timeout=10)
                results.append(ingest(shop, "batch-w%d" % index, records))
            finally:
                shop.close()
        except BaseException as error:  # noqa: BLE001 - recorded for the receipt
            errors.append(repr(error))

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    codes = sorted(code for result in results for code in result["new_codes"])
    assert errors == []
    assert codes == ["DS-%06d" % index for index in range(1, 7)]
    inspection = open_store(root)
    try:
        assert counter(inspection) == 7
        database = read_only(inspection.path)
        try:
            leads = database.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
            observations = database.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        finally:
            database.close()
    finally:
        inspection.close()
    assert (leads, observations) == (6, 6)
    record_b2(
        "b2_concurrent",
        {
            "codes": codes,
            "leads": leads,
            "observations": observations,
            "errors": errors,
            "counter": 7,
            "workers": [
                {"batch": result["batch_id"], "codes": result["new_codes"], "observations": result["observations"]}
                for result in results
            ],
        },
    )


def test_concurrent_same_object_yields_one_lead(tmp_path: Path) -> None:
    root = tmp_path / "same-object"
    setup = open_store(root)
    setup.bind_task(TASK["task_id"], TASK["workspace_id"])
    setup.close()
    barrier = threading.Barrier(2)
    results: list[dict] = []

    def worker(index: int) -> None:
        shop = open_store(root)
        try:
            records = [record("same-o%d" % index, "SAME-S", "unchanged shared text", driver_id="sim-%d" % index)]
            barrier.wait(timeout=10)
            results.append(ingest(shop, "batch-same-%d" % index, records))
        finally:
            shop.close()

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    codes = {code for result in results for code in result["new_codes"]}
    reused = [code for result in results for code in result["reused_codes"]]
    assert len(codes) == 1
    assert len(reused) == 1
    inspection = open_store(root)
    try:
        database = read_only(inspection.path)
        try:
            leads = database.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
            observations = database.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
            contents = database.execute("SELECT COUNT(*) FROM contents").fetchone()[0]
        finally:
            database.close()
    finally:
        inspection.close()
    assert (leads, observations, contents) == (1, 2, 1)
    record_b2(
        "b2_same_object_concurrent",
        {"code": sorted(codes)[0], "reused": reused, "leads": leads, "observations": observations},
    )


def test_changed_text_makes_a_new_revision_without_inheriting_the_decision(store) -> None:
    original = "packaging design text A"
    code = ingest(store, "batch-a", [record("o-a", "S1", original)])["new_codes"][0]
    database = sqlite3.connect(str(store.path))
    try:
        database.execute(
            "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at) "
            "SELECT lead_id, content_id, ?, ?, ? FROM leads WHERE code = ?",
            ("approved", "prepared by test SQL", "2026-12-13T09:30:00+08:00", code),
        )
        database.commit()
    finally:
        database.close()
    changed = "packaging design text B"
    second = ingest(store, "batch-b", [record("o-b", "S1", changed)])
    third = ingest(store, "batch-c", [record("o-c", "S1", original)])
    assert second["reused_codes"] == [code]
    assert third["reused_codes"] == [code]
    trace = store.trace(code)
    assert trace["content"]["revision"] == 3
    assert trace["content"]["text"] == original
    assert trace["decision"] is None
    database = read_only(store.path)
    try:
        revisions = [row[0] for row in database.execute("SELECT revision FROM contents ORDER BY revision")]
        decisions = [row[0] for row in database.execute("SELECT decision FROM decisions")]
    finally:
        database.close()
    assert revisions == [1, 2, 3]
    assert decisions == ["approved"]
    record_b2(
        "b2_revisions",
        {
            "code": code,
            "revisions": revisions,
            "current_revision": trace["content"]["revision"],
            "current_decision": trace["decision"],
            "decisions": decisions,
            "reused": [second["reused_codes"], third["reused_codes"]],
        },
    )


def test_untrusted_input_fields_and_drivers_are_refused(store) -> None:
    forged = record("o1", "S1", "text")
    forged["fetch"]["approved"] = True
    with pytest.raises(UntrustedField):
        ingest(store, "batch-1", [forged])

    class WriteDriver(StaticDriver):
        read_only = False

    write_driver = WriteDriver("sim-w", "xiaohongshu", [record("o2", "S2", "text")])
    with pytest.raises(DriverRefused):
        ingest_batch(store, TASK, batch_of("batch-2"), [write_driver], build_adapters())

    class PaidDriver(StaticDriver):
        paid = True

    paid_driver = PaidDriver("sim-p", "xiaohongshu", [record("o3", "S3", "text")])
    with pytest.raises(PaidSourceRefused):
        ingest_batch(store, TASK, batch_of("batch-3"), [paid_driver], build_adapters())
    assert counts(store)["batches"] == 0
    record_b2(
        "b2_untrusted",
        {
            "forged_decision": "UntrustedField",
            "write_driver": "DriverRefused",
            "paid_driver": "PaidSourceRefused",
            "batches": 0,
        },
    )


def test_batch_snapshots_are_frozen_per_batch(store) -> None:
    ingest(store, "batch-1", [record("o1", "S1", "text")])
    changed_task = dict(TASK)
    changed_task["lexicon"] = {"direct_demand": ["changed token"]}
    changed_task["city"] = "SAMPLE-CITY-B"
    ingest(store, "batch-2", [record("o2", "S2", "other text")], task=changed_task)
    database = read_only(store.path)
    try:
        first_snapshot = json.loads(
            database.execute("SELECT snapshot_json FROM batches WHERE batch_id = 'batch-1'").fetchone()[0]
        )
        second_snapshot = json.loads(
            database.execute("SELECT snapshot_json FROM batches WHERE batch_id = 'batch-2'").fetchone()[0]
        )
    finally:
        database.close()
    assert first_snapshot["task"]["lexicon"] == {"direct_demand": ["packaging design"]}
    assert first_snapshot["task"]["city"] == "SAMPLE-CITY-A"
    assert first_snapshot["batch"]["task_snapshot"]["pack"] == "design@0.1.0"
    assert second_snapshot["task"]["city"] == "SAMPLE-CITY-B"
    record_b2(
        "b2_snapshots",
        {
            "first_city": first_snapshot["task"]["city"],
            "first_lexicon": first_snapshot["task"]["lexicon"],
            "second_city": second_snapshot["task"]["city"],
        },
    )


def test_wal_sidecars_allow_a_second_open_and_hardlinks_are_refused(tmp_path: Path) -> None:
    root = tmp_path / "wal"
    store = open_store(root)
    store.bind_task(TASK["task_id"], TASK["workspace_id"])
    ingest(store, "batch-1", [record("o1", "S1", "wal text")])
    wal = Path(str(store.path) + "-wal")
    assert wal.exists()
    second = open_store(root)
    second.close()
    store.close()

    other_root = tmp_path / "hardlinked"
    seeded = open_store(other_root)
    seeded_db = seeded.path
    seeded.close()
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x")
    target = Path(str(seeded_db) + "-wal")
    if target.exists():
        target.unlink()
    os.link(outside, target)
    with pytest.raises(SharedStorage):
        open_store(other_root)
    record_b2(
        "b2_sidecars",
        {"wal_present_while_open": True, "second_open_allowed": True, "hardlinked_sidecar_refused": True},
    )
