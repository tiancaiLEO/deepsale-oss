"""B2 test support: synthetic sample wiring, store opening and proof recording.

Kept out of ``conftest.py`` so the B1 fixtures stay untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
INBOX_PATH = REPO_ROOT / "tests" / "fixtures" / "inbox.json"

TASK_BASE = {
    "task_id": "task-alpha-design",
    "workspace_id": "alpha",
    "client_id": "client_alpha",
    "goal": "synthetic packaging design demand",
    "platforms": ["xiaohongshu", "generic_jobs"],
    "pack": {"name": "design", "version": "0.1.0"},
    "city": "SAMPLE-CITY-A",
    "time_window_days": 30,
    "exclude_signals": ["seller_self_promotion"],
    "review_required": True,
    "lexicon": {"direct_demand": ["packaging design"]},
}


def inbox() -> dict:
    return json.loads(INBOX_PATH.read_text(encoding="utf-8"))


def batch_meta(batch: dict) -> dict:
    return {key: value for key, value in batch.items() if key != "observations"}


def build_adapters() -> dict:
    from deepsale.adapters import GenericAdapter
    from deepsale.adapters.xiaohongshu import XiaohongshuAdapter

    return {"xiaohongshu": XiaohongshuAdapter(), "generic_jobs": GenericAdapter()}


def build_drivers(batch: dict) -> list:
    from deepsale.drivers.base import StaticDriver

    grouped: dict[str, list] = {}
    platforms: dict[str, str] = {}
    for observation in batch["observations"]:
        driver_id = observation["driver_id"]
        grouped.setdefault(driver_id, []).append(observation)
        platforms[driver_id] = observation["fetch"]["platform"]
    return [
        StaticDriver(driver_id, platforms[driver_id], records)
        for driver_id, records in grouped.items()
    ]


def task(**overrides) -> dict:
    document = json.loads(json.dumps(TASK_BASE))
    document.update(overrides)
    return document


def record(
    observation_id: str,
    stable_source_id: str,
    text: str,
    *,
    platform: str = "xiaohongshu",
    object_type: str = "post",
    author: str = "synthetic_author",
    parent: str | None = None,
    extended: dict | None = None,
    driver_id: str = "sim-x",
    published_at: str = "2026-12-10T10:00:00+08:00",
    collected_at: str = "2026-12-13T08:00:00+08:00",
    url: str | None = None,
) -> dict:
    return {
        "observation_id": observation_id,
        "driver_id": driver_id,
        "collected_at": collected_at,
        "fetch": {
            "platform": platform,
            "object_type": object_type,
            "stable_source_id": stable_source_id,
            "parent_stable_source_id": parent,
            "canonical_url": url or "https://example.invalid/%s/%s" % (object_type, stable_source_id),
            "author_handle": author,
            "author_display": author.upper(),
            "published_at": published_at,
            "structured_city": "SAMPLE-CITY-A",
            "text": text,
            "extended": extended or {},
        },
    }


def batch_of(batch_id: str, **overrides) -> dict:
    document = {
        "batch_id": batch_id,
        "run_at": "2026-12-13T09:00:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {"pack": "design@0.1.0", "city": "SAMPLE-CITY-A", "time_window_days": 30},
    }
    document.update(overrides)
    return document


def drivers_for(records: list[dict], *, driver_id: str = "sim-x", platform: str = "xiaohongshu") -> list:
    from deepsale.drivers.base import StaticDriver

    return [StaticDriver(driver_id, platform, records)]


def ingest(shop, batch: dict, records: list[dict], *, task_document: dict | None = None, driver_id: str = "sim-x"):
    from deepsale.ingest import ingest_batch

    return ingest_batch(
        shop,
        task_document or task(),
        batch,
        drivers_for(records, driver_id=driver_id),
        build_adapters(),
    )


def open_store(root: Path, client: str = "client_alpha", clients=("client_alpha", "client_beta")):
    from deepsale.store import Store
    from deepsale.workspace import AGENCY, WorkspaceContext

    context = WorkspaceContext.open(root, mode=AGENCY, clients=clients, client=client)
    return Store.open(context)


def read_only(path: Path):
    connection = sqlite3.connect(str(path))
    connection.execute("PRAGMA query_only = ON")
    return connection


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


def record_b2(case: str, observed: dict) -> None:
    proof_dir = os.environ.get("OSS_PROOF_DIR")
    if not proof_dir:
        return
    path = Path(proof_dir) / "b2.json"
    entries = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    entries.append({"case": case, "observed": observed})
    scratch = path.with_name(path.name + ".tmp")
    scratch.write_text(json.dumps(entries, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(scratch, path)


@pytest.fixture(scope="session")
def delivered(tmp_path_factory):
    """Two-batch alpha ledger and the parallel beta ledger, closed and read back."""
    import shutil

    from deepsale.ingest import ingest_batch

    base = tmp_path_factory.mktemp("b2-delivered")
    data = inbox()
    task_document = data["task"]
    batches = data["batches"]
    adapters = build_adapters()

    alpha = open_store(base / "alpha-root", "client_alpha")
    alpha.bind_task(task_document["task_id"], task_document["workspace_id"])
    first = ingest_batch(
        alpha, task_document, batch_meta(batches[0]), build_drivers(batches[0]), adapters
    )
    alpha.close()
    alpha = open_store(base / "alpha-root", "client_alpha")
    second = ingest_batch(
        alpha, task_document, batch_meta(batches[1]), build_drivers(batches[1]), adapters
    )
    post_code = first["codes"]["obs-post-driver-a"]
    connection = sqlite3.connect(str(alpha.path))
    try:
        connection.execute(
            "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at) "
            "SELECT lead_id, content_id, ?, ?, ? FROM leads WHERE code = ?",
            ("approved", "prepared by test SQL", "2026-12-13T09:10:00+08:00", post_code),
        )
        connection.commit()
    finally:
        connection.close()
    alpha.close()

    beta_task = dict(task_document)
    beta_task.update({"task_id": "task-beta-design", "workspace_id": "beta", "client_id": "client_beta"})
    beta_batch = {
        "batch_id": "batch-beta-0001",
        "run_at": "2026-12-13T09:05:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {"pack": "design@0.1.0", "city": "SAMPLE-CITY-B", "time_window_days": 30},
        "observations": [
            {
                "observation_id": "beta-obs-post",
                "driver_id": "sim-beta",
                "collected_at": "2026-12-13T09:06:00+08:00",
                "fetch": {
                    "platform": "xiaohongshu",
                    "object_type": "post",
                    "stable_source_id": "SRC-BETA-POST-1",
                    "parent_stable_source_id": None,
                    "canonical_url": "https://example.invalid/xhs/post/SRC-BETA-POST-1",
                    "author_handle": "beta_brand_owner",
                    "author_display": "BETA BRAND OWNER",
                    "published_at": "2026-12-11T10:00:00+08:00",
                    "structured_city": "SAMPLE-CITY-B",
                    "text": "Beta client wants a packaging refresh for its own store brand in SAMPLE-CITY-B.",
                    "extended": {},
                },
            },
            {
                "observation_id": "beta-obs-comment",
                "driver_id": "sim-beta",
                "collected_at": "2026-12-13T09:06:30+08:00",
                "fetch": {
                    "platform": "xiaohongshu",
                    "object_type": "comment",
                    "stable_source_id": "SRC-BETA-CMT-1",
                    "parent_stable_source_id": "SRC-BETA-POST-2",
                    "canonical_url": "https://example.invalid/xhs/comment/SRC-BETA-CMT-1",
                    "author_handle": "beta_buyer",
                    "author_display": "BETA BUYER",
                    "published_at": "2026-12-11T11:00:00+08:00",
                    "structured_city": "SAMPLE-CITY-B",
                    "text": "We also need a packaging designer for our own tea shop, in SAMPLE-CITY-B.",
                    "extended": {},
                },
            },
        ],
    }
    beta = open_store(base / "beta-root", "client_beta")
    beta.bind_task(beta_task["task_id"], beta_task["workspace_id"])
    beta_result = ingest_batch(
        beta, beta_task, batch_meta(beta_batch), build_drivers(beta_batch), adapters
    )
    connection = sqlite3.connect(str(beta.path))
    try:
        connection.execute(
            "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at) "
            "SELECT lead_id, content_id, ?, ?, ? FROM leads WHERE code = ?",
            ("rejected", "prepared by test SQL", "2026-12-13T09:12:00+08:00", beta_result["codes"]["beta-obs-post"]),
        )
        connection.commit()
    finally:
        connection.close()
    beta.close()

    proof_dir = os.environ.get("OSS_PROOF_DIR")
    alpha_db = alpha.path
    beta_db = beta.path
    if proof_dir:
        target = Path(proof_dir)
        target.mkdir(parents=True, exist_ok=True)
        alpha_db = target / "client_alpha.db"
        beta_db = target / "client_beta.db"
        shutil.copyfile(alpha.path, alpha_db)
        shutil.copyfile(beta.path, beta_db)

    def readback(path: Path) -> dict:
        database = read_only(path)
        try:
            table_counts = {
                table: database.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
                for table in ("batches", "observations", "sources", "contents", "leads", "decisions")
            }
            per_batch = [
                list(row)
                for row in database.execute(
                    "SELECT batch_id, COUNT(*) FROM observations GROUP BY batch_id ORDER BY batch_id"
                )
            ]
            leads = [
                list(row)
                for row in database.execute(
                    "SELECT l.code, s.platform, s.object_type, s.stable_source_id, c.revision "
                    "FROM leads l JOIN sources s USING(source_id) JOIN contents c USING(content_id) "
                    "ORDER BY l.lead_id"
                )
            ]
            decisions = [
                list(row)
                for row in database.execute(
                    "SELECT l.code, c.revision, d.decision FROM decisions d "
                    "JOIN leads l USING(lead_id) JOIN contents c USING(content_id) ORDER BY d.lead_id"
                )
            ]
            owner = database.execute(
                "SELECT value FROM schema_meta WHERE key = 'owner_client'"
            ).fetchone()[0]
        finally:
            database.close()
        return {
            "path": path.name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "size": path.stat().st_size,
            "owner_client": owner,
            "counts": table_counts,
            "observations_per_batch": per_batch,
            "leads": leads,
            "decisions": decisions,
        }

    alpha_stats = readback(alpha_db)
    beta_stats = readback(beta_db)
    record_b2(
        "delivered",
        {
            "alpha": alpha_stats,
            "beta": beta_stats,
            "first_batch": {
                "observations": first["observations"],
                "objects": first["objects_seen"],
                "new_codes": first["new_codes"],
            },
            "second_batch": {
                "observations": second["observations"],
                "objects": second["objects_seen"],
                "new_codes": second["new_codes"],
                "reused_codes": second["reused_codes"],
            },
            "alpha_batches": [first["batch_id"], second["batch_id"]],
        },
    )
    return {
        "base": base,
        "alpha_root": base / "alpha-root",
        "beta_root": base / "beta-root",
        "alpha_db": alpha_db,
        "beta_db": beta_db,
        "alpha_work_db": alpha.path,
        "beta_work_db": beta.path,
        "task": task_document,
        "batches": batches,
        "first": first,
        "second": second,
        "beta_result": beta_result,
        "alpha_stats": alpha_stats,
        "beta_stats": beta_stats,
    }
