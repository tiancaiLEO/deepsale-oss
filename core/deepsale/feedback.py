"""A/B/C/D feedback, bound to a real delivery and its original message.

``A`` means contacted, ``B`` not contacted, ``C`` not interested and ``D`` a
deal. Only ``D`` is a deal: ``A`` never contributes to the deal count. A reply
must resolve to a stored delivery plus its workspace, original message, batch
and content revision. The same reply is counted once; a later conflicting reply
updates that one row rather than creating a second posting. Revoking an
authorization is a different action and never rewrites a feedback state.
"""

from __future__ import annotations

import re
from datetime import datetime

from .errors import FeedbackInvalid, WorkspaceMismatch

REPLY_STATES = {
    "A": "contacted",
    "B": "not_contacted",
    "C": "not_interested",
    "D": "deal",
}
STATE_REPLIES = {state: reply for reply, state in REPLY_STATES.items()}

# A negated deal is not a deal. The negation has to sit directly on the deal
# word ("未成交") so an unrelated word such as "未来" never silently turns a
# neutral reply into a rejection either.
_NEGATED_DEAL_ZH = re.compile(
    r"(?:尚未|还没有|还没|没有|未(?!来)|没|无|不)\s*(?:成单|成交|签单|签约)"
)
_NEGATED_WORDS = frozenset({"no", "not", "never", "nope", "without"})
_DEAL_WORDS = frozenset({"deal", "deals"})

_PHRASES = (
    ("还没联系", "B"),
    ("没有联系", "B"),
    ("未联系", "B"),
    ("没联系", "B"),
    ("未触达", "B"),
    ("not contacted", "B"),
    ("not_contacted", "B"),
    ("已联系", "A"),
    ("联系过了", "A"),
    ("联系上", "A"),
    ("已触达", "A"),
    ("已沟通", "A"),
    ("contacted", "A"),
    ("不感兴趣", "C"),
    ("没兴趣", "C"),
    ("不考虑", "C"),
    ("不需要", "C"),
    ("not interested", "C"),
    ("not_interested", "C"),
    ("已成单", "D"),
    ("已成交", "D"),
    ("成交", "D"),
    ("成单", "D"),
    ("签单", "D"),
    ("已签约", "D"),
    ("deal", "D"),
)


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _negated_deal(text: str) -> bool:
    """True when the reply says a deal did *not* happen."""
    if _NEGATED_DEAL_ZH.search(text):
        return True
    words = [word for word in re.split(r"[^a-z0-9]+", text) if word]
    for index, word in enumerate(words):
        if word in _DEAL_WORDS and _NEGATED_WORDS.intersection(
            words[max(0, index - 2) : index]
        ):
            return True
    return False


def parse_feedback(reply) -> dict:
    """Map one human reply to the documented four states, or refuse it."""
    if not isinstance(reply, str) or not reply.strip():
        raise FeedbackInvalid("reply_missing")
    text = reply.strip().casefold()
    if text in REPLY_STATES:
        return {"reply": text.upper(), "state": REPLY_STATES[text.upper()]}
    if text.upper() in REPLY_STATES:
        return {"reply": text.upper(), "state": REPLY_STATES[text.upper()]}
    if _negated_deal(text):
        raise FeedbackInvalid("negated_deal_reply")
    for phrase, letter in _PHRASES:
        if phrase in text:
            return {"reply": letter, "state": REPLY_STATES[letter]}
    raise FeedbackInvalid("unsupported_feedback_reply")


def _revision(value) -> str:
    if isinstance(value, bool):
        raise FeedbackInvalid("content_revision_invalid")
    if isinstance(value, int) and value >= 1:
        return "rev-%d" % value
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("rev-"):
            text = text[4:]
        if text.isdigit() and int(text) >= 1:
            return "rev-%d" % int(text)
    raise FeedbackInvalid("content_revision_invalid")


def _delivery(store, delivery_id):
    connection = store._connection
    if isinstance(delivery_id, int) and not isinstance(delivery_id, bool):
        return connection.execute(
            "SELECT d.*, l.task_id, l.client, t.workspace_id, "
            "t.workspace_id AS task_workspace FROM deliveries d "
            "JOIN leads l ON l.lead_id = d.lead_id "
            "JOIN tasks t ON t.task_id = l.task_id WHERE d.delivery_id = ?",
            (delivery_id,),
        ).fetchone()
    if isinstance(delivery_id, str):
        text = delivery_id.strip()
        if text.startswith("delivery-") and text[9:].isdigit():
            return connection.execute(
                "SELECT d.*, l.task_id, l.client, t.workspace_id, "
                "t.workspace_id AS task_workspace FROM deliveries d "
                "JOIN leads l ON l.lead_id = d.lead_id "
                "JOIN tasks t ON t.task_id = l.task_id WHERE d.delivery_ref = ?",
                (text,),
            ).fetchone()
        if text.isdigit():
            return connection.execute(
                "SELECT d.*, l.task_id, l.client, t.workspace_id, "
                "t.workspace_id AS task_workspace FROM deliveries d "
                "JOIN leads l ON l.lead_id = d.lead_id "
                "JOIN tasks t ON t.task_id = l.task_id WHERE d.delivery_id = ?",
                (int(text),),
            ).fetchone()
    return None


def record_feedback(
    store,
    *,
    delivery_id,
    reply,
    workspace_id: str | None = None,
    original_message_id: str | None = None,
    batch_id: str | None = None,
    content_revision=None,
    client_id: str | None = None,
    operator_id: str | None = None,
    event_id: str | None = None,
    source: str = "sidebar",
    allowed_operators=None,
) -> dict:
    """Record one reply against one delivered message; repeats are idempotent."""
    parsed = parse_feedback(reply)
    if allowed_operators is not None:
        if not isinstance(allowed_operators, (list, tuple)):
            raise FeedbackInvalid("allowed_operators_invalid")
        allowed_list = []
        for item in allowed_operators:
            if not isinstance(item, str) or not item.strip():
                raise FeedbackInvalid("allowed_operators_invalid")
            allowed_list.append(item.strip())
        if allowed_list and (not isinstance(operator_id, str) or operator_id not in allowed_list):
            raise FeedbackInvalid("operator_not_allowed")
    if operator_id is not None:
        if not isinstance(operator_id, str) or not operator_id.strip():
            raise FeedbackInvalid("operator_id_invalid")
        operator_id = operator_id.strip()
        if any(ord(character) < 32 for character in operator_id):
            raise FeedbackInvalid("operator_id_invalid")
    if event_id is not None:
        if (
            not isinstance(event_id, str)
            or not event_id.strip()
            or len(event_id.strip()) > 128
            or any(ord(character) < 32 for character in event_id)
        ):
            raise FeedbackInvalid("event_id_invalid")
        event_id = event_id.strip()
    chosen_source = (
        source.strip() if isinstance(source, str) and source.strip() else "sidebar"
    )[:64]
    if client_id is not None and client_id != store.context.client:
        raise WorkspaceMismatch("client_does_not_own_this_workspace")
    delivery = _delivery(store, delivery_id)
    if delivery is None:
        raise FeedbackInvalid("delivery_missing")
    if delivery["client"] != store.context.client:
        raise WorkspaceMismatch("delivery_belongs_to_another_client")
    workspace_aliases = {
        delivery["workspace_id"],
        store.context.workspace,
        store.context.client,
        str(store.context.workspace).rsplit("/", 1)[-1],
    }
    if "task_workspace" in delivery.keys() and delivery["task_workspace"]:
        workspace_aliases.add(delivery["task_workspace"])
    if workspace_id is not None and workspace_id not in workspace_aliases:
        raise WorkspaceMismatch("delivery_belongs_to_another_workspace")
    message = original_message_id or delivery["message_id"]
    if not message:
        raise FeedbackInvalid("original_message_required")
    if (
        original_message_id is not None
        and delivery["message_id"] is not None
        and original_message_id != delivery["message_id"]
    ):
        raise FeedbackInvalid("message_attribution_mismatch")
    chosen_batch = batch_id or delivery["batch_id"]
    if not chosen_batch:
        raise FeedbackInvalid("batch_attribution_required")
    if batch_id is not None and delivery["batch_id"] is not None and batch_id != delivery["batch_id"]:
        raise FeedbackInvalid("batch_attribution_mismatch")
    chosen_revision = _revision(
        content_revision if content_revision is not None else delivery["content_revision"]
    )
    if (
        delivery["content_revision"] is not None
        and chosen_revision != delivery["content_revision"]
    ):
        raise FeedbackInvalid("revision_attribution_mismatch")
    reference = delivery["delivery_ref"] or ("delivery-%d" % int(delivery["delivery_id"]))
    identity = "|".join(
        (
            delivery["workspace_id"],
            reference,
            message,
            chosen_batch,
            chosen_revision,
        )
    )
    with store._transaction() as connection:
        if event_id is not None:
            processed = connection.execute(
                "SELECT event_id, workspace_id, delivery_ref FROM feedback_callback_events "
                "WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if processed is not None:
                if (
                    processed["workspace_id"] not in workspace_aliases
                    or processed["delivery_ref"] != reference
                ):
                    raise FeedbackInvalid("event_id_conflict")
                stored = connection.execute(
                    "SELECT reply, state, operator_id, updated_at "
                    "FROM feedback_events WHERE identity_key = ?",
                    (identity,),
                ).fetchone()
                if stored is None:
                    stored = connection.execute(
                        "SELECT reply, state, operator_id, updated_at "
                        "FROM feedback_events WHERE delivery_ref = ? "
                        "AND workspace_id = ? ORDER BY event_id DESC LIMIT 1",
                        (reference, processed["workspace_id"]),
                    ).fetchone()
                if stored is None:
                    raise FeedbackInvalid("event_id_conflict")
                return {
                    "recorded": False,
                    "duplicate": True,
                    "delivery_id": reference,
                    "reply": stored["reply"],
                    "state": stored["state"],
                    "operator_id": stored["operator_id"],
                    "updated_at": stored["updated_at"],
                    "event_id": event_id,
                    "duplicate_event": True,
                    "feedback_rows": int(
                        connection.execute(
                            "SELECT COUNT(*) FROM feedback_events"
                        ).fetchone()[0]
                    ),
                }
        existing = connection.execute(
            "SELECT * FROM feedback_events WHERE identity_key = ?", (identity,)
        ).fetchone()
        if existing is not None:
            if existing["state"] == parsed["state"]:
                if event_id is not None:
                    connection.execute(
                        "INSERT OR IGNORE INTO feedback_callback_events("
                        "event_id, workspace_id, delivery_ref, processed_at) "
                        "VALUES (?, ?, ?, ?)",
                        (event_id, delivery["workspace_id"], reference, now()),
                    )
                return {
                    "recorded": False,
                    "duplicate": True,
                    "delivery_id": reference,
                    "reply": existing["reply"],
                    "state": existing["state"],
                    "operator_id": existing["operator_id"],
                    "updated_at": existing["updated_at"],
                    "event_id": event_id,
                    "feedback_rows": int(
                        connection.execute("SELECT COUNT(*) FROM feedback_events").fetchone()[0]
                    ),
                }
            connection.execute(
                "UPDATE feedback_events SET reply = ?, state = ?, updated_at = ?, "
                "operator_id = ?, source = COALESCE(?, source), last_event_id = ? "
                "WHERE identity_key = ?",
                (
                    parsed["reply"],
                    parsed["state"],
                    now(),
                    operator_id,
                    chosen_source,
                    event_id,
                    identity,
                ),
            )
            if event_id is not None:
                connection.execute(
                    "INSERT OR IGNORE INTO feedback_callback_events("
                    "event_id, workspace_id, delivery_ref, processed_at) "
                    "VALUES (?, ?, ?, ?)",
                    (event_id, delivery["workspace_id"], reference, now()),
                )
            return {
                "recorded": True,
                "duplicate": False,
                "updated": True,
                "delivery_id": reference,
                "reply": parsed["reply"],
                "state": parsed["state"],
                "operator_id": operator_id,
                "source": chosen_source,
                "event_id": event_id,
            }
        connection.execute(
            "INSERT INTO feedback_events(identity_key, workspace_id, client_id, delivery_ref, "
            "delivery_row_id, original_message_id, batch_id, content_revision, reply, state, "
            "recorded_at, updated_at, operator_id, source, last_event_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                identity,
                delivery["workspace_id"],
                store.context.client,
                reference,
                int(delivery["delivery_id"]),
                message,
                chosen_batch,
                chosen_revision,
                parsed["reply"],
                parsed["state"],
                now(),
                now(),
                operator_id,
                chosen_source,
                event_id,
            ),
        )
        if event_id is not None:
            connection.execute(
                "INSERT OR IGNORE INTO feedback_callback_events("
                "event_id, workspace_id, delivery_ref, processed_at) "
                "VALUES (?, ?, ?, ?)",
                (event_id, delivery["workspace_id"], reference, now()),
            )
        return {
            "recorded": True,
            "duplicate": False,
            "delivery_id": reference,
            "reply": parsed["reply"],
            "state": parsed["state"],
            "operator_id": operator_id,
            "source": chosen_source,
            "event_id": event_id,
        }


def feedback_summary(store) -> dict:
    """The one funnel used by list, conversation, CLI and reports."""
    rows = store._connection.execute(
        "SELECT state, COUNT(*) AS total FROM feedback_events GROUP BY state"
    ).fetchall()
    counts = {state: 0 for state in REPLY_STATES.values()}
    for row in rows:
        counts[row["state"]] = int(row["total"])
    counts["feedback_rows"] = sum(counts[state] for state in REPLY_STATES.values())
    counts["deals"] = counts["deal"]
    counts["deal_reply"] = "D"
    counts["deal_counts_on"] = "D"
    counts["contacted_reply"] = "A"
    counts["a_counts_as_deal"] = False
    return counts


def funnel(store) -> dict:
    """Consultation alias: the same A/D counters used by every surface."""
    summary = feedback_summary(store)
    return {
        "contacted": summary["contacted"],
        "deals": summary["deals"],
        "not_contacted": summary["not_contacted"],
        "not_interested": summary["not_interested"],
        "deal_counts_on": "D",
        "a_counts_as_deal": False,
    }


def feedback_for_delivery(store, delivery_id) -> dict | None:
    delivery = _delivery(store, delivery_id)
    if delivery is None:
        return None
    reference = delivery["delivery_ref"] or ("delivery-%d" % int(delivery["delivery_id"]))
    row = store._connection.execute(
        "SELECT * FROM feedback_events WHERE delivery_ref = ? ORDER BY event_id LIMIT 1",
        (reference,),
    ).fetchone()
    return dict(row) if row is not None else None
