"""2B fourth-review regressions: paid detail body isolation, read-only cache
preflight, exclusive scratch cleanup and missing-data search rejection."""

from __future__ import annotations

import json
import stat as stat_module
from pathlib import Path
from unittest.mock import patch

import pytest

from deepsale import state as state_module
from deepsale.adapters.xiaohongshu import extract_app_v2_note_detail
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate
from deepsale.workspace import WorkspaceContext
from p2a_harness import settings as service_settings
from p2a_harness import start_single, wait_run
from p2b_harness import (
    AUTHOR_A,
    AUTHOR_B,
    COMMENT_A,
    COMMENT_B,
    NOTE_A,
    NOTE_B,
    FakeBsk,
    FakeLLM,
    FakeTikHub,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
    recent_epoch_ms,
    app_v2_detail_data,
)


def _paid_workspace(root, *, budget=8):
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


def _service_workspace(root):
    context = WorkspaceContext.open(
        root, mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root, name="bsk-home")
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, max_total_loads=10, min_interval="0")
            + llm_secrets_lines()
            + ["DEEPSALE_TIKHUB_API_KEY=synthetic"]
        )
        + "\n",
        encoding="utf-8",
    )
    return context


def _detail_response(data):
    return {
        "status": 200,
        "json": {"code": 200, "data": data},
        "error": None,
    }


def test_paid_detail_body_excludes_comments_and_rejects_conflicts(tmp_path):
    nested_comment = {
        "note_id": NOTE_A,
        "comment_id": COMMENT_B,
        "id": COMMENT_B,
        "content": "NESTED_COMMENT_MARKER，想找设计团队做海报，预算充足。",
        "user": {"user_id": AUTHOR_B},
        "time": recent_epoch_ms(),
    }
    parent_short = app_v2_detail_data(
        NOTE_A,
        title="",
        body="PARENT_BODY_MARKER，想找靠谱团队做方案，预算充足。",
    )
    card = parent_short["data"][0]
    card["comments"] = [nested_comment]
    card["content"] = "NESTED_COMMENT_MARKER_IGNORED"
    wrapped_parent = app_v2_detail_data(
        NOTE_A,
        title="SLASH_TITLE",
        body="DESC_PARENT_BODY，预算充足。",
    )
    wrapped_parent["data"][0]["image_list"] = [
        {"url_default": "https://synthetic.invalid/NESTED_COMMENT_MARKER"}
    ]
    cases = {
        "short_parent": (parent_short, None),
        "wrapped_parent": (wrapped_parent, None),
        "comment_only": (
            {
                "code": 0,
                "success": True,
                "data": [
                    {
                        "id": NOTE_A,
                        "model_type": "note",
                        "comments": [nested_comment],
                    }
                ],
            },
            "detail_unparseable",
        ),
        "conflict": (
            {
                **parent_short,
                "data": [
                    {
                        **parent_short["data"][0],
                        "id": NOTE_B,
                    }
                ],
            },
            "note_identity_mismatch",
        ),
    }
    for name, (detail_data, expected_error) in cases.items():
        context, gate = _paid_workspace(tmp_path / ("detail-" + name), budget=6)
        transport = FakeTikHub(
            handler=lambda path, params, headers, timeout, data=detail_data: (
                _detail_response(data)
                if path == tikhub.DETAIL_PATH
                else FakeTikHub().get(path, params, headers, timeout)
            )
        )
        driver = tikhub.TikHubDriver(context, transport=transport)
        driver.bind_task_scope(name)
        assert [n["note_id"] for n in driver.search_notes("本地")] == [NOTE_A]
        if expected_error:
            with pytest.raises(tikhub.TikHubRequestError) as caught:
                driver.fetch_note(NOTE_A, include_comments=False)
            assert caught.value.reason == expected_error
        else:
            fetched = driver.fetch_note(NOTE_A, include_comments=False)
            assert fetched["note"]["note_id"] == NOTE_A
            assert fetched["note"]["body"] == (
                "DESC_PARENT_BODY，预算充足。"
                if name == "wrapped_parent"
                else parent_short["data"][0]["desc"]
            )
            assert fetched["note"]["author_id"] == AUTHOR_A
            assert "NESTED_COMMENT_MARKER" not in fetched["note"]["body"]
        cache_file = next(
            (context.base_dir / "cache" / "tikhub_paid").glob("*.json")
        )
        payload = json.loads(cache_file.read_text(encoding="utf-8"))
        stored = payload["notes"].get(NOTE_A)
        if expected_error:
            assert stored is None
            assert "NESTED_COMMENT_MARKER" not in cache_file.read_text(
                encoding="utf-8"
            )
            expected_spent = 2  # search + detail attempt, no cache/model write
        else:
            assert stored["note"]["body"] == fetched["note"]["body"]
            assert stored["note"]["author_id"] == AUTHOR_A
            assert "NESTED_COMMENT_MARKER" not in cache_file.read_text(
                encoding="utf-8"
            )
            expected_spent = 2
        assert gate.budget.snapshot()["spent"] == expected_spent
        assert gate.budget.snapshot()["reserved"] == 0


def test_paid_detail_container_path_identity_and_exclusions():
    def payload(inner):
        return {"code": 200, "data": inner}

    base_inner = app_v2_detail_data(
        NOTE_A, title="A_TITLE", body="A_BODY_MARKER"
    )
    base = payload(base_inner)

    single_dict_inner = app_v2_detail_data(
        NOTE_A, title="A_TITLE", body="A_BODY_MARKER"
    )
    single_dict_inner["data"] = single_dict_inner["data"][0]
    single_dict = payload(single_dict_inner)

    direct_inner = {
        **base_inner["data"][0],
        "code": 0,
        "success": True,
    }
    direct_dict = {"code": 200, "data": direct_inner}

    decoys_inner = app_v2_detail_data(
        NOTE_A, title="A_TITLE", body="A_BODY_MARKER"
    )
    decoys_inner["params"] = {"note_id": NOTE_B}
    decoys_inner["user"] = {"note_id": NOTE_B, "user_id": AUTHOR_B}
    decoys_inner["comments"] = [
        {"note_id": NOTE_B, "comment_id": COMMENT_B, "content": "COMMENT_DECOY"}
    ]
    decoys_inner["share"] = {"note_id": NOTE_B, "desc": "SHARE_DECOY"}
    decoys_inner["recommend"] = [{"note_id": NOTE_B, "title": "REC_DECOY"}]
    decoys = payload(decoys_inner)

    desc_only_inner = app_v2_detail_data(
        NOTE_A, title="A_TITLE", body="A_BODY_MARKER"
    )
    item = desc_only_inner["data"][0]
    item["content"] = "IGNORED_CONTENT"
    item["body"] = "IGNORED_BODY"
    item["comments"] = [{"content": "COMMENT_DECOY"}]
    desc_only = payload(desc_only_inner)

    nested_code_zero = payload(
        app_v2_detail_data(NOTE_A, title="A_TITLE", body="A_BODY_MARKER")
    )
    nested_code_zero["data"].pop("success")
    valid_cases = {
        "real_array": base,
        "single_dict": single_dict,
        "direct_data_dict": direct_dict,
        "decoys_ignored": decoys,
        "desc_only": desc_only,
        "no_success_marker": nested_code_zero,
    }
    for name, data in valid_cases.items():
        note = extract_app_v2_note_detail(data, NOTE_A)
        assert note is not None and note["note_id"] == NOTE_A, name
        assert note["body"] == "A_BODY_MARKER", name
        assert note["interactions"]["liked_count"] == "12", name

    no_id_inner = app_v2_detail_data(
        NOTE_A, title="A_TITLE", body="A_BODY_MARKER"
    )
    no_id_inner["data"][0].pop("id")
    assert extract_app_v2_note_detail(payload(no_id_inner), NOTE_A) is None

    def conflicted(change):
        inner = app_v2_detail_data(
            NOTE_A, title="A_TITLE", body="A_BODY_MARKER"
        )
        change(inner)
        return payload(inner)

    conflict_cases = {
        "wrong_id": conflicted(
            lambda d: d["data"][0].update(id=NOTE_B)
        ),
        "alias_conflict": conflicted(
            lambda d: d["data"][0].update(note_id=NOTE_B)
        ),
        "ancestor_data_conflict": conflicted(
            lambda d: d.update(note_id=NOTE_B)
        ),
        "nested_card_wrong_id": conflicted(
            lambda d: d["data"][0].update(
                note_card={"note_id": NOTE_B, "title": "B", "desc": "B"}
            )
        ),
    }
    for name, data in conflict_cases.items():
        with pytest.raises(ValueError) as caught:
            extract_app_v2_note_detail(data, NOTE_A)
        assert str(caught.value) == "note_identity_mismatch", name

    # Business failures are rejected before parsing (strict markers).
    for name, change in (
        ("root_code", lambda p: p.update(code=1)),
        ("root_data_null", lambda p: p.update(data=None)),
        ("data_code", lambda p: p["data"].update(code=1)),
        ("data_success_false", lambda p: p["data"].update(success=False)),
        ("data_ok_false", lambda p: p["data"].update(ok=False)),
        ("inner_data_null", lambda p: p["data"].update(data=None)),
        ("explicit_error", lambda p: p["data"].update(error="SYNTHETIC")),
    ):
        bad = json.loads(json.dumps(base, ensure_ascii=False))
        change(bad)
        assert extract_app_v2_note_detail(bad, NOTE_A) is None, name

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
                            "title": "OLD_TITLE",
                            "desc": "OLD_BODY",
                            "user": {"user_id": AUTHOR_A},
                        },
                    }
                ]
            },
        },
    }
    assert extract_app_v2_note_detail(old_payload, NOTE_A) is None


def test_paid_detail_parent_conflicts_stop_before_comments_model_and_cache(
    tmp_path,
):
    results = {}
    for name in ("matching", "parent_b_child_a", "parent_a_child_b"):
        context = _service_workspace(tmp_path / name)
        llm = FakeLLM(quote="预算充足")

        def handler(path, params, headers, timeout, name=name):
            reply = FakeTikHub().get(path, params, headers, timeout)
            if path == tikhub.DETAIL_PATH:
                detail = reply["json"]["data"]
                if name == "parent_b_child_a":
                    detail["data"][0]["id"] = NOTE_B
                elif name == "parent_a_child_b":
                    detail["data"][0]["note_id"] = NOTE_B
            return reply

        transport = FakeTikHub(handler=handler)
        handle = start_single(
            context.root,
            settings=service_settings(
                bsk_exec_fn=FakeBsk(),
                tikhub_transport=transport,
                llm_opener=llm,
            ),
        )
        try:
            client = handle.client()
            client.v1_configure_source(
                {
                    "actor": "human",
                    "confirm": True,
                    "source": "tikhub",
                    "enabled": True,
                    "budget_cents": 4,
                }
            )
            started = client.v1_start_run(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": "close5-" + name,
                    "options": {"include_comments": True},
                }
            )
            run = wait_run(client, started["run_id"], timeout=20)
            cache_dir = handle.context.base_dir / "cache" / "tikhub_paid"
            cached = any(
                NOTE_A in json.loads(path.read_text(encoding="utf-8")).get("notes", {})
                for path in cache_dir.glob("*.json")
            )
            results[name] = (
                run.get("status"),
                run.get("error"),
                [call["path"] for call in transport.calls],
                llm.calls,
                cached,
            )
        finally:
            handle.stop()
    assert results["matching"][0] == "completed"
    assert results["matching"][2] == [
        tikhub.SEARCH_PATH,
        tikhub.DETAIL_PATH,
        tikhub.COMMENTS_PATH,
    ]
    assert results["matching"][3] >= 1 and results["matching"][4] is True
    for name in ("parent_b_child_a", "parent_a_child_b"):
        status, error, calls, model_calls, cached = results[name]
        assert status == "failed", name
        assert "note_identity_mismatch" in (error or ""), name
        assert calls == [tikhub.SEARCH_PATH, tikhub.DETAIL_PATH], name
        assert model_calls == 0, name
        assert cached is False, name


def test_search_without_data_is_rejected_before_detail_and_model(tmp_path):
    context, gate = _paid_workspace(tmp_path / "search-no-data", budget=5)
    calls = []

    def handler(path, params, headers, timeout):
        calls.append(path)
        if path == tikhub.SEARCH_PATH:
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "items": [
                        {
                            "note_id": NOTE_A,
                            "display_title": "标题",
                            "desc": "正文",
                            "user": {"user_id": AUTHOR_A},
                        }
                    ],
                },
                "error": None,
            }
        return FakeTikHub().get(path, params, headers, timeout)

    driver = tikhub.TikHubDriver(context, transport=FakeTikHub(handler=handler))
    driver.bind_task_scope("missing")
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.search_notes("本地")
    assert caught.value.reason == "search_unparseable" and caught.value.fatal is True
    assert calls == [tikhub.SEARCH_PATH]
    assert gate.budget.snapshot()["spent"] == 1
    assert gate.budget.snapshot()["reserved"] == 0
    assert not list((context.base_dir / "cache" / "tikhub_paid").glob("*.json"))


def test_paid_detail_comment_never_reaches_judge_in_short_or_no_post_case(tmp_path):
    def run_case(name, detail_mutator):
        context = _service_workspace(tmp_path / name)
        llm = FakeLLM(quote="预算充足")

        def handler(path, params, headers, timeout):
            reply = FakeTikHub().get(path, params, headers, timeout)
            if path == tikhub.DETAIL_PATH:
                reply["json"]["data"] = detail_mutator(
                    dict(reply["json"]["data"])
                )
            return reply

        transport = FakeTikHub(handler=handler)
        handle = start_single(
            context.root,
            settings=service_settings(
                bsk_exec_fn=FakeBsk(),
                tikhub_transport=transport,
                llm_opener=llm,
            ),
        )
        try:
            client = handle.client()
            client.v1_configure_source(
                {
                    "actor": "human",
                    "confirm": True,
                    "source": "tikhub",
                    "enabled": True,
                    "budget_cents": 42,
                }
            )
            started = client.v1_start_run(
                {
                    "pack": {"name": "design", "version": "1.0.0"},
                    "source": "tikhub",
                    "task_id": "fixed",
                    "options": {"include_comments": True},
                }
            )
            run = wait_run(client, started["run_id"], timeout=20)
            cache_dir = handle.context.base_dir / "cache" / "tikhub_paid"
            cache_text = "\n".join(
                path.read_text(encoding="utf-8")
                for path in cache_dir.glob("*.json")
            )
            return run, transport, llm, cache_text
        finally:
            handle.stop()

    nested = {
        "note_id": NOTE_A,
        "comment_id": COMMENT_B,
        "id": COMMENT_B,
        "content": "JUDGE_COMMENT_MARKER，想找设计团队做海报，预算充足。",
        "user": {"user_id": AUTHOR_B},
        "time": recent_epoch_ms(),
    }

    def short_parent(data):
        item = data["data"][0]
        item.pop("time", None)
        item.pop("title", None)
        item["desc"] = "PARENT_BODY_MARKER，想找团队做方案，预算充足。"
        item["comments"] = [dict(nested)]
        return data

    run, transport, llm, cache_text = run_case("short", short_parent)
    assert run["status"] == "completed"
    assert "PARENT_BODY_MARKER" in cache_text
    assert "JUDGE_COMMENT_MARKER" not in cache_text
    assert llm.calls >= 1
    assert not any("JUDGE_COMMENT_MARKER" in str(req["body"]) for req in llm.requests)

    def no_post(data):
        data["data"] = []
        data["comments"] = [dict(nested)]
        return data

    run, transport, llm, cache_text = run_case("no-post", no_post)
    assert run["status"] == "failed"
    assert "detail_unparseable" in (run.get("error") or "")
    assert "JUDGE_COMMENT_MARKER" not in cache_text
    assert [call["path"] for call in transport.calls] == [
        tikhub.SEARCH_PATH,
        tikhub.DETAIL_PATH,
    ]
    assert llm.calls == 0


def test_paid_detail_business_failure_stops_batch_with_chinese_error(tmp_path):
    context = _service_workspace(tmp_path / "r5-business")
    llm = FakeLLM(quote="预算充足")
    marker = "SYNTHETIC_R5_BUSINESS_MARKER"

    def handler(path, params, headers, timeout):
        if path == tikhub.SEARCH_PATH:
            return FakeTikHub(note_ids=[NOTE_A, NOTE_B]).get(
                path, params, headers, timeout
            )
        if path == tikhub.DETAIL_PATH:
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "data": {
                        "ok": True,
                        "success": False,
                        "code": 40013,
                        "msg": marker,
                        "data": None,
                    },
                },
                "error": None,
            }
        return {
            "status": 200,
            "json": {"code": 200, "data": {"comments": []}},
            "error": None,
        }

    transport = FakeTikHub(handler=handler)
    handle = start_single(
        context.root,
        settings=service_settings(
            bsk_exec_fn=FakeBsk(),
            tikhub_transport=transport,
            llm_opener=llm,
        ),
    )
    try:
        client = handle.client()
        client.v1_configure_source(
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget_cents": 42,
            }
        )
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "r5-business",
                "options": {"include_comments": True},
            }
        )
        run = wait_run(client, started["run_id"], timeout=20)
        cache_dir = handle.context.base_dir / "cache" / "tikhub_paid"
        cache_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted(cache_dir.glob("*.json"))
        )
        snapshot = EgressGate(handle.context).budget.snapshot()
        cache_notes = [
            json.loads(path.read_text(encoding="utf-8")).get("notes")
            for path in cache_dir.glob("*.json")
        ]
    finally:
        handle.stop()

    assert run["status"] == "failed"
    assert run["error"] == "详情服务未返回可用笔记，已停止，未重试"
    assert [call["path"] for call in transport.calls] == [
        tikhub.SEARCH_PATH,
        tikhub.DETAIL_PATH,
    ]
    assert llm.calls == 0
    assert marker not in (run.get("error") or "")
    assert marker not in cache_text
    assert all(notes == {} for notes in cache_notes)
    counts = run.get("counts") or {}
    assert counts["requests_made"] == 2
    assert counts["billable_requests"] == 2
    assert counts["cost_cents"] == 2
    assert counts["technical_failures"] == 1
    assert counts["posts_fetched"] == 0
    assert counts["comments_fetched"] == 0
    assert counts["model_calls"] == 0
    assert counts["judged_total"] == 0
    assert snapshot["spent"] == 2 and snapshot["reserved"] == 0


def test_readonly_cache_target_is_rejected_before_paid_comment_backfill(tmp_path):
    context = _service_workspace(tmp_path / "readonly")
    llm = FakeLLM(quote="预算充足")
    transport = FakeTikHub()
    handle = start_single(
        context.root,
        settings=service_settings(
            bsk_exec_fn=FakeBsk(),
            tikhub_transport=transport,
            llm_opener=llm,
        ),
    )
    try:
        client = handle.client()
        client.v1_configure_source(
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget_cents": 9,
            }
        )
        first = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": "replay",
                "options": {"include_comments": False},
            }
        )
        first_run = wait_run(client, first["run_id"], timeout=20)
        assert first_run["status"] == "completed"
        ledger = EgressGate(handle.context)
        assert ledger.budget.snapshot()["spent"] == 2
        assert len(transport.calls) == 2
        cache_file = next(
            (handle.context.base_dir / "cache" / "tikhub_paid").glob("*.json")
        )
        original = cache_file.read_bytes()
        cache_file.chmod(stat_module.S_IREAD)
        try:
            for _ in range(2):
                pending = client.v1_start_run(
                    {
                        "pack": {"name": "design", "version": "1.0.0"},
                        "source": "tikhub",
                        "task_id": "replay",
                        "options": {"include_comments": True},
                    }
                )
                run = wait_run(client, pending["run_id"], timeout=20)
                assert run["status"] == "failed"
                assert "cache_state_abnormal" in (run.get("error") or "")
                assert run["counts"]["billable_requests"] == 0
                assert len(transport.calls) == 2
                assert ledger.budget.snapshot()["spent"] == 2
                assert ledger.budget.snapshot()["reserved"] == 0
                assert cache_file.read_bytes() == original
        finally:
            cache_file.chmod(stat_module.S_IWRITE | stat_module.S_IREAD)
    finally:
        handle.stop()


def test_preflight_keeps_preexisting_scratch_file_on_collision(tmp_path):
    directory = tmp_path / "collision"
    directory.mkdir()
    target = directory / "target.json"
    target.write_text("{}", encoding="utf-8")
    occupied = directory / ("d" * 16 + ".tmp")
    occupied.write_text("synthetic", encoding="utf-8")
    store = state_module.StateStore(target)
    with patch.object(
        state_module, "_scratch_name", return_value=occupied.name
    ):
        with pytest.raises((FileExistsError, state_module.StateError)):
            store.preflight()
    assert target.read_text(encoding="utf-8") == "{}"
    assert occupied.read_text(encoding="utf-8") == "synthetic"
    assert not store._lock_path.exists()
