"""One explicit human authorization, one atomic claim, one re-checked send.

The reviewer's pass decision and the delivery authorization are deliberately
separate. An agent may only create a pending confirmation; a human authorization
binds the exact client, workspace, lead, content revision, target and payload
hash. The actual send is claimed atomically inside ``BEGIN IMMEDIATE``, then the
claiming transaction re-validates every binding before the sink is called. A
second click, a replay, a changed revision, another target, a revoked
authorization or an existing successful delivery therefore cannot dispatch
again.

Sink outcomes stay three-valued: an explicit failure may be retried under the
same authorization; an ambiguous result is parked as ``needs_reconcile`` and is
never silently re-sent.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime

from .errors import (
    AuthorizationInvalid,
    AuthorizationRequired,
    DeliveryRefused,
    HumanApprovalRequired,
    UnauthorizedActor,
)
from .models import content_hash
from .sinks import AMBIGUOUS, FAILED, SUCCESS, SinkResult, normalize_result

HUMAN = "human"
IM_CARD = "im_card"
WRITE_TABLE_ONLY = "write_table_only"
AUTHORIZATION_SCOPES = (IM_CARD, WRITE_TABLE_ONLY)
QUEUEABLE_STATUSES = ("pending", "failed")
TERMINAL_STATUSES = ("sent", "revoked", "blocked")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def revision_label(value) -> str:
    """Normalize a stored integer revision or a ``rev-N`` label."""
    if isinstance(value, bool):
        raise AuthorizationInvalid("content_revision_invalid")
    if isinstance(value, int):
        if value < 1:
            raise AuthorizationInvalid("content_revision_invalid")
        return "rev-%d" % value
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("rev-"):
            text = text[4:]
        if text.isdigit() and int(text) >= 1:
            return "rev-%d" % int(text)
    raise AuthorizationInvalid("content_revision_invalid")


def require_human(actor, *, approved=None) -> None:
    if actor != HUMAN:
        raise UnauthorizedActor("human_actor_required")
    if approved is not None and approved is not True:
        raise HumanApprovalRequired("explicit_human_approval_required")


def _required_text(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AuthorizationInvalid("%s_missing" % name)
    text = value.strip()
    if any(ord(character) < 32 for character in text):
        raise AuthorizationInvalid("%s_invalid" % name)
    return text


def _lead_row(connection, lead_id: int):
    from .store import Store

    return connection.execute(
        Store._LEAD_SELECT + "WHERE l.lead_id = ?", (lead_id,)
    ).fetchone()


def _decision_row(connection, lead_id: int, content_id: int):
    return connection.execute(
        "SELECT decision, scope, actor, batch_id, content_revision, decision_ref FROM decisions "
        "WHERE lead_id = ? AND content_id = ?",
        (lead_id, content_id),
    ).fetchone()


def _content_row(connection, content_id: int):
    return connection.execute(
        "SELECT content_id, source_id, revision, content_hash, text, city, extended_json "
        "FROM contents WHERE content_id = ?",
        (content_id,),
    ).fetchone()


def _authorization_row(connection, authorization_id: str):
    return connection.execute(
        "SELECT * FROM authorizations WHERE authorization_id = ?", (authorization_id,)
    ).fetchone()


def _owned_task(connection, table: str, lead_id: int, content_id: int, target: str):
    return connection.execute(
        "SELECT * FROM %s WHERE lead_id = ? AND content_id = ? AND target = ?" % table,
        (lead_id, content_id, target),
    ).fetchone()


def _delivery_exists(connection, lead_id: int, content_id: int, target: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM deliveries WHERE lead_id = ? AND content_id = ? AND target = ?",
        (lead_id, content_id, target),
    ).fetchone()
    return row is not None


def _payload_hash(content) -> str:
    return content["content_hash"]


def material_hash(content) -> str | None:
    """Recompute the digest of the stored payload: text, city and extended blob.

    The column value is only a claim about the row. Recomputing from the material
    is what makes an in-place edit of ``contents.text`` (or city, or the extended
    blob) a payload change instead of a silent re-send of different content.

    A row whose material cannot be re-serialized yields ``None``, which never
    equals a stored hash, so a corrupt row fails closed instead of raising.
    """
    try:
        return content_hash(
            content["text"], content["city"], json.loads(content["extended_json"])
        )
    except (TypeError, ValueError):
        return None


def _validate_target_scope(scope: str, target: str) -> str:
    """Refuse an unknown queue and return the normalized target."""
    if scope not in AUTHORIZATION_SCOPES:
        raise AuthorizationInvalid("authorization_scope_invalid")
    return _required_text(target, "target")


def _queue_task(connection, store, authorization, *, message_id, batch_id):
    """Create or reuse the one outbound task for this lead/content/target."""
    scope = authorization["scope"]
    if scope == IM_CARD:
        table = "delivery_tasks"
        if message_id is None:
            message_id = "MSG-%s" % authorization["authorization_id"]
        if batch_id is None:
            decision = _decision_row(
                connection, authorization["lead_id"], authorization["content_id"]
            )
            candidate = decision["batch_id"] if decision is not None else None
            if candidate and store.batch_belongs_to_lead(
                candidate,
                authorization["lead_id"],
                authorization["content_id"],
                connection=connection,
            ):
                batch_id = candidate
            else:
                batch_id = store.matching_batch_for_lead(
                    authorization["lead_id"],
                    authorization["content_id"],
                    connection=connection,
                )
    elif scope == WRITE_TABLE_ONLY:
        table = "table_outbox"
    else:
        # A scope this module does not own must never fall through into a queue.
        raise AuthorizationInvalid("authorization_scope_invalid")
    existing = _owned_task(
        connection,
        table,
        authorization["lead_id"],
        authorization["content_id"],
        authorization["target"],
    )
    if existing is not None:
        if existing["authorization_id"] != authorization["authorization_id"]:
            raise DeliveryRefused("task_owned_by_another_authorization")
        return existing
    extra_columns = ""
    extra_values: tuple = ()
    if table == "delivery_tasks":
        extra_columns = (
            ", message_id, batch_id, card_material_hash, verification_json, "
            "verify_confirmed"
        )
        extra_values = (
            message_id,
            batch_id,
            authorization["card_material_hash"]
            if "card_material_hash" in authorization.keys()
            else None,
            authorization["verification_json"]
            if "verification_json" in authorization.keys()
            else None,
            authorization["verify_confirmed"]
            if "verify_confirmed" in authorization.keys()
            else None,
        )
    placeholders = ", ?" * len(extra_values)
    cursor = connection.execute(
        "INSERT INTO %s(workspace_id, client_id, lead_id, content_id, content_revision, "
        "authorization_id, payload_hash, scope, target, status, created_at, updated_at%s) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?%s)"
        % (table, extra_columns, placeholders),
        (
            authorization["workspace_id"],
            authorization["client_id"],
            authorization["lead_id"],
            authorization["content_id"],
            authorization["content_revision"],
            authorization["authorization_id"],
            authorization["payload_hash"],
            authorization["scope"],
            authorization["target"],
            now(),
            now(),
            *extra_values,
        ),
    )
    key = "delivery_task_id" if table == "delivery_tasks" else "outbox_id"
    return connection.execute(
        "SELECT * FROM %s WHERE %s = ?" % (table, key), (cursor.lastrowid,)
    ).fetchone()


def _authorize_in_transaction(
    connection,
    store,
    *,
    lead_id: int,
    content_id: int,
    content_revision: str,
    workspace_id: str,
    client_id: str,
    scope: str,
    target: str,
    payload_hash: str,
    actor: str,
    authorization_id: str | None,
    batch_id: str | None,
    message_id: str | None,
    card_material_hash: str | None = None,
    verification_json: str | None = None,
    verify_confirmed: bool | None = None,
) -> dict:
    """Validate and persist one authorization; called inside the caller's transaction."""
    require_human(actor)
    target = _validate_target_scope(scope, target)
    lead = _lead_row(connection, lead_id)
    if lead is None:
        raise AuthorizationInvalid("lead_missing")
    if lead["content_id"] != content_id:
        raise AuthorizationInvalid("content_revision_stale")
    if lead["workspace_id"] != workspace_id:
        raise AuthorizationInvalid("workspace_mismatch")
    if lead["client"] != client_id or store.context.client != client_id:
        raise AuthorizationInvalid("client_mismatch")
    label = revision_label(content_revision)
    if label != "rev-%d" % int(lead["revision"]):
        raise AuthorizationInvalid("content_revision_stale")
    content = _content_row(connection, content_id)
    if content is None:
        raise AuthorizationInvalid("content_missing")
    if payload_hash != _payload_hash(content) or material_hash(content) != payload_hash:
        raise AuthorizationInvalid("payload_hash_mismatch")
    decision = _decision_row(connection, lead_id, content_id)
    if (
        decision is None
        or decision["decision"] != "pass"
        or decision["actor"] != HUMAN
    ):
        raise HumanApprovalRequired("human_pass_required")
    if _delivery_exists(connection, lead_id, content_id, target):
        raise DeliveryRefused("already_delivered")
    chosen = authorization_id or ("auth-%s" % uuid.uuid4().hex)
    existing = _authorization_row(connection, chosen)
    if existing is not None:
        same = (
            existing["lead_id"] == lead_id
            and existing["content_id"] == content_id
            and existing["content_revision"] == label
            and existing["workspace_id"] == workspace_id
            and existing["client_id"] == client_id
            and existing["scope"] == scope
            and existing["target"] == target
            and existing["payload_hash"] == payload_hash
            and existing["actor"] == HUMAN
            and (
                card_material_hash is None
                or (
                    "card_material_hash" in existing.keys()
                    and existing["card_material_hash"] == card_material_hash
                )
            )
        )
        if not same:
            raise AuthorizationInvalid("authorization_conflict")
        if existing["revoked_at"] is not None:
            raise AuthorizationInvalid("authorization_revoked")
        authorization = existing
    else:
        connection.execute(
            "INSERT INTO authorizations(authorization_id, workspace_id, client_id, lead_id, "
            "content_id, content_revision, payload_hash, scope, target, actor, batch_id, "
            "message_id, created_at, card_material_hash, verification_json, verify_confirmed) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                chosen,
                workspace_id,
                client_id,
                lead_id,
                content_id,
                label,
                payload_hash,
                scope,
                target,
                HUMAN,
                batch_id,
                message_id,
                now(),
                card_material_hash,
                verification_json,
                1 if verify_confirmed else (0 if verify_confirmed is False else None),
            ),
        )
        authorization = _authorization_row(connection, chosen)
    task = _queue_task(
        connection,
        store,
        authorization,
        message_id=message_id,
        batch_id=batch_id,
    )
    result = {
        "authorization_id": authorization["authorization_id"],
        "workspace_id": authorization["workspace_id"],
        "client_id": authorization["client_id"],
        "lead_id": authorization["lead_id"],
        "content_id": authorization["content_id"],
        "content_revision": authorization["content_revision"],
        "payload_hash": authorization["payload_hash"],
        "scope": authorization["scope"],
        "target": authorization["target"],
        "actor": authorization["actor"],
        "status": "authorized",
        "queue": "im_card" if scope == IM_CARD else "table",
        "task_id": int(
            task["delivery_task_id"] if scope == IM_CARD else task["outbox_id"]
        ),
        "task_ref": (
            "task-%d" % int(task["delivery_task_id"])
            if scope == IM_CARD
            else "table-%d" % int(task["outbox_id"])
        ),
        "card_material_hash": authorization["card_material_hash"]
        if "card_material_hash" in authorization.keys()
        else card_material_hash,
        "verify_confirmed": bool(
            authorization["verify_confirmed"]
            if "verify_confirmed" in authorization.keys()
            else verify_confirmed
        ),
    }
    if scope == IM_CARD:
        result["message_id"] = task["message_id"]
        result["batch_id"] = task["batch_id"]
    return result


def authorize_delivery(
    store,
    *,
    actor: str | None = None,
    scope: str,
    target: str,
    lead_id: int | None = None,
    content_id: int | None = None,
    content_revision=None,
    workspace_id: str | None = None,
    client_id: str | None = None,
    payload_hash: str | None = None,
    authorization_id: str | None = None,
    batch_id: str | None = None,
    message_id: str | None = None,
    explicit: bool = True,
    approved=None,
    confirmation_id: str | None = None,
    card_material_hash: str | None = None,
    verification: dict | None = None,
    verify_confirmed: bool | None = None,
) -> dict:
    """Create the only record that may permit a send, in one transaction."""
    require_human(actor, approved=approved)
    if explicit is not True:
        raise AuthorizationInvalid("explicit_human_authorization_required")
    target = _validate_target_scope(scope, target)
    if lead_id is None:
        raise AuthorizationInvalid("lead_missing")
    verification_json = (
        json.dumps(verification, ensure_ascii=False, sort_keys=True)
        if isinstance(verification, dict)
        else None
    )
    with store._transaction() as connection:
        lead = _lead_row(connection, int(lead_id))
        if lead is None:
            raise AuthorizationInvalid("lead_missing")
        if content_id is None:
            content_id = int(lead["content_id"])
        content_id = int(content_id)
        if content_revision is None:
            content_revision = revision_label(int(lead["revision"]))
        if workspace_id is not None and workspace_id not in (
            lead["workspace_id"],
            store.context.workspace,
        ):
            raise AuthorizationInvalid("workspace_mismatch")
        if client_id is not None and client_id != store.context.client:
            raise AuthorizationInvalid("client_mismatch")
        chosen_workspace = lead["workspace_id"]
        chosen_client = store.context.client
        content = _content_row(connection, content_id)
        if content is None:
            raise AuthorizationInvalid("content_missing")
        chosen_hash = payload_hash or _payload_hash(content)
        result = _authorize_in_transaction(
            connection,
            store,
            lead_id=int(lead_id),
            content_id=content_id,
            content_revision=content_revision,
            workspace_id=chosen_workspace,
            client_id=chosen_client,
            scope=scope,
            target=target,
            payload_hash=chosen_hash,
            actor=actor,
            authorization_id=authorization_id,
            batch_id=batch_id,
            message_id=message_id,
            card_material_hash=card_material_hash,
            verification_json=verification_json,
            verify_confirmed=verify_confirmed,
        )
        if confirmation_id is not None:
            row = connection.execute(
                "SELECT * FROM confirmations WHERE confirmation_id = ?", (confirmation_id,)
            ).fetchone()
            if row is None:
                raise AuthorizationInvalid("confirmation_missing")
            if (
                row["lead_id"] != result["lead_id"]
                or row["content_id"] != result["content_id"]
                or row["target"] != result["target"]
                or row["scope"] != result["scope"]
            ):
                raise AuthorizationInvalid("confirmation_mismatch")
            connection.execute(
                "UPDATE confirmations SET status = 'authorized' WHERE confirmation_id = ?",
                (confirmation_id,),
            )
            result["confirmation_id"] = confirmation_id
        return result


def request_confirmation(
    store,
    *,
    lead_id: int,
    scope: str,
    target: str,
    actor: str = "agent",
    content_id: int | None = None,
    content_revision=None,
    payload_hash: str | None = None,
    confirmation_id: str | None = None,
    workspace_id: str | None = None,
    client_id: str | None = None,
) -> dict:
    """An agent's pending request; it never creates an authorization or a card."""
    target = _validate_target_scope(scope, target)
    with store._transaction() as connection:
        lead = _lead_row(connection, int(lead_id))
        if lead is None:
            raise AuthorizationInvalid("lead_missing")
        chosen_content = int(content_id if content_id is not None else lead["content_id"])
        content = _content_row(connection, chosen_content)
        if content is None:
            raise AuthorizationInvalid("content_missing")
        label = revision_label(
            content_revision if content_revision is not None else int(content["revision"])
        )
        chosen_hash = payload_hash or _payload_hash(content)
        if chosen_hash != _payload_hash(content):
            raise AuthorizationInvalid("payload_hash_mismatch")
        if workspace_id is not None and workspace_id not in (
            lead["workspace_id"],
            store.context.workspace,
        ):
            raise AuthorizationInvalid("workspace_mismatch")
        if client_id is not None and client_id != store.context.client:
            raise AuthorizationInvalid("client_mismatch")
        chosen_workspace = lead["workspace_id"]
        chosen_client = store.context.client
        chosen = confirmation_id or ("confirm-%s" % uuid.uuid4().hex)
        existing = connection.execute(
            "SELECT * FROM confirmations WHERE confirmation_id = ?", (chosen,)
        ).fetchone()
        if existing is not None:
            same = (
                existing["lead_id"] == int(lead_id)
                and existing["content_id"] == chosen_content
                and existing["scope"] == scope
                and existing["target"] == target
                and existing["content_revision"] == label
                and existing["payload_hash"] == chosen_hash
            )
            if not same:
                raise AuthorizationInvalid("confirmation_conflict")
            return {**dict(existing), "created": False}
        document = {
            "confirmation_id": chosen,
            "workspace_id": chosen_workspace,
            "client_id": chosen_client,
            "lead_id": int(lead_id),
            "content_id": chosen_content,
            "content_revision": label,
            "payload_hash": chosen_hash,
            "scope": scope,
            "target": target,
            "status": "pending",
            "requested_by": actor,
        }
        connection.execute(
            "INSERT INTO confirmations(confirmation_id, workspace_id, client_id, lead_id, "
            "content_id, content_revision, payload_hash, scope, target, status, requested_by, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (
                chosen,
                document["workspace_id"],
                document["client_id"],
                document["lead_id"],
                document["content_id"],
                document["content_revision"],
                document["payload_hash"],
                document["scope"],
                document["target"],
                actor,
                now(),
            ),
        )
        return {**document, "created": True}


def _claim_and_validate(
    store,
    task_ref,
    *,
    sender_id: str,
    target_override: str | None,
    payload_hash_override: str | None,
    card_copy_fn=None,
    expected_card_material_hash: str | None = None,
) -> dict:
    with store._transaction() as connection:
        task = store.delivery_task_row(task_ref)
        if task is None:
            raise DeliveryRefused("task_missing")
        if task["status"] not in QUEUEABLE_STATUSES:
            return {"claimed": False, "task": task, "reason": task["status"]}
        cursor = connection.execute(
            "UPDATE delivery_tasks SET status = 'sending', sender_id = ?, "
            "attempts = attempts + 1, updated_at = ? "
            "WHERE delivery_task_id = ? AND status IN ('pending', 'failed')",
            (sender_id, now(), task["delivery_task_id"]),
        )
        if cursor.rowcount != 1:
            current = store.delivery_task_row(task_ref)
            return {"claimed": False, "task": current, "reason": "already_claimed"}
        task = store.delivery_task_row(task_ref)
        try:
            lead = _lead_row(connection, task["lead_id"])
            if lead is None:
                raise DeliveryRefused("lead_missing")
            if lead["content_id"] != task["content_id"]:
                raise DeliveryRefused("content_revision_changed")
            if lead["workspace_id"] != task["workspace_id"]:
                raise DeliveryRefused("workspace_mismatch")
            if lead["client"] != store.context.client:
                raise DeliveryRefused("client_mismatch")
            if task["client_id"] != store.context.client:
                raise DeliveryRefused("client_mismatch")
            if target_override is not None and target_override != task["target"]:
                raise DeliveryRefused("target_changed")
            if payload_hash_override is not None and payload_hash_override != task["payload_hash"]:
                raise DeliveryRefused("payload_hash_changed")
            authorization = _authorization_row(connection, task["authorization_id"])
            if authorization is None:
                raise DeliveryRefused("authorization_missing")
            if authorization["revoked_at"] is not None:
                raise DeliveryRefused("authorization_revoked")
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
                if authorization[field] != task[field]:
                    raise DeliveryRefused("authorization_mismatch")
            if authorization["actor"] != HUMAN:
                raise DeliveryRefused("authorization_not_human")
            if authorization["scope"] != IM_CARD:
                raise DeliveryRefused("authorization_scope_mismatch")
            decision = _decision_row(connection, task["lead_id"], task["content_id"])
            if (
                decision is None
                or decision["decision"] != "pass"
                or decision["actor"] != HUMAN
            ):
                raise DeliveryRefused("human_pass_missing")
            content = _content_row(connection, task["content_id"])
            if content is None:
                raise DeliveryRefused("content_missing")
            if (
                content["content_hash"] != authorization["payload_hash"]
                or material_hash(content) != authorization["payload_hash"]
            ):
                raise DeliveryRefused("payload_hash_mismatch")
            if _delivery_exists(
                connection, task["lead_id"], task["content_id"], task["target"]
            ):
                raise DeliveryRefused("already_delivered")
            lead_doc = store._lead_document(lead)
            try:
                if callable(card_copy_fn):
                    card_copy = card_copy_fn(store, lead_doc)
                else:
                    from .card_copy import card_for_delivery

                    card_copy = card_for_delivery(
                        store,
                        lead_doc,
                        context=store.context,
                        allow_llm=False,
                    )
                from .card_copy import card_material_hash, verify_card_material_hash

                if not isinstance(card_copy, dict) or not verify_card_material_hash(
                    card_copy
                ):
                    raise DeliveryRefused("card_material_changed")
            except DeliveryRefused:
                raise
            except Exception:
                raise DeliveryRefused("card_copy_failed") from None
            chosen_card_hash = card_copy.get("material_hash")
            declared_hash = expected_card_material_hash or task.get(
                "card_material_hash"
            )
            if (
                not declared_hash
                and "card_material_hash" in authorization.keys()
            ):
                declared_hash = authorization["card_material_hash"]
            if declared_hash and declared_hash != chosen_card_hash:
                raise DeliveryRefused("card_material_changed")
            if (
                card_material_hash(card_copy)
                != card_copy.get("material_hash")
            ):
                raise DeliveryRefused("card_material_changed")
            payload = {
                "object_key": lead_doc["object_key"],
                "lead_ref": lead["code"],
                "lead_code": lead["code"],
                "workspace_id": store.context.workspace,
                "client_id": store.context.client,
                "delivery_task_id": int(task["delivery_task_id"]),
                "task_ref": "task-%d" % int(task["delivery_task_id"]),
                "delivery_id": "task-%d" % int(task["delivery_task_id"]),
                "batch_id": task["batch_id"]
                or store.matching_batch_for_lead(
                    task["lead_id"], task["content_id"], connection=connection
                ),
                "object_type": lead["object_type"],
                "platform": lead["platform"],
                "quote": content["text"],
                "source_url": lead_doc["source_url"],
                "parent_source_url": lead_doc["parent_source_url"],
                "comment_locator": lead_doc["comment_locator"],
                "content_revision": task["content_revision"],
                "payload_hash": task["payload_hash"],
                "target": task["target"],
                "message_id": task["message_id"],
                "authorization_id": task["authorization_id"],
                "card_copy": card_copy,
                "card_material_hash": chosen_card_hash,
            }
            return {"claimed": True, "task": task, "payload": payload}
        except DeliveryRefused as refusal:
            connection.execute(
                "UPDATE delivery_tasks SET status = 'blocked', last_error = ?, updated_at = ? "
                "WHERE delivery_task_id = ?",
                (str(refusal), now(), task["delivery_task_id"]),
            )
            return {"claimed": True, "blocked": True, "reason": str(refusal), "task": task}


def _record_success(store, task: dict, outcome: SinkResult) -> dict:
    with store._transaction() as connection:
        existing = connection.execute(
            "SELECT * FROM deliveries WHERE lead_id = ? AND content_id = ? AND target = ? "
            "ORDER BY delivery_id LIMIT 1",
            (task["lead_id"], task["content_id"], task["target"]),
        ).fetchone()
        if existing is not None:
            connection.execute(
                "UPDATE delivery_tasks SET status = 'sent', sent_at = ?, updated_at = ? "
                "WHERE delivery_task_id = ?",
                (now(), now(), task["delivery_task_id"]),
            )
            return {
                "status": "suppressed",
                "reason": "already_delivered",
                "dispatches": 1,
                "delivery_id": existing["delivery_ref"],
                "delivery_row_id": int(existing["delivery_id"]),
                "message_id": existing["message_id"],
                "batch_id": existing["batch_id"],
                "content_revision": existing["content_revision"],
                "target": existing["target"],
            }
        cursor = connection.execute(
            "INSERT INTO deliveries(lead_id, content_id, target, delivered_at, channel, "
            "authorization_id, message_id, batch_id, content_revision, payload_hash, workspace_id, "
            "external_id, chat_id, card_snapshot_json, card_material_hash) "
            "VALUES (?, ?, ?, ?, 'im_card', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task["lead_id"],
                task["content_id"],
                task["target"],
                now(),
                task["authorization_id"],
                task["message_id"],
                task["batch_id"],
                task["content_revision"],
                task["payload_hash"],
                store.context.workspace,
                outcome.external_id,
                outcome.chat_id,
                json.dumps(task.get("card_copy"), ensure_ascii=False, sort_keys=True)
                if task.get("card_copy") is not None
                else None,
                task.get("card_material_hash"),
            ),
        )
        row_id = int(cursor.lastrowid)
        reference = "delivery-%d" % row_id
        connection.execute(
            "UPDATE deliveries SET delivery_ref = ? WHERE delivery_id = ?",
            (reference, row_id),
        )
        connection.execute(
            "UPDATE delivery_tasks SET status = 'sent', last_error = NULL, sent_at = ?, "
            "updated_at = ? WHERE delivery_task_id = ?",
            (now(), now(), task["delivery_task_id"]),
        )
        return {
            "status": "delivered",
            "delivery_id": reference,
            "delivery_row_id": row_id,
            "message_id": task["message_id"],
            "batch_id": task["batch_id"],
            "content_revision": task["content_revision"],
            "target": task["target"],
            "authorization_id": task["authorization_id"],
            "external_id": outcome.external_id,
            "dispatches": 1,
        }


def _record_outcome(
    store, task: dict, outcome: SinkResult, *, dispatched: bool
) -> dict:
    if outcome.status == SUCCESS:
        return _record_success(store, task, outcome)
    status = FAILED if outcome.status == FAILED else "needs_reconcile"
    with store._transaction() as connection:
        connection.execute(
            "UPDATE delivery_tasks SET status = ?, last_error = ?, updated_at = ? "
            "WHERE delivery_task_id = ?",
            (status, outcome.detail, now(), task["delivery_task_id"]),
        )
    return {
        "status": outcome.status,
        "reason": outcome.detail,
        "dispatches": 1 if dispatched else 0,
        "delivery_id": None,
        "target": task["target"],
        "authorization_id": task["authorization_id"],
        "retryable": outcome.status == FAILED,
    }


def claim_delivery_task(
    store,
    task_ref=None,
    *,
    task_id=None,
    sender_id: str = "operator",
) -> dict:
    """Atomically claim one outbound task; every later claimer is suppressed.

    This is the claim half of a two-phase caller only: it never calls a sink and
    performs no binding re-check. ``execute_delivery`` is the one send path, and
    it re-validates the authorization, decision and payload inside the claim
    transaction before any sink is called.
    """
    reference = task_ref if task_ref is not None else task_id
    if reference is None:
        raise DeliveryRefused("task_missing")
    with store._transaction() as connection:
        task = store.delivery_task_row(reference)
        if task is None:
            raise DeliveryRefused("task_missing")
        if task["status"] not in QUEUEABLE_STATUSES:
            return {
                "claimed": False,
                "reason": task["status"],
                "task": task,
                "task_ref": "task-%d" % int(task["delivery_task_id"]),
            }
        cursor = connection.execute(
            "UPDATE delivery_tasks SET status = 'sending', sender_id = ?, "
            "attempts = attempts + 1, updated_at = ? "
            "WHERE delivery_task_id = ? AND status IN ('pending', 'failed')",
            (sender_id, now(), task["delivery_task_id"]),
        )
        current = store.delivery_task_row(reference)
        return {
            "claimed": cursor.rowcount == 1,
            "reason": None if cursor.rowcount == 1 else (current or {}).get("status"),
            "task": current,
            "task_ref": "task-%d" % int(task["delivery_task_id"]),
        }


def execute_delivery(
    store,
    task_ref=None,
    sink=None,
    *,
    task_id=None,
    sender_id: str = "operator",
    target: str | None = None,
    payload_hash: str | None = None,
    card_copy_fn=None,
    expected_card_material_hash: str | None = None,
) -> dict:
    """Claim once, re-check all bindings, then call the sink at most once."""
    reference = task_ref if task_ref is not None else task_id
    if reference is None:
        raise DeliveryRefused("task_missing")
    if sink is None:
        raise DeliveryRefused("sink_missing")
    claim = _claim_and_validate(
        store,
        reference,
        sender_id=sender_id,
        target_override=target,
        payload_hash_override=payload_hash,
        card_copy_fn=card_copy_fn,
        expected_card_material_hash=expected_card_material_hash,
    )
    if not claim.get("claimed"):
        task = claim.get("task") or {}
        return {
            "status": "suppressed",
            "reason": claim.get("reason") or task.get("status") or "not_claimable",
            "dispatches": 0,
            "delivery_id": None,
            "target": task.get("target"),
        }
    if claim.get("blocked"):
        return {
            "status": "refused",
            "reason": claim.get("reason"),
            "dispatches": 0,
            "delivery_id": None,
            "target": claim["task"].get("target"),
        }
    task = claim["task"]
    payload = claim["payload"]
    task_for_record = {
        **task,
        "card_copy": payload.get("card_copy"),
        "card_material_hash": payload.get("card_material_hash"),
    }
    try:
        outcome = sink.deliver(payload, task["target"])
    except Exception as failure:  # an exception after dispatch is not a safe retry
        outcome = SinkResult(AMBIGUOUS, "sink_exception: %s" % type(failure).__name__)
    outcome = normalize_result(outcome)
    return _record_outcome(store, task_for_record, outcome, dispatched=True)


def revoke_authorization(
    store,
    authorization_id: str,
    *,
    actor: str = HUMAN,
    reason: str | None = None,
) -> dict:
    """Stop future sends under one authorization without rewriting history."""
    require_human(actor)
    with store._transaction() as connection:
        row = _authorization_row(connection, authorization_id)
        if row is None:
            raise AuthorizationInvalid("authorization_missing")
        if row["revoked_at"] is not None:
            return {
                "authorization_id": authorization_id,
                "status": "already_revoked",
                "revoked_at": row["revoked_at"],
                "feedback_changed": False,
                "deliveries_kept": True,
            }
        stamp = now()
        connection.execute(
            "UPDATE authorizations SET revoked_at = ?, revoked_by = ?, revoke_reason = ? "
            "WHERE authorization_id = ? AND revoked_at IS NULL",
            (stamp, actor, reason, authorization_id),
        )
        for table in ("delivery_tasks", "table_outbox"):
            connection.execute(
                "UPDATE %s SET status = 'revoked', last_error = 'authorization_revoked', "
                "updated_at = ? WHERE authorization_id = ? "
                "AND status IN ('pending', 'failed', 'needs_reconcile')" % table,
                (stamp, authorization_id),
            )
        return {
            "authorization_id": authorization_id,
            "status": "revoked",
            "revoked_at": stamp,
            "feedback_changed": False,
            "deliveries_kept": True,
        }


def delivery_counts(store) -> dict:
    connection = store._connection
    pending_push = int(
        connection.execute(
            "SELECT COUNT(*) FROM delivery_tasks WHERE status IN ('pending', 'failed', 'sending')"
        ).fetchone()[0]
    )
    table_pending = int(
        connection.execute(
            "SELECT COUNT(*) FROM table_outbox WHERE status IN ('pending', 'failed', 'sending')"
        ).fetchone()[0]
    )
    deliveries = int(connection.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0])
    cards = int(
        connection.execute(
            "SELECT COUNT(*) FROM deliveries WHERE channel = 'im_card'"
        ).fetchone()[0]
    )
    authorizations = int(
        connection.execute(
            "SELECT COUNT(*) FROM authorizations WHERE revoked_at IS NULL"
        ).fetchone()[0]
    )
    return {
        "pending_push": pending_push,
        "table_pending": table_pending,
        "outbound_tasks": pending_push + table_pending,
        "successful_deliveries": deliveries,
        "execution_cards": cards,
        "active_authorizations": authorizations,
    }
