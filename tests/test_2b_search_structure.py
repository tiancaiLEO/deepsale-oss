"""Phase 2B shared bounded search structure validation and accounting."""

from __future__ import annotations

import json

import pytest

from deepsale.adapters.xiaohongshu import SEARCH_IDENTITY_VERSION
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate
from p2b_harness import AUTHOR_A, NOTE_A, FakeTikHub
from test_2b_tikhub_paid import _open_with_budget, _workspace

PENDING_ID = "9" * 24


def _item():
    return {
        "note_id": NOTE_A,
        "display_title": "合成标题",
        "desc": "合成正文",
        "user": {"user_id": AUTHOR_A},
    }


def _payload(value):
    return {"code": 200, "data": value}


def _cache_docs(context):
    cache_dir = context.base_dir / "cache" / "tikhub_paid"
    if not cache_dir.is_dir():
        return []
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(cache_dir.glob("*.json"))
    ]


def _driver_for_payload(tmp_path, payload, *, max_retries=2):
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout_s: {
            "status": 200,
            "json": payload,
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(
        context,
        transport=fake,
        max_retries=max_retries,
        retry_backoff_s=0,
    )
    driver.bind_task_scope("search-structure")
    return context, driver, fake


@pytest.mark.parametrize(
    ("name", "payload"),
    (
        ("data_list", _payload([_item()])),
        ("data_items", _payload({"items": [_item()]})),
        ("data_notes", _payload({"notes": [_item()]})),
        ("data_list_key", _payload({"list": [_item()]})),
        ("data_results", _payload({"results": [_item()]})),
        ("data_note_list", _payload({"note_list": [_item()]})),
        ("data_data_list", _payload({"data": [_item()]})),
        ("data_data_items", _payload({"data": {"items": [_item()]}})),
        ("data_data_notes", _payload({"data": {"notes": [_item()]}})),
    ),
)
def test_search_accepts_bounded_single_and_two_layer_lists(
    tmp_path, name, payload
) -> None:
    context, driver, fake = _driver_for_payload(tmp_path, payload)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    assert [call["path"] for call in fake.calls] == [tikhub.SEARCH_PATH]
    assert driver.requests_made == 1
    assert driver.success_requests == 1 and driver.failed_requests == 0
    assert driver.billable_requests == 1 and driver.cost_cents == 1
    assert driver.last_failure is None
    assert driver.last_search_stats == {
        "raw_items": 1,
        "confirmed": 1,
        "conflict_or_non_note": 0,
        "pending": 0,
        "duplicates": 0,
        "cache_hit": False,
        "raw_distribution_known": True,
    }
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0
    docs = _cache_docs(context)
    assert len(docs) == 1
    assert docs[0]["queries"]["设计"][0]["note_id"] == NOTE_A
    assert docs[0]["validated_queries"] == ["设计"]
    assert docs[0]["validated_queries_version"] == SEARCH_IDENTITY_VERSION


@pytest.mark.parametrize(
    ("name", "payload"),
    (
        ("data_list", _payload([])),
        ("data_items", _payload({"items": []})),
        ("data_data_list", _payload({"data": []})),
        ("data_data_notes", _payload({"data": {"notes": []}})),
    ),
)
def test_legal_empty_page_succeeds_and_is_not_malformed(
    tmp_path, name, payload
) -> None:
    context, driver, fake = _driver_for_payload(tmp_path, payload)
    notes = driver.search_notes("设计")
    assert notes == []
    assert [call["path"] for call in fake.calls] == [tikhub.SEARCH_PATH]
    assert driver.requests_made == 1
    assert driver.success_requests == 1 and driver.failed_requests == 0
    assert driver.cost_cents == 1
    assert driver.last_failure is None
    assert driver.last_search_stats["raw_items"] == 0
    assert driver.last_search_stats["confirmed"] == 0
    assert driver.last_search_stats["pending"] == 0
    docs = _cache_docs(context)
    assert docs[0]["queries"]["设计"] == []
    assert docs[0]["validated_queries"] == ["设计"]
    assert EgressGate(context).budget.snapshot()["spent"] == 1


def test_all_pending_page_is_valid_success_distinct_from_empty(tmp_path) -> None:
    payload = _payload(
        {"data": {"notes": [{"id": PENDING_ID, "title": "待确认"}]}}
    )
    context, driver, fake = _driver_for_payload(tmp_path, payload)
    notes = driver.search_notes("设计")
    assert notes == []
    assert [call["path"] for call in fake.calls] == [tikhub.SEARCH_PATH]
    assert driver.success_requests == 1 and driver.failed_requests == 0
    assert driver.cost_cents == 1
    assert driver.last_failure is None
    assert driver.last_search_stats == {
        "raw_items": 1,
        "confirmed": 0,
        "conflict_or_non_note": 0,
        "pending": 1,
        "duplicates": 0,
        "cache_hit": False,
        "raw_distribution_known": True,
    }
    docs = _cache_docs(context)
    assert docs[0]["queries"]["设计"] == []
    assert EgressGate(context).budget.snapshot()["spent"] == 1


@pytest.mark.parametrize(
    ("name", "payload"),
    (
        ("missing_data", {"code": 200}),
        ("top_level_items", {"code": 200, "items": [_item()]}),
        ("data_none", _payload(None)),
        ("data_string", _payload("bad")),
        ("data_empty_dict", _payload({})),
        ("data_unknown_list", _payload({"other": [_item()]})),
        ("data_items_dict", _payload({"items": {"a": 1}})),
        ("data_items_string", _payload({"items": "bad"})),
        ("data_items_none", _payload({"items": None})),
        (
            "conflict_data_items_notes",
            _payload({"items": [_item()], "notes": [_item()]}),
        ),
        (
            "conflict_direct_nested",
            _payload(
                {"items": [_item()], "data": {"items": [_item()]}}
            ),
        ),
        (
            "conflict_direct_nested_list",
            _payload({"items": [_item()], "data": [_item()]}),
        ),
        ("nested_string", _payload({"data": "bad"})),
        ("nested_empty", _payload({"data": {}})),
        ("nested_unknown_list", _payload({"data": {"other": [_item()]}})),
        (
            "nested_items_string",
            _payload({"data": {"items": "bad"}}),
        ),
        (
            "nested_conflict",
            _payload({"data": {"items": [_item()], "notes": [_item()]}}),
        ),
        (
            "too_deep",
            _payload({"data": {"data": {"items": [_item()]}}}),
        ),
        ("payload_list", [_item()]),
        ("payload_string", "not-an-object"),
    ),
)
def test_malformed_search_fails_single_attempt_and_is_not_success(
    tmp_path, name, payload
) -> None:
    context, driver, fake = _driver_for_payload(tmp_path, payload)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.search_notes("设计")
    error = caught.value
    assert error.reason == "search_unparseable"
    assert error.fatal is True and error.retryable is False
    assert error.http_status == 200
    assert [call["path"] for call in fake.calls] == [tikhub.SEARCH_PATH]
    assert driver.requests_made == 1
    assert driver.success_requests == 0 and driver.failed_requests == 1
    assert driver.billable_requests == 1 and driver.cost_cents == 1
    assert driver.last_failure == "search_unparseable"
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0
    assert driver.stats()["success_requests"] == 0
    assert driver.stats()["failed_requests"] == 1
    assert driver.stats()["cost_cents"] == 1
    assert all(not doc.get("queries") for doc in _cache_docs(context))


def test_business_failure_with_two_layer_list_stops_before_parse(tmp_path) -> None:
    payload = {
        "code": 200,
        "success": False,
        "data": {"data": {"items": [_item()]}},
    }
    context, driver, fake = _driver_for_payload(tmp_path, payload)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.search_notes("设计")
    error = caught.value
    assert error.reason == "search_business_failed"
    assert error.fatal is True and error.retryable is False
    assert error.http_status == 200
    assert [call["path"] for call in fake.calls] == [tikhub.SEARCH_PATH]
    assert driver.success_requests == 0 and driver.failed_requests == 1
    assert driver.billable_requests == 1 and driver.cost_cents == 1
    assert driver.last_failure == "search_business_failed"
    assert EgressGate(context).budget.snapshot()["spent"] == 1
    assert all(not doc.get("queries") for doc in _cache_docs(context))


def test_malformed_search_does_not_rewrite_existing_cache(tmp_path) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    initial_transport = FakeTikHub(
        note_ids=[NOTE_A],
        handler=lambda path, params, headers, timeout_s: {
            "status": 200,
            "json": _payload({"items": [_item()]}),
            "error": None,
        },
    )
    initial = tikhub.TikHubDriver(context, transport=initial_transport)
    initial.bind_task_scope("existing-cache")
    assert [note["note_id"] for note in initial.search_notes("旧词")] == [NOTE_A]
    cache_file = next(
        (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    before_bytes = cache_file.read_bytes()
    before = EgressGate(context).budget.snapshot()

    malformed_transport = FakeTikHub(
        handler=lambda path, params, headers, timeout_s: {
            "status": 200,
            "json": _payload({"items": "bad"}),
            "error": None,
        }
    )
    malformed = tikhub.TikHubDriver(context, transport=malformed_transport)
    malformed.bind_task_scope("existing-cache", refresh=True)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        malformed.search_notes("新词")
    assert caught.value.reason == "search_unparseable"
    assert malformed.success_requests == 0 and malformed.failed_requests == 1
    assert malformed.cost_cents == 1
    assert [call["path"] for call in malformed_transport.calls] == [
        tikhub.SEARCH_PATH,
    ]
    assert cache_file.read_bytes() == before_bytes
    after = EgressGate(context).budget.snapshot()
    assert after["spent"] == before["spent"] + 1
    docs = json.loads(cache_file.read_text(encoding="utf-8"))
    assert docs["queries"]["旧词"][0]["note_id"] == NOTE_A
    assert "新词" not in docs["queries"]
    assert docs["validated_queries"] == ["旧词"]

    reuse_transport = FakeTikHub(note_ids=[NOTE_A])
    reuse = tikhub.TikHubDriver(context, transport=reuse_transport)
    reuse.bind_task_scope("existing-cache")
    assert [note["note_id"] for note in reuse.search_notes("旧词")] == [NOTE_A]
    assert reuse_transport.calls == []
    assert reuse.reused_searches == 1
    assert cache_file.read_bytes() == before_bytes
