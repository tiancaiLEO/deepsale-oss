"""The one-way local -> customer-table outbox.

A table write is authorized by a ``write_table_only`` authorization and queued
in its own table. Flushing the outbox never creates an execution card and never
touches the IM queue. An explicit failure stays queued for a later flush; an
ambiguous answer is parked for reconciliation. Once a row is written, a manual
edit or delete inside the simulated customer table cannot change the local
decision, the feedback state or the outbox history.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from ..delivery import (
    HUMAN,
    WRITE_TABLE_ONLY,
    _authorization_row,
    _content_row,
    _decision_row,
    _lead_row,
    material_hash,
    now,
)
from ..errors import AuthorizationInvalid, DeliveryRefused
from ..sinks import AMBIGUOUS, FAILED, SUCCESS, SinkResult, normalize_result


@dataclass
class SimulatedTableSink:
    """An offline customer sheet; only accepted rows become visible."""

    fail_times: int = 0
    ambiguous_times: int = 0
    attempts: int = 0
    _rows: list = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def deliver(self, payload: dict, target: str) -> SinkResult:
        with self._lock:
            self.attempts += 1
            if self.ambiguous_times > 0:
                self.ambiguous_times -= 1
                return SinkResult(AMBIGUOUS, "simulated_timeout")
            if self.fail_times > 0:
                self.fail_times -= 1
                return SinkResult(FAILED, "simulated_table_failure")
            object_key = payload.get("object_key")
            if any(
                row.get("target") == target and row.get("object_key") == object_key
                for row in self._rows
            ):
                return SinkResult(SUCCESS, "already_present")
            self._rows.append(
                {
                    "target": target,
                    "object_key": object_key,
                    "lead_ref": payload.get("lead_ref"),
                    "quote": payload.get("quote"),
                    "payload_hash": payload.get("payload_hash"),
                }
            )
            return SinkResult(SUCCESS, external_id="row-%d" % len(self._rows))

    @property
    def rows(self) -> list:
        # The simulated sheet is intentionally mutable: a customer may retype or
        # delete a row without that edit reaching the local ledger.
        with self._lock:
            return self._rows

    @property
    def row_count(self) -> int:
        with self._lock:
            return len(self._rows)

    def edit_text(self, index: int, text: str) -> None:
        """A human edit inside the customer table; it stays outside the ledger."""
        with self._lock:
            self._rows[int(index)]["quote"] = text

    def delete_row(self, index: int) -> None:
        with self._lock:
            del self._rows[int(index)]

    def reset_failures(self) -> None:
        with self._lock:
            self.fail_times = 0
            self.ambiguous_times = 0


class TableOutbox:
    """Queue and flush authorized table writes in ascending order."""

    def __init__(self, store) -> None:
        self.store = store

    def rows(self) -> list[dict]:
        rows = self.store._connection.execute(
            "SELECT * FROM table_outbox ORDER BY outbox_id"
        ).fetchall()
        return [dict(row) for row in rows]

    def enqueue(
        self,
        authorization_id,
        *,
        lead_id: int | None = None,
        content_id: int | None = None,
        target: str | None = None,
    ) -> dict:
        if isinstance(authorization_id, dict):
            authorization_id = authorization_id.get("authorization_id")
        if not isinstance(authorization_id, str) or not authorization_id:
            raise AuthorizationInvalid("authorization_missing")
        with self.store._transaction() as connection:
            authorization = _authorization_row(connection, authorization_id)
            if authorization is None:
                raise AuthorizationInvalid("authorization_missing")
            # Early tenant check: an authorization minted for another client may
            # never be enqueued here, even before the lead/workspace checks below.
            # ``flush`` repeats it as the second lock on the same door.
            if authorization["client_id"] != self.store.context.client:
                raise AuthorizationInvalid("client_mismatch")
            if authorization["scope"] != WRITE_TABLE_ONLY:
                raise AuthorizationInvalid("not_a_table_authorization")
            if authorization["revoked_at"] is not None:
                raise AuthorizationInvalid("authorization_revoked")
            if authorization["actor"] != HUMAN:
                raise AuthorizationInvalid("authorization_not_human")
            chosen_lead = int(lead_id if lead_id is not None else authorization["lead_id"])
            chosen_content = int(
                content_id if content_id is not None else authorization["content_id"]
            )
            chosen_target = target or authorization["target"]
            if (
                chosen_lead != authorization["lead_id"]
                or chosen_content != authorization["content_id"]
                or chosen_target != authorization["target"]
            ):
                raise AuthorizationInvalid("authorization_mismatch")
            lead = _lead_row(connection, chosen_lead)
            if lead is None:
                raise AuthorizationInvalid("lead_missing")
            if lead["content_id"] != chosen_content:
                raise AuthorizationInvalid("content_revision_stale")
            if lead["client"] != self.store.context.client:
                raise AuthorizationInvalid("client_mismatch")
            if lead["workspace_id"] != authorization["workspace_id"]:
                raise AuthorizationInvalid("workspace_mismatch")
            decision = _decision_row(connection, chosen_lead, chosen_content)
            if (
                decision is None
                or decision["decision"] != "pass"
                or decision["actor"] != HUMAN
            ):
                raise AuthorizationInvalid("human_pass_required")
            content = _content_row(connection, chosen_content)
            if content is None or content["content_hash"] != authorization["payload_hash"]:
                raise AuthorizationInvalid("payload_hash_mismatch")
            if material_hash(content) != authorization["payload_hash"]:
                raise AuthorizationInvalid("payload_hash_mismatch")
            existing = connection.execute(
                "SELECT * FROM table_outbox WHERE lead_id = ? AND content_id = ? AND target = ?",
                (chosen_lead, chosen_content, chosen_target),
            ).fetchone()
            if existing is not None:
                if existing["authorization_id"] != authorization_id:
                    raise DeliveryRefused("task_owned_by_another_authorization")
                return {**dict(existing), "created": False}
            cursor = connection.execute(
                "INSERT INTO table_outbox(workspace_id, client_id, lead_id, content_id, "
                "content_revision, authorization_id, payload_hash, target, scope, status, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (
                    authorization["workspace_id"],
                    authorization["client_id"],
                    chosen_lead,
                    chosen_content,
                    authorization["content_revision"],
                    authorization_id,
                    authorization["payload_hash"],
                    chosen_target,
                    authorization["scope"],
                    now(),
                    now(),
                ),
            )
            row = connection.execute(
                "SELECT * FROM table_outbox WHERE outbox_id = ?", (cursor.lastrowid,)
            ).fetchone()
            return {**dict(row), "created": True}

    def _claim_and_validate(self, outbox_id: int) -> dict:
        """Claim and re-validate one row inside the same ``BEGIN IMMEDIATE``.

        A refusal is recorded as ``blocked`` in that one transaction; any other
        exception rolls the claim back, so the row stays ``pending``/``failed``
        and is retryable instead of being parked in ``sending`` forever.
        """
        with self.store._transaction() as connection:
            cursor = connection.execute(
                "UPDATE table_outbox SET status = 'sending', attempts = attempts + 1, "
                "updated_at = ? WHERE outbox_id = ? AND status IN ('pending', 'failed')",
                (now(), outbox_id),
            )
            if cursor.rowcount != 1:
                return {"claimed": False}
            row = dict(
                connection.execute(
                    "SELECT * FROM table_outbox WHERE outbox_id = ?", (outbox_id,)
                ).fetchone()
            )
            try:
                _lead, payload, _authorization = self._validate(connection, row)
            except DeliveryRefused as refusal:
                connection.execute(
                    "UPDATE table_outbox SET status = 'blocked', last_error = ?, "
                    "updated_at = ? WHERE outbox_id = ?",
                    (str(refusal), now(), outbox_id),
                )
                return {
                    "claimed": True,
                    "blocked": True,
                    "reason": str(refusal),
                    "row": row,
                }
            return {"claimed": True, "row": row, "payload": payload}

    def _validate(self, connection, row: dict) -> tuple[dict, dict, dict]:
        """Every binding plus an in-place recomputation of the real payload."""
        authorization = _authorization_row(connection, row["authorization_id"])
        if authorization is None:
            raise DeliveryRefused("authorization_missing")
        if authorization["revoked_at"] is not None:
            raise DeliveryRefused("authorization_revoked")
        if authorization["scope"] != WRITE_TABLE_ONLY:
            raise DeliveryRefused("not_a_table_authorization")
        if authorization["actor"] != HUMAN:
            raise DeliveryRefused("authorization_not_human")
        for field in (
            "workspace_id",
            "client_id",
            "lead_id",
            "content_id",
            "content_revision",
            "payload_hash",
            "scope",
            "target",
        ):
            if authorization[field] != row[field]:
                raise DeliveryRefused("authorization_mismatch")
        if row["client_id"] != self.store.context.client:
            raise DeliveryRefused("client_mismatch")
        lead = _lead_row(connection, row["lead_id"])
        if lead is None:
            raise DeliveryRefused("lead_missing")
        if lead["content_id"] != row["content_id"]:
            raise DeliveryRefused("content_revision_changed")
        if lead["client"] != self.store.context.client:
            raise DeliveryRefused("client_mismatch")
        if lead["workspace_id"] != row["workspace_id"]:
            raise DeliveryRefused("workspace_mismatch")
        decision = _decision_row(connection, row["lead_id"], row["content_id"])
        if (
            decision is None
            or decision["decision"] != "pass"
            or decision["actor"] != HUMAN
        ):
            raise DeliveryRefused("human_pass_missing")
        content = _content_row(connection, row["content_id"])
        if content is None:
            raise DeliveryRefused("content_missing")
        if (
            content["content_hash"] != row["payload_hash"]
            or material_hash(content) != row["payload_hash"]
        ):
            raise DeliveryRefused("payload_hash_mismatch")
        lead_doc = self.store._lead_document(lead)
        payload = {
            "object_key": lead_doc["object_key"],
            "lead_ref": lead_doc["code"],
            "lead_code": lead_doc["code"],
            "batch_id": lead_doc["first_batch_id"],
            "object_type": lead_doc["object_type"],
            "platform": lead_doc["platform"],
            "quote": content["text"],
            "source_url": lead_doc["source_url"],
            "parent_source_url": lead_doc["parent_source_url"],
            "comment_locator": lead_doc["comment_locator"],
            "content_revision": row["content_revision"],
            "payload_hash": row["payload_hash"],
            "target": row["target"],
            "authorization_id": row["authorization_id"],
        }
        return lead, payload, authorization

    def flush(self, sink) -> dict:
        """Flush pending/failed table rows; no IM task is created anywhere."""
        summary = {
            "attempted": 0,
            "written": 0,
            "failed": 0,
            "ambiguous": 0,
            "refused": 0,
            "skipped": 0,
        }
        pending = [
            row
            for row in self.rows()
            if row["status"] in ("pending", "failed")
        ]
        for row in pending:
            summary["attempted"] += 1
            claim = self._claim_and_validate(int(row["outbox_id"]))
            if not claim["claimed"]:
                summary["skipped"] += 1
                continue
            if claim.get("blocked"):
                summary["refused"] += 1
                continue
            claimed = claim["row"]
            payload = claim["payload"]
            try:
                outcome = sink.deliver(payload, claimed["target"])
            except Exception as failure:
                outcome = SinkResult(AMBIGUOUS, "sink_exception: %s" % type(failure).__name__)
            outcome = normalize_result(outcome)
            if outcome.status == SUCCESS:
                status = "sent"
                summary["written"] += 1
            elif outcome.status == FAILED:
                status = "failed"
                summary["failed"] += 1
            else:
                status = "needs_reconcile"
                summary["ambiguous"] += 1
            with self.store._transaction() as connection:
                connection.execute(
                    "UPDATE table_outbox SET status = ?, last_error = ?, updated_at = ?, "
                    "sent_at = CASE WHEN ? = 'sent' THEN ? ELSE sent_at END "
                    "WHERE outbox_id = ?",
                    (
                        status,
                        None if status == "sent" else outcome.detail,
                        now(),
                        status,
                        now(),
                        claimed["outbox_id"],
                    ),
                )
        return summary
