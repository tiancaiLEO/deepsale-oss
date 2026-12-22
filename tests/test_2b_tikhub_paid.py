"""Phase 2B: TikHub paid read-only driver fail-closed budget and plan limits."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import BudgetLedger, EgressGate
from deepsale.workspace import WorkspaceContext
from p2b_harness import (
    AUTHOR_A,
    NOTE_A,
    NOTE_B,
    TOKEN_MARK,
    FakeTikHub,
    app_v2_detail_data,
    app_v2_detail_payload,
)

FAKE_KEY = "fake-tikhub-key-0000"


def _workspace(tmp_path: Path, *, credential: bool = True):
    context = WorkspaceContext.open(
        tmp_path / "inst", mode="self-hosted", client="default", create=True
    )
    if credential:
        context.secrets_path.write_text(
            "DEEPSALE_TIKHUB_API_KEY=%s\n" % FAKE_KEY, encoding="utf-8"
        )
    return context


def _open_with_budget(context, cents: int) -> EgressGate:
    gate = EgressGate(context)
    gate.budget.set_budget(cents)
    gate.open()
    return gate


def test_tikhub_default_closed_zero_requests_and_missing_credential(tmp_path) -> None:
    context = _workspace(tmp_path, credential=False)
    view = tikhub.tikhub_status(context)
    assert view["available"] is False and view["enabled"] is False
    assert view["status"] == "disabled" and view["configured"] is False
    assert view["budget"]["budget_cents"] == 0
    with pytest.raises(tikhub.TikHubConfigError):
        tikhub.TikHubConfig.from_workspace(context)

    context.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=%s\n" % FAKE_KEY, encoding="utf-8"
    )
    fake = FakeTikHub()
    driver = tikhub.TikHubDriver(context, transport=fake)
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "egress_closed"
    assert fake.calls == []
    assert EgressGate(context).budget.snapshot()["spent"] == 0

    # Opening the gate without credentials still fails closed.
    gate = EgressGate(context)
    gate.budget.set_budget(10)
    gate.open()
    context.secrets_path.write_text("# no credential\n", encoding="utf-8")
    view = tikhub.tikhub_status(context)
    assert view["available"] is False and view["status"] == "credential_missing"
    with pytest.raises(tikhub.TikHubConfigError):
        tikhub.TikHubDriver(context, transport=fake)
    assert fake.calls == []


def test_tikhub_request_builder_get_no_body_fixed_host_and_no_redirect(tmp_path, monkeypatch) -> None:
    import urllib.request
    import urllib.parse

    request = tikhub.UrllibTikHubTransport.build_request(
        tikhub.DETAIL_PATH,
        {"note_id": NOTE_A},
        {"Authorization": "Bearer " + FAKE_KEY, "Accept": "application/json"},
    )
    assert request is not None
    assert request.method == "GET"
    assert request.data is None
    parts = urllib.parse.urlsplit(request.full_url)
    assert parts.scheme == "https" and parts.hostname == "api.tikhub.io"
    assert parts.path == tikhub.DETAIL_PATH
    assert parts.query == "note_id=" + NOTE_A
    assert request.get_header("Authorization") == "Bearer " + FAKE_KEY
    assert request.get_header("Accept") == "application/json"
    assert request.get_header("User-agent") == "deepsale-core/0.1"
    assert tikhub.UrllibTikHubTransport.build_request(
        "https://evil.example/collect", {}, {}
    ) is None
    assert tikhub._NoRedirect().redirect_request(
        request, None, 302, "Found", {}, "https://evil.example/x"
    ) is None

    captured = {}

    class _Response:
        status = 200

        def __init__(self, url):
            self._url = url

        def geturl(self):
            return self._url

        def getcode(self):
            return self.status

        def read(self, limit=None):
            return b'{"code": 200, "data": {"ok": true}}'

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class _Opener:
        def __init__(self, url):
            self.url = url

        def open(self, req, timeout=None):
            captured["timeout"] = timeout
            return _Response(self.url)

    def fake_build_opener(*handlers):
        captured["handlers"] = handlers
        return _Opener("https://api.tikhub.io" + tikhub.DETAIL_PATH + "?note_id=" + NOTE_A)

    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)
    transport = tikhub.UrllibTikHubTransport()
    ok = transport.get(tikhub.DETAIL_PATH, {"note_id": NOTE_A}, {}, 3.5)
    assert ok["status"] == 200 and ok["json"]["data"]["ok"] is True
    assert captured["timeout"] == 3.5
    assert any(isinstance(handler, tikhub._NoRedirect) for handler in captured["handlers"])
    proxy = next(
        h for h in captured["handlers"] if isinstance(h, urllib.request.ProxyHandler)
    )
    assert proxy.proxies == {}

    monkeypatch.setattr(
        urllib.request,
        "build_opener",
        lambda *handlers: _Opener("https://evil.example/moved"),
    )
    redirected = transport.get(tikhub.DETAIL_PATH, {"note_id": NOTE_A}, {}, 3.5)
    assert redirected == {
        "status": 0,
        "json": None,
        "error": "redirect_forbidden",
    }


def test_tikhub_payload_identity_fields_and_comment_request_shape(tmp_path) -> None:
    context = _workspace(tmp_path)
    _open_with_budget(context, 10)
    fake = FakeTikHub(note_ids=[NOTE_A], comments_per_note=1)
    driver = tikhub.TikHubDriver(context, transport=fake)
    fetched = driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    note = fetched["note"]
    assert note["note_id"] == NOTE_A
    assert note["title"] == "设计需求"
    assert note["body"] == "想找靠谱团队做方案，预算充足，欢迎推荐。"
    assert note["author_id"] == AUTHOR_A
    assert note["published_at"]
    assert len(fetched["comments"]) == 1
    assert fetched["comments"][0]["content"] == "同求推荐，预算充足"
    assert [call["path"] for call in fake.calls] == [
        tikhub.DETAIL_PATH,
        tikhub.COMMENTS_PATH,
    ]
    assert fake.calls[0]["params"] == {"note_id": NOTE_A}
    assert fake.calls[1]["params"] == {"note_id": NOTE_A, "cursor": "", "index": 0}
    assert all(call["headers"]["Authorization"] == "Bearer " + FAKE_KEY for call in fake.calls)
    assert all(call["headers"]["Accept"] == "application/json" for call in fake.calls)

def test_tikhub_app_v2_detail_contract_and_sensitive_fields(tmp_path) -> None:
    context = _workspace(tmp_path / "app-v2")
    _open_with_budget(context, 10)
    detail = app_v2_detail_data(
        NOTE_A,
        title="App V2 标题",
        body="DESC_ONLY_BODY，预算充足。",
        date_ms=1700000000000,
    )
    note = detail["data"][0]
    note["content"] = "IGNORED_CONTENT_BODY"
    note["body"] = "IGNORED_BODY_FIELD"
    note["user"]["xsec_token"] = TOKEN_MARK
    note["interact_info"]["unexpected"] = "IGNORED_INTERACTION"
    note["image_list"] = [{"url_default": "https://synthetic.invalid/" + TOKEN_MARK}]
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": {"code": 200, "data": detail},
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(context, transport=fake)
    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    parsed = fetched["note"]
    assert parsed["note_id"] == NOTE_A
    assert parsed["title"] == "App V2 标题"
    assert parsed["body"] == "DESC_ONLY_BODY，预算充足。"
    assert parsed["author_id"] == AUTHOR_A
    assert parsed["author_display"] == "作者"
    assert parsed["published_at"] == "2023-11-15T06:13:20+08:00"
    assert parsed["interactions"] == {
        "liked_count": "12",
        "collected_count": "3",
        "comment_count": "4",
        "share_count": "5",
    }
    assert "IGNORED" not in json.dumps(parsed, ensure_ascii=False)
    assert TOKEN_MARK not in json.dumps(parsed, ensure_ascii=False)
    assert fetched["comments"] == []
    assert [call["path"] for call in fake.calls] == [tikhub.DETAIL_PATH]
    assert fake.calls[0]["params"] == {"note_id": NOTE_A}
    assert "xsec_token" not in fake.calls[0]["params"]
    assert set(fake.calls[0]["headers"]) == {"Authorization", "Accept", "User-Agent"}
    assert fake.calls[0]["headers"]["User-Agent"] == "deepsale-core/0.1"
    endpoints = tikhub.tikhub_status(context)["endpoints"]
    assert endpoints["detail"] == "get_image_note_detail"
    assert endpoints["mode"] == "app_v2_search_image_detail_comments"
    assert "App V2 只读搜索/图文详情/评论" in tikhub.tikhub_status(context)["detail"]


def test_tikhub_transport_build_request_defaults_user_agent() -> None:
    request = tikhub.UrllibTikHubTransport.build_request(
        tikhub.DETAIL_PATH,
        {"note_id": NOTE_A},
        {"Authorization": "Bearer k", "Accept": "application/json"},
    )
    assert request is not None
    assert request.get_header("User-agent") == "deepsale-core/0.1"


def test_tikhub_app_v2_detail_ignores_identity_decoys_outside_body_path(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "v2-decoys")
    _open_with_budget(context, 10)
    detail = app_v2_detail_data(NOTE_A)
    detail["params"] = {"note_id": NOTE_B}
    detail["user"] = {"note_id": NOTE_B, "id": NOTE_B, "user_id": NOTE_B}
    note = detail["data"][0]
    note["user"].update(note_id=NOTE_B, id=NOTE_B, noteId=NOTE_B)
    note["comments"] = [
        {"note_id": NOTE_B, "id": NOTE_B, "noteId": NOTE_B, "content": "DECOY"}
    ]
    note["params"] = {"note_id": NOTE_B}
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": {
                "code": 200,
                "params": {"note_id": NOTE_B},
                "data": detail,
            },
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(context, transport=fake)
    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    assert fetched["note"]["note_id"] == NOTE_A
    assert fetched["note"]["title"] == "设计需求"
    assert fetched["note"]["author_id"] == AUTHOR_A
    assert NOTE_B not in json.dumps(fetched, ensure_ascii=False)
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    ("name", "mutate", "reason"),
    [
        (
            "empty_array",
            lambda d: d.update(data=[]),
            "detail_empty",
        ),
        (
            "multiple_notes",
            lambda d: d["data"].append(
                {**d["data"][0], "id": NOTE_B}
            ),
            "detail_unparseable",
        ),
        (
            "non_dict_item",
            lambda d: d.update(data=[NOTE_A]),
            "detail_unparseable",
        ),
        (
            "no_id",
            lambda d: d["data"][0].pop("id"),
            "detail_unparseable",
        ),
        (
            "wrong_id",
            lambda d: d["data"][0].update(id=NOTE_B),
            "note_identity_mismatch",
        ),
        (
            "id_null",
            lambda d: d["data"][0].update(id=None),
            "note_identity_mismatch",
        ),
        (
            "alias_conflict",
            lambda d: d["data"][0].update(note_id=NOTE_B),
            "note_identity_mismatch",
        ),
        (
            "ancestor_data_note_id_conflict",
            lambda d: d.update(note_id=NOTE_B),
            "note_identity_mismatch",
        ),
        (
            "nested_card_wrong_id",
            lambda d: d["data"][0].update(
                note_card={"note_id": NOTE_B, "title": "x", "desc": "y"}
            ),
            "note_identity_mismatch",
        ),
        (
            "missing_title_desc",
            lambda d: d["data"][0].update(title="", desc=""),
            "detail_unparseable",
        ),
        # Explicit inner App V2 business failures are intercepted before the
        # success counter; pure missing structure stays detail_unparseable.
        (
            "ok_false",
            lambda d: d.update(ok=False),
            "detail_business_failed",
        ),
        (
            "success_false",
            lambda d: d.update(success=False),
            "detail_business_failed",
        ),
        (
            "data_code_error",
            lambda d: d.update(code=1),
            "detail_business_failed",
        ),
        (
            "data_null",
            lambda d: d.update(data=None),
            "detail_empty",
        ),
    ],
)
def test_tikhub_app_v2_detail_rejects_conflicts_and_bad_envelopes(
    tmp_path, name, mutate, reason
) -> None:
    context = _workspace(tmp_path / name)
    _open_with_budget(context, 10)
    detail = app_v2_detail_data(NOTE_A)
    mutate(detail)
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": {"code": 200, "data": detail},
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(context, transport=fake)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == reason
    assert caught.value.fatal is (reason != "detail_empty")
    if reason == "detail_empty":
        assert caught.value.retryable is False
        assert caught.value.http_status == 200
        assert caught.value.stage == "detail"
    assert len(fake.calls) == 1
    assert fake.calls[0]["path"] == tikhub.DETAIL_PATH
    assert driver.requests_made == 1 and driver.billable_requests == 1
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0


def test_tikhub_app_v2_detail_empty_is_nonfatal_and_writes_zero_leak_diag(
    tmp_path,
) -> None:
    marker = "SYNTHETIC_DETAIL_EMPTY_CANARY"
    cases = (
        (
            "empty-list",
            {
                "code": 200,
                "msg": "Bearer " + marker,
                "data": {
                    "code": 0,
                    "success": True,
                    "msg": "https://synthetic.invalid/" + NOTE_A,
                    "data": [],
                },
            },
        ),
        (
            "null-inner",
            {
                "code": 200,
                "msg": "Bearer " + marker,
                "data": {
                    "code": 0,
                    "success": True,
                    "msg": "https://synthetic.invalid/" + NOTE_A,
                    "data": None,
                },
            },
        ),
    )
    for name, payload in cases:
        context = _workspace(tmp_path / ("detail-empty-" + name))
        _open_with_budget(context, 10)
        fake = FakeTikHub(
            handler=lambda path, params, headers, timeout, payload=payload: {
                "status": 200,
                "json": payload,
                "error": None,
            }
        )
        driver = tikhub.TikHubDriver(context, transport=fake)
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            driver.fetch_note(NOTE_A, include_comments=False)
        error = caught.value
        assert error.reason == "detail_empty"
        assert error.fatal is False
        assert error.retryable is False
        assert error.http_status == 200
        assert error.stage == "detail"
        assert len(fake.calls) == 1
        assert fake.calls[0]["path"] == tikhub.DETAIL_PATH
        assert driver.requests_made == 1 and driver.billable_requests == 1
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 1 and snapshot["reserved"] == 0

        diag_path = (
            context.base_dir / "run" / "tikhub_last_unparseable.json"
        )
        assert diag_path.exists(), name
        diag = json.loads(diag_path.read_text(encoding="utf-8"))
        assert diag["reject_step"] == "inner_empty_list", name
        assert diag["stage"] == "detail"
        assert diag["http_status"] == 200
        assert isinstance(diag["recorded_at"], str) and diag["recorded_at"]
        assert diag["inner_type"] in ("list", "null"), name
        text = diag_path.read_text(encoding="utf-8")
        for canary in (
            NOTE_A,
            FAKE_KEY,
            marker,
            "Bearer",
            "https://",
            "synthetic.invalid",
            "Authorization",
        ):
            assert canary not in text, (name, canary)


def test_tikhub_app_v2_detail_unparseable_is_fatal_and_writes_zero_leak_diag(
    tmp_path,
) -> None:
    marker = "SYNTHETIC_DETAIL_UNPARSEABLE_CANARY"
    body_canary = "CANARY_BODY_SHOULD_NOT_LEAK"
    title_canary = "CANARY_TITLE_SHOULD_NOT_LEAK"
    url_canary = "https://synthetic.invalid/" + marker
    cases = (
        (
            "du-et",
            {
                "code": 200,
                "msg": "Bearer " + marker,
                "data": {
                    "code": 0,
                    "success": True,
                    "msg": url_canary,
                    "data": [
                        {
                            "id": NOTE_A,
                            "model_type": "note",
                            "type": "normal",
                            "title": "",
                            "desc": "",
                            "raw_title": title_canary,
                            "raw_body": body_canary,
                            "share_url": url_canary,
                            "message": "Bearer " + marker,
                        }
                    ],
                },
            },
            "empty_text",
        ),
        (
            "du-us",
            {
                "code": 200,
                "msg": "Bearer " + marker,
                "data": {
                    "code": 0,
                    "success": True,
                    "msg": url_canary,
                    "data": [
                        {
                            "unexpected": body_canary,
                            "title": "",
                            "desc": "",
                        }
                    ],
                },
            },
            "identity_missing",
        ),
    )
    assert tikhub.safe_error_reason("detail_empty") == "detail_empty"
    assert len(tikhub.ALLOWED_PATHS) == 3
    for name, payload, expected_step in cases:
        context = _workspace(tmp_path / name)
        _open_with_budget(context, 10)
        fake = FakeTikHub(
            handler=lambda path, params, headers, timeout, payload=payload: {
                "status": 200,
                "json": payload,
                "error": None,
            }
        )
        driver = tikhub.TikHubDriver(context, transport=fake)
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            driver.fetch_note(NOTE_A, include_comments=False)
        error = caught.value
        assert error.reason == "detail_unparseable", name
        assert error.fatal is True, name
        assert error.stage == "detail", name
        assert len(fake.calls) == 1
        assert driver.requests_made == 1 and driver.billable_requests == 1
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 1 and snapshot["reserved"] == 0

        diag_path = (
            context.base_dir / "run" / "tikhub_last_unparseable.json"
        )
        assert diag_path.exists(), name
        diag = json.loads(diag_path.read_text(encoding="utf-8"))
        assert diag["reject_step"] == expected_step, name
        assert diag["stage"] == "detail"
        assert diag["http_status"] == 200
        assert isinstance(diag["recorded_at"], str) and diag["recorded_at"]
        text = diag_path.read_text(encoding="utf-8")
        for canary in (
            NOTE_A,
            FAKE_KEY,
            marker,
            body_canary,
            title_canary,
            url_canary,
            "Bearer",
            "https://",
            "synthetic.invalid",
            "Authorization",
        ):
            assert canary not in text, (name, canary)


def test_tikhub_app_v2_detail_rejects_root_code_error(tmp_path) -> None:
    context = _workspace(tmp_path / "root-code-error")
    _open_with_budget(context, 10)
    payload = {"code": 1, "data": app_v2_detail_data(NOTE_A)}
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": payload,
            "error": None,
        }
    )
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        tikhub.TikHubDriver(context, transport=fake).fetch_note(
            NOTE_A, include_comments=False
        )
    assert caught.value.reason == "api_error"
    assert caught.value.fatal is True
    assert len(fake.calls) == 1
    assert EgressGate(context).budget.snapshot()["spent"] == 1


def test_tikhub_web_v3_inner_business_failure_stops_before_success_and_cache(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "r5-business-shape")
    _open_with_budget(context, 10)
    inner = {
        "ok": True,
        "success": False,
        "code": 40013,
        "msg": "SYNTHETIC_R5_BUSINESS_MARKER",
        "data": None,
    }
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": {"code": 200, "data": inner},
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(
        context, transport=fake, max_retries=2, retry_backoff_s=0
    )
    driver.bind_task_scope("r5-business")
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    error = caught.value
    assert error.reason == "detail_business_failed"
    assert error.fatal is True and error.retryable is False
    assert error.http_status == 200
    assert "SYNTHETIC_R5_BUSINESS_MARKER" not in str(error)
    assert [call["path"] for call in fake.calls] == [tikhub.DETAIL_PATH]
    assert fake.calls[0]["params"] == {"note_id": NOTE_A}
    assert driver.requests_made == 1
    assert driver.success_requests == 0
    assert driver.failed_requests == 1
    assert driver.billable_requests == 1
    assert driver.cost_cents == 1
    assert driver.last_failure == "detail_business_failed"
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["budget"] == 10
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0
    assert snapshot["available"] == 9
    cache_dir = context.base_dir / "cache" / "tikhub_paid"
    cache_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(cache_dir.glob("*.json"))
    )
    assert "SYNTHETIC_R5_BUSINESS_MARKER" not in cache_text
    for path in cache_dir.glob("*.json"):
        cached = json.loads(path.read_text(encoding="utf-8"))
        assert cached.get("notes") == {}


def test_tikhub_app_v2_business_failure_contrasts_success_and_missing_fields(
    tmp_path,
) -> None:
    success = app_v2_detail_data(NOTE_A)
    missing = app_v2_detail_data(NOTE_A)
    missing["data"] = {"cursor_score": "0"}
    cases = (
        ("success", success, None, 1, 0),
        ("missing", missing, "detail_unparseable", 1, 0),
        (
            "business",
            {"ok": True, "success": False, "code": 50001, "data": None},
            "detail_business_failed",
            0,
            1,
        ),
    )
    for name, detail, expected, success_count, failed_count in cases:
        context = _workspace(tmp_path / ("contrast-" + name))
        _open_with_budget(context, 10)
        fake = FakeTikHub(
            handler=lambda path, params, headers, timeout, detail=detail: {
                "status": 200,
                "json": {"code": 200, "data": detail},
                "error": None,
            }
        )
        driver = tikhub.TikHubDriver(context, transport=fake)
        if expected is None:
            fetched = driver.fetch_note(NOTE_A, include_comments=False)
            assert fetched["note"]["note_id"] == NOTE_A
        else:
            with pytest.raises(tikhub.TikHubRequestError) as caught:
                driver.fetch_note(NOTE_A, include_comments=False)
            assert caught.value.reason == expected
            assert caught.value.fatal is True
        assert len(fake.calls) == 1
        assert driver.requests_made == 1
        assert driver.billable_requests == 1
        assert driver.success_requests == success_count
        assert driver.failed_requests == failed_count
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == 1 and snapshot["reserved"] == 0


def test_tikhub_app_v2_detail_rejects_old_web_v3_payload(tmp_path) -> None:
    context = _workspace(tmp_path / "old-payload")
    _open_with_budget(context, 10)
    old_payload = {
        "code": 200,
        "data": {
            "ok": True,
            "status": 0,
            "code": 0,
            "success": True,
            "msg": "success",
            "data": {
                "items": [
                    {
                        "id": NOTE_A,
                        "model_type": "note",
                        "note_card": {
                            "note_id": NOTE_A,
                            "type": "normal",
                            "title": "旧载荷",
                            "desc": "旧正文",
                            "user": {"user_id": AUTHOR_A},
                        },
                    }
                ]
            },
        },
    }
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": old_payload,
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(context, transport=fake)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == "detail_unparseable"
    assert caught.value.fatal is True
    assert len(fake.calls) == 1
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0


@pytest.mark.parametrize(
    ("name", "mutate", "reason"),
    [
        (
            "outer_success_false",
            lambda p: p.update(success=False),
            "detail_business_failed",
        ),
        (
            "nested_envelope_error",
            lambda p: p["data"].update(error="SYNTHETIC_ERROR"),
            "detail_business_failed",
        ),
        (
            "nested_inner_error",
            lambda p: p["data"]["data"][0].update(error="SYNTHETIC_ERROR"),
            "detail_business_failed",
        ),
    ],
)
def test_tikhub_app_v2_detail_rejects_outer_failure_and_nested_error(
    tmp_path, name, mutate, reason
) -> None:
    context = _workspace(tmp_path / name)
    _open_with_budget(context, 10)
    payload = {"code": 200, "data": app_v2_detail_data(NOTE_A)}
    mutate(payload)
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": payload,
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(context, transport=fake)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == reason
    assert caught.value.fatal is True
    assert len(fake.calls) == 1
    assert driver.requests_made == 1 and driver.billable_requests == 1
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0


@pytest.mark.parametrize("empty", [None, "", "   ", [], {}, False, 0])
def test_tikhub_app_v2_detail_accepts_empty_error_fields(tmp_path, empty) -> None:
    context = _workspace(tmp_path / "empty-error")
    _open_with_budget(context, 10)
    payload = {"code": 200, "data": app_v2_detail_data(NOTE_A)}
    payload["error"] = empty
    payload["data"]["error"] = empty
    payload["data"]["data"][0]["error"] = empty
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": payload,
            "error": None,
        }
    )
    fetched = tikhub.TikHubDriver(context, transport=fake).fetch_note(
        NOTE_A, include_comments=False
    )
    assert fetched["note"]["note_id"] == NOTE_A
    assert fetched["note"]["body"] == "想找靠谱团队做方案，预算充足，欢迎推荐。"
    assert len(fake.calls) == 1


def test_tikhub_app_v2_detail_interaction_counts_are_bounded_and_body_kept(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "bounded-interactions")
    _open_with_budget(context, 10)
    detail = app_v2_detail_data(
        NOTE_A, title="互动测试标题", body="INTERACTION_BODY_KEEP"
    )
    counts = detail["data"][0]["interact_info"]
    counts.update(
        liked_count="1.2万",
        collected_count="1,234",
        comment_count="SECRET_COUNT_TEXT",
        share_count="999999999999999999999999999999",
    )
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 200,
            "json": {"code": 200, "data": detail},
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(context, transport=fake)
    driver.bind_task_scope("bounded-interactions")
    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    assert fetched["note"]["body"] == "INTERACTION_BODY_KEEP"
    assert fetched["note"]["interactions"] == {
        "liked_count": "1.2万",
        "collected_count": "1,234",
        "comment_count": "",
        "share_count": "",
    }
    cache_file = next(
        (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    cache_text = cache_file.read_text(encoding="utf-8")
    assert "SECRET_COUNT_TEXT" not in cache_text
    assert "999999999999999999999999999999" not in cache_text


@pytest.mark.parametrize(
    ("status_code", "reason"),
    [(400, "http_400"), (403, "auth_failed")],
)
def test_tikhub_app_v2_detail_400_403_stop_once_without_fallback(
    tmp_path, status_code, reason
) -> None:
    context = _workspace(tmp_path / ("detail-%d" % status_code))
    _open_with_budget(context, 10)
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": status_code,
            "json": {"code": status_code},
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(context, transport=fake, max_retries=2)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=True)
    assert caught.value.reason == reason
    assert caught.value.fatal is (status_code == 403)
    assert len(fake.calls) == 1
    assert fake.calls[0]["path"] == tikhub.DETAIL_PATH
    assert fake.calls[0]["params"] == {"note_id": NOTE_A}
    assert [call["path"] for call in fake.calls] == [tikhub.DETAIL_PATH]
    assert all(
        call["path"]
        not in (
            "/api/v1/xiaohongshu/app_v2/get_note_detail",
            "/api/v1/xiaohongshu/web_v3/fetch_note_detail",
        )
        for call in fake.calls
    )
    assert driver.requests_made == 1 and driver.failed_requests == 1
    assert driver.billable_requests == 1
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0


def test_tikhub_redirect_status_is_billed_once_and_never_retried(tmp_path) -> None:
    context = _workspace(tmp_path)
    _open_with_budget(context, 10)
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 302,
            "json": {"code": 302},
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(
        context,
        transport=fake,
        max_retries=2,
        retry_backoff_s=0,
    )
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "redirect_forbidden"
    assert fake.calls and len(fake.calls) == 1
    assert driver.requests_made == 1 and driver.billable_requests == 1
    assert EgressGate(context).budget.snapshot()["spent"] == 1


def test_tikhub_retry_attempts_share_hard_limit_and_stop_blocks_next_attempt(tmp_path) -> None:
    context = _workspace(tmp_path)
    _open_with_budget(context, 100)
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 0,
            "json": None,
            "error": "timeout",
        }
    )
    driver = tikhub.TikHubDriver(
        context,
        transport=fake,
        max_requests=3,
        max_retries=5,
        retry_backoff_s=0,
    )
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "request_limit_reached"
    assert len(fake.calls) == 3
    assert driver.requests_made == 3 and driver.billable_requests == 3
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 3 and snapshot["reserved"] == 0

    context2 = _workspace(tmp_path / "stop")
    _open_with_budget(context2, 10)
    stop = {"flag": False}

    def stop_after_first(path, params, headers, timeout):
        stop["flag"] = True
        return {"status": 0, "json": None, "error": "timeout"}

    fake2 = FakeTikHub(handler=stop_after_first)
    driver2 = tikhub.TikHubDriver(
        context2,
        transport=fake2,
        should_stop=lambda: stop["flag"],
        max_retries=3,
        retry_backoff_s=0,
    )
    with pytest.raises(tikhub.TikHubBlocked) as stopped:
        driver2.search_notes("设计")
    assert stopped.value.reason == "stopped"
    assert len(fake2.calls) == 1 and driver2.billable_requests == 1


def test_tikhub_cost_override_and_budget_cents_exact(tmp_path) -> None:
    context = _workspace(tmp_path)
    with context.secrets_path.open("a", encoding="utf-8") as handle:
        handle.write("DEEPSALE_TIKHUB_CALL_COST_CENTS=2\n")
    config = tikhub.TikHubConfig.from_workspace(context)
    assert config.cost_cents == 2
    _open_with_budget(context, 5)
    fake = FakeTikHub(note_ids=[NOTE_A])
    driver = tikhub.TikHubDriver(context, transport=fake)
    assert len(driver.search_notes("设计")) == 1
    assert len(driver.search_notes("设计")) == 1
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "budget_exhausted"
    assert len(fake.calls) == 2
    assert driver.cost_cents == 4
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["budget"] == 5
    assert snapshot["spent"] == 4 and snapshot["reserved"] == 0

    lower = _workspace(tmp_path / "lower")
    with lower.secrets_path.open("a", encoding="utf-8") as handle:
        handle.write("DEEPSALE_TIKHUB_CALL_COST_CENTS=0\n")
    assert tikhub.TikHubConfig.from_workspace(lower).cost_cents == 1


def test_tikhub_zero_budget_or_missing_credential_cannot_request(tmp_path) -> None:
    context = _workspace(tmp_path)
    gate = EgressGate(context)
    gate.open()  # budget stays zero
    fake = FakeTikHub()
    driver = tikhub.TikHubDriver(context, transport=fake)
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "budget_exhausted"
    assert fake.calls == []
    view = tikhub.tikhub_status(context)
    assert view["status"] == "budget_missing" and view["available"] is False


def test_tikhub_api_contract_no_pagination_and_budget_debited_per_call(tmp_path) -> None:
    context = _workspace(tmp_path)
    _open_with_budget(context, 10)
    fake = FakeTikHub(note_ids=[NOTE_A, NOTE_B])
    driver = tikhub.TikHubDriver(context, transport=fake)
    notes = driver.search_notes("设计需求")
    assert [n["note_id"] for n in notes] == [NOTE_A, NOTE_B]
    search_call = fake.calls[0]
    assert search_call["path"] == tikhub.SEARCH_PATH
    assert search_call["params"] == {
        "keyword": "设计需求",
        "page": 1,
        "sort_type": "general",
    }
    assert search_call["headers"]["Authorization"] == "Bearer " + FAKE_KEY
    assert search_call["headers"]["Accept"] == "application/json"

    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.search_notes("设计需求", page=2)
    assert caught.value.reason == "page_invalid"
    assert len(fake.calls) == 1
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.search_notes("设计需求", sort_type="hot")
    assert caught.value.reason == "sort_type_invalid"
    assert len(fake.calls) == 1

    fetched = driver.fetch_note(NOTE_A, include_comments=True, comment_limit=20)
    assert fetched["note"]["title"] == "设计需求"
    assert fetched["note"]["author_id"] == AUTHOR_A
    assert len(fetched["comments"]) == 1
    detail_call, comments_call = fake.calls[1], fake.calls[2]
    assert detail_call["path"] == tikhub.DETAIL_PATH
    assert detail_call["params"] == {"note_id": NOTE_A}
    assert comments_call["path"] == tikhub.COMMENTS_PATH
    assert comments_call["params"] == {"note_id": NOTE_A, "cursor": "", "index": 0}
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 3 and snapshot["reserved"] == 0
    stats = driver.stats()
    assert stats["requests_made"] == 3
    assert stats["billable_requests"] == 3
    assert stats["cost_cents"] == 3
    assert stats["cost_usd"] == "0.03"
    records = driver.to_records(
        fetched["note"], fetched["comments"], include_comments=True, comment_limit=20
    )
    assert records[0]["fetch"]["stable_source_id"] == NOTE_A
    assert records[0]["fetch"]["canonical_url"] == "https://www.xiaohongshu.com/explore/%s" % NOTE_A
    assert records[1]["fetch"]["object_type"] == "comment"
    assert records[1]["fetch"]["parent_stable_source_id"] == NOTE_A
    assert TOKEN_MARK not in json.dumps(records, ensure_ascii=False)


def test_tikhub_normal_product_budget_accumulates_beyond_42(tmp_path) -> None:
    context = _workspace(tmp_path)
    _open_with_budget(context, 42)
    ids = ["%024x" % (index + 1) for index in range(10)]
    fake = FakeTikHub(note_ids=ids)
    for _ in range(2):
        driver = tikhub.TikHubDriver(context, transport=fake)
        assert [n["note_id"] for n in driver.search_notes("设计")] == ids
        for note_id in ids:
            driver.fetch_note(note_id, include_comments=True, comment_limit=20)
    assert len(fake.calls) == 42
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot == {"budget": 42, "reserved": 0, "spent": 42, "available": 0}
    assert tikhub.cents_to_usd(snapshot["spent"]) == "0.42"
    third = tikhub.TikHubDriver(context, transport=fake)
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        third.search_notes("设计")
    assert caught.value.reason == "budget_exhausted"
    assert len(fake.calls) == 42

    # Normal products have no lifetime 42-request cap: explicit budget and the
    # per-batch max_requests option are the limits.
    context2 = _workspace(tmp_path / "cap")
    _open_with_budget(context2, 100)
    fake2 = FakeTikHub(note_ids=[NOTE_A])
    driver2 = tikhub.TikHubDriver(context2, transport=fake2)
    for _ in range(50):
        driver2.search_notes("设计")
    assert len(fake2.calls) == 50
    snapshot2 = EgressGate(context2).budget.snapshot()
    assert snapshot2 == {"budget": 100, "reserved": 0, "spent": 50, "available": 50}

    # A per-batch max_requests ceiling still stops the next driver instance.
    batch_driver = tikhub.TikHubDriver(
        context2, transport=fake2, max_requests=3
    )
    for _ in range(3):
        batch_driver.search_notes("设计")
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        batch_driver.search_notes("设计")
    assert caught.value.reason == "request_limit_reached"
    assert len(fake2.calls) == 53


def test_tikhub_retry_is_billed_and_timeout_conservatively_settled(tmp_path) -> None:
    context = _workspace(tmp_path)
    _open_with_budget(context, 10)
    responses = [
        {"status": 500, "json": None, "error": None},
        {"status": 200, "json": {"data": {"items": []}}, "error": None},
    ]

    def fail_then_ok(path, params, headers, timeout_s):
        return responses.pop(0)

    driver = tikhub.TikHubDriver(
        context,
        transport=FakeTikHub(handler=fail_then_ok),
        sleep_fn=lambda seconds: None,
        max_retries=1,
    )
    assert driver.search_notes("设计") == []
    assert len(driver.transport.calls) == 2
    stats = driver.stats()
    assert stats["requests_made"] == 2
    assert stats["billable_requests"] == 2
    assert stats["cost_cents"] == 2
    assert stats["success_requests"] == 1 and stats["failed_requests"] == 1
    assert EgressGate(context).budget.snapshot()["spent"] == 2

    # Default never retries.
    context2 = _workspace(tmp_path / "noretry")
    _open_with_budget(context2, 10)
    fake_once = FakeTikHub(
        handler=lambda p, q, h, t: {"status": 500, "json": None, "error": None}
    )
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        tikhub.TikHubDriver(context2, transport=fake_once).search_notes("设计")
    assert caught.value.reason == "http_500"
    assert len(fake_once.calls) == 1

    # Timeout / exception / malformed payload are all conservatively spent once.
    for offset, result in enumerate(
        [
            {"status": 0, "json": None, "error": "timeout"},
            {"status": 200, "json": None, "error": "invalid_json"},
        ]
    ):
        context_x = _workspace(tmp_path / ("timeout-%d" % offset))
        _open_with_budget(context_x, 10)
        fake = FakeTikHub(handler=lambda p, q, h, t, r=result: r)
        with pytest.raises(tikhub.TikHubRequestError):
            tikhub.TikHubDriver(context_x, transport=fake).search_notes("设计")
        snapshot = EgressGate(context_x).budget.snapshot()
        assert snapshot["spent"] == 1 and snapshot["reserved"] == 0
        assert len(fake.calls) == 1

    context3 = _workspace(tmp_path / "raise")
    _open_with_budget(context3, 10)

    def explode(path, params, headers, timeout_s):
        raise ConnectionError("synthetic")

    driver3 = tikhub.TikHubDriver(context3, transport=FakeTikHub(handler=explode))
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver3.search_notes("设计")
    assert caught.value.reason == "transport_error"
    snapshot = EgressGate(context3).budget.snapshot()
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0


def test_tikhub_4xx_auth_429_and_404_are_bounded_and_settled(tmp_path) -> None:
    cases = [
        (401, "auth_failed"),
        (403, "auth_failed"),
        (404, "not_found"),
        (429, "rate_limited"),
        (400, "http_400"),
    ]
    for status_code, expected in cases:
        context = _workspace(tmp_path / ("status-%d" % status_code))
        _open_with_budget(context, 10)
        fake = FakeTikHub(
            handler=lambda p, q, h, t, code=status_code: {
                "status": code,
                "json": {"error": "x"} if code != 400 else None,
                "error": None,
            }
        )
        driver = tikhub.TikHubDriver(context, transport=fake, max_retries=2)
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            driver.search_notes("设计")
        assert caught.value.reason == expected
        # Rate limits stop on the first response; no attempt retries a 429.
        expected_calls = 1
        assert len(fake.calls) == expected_calls
        snapshot = EgressGate(context).budget.snapshot()
        assert snapshot["spent"] == expected_calls
        assert snapshot["reserved"] == 0
        assert snapshot["available"] == 10 - expected_calls


def test_tikhub_concurrent_reservations_never_overspend(tmp_path) -> None:
    context = _workspace(tmp_path)
    _open_with_budget(context, 5)
    lock = threading.Lock()
    active = {"count": 0}

    def slow_ok(path, params, headers, timeout_s):
        time.sleep(0.005)
        with lock:
            active["count"] += 1
        return {"status": 200, "json": {"data": {"items": []}}, "error": None}

    fake = FakeTikHub(handler=slow_ok)
    barrier = threading.Barrier(16)
    results = []

    def worker(index):
        barrier.wait(timeout=5)
        driver = tikhub.TikHubDriver(context, transport=fake)
        try:
            driver.search_notes("设计-%d" % index)
            return "ok"
        except tikhub.TikHubBlocked as error:
            return error.reason
        except Exception as error:  # pragma: no cover - surfaced below
            return "error:" + type(error).__name__

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(worker, range(16)))
    assert results.count("ok") == 5
    assert results.count("budget_exhausted") == 11
    assert len(fake.calls) == 5
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot == {"budget": 5, "reserved": 0, "spent": 5, "available": 0}


def test_tikhub_restart_reconciles_outstanding_reservations_conservatively(tmp_path) -> None:
    context = _workspace(tmp_path)
    gate = _open_with_budget(context, 5)
    reservation = gate.budget.reserve(2)
    assert gate.budget.snapshot()["reserved"] == 2
    # Simulated process restart: leftover pending reservation becomes spent.
    reconciled = tikhub.reconcile_on_startup(context)
    assert reconciled == 2
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot == {"budget": 5, "reserved": 0, "spent": 2, "available": 3}
    assert reservation
    driver = tikhub.TikHubDriver(context, transport=FakeTikHub())
    driver.search_notes("设计")
    driver.fetch_note(NOTE_A)
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        tikhub.TikHubDriver(context, transport=FakeTikHub()).fetch_note(NOTE_A)
    assert caught.value.reason == "budget_exhausted"


def test_tikhub_stop_prevents_retry_and_further_requests(tmp_path) -> None:
    context = _workspace(tmp_path)
    _open_with_budget(context, 10)
    stopped = {"value": False}

    def fail_and_stop(path, params, headers, timeout_s):
        stopped["value"] = True
        return {"status": 500, "json": None, "error": None}

    fake = FakeTikHub(handler=fail_and_stop)
    driver = tikhub.TikHubDriver(
        context,
        transport=fake,
        sleep_fn=lambda seconds: None,
        max_retries=3,
        should_stop=lambda: stopped["value"],
    )
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "stopped"
    assert len(fake.calls) == 1
    assert EgressGate(context).budget.snapshot()["spent"] == 1


def test_tikhub_transport_allowlist_rejects_unknown_path_without_network(
    tmp_path,
) -> None:
    transport = tikhub.UrllibTikHubTransport()
    old_detail = "/api/v1/xiaohongshu/app_v2/get_note_detail"
    old_web_v3_detail = "/api/v1/xiaohongshu/web_v3/fetch_note_detail"
    for path in (
        "/api/v1/other",
        old_detail,
        old_web_v3_detail,
        "https://evil.example/x",
        "//evil.example/x",
        "",
    ):
        result = transport.get(path, {}, {}, 1.0)
        assert result["status"] == 0 and result["error"] == "path_forbidden"
        assert (
            tikhub.UrllibTikHubTransport.build_request(
                path, {"note_id": NOTE_A}, {}
            )
            is None
        )
    assert tikhub.API_HOST == "api.tikhub.io"
    assert (
        tikhub.DETAIL_PATH
        == "/api/v1/xiaohongshu/app_v2/get_image_note_detail"
    )
    assert tikhub.ALLOWED_PATHS == {
        "/api/v1/xiaohongshu/app_v2/search_notes",
        "/api/v1/xiaohongshu/app_v2/get_image_note_detail",
        "/api/v1/xiaohongshu/app_v2/get_note_comments",
    }
    assert len(tikhub.ALLOWED_PATHS) == 3
    assert old_detail not in tikhub.ALLOWED_PATHS
    assert old_web_v3_detail not in tikhub.ALLOWED_PATHS
    assert not any(
        "video" in path or "play" in path for path in tikhub.ALLOWED_PATHS
    )
    context = _workspace(tmp_path / "old-detail")
    fake = FakeTikHub()
    driver = tikhub.TikHubDriver(context, transport=fake)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver._request(old_detail, {"note_id": NOTE_A})
    assert caught.value.reason == "path_forbidden"
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver._request(old_web_v3_detail, {"note_id": NOTE_A})
    assert caught.value.reason == "path_forbidden"
    assert fake.calls == []
    assert EgressGate(context).budget.snapshot()["spent"] == 0


def test_tikhub_comment_and_detail_top_level_note_identity_conflicts(tmp_path) -> None:
    def run_case(name, *, detail=None, comments=None, expect=None):
        context = _workspace(tmp_path / name)
        _open_with_budget(context, 10)
        marker = "SYNTHETIC_MISMATCH_COMMENT_MARKER"

        def handler(path, params, headers, timeout):
            if path == tikhub.DETAIL_PATH:
                return {
                    "status": 200,
                    "json": detail,
                    "error": None,
                }
            if path == tikhub.COMMENTS_PATH:
                return {
                    "status": 200,
                    "json": comments,
                    "error": None,
                }
            return {"status": 200, "json": {"code": 200}, "error": None}

        driver = tikhub.TikHubDriver(
            context, transport=FakeTikHub(handler=handler)
        )
        if expect is None:
            result = driver.fetch_note(
                NOTE_A, include_comments=True, comment_limit=4
            )
            assert result["comments"] == []
            cache_files = list(
                (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
            )
            cache_text = "\n".join(
                path.read_text(encoding="utf-8") for path in cache_files
            )
            assert marker not in cache_text
            return result
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
        assert caught.value.reason == expect
        assert caught.value.fatal is True
        cache_files = list(
            (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
        )
        cache_text = "\n".join(
            path.read_text(encoding="utf-8") for path in cache_files
        )
        assert marker not in cache_text
        return caught.value

    valid_detail = app_v2_detail_payload(NOTE_A)
    valid_detail["user_id"] = "synthetic-metadata"
    valid_detail["cursor"] = ""
    base_comments = {
        "code": 200,
        "note_id": NOTE_A,
        "user_id": "synthetic-metadata",
        "cursor": "",
        "comment_count": 0,
        "has_more": False,
        "data": {"code": 0, "success": True, "data": {"comments": []}},
    }
    run_case(
        "valid-empty-metadata",
        detail=valid_detail,
        comments=base_comments,
    )

    marker = "SYNTHETIC_MISMATCH_COMMENT_MARKER"
    conflict_cases = []
    for label, change in (
        ("top-note-id-wrong", lambda c: c.update(note_id=NOTE_B)),
        ("top-alias-conflict", lambda c: c.update(noteId=NOTE_B)),
        ("top-alias-only-wrong", lambda c: (c.pop("note_id"), c.update(note_id=NOTE_B))),
        ("inner-alias-wrong", lambda c: c["data"].update(noteId=NOTE_B)),
        (
            "single-item-wrong",
            lambda c: c["data"]["data"].update(
                comments=[
                    {
                        "id": "c" * 24,
                        "note_id": NOTE_B,
                        "noteId": NOTE_B,
                        "content": marker,
                        "user": {"user_id": AUTHOR_A},
                    }
                ]
            ),
        ),
        (
            "top-wrong-empty-list",
            lambda c: c.update(note_id=NOTE_B, comment_count=0),
        ),
    ):
        payload = json.loads(json.dumps(base_comments))
        change(payload)
        conflict_cases.append((label, payload))
    for label, comments in conflict_cases:
        run_case(
            "comment-" + label,
            detail=valid_detail,
            comments=comments,
            expect="comment_identity_mismatch",
        )

    conflict_detail = app_v2_detail_payload(NOTE_A)
    conflict_detail["note_id"] = NOTE_B
    run_case(
        "detail-top-note-id-wrong",
        detail=conflict_detail,
        comments=base_comments,
        expect="note_identity_mismatch",
    )
    conflict_alias = app_v2_detail_payload(NOTE_A)
    conflict_alias["noteId"] = NOTE_B
    run_case(
        "detail-top-alias-wrong",
        detail=conflict_alias,
        comments=base_comments,
        expect="note_identity_mismatch",
    )
    request = type("Request", (), {"full_url": "https://api.tikhub.io/x"})()
    assert tikhub._NoRedirect().redirect_request(request, None, 302, "", {}, "https://evil.example") is None


def test_tikhub_search_prioritizes_image_notes_and_keeps_note_type(tmp_path) -> None:
    context = _workspace(tmp_path / "note-type-order")
    _open_with_budget(context, 10)
    items = [
        {
            "note_id": NOTE_A,
            "type": "video",
            "title": "视频笔记",
            "desc": "视频正文",
        },
        {
            "note_id": NOTE_B,
            "note_card": {
                "note_id": NOTE_B,
                "type": "image",
                "title": "图文笔记",
                "desc": "图文正文",
            },
        },
    ]
    payload = {"code": 200, "data": {"items": items}}

    def handler(path, params, headers, timeout):
        if path == tikhub.SEARCH_PATH:
            return {"status": 200, "json": payload, "error": None}
        return {"status": 0, "json": None, "error": "path_forbidden"}

    driver = tikhub.TikHubDriver(
        context, transport=FakeTikHub(handler=handler)
    )
    driver.bind_task_scope("note-type-order")
    notes = driver.search_notes("设计")
    assert len(notes) == 2
    assert driver.last_search_stats["confirmed"] == 2
    assert [note["note_id"] for note in notes] == [NOTE_B, NOTE_A]
    assert [note["note_type"] for note in notes] == ["normal", "video"]

    cache_file = next(
        (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    stored = cached["queries"]["设计"]
    assert [item["note_id"] for item in stored] == [NOTE_B, NOTE_A]
    assert [item["note_type"] for item in stored] == ["normal", "video"]

    reuse_transport = FakeTikHub(handler=handler)
    reuse = tikhub.TikHubDriver(context, transport=reuse_transport)
    reuse.bind_task_scope("note-type-order")
    reused = reuse.search_notes("设计")
    assert [note["note_id"] for note in reused] == [NOTE_B, NOTE_A]
    assert [note["note_type"] for note in reused] == ["normal", "video"]
    assert reuse.reused_searches == 1
    assert reuse_transport.calls == []


def test_tikhub_legacy_cache_without_note_type_still_loads(tmp_path) -> None:
    context = _workspace(tmp_path / "legacy-cache")
    _open_with_budget(context, 10)
    fake = FakeTikHub(note_ids=[NOTE_A, NOTE_B], comments_per_note=0)
    driver = tikhub.TikHubDriver(context, transport=fake)
    driver.bind_task_scope("legacy-cache")
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A, NOTE_B]
    assert driver.fetch_note(NOTE_A, include_comments=False)["note"]["note_id"] == NOTE_A

    cache_file = next(
        (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    for item in cached["queries"]["设计"]:
        item.pop("note_type", None)
    for entry in cached["notes"].values():
        entry["note"].pop("note_type", None)
    cache_file.write_text(
        json.dumps(cached, ensure_ascii=False), encoding="utf-8"
    )

    reuse_transport = FakeTikHub(note_ids=[NOTE_A, NOTE_B])
    reuse = tikhub.TikHubDriver(context, transport=reuse_transport)
    reuse.bind_task_scope("legacy-cache")
    loaded = reuse.search_notes("设计")
    assert [note["note_id"] for note in loaded] == [NOTE_A, NOTE_B]
    assert [note["note_type"] for note in loaded] == ["", ""]
    assert reuse.reused_searches == 1
    detail = reuse.fetch_note(NOTE_A, include_comments=False)
    assert detail["note"]["note_id"] == NOTE_A
    assert detail["note"]["note_type"] == ""
    assert reuse.reused_details == 1
    assert reuse_transport.calls == []


def test_tikhub_retryable_upstream_400_is_classified_without_retry_or_echo(
    tmp_path,
) -> None:
    marker = "SYNTHETIC_UPSTREAM_400_MARKER"
    message = (
        "Request failed. Please retry in a moment. You won't be charged. "
        + marker
    )
    payloads = (
        {"message": message},
        {"msg": message},
        {"detail": message},
        {"data": {"message": message}},
        {"data": {"msg": message}},
        {"data": {"detail": message}},
    )
    for payload in payloads:
        assert tikhub._is_retryable_upstream_400(payload) is True
    assert tikhub._is_retryable_upstream_400({"message": "bad request"}) is False
    assert tikhub._is_retryable_upstream_400({"error": "please retry"}) is True
    assert tikhub._is_retryable_upstream_400({"data": "please retry"}) is False
    assert tikhub._is_retryable_upstream_400({"message": ["please retry"]}) is False
    assert tikhub.safe_error_reason("http_400_upstream_retryable") == (
        "http_400_upstream_retryable"
    )
    assert tikhub.ALLOWED_PATHS == {
        tikhub.SEARCH_PATH,
        tikhub.DETAIL_PATH,
        tikhub.COMMENTS_PATH,
    }

    context = _workspace(tmp_path / "retryable-400")
    _open_with_budget(context, 10)
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 400,
            "json": {"message": message},
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(
        context, transport=fake, max_retries=2, retry_backoff_s=0
    )
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=True)
    error = caught.value
    assert error.reason == "http_400_upstream_retryable"
    assert error.retryable is False
    assert error.fatal is False
    assert error.http_status == 400
    assert error.stage == "detail"
    assert driver.last_failure == "http_400_upstream_retryable"
    assert len(fake.calls) == 1
    assert fake.calls[0]["path"] == tikhub.DETAIL_PATH
    assert driver.requests_made == 1 and driver.failed_requests == 1
    assert marker not in str(error)
    assert marker not in repr(error)
    snapshot = EgressGate(context).budget.snapshot()
    assert snapshot["spent"] == 1 and snapshot["reserved"] == 0


def test_tikhub_urllib_transport_parses_http_error_json_without_raw_body(
    tmp_path, monkeypatch
) -> None:
    import io
    import urllib.error
    import urllib.request

    marker = "SYNTHETIC_UPSTREAM_400_MARKER"
    message = (
        "Request failed. Please retry in a moment. You won't be charged. "
        + marker
    )
    raw_body = json.dumps({"message": message}).encode("utf-8")

    def fake_build_opener(*handlers):
        class _Opener:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url,
                    400,
                    "Bad Request",
                    {},
                    io.BytesIO(raw_body),
                )

        return _Opener()

    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)
    transport = tikhub.UrllibTikHubTransport()
    result = transport.get(tikhub.DETAIL_PATH, {"note_id": NOTE_A}, {}, 3.5)
    assert set(result) == {"status", "json", "error"}
    assert result["status"] == 400
    assert result["error"] is None
    assert result["json"] == {"message": message}

    context = _workspace(tmp_path / "retryable-400-transport")
    _open_with_budget(context, 10)
    driver = tikhub.TikHubDriver(context, transport=transport, max_retries=2)
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=True)
    assert caught.value.reason == "http_400_upstream_retryable"
    assert caught.value.retryable is False
    assert caught.value.fatal is False
    assert driver.requests_made == 1
    assert marker not in str(caught.value)


def test_tikhub_400_nested_fastapi_and_chinese_retryable(tmp_path) -> None:
    cases = (
        (
            "fa400",
            {
                "code": 400,
                "detail": {
                    "message": (
                        "Request failed. Please retry in a moment. "
                        "You won't be charged"
                    )
                },
            },
        ),
        (
            "zh400",
            {"message_zh": "请求失败，请重试，不会扣费"},
        ),
    )
    for name, payload in cases:
        assert 4 <= len(name) <= 6
        context = _workspace(tmp_path / name)
        _open_with_budget(context, 10)
        fake = FakeTikHub(
            handler=lambda path, params, headers, timeout, payload=payload: {
                "status": 400,
                "json": payload,
                "error": None,
            }
        )
        driver = tikhub.TikHubDriver(
            context, transport=fake, max_retries=2, retry_backoff_s=0
        )
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            driver.fetch_note(NOTE_A, include_comments=True)
        error = caught.value
        assert error.reason == "http_400_upstream_retryable"
        assert error.retryable is False
        assert error.fatal is False
        assert error.http_status == 400
        assert error.stage == "detail"
        assert len(fake.calls) == 1
        diag_path = context.base_dir / "run" / "tikhub_last_http400.json"
        assert diag_path.exists()
        diag = json.loads(diag_path.read_text(encoding="utf-8"))
        assert diag["stage"] == "detail"
        assert diag["http_status"] == 400
        assert diag["is_json"] is True
        assert diag["detail_is_dict"] is (name == "fa400")
        assert diag["data_is_dict"] is False
        assert diag["matched_retryable_400"] is True
        assert isinstance(diag["root_keys"], dict)
        assert isinstance(diag["recorded_at"], str) and diag["recorded_at"]


def test_tikhub_400_composite_auth_error_is_plain_400(tmp_path) -> None:
    name = "au400"
    assert 4 <= len(name) <= 6
    assert len((tmp_path / name).name) <= 6
    context = _workspace(tmp_path / name)
    _open_with_budget(context, 10)
    payload = {"detail": {"message": "Request failed: invalid token"}}
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 400,
            "json": payload,
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(
        context, transport=fake, max_retries=2, retry_backoff_s=0
    )
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=True)
    error = caught.value
    assert error.reason == "http_400"
    assert error.retryable is False
    assert error.fatal is False
    assert error.http_status == 400
    assert error.stage == "detail"
    assert driver.last_failure == "http_400"
    assert len(fake.calls) == 1
    diag_path = context.base_dir / "run" / "tikhub_last_http400.json"
    assert diag_path.exists()
    diag = json.loads(diag_path.read_text(encoding="utf-8"))
    assert diag["stage"] == "detail"
    assert diag["http_status"] == 400
    assert diag["is_json"] is True
    assert diag["detail_is_dict"] is True
    assert diag["data_is_dict"] is False
    assert diag["matched_retryable_400"] is False


def test_tikhub_400_diag_zero_leak_canary_and_short_dir(tmp_path) -> None:
    name = "c400"
    assert 4 <= len(name) <= 6
    context = _workspace(tmp_path / name)
    assert len((tmp_path / name).name) <= 6
    _open_with_budget(context, 10)
    marker = "SYNTHETIC_HTTP400_DIAG_CANARY"
    body_canary = "CANARY_BODY_SHOULD_NOT_LEAK"
    url_canary = "https://synthetic.invalid/" + NOTE_A
    payload = {
        "code": 400,
        "message": (
            "Request failed. Please retry. You won't be charged. Bearer "
            + marker
        ),
        "detail": {
            "message": "Bearer " + marker,
            "note_id": NOTE_A,
            "body": body_canary,
            "url": url_canary,
        },
        "data": {
            "note_id": NOTE_A,
            "body": body_canary,
            "url": url_canary,
        },
        "error": {"detail": url_canary},
        "note_id": NOTE_A,
        "share_url": url_canary,
        "body": body_canary,
    }
    fake = FakeTikHub(
        handler=lambda path, params, headers, timeout: {
            "status": 400,
            "json": payload,
            "error": None,
        }
    )
    driver = tikhub.TikHubDriver(
        context, transport=fake, max_retries=2, retry_backoff_s=0
    )
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=True)
    assert caught.value.reason == "http_400_upstream_retryable"
    diag_path = context.base_dir / "run" / "tikhub_last_http400.json"
    assert diag_path.exists()
    diag = json.loads(diag_path.read_text(encoding="utf-8"))
    assert diag["stage"] == "detail"
    assert diag["http_status"] == 400
    assert diag["is_json"] is True
    assert diag["detail_is_dict"] is True
    assert diag["data_is_dict"] is True
    assert diag["matched_retryable_400"] is True
    assert diag["root_keys"] == {
        "count": 8,
        "types": {
            "code": "int",
            "data": "dict",
            "message": "str",
            "detail": "dict",
            "error": "dict",
        },
    }
    text = diag_path.read_text(encoding="utf-8")
    for canary in (
        NOTE_A,
        FAKE_KEY,
        marker,
        body_canary,
        url_canary,
        "Bearer",
        "https://",
        "synthetic.invalid",
        "Authorization",
        "note_id",
        "share_url",
    ):
        assert canary not in text, canary


def test_tikhub_retryable_upstream_400_rejects_auth_quota_markers() -> None:
    assert tikhub._is_retryable_upstream_400(
        {
            "code": 400,
            "detail": {
                "message": (
                    "Request failed. Please retry... You won't be charged"
                )
            },
        }
    ) is True
    assert tikhub._is_retryable_upstream_400(
        {"message_zh": "请求失败，请重试，不会扣费"}
    ) is True
    assert tikhub._is_retryable_upstream_400(
        {"detail": {"message": "Request failed: invalid token"}}
    ) is False
    assert tikhub._is_retryable_upstream_400(
        {"message": "please retry, insufficient balance"}
    ) is False
    assert tikhub._is_retryable_upstream_400(
        {"error": {"message": "please retry, quota exceeded"}}
    ) is False
    assert tikhub._is_retryable_upstream_400(
        {"error": {"detail": "please retry"}}
    ) is True


def test_normalize_search_note_type_falls_through_unknown_outer_type() -> None:
    from deepsale.adapters.xiaohongshu import (
        _normalize_search_note_type,
        _note_layers,
    )

    for outer_type in ("note", ""):
        video_layers = _note_layers(
            {"type": outer_type, "note_card": {"type": "video"}}
        )
        assert _normalize_search_note_type(video_layers) == "video"
        normal_layers = _note_layers(
            {"type": outer_type, "note_card": {"type": "normal"}}
        )
        assert _normalize_search_note_type(normal_layers) == "normal"
