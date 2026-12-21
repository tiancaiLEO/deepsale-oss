"""Concise contract tests for the observed App V2 detail/comment shapes."""

from __future__ import annotations

import pytest

from deepsale.adapters.xiaohongshu import (
    comment_items_from_payload,
    extract_app_v2_note_detail,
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
