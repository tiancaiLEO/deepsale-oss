"""Concise contract tests for the observed App V2 detail/comment shapes."""

from __future__ import annotations

import json

import pytest

from deepsale.adapters.xiaohongshu import (
    comment_items_from_payload,
    extract_app_v2_note_detail,
    inspect_app_v2_note_detail,
)
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate
from deepsale.workspace import WorkspaceContext
from p2a_harness import pending_leads, run_sample, settings, start_single
from p2b_harness import (
    AUTHOR_A,
    AUTHOR_B,
    NOTE_A,
    NOTE_B,
    FakeTikHub,
    app_v2_detail_data,
    app_v2_detail_payload,
)


def _paid_workspace(root, *, budget: int = 10):
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    context.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=synthetic\n", encoding="utf-8"
    )
    gate = EgressGate(context)
    gate.budget.set_budget(budget)
    gate.open()
    return context, gate


def _comments_payload(note_id: str = NOTE_A, count: int = 7) -> dict:
    comments = []
    for index in range(count):
        comments.append(
            {
                "id": ("%024x" % (index + 1))[-24:],
                "note_id": note_id,
                "content": "求推荐，预算充足",
                "user": {"user_id": AUTHOR_B, "nickname": "评论者"},
            }
        )
    return {
        "code": 200,
        "data": {
            "code": 0,
            "success": True,
            "user_id": AUTHOR_A,
            "cursor": "",
            "comment_count": count,
            "has_more": False,
            "data": {"comments": comments},
        },
    }


def test_extract_app_v2_note_detail_real_array_no_id_wrong_id_and_business_fail():
    payload = {
        "code": 200,
        "data": app_v2_detail_data(
            NOTE_A, title="真实标题", body="真实正文，预算充足。"
        ),
    }
    note = extract_app_v2_note_detail(payload, NOTE_A)
    assert note["note_id"] == NOTE_A
    assert note["title"] == "真实标题"
    assert note["body"] == "真实正文，预算充足。"
    assert note["author_id"] == AUTHOR_A

    no_id = {
        "code": 200,
        "data": app_v2_detail_data(NOTE_A),
    }
    no_id["data"]["data"][0].pop("id")
    assert extract_app_v2_note_detail(no_id, NOTE_A) is None

    wrong_id = {
        "code": 200,
        "data": app_v2_detail_data(NOTE_A),
    }
    wrong_id["data"]["data"][0]["id"] = NOTE_B
    with pytest.raises(ValueError) as caught:
        extract_app_v2_note_detail(wrong_id, NOTE_A)
    assert str(caught.value) == "note_identity_mismatch"

    business_cases = (
        lambda p: p.update(code=201),
        lambda p: p["data"].update(code=1),
        lambda p: p["data"].update(success=False),
        lambda p: p["data"].update(ok=False),
        lambda p: p.update(data=None),
        lambda p: p["data"].update(data=None),
        lambda p: p.update(error="synthetic provider error"),
    )
    for mutate in business_cases:
        bad = app_v2_detail_payload(NOTE_A)
        mutate(bad)
        assert extract_app_v2_note_detail(bad, NOTE_A) is None

    for field, value in (("success", "false"), ("ok", 0)):
        bad = app_v2_detail_payload(NOTE_A)
        bad[field] = value
        assert extract_app_v2_note_detail(bad, NOTE_A) is None


def test_app_v2_detail_typed_omitted_id_accepts_note_fields_and_rejects_markers():
    note_id = "a" * 24
    other_id = "b" * 24

    def envelope(candidate):
        return {
            "code": 200,
            "data": {
                "ok": True,
                "status": 0,
                "code": 0,
                "success": True,
                "msg": "success",
                "data": [candidate],
            },
        }

    valid_candidates = (
        {"id": note_id, "desc": "合成正文，无类型字段。"},
        {
            "id": note_id,
            "desc": "合成正文，带图无类型字段。",
            "image_list": [{"url_default": "https://synthetic.invalid/a"}],
        },
        {"id": note_id, "title": "合成标题，无类型字段。"},
        {
            "id": note_id,
            "title": "合成标题",
            "desc": "合成正文",
            "cover": {"url_default": "https://synthetic.invalid/cover"},
        },
    )
    for candidate in valid_candidates:
        note, diag = inspect_app_v2_note_detail(
            envelope(dict(candidate)), note_id
        )
        assert note is not None and note["note_id"] == note_id, candidate
        assert diag["reject_step"] == "ok"
        assert diag["candidate_has_id"] is True
        assert diag["candidate_has_type"] is False
        assert diag["candidate_has_text"] is True
        assert set(diag) == {
            "reject_step",
            "root_keys",
            "data_keys",
            "inner_type",
            "inner_len",
            "candidate_has_id",
            "candidate_has_note_id",
            "candidate_has_type",
            "candidate_has_text",
            "candidate_has_images",
        }
        if "image_list" in candidate:
            assert diag["candidate_has_images"] is True
        assert extract_app_v2_note_detail(
            envelope(dict(candidate)), note_id
        ) is not None

    wrong = {"id": other_id, "desc": "合成正文，错误 ID。"}
    with pytest.raises(ValueError) as caught:
        extract_app_v2_note_detail(envelope(wrong), note_id)
    assert str(caught.value) == "note_identity_mismatch"
    invalid = {"id": "bad id", "desc": "合成正文，非法 ID。"}
    with pytest.raises(ValueError) as caught:
        extract_app_v2_note_detail(envelope(invalid), note_id)
    assert str(caught.value) == "note_identity_mismatch"

    non_note_markers = (
        {"model_type": "product"},
        {"type": "shop"},
        {"type": "comment"},
        {"comment_id": "c" * 24},
    )
    for marker in non_note_markers:
        candidate = {"id": note_id, "desc": "合成正文", **marker}
        note, diag = inspect_app_v2_note_detail(envelope(candidate), note_id)
        assert note is None, marker
        assert diag["reject_step"] == "candidate_error", marker
        assert extract_app_v2_note_detail(envelope(candidate), note_id) is None


def test_inspect_app_v2_note_detail_empty_multi_and_zero_leak_diag():
    note_id = "a" * 24
    other_id = "b" * 24
    token_canary = "Bearer CANARY_SECRET_TOKEN"
    url_canary = "https://canary.invalid/private"
    body_canary = "CANARY_BODY_TEXT"
    title_canary = "CANARY_TITLE_TEXT"
    canaries = (
        note_id,
        other_id,
        token_canary,
        url_canary,
        body_canary,
        title_canary,
        "CANARY_SECRET_TOKEN",
    )

    empty_list = {
        "code": 200,
        "msg": token_canary + " " + url_canary,
        "data": {
            "code": 0,
            "success": True,
            "msg": url_canary,
            "size": 0,
            "data": [],
        },
    }
    note, diag = inspect_app_v2_note_detail(empty_list, note_id)
    assert note is None
    assert diag["reject_step"] == "inner_empty_list"
    assert diag["inner_type"] == "list" and diag["inner_len"] == 0
    assert diag["root_keys"] == {
        "count": 3,
        "types": {"code": "int", "data": "dict", "msg": "str"},
    }
    assert diag["data_keys"] == {
        "count": 5,
        "types": {
            "code": "int",
            "data": "list",
            "msg": "str",
            "success": "bool",
        },
    }
    rendered = json.dumps(diag, ensure_ascii=False)
    for canary in canaries:
        assert canary not in rendered
    assert "Bearer" not in rendered and "https://" not in rendered

    empty_none = {
        "code": 200,
        "data": {"code": 0, "success": True, "msg": url_canary, "data": None},
    }
    note, diag = inspect_app_v2_note_detail(empty_none, note_id)
    assert note is None
    assert diag["reject_step"] == "inner_empty_list"
    assert diag["inner_type"] == "null" and diag["inner_len"] is None

    match = {"id": note_id, "desc": body_canary}
    neutral = {"title": title_canary, "desc": "other"}
    unique = {
        "code": 200,
        "data": {"code": 0, "success": True, "data": [neutral, match]},
    }
    note, diag = inspect_app_v2_note_detail(unique, note_id)
    assert note is not None and note["note_id"] == note_id
    assert note["body"] == body_canary
    assert diag["reject_step"] == "ok"
    assert diag["candidate_has_id"] is True
    assert diag["candidate_has_text"] is True

    conflict = {
        "code": 200,
        "data": {
            "code": 0,
            "success": True,
            "data": [match, {"id": other_id, "desc": body_canary}],
        },
    }
    note, diag = inspect_app_v2_note_detail(conflict, note_id)
    assert note is None and diag["reject_step"] == "inner_multi_list"
    assert extract_app_v2_note_detail(conflict, note_id) is None

    two_matches = {
        "code": 200,
        "data": {
            "code": 0,
            "success": True,
            "data": [match, dict(match)],
        },
    }
    note, diag = inspect_app_v2_note_detail(two_matches, note_id)
    assert note is None and diag["reject_step"] == "inner_multi_list"

    no_match = {
        "code": 200,
        "data": {
            "code": 0,
            "success": True,
            "data": [
                {"title": title_canary},
                {"desc": body_canary},
            ],
        },
    }
    note, diag = inspect_app_v2_note_detail(no_match, note_id)
    assert note is None and diag["reject_step"] == "inner_multi_list"

    non_dict = {
        "code": 200,
        "data": {"code": 0, "success": True, "data": [match, body_canary]},
    }
    note, diag = inspect_app_v2_note_detail(non_dict, note_id)
    assert note is None and diag["reject_step"] == "inner_multi_list"

    empty_text = {
        "code": 200,
        "data": {
            "code": 0,
            "success": True,
            "data": [
                {
                    "id": note_id,
                    "model_type": "note",
                    "title": "",
                    "desc": "",
                    "raw_body": body_canary,
                }
            ],
        },
    }
    note, diag = inspect_app_v2_note_detail(empty_text, note_id)
    assert note is None and diag["reject_step"] == "empty_text"

    identity_missing = {
        "code": 200,
        "data": {
            "code": 0,
            "success": True,
            "data": [{"title": title_canary, "desc": body_canary}],
        },
    }
    note, diag = inspect_app_v2_note_detail(identity_missing, note_id)
    assert note is None and diag["reject_step"] == "identity_missing"


def test_comment_items_double_layer_cap_ambiguity_and_cross_note_identity(tmp_path):
    payload = _comments_payload(NOTE_A, count=7)
    items = comment_items_from_payload(payload)
    assert len(items) == 7 and all(item["note_id"] == NOTE_A for item in items)

    with pytest.raises(ValueError) as caught:
        comment_items_from_payload({"data": {"comments": [{}], "data": [{}]}})
    assert str(caught.value) == "comment_container_invalid"

    for ambiguous in (
        {
            "code": 200,
            "data": {
                "comments": [],
                "data": {"comments": []},
            },
        },
        {
            "code": 200,
            "data": {
                "data": {"comments": [], "comment_list": []},
            },
        },
        {
            "code": 200,
            "data": {
                "data": {"note_id": NOTE_A},
            },
        },
    ):
        with pytest.raises(ValueError) as caught:
            comment_items_from_payload(ambiguous)
        assert str(caught.value) == "comment_container_invalid"

    context, gate = _paid_workspace(tmp_path / "cap")

    def handler(path, params, headers, timeout):
        if path == tikhub.DETAIL_PATH:
            return {
                "status": 200,
                "json": app_v2_detail_payload(NOTE_A),
                "error": None,
            }
        if path == tikhub.COMMENTS_PATH:
            return {
                "status": 200,
                "json": _comments_payload(NOTE_A, count=7),
                "error": None,
            }
        return FakeTikHub().get(path, params, headers, timeout)

    driver = tikhub.TikHubDriver(context, transport=FakeTikHub(handler=handler))
    fetched = driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    assert len(fetched["comments"]) == 4
    assert gate.budget.snapshot()["spent"] == 2

    context2, gate2 = _paid_workspace(tmp_path / "cross-note")

    def cross_note_handler(path, params, headers, timeout):
        if path == tikhub.DETAIL_PATH:
            return {
                "status": 200,
                "json": app_v2_detail_payload(NOTE_A),
                "error": None,
            }
        payload_other = _comments_payload(NOTE_A, count=2)
        payload_other["data"]["data"]["note_id"] = NOTE_B
        return {"status": 200, "json": payload_other, "error": None}

    driver2 = tikhub.TikHubDriver(
        context2, transport=FakeTikHub(handler=cross_note_handler)
    )
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver2.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    assert caught.value.reason == "comment_identity_mismatch"
    assert caught.value.fatal is True
    assert gate2.budget.snapshot()["spent"] == 2


def test_query_plan_preview_without_task_id_returns_workspace_pack_histogram(
    tmp_path,
) -> None:
    handle = start_single(tmp_path / "service", settings=settings(run_step_delay=0.0))
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        client.v1_review(
            pending[0]["lead_code"],
            {
                "actor": "human",
                "decision": "reject",
                "reason_code": "city_mismatch",
                "reason_text": "非目标城市",
            },
        )
        plan = client.v1_query_plan(
            pack="design",
            version="1.0.0",
            goal="品牌VI",
            city="上海",
            max_queries=4,
        )["plan"]
        assert plan["reject_histogram"].get("city_mismatch", 0) == 1
    finally:
        handle.stop()
