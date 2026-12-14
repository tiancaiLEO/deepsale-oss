"""Per-client SQLite storage: sources, revisions, observations, batches and leads.

Everything is written through one transaction per batch, so a replay either
returns the stored result or changes nothing. Numbers are issued by this
workspace's counter, inside that transaction, and are never rewritten. The
database records which client owns it, and opening a database that belongs to
another client is refused before anything is written.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime

from . import codes
from .errors import (
    BatchReplayConflict,
    BatchWriteFailed,
    DriverRefused,
    PaidSourceRefused,
    StorageUnsafe,
    StoreError,
    UnknownTask,
    UnsupportedPlatform,
    UntrustedField,
    WorkspaceMismatch,
)
from .models import LeadSignal, content_hash, validate_identifier
from .workspace import WorkspaceContext, WorkspaceError, require_private_entry

SCHEMA_VERSION = "2"

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_binding(
    workspace_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    client TEXT NOT NULL,
    bound_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id, task_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS task_binding_single_workspace ON task_binding(task_id);
CREATE TABLE IF NOT EXISTS tasks(
    task_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    client TEXT NOT NULL,
    goal TEXT
);
CREATE TABLE IF NOT EXISTS batches(
    batch_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    client TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    trigger TEXT,
    run_at TEXT,
    snapshot_json TEXT NOT NULL,
    manifest TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources(
    source_id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    object_type TEXT NOT NULL,
    stable_source_id TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    parent_stable_source_id TEXT,
    author_id TEXT NOT NULL,
    author_display TEXT NOT NULL,
    first_observed_at TEXT NOT NULL,
    UNIQUE(platform, object_type, stable_source_id)
);
CREATE TABLE IF NOT EXISTS contents(
    content_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(source_id),
    revision INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    text TEXT NOT NULL,
    city TEXT,
    published_at TEXT,
    observed_at TEXT NOT NULL,
    extended_json TEXT NOT NULL,
    UNIQUE(source_id, revision)
);
CREATE TABLE IF NOT EXISTS observations(
    batch_id TEXT NOT NULL REFERENCES batches(batch_id),
    observation_id TEXT NOT NULL,
    source_id INTEGER NOT NULL REFERENCES sources(source_id),
    content_id INTEGER NOT NULL REFERENCES contents(content_id),
    driver_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY(batch_id, observation_id)
);
CREATE INDEX IF NOT EXISTS observations_source ON observations(source_id);
CREATE TABLE IF NOT EXISTS leads(
    lead_id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    client TEXT NOT NULL,
    task_id TEXT NOT NULL,
    source_id INTEGER NOT NULL REFERENCES sources(source_id),
    content_id INTEGER NOT NULL REFERENCES contents(content_id),
    first_batch_id TEXT NOT NULL REFERENCES batches(batch_id),
    created_at TEXT NOT NULL,
    UNIQUE(task_id, source_id)
);
CREATE TABLE IF NOT EXISTS decisions(
    lead_id INTEGER NOT NULL REFERENCES leads(lead_id),
    content_id INTEGER NOT NULL REFERENCES contents(content_id),
    decision TEXT NOT NULL,
    note TEXT,
    decided_at TEXT NOT NULL,
    PRIMARY KEY(lead_id, content_id)
);
CREATE TABLE IF NOT EXISTS code_counter(id INTEGER PRIMARY KEY CHECK (id = 1), next_value INTEGER NOT NULL);
INSERT OR IGNORE INTO code_counter(id, next_value) VALUES (1, 1);
"""

_STATEMENTS = [statement.strip() for statement in SCHEMA.split(";") if statement.strip()]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _identifier(document, name: str, error) -> str:
    if not isinstance(document, dict):
        raise error("not_an_object")
    try:
        return validate_identifier(document.get(name), name)
    except ValueError as failure:
        raise error(str(failure)) from None


def _signal_document(signal) -> dict:
    return {
        "observation_id": signal.observation_id,
        "driver_id": signal.driver_id,
        "platform": signal.locator.platform,
        "object_type": signal.locator.object_type,
        "stable_source_id": signal.locator.stable_source_id,
        "parent_stable_source_id": signal.parent_stable_source_id,
        "canonical_url": signal.canonical_url,
        "author_id": signal.author_id,
        "author_display": signal.author_display,
        "published_at": signal.published_at,
        "observed_at": signal.observed_at,
        "city": signal.city,
        "text": signal.text,
        "extended": signal.extended,
        "content_hash": content_hash(signal.text, signal.city, signal.extended),
    }


def batch_manifest(task: dict, batch: dict, signals: list) -> str:
    """Fingerprint the effective task snapshot, batch and every normalised signal."""
    document = {
        "task": task,
        "batch": batch,
        "items": [_signal_document(signal) for signal in signals],
    }
    payload = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class Store:
    """One client's ledger; opening it revalidates the trusted workspace first."""

    def __init__(self, context: WorkspaceContext, connection: sqlite3.Connection) -> None:
        self.context = context
        self.path = context.db_path
        self._connection = connection

    @classmethod
    def open(cls, context: WorkspaceContext) -> "Store":
        try:
            canonical = WorkspaceContext.open(
                context.root,
                mode=context.mode,
                clients=context.clients,
                client=context.client,
                create=False,
            )
        except WorkspaceError as error:
            raise StorageUnsafe("context_not_openable: %s" % type(error).__name__) from None
        if canonical != context:
            raise StorageUnsafe("context_mismatch")
        require_private_entry(canonical.db_path)
        connection = sqlite3.connect(str(canonical.db_path), timeout=15.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout = 8000")
            if cls._has_table(connection, "schema_meta"):
                cls._verify_owner(connection, canonical.client)
                cls._pragmas(connection)
                return cls(canonical, connection)
            connection.execute("BEGIN IMMEDIATE")
            try:
                if cls._has_table(connection, "schema_meta"):
                    # Another opener initialized this database while we waited for the lock.
                    cls._verify_owner(connection, canonical.client)
                    connection.execute("COMMIT")
                    cls._pragmas(connection)
                    return cls(canonical, connection)
                if cls._has_user_tables(connection):
                    raise StorageUnsafe("foreign_database")
                cls._create(connection, canonical)
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("PRAGMA journal_mode = WAL")
            cls._pragmas(connection)
            return cls(canonical, connection)
        except sqlite3.OperationalError as error:
            connection.close()
            raise StorageUnsafe("storage_not_openable: %s" % type(error).__name__) from None
        except (StorageUnsafe, WorkspaceMismatch):
            connection.close()
            raise
        except sqlite3.DatabaseError as error:
            connection.close()
            raise StorageUnsafe("not_a_database: %s" % type(error).__name__) from None

    @staticmethod
    def _has_table(connection: sqlite3.Connection, name: str) -> bool:
        return (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
            ).fetchone()
            is not None
        )

    @staticmethod
    def _has_user_tables(connection: sqlite3.Connection) -> bool:
        return (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' LIMIT 1"
            ).fetchone()
            is not None
        )

    @staticmethod
    def _verify_owner(connection: sqlite3.Connection, client: str) -> None:
        owner = connection.execute(
            "SELECT value FROM schema_meta WHERE key = 'owner_client'"
        ).fetchone()
        if owner is None:
            raise StorageUnsafe("owner_missing")
        if owner[0] != client:
            raise WorkspaceMismatch("database_belongs_to_another_client")
        version = connection.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        if version is None or version[0] != SCHEMA_VERSION:
            raise StorageUnsafe("schema_version_mismatch")

    @staticmethod
    def _pragmas(connection: sqlite3.Connection) -> None:
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("PRAGMA foreign_keys = ON")

    @staticmethod
    def _create(connection: sqlite3.Connection, context: WorkspaceContext) -> None:
        for statement in _STATEMENTS:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('owner_client', ?)", (context.client,)
        )
        connection.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,)
        )

    def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            connection.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    @contextmanager
    def _transaction(self):
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    def bind_task(self, task_id: str, workspace_id: str) -> None:
        if not isinstance(task_id, str) or not task_id.strip():
            raise UnknownTask("task_id_missing")
        if not isinstance(workspace_id, str) or not workspace_id.strip():
            raise WorkspaceMismatch("workspace_id_missing")
        self._retry(self._bind_once, task_id, workspace_id)

    def _bind_once(self, task_id: str, workspace_id: str) -> None:
        row = self._connection.execute(
            "SELECT client FROM task_binding WHERE workspace_id = ? AND task_id = ?",
            (workspace_id, task_id),
        ).fetchone()
        if row is not None:
            if row["client"] != self.context.client:
                raise WorkspaceMismatch("binding_belongs_to_another_client")
            return
        other = self._connection.execute(
            "SELECT workspace_id, client FROM task_binding WHERE task_id = ?", (task_id,)
        ).fetchone()
        if other is not None:
            raise WorkspaceMismatch("task_bound_to_another_workspace")
        try:
            with self._transaction() as connection:
                connection.execute(
                    "INSERT INTO task_binding(workspace_id, task_id, client, bound_at) VALUES (?, ?, ?, ?)",
                    (workspace_id, task_id, self.context.client, _now()),
                )
                existing = connection.execute(
                    "SELECT workspace_id, client FROM tasks WHERE task_id = ?", (task_id,)
                ).fetchone()
                if existing is not None:
                    if (existing["workspace_id"], existing["client"]) != (workspace_id, self.context.client):
                        raise WorkspaceMismatch("task_bound_to_another_workspace")
                else:
                    connection.execute(
                        "INSERT INTO tasks(task_id, workspace_id, client, goal) VALUES (?, ?, ?, ?)",
                        (task_id, workspace_id, self.context.client, None),
                    )
        except sqlite3.IntegrityError:
            row = self._connection.execute(
                "SELECT client FROM task_binding WHERE workspace_id = ? AND task_id = ?",
                (workspace_id, task_id),
            ).fetchone()
            if row is not None and row["client"] == self.context.client:
                return
            raise WorkspaceMismatch("binding_conflict") from None

    def binding(self, workspace_id: str, task_id: str) -> dict | None:
        row = self._connection.execute(
            "SELECT task_id, client FROM task_binding WHERE workspace_id = ? AND task_id = ?",
            (workspace_id, task_id),
        ).fetchone()
        return dict(row) if row is not None else None

    def _retry(self, function, *args):
        for attempt in range(60):
            try:
                return function(*args)
            except sqlite3.OperationalError as error:
                text = str(error).lower()
                if "locked" not in text and "busy" not in text:
                    raise BatchWriteFailed("database_error: %s" % type(error).__name__) from None
                time.sleep(min(0.5, 0.02 * (attempt + 1)))
        raise BatchWriteFailed("database_busy")

    def write_batch(self, *, task: dict, batch: dict, signals: list) -> dict:
        """The final persistence interface; it verifies authority and fingerprints itself."""
        signals = list(signals)
        for signal in signals:
            if not isinstance(signal, LeadSignal):
                raise UntrustedField("signal_type_invalid")
        snapshot = {"task": task, "batch": batch}
        manifest = batch_manifest(task, batch, signals)
        return self._retry(
            self._write_once,
            task,
            batch,
            json.dumps(snapshot, sort_keys=True, ensure_ascii=False),
            signals,
            manifest,
        )

    def _verify_authority(self, connection, task: dict, batch: dict, signals: list) -> tuple[str, str]:
        """Re-check owner, task, client, workspace binding and signals inside the transaction."""
        owner = connection.execute(
            "SELECT value FROM schema_meta WHERE key = 'owner_client'"
        ).fetchone()
        if owner is None:
            raise StorageUnsafe("owner_missing")
        if owner[0] != self.context.client:
            raise WorkspaceMismatch("database_belongs_to_another_client")
        task_id = _identifier(task, "task_id", UnknownTask)
        workspace_id = _identifier(task, "workspace_id", WorkspaceMismatch)
        batch_id = _identifier(batch, "batch_id", UntrustedField)
        declared = task.get("client_id")
        if not isinstance(declared, str) or not declared.strip():
            raise WorkspaceMismatch("declared_client_missing")
        if declared != self.context.client:
            raise WorkspaceMismatch("declared_client_does_not_match_workspace")
        binding = connection.execute(
            "SELECT client FROM task_binding WHERE workspace_id = ? AND task_id = ?",
            (workspace_id, task_id),
        ).fetchone()
        if binding is None:
            raise UnknownTask("workspace_or_task_not_bound")
        if binding["client"] != self.context.client:
            raise WorkspaceMismatch("binding_belongs_to_another_client")
        for signal in signals:
            if not isinstance(signal, LeadSignal):
                raise UntrustedField("signal_type_invalid")
        return task_id, batch_id

    def _write_once(self, task: dict, batch: dict, snapshot_json: str, signals: list, manifest: str) -> dict:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            task_id, batch_id = self._verify_authority(connection, task, batch, signals)
            existing = connection.execute(
                "SELECT task_id, manifest FROM batches WHERE batch_id = ?", (batch_id,)
            ).fetchone()
            if existing is not None:
                if existing["task_id"] != task_id or existing["manifest"] != manifest:
                    raise BatchReplayConflict("batch_id_reused_with_different_input")
                result = self._batch_result(batch_id, task_id, replayed=True)
                connection.execute("COMMIT")
                return result
            connection.execute(
                "INSERT INTO batches(batch_id, task_id, client, workspace_id, trigger, run_at, snapshot_json, manifest, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    batch_id,
                    task_id,
                    self.context.client,
                    str(task.get("workspace_id")),
                    batch.get("trigger"),
                    batch.get("run_at"),
                    snapshot_json,
                    manifest,
                    _now(),
                ),
            )
            produced = self._apply(connection, task_id, batch_id, signals)
            connection.execute("COMMIT")
            return produced
        except (BatchReplayConflict, WorkspaceMismatch, UnknownTask):
            connection.execute("ROLLBACK")
            raise
        except sqlite3.Error as error:
            connection.execute("ROLLBACK")
            raise BatchWriteFailed("write_failed: %s" % type(error).__name__) from None
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    def _apply(self, connection, task_id: str, batch_id: str, signals: list) -> dict:
        codes_by_observation: dict[str, str] = {}
        object_codes: dict[str, str] = {}
        new_codes: list[str] = []
        reused_codes: list[str] = []
        for signal in signals:
            source_id = self._source(connection, signal)
            content_id = self._content(connection, source_id, signal)
            evidence = json.dumps(
                {
                    "platform": signal.locator.platform,
                    "object_type": signal.locator.object_type,
                    "stable_source_id": signal.locator.stable_source_id,
                    "parent_stable_source_id": signal.parent_stable_source_id,
                    "canonical_url": signal.canonical_url,
                    "author_id": signal.author_id,
                    "author_display": signal.author_display,
                    "published_at": signal.published_at,
                    "observed_at": signal.observed_at,
                    "city": signal.city,
                    "text": signal.text,
                    "extended": signal.extended,
                    "driver_id": signal.driver_id,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            connection.execute(
                "INSERT INTO observations(batch_id, observation_id, source_id, content_id, driver_id, observed_at, evidence_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (batch_id, signal.observation_id, source_id, content_id, signal.driver_id, signal.observed_at, evidence),
            )
            lead = connection.execute(
                "SELECT lead_id, code, content_id FROM leads WHERE task_id = ? AND source_id = ?",
                (task_id, source_id),
            ).fetchone()
            if lead is None:
                code = codes.issue(connection)
                connection.execute(
                    "INSERT INTO leads(code, client, task_id, source_id, content_id, first_batch_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (code, self.context.client, task_id, source_id, content_id, batch_id, _now()),
                )
                new_codes.append(code)
            else:
                code = lead["code"]
                if lead["content_id"] != content_id:
                    connection.execute(
                        "UPDATE leads SET content_id = ? WHERE lead_id = ?", (content_id, lead["lead_id"])
                    )
                if code not in reused_codes:
                    reused_codes.append(code)
            codes_by_observation[signal.observation_id] = code
            object_codes[signal.object_key] = code
        return {
            "batch_id": batch_id,
            "task_id": task_id,
            "client": self.context.client,
            "replayed": False,
            "observations": len(signals),
            "objects_seen": len(object_codes),
            "new_objects": len(new_codes),
            "new_codes": new_codes,
            "reused_codes": reused_codes,
            "codes": codes_by_observation,
            "objects": object_codes,
        }

    def _source(self, connection, signal) -> int:
        locator = signal.locator
        row = connection.execute(
            "SELECT source_id FROM sources WHERE platform = ? AND object_type = ? AND stable_source_id = ?",
            (locator.platform, locator.object_type, locator.stable_source_id),
        ).fetchone()
        if row is not None:
            return int(row["source_id"])
        cursor = connection.execute(
            "INSERT INTO sources(platform, object_type, stable_source_id, canonical_url, parent_stable_source_id, "
            "author_id, author_display, first_observed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                locator.platform,
                locator.object_type,
                locator.stable_source_id,
                signal.canonical_url,
                signal.parent_stable_source_id,
                signal.author_id,
                signal.author_display,
                signal.observed_at,
            ),
        )
        return int(cursor.lastrowid)

    def _content(self, connection, source_id: int, signal) -> int:
        digest = content_hash(signal.text, signal.city, signal.extended)
        latest = connection.execute(
            "SELECT content_id, content_hash, revision FROM contents WHERE source_id = ? ORDER BY revision DESC LIMIT 1",
            (source_id,),
        ).fetchone()
        if latest is not None and latest["content_hash"] == digest:
            return int(latest["content_id"])
        revision = 1 if latest is None else int(latest["revision"]) + 1
        cursor = connection.execute(
            "INSERT INTO contents(source_id, revision, content_hash, text, city, published_at, observed_at, extended_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source_id,
                revision,
                digest,
                signal.text,
                signal.city,
                signal.published_at,
                signal.observed_at,
                json.dumps(signal.extended, ensure_ascii=False, sort_keys=True),
            ),
        )
        return int(cursor.lastrowid)

    def _batch_result(self, batch_id: str, task_id: str, *, replayed: bool) -> dict:
        rows = self._connection.execute(
            "SELECT o.observation_id AS observation_id, l.code AS code, "
            "s.platform || '|' || s.object_type || '|' || s.stable_source_id AS object_key "
            "FROM observations o JOIN sources s USING(source_id) "
            "JOIN leads l ON l.source_id = s.source_id AND l.task_id = ? "
            "WHERE o.batch_id = ? ORDER BY o.rowid",
            (task_id, batch_id),
        ).fetchall()
        codes = {row["observation_id"]: row["code"] for row in rows}
        objects = {row["object_key"]: row["code"] for row in rows}
        return {
            "batch_id": batch_id,
            "task_id": task_id,
            "client": self.context.client,
            "replayed": replayed,
            "observations": len(rows),
            "objects_seen": len(objects),
            "new_objects": 0,
            "new_codes": [],
            "reused_codes": sorted(set(codes.values())),
            "codes": codes,
            "objects": objects,
        }

    def trace(self, code: str) -> dict:
        row = self._connection.execute(
            "SELECT l.lead_id, l.code, l.task_id, l.client, l.first_batch_id, l.content_id, "
            "s.source_id, s.platform, s.object_type, s.stable_source_id, s.canonical_url, "
            "s.parent_stable_source_id, s.author_id, s.author_display, s.first_observed_at, "
            "c.revision, c.content_hash, c.text, c.city, c.published_at, c.observed_at, c.extended_json "
            "FROM leads l JOIN sources s USING(source_id) JOIN contents c ON c.content_id = l.content_id "
            "WHERE l.code = ?",
            (code,),
        ).fetchone()
        if row is None:
            raise StoreError("unknown_code")
        observations = self._connection.execute(
            "SELECT o.batch_id, o.observation_id, o.driver_id, o.observed_at, o.evidence_json "
            "FROM observations o JOIN batches b ON b.batch_id = o.batch_id "
            "WHERE o.source_id = ? AND b.task_id = ? ORDER BY o.rowid",
            (row["source_id"], row["task_id"]),
        ).fetchall()
        batches: list[str] = []
        for observation in observations:
            if observation["batch_id"] not in batches:
                batches.append(observation["batch_id"])
        decision = self._connection.execute(
            "SELECT decision FROM decisions WHERE lead_id = ? AND content_id = ?",
            (row["lead_id"], row["content_id"]),
        ).fetchone()
        revisions = self._connection.execute(
            "SELECT COUNT(*) FROM contents WHERE source_id = ?", (row["source_id"],)
        ).fetchone()[0]
        workspace = self._connection.execute(
            "SELECT workspace_id FROM tasks WHERE task_id = ?", (row["task_id"],)
        ).fetchone()
        trace = {
            "code": row["code"],
            "client": row["client"],
            "task_id": row["task_id"],
            "object_key": "%s|%s|%s" % (row["platform"], row["object_type"], row["stable_source_id"]),
            "source": {
                "platform": row["platform"],
                "object_type": row["object_type"],
                "stable_source_id": row["stable_source_id"],
                "canonical_url": row["canonical_url"],
                "parent_stable_source_id": row["parent_stable_source_id"],
                "author_id": row["author_id"],
                "author_display": row["author_display"],
                "first_observed_at": row["first_observed_at"],
            },
            "content": {
                "revision": row["revision"],
                "content_hash": row["content_hash"],
                "text": row["text"],
                "city": row["city"],
                "published_at": row["published_at"],
                "observed_at": row["observed_at"],
                "extended": json.loads(row["extended_json"]),
                "revisions_stored": revisions,
            },
            "first_batch_id": row["first_batch_id"],
            "batches": batches,
            "observations": [observation["observation_id"] for observation in observations],
            "observation_evidence": [
                {
                    "batch_id": observation["batch_id"],
                    "observation_id": observation["observation_id"],
                    "driver_id": observation["driver_id"],
                    "observed_at": observation["observed_at"],
                    "evidence": json.loads(observation["evidence_json"]),
                }
                for observation in observations
            ],
            "decision": decision["decision"] if decision is not None else None,
            "evidence_url": row["canonical_url"],
        }
        trace["workspace_id"] = workspace["workspace_id"] if workspace is not None else None
        return trace
