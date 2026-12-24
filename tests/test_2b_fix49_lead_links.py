"""Phase 2B Fix 49: one lead link maps to its own source, comments stay separate.

Xiaohongshu has no verified web permalink for a single comment. The frozen
P2B contract still keeps every comment as an independent lead, so the read
layer exposes the parent post URL as ``parent_source_url`` context plus a
``comment_locator`` instead of repeating the parent URL as the comment's
``source_url``. Stored rows, decisions and deliveries are left untouched.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from c_harness import DESIGN_PACK, ingest, open_store, open_workspace, write_pack
from d_harness import CMT1, POST1, alpha, batch, custom_task, lead
from deepsale.adapters.xiaohongshu import (
    build_comment_records,
    build_post_record,
    canonical_note_url,
    note_deliverable_url,
)
from deepsale.delivery import authorize_delivery, execute_delivery
from deepsale.export import export_both
from deepsale.models import resolve_lead_links
from deepsale.review import ReviewChannel
from deepsale.service import _delivery_preview
from deepsale.sinks import SUCCESS, SinkResult
from deepsale.stats import lead_list
from deepsale.store import Store

NOTE_A = "a" * 24
NOTE_B = "b" * 24
COMMENT_A1 = "c1" * 12
COMMENT_A2 = "c2" * 12
COMMENT_B1 = "c3" * 12
AUTHOR_A = "g" * 24
TOKEN_A = "SYNTHETIC49_XSEC_NOTE_A"
TOKEN_B = "SYNTHETIC49_XSEC_NOTE_B"


def _post_key(note_id: str) -> str:
    return "xiaohongshu|post|%s" % note_id


def _comment_key(note_id: str, comment_id: str) -> str:
    return "xiaohongshu|comment|%s:%s" % (note_id, comment_id)


def _expected_locator(note_id: str, comment_id: str) -> dict:
    stable = "%s:%s" % (note_id, comment_id)
    return {
        "parent_stable_source_id": note_id,
        "comment_id": comment_id,
        "stable_source_id": stable,
    }


def _records() -> list[dict]:
    records: list[dict] = []
    specs = (
        (
            NOTE_A,
            "求推荐包装设计团队",
            "自有品牌需要包装设计外包",
            TOKEN_A,
            (
                (COMMENT_A1, "同求，我们也需要包装设计外包"),
                (COMMENT_A2, "我们也需要包装设计外包，求推荐"),
            ),
        ),
        (
            NOTE_B,
            "找设计团队做包装",
            "想找靠谱的包装设计公司",
            TOKEN_B,
            ((COMMENT_B1, "同求包装设计外包"),),
        ),
    )
    for note_id, title, body, token, comments in specs:
        note = {
            "note_id": note_id,
            "title": title,
            "body": body,
            "author_id": AUTHOR_A,
            "author_display": "帖子作者",
            "published_at": "2026-12-12T10:00:00+08:00",
        }
        post = build_post_record(
            "sim-xhs-a",
            note,
            collected_at="2026-12-13T08:05:00+08:00",
            source_url=note_deliverable_url(note_id, token),
        )
        records.append(post)
        records.extend(
            build_comment_records(
                "sim-xhs-a",
                note_id,
                [
                    {
                        "comment_id": comment_id,
                        "content": content,
                        "user_id": "u" * 24,
                        "nickname": "评论用户" + comment_id[-2:],
                        "time": "2026-12-12T10:30:00+08:00",
                    }
                    for comment_id, content in comments
                ],
                note_author_id=AUTHOR_A,
                collected_at="2026-12-13T08:05:00+08:00",
                source_url=post["fetch"]["source_url"],
            )
        )
    return records


def _setup(tmp_path, *, directory: str = "fix49"):
    root = tmp_path / directory
    context = open_workspace(root)
    write_pack(context, DESIGN_PACK)
    store = open_store(root)
    task = custom_task(task_id="task-fix49", workspace_id="alpha", client_id="client_alpha")
    store.bind_task(task["task_id"], task["workspace_id"])
    document = batch("batch-fix49-0001", _records())
    ingest(store, task, document)
    return root, context, store, task, document


def _csv_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class _RecordingSink:
    def __init__(self) -> None:
        self.calls: list[tuple[dict, str]] = []

    def deliver(self, payload: dict, target: str) -> SinkResult:
        self.calls.append((payload, target))
        return SinkResult(SUCCESS, external_id="fix49-card-%d" % len(self.calls))


def test_fix49_comment_leads_never_reuse_parent_as_own_source_link(tmp_path) -> None:
    root, context, store, task, document = _setup(tmp_path, directory="fix49-links")
    url_a = note_deliverable_url(NOTE_A, TOKEN_A)
    url_b = note_deliverable_url(NOTE_B, TOKEN_B)

    raw_rows = store._connection.execute(
        "SELECT s.object_type, s.stable_source_id, s.parent_stable_source_id, "
        "s.canonical_url, s.source_url FROM sources s "
        "JOIN leads l ON l.source_id = s.source_id ORDER BY l.lead_id"
    ).fetchall()
    assert len(raw_rows) == 5
    for row in raw_rows:
        if row["object_type"] == "comment":
            note_id = row["parent_stable_source_id"]
            expected_parent = note_deliverable_url(
                note_id, TOKEN_A if note_id == NOTE_A else TOKEN_B
            )
            # Legacy stored shape is preserved: the captured parent URL stays
            # context on the raw source row, not a fabricated comment URL.
            assert row["canonical_url"] == canonical_note_url(note_id)
            assert row["source_url"] == expected_parent
        else:
            assert row["canonical_url"] == canonical_note_url(row["stable_source_id"])
            assert row["source_url"] == (
                url_a if row["stable_source_id"] == NOTE_A else url_b
            )

    listed = lead_list(store, task_id=task["task_id"], limit=100)
    assert len(listed) == 5
    by_stable = {item["stable_source_id"]: item for item in listed}
    assert set(by_stable) == {
        NOTE_A,
        NOTE_B,
        "%s:%s" % (NOTE_A, COMMENT_A1),
        "%s:%s" % (NOTE_A, COMMENT_A2),
        "%s:%s" % (NOTE_B, COMMENT_B1),
    }

    for note_id, url, token in (
        (NOTE_A, url_a, TOKEN_A),
        (NOTE_B, url_b, TOKEN_B),
    ):
        post = by_stable[note_id]
        assert post["object_type"] == "post"
        assert post["source_url"] == url
        assert post["parent_source_url"] == ""
        assert post["comment_locator"] is None
        post_doc = store.lead_by_code(post["lead_code"])
        assert post_doc["canonical_url"] == canonical_note_url(note_id)
        assert post_doc["source_url"] == url
        assert token in post["source_url"]

    comment_specs = (
        (NOTE_A, COMMENT_A1, url_a),
        (NOTE_A, COMMENT_A2, url_a),
        (NOTE_B, COMMENT_B1, url_b),
    )
    for note_id, comment_id, parent_url in comment_specs:
        stable = "%s:%s" % (note_id, comment_id)
        comment = by_stable[stable]
        locator = _expected_locator(note_id, comment_id)
        assert comment["object_type"] == "comment"
        assert comment["stable_source_id"] == stable
        assert comment["parent_stable_source_id"] == note_id
        assert comment["source_url"] == ""
        assert comment["parent_source_url"] == parent_url
        assert comment["comment_locator"] == locator
        # No token leaks through anything other than the explicit parent URL.
        exposed = {
            key: value
            for key, value in comment.items()
            if key != "parent_source_url"
        }
        token = TOKEN_A if note_id == NOTE_A else TOKEN_B
        assert token not in json.dumps(exposed, ensure_ascii=False, sort_keys=True)

        resolved = store.lead_by_code(comment["lead_code"])
        assert resolved["source_url"] == ""
        assert resolved["parent_source_url"] == parent_url
        assert resolved["comment_locator"] == locator
        assert resolved["stable_source_id"] == stable
        assert resolved["parent_stable_source_id"] == note_id

    # One own link per source object: no source_url is shared by multiple
    # reviewable leads, so comments cannot masquerade as duplicate posts.
    own_links = [item["source_url"] for item in listed if item["source_url"]]
    assert len(own_links) == 2
    assert set(own_links) == {url_a, url_b}
    assert len(own_links) == len(set(own_links))

    # The shared parent URL is still available, but only as context.
    parent_links = [item["parent_source_url"] for item in listed if item["parent_source_url"]]
    assert len(parent_links) == 3
    assert set(parent_links) == {url_a, url_b}

    # Delivered payloads and previews use the same split.
    assert document["batch_id"] == "batch-fix49-0001"
    assert root.is_dir() and context.base_dir.is_dir()


def test_fix49_generic_comment_keeps_own_link_and_resolver_edges(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    comment = lead(store, task["task_id"], CMT1)
    assert post["source_url"] == "https://example.invalid/xhs/post/SRC-POST-0001"
    assert post["parent_source_url"] == ""
    assert post["comment_locator"] is None
    assert comment["object_type"] == "comment"
    assert comment["source_url"] == "https://example.invalid/xhs/comment/SRC-CMT-0001"
    assert comment["parent_source_url"] == ""
    assert comment["comment_locator"] == {
        "parent_stable_source_id": "SRC-POST-0002",
        "comment_id": "SRC-CMT-0001",
        "stable_source_id": "SRC-CMT-0001",
    }
    listed = {
        item["stable_source_id"]: item
        for item in lead_list(store, task_id=task["task_id"], limit=100)
    }
    assert listed["SRC-CMT-0001"]["source_url"] == comment["source_url"]
    assert listed["SRC-CMT-0001"]["parent_source_url"] == ""
    assert listed["SRC-CMT-0001"]["comment_locator"] == comment["comment_locator"]

    own_comment_url = "https://example.invalid/posts/POST1/comments/CMT1"
    assert resolve_lead_links(
        object_type="comment",
        stable_source_id="POST1:CMT1",
        parent_stable_source_id="POST1",
        canonical_url=own_comment_url,
        source_url="",
    ) == {
        "source_url": own_comment_url,
        "parent_source_url": "",
        "comment_locator": {
            "parent_stable_source_id": "POST1",
            "comment_id": "CMT1",
            "stable_source_id": "POST1:CMT1",
        },
    }
    generic_url = "https://example.invalid/xhs/comment/SRC-CMT-0001"
    assert resolve_lead_links(
        object_type="comment",
        stable_source_id="SRC-CMT-0001",
        parent_stable_source_id="SRC-POST-0002",
        canonical_url=generic_url,
        source_url="",
    ) == {
        "source_url": generic_url,
        "parent_source_url": "",
        "comment_locator": {
            "parent_stable_source_id": "SRC-POST-0002",
            "comment_id": "SRC-CMT-0001",
            "stable_source_id": "SRC-CMT-0001",
        },
    }
    parent_only = "https://www.xiaohongshu.com/explore/%s?xsec_token=%s&xsec_source=pc_search" % (
        NOTE_A,
        TOKEN_A,
    )
    split = resolve_lead_links(
        object_type="comment",
        stable_source_id="%s:%s" % (NOTE_A, COMMENT_A1),
        parent_stable_source_id=NOTE_A,
        canonical_url=canonical_note_url(NOTE_A),
        source_url=parent_only,
    )
    assert split["source_url"] == ""
    assert split["parent_source_url"] == parent_only
    assert split["comment_locator"] == _expected_locator(NOTE_A, COMMENT_A1)


def test_fix49_export_and_delivery_distinguish_parent_from_comment(tmp_path) -> None:
    root, context, store, task, document = _setup(tmp_path, directory="fix49-export")
    url_a = note_deliverable_url(NOTE_A, TOKEN_A)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], _post_key(NOTE_A))
    comment = lead(store, task["task_id"], _comment_key(NOTE_A, COMMENT_A1))
    other = lead(store, task["task_id"], _comment_key(NOTE_A, COMMENT_A2))
    assert channel.apply_decision(
        actor="human", decision="pass", scope="review_only", lead_id=post["lead_id"]
    )["authorization_id"] is None
    assert channel.apply_decision(
        actor="human", decision="pass", scope="review_only", lead_id=comment["lead_id"]
    )["authorization_id"] is None
    channel.apply_decision(
        actor="human",
        decision="reject",
        scope="review_only",
        lead_id=other["lead_id"],
        reason_code="human_not_actionable",
        reason_text="Duplicate comment theme.",
    )

    out = tmp_path / "fix49-export-out"
    result = export_both(store, out, task_id=task["task_id"])
    assert result["csv"]["rows"] == 2
    assert result["html"]["documents"] == 2
    with (out / "pipeline-export.csv").open(encoding="utf-8", newline="") as handle:
        header = next(csv.reader(handle))
    assert "parent_source_url" in header
    assert "comment_locator" in header

    rows = {row["object_key"]: row for row in _csv_rows(out / "pipeline-export.csv")}
    assert set(rows) == {_post_key(NOTE_A), _comment_key(NOTE_A, COMMENT_A1)}
    post_row = rows[_post_key(NOTE_A)]
    assert post_row["object_type"] == "post"
    assert post_row["source_url"] == url_a
    assert post_row["parent_source_url"] == ""
    assert post_row["comment_locator"] == ""
    comment_row = rows[_comment_key(NOTE_A, COMMENT_A1)]
    assert comment_row["object_type"] == "comment"
    assert comment_row["source_url"] == ""
    assert comment_row["parent_source_url"] == url_a
    assert json.loads(comment_row["comment_locator"]) == _expected_locator(
        NOTE_A, COMMENT_A1
    )
    assert "comment_id=" not in comment_row["parent_source_url"]

    html_doc = (out / "pipeline-export.html").read_text(encoding="utf-8")
    articles = html_doc.split("<article")[1:]
    assert len(articles) == 2
    post_article = next(part for part in articles if _post_key(NOTE_A) in part)
    comment_article = next(
        part for part in articles if _comment_key(NOTE_A, COMMENT_A1) in part
    )
    assert "Source:" in post_article
    assert "Parent post:" not in post_article
    assert "Comment locator" not in post_article
    assert "Source:" not in comment_article
    assert "Parent post:" in comment_article
    assert "Comment locator" in comment_article
    assert NOTE_A in comment_article
    assert COMMENT_A1 in comment_article
    assert "comment_id=" not in html_doc

    preview = _delivery_preview(
        comment, target="simulated_local", batch_id=document["batch_id"]
    )
    assert preview["object_type"] == "comment"
    assert preview["source_url"] == ""
    assert preview["parent_source_url"] == url_a
    assert preview["comment_locator"] == _expected_locator(NOTE_A, COMMENT_A1)
    assert preview["stable_source_id"] == "%s:%s" % (NOTE_A, COMMENT_A1)
    assert preview["parent_stable_source_id"] == NOTE_A

    auth_comment = authorize_delivery(
        store,
        actor="human",
        lead_id=comment["lead_id"],
        content_revision=comment["content_revision"],
        scope="im_card",
        target="exec_group_alpha",
        authorization_id="auth-fix49-comment",
        batch_id="batch-fix49-0001",
        message_id="MSG-FIX49-COMMENT",
    )
    auth_post = authorize_delivery(
        store,
        actor="human",
        lead_id=post["lead_id"],
        content_revision=post["content_revision"],
        scope="im_card",
        target="exec_group_alpha",
        authorization_id="auth-fix49-post",
        batch_id="batch-fix49-0001",
        message_id="MSG-FIX49-POST",
    )
    sink = _RecordingSink()
    comment_delivery = execute_delivery(store, auth_comment["task_ref"], sink)
    post_delivery = execute_delivery(store, auth_post["task_ref"], sink)
    assert comment_delivery["status"] == "delivered"
    assert post_delivery["status"] == "delivered"
    payloads = {
        payload["object_key"]: payload for payload, _target in sink.calls
    }
    assert set(payloads) == {_post_key(NOTE_A), _comment_key(NOTE_A, COMMENT_A1)}
    comment_payload = payloads[_comment_key(NOTE_A, COMMENT_A1)]
    assert comment_payload["object_type"] == "comment"
    assert comment_payload["source_url"] == ""
    assert comment_payload["parent_source_url"] == url_a
    assert comment_payload["comment_locator"] == _expected_locator(
        NOTE_A, COMMENT_A1
    )
    assert comment_payload["quote"] == comment["text"]
    assert "comment_id=" not in comment_payload["parent_source_url"]
    post_payload = payloads[_post_key(NOTE_A)]
    assert post_payload["object_type"] == "post"
    assert post_payload["source_url"] == url_a
    assert post_payload["parent_source_url"] == ""
    assert post_payload["comment_locator"] is None
    assert result["execution_card_delta"] == 0


def _table_snapshot(store, tables=(
    "sources",
    "leads",
    "contents",
    "observations",
    "batches",
    "decisions",
    "authorizations",
    "delivery_tasks",
    "deliveries",
    "review_messages",
)) -> dict:
    snapshot = {}
    for table in tables:
        rows = store._connection.execute(
            "SELECT * FROM %s ORDER BY rowid" % table
        ).fetchall()
        snapshot[table] = [tuple(row) for row in rows]
    return snapshot


def test_fix49_legacy_rows_keep_decisions_and_reads_are_idempotent(tmp_path) -> None:
    root, context, store, task, document = _setup(tmp_path, directory="fix49-legacy")
    url_a = note_deliverable_url(NOTE_A, TOKEN_A)
    channel = ReviewChannel(store)
    post = lead(store, task["task_id"], _post_key(NOTE_A))
    comment = lead(store, task["task_id"], _comment_key(NOTE_A, COMMENT_A1))
    channel.apply_decision(
        actor="human",
        decision="pass",
        scope="review_only",
        lead_id=comment["lead_id"],
        batch_id=document["batch_id"],
    )
    channel.apply_decision(
        actor="human",
        decision="reject",
        scope="review_only",
        lead_id=post["lead_id"],
        batch_id=document["batch_id"],
        reason_code="human_not_actionable",
        reason_text="Legacy decision must survive.",
    )
    authorization = authorize_delivery(
        store,
        actor="human",
        lead_id=comment["lead_id"],
        content_revision=comment["content_revision"],
        scope="im_card",
        target="exec_group_alpha",
        authorization_id="auth-fix49-legacy",
        batch_id=document["batch_id"],
    )
    sink = _RecordingSink()
    executed = execute_delivery(store, authorization["task_ref"], sink)
    assert executed["status"] == "delivered"

    before = _table_snapshot(store)
    assert len(before["decisions"]) == 2
    assert len(before["deliveries"]) == 1
    raw_comment = store._connection.execute(
        "SELECT source_url FROM sources WHERE object_type = 'comment' "
        "AND stable_source_id = ?",
        ("%s:%s" % (NOTE_A, COMMENT_A1),),
    ).fetchone()
    assert raw_comment["source_url"] == url_a

    stable_before = lead_list(store, task_id=task["task_id"], limit=100)
    store.close()

    reopened = Store.open(context)
    try:
        doc_one = reopened.lead_by_code(comment["code"])
        assert doc_one["source_url"] == ""
        assert doc_one["parent_source_url"] == url_a
        assert doc_one["comment_locator"] == _expected_locator(NOTE_A, COMMENT_A1)
        assert doc_one["stable_source_id"] == "%s:%s" % (NOTE_A, COMMENT_A1)
        first_list = lead_list(reopened, task_id=task["task_id"], limit=100)
        assert first_list == stable_before
        assert _table_snapshot(reopened) == before
        assert reopened.decision_row(comment["lead_id"], comment["content_id"])[
            "decision"
        ] == "pass"
        assert reopened.decision_row(post["lead_id"], post["content_id"])[
            "decision"
        ] == "reject"
        delivery_rows = reopened._connection.execute(
            "SELECT * FROM deliveries"
        ).fetchall()
        assert len(delivery_rows) == 1
        assert delivery_rows[0]["lead_id"] == comment["lead_id"]
    finally:
        reopened.close()

    reopened_again = Store.open(context)
    try:
        doc_two = reopened_again.lead_by_code(comment["code"])
        assert doc_two == doc_one
        second_list = lead_list(reopened_again, task_id=task["task_id"], limit=100)
        assert second_list == stable_before
        assert _table_snapshot(reopened_again) == before
        assert root.is_dir() and context.base_dir.is_dir()
    finally:
        reopened_again.close()
