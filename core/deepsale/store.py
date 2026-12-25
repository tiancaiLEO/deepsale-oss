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
    JudgmentProtected,
    PaidSourceRefused,
    StorageUnsafe,
    StoreError,
    UnknownTask,
    UnsupportedPlatform,
    UntrustedField,
    WorkspaceMismatch,
)
from .models import LeadSignal, SourceLocator, content_hash, resolve_lead_links, validate_identifier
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
    source_url TEXT NOT NULL DEFAULT '',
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
CREATE TABLE IF NOT EXISTS judgments(
    judgment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER NOT NULL REFERENCES leads(lead_id),
    content_id INTEGER NOT NULL REFERENCES contents(content_id),
    disposition TEXT NOT NULL,
    reject_code TEXT,
    reject_text TEXT,
    rules_fingerprint TEXT NOT NULL,
    judge_version TEXT NOT NULL,
    timeval_status TEXT,
    evidence_json TEXT NOT NULL,
    error_code TEXT,
    attempts INTEGER,
    failure_reason TEXT,
    retryable INTEGER,
    failure_count INTEGER NOT NULL DEFAULT 0,
    last_failure_at TEXT,
    next_retry_at TEXT,
    auto_rejudge_exhausted INTEGER NOT NULL DEFAULT 0,
    judged_at TEXT NOT NULL,
    UNIQUE(lead_id, content_id, rules_fingerprint, judge_version)
);
CREATE INDEX IF NOT EXISTS judgments_lead ON judgments(lead_id, content_id);
CREATE TABLE IF NOT EXISTS admission_cache(
    workspace TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    rules_fingerprint TEXT NOT NULL,
    judge_version TEXT NOT NULL,
    disposition TEXT NOT NULL,
    timeval_status TEXT NOT NULL,
    judged_at TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    reject_code TEXT,
    reject_text TEXT,
    PRIMARY KEY(workspace, content_hash, rules_fingerprint, judge_version)
);
CREATE TABLE IF NOT EXISTS deliveries(
    delivery_id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER NOT NULL REFERENCES leads(lead_id),
    content_id INTEGER NOT NULL REFERENCES contents(content_id),
    target TEXT NOT NULL,
    delivered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS delivery_withdrawals(
    withdrawal_id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    lead_id INTEGER NOT NULL,
    content_id INTEGER NOT NULL,
    lead_code TEXT NOT NULL,
    actor TEXT NOT NULL,
    reason TEXT,
    withdrawn_at TEXT NOT NULL,
    UNIQUE(lead_id, content_id)
);
CREATE TABLE IF NOT EXISTS review_messages(
    workspace_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    ordered_entries_json TEXT NOT NULL,
    authorization_target TEXT,
    authorization_scope TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id, message_id)
);
CREATE TABLE IF NOT EXISTS confirmations(
    confirmation_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    lead_id INTEGER NOT NULL,
    content_id INTEGER NOT NULL,
    content_revision TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    scope TEXT NOT NULL,
    target TEXT NOT NULL,
    status TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS authorizations(
    authorization_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    lead_id INTEGER NOT NULL,
    content_id INTEGER NOT NULL,
    content_revision TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    scope TEXT NOT NULL,
    target TEXT NOT NULL,
    actor TEXT NOT NULL,
    batch_id TEXT,
    message_id TEXT,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    revoked_by TEXT,
    revoke_reason TEXT
);
CREATE INDEX IF NOT EXISTS authorizations_bound ON authorizations(lead_id, content_id, target);
CREATE TABLE IF NOT EXISTS delivery_tasks(
    delivery_task_id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    lead_id INTEGER NOT NULL,
    content_id INTEGER NOT NULL,
    content_revision TEXT NOT NULL,
    authorization_id TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    scope TEXT NOT NULL,
    target TEXT NOT NULL,
    message_id TEXT,
    batch_id TEXT,
    status TEXT NOT NULL,
    sender_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    sent_at TEXT,
    UNIQUE(lead_id, content_id, target)
);
CREATE INDEX IF NOT EXISTS delivery_tasks_status ON delivery_tasks(status);
CREATE TABLE IF NOT EXISTS table_outbox(
    outbox_id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    lead_id INTEGER NOT NULL,
    content_id INTEGER NOT NULL,
    content_revision TEXT NOT NULL,
    authorization_id TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    target TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    sent_at TEXT,
    UNIQUE(lead_id, content_id, target)
);
CREATE INDEX IF NOT EXISTS table_outbox_status ON table_outbox(status);
CREATE TABLE IF NOT EXISTS feedback_events(
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    identity_key TEXT NOT NULL UNIQUE,
    workspace_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    delivery_ref TEXT NOT NULL,
    delivery_row_id INTEGER NOT NULL,
    original_message_id TEXT,
    batch_id TEXT,
    content_revision TEXT,
    reply TEXT NOT NULL,
    state TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback_callback_events(
    event_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    delivery_ref TEXT NOT NULL,
    processed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS card_copy_cache(
    cache_key TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    lead_id INTEGER NOT NULL,
    content_revision TEXT NOT NULL,
    pack_version TEXT NOT NULL,
    platform TEXT NOT NULL,
    model TEXT NOT NULL,
    cases_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS export_logs(
    export_id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    item_count INTEGER NOT NULL,
    item_keys_json TEXT NOT NULL,
    execution_card_delta INTEGER NOT NULL,
    exported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs(
    run_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    pack_name TEXT NOT NULL,
    pack_version TEXT NOT NULL,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    stage TEXT NOT NULL,
    marker TEXT,
    batch_id TEXT,
    task_json TEXT NOT NULL,
    batch_json TEXT NOT NULL,
    pack_json TEXT NOT NULL,
    replies_json TEXT NOT NULL,
    recovery_replies_json TEXT NOT NULL,
    counts_json TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    stop_requested INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS runs_workspace ON runs(workspace_id, created_at);
"""

_STATEMENTS = [statement.strip() for statement in SCHEMA.split(";") if statement.strip()]

# Additive columns introduced after the first 1C databases were created. They are
# applied in place on open, so a stored cache keeps working without a rewrite.
_ADDED_COLUMNS = (
    ("admission_cache", "reject_code", "TEXT"),
    ("admission_cache", "reject_text", "TEXT"),
    ("decisions", "scope", "TEXT"),
    ("decisions", "actor", "TEXT"),
    ("decisions", "reason_code", "TEXT"),
    ("decisions", "reason_text", "TEXT"),
    ("decisions", "batch_id", "TEXT"),
    ("decisions", "content_revision", "TEXT"),
    ("decisions", "decision_ref", "TEXT"),
    ("deliveries", "delivery_ref", "TEXT"),
    ("deliveries", "channel", "TEXT"),
    ("deliveries", "authorization_id", "TEXT"),
    ("deliveries", "message_id", "TEXT"),
    ("deliveries", "batch_id", "TEXT"),
    ("deliveries", "content_revision", "TEXT"),
    ("deliveries", "payload_hash", "TEXT"),
    ("deliveries", "workspace_id", "TEXT"),
    ("deliveries", "external_id", "TEXT"),
    ("deliveries", "chat_id", "TEXT"),
    ("deliveries", "card_snapshot_json", "TEXT"),
    ("deliveries", "card_material_hash", "TEXT"),
    ("feedback_events", "operator_id", "TEXT"),
    ("feedback_events", "source", "TEXT"),
    ("feedback_events", "last_event_id", "TEXT"),
    ("authorizations", "card_material_hash", "TEXT"),
    ("authorizations", "verification_json", "TEXT"),
    ("authorizations", "verify_confirmed", "INTEGER"),
    ("delivery_tasks", "card_material_hash", "TEXT"),
    ("delivery_tasks", "verification_json", "TEXT"),
    ("delivery_tasks", "verify_confirmed", "INTEGER"),
    ("runs", "config_json", "TEXT"),
    ("judgments", "failure_count", "INTEGER"),
    ("judgments", "last_failure_at", "TEXT"),
    ("judgments", "next_retry_at", "TEXT"),
    ("judgments", "rejudge_claim_id", "TEXT"),
    ("judgments", "rejudge_claimed_at", "TEXT"),
    ("judgments", "auto_rejudge_exhausted", "INTEGER"),
    ("sources", "source_url", "TEXT"),
)

# Indexes that reference an added column must run after the ALTER statements, so
# an older database is upgraded before the index is created.
_ADDED_INDEXES = (
    "CREATE INDEX IF NOT EXISTS decisions_lead ON decisions(lead_id, content_id)",
    "CREATE INDEX IF NOT EXISTS deliveries_bound ON deliveries(lead_id, content_id, target)",
    "CREATE INDEX IF NOT EXISTS card_copy_cache_lookup ON card_copy_cache("
    "workspace_id, lead_id, content_revision, pack_version, platform, model, cases_hash)",
)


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
                cls._ensure_tables_retry(connection)
                cls._enable_wal(connection)
                cls._pragmas(connection)
                return cls(canonical, connection)
            connection.execute("BEGIN IMMEDIATE")
            try:
                if cls._has_table(connection, "schema_meta"):
                    # Another opener initialized this database while we waited for the lock.
                    cls._verify_owner(connection, canonical.client)
                    connection.execute("COMMIT")
                    cls._ensure_tables_retry(connection)
                    cls._enable_wal(connection)
                    cls._pragmas(connection)
                    return cls(canonical, connection)
                if cls._has_user_tables(connection):
                    raise StorageUnsafe("foreign_database")
                cls._create(connection, canonical)
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            cls._enable_wal(connection)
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
    def _enable_wal(connection: sqlite3.Connection) -> None:
        """Switch to WAL, tolerating a concurrent opener's live transaction.

        ``PRAGMA journal_mode=WAL`` is itself a schema change. Two first opens of
        the same new database can collide here even after the creating
        transaction committed: the loser gets ``database is locked`` instead of
        waiting on ``busy_timeout``. A short retry keeps both openers valid.
        """
        for attempt in range(60):
            try:
                connection.execute("PRAGMA journal_mode = WAL")
                return
            except sqlite3.OperationalError as error:
                text = str(error).lower()
                if "locked" not in text and "busy" not in text:
                    raise
                time.sleep(min(0.5, 0.02 * (attempt + 1)))
        raise sqlite3.OperationalError("database is locked")

    @classmethod
    def _ensure_tables_retry(cls, connection: sqlite3.Connection) -> None:
        for attempt in range(60):
            try:
                cls._ensure_tables(connection)
                return
            except sqlite3.OperationalError as error:
                text = str(error).lower()
                if "locked" not in text and "busy" not in text:
                    raise
                time.sleep(min(0.5, 0.02 * (attempt + 1)))
        raise sqlite3.OperationalError("database is locked")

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
    def _ensure_tables(connection: sqlite3.Connection) -> None:
        """Idempotently create every table, so an older v2 database is upgraded
        in place without rewriting ``schema_version`` or the owner record."""
        for statement in _STATEMENTS:
            connection.execute(statement)
        for table, column, kind in _ADDED_COLUMNS:
            present = {
                row[1] for row in connection.execute("PRAGMA table_info(%s)" % table).fetchall()
            }
            if column not in present:
                connection.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, kind))
        for statement in _ADDED_INDEXES:
            connection.execute(statement)

    @classmethod
    def _create(cls, connection: sqlite3.Connection, context: WorkspaceContext) -> None:
        cls._ensure_tables(connection)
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
        platforms = task.get("platforms")
        if platforms is not None:
            if not isinstance(platforms, list) or not all(isinstance(item, str) for item in platforms):
                raise UntrustedField("platforms_invalid")
            allowed = set(platforms)
            for signal in signals:
                if signal.locator.platform not in allowed:
                    raise UnsupportedPlatform(signal.locator.platform)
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
        issued_this_batch: set[str] = set()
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
                "SELECT lead_id, code, content_id, task_id FROM leads WHERE task_id = ? AND source_id = ?",
                (task_id, source_id),
            ).fetchone()
            if lead is None:
                # DeepSale dedup rule: one source object (one post) is one lead
                # per workspace, never one lead per run/task. Re-ingesting the
                # same post under a new task reuses the existing lead and moves
                # its ownership to the current task instead of issuing a second
                # lead that points at the same post.
                existing = connection.execute(
                    "SELECT lead_id, code, content_id, task_id FROM leads "
                    "WHERE source_id = ? ORDER BY lead_id LIMIT 1",
                    (source_id,),
                ).fetchone()
                if existing is not None:
                    connection.execute(
                        "UPDATE leads SET task_id = ? WHERE lead_id = ?",
                        (task_id, existing["lead_id"]),
                    )
                    lead = existing
            if lead is None:
                code = codes.issue(connection)
                connection.execute(
                    "INSERT INTO leads(code, client, task_id, source_id, content_id, first_batch_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (code, self.context.client, task_id, source_id, content_id, batch_id, _now()),
                )
                new_codes.append(code)
                issued_this_batch.add(code)
            else:
                code = lead["code"]
                if lead["content_id"] != content_id:
                    connection.execute(
                        "UPDATE leads SET content_id = ? WHERE lead_id = ?", (content_id, lead["lead_id"])
                    )
                if code not in issued_this_batch and code not in reused_codes:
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
            "SELECT source_id, source_url FROM sources WHERE platform = ? AND object_type = ? AND stable_source_id = ?",
            (locator.platform, locator.object_type, locator.stable_source_id),
        ).fetchone()
        incoming_url = getattr(signal, "source_url", "") or signal.canonical_url
        if row is not None:
            current_url = row["source_url"] or ""
            if incoming_url and incoming_url != signal.canonical_url:
                if current_url != incoming_url:
                    connection.execute(
                        "UPDATE sources SET source_url = ? WHERE source_id = ?",
                        (incoming_url, int(row["source_id"])),
                    )
            elif not current_url and incoming_url:
                connection.execute(
                    "UPDATE sources SET source_url = ? WHERE source_id = ?",
                    (incoming_url, int(row["source_id"])),
                )
            return int(row["source_id"])
        cursor = connection.execute(
            "INSERT INTO sources(platform, object_type, stable_source_id, canonical_url, source_url, parent_stable_source_id, "
            "author_id, author_display, first_observed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                locator.platform,
                locator.object_type,
                locator.stable_source_id,
                signal.canonical_url,
                incoming_url,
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
            "JOIN leads l ON l.lead_id = (SELECT MIN(lead_id) FROM leads WHERE source_id = s.source_id) "
            "WHERE o.batch_id = ? ORDER BY o.rowid",
            (batch_id,),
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
            "WHERE o.source_id = ? AND b.client = ? ORDER BY o.rowid",
            (row["source_id"], row["client"]),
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

    # --- 1C: judgments, admission cache, rejudge and delivery records ---------

    def resolve_lead(self, task_id: str, object_key: str) -> dict | None:
        """Map an object key to its workspace-unique lead, current content and code."""
        parts = object_key.split("|")
        if len(parts) != 3:
            raise StoreError("object_key_malformed")
        platform, object_type, stable_source_id = parts
        row = self._connection.execute(
            "SELECT l.lead_id, l.content_id, l.code "
            "FROM leads l JOIN sources s USING(source_id) "
            "WHERE l.task_id = ? AND s.platform = ? AND s.object_type = ? AND s.stable_source_id = ?",
            (task_id, platform, object_type, stable_source_id),
        ).fetchone()
        if row is None:
            row = self._connection.execute(
                "SELECT l.lead_id, l.content_id, l.code "
                "FROM leads l JOIN sources s USING(source_id) "
                "WHERE s.platform = ? AND s.object_type = ? AND s.stable_source_id = ? "
                "ORDER BY l.lead_id LIMIT 1",
                (platform, object_type, stable_source_id),
            ).fetchone()
        if row is None:
            return None
        return {"lead_id": row["lead_id"], "content_id": row["content_id"], "code": row["code"]}

    def record_judgment(
        self,
        *,
        lead_id: int,
        content_id: int,
        disposition: str,
        rules_fingerprint: str,
        judge_version: str,
        timeval_status: str | None,
        evidence: dict,
        reject_code: str | None = None,
        reject_text: str | None = None,
        error_code: str | None = None,
        attempts: int | None = None,
        failure_reason: str | None = None,
        retryable: bool | None = None,
        failure_count: int | None = None,
        last_failure_at: str | None = None,
        next_retry_at: str | None = None,
        expected_claim_id: str | None = None,
    ) -> int:
        """Persist one pipeline disposition for one (lead, content revision).

        The row keeps its ``judgment_id`` across updates: a re-run refreshes the
        stored verdict instead of replacing the identity a reviewer already saw.
        A record a human decided or a delivery already covers is never silently
        rewritten; changing its disposition raises :class:`JudgmentProtected`,
        while re-recording the same state is an idempotent refresh.
        """
        payload = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        if failure_count is None:
            failure_count = 0 if disposition != "needs_rejudge" else 1
        identity = (lead_id, content_id, rules_fingerprint, judge_version)
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT judgment_id, disposition, rejudge_claim_id FROM judgments "
                "WHERE lead_id = ? AND content_id = ? AND rules_fingerprint = ? AND judge_version = ?",
                identity,
            ).fetchone()
            if expected_claim_id is not None:
                if existing is None or existing["rejudge_claim_id"] != expected_claim_id:
                    raise JudgmentProtected("claim_lost")
            if existing is not None and existing["disposition"] != disposition:
                protected = connection.execute(
                    "SELECT 1 FROM decisions WHERE lead_id = ? AND content_id = ? "
                    "UNION ALL SELECT 1 FROM deliveries WHERE lead_id = ? AND content_id = ?",
                    (lead_id, content_id, lead_id, content_id),
                ).fetchone()
                if protected is not None:
                    raise JudgmentProtected("human_decision_or_delivery_exists")
            connection.execute(
                "INSERT INTO judgments(lead_id, content_id, disposition, reject_code, "
                "reject_text, rules_fingerprint, judge_version, timeval_status, evidence_json, "
                "error_code, attempts, failure_reason, retryable, failure_count, "
                "last_failure_at, next_retry_at, judged_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(lead_id, content_id, rules_fingerprint, judge_version) DO UPDATE SET "
                "disposition = excluded.disposition, reject_code = excluded.reject_code, "
                "reject_text = excluded.reject_text, timeval_status = excluded.timeval_status, "
                "evidence_json = excluded.evidence_json, error_code = excluded.error_code, "
                "attempts = excluded.attempts, failure_reason = excluded.failure_reason, "
                "retryable = excluded.retryable, failure_count = excluded.failure_count, "
                "last_failure_at = excluded.last_failure_at, next_retry_at = excluded.next_retry_at, "
                "auto_rejudge_exhausted = 0, "
                "rejudge_claim_id = NULL, rejudge_claimed_at = NULL, "
                "judged_at = excluded.judged_at",
                (
                    lead_id,
                    content_id,
                    disposition,
                    reject_code,
                    reject_text,
                    rules_fingerprint,
                    judge_version,
                    timeval_status,
                    payload,
                    error_code,
                    attempts,
                    failure_reason,
                    1 if retryable else 0,
                    int(failure_count),
                    last_failure_at,
                    next_retry_at,
                    _now(),
                ),
            )
            row = connection.execute(
                "SELECT judgment_id FROM judgments "
                "WHERE lead_id = ? AND content_id = ? AND rules_fingerprint = ? AND judge_version = ?",
                identity,
            ).fetchone()
            return int(row["judgment_id"])

    def judgment_for(
        self, lead_id: int, content_id: int, rules_fingerprint: str, judge_version: str
    ) -> dict | None:
        row = self._connection.execute(
            "SELECT judgment_id, disposition, reject_code, reject_text, timeval_status, "
            "evidence_json, error_code, attempts, failure_reason, retryable, "
            "failure_count, last_failure_at, next_retry_at "
            "FROM judgments WHERE lead_id = ? AND content_id = ? AND rules_fingerprint = ? AND judge_version = ?",
            (lead_id, content_id, rules_fingerprint, judge_version),
        ).fetchone()
        if row is None:
            return None
        return {
            "judgment_id": row["judgment_id"],
            "disposition": row["disposition"],
            "reject_code": row["reject_code"],
            "reject_text": row["reject_text"],
            "timeval_status": row["timeval_status"],
            "evidence": json.loads(row["evidence_json"]),
            "error_code": row["error_code"],
            "attempts": row["attempts"],
            "failure_reason": row["failure_reason"],
            "retryable": bool(row["retryable"]),
            "failure_count": int(row["failure_count"] or 0),
            "last_failure_at": row["last_failure_at"],
            "next_retry_at": row["next_retry_at"],
        }

    def cache_get(
        self, workspace: str, content_hash: str, rules_fingerprint: str, judge_version: str
    ) -> dict | None:
        row = self._connection.execute(
            "SELECT disposition, timeval_status, judged_at, evidence_json, reject_code, reject_text "
            "FROM admission_cache "
            "WHERE workspace = ? AND content_hash = ? AND rules_fingerprint = ? AND judge_version = ?",
            (workspace, content_hash, rules_fingerprint, judge_version),
        ).fetchone()
        if row is None:
            return None
        return {
            "disposition": row["disposition"],
            "timeval_status": row["timeval_status"],
            "judged_at": row["judged_at"],
            "evidence": json.loads(row["evidence_json"]),
            "reject_code": row["reject_code"],
            "reject_text": row["reject_text"],
        }

    def cache_put(
        self,
        workspace: str,
        content_hash: str,
        rules_fingerprint: str,
        judge_version: str,
        disposition: str,
        timeval_status: str,
        evidence: dict,
        *,
        reject_code: str | None = None,
        reject_text: str | None = None,
    ) -> None:
        payload = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO admission_cache(workspace, content_hash, rules_fingerprint, "
                "judge_version, disposition, timeval_status, judged_at, evidence_json, "
                "reject_code, reject_text) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(workspace, content_hash, rules_fingerprint, judge_version) DO UPDATE SET "
                "disposition = excluded.disposition, timeval_status = excluded.timeval_status, "
                "judged_at = excluded.judged_at, evidence_json = excluded.evidence_json, "
                "reject_code = excluded.reject_code, reject_text = excluded.reject_text",
                (
                    workspace,
                    content_hash,
                    rules_fingerprint,
                    judge_version,
                    disposition,
                    timeval_status,
                    _now(),
                    payload,
                    reject_code,
                    reject_text,
                ),
            )

    def latest_judgment(self, lead_id: int, content_id: int) -> dict | None:
        """Latest stored judgment for one lead content revision."""
        row = self._connection.execute(
            "SELECT judgment_id, disposition, reject_code, reject_text, "
            "rules_fingerprint, judge_version, timeval_status, evidence_json, "
            "error_code, failure_reason, judged_at "
            "FROM judgments WHERE lead_id = ? AND content_id = ? "
            "ORDER BY judgment_id DESC LIMIT 1",
            (int(lead_id), int(content_id)),
        ).fetchone()
        if row is None:
            return None
        document = dict(row)
        try:
            document["evidence"] = json.loads(row["evidence_json"] or "{}")
        except (TypeError, ValueError):
            document["evidence"] = {}
        return document

    def card_copy_cache_get(
        self,
        *,
        workspace_id: str,
        lead_id: int,
        content_revision: str,
        pack_version: str,
        platform: str,
        model: str,
        cases_hash: str,
    ) -> dict | None:
        scoped_workspace = workspace_id
        row = self._connection.execute(
            "SELECT payload_json, created_at FROM card_copy_cache WHERE cache_key = ?",
            (
                self._card_copy_cache_key(
                    workspace_id=scoped_workspace,
                    lead_id=lead_id,
                    content_revision=content_revision,
                    pack_version=pack_version,
                    platform=platform,
                    model=model,
                    cases_hash=cases_hash,
                ),
            ),
        ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def card_copy_cache_put(
        self,
        *,
        workspace_id: str,
        lead_id: int,
        content_revision: str,
        pack_version: str,
        platform: str,
        model: str,
        cases_hash: str,
        payload: dict,
    ) -> None:
        scoped_workspace = workspace_id
        key = self._card_copy_cache_key(
            workspace_id=scoped_workspace,
            lead_id=lead_id,
            content_revision=content_revision,
            pack_version=pack_version,
            platform=platform,
            model=model,
            cases_hash=cases_hash,
        )
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO card_copy_cache(cache_key, workspace_id, lead_id, "
                "content_revision, pack_version, platform, model, cases_hash, "
                "payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(cache_key) DO UPDATE SET payload_json = excluded.payload_json, "
                "created_at = excluded.created_at",
                (
                    key,
                    workspace_id,
                    int(lead_id),
                    content_revision,
                    pack_version,
                    platform,
                    model,
                    cases_hash,
                    json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    _now(),
                ),
            )

    @staticmethod
    def _card_copy_cache_key(
        *,
        workspace_id: str,
        lead_id: int,
        content_revision: str,
        pack_version: str,
        platform: str,
        model: str,
        cases_hash: str,
    ) -> str:
        identity = json.dumps(
            [
                workspace_id,
                int(lead_id),
                content_revision,
                pack_version,
                platform,
                model,
                cases_hash,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def queue_needs_rejudge(self) -> list[dict]:
        """Only technical failures that no human decision or delivery protects."""
        rows = self._connection.execute(
            "SELECT j.judgment_id, j.lead_id, j.content_id, j.error_code, j.attempts, "
            "j.failure_reason, j.rules_fingerprint, j.judge_version, "
            "j.failure_count, j.last_failure_at, j.next_retry_at, "
            "j.auto_rejudge_exhausted "
            "FROM judgments j "
            "WHERE j.disposition = 'needs_rejudge' "
            "AND NOT EXISTS (SELECT 1 FROM decisions d WHERE d.lead_id = j.lead_id AND d.content_id = j.content_id) "
            "AND NOT EXISTS (SELECT 1 FROM deliveries v WHERE v.lead_id = j.lead_id AND v.content_id = j.content_id) "
            "ORDER BY j.judgment_id"
        ).fetchall()
        return [dict(row) for row in rows]

    def rejudge_writeback(
        self,
        *,
        judgment_id: int,
        disposition: str,
        timeval_status: str | None,
        evidence: dict,
        reject_code: str | None = None,
        reject_text: str | None = None,
        expected_rules_fingerprint: str | None = None,
        expected_judge_version: str | None = None,
        expected_claim_id: str | None = None,
    ) -> None:
        """Write a successful re-judgement back in place, re-checking the lock.

        Only a row that is still a technical failure may be rewritten, and only
        under the rule/judge identity the caller actually re-ran. Anything else
        is refused rather than silently re-labelled.
        """
        payload = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT lead_id, content_id, disposition, rules_fingerprint, judge_version, "
                "rejudge_claim_id "
                "FROM judgments WHERE judgment_id = ?",
                (judgment_id,),
            ).fetchone()
            if row is None:
                raise StoreError("judgment_missing")
            if (
                expected_claim_id is not None
                and row["rejudge_claim_id"] != expected_claim_id
            ):
                raise JudgmentProtected("claim_lost")
            if row["disposition"] != "needs_rejudge":
                raise JudgmentProtected("not_needs_rejudge")
            if (
                expected_rules_fingerprint is not None
                and row["rules_fingerprint"] != expected_rules_fingerprint
            ):
                raise JudgmentProtected("rules_fingerprint_mismatch")
            if expected_judge_version is not None and row["judge_version"] != expected_judge_version:
                raise JudgmentProtected("judge_version_mismatch")
            lead_id, content_id = row["lead_id"], row["content_id"]
            decision = connection.execute(
                "SELECT 1 FROM decisions WHERE lead_id = ? AND content_id = ?", (lead_id, content_id)
            ).fetchone()
            delivery = connection.execute(
                "SELECT 1 FROM deliveries WHERE lead_id = ? AND content_id = ?", (lead_id, content_id)
            ).fetchone()
            if decision is not None or delivery is not None:
                raise JudgmentProtected("human_decision_or_delivery_exists")
            connection.execute(
                "UPDATE judgments SET disposition = ?, reject_code = ?, reject_text = ?, "
                "timeval_status = ?, evidence_json = ?, error_code = NULL, attempts = NULL, "
                "failure_reason = NULL, retryable = 0, failure_count = 0, "
                "last_failure_at = NULL, next_retry_at = NULL, auto_rejudge_exhausted = 0, "
                "rejudge_claim_id = NULL, rejudge_claimed_at = NULL, "
                "judged_at = ? WHERE judgment_id = ?",
                (disposition, reject_code, reject_text, timeval_status, payload, _now(), judgment_id),
            )

    def claim_rejudge_item(
        self,
        judgment_id: int,
        claim_id: str,
        claimed_at: str,
        stale_before: str,
    ) -> bool:
        """Atomically claim one queued failure before a model call."""
        if not isinstance(claim_id, str) or not claim_id:
            return False
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT disposition, rejudge_claim_id, rejudge_claimed_at "
                "FROM judgments WHERE judgment_id = ?",
                (judgment_id,),
            ).fetchone()
            if row is None or row["disposition"] != "needs_rejudge":
                return False
            existing = row["rejudge_claim_id"]
            claimed = row["rejudge_claimed_at"]
            if existing and existing != claim_id:
                if not isinstance(claimed, str) or claimed >= stale_before:
                    return False
            cursor = connection.execute(
                "UPDATE judgments SET rejudge_claim_id = ?, rejudge_claimed_at = ? "
                "WHERE judgment_id = ? AND disposition = 'needs_rejudge' "
                "AND (rejudge_claim_id IS NULL OR rejudge_claim_id = '' "
                "OR rejudge_claim_id = ? OR rejudge_claimed_at IS NULL "
                "OR rejudge_claimed_at < ?)",
                (claim_id, claimed_at, judgment_id, claim_id, stale_before),
            )
            return cursor.rowcount == 1

    def release_rejudge_claim(self, judgment_id: int, claim_id: str) -> None:
        with self._transaction() as connection:
            connection.execute(
                "UPDATE judgments SET rejudge_claim_id = NULL, rejudge_claimed_at = NULL "
                "WHERE judgment_id = ? AND rejudge_claim_id = ?",
                (judgment_id, claim_id),
            )

    def has_human_decision(self, lead_id: int, content_id: int) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM decisions WHERE lead_id = ? AND content_id = ?", (lead_id, content_id)
        ).fetchone()
        return row is not None

    def has_delivery(self, lead_id: int, content_id: int) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM deliveries WHERE lead_id = ? AND content_id = ?", (lead_id, content_id)
        ).fetchone()
        return row is not None

    def record_delivery(self, lead_id: int, content_id: int, target: str) -> None:
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO deliveries(lead_id, content_id, target, delivered_at) VALUES (?, ?, ?, ?)",
                (lead_id, content_id, target, _now()),
            )

    def signal_for_lead(self, lead_id: int, content_id: int) -> LeadSignal | None:
        """Reconstruct the normalised signal for a stored lead and content."""
        row = self._connection.execute(
            "SELECT s.platform, s.object_type, s.stable_source_id, s.parent_stable_source_id, "
            "s.canonical_url, s.source_url, s.author_id, s.author_display, c.text, c.city, c.published_at, "
            "c.observed_at, c.extended_json "
            "FROM leads l JOIN sources s USING(source_id) "
            "JOIN contents c ON c.content_id = ? AND c.source_id = l.source_id "
            "WHERE l.lead_id = ?",
            (content_id, lead_id),
        ).fetchone()
        if row is None:
            return None
        observation = self._connection.execute(
            "SELECT observation_id, driver_id FROM observations WHERE source_id = "
            "(SELECT source_id FROM leads WHERE lead_id = ?) ORDER BY rowid LIMIT 1",
            (lead_id,),
        ).fetchone()
        return LeadSignal(
            locator=SourceLocator(row["platform"], row["object_type"], row["stable_source_id"]),
            canonical_url=row["canonical_url"],
            text=row["text"],
            author_id=row["author_id"],
            author_display=row["author_display"],
            published_at=row["published_at"],
            observed_at=row["observed_at"],
            city=row["city"],
            parent_stable_source_id=row["parent_stable_source_id"],
            extended=json.loads(row["extended_json"]),
            driver_id=observation["driver_id"],
            observation_id=observation["observation_id"],
            source_url=row["source_url"] or row["canonical_url"],
        )

    # --- 1D: review, authorization, delivery, outbox and export lookups -------

    _LEAD_SELECT = (
        "SELECT l.lead_id, l.code, l.task_id, l.client, l.source_id, l.content_id, "
        "l.first_batch_id, t.workspace_id, "
        "s.platform, s.object_type, s.stable_source_id, s.canonical_url, s.source_url, "
        "s.parent_stable_source_id, s.author_id, s.author_display, "
        "c.revision, c.content_hash, c.text, c.city, c.published_at, c.observed_at, c.extended_json "
        "FROM leads l "
        "JOIN tasks t ON t.task_id = l.task_id "
        "JOIN sources s ON s.source_id = l.source_id "
        "JOIN contents c ON c.content_id = l.content_id "
    )

    def _lead_document(self, row) -> dict:
        extended = json.loads(row["extended_json"])
        revision = int(row["revision"])
        raw_source_url = (
            row["source_url"]
            if "source_url" in row.keys() and row["source_url"]
            else ""
        )
        links = resolve_lead_links(
            object_type=row["object_type"],
            stable_source_id=row["stable_source_id"],
            parent_stable_source_id=row["parent_stable_source_id"],
            canonical_url=row["canonical_url"],
            source_url=raw_source_url,
        )
        return {
            "lead_id": int(row["lead_id"]),
            "code": row["code"],
            "lead_ref": row["code"],
            "task_id": row["task_id"],
            "client_id": row["client"],
            "workspace_id": row["workspace_id"],
            "object_key": "%s|%s|%s"
            % (row["platform"], row["object_type"], row["stable_source_id"]),
            "source_id": int(row["source_id"]),
            "content_id": int(row["content_id"]),
            "content_revision": "rev-%d" % revision,
            "revision": revision,
            "content_hash": row["content_hash"],
            "text": row["text"],
            "quote": row["text"],
            "city": row["city"],
            "published_at": row["published_at"],
            "observed_at": row["observed_at"],
            "extended": extended,
            "platform": row["platform"],
            "object_type": row["object_type"],
            "stable_source_id": row["stable_source_id"],
            "source_url": links["source_url"],
            "parent_source_url": links["parent_source_url"],
            "comment_locator": links["comment_locator"],
            "canonical_url": row["canonical_url"],
            "parent_stable_source_id": row["parent_stable_source_id"],
            "author_id": row["author_id"],
            "author_display": row["author_display"],
            "first_batch_id": row["first_batch_id"],
        }

    def lead_context(self, lead_id: int) -> dict | None:
        """The current revision and its owner for one stored lead."""
        row = self._connection.execute(
            self._LEAD_SELECT + "WHERE l.lead_id = ?", (lead_id,)
        ).fetchone()
        return self._lead_document(row) if row is not None else None

    def lead_by_code(self, code: str) -> dict | None:
        row = self._connection.execute(
            self._LEAD_SELECT + "WHERE l.code = ?", (code,)
        ).fetchone()
        return self._lead_document(row) if row is not None else None

    def decision_row(self, lead_id: int, content_id: int) -> dict | None:
        row = self._connection.execute(
            "SELECT decision, note, decided_at, scope, actor, reason_code, reason_text, "
            "batch_id, content_revision, decision_ref FROM decisions "
            "WHERE lead_id = ? AND content_id = ?",
            (lead_id, content_id),
        ).fetchone()
        if row is None:
            return None
        document = dict(row)
        return document

    def content_revision_label(self, content_id: int) -> str:
        row = self._connection.execute(
            "SELECT revision FROM contents WHERE content_id = ?", (content_id,)
        ).fetchone()
        if row is None:
            raise StoreError("content_missing")
        return "rev-%d" % int(row["revision"])

    def content_document(self, content_id: int) -> dict | None:
        row = self._connection.execute(
            "SELECT content_id, source_id, revision, content_hash, text, city, "
            "published_at, observed_at, extended_json FROM contents WHERE content_id = ?",
            (content_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "content_id": int(row["content_id"]),
            "source_id": int(row["source_id"]),
            "revision": int(row["revision"]),
            "content_revision": "rev-%d" % int(row["revision"]),
            "content_hash": row["content_hash"],
            "text": row["text"],
            "quote": row["text"],
            "city": row["city"],
            "published_at": row["published_at"],
            "observed_at": row["observed_at"],
            "extended": json.loads(row["extended_json"]),
        }

    def authorization_row(self, authorization_id: str) -> dict | None:
        row = self._connection.execute(
            "SELECT * FROM authorizations WHERE authorization_id = ?", (authorization_id,)
        ).fetchone()
        return dict(row) if row is not None else None

    def matching_batch_for_lead(
        self, lead_id: int, content_id: int | None = None, *, connection=None
    ) -> str | None:
        """Latest batch whose observation carries this lead's task/source/content."""
        db = connection if connection is not None else self._connection
        lead = db.execute(
            "SELECT task_id, client, source_id, content_id FROM leads WHERE lead_id = ?",
            (int(lead_id),),
        ).fetchone()
        if lead is None:
            return None
        chosen_content = int(content_id if content_id is not None else lead["content_id"])
        row = db.execute(
            "SELECT b.batch_id FROM batches b JOIN observations o ON o.batch_id = b.batch_id "
            "WHERE b.client = ? AND o.source_id = ? AND o.content_id = ? "
            "ORDER BY b.created_at DESC, b.rowid DESC LIMIT 1",
            (lead["client"], lead["source_id"], chosen_content),
        ).fetchone()
        return row["batch_id"] if row is not None else None

    def batch_belongs_to_lead(
        self,
        batch_id: str,
        lead_id: int,
        content_id: int | None = None,
        *,
        connection=None,
    ) -> bool:
        """True only when the batch observed this exact lead task/source/content."""
        if not isinstance(batch_id, str) or not batch_id:
            return False
        db = connection if connection is not None else self._connection
        lead = db.execute(
            "SELECT task_id, client, source_id, content_id FROM leads WHERE lead_id = ?",
            (int(lead_id),),
        ).fetchone()
        if lead is None:
            return False
        chosen_content = int(content_id if content_id is not None else lead["content_id"])
        row = db.execute(
            "SELECT 1 FROM batches b JOIN observations o ON o.batch_id = b.batch_id "
            "WHERE b.batch_id = ? AND b.client = ? "
            "AND o.source_id = ? AND o.content_id = ? LIMIT 1",
            (batch_id, lead["client"], lead["source_id"], chosen_content),
        ).fetchone()
        return row is not None

    def delivery_task_row(self, task_ref) -> dict | None:
        if isinstance(task_ref, str):
            if not task_ref.startswith("task-"):
                return None
            tail = task_ref[5:]
            if not tail.isdigit() or (len(tail) > 1 and tail.startswith("0")):
                return None
            task_id = int(tail)
        elif isinstance(task_ref, int) and not isinstance(task_ref, bool):
            task_id = task_ref
        else:
            return None
        row = self._connection.execute(
            "SELECT * FROM delivery_tasks WHERE delivery_task_id = ?", (task_id,)
        ).fetchone()
        return dict(row) if row is not None else None

    def delivery_rows(self, lead_id: int | None = None, content_id: int | None = None) -> list[dict]:
        clauses = []
        params: list = []
        if lead_id is not None:
            clauses.append("lead_id = ?")
            params.append(lead_id)
        if content_id is not None:
            clauses.append("content_id = ?")
            params.append(content_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self._connection.execute(
            "SELECT * FROM deliveries" + where + " ORDER BY delivery_id", params
        ).fetchall()
        return [dict(row) for row in rows]

    def delivery_withdrawn(self, lead_id: int, content_id: int) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM delivery_withdrawals WHERE lead_id = ? AND content_id = ?",
            (int(lead_id), int(content_id)),
        ).fetchone()
        return row is not None

    def stats(self) -> dict:
        """Row counts for the status command; no business state is derived here."""
        names = (
            "batches",
            "observations",
            "sources",
            "contents",
            "leads",
            "decisions",
            "judgments",
            "deliveries",
            "review_messages",
            "confirmations",
            "authorizations",
            "delivery_tasks",
            "table_outbox",
            "feedback_events",
            "export_logs",
        )
        return {
            name: int(
                self._connection.execute("SELECT COUNT(*) FROM %s" % name).fetchone()[0]
            )
            for name in names
        }

    def record_rejudge_failure(
        self,
        *,
        judgment_id: int,
        error_code: str,
        failure_reason: str,
        evidence: dict | None = None,
        next_retry_at: str | None = None,
        last_failure_at: str | None = None,
        expected_claim_id: str | None = None,
        exhausted: bool = False,
    ) -> int:
        """Refresh a still-failing technical row in place without changing its state.

        The disposition stays ``needs_rejudge``, the failure counter advances, the
        latest reason wins, and a human decision or a delivery still refuses the
        update. The row identity is never replaced.
        """
        payload = (
            json.dumps(evidence, ensure_ascii=False, sort_keys=True)
            if evidence is not None
            else None
        )
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT lead_id, content_id, disposition, attempts, evidence_json, failure_count, "
                "rejudge_claim_id "
                "FROM judgments WHERE judgment_id = ?",
                (judgment_id,),
            ).fetchone()
            if row is None:
                raise StoreError("judgment_missing")
            if (
                expected_claim_id is not None
                and row["rejudge_claim_id"] != expected_claim_id
            ):
                raise JudgmentProtected("claim_lost")
            if row["disposition"] != "needs_rejudge":
                raise JudgmentProtected("not_needs_rejudge")
            decision = connection.execute(
                "SELECT 1 FROM decisions WHERE lead_id = ? AND content_id = ?",
                (row["lead_id"], row["content_id"]),
            ).fetchone()
            delivery = connection.execute(
                "SELECT 1 FROM deliveries WHERE lead_id = ? AND content_id = ?",
                (row["lead_id"], row["content_id"]),
            ).fetchone()
            if decision is not None or delivery is not None:
                raise JudgmentProtected("human_decision_or_delivery_exists")
            attempts = int(row["attempts"] or 0) + 1
            failure_count = int(row["failure_count"] or 0) + 1
            connection.execute(
                "UPDATE judgments SET attempts = ?, failure_reason = ?, error_code = ?, "
                "evidence_json = COALESCE(?, evidence_json), retryable = 1, "
                "failure_count = ?, last_failure_at = COALESCE(?, last_failure_at), "
                "next_retry_at = COALESCE(?, next_retry_at), "
                "auto_rejudge_exhausted = CASE WHEN ? = 1 THEN 1 ELSE auto_rejudge_exhausted END, "
                "rejudge_claim_id = NULL, rejudge_claimed_at = NULL, judged_at = ? "
                "WHERE judgment_id = ? AND disposition = 'needs_rejudge'",
                (
                    attempts,
                    failure_reason,
                    error_code,
                    payload,
                    failure_count,
                    last_failure_at,
                    next_retry_at,
                    1 if exhausted else 0,
                    _now(),
                    judgment_id,
                ),
            )
            return attempts
