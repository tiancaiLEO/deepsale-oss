"""B2: the 1A sample through the production ingest entry, read back from SQLite."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from b2_harness import (
    batch_meta,
    build_adapters,
    build_drivers,
    inbox,
    open_store,
    read_only,
    record_b2,
)

from deepsale.ingest import ingest_batch
from deepsale.store import StorageUnsafe, Store, UnknownTask, WorkspaceMismatch
from deepsale.workspace import MissingBinding, WorkspaceContext


def test_first_batch_collapses_the_double_driver_post(delivered) -> None:
    first = delivered["first"]
    database = read_only(delivered["alpha_work_db"])
    try:
        per_batch = dict(
            database.execute("SELECT batch_id, COUNT(*) FROM observations GROUP BY batch_id").fetchall()
        )
        object_count = database.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        post_observations = database.execute(
            "SELECT o.driver_id FROM observations o JOIN sources s USING(source_id) "
            "WHERE s.platform = 'xiaohongshu' AND s.object_type = 'post' "
            "AND s.stable_source_id = 'SRC-POST-0001' ORDER BY o.rowid"
        ).fetchall()
        comment_sources = database.execute(
            "SELECT COUNT(*) FROM sources WHERE object_type = 'comment'"
        ).fetchone()[0]
        independent_posts = database.execute(
            "SELECT stable_source_id, parent_stable_source_id FROM sources "
            "WHERE stable_source_id IN ('SRC-POST-0006', 'SRC-POST-0007') ORDER BY stable_source_id"
        ).fetchall()
        parent_rows = database.execute(
            "SELECT COUNT(*) FROM sources WHERE stable_source_id = 'SRC-POST-0002'"
        ).fetchone()[0]
        job = database.execute(
            "SELECT c.text, c.extended_json FROM sources s JOIN contents c USING(source_id) "
            "WHERE s.stable_source_id = 'SRC-JOB-0001'"
        ).fetchone()
    finally:
        database.close()

    assert first["observations"] == 7
    assert first["objects_seen"] == 6
    assert len(set(first["codes"].values())) == 6
    assert sum(per_batch.values()) == 11
    assert per_batch == {"batch-alpha-0001": 7, "batch-alpha-0002": 4}
    assert object_count == 7
    assert [row[0] for row in post_observations] == ["sim-xhs-a", "sim-xhs-b", "sim-xhs-b"]
    assert comment_sources == 0
    assert independent_posts == [
        ("SRC-POST-0006", None),
        ("SRC-POST-0007", None),
    ]
    assert parent_rows == 0
    assert job[0].startswith("Hiring a packaging designer.")
    assert json.loads(job[1]) == {
        "employment_type": "full_time_onsite",
        "city": "SAMPLE-CITY-A",
        "salary": "20-30K",
    }
    record_b2(
        "b2_batch1",
        {
            "observations": first["observations"],
            "objects": first["objects_seen"],
            "codes": first["codes"],
            "post_drivers": [row[0] for row in post_observations],
            "comment_sources": comment_sources,
            "independent_posts": independent_posts,
            "parent_ingested": parent_rows,
            "job_extended": json.loads(job[1]),
        },
    )


def test_second_batch_reuses_three_codes_and_one_new(delivered) -> None:
    first = delivered["first"]
    second = delivered["second"]
    assert second["observations"] == 4
    assert second["new_objects"] == 1
    assert len(second["new_codes"]) == 1
    assert len(second["reused_codes"]) == 3
    assert second["codes"]["obs2-post-repeat"] == first["codes"]["obs-post-driver-a"]
    assert second["codes"]["obs2-comment-b-repeat"] == first["codes"]["obs-comment-b"]
    assert second["codes"]["obs2-ad-repeat"] == first["codes"]["obs-advertisement"]
    assert second["codes"]["obs2-new-post"] not in first["codes"].values()
    database = read_only(delivered["alpha_work_db"])
    try:
        batches = database.execute("SELECT batch_id FROM batches ORDER BY rowid").fetchall()
        observations = database.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        leads = database.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    finally:
        database.close()
    assert [row[0] for row in batches] == ["batch-alpha-0001", "batch-alpha-0002"]
    assert observations == 11
    assert leads == 7
    record_b2(
        "b2_batch2",
        {
            "observations": second["observations"],
            "new_codes": second["new_codes"],
            "reused_codes": second["reused_codes"],
            "total_observations": observations,
            "leads": leads,
            "batches": [row[0] for row in batches],
        },
    )


def test_trace_from_a_code_to_task_batch_version_text_and_evidence(delivered) -> None:
    store = open_store(delivered["alpha_root"], "client_alpha")
    try:
        code = delivered["first"]["codes"]["obs-post-driver-a"]
        trace = store.trace(code)
        job = store.trace(delivered["first"]["codes"]["obs-job"])
    finally:
        store.close()
    assert trace["task_id"] == "task-alpha-design"
    assert trace["workspace_id"] == "alpha"
    assert trace["client"] == "client_alpha"
    assert trace["object_key"] == "xiaohongshu|post|SRC-POST-0001"
    assert trace["content"]["revision"] == 1
    assert "cold-brew" in trace["content"]["text"]
    assert trace["source"]["author_id"] == "sample_brand_owner_a"
    assert trace["source"]["author_display"] == "SAMPLE BRAND OWNER A"
    assert trace["source"]["canonical_url"].endswith("SRC-POST-0001")
    assert trace["batches"] == ["batch-alpha-0001", "batch-alpha-0002"]
    assert sorted(trace["observations"]) == [
        "obs-post-driver-a",
        "obs-post-driver-b",
        "obs2-post-repeat",
    ]
    assert trace["decision"] == "approved"
    assert job["content"]["extended"]["salary"] == "20-30K"
    record_b2("b2_trace", {"trace": trace, "job_revision": job["content"]["revision"]})


def test_task_binding_is_trusted_and_self_reported_client_is_checked(tmp_path: Path) -> None:
    store = open_store(tmp_path / "binding", "client_alpha")
    task = inbox()["task"]
    batch = inbox()["batches"][0]
    try:
        with pytest.raises(UnknownTask):
            ingest_batch(store, task, batch_meta(batch), build_drivers(batch), build_adapters())
        store.bind_task(task["task_id"], task["workspace_id"])
        other = dict(task)
        other["client_id"] = "client_beta"
        with pytest.raises(WorkspaceMismatch):
            ingest_batch(store, other, batch_meta(batch), build_drivers(batch), build_adapters())
        wrong_task = dict(task)
        wrong_task["task_id"] = "task-somebody-else"
        with pytest.raises(UnknownTask):
            ingest_batch(store, wrong_task, batch_meta(batch), build_drivers(batch), build_adapters())
        counts = read_only(store.path)
        try:
            assert counts.execute("SELECT COUNT(*) FROM batches").fetchone()[0] == 0
        finally:
            counts.close()
        record_b2(
            "b2_binding",
            {"unbound": "UnknownTask", "self_reported_client": "WorkspaceMismatch", "batches_written": 0},
        )
    finally:
        store.close()


def test_a_tampered_context_is_refused_before_opening(tmp_path: Path) -> None:
    import dataclasses

    alpha = open_store(tmp_path / "alpha", "client_alpha")
    beta = open_store(tmp_path / "beta", "client_beta")
    try:
        before = alpha.path.read_bytes()
        tampered = dataclasses.replace(alpha.context, db_path=beta.path)
        with pytest.raises(StorageUnsafe):
            Store.open(tampered)
        assert alpha.path.read_bytes() == before
        record_b2("b2_tampered_context", {"refused": True, "source_bytes_unchanged": True})
    finally:
        alpha.close()
        beta.close()


def test_ingest_needs_no_table_configuration(delivered) -> None:
    context = WorkspaceContext.open(
        delivered["alpha_root"], mode="agency", clients=("client_alpha", "client_beta"), client="client_alpha"
    )
    with pytest.raises(MissingBinding):
        context.binding_for("task-alpha-design")
    record_b2("b2_no_table_config", {"binding_for_raises": "MissingBinding", "ingested_batches": 2})


def test_production_sources_do_not_reference_the_sample() -> None:
    root = Path(__file__).resolve().parent.parent / "core" / "deepsale"
    banned = ("batch-alpha", "obs-post", "SRC-", "fixtures", "expectations", "sample_id")
    findings = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for token in banned:
            if token in text:
                findings.append([path.name, token])
    assert findings == []
    record_b2("b2_no_sample_leak", {"files_scanned": len(list(root.rglob("*.py"))), "findings": findings})


def test_two_clients_parallel_same_numbers_different_material_and_decisions(delivered) -> None:
    alpha = delivered["alpha_stats"]
    beta = delivered["beta_stats"]
    alpha_codes = [row[0] for row in alpha["leads"]]
    beta_codes = [row[0] for row in beta["leads"]]
    assert alpha_codes[:2] == ["DS-000001", "DS-000002"]
    assert beta_codes == ["DS-000001", "DS-000002"]
    assert alpha["leads"][0][3] != beta["leads"][0][3]
    assert alpha["decisions"][0][2] == "approved"
    assert beta["decisions"][0][2] == "rejected"
    assert alpha["counts"]["batches"] == 2
    assert beta["counts"]["batches"] == 1
    record_b2(
        "b2_two_clients",
        {
            "alpha": {"codes": alpha_codes, "decision": alpha["decisions"], "counts": alpha["counts"]},
            "beta": {"codes": beta_codes, "decision": beta["decisions"], "counts": beta["counts"]},
        },
    )


def test_cross_client_ingest_is_refused_without_writes(delivered, tmp_path: Path) -> None:
    beta = open_store(tmp_path / "beta-alone", "client_beta")
    task = inbox()["task"]
    batch = inbox()["batches"][0]
    try:
        beta.bind_task(task["task_id"], task["workspace_id"])
        before = beta.path.read_bytes()
        with pytest.raises(WorkspaceMismatch):
            ingest_batch(beta, task, batch_meta(batch), build_drivers(batch), build_adapters())
        assert beta.path.read_bytes() == before
        record_b2("b2_cross_client", {"refused": True, "bytes_unchanged": True})
    finally:
        beta.close()


def test_delivered_databases_are_closed_and_carry_no_credentials(delivered) -> None:
    alpha_path = Path(delivered["alpha_db"])
    beta_path = Path(delivered["beta_db"])
    assert alpha_path.is_file() and beta_path.is_file()
    assert not Path(str(alpha_path) + "-wal").exists()
    for path in (alpha_path, beta_path):
        data = path.read_bytes()
        lowered = data.lower()
        assert b"api_key" not in lowered and b"secret_key" not in lowered and b"password" not in lowered
    record_b2(
        "b2_db_files",
        {
            "alpha": {"name": alpha_path.name, "bytes": alpha_path.stat().st_size},
            "beta": {"name": beta_path.name, "bytes": beta_path.stat().st_size},
        },
    )


def test_reproducible_queries_are_recorded_with_their_results(delivered) -> None:
    sql = {
        "observations_per_batch": "SELECT batch_id, COUNT(*) FROM observations GROUP BY batch_id ORDER BY batch_id",
        "leads": (
            "SELECT l.code, s.platform, s.object_type, s.stable_source_id, c.revision "
            "FROM leads l JOIN sources s USING(source_id) JOIN contents c USING(content_id) "
            "ORDER BY l.lead_id"
        ),
        "decisions": "SELECT c.revision, d.decision FROM decisions d JOIN contents c USING(content_id)",
        "batches": "SELECT batch_id, trigger, manifest FROM batches ORDER BY rowid",
        "observations_for_code": (
            "SELECT o.observation_id, o.driver_id FROM observations o "
            "JOIN leads l ON l.source_id = o.source_id WHERE l.code = ? ORDER BY o.rowid"
        ),
    }
    database = read_only(delivered["alpha_work_db"])
    try:
        results = {
            "observations_per_batch": [list(row) for row in database.execute(sql["observations_per_batch"])],
            "leads": [list(row) for row in database.execute(sql["leads"])],
            "decisions": [list(row) for row in database.execute(sql["decisions"])],
            "batches": [
                [row[0], row[1], len(row[2])] for row in database.execute(sql["batches"])
            ],
            "observations_for_code": [
                list(row)
                for row in database.execute(
                    sql["observations_for_code"], (delivered["first"]["codes"]["obs-post-driver-a"],)
                )
            ],
        }
    finally:
        database.close()
    record_b2("b2_queries", {"sql": sql, "results": results})
