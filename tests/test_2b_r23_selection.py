"""Phase 2B #23 synthetic selection identity, pending promotion and cache provenance."""

from __future__ import annotations

import json

import pytest

from deepsale.adapters.xiaohongshu import (
    SEARCH_IDENTITY_VERSION,
    build_post_record,
    canonical_note_url,
    extract_notes_from_payload,
    extract_notes_from_payload_with_stats,
    normalize_note_mapping,
)
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate
from p2a_harness import wait_run
from p2b_harness import AUTHOR_A, NOTE_A, NOTE_B, FakeLLM, FakeTikHub
from test_2b_small_trial import (
    SIDEBAR_SMALL_TRIAL_OPTIONS,
    _open_source,
    _service_workspace,
    _start_handle,
)
from test_2b_tikhub_paid import _open_with_budget, _workspace

NOTE_C = "c" * 24
NOTE_D = "d" * 24
NOTE_E = "e" * 24
NOTE_F = "f" * 24
NOTE_G = "1" * 24
NOTE_H = "2" * 24
PENDING_ID = "3" * 24
PRODUCT_ID = "4" * 24
SHOP_ID = "5" * 24
COMMENT_ID = "6" * 24
SECRET_QUERY = "SYNTHETIC_QUERY_SENTINEL_23"
PENDING_AUTHOR = "7" * 24


def _payload(items):
    return {"code": 200, "data": {"items": items}}


def _extract(item):
    notes, stats = extract_notes_from_payload_with_stats(_payload([item]))
    assert stats["raw_items"] == (
        stats["confirmed"]
        + stats["conflict_or_non_note"]
        + stats["pending"]
        + stats["duplicates"]
    )
    return notes, stats


def test_selection_channels_recall_mixed_page_counts_and_no_url_leak() -> None:
    items = [
        {"note_id": NOTE_A, "title": "A"},
        {"noteId": NOTE_B},
        {
            "note_card": {
                "note_id": NOTE_C,
                "title": "C-card",
                "desc": "C-body",
                "user": {"user_id": AUTHOR_A, "nickname": "作者"},
            }
        },
        {"note": {"id": NOTE_D, "title": "D-note"}},
        {
            "url": "https://www.xiaohongshu.com/explore/%s?xsec_token=%s"
            % (NOTE_E, SECRET_QUERY)
        },
        {"share_url": "/search_result/%s?keyword=%s" % (NOTE_F, SECRET_QUERY)},
        {"id": NOTE_G, "model_type": "note", "title": "G"},
        {"id": NOTE_H, "type": "video", "title": "H"},
        {"id": NOTE_A, "title": "A duplicate"},
        {"id": PENDING_ID, "title": "pending"},
        {"id": PRODUCT_ID, "product_id": PRODUCT_ID, "title": "product"},
        {"id": SHOP_ID, "shop_id": SHOP_ID, "title": "shop"},
        {"id": COMMENT_ID, "cid": COMMENT_ID, "content": "comment"},
        {"id": NOTE_C, "type": "comment", "content": "comment"},
    ]
    notes, stats = extract_notes_from_payload_with_stats(_payload(items))
    assert [note["note_id"] for note in notes] == [
        NOTE_A, NOTE_B, NOTE_C, NOTE_D, NOTE_E, NOTE_F, NOTE_G, NOTE_H,
    ]
    assert stats == {
        "raw_items": 14,
        "confirmed": 8,
        "conflict_or_non_note": 4,
        "pending": 1,
        "duplicates": 1,
    }
    by_id = {note["note_id"]: note for note in notes}
    assert by_id[NOTE_B]["title"] == "" and by_id[NOTE_B]["body"] == ""
    assert by_id[NOTE_C]["title"] == "C-card"
    assert by_id[NOTE_C]["body"] == "C-body"
    assert by_id[NOTE_C]["author_id"] == AUTHOR_A
    assert by_id[NOTE_D]["title"] == "D-note"
    assert by_id[NOTE_E]["title"] == "" and by_id[NOTE_F]["body"] == ""
    dumped = json.dumps({"notes": notes, "stats": stats}, ensure_ascii=False)
    assert SECRET_QUERY not in dumped and "xsec_token" not in dumped
    assert all(
        note_id not in dumped
        for note_id in (PENDING_ID, PRODUCT_ID, SHOP_ID, COMMENT_ID)
    )
    payload = _payload(items)
    assert extract_notes_from_payload(payload) == notes
    # Old generic id+title normalization would have accepted this pending
    # candidate, while top-level-only normalization missed nested note_card
    # recall; the new selector defers the former and preserves the latter.
    assert normalize_note_mapping({"id": PENDING_ID, "title": "pending"}) is not None
    assert normalize_note_mapping(
        {"note_card": {"note_id": NOTE_C, "title": "C-card"}}
    ) is None


@pytest.mark.parametrize(
    "item",
    (
        {"id": PRODUCT_ID, "product_id": PRODUCT_ID, "title": "product"},
        {"id": SHOP_ID, "shop_id": SHOP_ID, "title": "shop"},
        {"id": COMMENT_ID, "cid": COMMENT_ID, "content": "comment"},
        {"id": PRODUCT_ID, "user": {"user_id": PRODUCT_ID}, "title": "author"},
        {"note_id": NOTE_A, "product_id": NOTE_A, "title": "same product"},
        {"note_id": NOTE_A, "id": NOTE_B, "title": "id conflict"},
        {
            "note_id": NOTE_A,
            "note_card": {"note_id": NOTE_B, "title": "card conflict"},
        },
        {
            "note_id": NOTE_A,
            "note_card": {"id": NOTE_B, "title": "card id conflict"},
        },
        {
            "note_id": NOTE_A,
            "url": "https://www.xiaohongshu.com/explore/%s" % NOTE_B,
        },
        {
            "note_id": NOTE_A,
            "url": "/explore/%s" % NOTE_A,
            "share_url": "/search_result/%s" % NOTE_B,
        },
        {
            "note_id": NOTE_A,
            "url": "https://evil.example/explore/%s" % NOTE_A,
        },
        {
            "note_id": NOTE_A,
            "url": "http://www.xiaohongshu.com/explore/%s" % NOTE_A,
        },
        {
            "note_id": NOTE_A,
            "url": "https://www.xiaohongshu.com.evil.example/explore/%s" % NOTE_A,
        },
        {
            "note_id": NOTE_A,
            "url": "https://%s@%s/explore/%s" % (
                "synthetic-user", "www.xiaohongshu.com", NOTE_A,
            ),
        },
        {
            "note_id": NOTE_A,
            "url": "https://www.xiaohongshu.com:443/explore/%s" % NOTE_A,
        },
        {
            "note_id": NOTE_A,
            "url": "//evil.example/explore/%s" % NOTE_A,
        },
        {"url": "explore/%s" % NOTE_A},
        {"note_id": NOTE_A, "url": "explore/%s" % NOTE_A},
        {"url": "/explore/abcdef"},
        {"url": "/explore/%s" % NOTE_A[:-1]},
        {"url": "/search_result/%s0" % NOTE_A},
        {
            "note_id": NOTE_A,
            "url": "https://www.xiaohongshu.com:bad/explore/%s" % NOTE_A,
        },
        {"id": NOTE_A, "type": "shop", "title": "shop type"},
        {"id": NOTE_A, "model_type": "product", "title": "product type"},
    ),
)
def test_selection_conflicts_and_unsafe_links_never_confirm(item) -> None:
    notes, stats = _extract(item)
    assert notes == []
    assert stats["conflict_or_non_note"] == 1
    assert stats["pending"] == 0 and stats["duplicates"] == 0


@pytest.mark.parametrize(
    "item",
    (
        {
            "note_id": NOTE_A,
            "title": "note with related product",
            "product_id": NOTE_B,
            "user": {"user_id": AUTHOR_A, "nickname": "作者"},
        },
        {
            "note_id": NOTE_A,
            "title": "note with nested card",
            "note_card": {"note_id": NOTE_A, "desc": "nested body"},
            "shop_id": NOTE_B,
            "product": {"id": NOTE_C},
        },
        {
            "id": NOTE_A,
            "note_card": {"title": "nested card text identity via root id"},
        },
        {
            "note_id": NOTE_A,
            "url": "https://www.xiaohongshu.com/explore/%s?xsec_token=%s#fragment"
            % (NOTE_A, SECRET_QUERY),
        },
    ),
)
def test_selection_keeps_explicit_notes_with_related_author_product_and_safe_links(
    item,
) -> None:
    notes, stats = _extract(item)
    assert [note["note_id"] for note in notes] == [NOTE_A]
    assert stats["confirmed"] == 1 and stats["conflict_or_non_note"] == 0
    assert SECRET_QUERY not in json.dumps(notes, ensure_ascii=False)


def test_selection_does_not_extract_links_from_arbitrary_text_or_fields() -> None:
    notes, stats = _extract(
        {"id": NOTE_A, "title": "text /explore/%s" % NOTE_B}
    )
    assert notes == []
    assert stats["pending"] == 1 and stats["conflict_or_non_note"] == 0


@pytest.mark.parametrize(
    "item",
    (
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "product": {"productId": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "product": {"product_id": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "product": {"PRODUCT_ID": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "product": {"PRODUCTID": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "shop": {"shopId": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "shop": {"shop_id": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "shop": {"SHOPID": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "author": {"author_id": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "author": {"authorID": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "author": {"user_id": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "author": {"userId": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "user": {"userID": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "comment": {"commentId": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "comment": {"cid": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "product": {"id": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "shop": {"id": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "author": {"id": NOTE_A},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "productID": NOTE_A,
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "PRODUCT_ID": NOTE_A,
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "shopId": NOTE_A,
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "authorID": NOTE_A,
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "USER_ID": NOTE_A,
        },
        {
            "note_id": NOTE_A,
            "title": "note",
            "product": {"productId": NOTE_A},
        },
    ),
)
def test_unified_entity_id_aliases_reject_same_number_candidate(item) -> None:
    notes, stats = _extract(item)
    assert notes == []
    assert stats["conflict_or_non_note"] == 1
    assert stats["pending"] == 0 and stats["duplicates"] == 0


@pytest.mark.parametrize(
    "item",
    (
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "product": {"productId": NOTE_B},
            "shop": {"shopId": NOTE_C},
            "author": {"author_id": AUTHOR_A, "userID": AUTHOR_A},
        },
        {
            "id": NOTE_A,
            "model_type": "note",
            "title": "note",
            "product": {"PRODUCT_ID": NOTE_B},
            "shop": {"shop_id": NOTE_C},
            "author": {"authorID": AUTHOR_A},
        },
        {
            "note_id": NOTE_A,
            "title": "note",
            "user": {"userID": AUTHOR_A},
            "relatedProduct": {"productId": NOTE_B},
        },
        {
            "id": NOTE_A,
            "type": "image",
            "title": "note",
            "related": {"product": {"productId": NOTE_A}},
        },
    ),
)
def test_unified_entity_id_different_related_entities_keep_note(item) -> None:
    notes, stats = _extract(item)
    assert [note["note_id"] for note in notes] == [NOTE_A]
    assert stats["confirmed"] == 1
    assert stats["conflict_or_non_note"] == 0


def test_selection_bad_ipv6_link_does_not_crash_page_and_keeps_good_item() -> None:
    items = [
        {"url": "https://[::1/explore/%s" % NOTE_A},
        {"note_id": NOTE_B, "title": "good"},
    ]
    notes, stats = extract_notes_from_payload_with_stats(_payload(items))
    assert [note["note_id"] for note in notes] == [NOTE_B]
    assert stats == {
        "raw_items": 2,
        "confirmed": 1,
        "conflict_or_non_note": 1,
        "pending": 0,
        "duplicates": 0,
    }


def test_missing_title_search_note_backfills_from_detail_without_fabrication(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    base = FakeTikHub(
        note_ids=[NOTE_A], title="合成真实标题", body="合成真实正文"
    )

    def handler(path, params, headers, timeout_s):
        if path == tikhub.SEARCH_PATH:
            return {
                "status": 200,
                "json": _payload(
                    [{"note_id": NOTE_A, "model_type": "note"}]
                ),
                "error": None,
            }
        return base.get(path, params, headers, timeout_s)

    transport = FakeTikHub(note_ids=[NOTE_A], handler=handler)
    driver = tikhub.TikHubDriver(context, transport=transport)
    driver.bind_task_scope("missing-title")
    notes = driver.search_notes("设计")
    assert len(notes) == 1
    assert notes[0]["note_id"] == NOTE_A
    assert notes[0]["title"] == "" and notes[0]["body"] == ""
    assert [call["path"] for call in transport.calls] == [tikhub.SEARCH_PATH]
    cache_file = next(
        (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    assert cached["queries"]["设计"][0]["title"] == ""
    assert cached["queries"]["设计"][0]["body"] == ""
    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    assert fetched["note"]["title"] == "合成真实标题"
    assert fetched["note"]["body"] == "合成真实正文"
    assert [call["path"] for call in transport.calls] == [
        tikhub.SEARCH_PATH, tikhub.DETAIL_PATH,
    ]


def test_pending_promotion_page_scan_order_dedupe_and_invalid_does_not_block() -> None:
    items = [
        {"id": PRODUCT_ID, "product_id": PRODUCT_ID, "title": "product"},
        {
            "id": NOTE_A,
            "title": "Pending A",
            "desc": "Pending body",
            "user": {"user_id": PENDING_AUTHOR, "nickname": "Pending author"},
        },
        {"id": NOTE_B, "title": "Pending B"},
        {
            "note_id": NOTE_A,
            "desc": "Explicit A",
            "user": {"user_id": AUTHOR_A, "nickname": "确认作者"},
        },
        {"note_id": NOTE_C, "title": "C"},
        {"id": NOTE_B, "title": "Again B"},
        {"id": NOTE_C, "model_type": "note"},
    ]
    notes, stats = extract_notes_from_payload_with_stats(_payload(items))
    assert [note["note_id"] for note in notes] == [NOTE_A, NOTE_C]
    assert notes[0]["title"] == ""
    assert notes[0]["body"] == "Explicit A"
    assert notes[0]["author_id"] == AUTHOR_A
    assert notes[0]["author_display"] == "确认作者"
    dumped = json.dumps(notes, ensure_ascii=False)
    assert "Pending A" not in dumped
    assert "Pending body" not in dumped
    assert "Pending author" not in dumped
    assert stats == {
        "raw_items": 7,
        "confirmed": 2,
        "conflict_or_non_note": 1,
        "pending": 1,
        "duplicates": 3,
    }
    assert NOTE_B not in [note["note_id"] for note in notes]


def test_driver_search_cache_stores_confirmed_only_with_stats_and_leak_free(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    items = [
        {
            "id": NOTE_A,
            "title": "Pending A",
            "desc": "Pending body",
            "user": {"user_id": PENDING_AUTHOR, "nickname": "Pending author"},
        },
        {
            "note_id": NOTE_A,
            "title": "Confirmed A",
            "desc": "Confirmed body",
            "user": {"user_id": AUTHOR_A, "nickname": "Confirmed author"},
        },
        {"note_id": NOTE_B, "title": "B"},
        {
            "url": "https://www.xiaohongshu.com/explore/%s?xsec_token=%s"
            % (NOTE_C, SECRET_QUERY)
        },
        {"id": PENDING_ID, "title": "pending"},
        {"id": PRODUCT_ID, "product_id": PRODUCT_ID, "title": "product"},
        {"id": SHOP_ID, "shop_id": SHOP_ID, "title": "shop"},
        {"id": COMMENT_ID, "cid": COMMENT_ID, "content": "comment"},
        {"id": NOTE_D, "type": "comment", "content": "comment"},
    ]
    transport = FakeTikHub(
        note_ids=[NOTE_A],
        handler=lambda path, params, headers, timeout_s: {
            "status": 200,
            "json": _payload(items),
            "error": None,
        },
    )
    driver = tikhub.TikHubDriver(context, transport=transport)
    driver.bind_task_scope("mixed")
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A, NOTE_B, NOTE_C]
    assert [call["path"] for call in transport.calls] == [tikhub.SEARCH_PATH]
    expected_stats = {
        "raw_items": 9,
        "confirmed": 3,
        "conflict_or_non_note": 4,
        "pending": 1,
        "duplicates": 1,
        "cache_hit": False,
        "raw_distribution_known": True,
    }
    assert driver.stats()["search_selection"] == expected_stats
    assert driver.last_search_stats == expected_stats
    cache_file = next(
        (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    cache_text = cache_file.read_text(encoding="utf-8")
    cached = json.loads(cache_text)
    assert cached["validated_queries"] == ["设计"]
    assert [note["note_id"] for note in cached["queries"]["设计"]] == [
        NOTE_A, NOTE_B, NOTE_C,
    ]
    assert cached["queries"]["设计"][0]["title"] == "Confirmed A"
    assert cached["queries"]["设计"][0]["body"] == "Confirmed body"
    assert cached["queries"]["设计"][0]["author_id"] == AUTHOR_A
    assert "Pending A" not in cache_text
    assert "Pending body" not in cache_text
    assert "Pending author" not in cache_text
    assert SECRET_QUERY not in cache_text
    assert all(
        note_id not in cache_text
        for note_id in (PENDING_ID, PRODUCT_ID, SHOP_ID, COMMENT_ID, NOTE_D)
    )
    second_transport = FakeTikHub(note_ids=[NOTE_A])
    second = tikhub.TikHubDriver(context, transport=second_transport)
    second.bind_task_scope("mixed")
    reused = second.search_notes("设计")
    assert [note["note_id"] for note in reused] == [NOTE_A, NOTE_B, NOTE_C]
    assert second_transport.calls == []
    assert second.reused_searches == 1
    assert second.stats()["search_selection"] == {
        "raw_items": None,
        "confirmed": 3,
        "conflict_or_non_note": None,
        "pending": None,
        "duplicates": None,
        "cache_hit": True,
        "raw_distribution_known": False,
    }


def test_legacy_unvalidated_search_cache_refused_without_request_or_spend(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    first = FakeTikHub(note_ids=[NOTE_A])
    driver = tikhub.TikHubDriver(context, transport=first)
    driver.bind_task_scope("legacy")
    assert [note["note_id"] for note in driver.search_notes("新词")] == [NOTE_A]
    assert len(first.calls) == 1
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0
    cache_file = next(
        (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    legacy_note = dict(cached["queries"]["新词"][0])
    legacy_note["note_id"] = PRODUCT_ID
    legacy_note["title"] = "旧缓存未校验候选"
    cached["queries"]["旧词"] = [legacy_note]
    cached["validated_queries"] = ["新词"]
    cache_file.write_text(
        json.dumps(cached, ensure_ascii=False), encoding="utf-8"
    )
    second_transport = FakeTikHub(note_ids=[NOTE_A])
    second = tikhub.TikHubDriver(context, transport=second_transport)
    second.bind_task_scope("legacy")
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        second.search_notes("旧词")
    assert caught.value.reason == "search_cache_unvalidated"
    assert caught.value.fatal is True
    assert second_transport.calls == []
    assert second.reused_searches == 0
    assert second.last_failure == "search_cache_unvalidated"
    after = EgressGate(context).budget.snapshot()
    assert after == snapshot
    assert "旧词" not in json.loads(
        cache_file.read_text(encoding="utf-8")
    ).get("validated_queries", [])


def _cache_file(context):
    return next(
        (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )


def _old_cache_query_note(cached, *, note_id, title, body):
    note = dict(cached["queries"]["种子"][0])
    note["note_id"] = note_id
    note["title"] = title
    note["body"] = body
    return note


def _seed_legacy_cache(context, task_id):
    seed = FakeTikHub(note_ids=[NOTE_A], comments_per_note=2)
    driver = tikhub.TikHubDriver(context, transport=seed)
    driver.bind_task_scope(task_id)
    driver.search_notes("种子")
    driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    cache_file = _cache_file(context)
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    old_other = _old_cache_query_note(
        cached, note_id=NOTE_B, title="旧有效词", body="旧全局词"
    )
    old_product = _old_cache_query_note(
        cached,
        note_id=PRODUCT_ID,
        title="旧版误选商品",
        body="旧误选正文",
    )
    cached["queries"]["旧误选"] = [old_product]
    cached["queries"]["旧有效"] = [old_other]
    cached["validated_queries"] = ["旧误选", "旧有效"]
    cached.pop("validated_queries_version", None)
    cache_file.write_text(
        json.dumps(cached, ensure_ascii=False), encoding="utf-8"
    )
    return cache_file, old_other


def test_unversioned_validated_queries_cache_refused_then_refresh_upgrades_only_word(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 20)
    cache_file, old_other = _seed_legacy_cache(context, "legacy-version")
    legacy_bytes = cache_file.read_bytes()
    baseline = EgressGate(context).budget.snapshot()
    assert baseline["spent"] == 3

    refused_transport = FakeTikHub(note_ids=[NOTE_A])
    refused = tikhub.TikHubDriver(context, transport=refused_transport)
    refused.bind_task_scope("legacy-version")
    for keyword in ("旧误选", "旧有效"):
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            refused.search_notes(keyword)
        assert caught.value.reason == "search_cache_unvalidated"
        assert caught.value.fatal is True
    assert refused_transport.calls == []
    assert refused.reused_searches == 0
    assert EgressGate(context).budget.snapshot() == baseline
    assert cache_file.read_bytes() == legacy_bytes

    refresh_transport = FakeTikHub(note_ids=[NOTE_A])
    refreshed = tikhub.TikHubDriver(context, transport=refresh_transport)
    refreshed.bind_task_scope("legacy-version", refresh=True)
    fresh_notes = refreshed.search_notes("旧误选")
    assert [note["note_id"] for note in fresh_notes] == [NOTE_A]
    assert [call["path"] for call in refresh_transport.calls] == [
        tikhub.SEARCH_PATH,
    ]
    upgraded = json.loads(cache_file.read_text(encoding="utf-8"))
    assert upgraded["validated_queries"] == ["旧误选"]
    assert upgraded["validated_queries_version"] == SEARCH_IDENTITY_VERSION
    assert upgraded["queries"]["旧有效"] == [old_other]
    assert upgraded["queries"]["旧误选"][0]["note_id"] == NOTE_A
    assert NOTE_A in upgraded["notes"]
    assert len(upgraded["notes"][NOTE_A]["comments"]) == 2
    assert upgraded["notes"][NOTE_A]["comments_state"] == "ok"
    upgraded_bytes = cache_file.read_bytes()
    after_refresh = EgressGate(context).budget.snapshot()
    assert after_refresh["spent"] == 4

    reuse_transport = FakeTikHub(note_ids=[NOTE_A])
    reuse = tikhub.TikHubDriver(context, transport=reuse_transport)
    reuse.bind_task_scope("legacy-version")
    cached_notes = reuse.search_notes("旧误选")
    assert [note["note_id"] for note in cached_notes] == [NOTE_A]
    assert reuse.reused_searches == 1
    assert reuse_transport.calls == []
    assert cache_file.read_bytes() == upgraded_bytes
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        reuse.search_notes("旧有效")
    assert caught.value.reason == "search_cache_unvalidated"
    assert reuse_transport.calls == []
    assert EgressGate(context).budget.snapshot() == after_refresh
    assert cache_file.read_bytes() == upgraded_bytes


def test_stale_identity_version_cache_refused_and_refresh_only_updates_current_word(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    fake = FakeTikHub(note_ids=[NOTE_A])
    driver = tikhub.TikHubDriver(context, transport=fake)
    driver.bind_task_scope("stale-version")
    driver.search_notes("词一")
    driver.search_notes("词二")
    cache_file = _cache_file(context)
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    assert cached["validated_queries"] == ["词一", "词二"]
    cached["validated_queries_version"] = SEARCH_IDENTITY_VERSION - 1
    cache_file.write_text(
        json.dumps(cached, ensure_ascii=False), encoding="utf-8"
    )
    stale_bytes = cache_file.read_bytes()
    baseline = EgressGate(context).budget.snapshot()
    refused_transport = FakeTikHub(note_ids=[NOTE_A])
    refused = tikhub.TikHubDriver(context, transport=refused_transport)
    refused.bind_task_scope("stale-version")
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        refused.search_notes("词一")
    assert caught.value.reason == "search_cache_unvalidated"
    assert refused_transport.calls == []
    assert EgressGate(context).budget.snapshot() == baseline
    assert cache_file.read_bytes() == stale_bytes

    refresh_transport = FakeTikHub(note_ids=[NOTE_A])
    refreshed = tikhub.TikHubDriver(context, transport=refresh_transport)
    refreshed.bind_task_scope("stale-version", refresh=True)
    refreshed.search_notes("词一")
    upgraded = json.loads(cache_file.read_text(encoding="utf-8"))
    assert upgraded["validated_queries"] == ["词一"]
    assert upgraded["validated_queries_version"] == SEARCH_IDENTITY_VERSION
    assert upgraded["queries"]["词二"] == cached["queries"]["词二"]


def test_unmarked_cache_refused_and_current_version_rerun_has_no_duplicate_writes(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    first_transport = FakeTikHub(note_ids=[NOTE_A])
    first = tikhub.TikHubDriver(context, transport=first_transport)
    first.bind_task_scope("unmarked")
    first.search_notes("词甲")
    cache_file = _cache_file(context)
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    cached.pop("validated_queries", None)
    cached.pop("validated_queries_version", None)
    cache_file.write_text(
        json.dumps(cached, ensure_ascii=False), encoding="utf-8"
    )
    unmarked_bytes = cache_file.read_bytes()
    baseline = EgressGate(context).budget.snapshot()
    unmarked_transport = FakeTikHub(note_ids=[NOTE_A])
    unmarked = tikhub.TikHubDriver(context, transport=unmarked_transport)
    unmarked.bind_task_scope("unmarked")
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        unmarked.search_notes("词甲")
    assert caught.value.reason == "search_cache_unvalidated"
    assert unmarked_transport.calls == []
    assert EgressGate(context).budget.snapshot() == baseline
    assert cache_file.read_bytes() == unmarked_bytes

    fresh_context = _workspace(tmp_path / "w2")
    _open_with_budget(fresh_context, 10)
    seed_transport = FakeTikHub(note_ids=[NOTE_A])
    seed_driver = tikhub.TikHubDriver(
        fresh_context, transport=seed_transport
    )
    seed_driver.bind_task_scope("current-version")
    seed_driver.search_notes("当前词")
    fresh_cache = _cache_file(fresh_context)
    fresh_bytes = fresh_cache.read_bytes()
    fresh = json.loads(fresh_bytes.decode("utf-8"))
    assert fresh["validated_queries"] == ["当前词"]
    assert fresh["validated_queries_version"] == SEARCH_IDENTITY_VERSION
    rerun_transport = FakeTikHub(note_ids=[NOTE_B])
    rerun = tikhub.TikHubDriver(
        fresh_context, transport=rerun_transport
    )
    rerun.bind_task_scope("current-version")
    rerun_notes = rerun.search_notes("当前词")
    assert [note["note_id"] for note in rerun_notes] == [NOTE_A]
    assert rerun_transport.calls == []
    assert rerun.reused_searches == 1
    assert fresh_cache.read_bytes() == fresh_bytes
    assert [note["note_id"] for note in json.loads(
        fresh_cache.read_text(encoding="utf-8")
    )["queries"]["当前词"]] == [NOTE_A]


def test_same_post_aligns_across_bsk_and_tikhub_records() -> None:
    # Synthetic alignment check only; no real post or service call is implied.
    note = {
        "note_id": NOTE_A,
        "title": "合成标题",
        "body": "合成正文",
        "cover_text": "",
        "author_id": AUTHOR_A,
        "author_display": "作者",
        "published_at": "2026-12-10T10:00:00+08:00",
        "comments": [],
    }
    bsk = build_post_record("bsk-readonly", note)["fetch"]
    tikhub_record = build_post_record("tikhub-paid", note)["fetch"]
    assert bsk["platform"] == tikhub_record["platform"] == "xiaohongshu"
    assert bsk["object_type"] == tikhub_record["object_type"] == "post"
    assert bsk["stable_source_id"] == tikhub_record["stable_source_id"] == NOTE_A
    assert bsk["canonical_url"] == tikhub_record["canonical_url"] == canonical_note_url(NOTE_A)
    assert "?" not in bsk["canonical_url"]


def test_small_trial_mixed_page_skips_pending_and_invalid_without_detail_quota(
    tmp_path,
) -> None:
    context = _service_workspace(tmp_path / "w")
    base = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    items = [
        {"id": PRODUCT_ID, "product_id": PRODUCT_ID, "title": "product"},
        {"id": PENDING_ID, "title": "pending"},
        # Same-number nested entity aliases must not consume detail slots.
        {
            "id": NOTE_C,
            "type": "image",
            "title": "same product entity id",
            "product": {"productId": NOTE_C},
        },
        {
            "id": NOTE_D,
            "type": "image",
            "title": "same shop entity id",
            "shop": {"shopId": NOTE_D},
        },
        {
            "id": NOTE_E,
            "type": "image",
            "title": "same author entity id",
            "author": {"author_id": NOTE_E},
        },
        # Different-number related product/author fields keep real notes.
        {
            "note_id": NOTE_A,
            "title": "A",
            "product": {"productId": SHOP_ID},
            "shop": {"shopId": PRODUCT_ID},
            "author": {"author_id": AUTHOR_A},
        },
        {
            "type": "image",
            "id": NOTE_B,
            "title": "B",
            "product": {"product_id": COMMENT_ID},
            "author": {"userID": AUTHOR_A},
        },
    ]

    def handler(path, params, headers, timeout_s):
        if path == tikhub.SEARCH_PATH:
            return {"status": 200, "json": _payload(items), "error": None}
        return base.get(path, params, headers, timeout_s)

    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], handler=handler)
    llm = FakeLLM(quote="预算充足")
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "mixed-page",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed"
        assert run["counts"]["posts_fetched"] == 2
        assert [call["path"] for call in transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
            tikhub.COMMENTS_PATH,
            tikhub.DETAIL_PATH,
            tikhub.COMMENTS_PATH,
        ]
        detail_ids = [
            call["params"].get("note_id")
            for call in transport.calls
            if call["path"] == tikhub.DETAIL_PATH
        ]
        assert detail_ids == [NOTE_A, NOTE_B]
        assert EgressGate(context).budget.snapshot()["spent"] == 5
    finally:
        handle.stop()
