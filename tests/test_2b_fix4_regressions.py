"""2B fourth-review regressions: paid detail body isolation, read-only cache
preflight, exclusive scratch cleanup and missing-data search rejection."""

from __future__ import annotations

import json
import stat as stat_module
from pathlib import Path
from unittest.mock import patch

import pytest

from deepsale import state as state_module
from deepsale.adapters.xiaohongshu import extract_note_and_comments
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
    parent_short = {
        "note_id": NOTE_A,
        "desc": "PARENT_BODY_MARKER，想找靠谱团队做方案，预算充足。",
        "user": {"user_id": AUTHOR_A},
        "comments": [nested_comment],
    }
    cases = {
        "short_parent": (parent_short, None),
        "wrapped_parent": ({"note": dict(parent_short)}, None),
        "comment_only": ({"comments": [nested_comment]}, "detail_unparseable"),
        "conflict": (
            {
                "items": [
                    {
                        "note_id": NOTE_A,
                        "id": NOTE_B,
                        "content": "CONFLICT_BODY_MARKER，想找团队，预算充足。",
                        "user": {"user_id": AUTHOR_B},
                        "time": recent_epoch_ms(),
                    }
                ]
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
            assert fetched["note"]["body"] == parent_short["desc"]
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
            assert stored["note"]["body"] == parent_short["desc"]
            assert stored["note"]["author_id"] == AUTHOR_A
            assert "NESTED_COMMENT_MARKER" not in cache_file.read_text(
                encoding="utf-8"
            )
            expected_spent = 2
        assert gate.budget.snapshot()["spent"] == expected_spent
        assert gate.budget.snapshot()["reserved"] == 0


def test_paid_detail_container_path_identity_and_exclusions():
    alt_id = "alt-note-id-0000000000"
    body = {
        "note_id": NOTE_A,
        "title": "A_TITLE",
        "desc": "A_BODY_MARKER",
        "user": {"user_id": AUTHOR_A},
    }
    decoy_notes = {
        "user": {
            "note_id": NOTE_B,
            "title": "USER_DECOY",
            "desc": "USER_DECOY",
            "user_id": AUTHOR_B,
        },
        "params": {
            "note_id": NOTE_B,
            "title": "ECHO_DECOY",
            "desc": "ECHO_DECOY",
        },
        "comments": [
            {
                "note_id": NOTE_B,
                "comment_id": COMMENT_B,
                "content": "COMMENT_DECOY",
            }
        ],
        "share": {
            "note_id": NOTE_B,
            "title": "SHARE_DECOY",
            "desc": "SHARE_DECOY",
        },
        "recommend": [
            {
                "note_id": NOTE_B,
                "title": "RECOMMEND_DECOY",
                "desc": "RECOMMEND_DECOY",
            }
        ],
    }
    valid_cases = {
        "direct": body,
        "anonymous_wrapper": {"note": dict(body)},
        "matching_wrapper": {"note_id": NOTE_A, "items": [dict(body)]},
        "matching_id_wrapper": {"id": NOTE_A, "items": [dict(body)]},
        "nested_matching": {
            "note_id": NOTE_A,
            "items": [{"note_id": NOTE_A, "note": dict(body)}],
        },
        "decoys_ignored": {**body, **decoy_notes},
        "typed_decoys_ignored": {
            "note_id": NOTE_A,
            "items": [
                dict(body),
                {
                    "type": "recommend",
                    "note_id": NOTE_B,
                    "title": "REC_TYPED",
                    "desc": "REC_TYPED",
                },
                {
                    "type": "share",
                    "note_id": NOTE_B,
                    "title": "SHARE_TYPED",
                    "desc": "SHARE_TYPED",
                },
            ],
        },
    }
    for name, data in valid_cases.items():
        note, _comments = extract_note_and_comments({"data": data}, NOTE_A)
        assert note is not None and note["note_id"] == NOTE_A, name
        assert note["body"] == "A_BODY_MARKER", name

    conflict_cases = {
        "parent_b_child_a": {"note_id": NOTE_B, "items": [dict(body)]},
        "parent_a_child_b": {
            "note_id": NOTE_A,
            "items": [{**body, "note_id": NOTE_B}],
        },
        "nested_b_note_a": {
            "items": [{"note_id": NOTE_B, "note": dict(body)}]
        },
        "nested_a_note_b": {
            "items": [
                {"note_id": NOTE_A, "note": {**body, "note_id": NOTE_B}}
            ]
        },
        "same_level_wrapper_conflict": {
            "note_id": NOTE_B,
            "noteId": alt_id,
            "items": [dict(body)],
        },
        "same_level_body_conflict": {
            "note_id": NOTE_A,
            "items": [{**body, "noteId": NOTE_B}],
        },
        "ancestor_id_b": {"id": NOTE_B, "items": [dict(body)]},
    }
    for name, data in conflict_cases.items():
        with pytest.raises(ValueError) as caught:
            extract_note_and_comments({"data": data}, NOTE_A)
        assert str(caught.value) == "note_identity_mismatch", name

    only_decoys = {
        "params": decoy_notes["params"],
        "user": decoy_notes["user"],
        "comments": decoy_notes["comments"],
        "share": decoy_notes["share"],
        "recommend": decoy_notes["recommend"],
    }
    note, _comments = extract_note_and_comments({"data": only_decoys}, NOTE_B)
    assert note is None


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
                body = reply["json"]["data"]
                if name == "matching":
                    reply["json"]["data"] = {
                        "note_id": NOTE_A,
                        "items": [body],
                    }
                elif name == "parent_b_child_a":
                    reply["json"]["data"] = {
                        "note_id": NOTE_B,
                        "items": [body],
                    }
                else:
                    reply["json"]["data"] = {
                        "note_id": NOTE_A,
                        "items": [{**body, "note_id": NOTE_B}],
                    }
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
        data.pop("time", None)
        data.pop("title", None)
        data["desc"] = "PARENT_BODY_MARKER，想找团队做方案，预算充足。"
        data["comments"] = [dict(nested)]
        return data

    run, transport, llm, cache_text = run_case("short", short_parent)
    assert run["status"] == "completed"
    assert "PARENT_BODY_MARKER" in cache_text
    assert "JUDGE_COMMENT_MARKER" not in cache_text
    assert llm.calls >= 1
    assert not any("JUDGE_COMMENT_MARKER" in str(req["body"]) for req in llm.requests)

    def no_post(data):
        data.clear()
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
