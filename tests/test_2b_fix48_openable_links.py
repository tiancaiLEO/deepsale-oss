"""Phase 2B Fix 48: openable Xiaohongshu review links carry search tokens.

The search-result ``xsec_token`` is link material only. It must survive the
BSK harvest -> note record -> SQLite -> API/export/UI-link path, while
canonical identity, evidence, diagnostics, runs and CLI output stay clean.
"""

from __future__ import annotations

import html
import json
import sqlite3
from pathlib import Path

import pytest

from deepsale.adapters.xiaohongshu import (
    PLATFORM,
    XiaohongshuAdapter,
    build_comment_records,
    build_post_record,
    canonical_note_url,
    note_deliverable_url,
    safe_note_source_url,
    valid_xsec_token,
)
from deepsale.drivers import xhs_bsk as bsk
from deepsale.drivers.base import SourceItem
from deepsale.models import LeadSignal, SourceLocator
from deepsale.store import Store
from deepsale.workspace import WorkspaceContext
from p2a_harness import settings as service_settings
from p2a_harness import start_single, wait_run
from p2b_harness import (
    AUTHOR_A,
    NOTE_A,
    NOTE_B,
    FakeBsk,
    FakeLLM,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
)

LLM_BASE = "http://127.0.0.1:9/v1"
LINK_MARK = "SYNTHETIC48_XSEC_Aa1_-="
CANARY = "XSEC48_CANARY_TOKEN"


def _expected(note_id: str, token: str = LINK_MARK) -> str:
    return (
        "https://www.xiaohongshu.com/explore/%s"
        "?xsec_token=%s&xsec_source=pc_search" % (note_id, token)
    )


def _workspace(
    root: Path,
    *,
    max_total_loads: int = 20,
    min_interval: str | None = "0",
):
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root)
    lines = bsk_secrets_lines(
        home,
        max_total_loads=max_total_loads,
        min_interval=min_interval,
    )
    context.secrets_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return context, home


def _driver(context, fake, **kwargs):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner, **kwargs)


def _note_id(index: int) -> str:
    return "f%023d" % index


def _card(
    note_id: str,
    *,
    title_href=None,
    cover_href=None,
    title: str = "",
    author: str = "",
) -> dict:
    values = {"title": title, "author": author}
    if title_href is not None:
        values["title_href"] = title_href
    if cover_href is not None:
        values["cover_href"] = cover_href
    return {"values": values}


def _token_locations(db_path: Path, token: str) -> set[tuple[str, str]]:
    """Return every SQLite (table, column) pair whose stored value has token."""
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    try:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        found: set[tuple[str, str]] = set()
        for table in tables:
            quoted = '"%s"' % table.replace('"', '""')
            columns = [
                row[1] for row in connection.execute("PRAGMA table_info(%s)" % quoted)
            ]
            for row in connection.execute("SELECT * FROM %s" % quoted):
                for column in columns:
                    value = row[column]
                    if value is None:
                        continue
                    if isinstance(value, bytes):
                        text = value.decode("utf-8", "ignore")
                    else:
                        text = str(value)
                    if token in text:
                        found.add((table, column))
        return found
    finally:
        connection.close()


def _assert_no_token_outside_links(handle, token: str) -> None:
    found = _token_locations(handle.context.db_path, token)
    assert ("sources", "source_url") in found
    assert found <= {
        ("sources", "source_url"),
        ("deliveries", "card_snapshot_json"),
    }
    db_path = handle.context.db_path
    for file_path in handle.context.base_dir.rglob("*"):
        if not file_path.is_file():
            continue
        if file_path == db_path or str(file_path).startswith(str(db_path) + "-"):
            continue
        if "exports" in file_path.parts:
            continue
        assert token not in file_path.read_bytes().decode(
            "utf-8", errors="ignore"
        ), file_path


def _bsk_service(root: Path, fake: FakeBsk, fake_llm: FakeLLM):
    handle = start_single(
        root,
        settings=service_settings(bsk_exec_fn=fake, llm_opener=fake_llm),
    )
    home = make_bsk_home(root, name="bsk-home-links")
    handle.context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=20)
            + llm_secrets_lines(base_url=LLM_BASE)
        )
        + "\n",
        encoding="utf-8",
    )
    return handle


def test_fix48_deliverable_link_construction_and_fail_closed_parsing() -> None:
    assert canonical_note_url(NOTE_A) == (
        "https://www.xiaohongshu.com/explore/%s" % NOTE_A
    )
    assert note_deliverable_url(NOTE_A, LINK_MARK) == _expected(NOTE_A)
    assert valid_xsec_token(LINK_MARK) == LINK_MARK
    assert valid_xsec_token("abc_DEF-123=") == "abc_DEF-123="
    for bad_token in (
        None,
        123,
        "",
        "   ",
        "has space",
        "line\nbreak",
        "has&param",
        "has?mark",
        "has#hash",
        "has%25escape",
        "has/slash",
        "x" * 513,
    ):
        assert valid_xsec_token(bad_token) is None
        assert note_deliverable_url(NOTE_A, bad_token) == canonical_note_url(NOTE_A)

    assert safe_note_source_url(NOTE_A) == canonical_note_url(NOTE_A)
    assert safe_note_source_url(NOTE_A, "") == canonical_note_url(NOTE_A)
    for raw in (
        "https://www.xiaohongshu.com/explore/%s?xsec_token=%s" % (NOTE_A, LINK_MARK),
        "https://www.xiaohongshu.com/explore/%s?xsec_token=%s"
        "&xsec_source=pc_search#fragment" % (NOTE_A, LINK_MARK),
        "https://www.xiaohongshu.com/explore/%s?other=1&xsec_token=%s"
        "&xsec_source=other" % (NOTE_A, LINK_MARK),
        "https://www.xiaohongshu.com/search_result/%s?xsec_token=%s"
        % (NOTE_A, LINK_MARK),
    ):
        assert safe_note_source_url(NOTE_A, raw) == _expected(NOTE_A)

    for bad_url in (
        "https://evil.example/explore/%s?xsec_token=%s" % (NOTE_A, LINK_MARK),
        "http://www.xiaohongshu.com/explore/%s?xsec_token=%s" % (NOTE_A, LINK_MARK),
        "https://www.xiaohongshu.com/explore/%s?xsec_token=%s" % (NOTE_B, LINK_MARK),
        "https://%s@%s/explore/%s?xsec_token=%s"
        % ("synthetic-user", "www.xiaohongshu.com", NOTE_A, LINK_MARK),
        "https://www.xiaohongshu.com:8443/explore/%s?xsec_token=%s"
        % (NOTE_A, LINK_MARK),
        "https://www.xiaohongshu.com/explore/%s?xsec_token=%s&xsec_token=%s"
        % (NOTE_A, LINK_MARK, LINK_MARK),
        "https://www.xiaohongshu.com/explore/%s?xsec_token=bad token"
        % NOTE_A,
        "https://www.xiaohongshu.com/explore/%s\\?xsec_token=%s"
        % (NOTE_A, LINK_MARK),
        "https://www.xiaohongshu.com/explore/%s?xsec_token=%s\n&x=1"
        % (NOTE_A, LINK_MARK),
        "https://www.xiaohongshu.com/explore/%s?xsec_token=" % NOTE_A,
        "https://www.xiaohongshu.com/explore/%s?x=1" % NOTE_A,
    ):
        assert safe_note_source_url(NOTE_A, bad_url) == canonical_note_url(NOTE_A)

    note = {
        "note_id": NOTE_A,
        "title": "设计需求",
        "body": "想找靠谱团队做方案",
        "author_id": AUTHOR_A,
        "author_display": "作者",
    }
    post = build_post_record(
        "bsk-readonly",
        note,
        source_url="https://www.xiaohongshu.com/explore/%s?xsec_token=%s"
        % (NOTE_A, LINK_MARK),
    )
    assert post["fetch"]["canonical_url"] == canonical_note_url(NOTE_A)
    assert post["fetch"]["source_url"] == _expected(NOTE_A)
    assert CANARY not in json.dumps(post, ensure_ascii=False)
    comments = build_comment_records(
        "bsk-readonly",
        NOTE_A,
        [{"id": "c" * 24, "content": "同求", "date": "2026-12-21", "author_id": AUTHOR_A}],
        source_url=post["fetch"]["source_url"],
    )
    assert comments and comments[0]["fetch"]["canonical_url"] == canonical_note_url(NOTE_A)
    assert comments[0]["fetch"]["source_url"] == _expected(NOTE_A)

    item = SourceItem.from_record("bsk-readonly", post)
    assert item.source_url == _expected(NOTE_A)
    signal = XiaohongshuAdapter().to_signal(item)
    assert signal.locator.platform == PLATFORM
    assert signal.canonical_url == canonical_note_url(NOTE_A)
    assert signal.source_url == _expected(NOTE_A)

    forged = SourceItem.from_record(
        "bsk-readonly",
        {
            "observation_id": "obs-forged",
            "driver_id": "bsk-readonly",
            "collected_at": "2026-12-21T00:00:00+08:00",
            "fetch": {
                **post["fetch"],
                "source_url": "https://evil.example/explore/%s?xsec_token=%s"
                % (NOTE_A, LINK_MARK),
            },
        },
    )
    forged_signal = XiaohongshuAdapter().to_signal(forged)
    assert forged_signal.canonical_url == canonical_note_url(NOTE_A)
    assert forged_signal.source_url == canonical_note_url(NOTE_A)


def test_fix48_bsk_harvest_prefers_token_and_enriches_from_page_links(
    tmp_path,
) -> None:
    first_id = _note_id(1)
    second_id = _note_id(2)
    fake = FakeBsk(
        search_card_items=[
            _card(
                first_id,
                title_href="/search_result/%s?xsec_token=%s" % (first_id, CANARY),
                cover_href="/explore/%s" % first_id,
                title="带令牌标题链接",
                author="作者一",
            ),
            _card(
                second_id,
                title_href="/explore/%s" % second_id,
                cover_href="/search_result/%s?xsec_token=%s" % (second_id, CANARY),
                title="带令牌封面链接",
                author="作者二",
            ),
        ],
        search_links=[],
    )
    context, _ = _workspace(tmp_path / "prefer")
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [first_id, second_id]
    assert CANARY not in json.dumps(notes, ensure_ascii=False)
    assert driver._search_candidates[first_id]["in_memory_url"] == _expected(
        first_id, CANARY
    )
    assert driver._search_candidates[second_id]["in_memory_url"] == _expected(
        second_id, CANARY
    )

    enriched_id = _note_id(3)
    enriched_fake = FakeBsk(
        search_card_items=[
            _card(
                enriched_id,
                title_href="/explore/%s" % enriched_id,
                title="仅标题无令牌",
                author="作者三",
            )
        ],
        search_links=[("@e315", "带令牌的页面链接")],
        ref_hrefs={
            "@e315": "/search_result/%s?xsec_token=%s"
            % (enriched_id, CANARY)
        },
    )
    enriched_context, _ = _workspace(tmp_path / "enrich")
    enriched_driver = _driver(enriched_context, enriched_fake)
    enriched_notes = enriched_driver.search_notes("设计")
    assert [note["note_id"] for note in enriched_notes] == [enriched_id]
    assert enriched_driver._search_candidates[enriched_id]["in_memory_url"] == (
        _expected(enriched_id, CANARY)
    )
    ref_reads = [
        call["argv"][call["argv"].index("--ref") + 1]
        for call in enriched_fake.calls
        if call["argv"][0] == "read" and "--ref" in call["argv"]
    ]
    assert ref_reads == ["@e315"]
    assert enriched_driver._search_link_reads_left == (
        enriched_driver.config.max_link_reads - 1
    )

    malformed_id = _note_id(4)
    malformed_fake = FakeBsk(
        search_card_items=[
            _card(
                malformed_id,
                title_href="/explore/%s?xsec_token=bad token" % malformed_id,
                title="坏令牌",
                author="作者四",
            )
        ],
        search_links=[],
    )
    malformed_context, _ = _workspace(tmp_path / "malformed")
    malformed_driver = _driver(malformed_context, malformed_fake)
    assert malformed_driver.search_notes("设计") == []
    assert malformed_driver._search_candidates == {}
    assert CANARY not in json.dumps(malformed_driver._search_candidates, ensure_ascii=False)


def test_fix48_store_preserves_token_across_bare_reingest_and_refreshes(
    tmp_path,
) -> None:
    context = WorkspaceContext.open(
        tmp_path / "store" / "inst",
        mode="self-hosted",
        client="default",
        create=True,
    )
    store = Store.open(context)

    def signal(observation_id: str, source_url: str = "") -> LeadSignal:
        return LeadSignal(
            locator=SourceLocator("xiaohongshu", "post", NOTE_A),
            canonical_url=canonical_note_url(NOTE_A),
            text="想找靠谱团队做方案",
            author_id=AUTHOR_A,
            author_display="作者",
            published_at="2026-12-21",
            observed_at="2026-12-21T00:00:00+08:00",
            city=None,
            parent_stable_source_id=None,
            extended={},
            driver_id="bsk-readonly",
            observation_id=observation_id,
            source_url=source_url,
        )

    refreshed = "SYNTHETIC48_XSEC_REFRESHED_Aa1_-="
    try:
        with store._transaction() as connection:
            source_id = store._source(
                connection, signal("obs-token-1", _expected(NOTE_A, CANARY))
            )
            row = connection.execute(
                "SELECT canonical_url, source_url FROM sources WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            assert row["canonical_url"] == canonical_note_url(NOTE_A)
            assert row["source_url"] == _expected(NOTE_A, CANARY)

            again = store._source(connection, signal("obs-bare"))
            assert again == source_id
            row = connection.execute(
                "SELECT canonical_url, source_url FROM sources WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            assert row["source_url"] == _expected(NOTE_A, CANARY)

            same = store._source(
                connection,
                signal("obs-token-2", _expected(NOTE_A, refreshed)),
            )
            assert same == source_id
            row = connection.execute(
                "SELECT source_url FROM sources WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            assert row["source_url"] == _expected(NOTE_A, refreshed)
            assert CANARY not in row["source_url"]
    finally:
        store.close()


def test_fix48_service_db_api_export_delivery_and_ui_link_contract(
    tmp_path,
) -> None:
    ids = [_note_id(10), _note_id(11)]
    cards = [
        _card(
            note_id,
            title_href="/search_result/%s?xsec_token=%s" % (note_id, CANARY),
            title="求推荐 标题 %d" % index,
            author="作者 %d" % index,
        )
        for index, note_id in enumerate(ids, 1)
    ]
    notes_map = {
        note_id: {
            "title": "求推荐 标题 %d" % index,
            "body": "想找靠谱团队做方案，预算充足 %d" % index,
            "author_id": AUTHOR_A,
        }
        for index, note_id in enumerate(ids, 1)
    }
    fake = FakeBsk(
        search_card_items=cards,
        search_links=[],
        notes=notes_map,
        navigate_reached="load",
    )
    handle = _bsk_service(tmp_path / "service", fake, FakeLLM())
    try:
        client = handle.client()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {
                    "max_queries": 1,
                    "max_notes": 2,
                    "include_comments": False,
                    "max_duration_s": 600,
                },
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        assert run["counts"]["posts_fetched"] == 2
        assert CANARY not in json.dumps(run, ensure_ascii=False)
        assert CANARY not in json.dumps(
            client.v1_run(started["run_id"]), ensure_ascii=False
        )

        leads = client.v1_leads()["leads"]
        assert len(leads) == 2
        by_id = {}
        for lead in leads:
            note_id = lead["object_key"].rsplit("|", 1)[-1]
            by_id[note_id] = lead
            assert lead["source_url"] == _expected(note_id, CANARY)
        assert set(by_id) == set(ids)
        assert CANARY not in json.dumps(
            client.v1_workspace(), ensure_ascii=False
        )
        assert CANARY not in json.dumps(
            client.v1_batches(), ensure_ascii=False
        )
        assert CANARY not in json.dumps(
            client.v1_rejudge_queue(), ensure_ascii=False
        )
        _assert_no_token_outside_links(handle, CANARY)

        target_note = ids[0]
        target = by_id[target_note]
        store = Store.open(handle.context)
        try:
            trace = store.trace(target["lead_code"])
        finally:
            store.close()
        assert trace["evidence_url"] == canonical_note_url(target_note)
        assert trace["source"]["canonical_url"] == canonical_note_url(target_note)
        assert "source_url" not in trace["source"]
        assert CANARY not in json.dumps(trace, ensure_ascii=False)

        client.v1_review(
            target["lead_code"], {"actor": "human", "decision": "pass"}
        )
        approved = next(
            lead
            for lead in client.v1_leads(state="approved")["leads"]
            if lead["lead_code"] == target["lead_code"]
        )
        delivered = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": approved["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": approved["content_revision"],
            }
        )
        assert delivered["ok"] is True
        assert delivered["preview"]["source_url"] == _expected(target_note, CANARY)

        exported = client.v1_export(
            {"format": "both", "basename": "fix48-link-export"}
        )
        assert exported["ok"] is True
        csv_text = (
            handle.context.base_dir / "exports" / "fix48-link-export.csv"
        ).read_text(encoding="utf-8")
        html_text = (
            handle.context.base_dir / "exports" / "fix48-link-export.html"
        ).read_text(encoding="utf-8")
        assert _expected(target_note, CANARY) in csv_text
        assert html.escape(_expected(target_note, CANARY), quote=True) in html_text
        assert CANARY not in json.dumps(exported, ensure_ascii=False)
        assert CANARY not in json.dumps(
            client.v1_workspace(), ensure_ascii=False
        )
        found = _token_locations(handle.context.db_path, CANARY)
        assert ("sources", "source_url") in found
        assert found <= {
            ("sources", "source_url"),
            ("deliveries", "card_snapshot_json"),
        }
    finally:
        handle.stop()


def test_fix48_rejudge_queue_run_and_trace_stay_clean(tmp_path) -> None:
    note_id = _note_id(20)
    fake = FakeBsk(
        search_card_items=[
            _card(
                note_id,
                title_href="/search_result/%s?xsec_token=%s" % (note_id, CANARY),
                title="求推荐 标题",
                author="作者",
            )
        ],
        search_links=[],
        notes={
            note_id: {
                "title": "求推荐 标题",
                "body": "想找靠谱团队做方案，预算充足",
                "author_id": AUTHOR_A,
            }
        },
        navigate_reached="load",
    )
    handle = _bsk_service(
        tmp_path / "rejudge", fake, FakeLLM(timeout_times=10)
    )
    try:
        client = handle.client()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {
                    "max_queries": 1,
                    "max_notes": 1,
                    "include_comments": False,
                    "max_duration_s": 600,
                },
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed", run
        assert run["counts"]["needs_rejudge"] == 1
        queue = client.v1_rejudge_queue()
        assert queue["count"] == 1
        item = queue["queue"][0]
        assert item["source_url"] == canonical_note_url(note_id)
        assert CANARY not in json.dumps(queue, ensure_ascii=False)
        assert CANARY not in json.dumps(
            client.v1_run(started["run_id"]), ensure_ascii=False
        )
        lead = client.v1_leads()["leads"][0]
        assert lead["state"] == "needs_rejudge"
        assert lead["source_url"] == _expected(note_id, CANARY)
        found = _token_locations(handle.context.db_path, CANARY)
        assert ("sources", "source_url") in found
        assert found <= {
            ("sources", "source_url"),
            ("deliveries", "card_snapshot_json"),
        }
        store = Store.open(handle.context)
        try:
            trace = store.trace(lead["lead_code"])
        finally:
            store.close()
        assert trace["evidence_url"] == canonical_note_url(note_id)
        assert CANARY not in json.dumps(trace, ensure_ascii=False)
    finally:
        handle.stop()
