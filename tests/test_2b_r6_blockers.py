"""Phase 2B R6 red-team blockers: explicit paid failures, target filtering, comment cache cap."""

from __future__ import annotations

import json

import pytest

from deepsale import source_runs
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate
from deepsale.store import Store
from p2a_harness import rows, wait_run
from p2b_harness import AUTHOR_A, NOTE_A, NOTE_B, FakeLLM, FakeTikHub
from test_2b_small_trial import (
    SIDEBAR_SMALL_TRIAL_OPTIONS,
    _open_source,
    _service_workspace,
    _start_handle,
)
from test_2b_tikhub_paid import FAKE_KEY, _open_with_budget, _workspace


def _search_payload(items, **extra):
    payload = {"code": 200, "data": {"items": items}}
    payload.update(extra)
    return payload


def _comment_payload(note_id, count, *, conflict_at=None):
    comments = []
    for index in range(count):
        entry = {
            "id": "%024x" % (index + 1),
            "content": "合成评论 %d" % index,
            "user": {"user_id": AUTHOR_A, "nickname": "作者"},
            "time": 1700000000000,
        }
        if index == conflict_at:
            entry["note_id"] = NOTE_B
        comments.append(entry)
    return {"status": 200, "json": {"code": 200, "data": {"comments": comments}}, "error": None}


def _cache_docs(context):
    cache_dir = context.base_dir / "cache" / "tikhub_paid"
    if not cache_dir.is_dir():
        return []
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(cache_dir.glob("*.json"))
    ]


@pytest.mark.parametrize(
    ("name", "failure_payload", "expected_reason"),
    (
        (
            "search_outer",
            {"code": 200, "success": False, "data": {"items": []}},
            "search_business_failed",
        ),
        (
            "search_inner",
            {"code": 200, "data": {"success": False, "code": 40013, "items": []}},
            "search_business_failed",
        ),
        (
            "comments_outer",
            {"code": 200, "success": False, "data": {"comments": []}},
            "comment_business_failed",
        ),
        (
            "comments_inner",
            {"code": 200, "data": {"success": False, "code": 40013, "comments": []}},
            "comment_business_failed",
        ),
    ),
)
def test_tikhub_http200_explicit_failure_rejects_before_success_or_retry(
    tmp_path, name, failure_payload, expected_reason
) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    base_transport = FakeTikHub(note_ids=[NOTE_A])

    def handler(path, params, headers, timeout_s):
        if expected_reason == "search_business_failed" and path == tikhub.SEARCH_PATH:
            return {"status": 200, "json": failure_payload, "error": None}
        if expected_reason == "comment_business_failed" and path == tikhub.COMMENTS_PATH:
            return {"status": 200, "json": failure_payload, "error": None}
        return base_transport.get(path, params, headers, timeout_s)

    fake = FakeTikHub(note_ids=[NOTE_A], handler=handler)
    driver = tikhub.TikHubDriver(
        context, transport=fake, max_retries=2, retry_backoff_s=0
    )
    driver.bind_task_scope(name)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        if expected_reason == "search_business_failed":
            driver.search_notes("设计")
        else:
            driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    error = caught.value
    assert error.reason == expected_reason
    assert error.fatal is True and error.retryable is False
    assert error.http_status == 200
    if expected_reason == "search_business_failed":
        assert [call["path"] for call in fake.calls] == [tikhub.SEARCH_PATH]
        assert driver.requests_made == 1 and driver.success_requests == 0
        assert driver.failed_requests == 1 and driver.billable_requests == 1
        assert driver.cost_cents == 1 and driver.last_failure == expected_reason
        assert EgressGate(context).budget.snapshot()["spent"] == 1
        docs = _cache_docs(context)
        assert all(not doc.get("queries") for doc in docs)
    else:
        assert [call["path"] for call in fake.calls] == [
            tikhub.DETAIL_PATH, tikhub.COMMENTS_PATH,
        ]
        assert driver.requests_made == 2 and driver.success_requests == 1
        assert driver.failed_requests == 1 and driver.billable_requests == 2
        assert driver.cost_cents == 2 and driver.last_failure == expected_reason
        assert EgressGate(context).budget.snapshot()["spent"] == 2
        docs = _cache_docs(context)
        entry = next(
            doc["notes"][NOTE_A] for doc in docs if NOTE_A in (doc.get("notes") or {})
        )
        assert entry["note"]["note_id"] == NOTE_A
        assert entry.get("comments_state") != "ok"


def test_tikhub_search_filters_explicit_non_note_users_and_ads(tmp_path) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    items = [
        {
            "id": "1" * 24,
            "model_type": "user",
            "display_title": "假用户",
            "desc": "不应成为笔记",
        },
        {
            "note_id": NOTE_B,
            "model_type": "ad",
            "display_title": "广告",
            "desc": "不应取详情",
        },
        {
            "note_id": NOTE_A,
            "display_title": "合法旧笔记",
            "desc": "合法正文",
            "user": {"user_id": AUTHOR_A},
        },
        {
            "note_id": "2" * 24,
            "model_type": "note",
            "display_title": "合法新笔记",
            "desc": "合法正文",
            "user": {"user_id": AUTHOR_A},
        },
    ]
    fake = FakeTikHub(
        note_ids=[NOTE_A],
        handler=lambda path, params, headers, timeout_s: {
            "status": 200,
            "json": {"code": 200, "data": {"items": items}},
            "error": None,
        },
    )
    driver = tikhub.TikHubDriver(context, transport=fake)
    driver.bind_task_scope("target-filter")
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A, "2" * 24]
    assert [call["path"] for call in fake.calls] == [tikhub.SEARCH_PATH]
    docs = _cache_docs(context)
    cached_ids = {
        item["note_id"]
        for doc in docs
        for value in (doc.get("queries") or {}).values()
        for item in value
    }
    assert cached_ids == {NOTE_A, "2" * 24}


def test_tikhub_first_comment_cache_write_respects_limit_and_identity(tmp_path) -> None:
    context = _workspace(tmp_path / "w1")
    _open_with_budget(context, 20)
    fake = FakeTikHub(note_ids=[NOTE_A], comments_per_note=6)
    driver = tikhub.TikHubDriver(context, transport=fake)
    driver.bind_task_scope("limit-four")
    fetched = driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    assert len(fetched["comments"]) == 4
    entry = _cache_docs(context)[0]["notes"][NOTE_A]
    assert entry["comments_state"] == "ok"
    assert len(entry["comments"]) == 4
    assert entry["note"]["note_id"] == NOTE_A

    context2 = _workspace(tmp_path / "w2")
    _open_with_budget(context2, 20)
    fake2 = FakeTikHub(note_ids=[NOTE_A], comments_per_note=6)
    driver2 = tikhub.TikHubDriver(context2, transport=fake2)
    driver2.bind_task_scope("normal-twenty")
    fetched2 = driver2.fetch_note(NOTE_A, include_comments=True, comment_limit=20)
    assert len(fetched2["comments"]) == 6
    entry2 = _cache_docs(context2)[0]["notes"][NOTE_A]
    assert entry2["comments_state"] == "ok" and len(entry2["comments"]) == 6

    context3 = _workspace(tmp_path / "w3")
    _open_with_budget(context3, 20)
    base_transport = FakeTikHub(note_ids=[NOTE_A], comments_per_note=1)
    conflict = _comment_payload(NOTE_A, 6, conflict_at=5)

    def handler(path, params, headers, timeout_s):
        if path == tikhub.COMMENTS_PATH:
            return conflict
        return base_transport.get(path, params, headers, timeout_s)

    fake3 = FakeTikHub(note_ids=[NOTE_A], handler=handler)
    driver3 = tikhub.TikHubDriver(context3, transport=fake3)
    driver3.bind_task_scope("identity-beyond-limit")
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver3.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    assert caught.value.reason == "comment_identity_mismatch"
    assert caught.value.fatal is True
    assert [call["path"] for call in fake3.calls] == [
        tikhub.DETAIL_PATH, tikhub.COMMENTS_PATH,
    ]
    docs3 = _cache_docs(context3)
    entry3 = next(
        doc["notes"][NOTE_A] for doc in docs3 if NOTE_A in (doc.get("notes") or {})
    )
    assert entry3["note"]["note_id"] == NOTE_A
    assert entry3["comments_state"] != "ok"


def test_small_trial_http200_business_failure_stops_at_one_and_three(tmp_path) -> None:
    search_context = _service_workspace(tmp_path / "w1")
    base_transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def search_failure(path, params, headers, timeout_s):
        if path == tikhub.SEARCH_PATH:
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "success": False,
                    "data": {"items": [
                        {
                            "note_id": NOTE_A,
                            "display_title": "合成",
                            "desc": "合成正文",
                            "user": {"user_id": AUTHOR_A},
                        },
                    ]},
                },
                "error": None,
            }
        return base_transport.get(path, params, headers, timeout_s)

    search_transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], handler=search_failure)
    search_llm = FakeLLM(quote="预算充足")
    handle = _start_handle(search_context, search_transport, search_llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "search-explicit-fail",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        from p2a_harness import wait_run
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed"
        assert run["error"] == "tikhub_search_failed: search_business_failed"
        assert [call["path"] for call in search_transport.calls] == [
            tikhub.SEARCH_PATH,
        ]
        assert search_llm.calls == 0
        snapshot = EgressGate(search_context).budget.snapshot()
        assert snapshot["spent"] == 1 and snapshot["reserved"] == 0
    finally:
        handle.stop()


@pytest.mark.parametrize(
    ("name", "failure_payload", "expected_reason"),
    (
        (
            "search_status_403",
            {
                "code": 200,
                "status": 403,
                "data": {"items": []},
            },
            "search_business_failed",
        ),
        (
            "search_data_error_dict",
            {
                "code": 200,
                "data": {
                    "error": {"code": 40013, "message": "SENSITIVE_SENTINEL_21"},
                    "items": [],
                },
            },
            "search_business_failed",
        ),
        (
            "comments_status_403",
            {
                "code": 200,
                "status": 403,
                "data": {"comments": []},
            },
            "comment_business_failed",
        ),
        (
            "comments_data_error_dict",
            {
                "code": 200,
                "data": {
                    "error": {"code": 40013, "message": "SENSITIVE_SENTINEL_21"},
                    "comments": [],
                },
            },
            "comment_business_failed",
        ),
    ),
)
def test_tikhub_envelope_status_and_error_markers_stop_before_success_or_cache(
    tmp_path, name, failure_payload, expected_reason
) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    base_transport = FakeTikHub(note_ids=[NOTE_A])

    def handler(path, params, headers, timeout_s):
        if expected_reason == "search_business_failed" and path == tikhub.SEARCH_PATH:
            return {"status": 200, "json": failure_payload, "error": None}
        if expected_reason == "comment_business_failed" and path == tikhub.COMMENTS_PATH:
            return {"status": 200, "json": failure_payload, "error": None}
        return base_transport.get(path, params, headers, timeout_s)

    fake = FakeTikHub(note_ids=[NOTE_A], handler=handler)
    driver = tikhub.TikHubDriver(
        context, transport=fake, max_retries=2, retry_backoff_s=0
    )
    driver.bind_task_scope(name)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        if expected_reason == "search_business_failed":
            driver.search_notes("设计")
        else:
            driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    error = caught.value
    assert error.reason == expected_reason
    assert error.fatal is True and error.retryable is False
    assert error.http_status == 200
    assert "SENSITIVE_SENTINEL_21" not in str(error)
    if expected_reason == "search_business_failed":
        assert [call["path"] for call in fake.calls] == [tikhub.SEARCH_PATH]
        assert driver.requests_made == 1 and driver.success_requests == 0
        docs = _cache_docs(context)
        assert all(not doc.get("queries") for doc in docs)
    else:
        assert [call["path"] for call in fake.calls] == [
            tikhub.DETAIL_PATH, tikhub.COMMENTS_PATH,
        ]
        assert driver.requests_made == 2 and driver.success_requests == 1
        docs = _cache_docs(context)
        entry = next(
            doc["notes"][NOTE_A] for doc in docs if NOTE_A in (doc.get("notes") or {})
        )
        assert entry["note"]["note_id"] == NOTE_A
        assert entry.get("comments_state") != "ok"
    assert all(
        "SENSITIVE_SENTINEL_21" not in json.dumps(doc, ensure_ascii=False)
        for doc in _cache_docs(context)
    )


@pytest.mark.parametrize(
    ("case_index", "empty"),
    list(enumerate([None, "", "   ", [], {}, False, 0])),
)
def test_tikhub_search_and_comments_accept_empty_error_fields(
    tmp_path, case_index, empty
) -> None:
    context = _workspace(
        tmp_path / "w"
    )
    _open_with_budget(context, 10)
    detail = FakeTikHub(note_ids=[NOTE_A]).get(
        tikhub.DETAIL_PATH, {"note_id": NOTE_A}, {}, 1
    )

    def handler(path, params, headers, timeout_s):
        if path == tikhub.SEARCH_PATH:
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "error": empty,
                    "data": {
                        "error": empty,
                        "items": [
                            {
                                "note_id": NOTE_A,
                                "display_title": "合法图文",
                                "desc": "合法正文",
                                "user": {"user_id": AUTHOR_A},
                            },
                        ],
                    },
                },
                "error": None,
            }
        if path == tikhub.DETAIL_PATH:
            return detail
        if path == tikhub.COMMENTS_PATH:
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "error": empty,
                    "data": {
                        "error": empty,
                        "comments": [
                            {
                                "id": "%024x" % 1,
                                "content": "合法评论",
                                "user": {"user_id": AUTHOR_A, "nickname": "作者"},
                                "time": 1700000000000,
                            },
                        ],
                    },
                },
                "error": None,
            }
        return {"status": 0, "json": None, "error": "path_forbidden"}

    driver = tikhub.TikHubDriver(
        context, transport=FakeTikHub(note_ids=[NOTE_A], handler=handler)
    )
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    fetched = driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    assert len(fetched["comments"]) == 1


def test_tikhub_search_filters_explicit_comment_and_reply_targets(tmp_path) -> None:
    context = _workspace(tmp_path / "w")
    _open_with_budget(context, 10)
    items = [
        {
            "note_id": NOTE_A,
            "display_title": "合法图文",
            "desc": "合法正文",
            "user": {"user_id": AUTHOR_A},
        },
        {
            "id": "1" * 24,
            "type": "comment",
            "content": "合成评论",
            "comment_id": "1" * 24,
            "user": {"user_id": "2" * 24},
        },
        {
            "id": "3" * 24,
            "desc": "合成评论",
            "target_type": "comment",
            "comment_id": "3" * 24,
            "user": {"user_id": "4" * 24},
        },
        {
            "id": "5" * 24,
            "model_type": "comment",
            "title": "回复",
            "comment_id": "5" * 24,
        },
        {
            "id": "6" * 24,
            "object_type": "reply",
            "desc": "回复",
            "comment_id": "6" * 24,
        },
        {
            "note_id": "7" * 24,
            "model_type": "note",
            "type": "video",
            "display_title": "合法视频",
            "desc": "合法视频正文",
            "user": {"user_id": AUTHOR_A},
        },
        {
            "note_id": "8" * 24,
            "type": "image",
            "display_title": "合法图文",
            "desc": "合法图文正文",
            "user": {"user_id": AUTHOR_A},
        },
    ]
    fake = FakeTikHub(
        note_ids=[NOTE_A],
        handler=lambda path, params, headers, timeout_s: {
            "status": 200,
            "json": {"code": 200, "data": {"items": items}},
            "error": None,
        },
    )
    driver = tikhub.TikHubDriver(context, transport=fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [
        NOTE_A, "7" * 24, "8" * 24,
    ]
    assert [call["path"] for call in fake.calls] == [tikhub.SEARCH_PATH]


def test_small_trial_status_and_error_dict_stop_search_one_and_comments_three(
    tmp_path,
) -> None:
    search_variants = (
        ("search_status_403", {"status": 403, "data": {"items": []}}),
        (
            "search_error_dict",
            {
                "data": {
                    "error": {"code": 40013, "message": "SENSITIVE_SENTINEL_21"},
                    "items": [],
                },
            },
        ),
    )
    for case_index, (label, failure) in enumerate(search_variants):
        context = _service_workspace(tmp_path / ("s%d" % case_index))
        base_transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

        def search_failure(path, params, headers, timeout_s, _failure=failure):
            if path == tikhub.SEARCH_PATH:
                payload = {"code": 200}
                payload.update(_failure)
                return {"status": 200, "json": payload, "error": None}
            return base_transport.get(path, params, headers, timeout_s)

        transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], handler=search_failure)
        llm = FakeLLM(quote="预算充足")
        handle = _start_handle(context, transport, llm)
        try:
            client = handle.client()
            _open_source(client, budget_cents=20)
            started = client.v1_start_run(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": label,
                    "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
                }
            )
            run = wait_run(client, started["run_id"], timeout=20)
            assert run["status"] == "failed"
            assert run["error"] == "tikhub_search_failed: search_business_failed"
            assert [call["path"] for call in transport.calls] == [tikhub.SEARCH_PATH]
            assert llm.calls == 0
            assert EgressGate(context).budget.snapshot()["spent"] == 1
            assert all(not doc.get("queries") for doc in _cache_docs(context))
            assert "SENSITIVE_SENTINEL_21" not in json.dumps(run, ensure_ascii=False)
        finally:
            handle.stop()

    comment_variants = (
        ("comment_status_403", {"status": 403, "data": {"comments": []}}),
        (
            "comment_error_dict",
            {
                "data": {
                    "error": {"code": 40013, "message": "SENSITIVE_SENTINEL_21"},
                    "comments": [
                        {
                            "id": "%024x" % 1,
                            "content": "不应采用",
                            "user": {"user_id": AUTHOR_A, "nickname": "作者"},
                            "time": 1700000000000,
                        },
                    ],
                },
            },
        ),
    )
    for case_index, (label, failure) in enumerate(comment_variants):
        context = _service_workspace(tmp_path / ("c%d" % case_index))
        base_transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

        def comment_failure(path, params, headers, timeout_s, _failure=failure):
            if path == tikhub.COMMENTS_PATH:
                payload = {"code": 200}
                payload.update(_failure)
                return {"status": 200, "json": payload, "error": None}
            return base_transport.get(path, params, headers, timeout_s)

        transport = FakeTikHub(
            note_ids=[NOTE_A, NOTE_B], handler=comment_failure
        )
        llm = FakeLLM(quote="预算充足")
        handle = _start_handle(context, transport, llm)
        try:
            client = handle.client()
            _open_source(client, budget_cents=20)
            started = client.v1_start_run(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": label,
                    "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
                }
            )
            run = wait_run(client, started["run_id"], timeout=20)
            assert run["status"] == "failed"
            assert run["error"] == "tikhub_comments_failed: comment_business_failed"
            assert [call["path"] for call in transport.calls] == [
                tikhub.SEARCH_PATH,
                tikhub.DETAIL_PATH,
                tikhub.COMMENTS_PATH,
            ]
            assert llm.calls == 0
            assert run["counts"]["posts_fetched"] == 0
            assert EgressGate(context).budget.snapshot()["spent"] == 3
            docs = _cache_docs(context)
            entry = next(
                doc["notes"][NOTE_A]
                for doc in docs
                if NOTE_A in (doc.get("notes") or {})
            )
            assert entry["note"]["note_id"] == NOTE_A
            assert entry["comments_state"] != "ok"
            assert "SENSITIVE_SENTINEL_21" not in json.dumps(run, ensure_ascii=False)
            assert all(
                "SENSITIVE_SENTINEL_21" not in json.dumps(doc, ensure_ascii=False)
                for doc in docs
            )
        finally:
            handle.stop()

    comment_context = _service_workspace(tmp_path / "w2")
    base_transport2 = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)

    def comment_failure(path, params, headers, timeout_s):
        if path == tikhub.COMMENTS_PATH:
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "data": {
                        "success": False,
                        "code": 40013,
                        "comments": [
                            {
                                "id": "%024x" % 1,
                                "content": "不应采用",
                                "user": {"user_id": AUTHOR_A, "nickname": "作者"},
                                "time": 1700000000000,
                            },
                        ],
                    },
                },
                "error": None,
            }
        return base_transport2.get(path, params, headers, timeout_s)

    comment_transport = FakeTikHub(
        note_ids=[NOTE_A, NOTE_B], handler=comment_failure
    )
    comment_llm = FakeLLM(quote="预算充足")
    handle = _start_handle(comment_context, comment_transport, comment_llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "comment-explicit-fail",
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed"
        assert run["error"] == "tikhub_comments_failed: comment_business_failed"
        assert [call["path"] for call in comment_transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
            tikhub.COMMENTS_PATH,
        ]
        assert comment_llm.calls == 0
        assert run["counts"]["posts_fetched"] == 0
        snapshot = EgressGate(comment_context).budget.snapshot()
        assert snapshot["spent"] == 3 and snapshot["reserved"] == 0
        docs = _cache_docs(comment_context)
        entry = next(
            doc["notes"][NOTE_A] for doc in docs if NOTE_A in (doc.get("notes") or {})
        )
        assert entry["note"]["note_id"] == NOTE_A
        assert entry["comments_state"] != "ok"
    finally:
        handle.stop()


@pytest.mark.parametrize(
    ("name", "tamper"),
    (
        ("missing_options", lambda config: config.pop("options", None)),
        ("null_options", lambda config: config.update(options=None)),
        ("list_options", lambda config: config.update(options=[])),
        ("empty_options", lambda config: config.update(options={})),
        ("incomplete_options", lambda config: config["options"].pop("include_comments")),
        ("wrong_type_options", lambda config: config["options"].update(max_requests=True)),
    ),
)
def test_paid_worker_rejects_corrupted_persisted_config_before_request(
    tmp_path, monkeypatch, name, tamper
) -> None:
    context = _service_workspace(tmp_path / "w")
    transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=1)
    llm = FakeLLM(quote="预算充足")
    original_worker = source_runs.run_real_worker

    def tampered_worker(state, run_id, event):
        with state.db_lock:
            store = Store.open(state.context)
            try:
                row = store._connection.execute(
                    "SELECT config_json FROM runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                config = json.loads(row["config_json"] or "{}")
                tamper(config)
                store._connection.execute(
                    "UPDATE runs SET config_json = ? WHERE run_id = ?",
                    (json.dumps(config, ensure_ascii=False), run_id),
                )
                store._connection.commit()
            finally:
                store.close()
        return original_worker(state, run_id, event)

    monkeypatch.setattr(source_runs, "run_real_worker", tampered_worker)
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        baseline = EgressGate(context).budget.snapshot()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "persisted-" + name,
                "options": SIDEBAR_SMALL_TRIAL_OPTIONS,
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "failed"
        assert run["error"].startswith("invalid_options:")
        assert transport.calls == []
        assert llm.calls == 0
        assert EgressGate(context).budget.snapshot() == baseline
        assert EgressGate(context).outbound_count() == 0
        assert rows(handle, "SELECT COUNT(*) AS n FROM observations")[0]["n"] == 0
    finally:
        handle.stop()


def test_normal_paid_batch_without_options_uses_stored_full_options_format(
    tmp_path, monkeypatch
) -> None:
    context = _service_workspace(tmp_path / "w")
    transport = FakeTikHub(note_ids=[NOTE_A], comments_per_note=1)
    llm = FakeLLM(quote="预算充足")
    original_worker = source_runs.run_real_worker
    seen = []

    def capture_worker(state, run_id, event):
        with state.db_lock:
            store = Store.open(state.context)
            try:
                row = store._connection.execute(
                    "SELECT config_json FROM runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                seen.append(json.loads(row["config_json"] or "{}"))
            finally:
                store.close()
        return original_worker(state, run_id, event)

    monkeypatch.setattr(source_runs, "run_real_worker", capture_worker)
    handle = _start_handle(context, transport, llm)
    try:
        client = handle.client()
        _open_source(client, budget_cents=20)
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "normal-no-options",
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        assert run["status"] == "completed"
        assert len(seen) == 1
        assert set(seen[0]["options"]) == set(source_runs.SOURCE_DEFAULTS["tikhub"])
        assert seen[0]["options"]["small_trial"] is False
        assert seen[0]["options"]["max_cost_cents"] is None
        assert [call["path"] for call in transport.calls] == [
            tikhub.SEARCH_PATH,
            tikhub.DETAIL_PATH,
            tikhub.COMMENTS_PATH,
        ]
        assert llm.calls >= 1
    finally:
        handle.stop()


@pytest.mark.parametrize(
    ("model_type", "expected"),
    (
        ("note", 1),
        ("live", 0),
        ("shop", 0),
        ("product", 0),
        ("user", 0),
        ("comment", 0),
    ),
)
def test_extract_notes_requires_confirmed_note_model_type(
    model_type, expected
) -> None:
    payload = {
        "code": 200,
        "data": {
            "items": [
                {
                    "model_type": model_type,
                    "id": "a" * 24,
                    "title": "synthetic",
                }
            ]
        },
    }
    notes = tikhub.extract_notes_from_payload(payload)
    assert len(notes) == expected


@pytest.mark.parametrize(
    ("extra", "expected"),
    (
        # Generic id + title with no note identity evidence is deferred, not
        # fetched; explicit note_id or confirmed note-like type makes id valid.
        ({}, 0),
        ({"note_id": "a" * 24}, 1),
        ({"type": "normal"}, 1),
        ({"type": "video"}, 1),
        ({"type": "image"}, 1),
        ({"model_type": "note", "type": "video"}, 1),
        ({"type": "live"}, 0),
        ({"type": "shop"}, 0),
        ({"type": "product"}, 0),
        ({"type": "unknown_target"}, 0),
        ({"target_type": "comment"}, 0),
        ({"comment_id": "a" * 24}, 0),
        ({"model_type": "note", "type": "comment"}, 0),
    ),
)
def test_extract_notes_generic_id_uses_confirmed_note_type_fields(
    extra, expected
) -> None:
    item = {
        "id": "a" * 24,
        "title": "synthetic",
        "desc": "synthetic desc",
    }
    item.update(extra)
    payload = {"code": 200, "data": {"items": [item]}}
    notes = tikhub.extract_notes_from_payload(payload)
    assert len(notes) == expected
