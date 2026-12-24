"""Phase 2B dedup rule: one post = one lead; comments are context only.

Learned from the legacy DeepSale core (m4_ingest one row per note, enrichment
author/bystander comment separation): a Xiaohongshu note is the lead identity;
fetched comments enrich that lead and never become independent leads of their
own. Re-capturing the same note in another run/task reuses the existing lead,
while a different post from the same author remains a separate lead.
"""

from __future__ import annotations

import json

from b2_harness import batch_of, ingest, open_store, record, task
from p2a_harness import rows, scalar, settings, start_single, wait_run
from p2b_harness import (
    AUTHOR_A,
    AUTHOR_B,
    NOTE_A,
    TOKEN_MARK,
    FakeBsk,
    FakeLLM,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
    recent_date,
)

from deepsale.maintenance import retire_comment_leads
from deepsale.prefilter import extract_signal_parts
from deepsale.store import Store


def _bsk_service(tmp_path, fake_bsk, fake_llm, *, name="inst"):
    handle = start_single(
        tmp_path / name,
        settings=settings(bsk_exec_fn=fake_bsk, llm_opener=fake_llm),
    )
    home = make_bsk_home(tmp_path, name="bsk-home-" + name)
    handle.context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home) + llm_secrets_lines(base_url="http://127.0.0.1:9/v1")
        )
        + "\n",
        encoding="utf-8",
    )
    return handle, home


def _run_bsk(client, **extra) -> dict:
    payload = {
        "pack": {"name": "design", "version": "1.0.0"},
        "source": "bsk",
        "goal": "设计 方案",
        "options": {"include_comments": True},
    }
    payload.update(extra)
    started = client.v1_start_run(payload)
    return wait_run(client, started["run_id"], timeout=15)


def test_bsk_comment_authors_and_bystanders_attach_to_one_post_lead(tmp_path) -> None:
    author_text = "补充：下月启动，预算充足，欢迎推荐"
    bystander_text = "同求推荐，想找靠谱团队做方案"
    fake_bsk = FakeBsk(
        comments=[
            {
                "id": "comment-" + "a" * 24,
                "content": author_text,
                "date": recent_date(),
                "author_href": "/user/profile/%s?x=1" % AUTHOR_A,
            },
            {
                "id": "comment-" + "b" * 24,
                "content": bystander_text,
                "date": recent_date(),
                "author_href": "/user/profile/%s?x=1" % AUTHOR_B,
            },
        ],
        token=TOKEN_MARK,
    )
    fake_llm = FakeLLM(quote="想找靠谱团队做方案")
    handle, home = _bsk_service(tmp_path, fake_bsk, fake_llm)
    try:
        client = handle.client()
        run = _run_bsk(client)
        assert run["status"] == "completed", run
        assert run["counts"]["posts_fetched"] == 1
        assert run["counts"]["comments_fetched"] == 2
        leads = client.v1_leads()["leads"]
        assert [lead["object_type"] for lead in leads] == ["post"]
        lead = leads[0]
        assert lead["state"] == "pending_review"
        assert lead["source_url"] == "https://www.xiaohongshu.com/explore/%s" % NOTE_A
        comments = lead["extended"]["comments"]
        assert [item["content"] for item in comments] == [author_text, bystander_text]
        assert [item["by_author"] for item in comments] == [True, False]
        assert scalar(handle, "SELECT COUNT(*) FROM leads") == 1
        assert scalar(handle, "SELECT COUNT(*) FROM sources") == 1
        assert scalar(handle, "SELECT COUNT(*) FROM observations") == 1
        assert scalar(handle, "SELECT COUNT(*) FROM sources WHERE object_type = 'comment'") == 0
        assert scalar(handle, "SELECT COUNT(*) FROM leads l JOIN sources s USING(source_id) "
                              "WHERE s.object_type = 'comment'") == 0

        store = Store.open(handle.context)
        try:
            resolved = store.resolve_lead(lead["task_id"], lead["object_key"])
            assert resolved is not None
            signal = store.signal_for_lead(resolved["lead_id"], resolved["content_id"])
            parts = extract_signal_parts(signal)
            assert parts["author_comments"] == [author_text]
            assert parts["bystander_comments"] == [bystander_text]
            assert bystander_text not in parts["author_text"]
        finally:
            store.close()
        leads_text = json.dumps(client.v1_leads(), ensure_ascii=False)
        assert TOKEN_MARK not in leads_text
        assert str(home) not in leads_text
    finally:
        handle.stop()


def test_same_post_in_new_task_reuses_one_lead_and_distinct_posts_stay_two(tmp_path) -> None:
    store = open_store(tmp_path / "dedup")
    try:
        store.bind_task("task-a", "alpha")
        store.bind_task("task-b", "alpha")
        first = ingest(
            store,
            batch_of("batch-a"),
            [record("o-a", "SRC-POST-1", "same post demand")],
            task_document=task(task_id="task-a"),
        )
        code_a = first["new_codes"][0]
        assert len(first["new_codes"]) == 1

        second = ingest(
            store,
            batch_of("batch-b"),
            [record("o-b", "SRC-POST-1", "same post demand")],
            task_document=task(task_id="task-b"),
        )
        assert second["new_codes"] == []
        assert second["reused_codes"] == [code_a]
        assert second["objects"]["xiaohongshu|post|SRC-POST-1"] == code_a
        assert scalar(store, "SELECT COUNT(*) FROM leads") == 1
        trace = store.trace(code_a)
        assert trace["task_id"] == "task-b"
        assert trace["batches"] == ["batch-a", "batch-b"]
        assert trace["observations"] == ["o-a", "o-b"]

        distinct = ingest(
            store,
            batch_of("batch-c"),
            [record("o-c", "SRC-POST-2", "another demand from the same author")],
            task_document=task(task_id="task-b"),
        )
        code_b = distinct["new_codes"][0]
        assert code_b != code_a
        assert scalar(store, "SELECT COUNT(*) FROM leads") == 2
        object_codes = {
            row["object_key"]
            for row in store._connection.execute(
                "SELECT s.platform || '|' || s.object_type || '|' || s.stable_source_id AS object_key "
                "FROM leads l JOIN sources s USING(source_id)"
            ).fetchall()
        }
        assert object_codes == {
            "xiaohongshu|post|SRC-POST-1",
            "xiaohongshu|post|SRC-POST-2",
        }
    finally:
        store.close()


def test_comment_only_never_creates_leads_in_real_runs(tmp_path) -> None:
    # A comment whose text looks like a strong demand must not surface as a
    # second pending lead; the post stays the only lead (here rejected only by
    # the author's own closure comment, proving comments are still read as
    # author evidence on that one post).
    fake_bsk = FakeBsk(
        comments=[
            {
                "id": "comment-" + "c" * 24,
                "content": "已经定了别家，不需要了，谢谢",
                "date": recent_date(),
                "author_href": "/user/profile/%s?x=1" % AUTHOR_A,
            },
            {
                "id": "comment-" + "d" * 24,
                "content": "我也要找包装设计，预算充足，同求推荐",
                "date": recent_date(),
                "author_href": "/user/profile/%s?x=1" % AUTHOR_B,
            },
        ]
    )
    fake_llm = FakeLLM(quote="想找靠谱团队做方案")
    handle, _ = _bsk_service(tmp_path, fake_bsk, fake_llm, name="closed")
    try:
        client = handle.client()
        run = _run_bsk(client)
        assert run["status"] == "completed", run
        assert run["counts"]["posts_fetched"] == 1
        assert run["counts"]["comments_fetched"] == 2
        leads = client.v1_leads()["leads"]
        assert [lead["object_type"] for lead in leads] == ["post"]
        assert leads[0]["state"] == "rejected_auto"
        assert (leads[0]["reject_reason"] or {}).get("code") == "author_comment_closed"
        assert scalar(handle, "SELECT COUNT(*) FROM leads") == 1
        assert rows(handle, "SELECT object_type FROM sources") == [{"object_type": "post"}]
    finally:
        handle.stop()

    # A bystander writing a closure phrase must not close the author's demand.
    fake_bsk2 = FakeBsk(
        comments=[
            {
                "id": "comment-" + "e" * 24,
                "content": "我已经定了别家，不需要了",
                "date": recent_date(),
                "author_href": "/user/profile/%s?x=1" % AUTHOR_B,
            }
        ]
    )
    handle2, _ = _bsk_service(
        tmp_path, fake_bsk2, FakeLLM(quote="想找靠谱团队做方案"), name="bystander"
    )
    try:
        client = handle2.client()
        run = _run_bsk(client)
        assert run["status"] == "completed", run
        leads = client.v1_leads()["leads"]
        assert [lead["object_type"] for lead in leads] == ["post"]
        assert leads[0]["state"] == "pending_review"
        assert scalar(handle2, "SELECT COUNT(*) FROM leads") == 1
    finally:
        handle2.stop()


def test_retire_comment_leads_removes_only_legacy_comment_rows(tmp_path) -> None:
    store = open_store(tmp_path / "retire")
    try:
        store.bind_task("task-legacy", "alpha")
        result = ingest(
            store,
            batch_of("batch-legacy"),
            [
                record("o-post", "SRC-POST-9", "packaging design post"),
                record(
                    "o-comment",
                    "SRC-POST-9:comment-1",
                    "same demand comment",
                    object_type="comment",
                    parent="SRC-POST-9",
                ),
            ],
            task_document=task(task_id="task-legacy"),
        )
        assert len(result["new_codes"]) == 2
        assert scalar(store, "SELECT COUNT(*) FROM leads") == 2
        dry = retire_comment_leads(store, dry_run=True)
        assert dry["leads"] == 1 and dry["removed"]["leads"] == 1
        assert scalar(store, "SELECT COUNT(*) FROM leads") == 2
        cleaned = retire_comment_leads(store)
        assert cleaned["leads"] == 1
        assert cleaned["removed"]["judgments"] == 0
        assert cleaned["removed"]["leads"] == 1
        assert rows(store, "SELECT s.object_type FROM leads l JOIN sources s USING(source_id)") == [
            {"object_type": "post"}
        ]
    finally:
        store.close()
