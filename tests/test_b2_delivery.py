"""B2 delivery proof: same instance root, concurrent first batches, reopen ordering."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import threading
from pathlib import Path

import pytest

from b2_harness import (
    batch_of,
    build_adapters,
    drivers_for,
    ingest,
    open_store,
    read_only,
    record,
    record_b2,
    task,
)
from deepsale.drivers.base import SourceItem, StaticDriver
from deepsale.ingest import ingest_batch
from deepsale.models import LeadSignal, SourceLocator
from deepsale.store import WorkspaceMismatch
from deepsale.workspace import WorkspaceContext

CLIENTS = ("client_alpha", "client_beta")


def test_first_batches_really_overlapped_in_distinct_threads(delivered) -> None:
    timing = delivered["timing"]
    assert timing["parties"] == 2
    assert timing["distinct_threads"] is True
    assert timing["overlap"] is True
    assert timing["overlap_seconds"] > 0
    assert timing["timeout_seconds"] == 15
    for name in ("alpha", "beta"):
        window = timing["windows"][name]
        assert window["started"] < window["finished"]
        assert window["wall_started"] <= window["wall_finished"]
        assert isinstance(window["thread"], int)
    assert delivered["first"]["observations"] == 7
    assert delivered["first"]["objects_seen"] == 6
    assert delivered["beta_result"]["observations"] == 2
    assert delivered["beta_result"]["objects_seen"] == 2
    record_b2("b2_concurrent_first_batches", timing)


def test_ledgers_keep_decision_version_text_and_evidence(delivered) -> None:
    alpha = delivered["ledger"]["alpha"]
    beta = delivered["ledger"]["beta"]
    assert alpha["code"] == beta["code"] == "DS-000001"
    assert alpha["revision"] == beta["revision"] == 1
    assert alpha["decision"] == "approved" and beta["decision"] == "rejected"
    assert "packaging design" in alpha["text"].lower()
    assert "packaging" in beta["text"].lower()
    assert alpha["canonical_url"].startswith("https://example.invalid/")
    assert beta["canonical_url"].startswith("https://example.invalid/")
    assert alpha["content_hash"] != beta["content_hash"]
    assert alpha["batches"] == ["batch-alpha-0001", "batch-alpha-0002"]
    assert beta["batches"] == ["batch-beta-0001"]
    # No comment is ever stored as a lead; the extra buyers are independent posts.
    assert alpha["comments"] == []
    assert beta["comments"] == []
    assert alpha["jobs"][0][0] == "SRC-JOB-0001"
    extended = json.loads(alpha["jobs"][0][1]) if isinstance(alpha["jobs"][0][1], str) else alpha["jobs"][0][1]
    assert extended["employment_type"] == "full_time_onsite"
    assert extended["city"] == "SAMPLE-CITY-A"
    assert extended["salary"] == "20-30K"
    assert alpha["integrity"] == "ok" and beta["integrity"] == "ok"
    assert alpha["foreign_key_violations"] == [] and beta["foreign_key_violations"] == []
    record_b2("b2_ledger_assertions", {"alpha": alpha, "beta": beta})


def test_delivered_copies_pass_integrity_and_foreign_key_checks(delivered) -> None:
    results = {}
    for name in ("alpha_db", "beta_db"):
        database = read_only(delivered[name])
        try:
            results[name] = {
                "integrity": database.execute("PRAGMA integrity_check").fetchone()[0],
                "foreign_key_violations": [list(row) for row in database.execute("PRAGMA foreign_key_check")],
            }
        finally:
            database.close()
    assert results["alpha_db"]["integrity"] == "ok" and results["beta_db"]["integrity"] == "ok"
    assert results["alpha_db"]["foreign_key_violations"] == []
    assert results["beta_db"]["foreign_key_violations"] == []
    record_b2("b2_integrity", results)


def test_first_batch_decision_exists_before_the_second_batch(delivered) -> None:
    reopen = delivered["reopen"]
    assert reopen["decision_present_before_batch2"] is True
    assert reopen["decision_present_after_batch2"] is True
    assert reopen["decision"]["decision"] == "approved"
    assert reopen["decision"]["revision"] == 1
    alpha = delivered["alpha_stats"]
    assert alpha["counts"]["batches"] == 2
    assert alpha["counts"]["observations"] == 11
    assert alpha["counts"]["leads"] == 7
    assert alpha["decisions"] == [["DS-000001", 1, "approved"]]
    assert alpha["observations_per_batch"] == [["batch-alpha-0001", 7], ["batch-alpha-0002", 4]]
    beta = delivered["beta_stats"]
    assert beta["counts"] == {
        "batches": 1,
        "observations": 2,
        "sources": 2,
        "contents": 2,
        "leads": 2,
        "decisions": 1,
    }
    assert beta["decisions"] == [["DS-000001", 1, "rejected"]]
    record_b2(
        "b2_reopen_order",
        {
            "decision_present_before_batch2": reopen["decision_present_before_batch2"],
            "decision_present_after_batch2": reopen["decision_present_after_batch2"],
            "alpha_counts": alpha["counts"],
            "beta_counts": beta["counts"],
        },
    )


def test_same_number_across_clients_has_independent_rows(delivered) -> None:
    alpha_codes = [row[0] for row in delivered["alpha_stats"]["leads"]]
    beta_codes = [row[0] for row in delivered["beta_stats"]["leads"]]
    assert alpha_codes[:2] == ["DS-000001", "DS-000002"]
    assert beta_codes == ["DS-000001", "DS-000002"]
    assert delivered["alpha_stats"]["leads"][0][3] != delivered["beta_stats"]["leads"][0][3]
    assert delivered["alpha_stats"]["decisions"][0][2] != delivered["beta_stats"]["decisions"][0][2]
    assert delivered["alpha_stats"]["path"] != delivered["beta_stats"]["path"]
    assert delivered["alpha_stats"]["owner_client"] == "client_alpha"
    assert delivered["beta_stats"]["owner_client"] == "client_beta"
    record_b2(
        "b2_same_number_two_clients",
        {
            "alpha": {"codes": alpha_codes, "decision": delivered["alpha_stats"]["decisions"]},
            "beta": {"codes": beta_codes, "decision": delivered["beta_stats"]["decisions"]},
            "distinct_databases": delivered["alpha_stats"]["path"] != delivered["beta_stats"]["path"],
        },
    )


def test_same_text_from_different_sources_has_separate_rows(tmp_path: Path) -> None:
    store = open_store(tmp_path / "same-text")
    store.bind_task("task-x", "alpha")
    text = "identical wording, different source"
    post = record("o-post", "S-POST", text, platform="xiaohongshu", object_type="post")
    job = record("o-job", "S-JOB", text, platform="generic_jobs", object_type="post")
    result = ingest_batch(
        store,
        task(task_id="task-x", platforms=["xiaohongshu", "generic_jobs"]),
        batch_of("batch-1"),
        [StaticDriver("sim-x", "xiaohongshu", [post]), StaticDriver("sim-j", "generic_jobs", [job])],
        build_adapters(),
    )
    assert result["objects_seen"] == 2
    assert len(set(result["new_codes"])) == 2
    database = read_only(store.path)
    try:
        rows = [
            list(row)
            for row in database.execute(
                "SELECT s.platform, s.stable_source_id, l.code FROM leads l "
                "JOIN sources s USING(source_id) ORDER BY l.lead_id"
            )
        ]
    finally:
        database.close()
    assert rows == [["xiaohongshu", "S-POST", "DS-000001"], ["generic_jobs", "S-JOB", "DS-000002"]]
    record_b2("b2_same_text_two_sources", {"rows": rows, "objects": result["objects_seen"]})
    store.close()


def test_cross_client_misroute_leaves_rows_and_wal_unchanged(tmp_path: Path) -> None:
    root = tmp_path / "wal-root"
    alpha_context = WorkspaceContext.open(root, mode="agency", clients=CLIENTS, client="client_alpha")
    beta_context = WorkspaceContext.open(root, mode="agency", clients=CLIENTS, client="client_beta")
    alpha = open_store(root, "client_alpha")
    alpha.bind_task("task-alpha", "alpha")
    ingest(
        alpha,
        batch_of("batch-alpha"),
        [record("o-a", "S-A", "alpha material")],
        task_document=task(task_id="task-alpha"),
    )
    alpha.close()

    beta = open_store(root, "client_beta")
    beta.bind_task("task-alpha", "alpha")  # binding exists here too, but the client differs
    beta.bind_task("task-beta", "beta")
    ingest(
        beta,
        batch_of("batch-beta"),
        [record("o-b", "S-B", "beta material")],
        task_document=task(task_id="task-beta", workspace_id="beta", client_id="client_beta"),
    )
    wal = Path(str(beta.path) + "-wal")
    assert wal.exists()

    def snapshot() -> dict:
        database = read_only(beta.path)
        try:
            rows = {
                table: database.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
                for table in ("batches", "observations", "sources", "contents", "leads", "decisions")
            }
        finally:
            database.close()
        alpha_rows = read_only(alpha_context.db_path)
        try:
            alpha_counts = {
                table: alpha_rows.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
                for table in ("batches", "observations", "leads")
            }
        finally:
            alpha_rows.close()
        return {
            "beta_rows": rows,
            "alpha_rows": alpha_counts,
            "wal_size": wal.stat().st_size,
            "wal_sha256": hashlib.sha256(wal.read_bytes()).hexdigest(),
        }

    before = snapshot()
    with pytest.raises(WorkspaceMismatch):
        ingest_batch(
            beta,
            task(task_id="task-alpha", client_id="client_alpha"),
            batch_of("batch-misroute"),
            drivers_for([record("o-x", "S-X", "misrouted material")]),
            build_adapters(),
        )
    after = snapshot()
    assert after == before
    beta.close()
    record_b2("b2_misroute_wal", {"before": before, "after": after, "unchanged": after == before})


def test_self_hosted_default_ingests_into_an_empty_database(tmp_path: Path) -> None:
    from deepsale.store import Store

    context = WorkspaceContext.open(tmp_path / "self-hosted", mode="self-hosted", client="default")
    opened = Store.open(context)
    try:
        assert opened.path.name == "deepsale.db"
        opened.bind_task("task-default", "default")
        result = ingest(
            opened,
            batch_of("batch-default"),
            [record("o-d", "S-D", "self hosted demand")],
            task_document=task(task_id="task-default", workspace_id="default", client_id="default"),
        )
        assert result["new_codes"] == ["DS-000001"]
    finally:
        opened.close()
    reopened = Store.open(context)
    try:
        trace = reopened.trace("DS-000001")
        assert trace["client"] == "default"
        assert trace["workspace_id"] == "default"
    finally:
        reopened.close()
    record_b2(
        "b2_self_hosted",
        {"database": "deepsale.db", "code": "DS-000001", "workspace": "default", "reopened": True},
    )


def test_models_and_tables_have_no_platform_specific_fields(delivered) -> None:
    banned = ("xiaohongshu", "generic_jobs", "xhs", "note_id", "xsec", "aweme", "douyin", "bilibili", "boss")
    field_names = {
        field.name
        for model in (LeadSignal, SourceLocator, SourceItem)
        for field in dataclasses.fields(model)
    }
    assert not [name for name in field_names if any(token in name.lower() for token in banned)]

    database = read_only(delivered["alpha_work_db"])
    try:
        tables = [row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        columns = []
        for table in tables:
            columns.extend(row[1] for row in database.execute("PRAGMA table_info(%s)" % table))
    finally:
        database.close()
    assert not [name for name in columns if any(token in name.lower() for token in banned)]

    core = Path(__file__).resolve().parent.parent / "core" / "deepsale"
    platform_files = {
        "adapters/xiaohongshu.py",
        "drivers/xhs_bsk.py",
        "drivers/xhs_tikhub.py",
        # Phase 2C platform capability description table: the one lightweight
        # data registry that maps platform ids to labels/channels.
        "platforms.py",
    }
    offenders = []
    for path in core.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        # Only the concrete platform adapter and its two concrete driver files
        # may carry platform names; the facade, base, core and service stay
        # platform-neutral.
        if path.relative_to(core).as_posix() in platform_files:
            continue
        text = path.read_text(encoding="utf-8")
        platform_literal = any(token in text for token in banned)
        adapter_import = "from .adapters" in text or "import adapters" in text
        if platform_literal or adapter_import:
            offenders.append(path.name)
    assert offenders == []
    record_b2(
        "b2_platform_neutral",
        {"model_fields": sorted(field_names), "tables": tables, "offenders": offenders},
    )


def test_per_client_configuration_and_credentials_are_distinct(delivered) -> None:
    config = delivered["config"]
    assert config["alpha"]["secret_matches"] is True
    assert config["beta"]["secret_matches"] is True
    assert config["alpha"]["secret_sha256_12"] != config["beta"]["secret_sha256_12"]
    assert config["alpha"]["markers"] != config["beta"]["markers"]
    assert config["alpha"]["database"] == config["beta"]["database"] == "deepsale.db"
    assert config["alpha"]["base"] != config["beta"]["base"]
    blob = json.dumps(config)
    assert "fictional" not in blob.lower()
    assert "client_alpha" in blob and "client_beta" in blob
    record_b2("b2_client_config", config)
