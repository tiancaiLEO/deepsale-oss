"""Phase 2B Fix 42: bsk 0.6.0 live navigation, batch cards and page-load throttle."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from deepsale.adapters.xiaohongshu import canonical_note_url
from deepsale.drivers import xhs_bsk as bsk
from deepsale.gates import RiskGuard
from deepsale.workspace import WorkspaceContext
from p2a_harness import settings as service_settings
from p2a_harness import start_single, wait_run
from p2b_harness import (
    AUTHOR_A,
    NOTE_A,
    FakeBsk,
    FakeCompleted,
    FakeLLM,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
)

LLM_BASE = "http://127.0.0.1:9/v1"
CANARY = "XSEC_TOKEN_CANARY_42"


def _workspace(
    root: Path,
    *,
    extra: list[str] | None = None,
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
        extra=list(extra or []),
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
    return "n%023d" % index


def _card(
    note_id: str,
    *,
    title_href=None,
    cover_href=None,
    title: str = "",
    author: str = "",
    list_time: str = "",
) -> dict:
    values = {"title": title, "author": author}
    if list_time:
        values["list_time"] = list_time
    if title_href is not None:
        values["title_href"] = title_href
    if cover_href is not None:
        values["cover_href"] = cover_href
    return {"values": values}


def _batch_reads(fake: FakeBsk) -> list[dict]:
    return [
        call
        for call in fake.calls
        if call["argv"][0] == "read"
        and "--selector" in call["argv"]
        and call["argv"][call["argv"].index("--selector") + 1]
        == "section.note-item"
    ]


@pytest.mark.parametrize(
    "value",
    (True, "load", "domcontentloaded", "networkidle", "commit", " Load "),
)
def test_fix42_navigation_reached_accepts_string_phases(tmp_path, value) -> None:
    assert bsk._is_navigation_reached(value) is True
    context, _ = _workspace(tmp_path / "good")
    driver = _driver(context, FakeBsk())
    driver._search_keyword = "设计"
    url = bsk.canonical_search_url("设计")
    driver._validate_page(
        {"url": url, "reached": value},
        "search",
    )
    driver._validate_final_url(
        {"final_url": url, "reached": value},
        "search",
    )


@pytest.mark.parametrize(
    "value",
    (
        False,
        None,
        "",
        "timeout",
        "failed",
        "aborted",
        1,
        0,
        {},
        [],
        "   ",
    ),
)
def test_fix42_navigation_reached_rejects_bad_values(tmp_path, value) -> None:
    assert bsk._is_navigation_reached(value) is False
    context, _ = _workspace(tmp_path / "bad")
    driver = _driver(context, FakeBsk())
    driver._search_keyword = "设计"
    url = bsk.canonical_search_url("设计")
    with pytest.raises(bsk.BskEnvironmentError) as caught:
        driver._validate_page({"url": url, "reached": value}, "search")
    assert caught.value.reason == "navigation_not_reached"
    with pytest.raises(bsk.BskEnvironmentError) as caught:
        driver._validate_final_url({"final_url": url, "reached": value}, "search")
    assert caught.value.reason == "navigation_not_reached"


def test_fix42_navigation_reached_missing_field_fails_closed(tmp_path) -> None:
    context, _ = _workspace(tmp_path / "missing")
    driver = _driver(context, FakeBsk())
    driver._search_keyword = "设计"
    url = bsk.canonical_search_url("设计")
    driver._validate_page({"url": url}, "search")
    with pytest.raises(bsk.BskEnvironmentError) as caught:
        driver._validate_final_url({"final_url": url}, "search")
    assert caught.value.reason == "navigation_not_reached"

    fake = FakeBsk(
        navigate_reached="timeout",
        search_card_items=[
            _card(
                NOTE_A,
                title_href="/explore/" + NOTE_A + "?xsec_token=" + CANARY,
                title="设计需求",
                author="作者",
            )
        ],
        search_links=[],
    )
    driver2 = _driver(context, fake)
    notes = driver2.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    with pytest.raises(bsk.BskEnvironmentError) as caught:
        driver2.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == "navigation_not_reached"


def test_fix42_batch_cards_harvest_and_direct_in_memory_navigation(tmp_path) -> None:
    context, _ = _workspace(tmp_path / "batch")
    ids = [_note_id(i) for i in range(1, 16)]
    items = [
        _card(
            note_id,
            title_href="/search_result/%s?xsec_token=%s" % (note_id, CANARY),
            title="  求推荐\n标题 %d  " % index,
            author="  作者\t%d " % index,
        )
        for index, note_id in enumerate(ids, 1)
    ]
    notes_map = {
        note_id: {
            "title": "详情标题 %d" % index,
            "body": "想找靠谱团队做方案，预算充足 %d" % index,
            "author_id": AUTHOR_A,
        }
        for index, note_id in enumerate(ids[:3], 1)
    }
    fake = FakeBsk(
        search_card_items=items,
        search_links=[],
        notes=notes_map,
        navigate_reached="load",
    )
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == ids
    assert len(notes) == 15
    assert notes[0]["title"] == "求推荐 标题 1"
    assert notes[0]["author_display"] == "作者 1"
    assert notes[0]["body"] == "" and notes[0]["comments"] == []
    assert driver._search_link_reads_left == driver.config.max_link_reads
    assert len(_batch_reads(fake)) == 1
    batch_call = _batch_reads(fake)[0]
    assert batch_call["argv"][batch_call["argv"].index("--max-nodes") + 1] == "20"
    assert not any("--ref" in call["argv"] for call in fake.calls)
    assert CANARY not in json.dumps(notes, ensure_ascii=False)

    for note_id in ids:
        candidate = driver._search_candidates[note_id]
        assert candidate["ref"] is None
        assert candidate["in_memory_url"] == (
            "https://www.xiaohongshu.com/explore/%s?xsec_token=%s&xsec_source=pc_search"
            % (note_id, CANARY)
        )

    fetched = [
        driver.fetch_note(note_id, include_comments=False)
        for note_id in ids[:3]
    ]
    assert [item["note"]["note_id"] for item in fetched] == ids[:3]
    assert fake.commands().count("navigate") == 3
    assert "click" not in fake.commands()
    navigate_urls = [
        call["argv"][1] for call in fake.calls if call["argv"][0] == "navigate"
    ]
    assert len(navigate_urls) == 3
    assert all("/explore/" in url and "/search_result/" not in url for url in navigate_urls)
    assert all("xsec_token=" + CANARY in url for url in navigate_urls)
    assert all("xsec_source=pc_search" in url for url in navigate_urls)

    for index, item in enumerate(fetched, 1):
        assert CANARY not in json.dumps(item, ensure_ascii=False)
        records = driver.to_records(
            item["note"],
            item["comments"],
            include_comments=False,
        )
        expected_url = (
            "https://www.xiaohongshu.com/explore/%s?xsec_token=%s&xsec_source=pc_search"
            % (ids[index - 1], CANARY)
        )
        assert records[0]["fetch"]["canonical_url"] == canonical_note_url(ids[index - 1])
        assert records[0]["fetch"]["source_url"] == expected_url

    fake.navigate_reached = "failed"
    with pytest.raises(bsk.BskEnvironmentError) as caught:
        driver.fetch_note(ids[3], include_comments=False)
    assert caught.value.reason == "navigation_not_reached"
    assert CANARY not in str(caught.value)


def test_fix42_batch_read_fields_use_only_live_verified_selectors(tmp_path) -> None:
    context, _ = _workspace(tmp_path / "fields")
    note_id = _note_id(99)
    fake = FakeBsk(
        search_card_items=[
            _card(
                note_id,
                title_href="/explore/" + note_id,
                title="标题",
                author="作者",
            )
        ],
        search_links=[],
    )
    driver = _driver(context, fake)
    assert [note["note_id"] for note in driver.search_notes("设计")] == [note_id]
    batch = _batch_reads(fake)
    assert len(batch) == 1
    argv = batch[0]["argv"]
    fields = json.loads(argv[argv.index("--fields-json") + 1])
    by_key = {entry["key"]: entry for entry in fields}
    assert set(by_key) == {"title_href", "cover_href", "title", "author", "list_time"}
    assert by_key["list_time"] == {
        "key": "list_time",
        "selector": ".time",
        "read": "text",
    }
    assert all(
        "a[href*=" not in entry.get("selector", "") for entry in fields
    )
    assert by_key["title_href"] == {
        "key": "title_href",
        "selector": "a.title",
        "read": "attribute",
        "attribute": "href",
    }
    assert by_key["cover_href"] == {
        "key": "cover_href",
        "selector": "a.cover",
        "read": "attribute",
        "attribute": "href",
    }


def test_fix42_batch_cards_service_db_and_response_no_token_leak(tmp_path) -> None:
    ids = [_note_id(i) for i in range(20, 24)]
    items = [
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
        search_card_items=items,
        search_links=[],
        notes=notes_map,
        navigate_reached="load",
    )
    handle = start_single(
        tmp_path / "service",
        settings=service_settings(bsk_exec_fn=fake, llm_opener=FakeLLM()),
    )
    home = make_bsk_home(tmp_path, name="bsk-home-token")
    handle.context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=20)
            + llm_secrets_lines(base_url=LLM_BASE)
        )
        + "\n",
        encoding="utf-8",
    )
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
        assert run["counts"]["loads_used"] == 3
        run_text = json.dumps(client.v1_run(started["run_id"]), ensure_ascii=False)
        assert CANARY not in run_text
        leads_response = client.v1_leads()
        leads_text = json.dumps(leads_response, ensure_ascii=False)
        assert CANARY in leads_text and "xsec_source=pc_search" in leads_text
        for lead in leads_response["leads"]:
            note_id = lead["object_key"].rsplit("|", 1)[-1]
            expected_url = (
                "https://www.xiaohongshu.com/explore/%s?xsec_token=%s&xsec_source=pc_search"
                % (note_id, CANARY)
            )
            assert lead["source_url"] == expected_url
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            source_rows = connection.execute(
                "SELECT canonical_url, source_url FROM sources"
            ).fetchall()
            assert source_rows
            for canonical_url, source_url in source_rows:
                note_id = canonical_url.rsplit("/", 1)[-1]
                assert canonical_url == canonical_note_url(note_id)
                assert source_url == (
                    "https://www.xiaohongshu.com/explore/%s?xsec_token=%s&xsec_source=pc_search"
                    % (note_id, CANARY)
                )
            evidence_rows = connection.execute(
                "SELECT evidence_json FROM observations"
            ).fetchall()
            manifest_rows = connection.execute("SELECT manifest FROM batches").fetchall()
            extended_rows = connection.execute(
                "SELECT extended_json FROM contents"
            ).fetchall()
            assert CANARY not in "".join(row[0] for row in evidence_rows)
            assert CANARY not in "".join(row[0] for row in manifest_rows)
            assert CANARY not in "".join(row[0] for row in extended_rows)
        finally:
            connection.close()
        files = [
            path
            for path in handle.context.base_dir.rglob("*")
            if path.is_file()
        ] + [Path(handle.context.db_path)]
        for path in files:
            if path.suffix.lower() in (".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3"):
                continue
            assert CANARY not in path.read_bytes().decode(
                "utf-8", errors="ignore"
            ), path
    finally:
        handle.stop()


def test_fix42_batch_cards_parse_relative_list_time_and_detail_date(tmp_path) -> None:
    context, _ = _workspace(tmp_path / "time")
    first_id, second_id = _note_id(31), _note_id(32)
    fixed = datetime.fromisoformat("2026-12-24T12:00:00+08:00")
    items = [
        _card(
            first_id,
            title_href="/search_result/%s?xsec_token=%s" % (first_id, CANARY),
            title="求 AI 生图 外包",
            author="作者一",
            list_time="编辑于 3天前 意大利",
        ),
        _card(
            second_id,
            title_href="/search_result/%s?xsec_token=%s" % (second_id, CANARY),
            title="求 AI 模特 图 外包",
            author="作者二",
            list_time="昨天 19:56 广东",
        ),
    ]
    notes_map = {
        first_id: {
            "title": "求 AI 生图 外包",
            "body": "想找靠谱团队做方案，预算充足",
            "date": "3小时前",
            "author_id": AUTHOR_A,
        }
    }
    fake = FakeBsk(
        search_card_items=items,
        search_links=[],
        notes=notes_map,
        navigate_reached="load",
    )
    driver = _driver(context, fake, now_fn=lambda: fixed)
    notes = driver.search_notes("AI 生图 外包")
    assert [note["note_id"] for note in notes] == [first_id, second_id]
    assert notes[0]["published_at"] == "2026-12-21T12:00:00+08:00"
    assert notes[0]["list_time"] == "2026-12-21T12:00:00+08:00"
    assert notes[1]["published_at"] == "2026-12-23T19:56:00+08:00"
    assert notes[1]["list_time"] == "2026-12-23T19:56:00+08:00"
    candidate = driver._search_candidates[first_id]
    assert candidate["published_at"] == "2026-12-21T12:00:00+08:00"
    fetched = driver.fetch_note(first_id, include_comments=False)["note"]
    assert fetched["published_at"] == "2026-12-24T09:00:00+08:00"
    assert fetched["list_time"] == "2026-12-21T12:00:00+08:00"


def test_fix42_batch_cards_reject_malicious_hrefs_and_validate_page(tmp_path) -> None:
    good_id = _note_id(1)
    assert bsk._normalize_note_href(
        "/search_result/%s?xsec_token=%s" % (good_id, CANARY)
    ) == (
        good_id,
        "https://www.xiaohongshu.com/explore/%s?xsec_token=%s&xsec_source=pc_search"
        % (good_id, CANARY),
    )
    for raw in (
        "https://evil.example/explore/" + _note_id(2),
        "//evil.example/explore/" + _note_id(3),
        "https://www.xiaohongshu.com/explore/" + _note_id(4) + "\n",
        "https://www.xiaohongshu.com/explore/" + _note_id(5) + "\x00",
        "https://www.xiaohongshu.com/user/profile/" + AUTHOR_A,
        "https://www.xiaohongshu.com/explore/short",
        "javascript:alert(1)",
        None,
        123,
    ):
        assert bsk._normalize_note_href(raw) is None

    context, _ = _workspace(tmp_path / "malicious")
    cards = [
        _card(
            "unused",
            title_href="https://evil.example/explore/" + _note_id(2),
        ),
        _card(
            "unused",
            title_href="//evil.example/explore/" + _note_id(3),
        ),
        _card(
            "unused",
            title_href="/explore/" + _note_id(4) + "?x=\x00",
        ),
        _card(
            "unused",
            title_href="/user/profile/" + AUTHOR_A,
        ),
    ]
    fake = FakeBsk(search_card_items=cards, search_links=[])
    driver = _driver(context, fake)
    assert driver.search_notes("设计") == []
    assert driver._search_candidates == {}
    assert len(_batch_reads(fake)) >= 1

    valid_id = _note_id(6)
    mixed = [
        _card(
            "unused",
            title_href="https://evil.example/explore/" + _note_id(7),
            cover_href="/explore/" + valid_id + "?x=" + CANARY,
            title="混合卡片",
            author="作者",
        )
    ]
    mixed_context, _ = _workspace(tmp_path / "mixed")
    mixed_fake = FakeBsk(search_card_items=mixed, search_links=[])
    mixed_driver = _driver(mixed_context, mixed_fake)
    mixed_notes = mixed_driver.search_notes("设计")
    assert [note["note_id"] for note in mixed_notes] == [valid_id]
    assert mixed_driver._search_candidates[valid_id]["in_memory_url"].endswith(
        "/explore/%s?x=%s" % (valid_id, CANARY)
    )

    def run_override(index, override, exception, reason):
        case_context, _ = _workspace(
            tmp_path / ("page-check-%d" % index)
        )
        base = FakeBsk(
            search_card_items=[
                _card(
                    valid_id,
                    title_href="/explore/%s?x=%s" % (valid_id, CANARY),
                    title="标题",
                    author="作者",
                )
            ],
            search_links=[],
        )
        state = {"done": False}

        def exec_fn(argv, *args, **kwargs):
            result = base(argv, *args, **kwargs)
            if (
                not state["done"]
                and argv[1] == "read"
                and "--selector" in argv
                and argv[argv.index("--selector") + 1] == "section.note-item"
            ):
                state["done"] = True
                payload = json.loads(result.stdout)
                payload.update(override)
                return base._ok(payload)
            return result

        cfg = bsk.BskConfig.from_workspace(case_context)
        runner = bsk.BskCliRunner(
            case_context,
            cfg,
            exec_fn=exec_fn,
            clock=lambda: 0.0,
            sleep_fn=lambda seconds: None,
        )
        driver = bsk.BskDriver(case_context, cfg, runner=runner)
        with pytest.raises(exception) as caught:
            driver.search_notes("设计")
        if reason is not None:
            assert caught.value.reason == reason
        if exception is bsk.BskHumanRequired:
            assert RiskGuard(case_context).walled() is True
        else:
            assert isinstance(caught.value, bsk.BskEnvironmentError)

    for index, (override, exception, reason) in enumerate(
        [
            (
                {"page_url": "https://evil.example/search_result?keyword=design"},
                bsk.BskEnvironmentError,
                "unexpected_host",
            ),
            (
                {
                    "page_url": "https://www.xiaohongshu.com/search_result?keyword=other"
                },
                bsk.BskHumanRequired,
                "page_identity_changed",
            ),
            (
                {"page_url": "https://www.xiaohongshu.com/login"},
                bsk.BskHumanRequired,
                "login_required",
            ),
            (
                {"page_url": None},
                bsk.BskHumanRequired,
                "page_identity_changed",
            ),
            (
                {"error": "访问受限"},
                bsk.BskHumanRequired,
                None,
            ),
        ]
    ):
        run_override(index, override, exception, reason)

    nonhuman_context, _ = _workspace(tmp_path / "nonhuman-error")
    nonhuman_base = FakeBsk(
        search_card_items=[
            _card(
                valid_id,
                title_href="/explore/%s?x=%s" % (valid_id, CANARY),
            )
        ],
        search_links=[],
    )
    def nonhuman_exec(argv, *args, **kwargs):
        result = nonhuman_base(argv, *args, **kwargs)
        if (
            argv[1] == "read"
            and "--selector" in argv
            and argv[argv.index("--selector") + 1] == "section.note-item"
        ):
            payload = json.loads(result.stdout)
            payload["error"] = "temporary backend error"
            return nonhuman_base._ok(payload)
        return result

    cfg = bsk.BskConfig.from_workspace(nonhuman_context)
    runner = bsk.BskCliRunner(
        nonhuman_context,
        cfg,
        exec_fn=nonhuman_exec,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    nonhuman_driver = bsk.BskDriver(nonhuman_context, cfg, runner=runner)
    assert nonhuman_driver.search_notes("设计") == []


def test_fix42_empty_batch_falls_back_without_spending_link_reads(tmp_path) -> None:
    context, _ = _workspace(tmp_path / "fallback")
    fake = FakeBsk(
        search_card_items=[],
        search_links=[("@e315", "设计需求"), ("@e316", "用户主页")],
    )
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    assert len(_batch_reads(fake)) == 1
    ref_reads = [
        call["argv"][call["argv"].index("--ref") + 1]
        for call in fake.calls
        if call["argv"][0] == "read" and "--ref" in call["argv"]
    ]
    assert ref_reads == ["@e315", "@e316"]
    assert driver._search_link_reads_left == (
        driver.config.max_link_reads - len(ref_reads)
    )


def test_fix42_throttle_only_page_load_actions_and_real_jitter(
    tmp_path, monkeypatch
) -> None:
    context, _ = _workspace(tmp_path / "throttle", min_interval=None)
    cfg = bsk.BskConfig.from_workspace(context)
    assert cfg.min_interval_s == 3.0
    fake = FakeBsk()
    now = {"t": 0.0}
    sleeps = []
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: now["t"],
        sleep_fn=sleeps.append,
    )
    monkeypatch.setattr(
        bsk.random,
        "uniform",
        lambda *args: (_ for _ in ()).throw(AssertionError("jitter called")),
    )
    runner.invoke(["status", "--json"])
    assert sleeps == []
    now["t"] = 2.0
    with pytest.raises(bsk.BskCliError):
        runner.invoke(["sync", "--scope", "scope-1", "--json"])
    runner.read(
        context_id="ctx-1",
        ref="@e1",
        fields=[{"key": "href", "read": "attribute", "attribute": "href"}],
    )
    assert sleeps == []
    assert runner._last_call == 0.0

    runner.open("https://www.xiaohongshu.com/search_result?keyword=test")
    assert sleeps == [1.0]
    assert runner._last_call == 2.0
    runner.navigate(
        "https://www.xiaohongshu.com/explore/" + NOTE_A,
        "ctx-1",
        "obs-0",
    )
    assert sleeps == [1.0, 3.0]
    assert runner._last_call == 2.0
    runner.click("@e1", "ctx-1", "obs-0")
    assert sleeps == [1.0, 3.0, 3.0]
    assert runner._last_call == 2.0

    now["t"] = 100.0
    runner.invoke(["status", "--json"])
    runner.read(
        context_id=fake.context_id,
        ref="@e1",
        fields=[{"key": "href", "read": "attribute", "attribute": "href"}],
    )
    assert sleeps == [1.0, 3.0, 3.0]
    assert runner._last_call == 2.0
    runner.navigate(
        "https://www.xiaohongshu.com/explore/" + NOTE_A,
        "ctx-1",
        "obs-0",
    )
    assert sleeps == [1.0, 3.0, 3.0]
    assert runner._last_call == 100.0

    real_runner = bsk.BskCliRunner(context, cfg, exec_fn=FakeBsk())
    assert real_runner._allow_jitter is True
    bounds = []

    def uniform(low, high):
        bounds.append((low, high))
        return 2.5

    monkeypatch.setattr(bsk.random, "uniform", uniform)
    real_runner._clock = lambda: 1.0
    real_runner._last_call = 0.0
    real_sleeps = []
    real_runner._sleep = real_sleeps.append
    real_runner._throttle()
    assert bounds == [(2.5, 4.5)]
    assert real_sleeps == [1.5]
