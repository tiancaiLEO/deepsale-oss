"""B2 test support: synthetic sample wiring, concurrent delivery proof, recording.

Kept out of ``conftest.py`` so the B1 fixtures stay untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INBOX_PATH = REPO_ROOT / "tests" / "fixtures" / "inbox.json"
CLIENTS = ("client_alpha", "client_beta")
ALPHA_SECRET = "alpha-fictional-sheet-key"
BETA_SECRET = "beta-fictional-sheet-key"
BARRIER_TIMEOUT = 15.0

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


class Handshake:
    """One arrival per thread; both threads must arrive before either continues."""

    def __init__(self, parties: int = 2, timeout: float = BARRIER_TIMEOUT) -> None:
        self.parties = parties
        self.timeout = timeout
        self._local = threading.local()
        self._lock = threading.Lock()
        self._arrived = 0
        self._released = threading.Event()

    def wait(self) -> None:
        if getattr(self._local, "done", False):
            return
        with self._lock:
            self._arrived += 1
            if self._arrived >= self.parties:
                self._released.set()
        if not self._released.wait(self.timeout):
            raise TimeoutError("handshake timed out after %.1fs" % self.timeout)
        self._local.done = True


class BarrierDriver:
    """Static driver that meets its sibling inside ``fetch``, during the ingest."""

    read_only = True
    paid = False
    synthetic = True

    def __init__(self, driver_id: str, platform: str, records: list, handshake: Handshake) -> None:
        self.driver_id = driver_id
        self.platform = platform
        self._records = list(records)
        self._handshake = handshake

    def fetch(self):
        from deepsale.drivers.base import SourceItem

        self._handshake.wait()
        for record in self._records:
            yield SourceItem.from_record(self.driver_id, record)


def build_drivers(batch: dict, handshake: Handshake | None = None) -> list:
    from deepsale.drivers.base import StaticDriver

    grouped: dict[str, list] = {}
    platforms: dict[str, str] = {}
    for observation in batch["observations"]:
        driver_id = observation["driver_id"]
        grouped.setdefault(driver_id, []).append(observation)
        platforms[driver_id] = observation["fetch"]["platform"]
    if handshake is None:
        return [
            StaticDriver(driver_id, platforms[driver_id], records)
            for driver_id, records in grouped.items()
        ]
    return [
        BarrierDriver(driver_id, platforms[driver_id], records, handshake)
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


def open_store(root: Path, client: str = "client_alpha", clients=CLIENTS):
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


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_client_configuration(context, secret: str) -> None:
    (context.base_dir / "secrets.env").write_text("SHEET_KEY=%s\n" % secret, encoding="utf-8")
    for area in ("packs", "schedules", "callbacks", "sinks"):
        (context.base_dir / area / "marker.json").write_text(
            json.dumps({"client": context.client, "area": area}), encoding="utf-8"
        )


def _decision_row(path: Path, code: str):
    database = read_only(path)
    try:
        row = database.execute(
            "SELECT l.code, c.revision, d.decision FROM decisions d "
            "JOIN leads l USING(lead_id) JOIN contents c USING(content_id) WHERE l.code = ?",
            (code,),
        ).fetchone()
        return list(row) if row is not None else None
    finally:
        database.close()


def _add_decision(path: Path, code: str, decision: str, when: str) -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at) "
                "SELECT lead_id, content_id, ?, ?, ? FROM leads WHERE code = ?",
                (decision, "prepared by test SQL", when, code),
            )
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
    finally:
        connection.close()


def build_delivered(tmp_path_factory):
    """Two clients under one dedicated root, concurrent first batches, reopen ordering."""
    import shutil

    from deepsale.ingest import ingest_batch
    from deepsale.store import Store
    from deepsale.workspace import AGENCY, WorkspaceContext

    base = tmp_path_factory.mktemp("b2-delivered")
    root = base / "instance"
    data = inbox()
    task_document = data["task"]
    batches = data["batches"]
    adapters = build_adapters()

    alpha_context = WorkspaceContext.open(root, mode=AGENCY, clients=CLIENTS, client="client_alpha")
    beta_context = WorkspaceContext.open(root, mode=AGENCY, clients=CLIENTS, client="client_beta")
    _write_client_configuration(alpha_context, ALPHA_SECRET)
    _write_client_configuration(beta_context, BETA_SECRET)
    alpha_secret = alpha_context.read_credential("SHEET_KEY")
    beta_secret = beta_context.read_credential("SHEET_KEY")
    assert alpha_secret == ALPHA_SECRET and beta_secret == BETA_SECRET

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

    setup = Store.open(alpha_context)
    setup.bind_task(task_document["task_id"], task_document["workspace_id"])
    setup.close()
    setup = Store.open(beta_context)
    setup.bind_task(beta_task["task_id"], beta_task["workspace_id"])
    setup.close()

    barrier = Handshake(2, BARRIER_TIMEOUT)
    results: dict[str, dict] = {}
    timing: dict[str, dict] = {}
    errors: list[str] = []

    def worker(name: str, context, task_doc: dict, batch: dict) -> None:
        try:
            shop = Store.open(context)
            try:
                drivers = build_drivers(batch, barrier)
                wall_started = time.time()
                started = time.perf_counter()
                results[name] = ingest_batch(shop, task_doc, batch_meta(batch), drivers, adapters)
                finished = time.perf_counter()
                wall_finished = time.time()
                timing[name] = {
                    "started": started,
                    "finished": finished,
                    "wall_started": wall_started,
                    "wall_finished": wall_finished,
                    "thread": threading.get_ident(),
                }
            finally:
                shop.close()
        except BaseException as error:  # noqa: BLE001 - recorded for the receipt
            errors.append("%s: %r" % (name, error))

    threads = [
        threading.Thread(target=worker, args=("alpha", alpha_context, task_document, batches[0])),
        threading.Thread(target=worker, args=("beta", beta_context, beta_task, beta_batch)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads), "concurrent ingest did not finish"
    assert errors == [], errors

    alpha_window = timing["alpha"]
    beta_window = timing["beta"]
    overlap_seconds = round(
        min(alpha_window["finished"], beta_window["finished"])
        - max(alpha_window["started"], beta_window["started"]),
        6,
    )
    distinct_threads = alpha_window["thread"] != beta_window["thread"]
    assert overlap_seconds > 0 and distinct_threads, (overlap_seconds, distinct_threads, timing)
    first = results["alpha"]
    beta_result = results["beta"]

    _add_decision(alpha_context.db_path, first["codes"]["obs-post-driver-a"], "approved", "2026-12-13T09:10:00+08:00")
    _add_decision(beta_context.db_path, beta_result["codes"]["beta-obs-post"], "rejected", "2026-12-13T09:12:00+08:00")
    beta_hash_before_second = _sha(beta_context.db_path)

    alpha = Store.open(alpha_context)
    try:
        decision_before = _decision_row(alpha_context.db_path, first["codes"]["obs-post-driver-a"])
        assert decision_before is not None and decision_before[2] == "approved"
        second = ingest_batch(
            alpha, task_document, batch_meta(batches[1]), build_drivers(batches[1]), adapters
        )
        replay = ingest_batch(
            alpha, task_document, batch_meta(batches[1]), build_drivers(batches[1]), adapters
        )
        decision_after = _decision_row(alpha_context.db_path, first["codes"]["obs-post-driver-a"])
    finally:
        alpha.close()
    assert replay["replayed"] is True
    beta_hash_after_second = _sha(beta_context.db_path)
    assert beta_hash_before_second == beta_hash_after_second

    proof_dir = os.environ.get("OSS_PROOF_DIR")
    alpha_db = alpha_context.db_path
    beta_db = beta_context.db_path
    if proof_dir:
        target = Path(proof_dir)
        target.mkdir(parents=True, exist_ok=True)
        alpha_db = target / "client_alpha.db"
        beta_db = target / "client_beta.db"
        shutil.copyfile(alpha_context.db_path, alpha_db)
        shutil.copyfile(beta_context.db_path, beta_db)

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
        # A relative path keeps the two clients distinct when no proof directory
        # is requested (both databases are named ``deepsale.db`` on disk).
        display = path.name if proof_dir else path.relative_to(root).as_posix()
        return {
            "path": display,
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

    def detail(path: Path) -> dict:
        database = read_only(path)
        database.row_factory = sqlite3.Row
        try:
            row = database.execute(
                "SELECT l.code, c.revision, c.text, c.content_hash, s.canonical_url, "
                "s.parent_stable_source_id, c.extended_json, d.decision "
                "FROM leads l JOIN contents c ON c.content_id = l.content_id "
                "JOIN sources s USING(source_id) "
                "LEFT JOIN decisions d ON d.lead_id = l.lead_id AND d.content_id = l.content_id "
                "WHERE l.code = 'DS-000001'"
            ).fetchone()
            batches = [
                item[0]
                for item in database.execute(
                    "SELECT DISTINCT o.batch_id FROM observations o "
                    "JOIN leads l ON l.source_id = o.source_id "
                    "JOIN batches b ON b.batch_id = o.batch_id AND b.task_id = l.task_id "
                    "WHERE l.code = 'DS-000001' ORDER BY o.rowid"
                )
            ]
            comments = [
                list(item)
                for item in database.execute(
                    "SELECT s.stable_source_id, s.parent_stable_source_id, l.code FROM sources s "
                    "JOIN leads l ON l.source_id = s.source_id WHERE s.object_type = 'comment' "
                    "ORDER BY s.source_id"
                )
            ]
            jobs = [
                list(item)
                for item in database.execute(
                    "SELECT s.stable_source_id, c.extended_json FROM contents c "
                    "JOIN sources s USING(source_id) WHERE s.object_type = 'job' ORDER BY s.source_id"
                )
            ]
            integrity = database.execute("PRAGMA integrity_check").fetchone()[0]
            foreign = [list(item) for item in database.execute("PRAGMA foreign_key_check")]
        finally:
            database.close()
        return {
            "code": row["code"],
            "revision": row["revision"],
            "text": row["text"],
            "content_hash": row["content_hash"],
            "canonical_url": row["canonical_url"],
            "parent_stable_source_id": row["parent_stable_source_id"],
            "extended": json.loads(row["extended_json"]),
            "decision": row["decision"],
            "batches": batches,
            "comments": comments,
            "jobs": jobs,
            "integrity": integrity,
            "foreign_key_violations": foreign,
        }

    alpha_detail = detail(alpha_db)
    beta_detail = detail(beta_db)
    assert alpha_detail["integrity"] == "ok" and beta_detail["integrity"] == "ok"
    assert alpha_detail["foreign_key_violations"] == [] and beta_detail["foreign_key_violations"] == []
    record_b2("b2_ledger_detail", {"alpha": alpha_detail, "beta": beta_detail})

    timing_record = {
        "parties": 2,
        "timeout_seconds": BARRIER_TIMEOUT,
        "distinct_threads": distinct_threads,
        "overlap": overlap_seconds > 0,
        "overlap_seconds": overlap_seconds,
        "overlap_wall_seconds": round(
            min(alpha_window["wall_finished"], beta_window["wall_finished"])
            - max(alpha_window["wall_started"], beta_window["wall_started"]),
            3,
        ),
        "alpha_seconds": round(alpha_window["finished"] - alpha_window["started"], 4),
        "beta_seconds": round(beta_window["finished"] - beta_window["started"], 4),
        "windows": {
            "alpha": {key: round(value, 6) if isinstance(value, float) else value for key, value in alpha_window.items()},
            "beta": {key: round(value, 6) if isinstance(value, float) else value for key, value in beta_window.items()},
        },
    }

    def marker_summary(context) -> dict:
        return {
            "base": context.base_dir.relative_to(root).as_posix(),
            "database": context.db_path.name,
            "secret_matches": context.read_credential("SHEET_KEY") == (
                ALPHA_SECRET if context.client == "client_alpha" else BETA_SECRET
            ),
            "secret_sha256_12": hashlib.sha256(
                (context.read_credential("SHEET_KEY") or "").encode("utf-8")
            ).hexdigest()[:12],
            "markers": {
                area: hashlib.sha256(
                    (context.base_dir / area / "marker.json").read_bytes()
                ).hexdigest()[:12]
                for area in ("packs", "schedules", "callbacks", "sinks")
            },
        }

    config = {"alpha": marker_summary(alpha_context), "beta": marker_summary(beta_context)}
    assert config["alpha"]["secret_sha256_12"] != config["beta"]["secret_sha256_12"]
    assert config["alpha"]["markers"] != config["beta"]["markers"]

    record_b2(
        "delivered",
        {
            "root": "instance",
            "alpha": alpha_stats,
            "beta": beta_stats,
            "config": config,
            "timing": timing_record,
            "ledger": {"alpha": alpha_detail, "beta": beta_detail},
            "first_batch": {
                "alpha": {
                    "observations": first["observations"],
                    "objects": first["objects_seen"],
                    "codes": first["new_codes"],
                    "decision": "approved",
                    "revision": 1,
                },
                "beta": {
                    "observations": beta_result["observations"],
                    "objects": beta_result["objects_seen"],
                    "codes": beta_result["new_codes"],
                    "decision": "rejected",
                    "revision": 1,
                },
            },
            "second_batch": {
                "observations": second["observations"],
                "objects": second["objects_seen"],
                "new_codes": second["new_codes"],
                "reused_codes": second["reused_codes"],
                "replayed": replay["replayed"],
            },
            "reopen": {
                "decision_present_before_batch2": decision_before is not None,
                "decision_present_after_batch2": decision_after is not None,
                "decision": {"code": decision_before[0], "revision": decision_before[1], "decision": decision_before[2]},
                "beta_unchanged_by_alpha_batch2": beta_hash_before_second == beta_hash_after_second,
            },
        },
    )
    return {
        "base": base,
        "root": root,
        "alpha_root": root,
        "beta_root": root,
        "alpha_db": alpha_db,
        "beta_db": beta_db,
        "alpha_work_db": alpha_context.db_path,
        "beta_work_db": beta_context.db_path,
        "task": task_document,
        "batches": batches,
        "first": first,
        "second": second,
        "beta_result": beta_result,
        "alpha_stats": alpha_stats,
        "beta_stats": beta_stats,
        "timing": timing_record,
        "ledger": {"alpha": alpha_detail, "beta": beta_detail},
        "config": config,
        "reopen": {
            "decision_present_before_batch2": decision_before is not None,
            "decision_present_after_batch2": decision_after is not None,
            "decision": {"code": decision_before[0], "revision": decision_before[1], "decision": decision_before[2]},
            "beta_unchanged_by_alpha_batch2": beta_hash_before_second == beta_hash_after_second,
        },
    }
