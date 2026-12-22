"""Phase 2B Fix 45: recover once from observation_changed via self-scoped close."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepsale.drivers import xhs_bsk as bsk
from deepsale.workspace import WorkspaceContext
from p2b_harness import (
    AUTHOR_A,
    NOTE_A,
    TOKEN_MARK,
    FakeBsk,
    FakeCompleted,
    bsk_secrets_lines,
    make_bsk_home,
)


def _workspace(
    root: Path,
    *,
    min_interval: str | None = "0",
    max_total_loads: int = 20,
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
    return context


def _card(note_id: str = NOTE_A) -> dict:
    return {
        "values": {
            "title_href": "/explore/%s?xsec_token=%s" % (note_id, TOKEN_MARK),
            "title": "设计需求",
            "author": "作者",
        }
    }


def _notes(note_id: str = NOTE_A) -> dict:
    return {
        note_id: {
            "title": "设计需求",
            "body": "想找靠谱团队做方案，预算充足",
            "author_id": AUTHOR_A,
        }
    }


def _fake(**kwargs) -> FakeBsk:
    return FakeBsk(
        search_card_items=[_card()],
        search_links=[],
        notes=_notes(),
        **kwargs,
    )


def _driver(context, fake: FakeBsk):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner)


def test_fix45_observation_changed_navigate_closes_reopens_with_fresh_ids(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "recover")
    fake = _fake(navigate_observation_changed=True)
    driver = _driver(context, fake)
    assert [note["note_id"] for note in driver.search_notes("设计")] == [NOTE_A]
    old_identity = (
        fake.session_id,
        fake.tab_id,
        fake.context_id,
        fake.observation_id,
    )
    assert (
        driver._session_id,
        driver._tab_id,
        driver._context_id,
        driver._observation_id,
    ) == old_identity

    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    assert fetched["note"]["note_id"] == NOTE_A
    assert fetched["note"]["body"] == "想找靠谱团队做方案，预算充足"

    commands = fake.commands()
    assert commands.count("navigate") == 1
    assert commands.count("close") == 1
    assert commands.count("open") == 2
    close_calls = [
        call["argv"] for call in fake.calls if call["argv"][0] == "close"
    ]
    assert close_calls == [["close", "--scope", "scope-1", "--json"]]
    assert "--all" not in close_calls[0]

    navigate_index = next(
        index
        for index, call in enumerate(fake.calls)
        if call["argv"][0] == "navigate"
    )
    close_index = next(
        index
        for index, call in enumerate(fake.calls)
        if call["argv"][0] == "close"
    )
    open_indices = [
        index
        for index, call in enumerate(fake.calls)
        if call["argv"][0] == "open"
    ]
    assert len(open_indices) == 2
    assert navigate_index < close_index < open_indices[-1]
    recovery_open = fake.calls[open_indices[-1]]["argv"]
    assert recovery_open[1] == (
        "https://www.xiaohongshu.com/explore/%s?xsec_token=%s&xsec_source=pc_search"
        % (NOTE_A, TOKEN_MARK)
    )

    new_identity = (
        fake.session_id,
        fake.tab_id,
        fake.context_id,
        fake.observation_id,
    )
    assert new_identity != old_identity
    assert (
        driver._session_id,
        driver._tab_id,
        driver._context_id,
        driver._observation_id,
    ) == new_identity
    session = driver.usage.session_record()
    assert session["session_id"] == fake.session_id
    assert session["tab_id"] == fake.tab_id

    assert driver.stats()["loads_used"] == 2
    assert driver.stats()["page_loads"] == 2
    assert driver.details_made == 1
    assert driver.searches_made == 1


def test_fix45_navigate_failure_and_recovery_throttle_ordering(tmp_path) -> None:
    context = _workspace(tmp_path / "ordering", min_interval=None)
    cfg = bsk.BskConfig.from_workspace(context)
    assert cfg.min_interval_s == 3.0
    fake = _fake(navigate_observation_changed=True)
    now = {"t": 0.0}
    events: list[dict] = []

    def sleep_fn(seconds):
        events.append(
            {
                "kind": "sleep",
                "t": now["t"],
                "duration": round(float(seconds), 6),
            }
        )
        now["t"] += float(seconds)

    def exec_fn(argv, env, timeout, creationflags, cwd):
        events.append(
            {
                "kind": "cli",
                "command": argv[1],
                "t": now["t"],
                "argv": list(argv[1:]),
            }
        )
        return fake(argv, env, timeout, creationflags, cwd)

    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=exec_fn,
        clock=lambda: now["t"],
        sleep_fn=sleep_fn,
    )
    driver = bsk.BskDriver(context, cfg, runner=runner)
    assert [note["note_id"] for note in driver.search_notes("设计")] == [NOTE_A]
    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    assert fetched["note"]["note_id"] == NOTE_A

    navigate_index = next(
        index
        for index, event in enumerate(events)
        if event["kind"] == "cli" and event["command"] == "navigate"
    )
    sync_indices = [
        index
        for index, event in enumerate(events)
        if event["kind"] == "cli"
        and event["command"] == "sync"
        and index < navigate_index
    ]
    assert sync_indices
    final_sync_index = sync_indices[-1]
    assert not any(
        event["kind"] == "sleep"
        for event in events[final_sync_index + 1 : navigate_index]
    )

    close_index = next(
        index
        for index, event in enumerate(events)
        if event["kind"] == "cli" and event["command"] == "close"
    )
    assert navigate_index < close_index
    assert not any(
        event["kind"] == "sleep"
        for event in events[navigate_index + 1 : close_index]
    )
    recovery_open_index = next(
        index
        for index, event in enumerate(events)
        if index > close_index
        and event["kind"] == "cli"
        and event["command"] == "open"
    )
    throttle_sleeps = [
        event
        for event in events[close_index + 1 : recovery_open_index]
        if event["kind"] == "sleep"
    ]
    assert len(throttle_sleeps) == 1
    assert throttle_sleeps[0]["duration"] == 3.0
    assert throttle_sleeps[0]["t"] == events[navigate_index]["t"]
    assert (
        events[recovery_open_index]["t"] - events[navigate_index]["t"]
        >= cfg.min_interval_s
    )
    assert events[recovery_open_index]["argv"] == [
        "open",
        "https://www.xiaohongshu.com/explore/%s?xsec_token=%s&xsec_source=pc_search"
        % (NOTE_A, TOKEN_MARK),
        "--browser",
        "b-1",
        "--scope",
        "scope-1",
        "--no-focus",
        "--json",
    ]


@pytest.mark.parametrize(
    ("label", "failure", "expected_error", "expected_reason"),
    [
        (
            "plain-cli-exit",
            (1, "", "unexpected backend failure"),
            bsk.BskCliError,
            "bsk_cli_exit",
        ),
        (
            "observation-required",
            (
                1,
                json.dumps(
                    {
                        "code": "permission_denied",
                        "message": "The strict observation is required",
                        "exit_code": 1,
                        "data": {
                            "effect_state": "none",
                            "phase": "observation",
                            "reason": "observation_required",
                        },
                    }
                ),
                "",
            ),
            bsk.BskCliError,
            "bsk_cli_exit",
        ),
        (
            "effect-applied",
            (
                1,
                json.dumps(
                    {
                        "code": "permission_denied",
                        "message": "The strict observation changed",
                        "exit_code": 1,
                        "data": {
                            "effect_state": "applied",
                            "phase": "observation",
                            "reason": "observation_changed",
                        },
                    }
                ),
                "",
            ),
            bsk.BskCliError,
            "bsk_cli_exit",
        ),
        (
            "wrong-top-code",
            (
                1,
                json.dumps(
                    {
                        "code": "action_failed",
                        "message": "The strict observation changed",
                        "exit_code": 1,
                        "data": {
                            "effect_state": "none",
                            "phase": "observation",
                            "reason": "observation_changed",
                        },
                    }
                ),
                "",
            ),
            bsk.BskCliError,
            "bsk_cli_exit",
        ),
        (
            "human-wall",
            (
                1,
                json.dumps(
                    {
                        "code": "permission_denied",
                        "message": "captcha_required",
                        "exit_code": 1,
                        "data": {
                            "effect_state": "none",
                            "phase": "observation",
                            "reason": "observation_changed",
                        },
                    }
                ),
                "",
            ),
            bsk.BskHumanRequired,
            "captcha_required",
        ),
    ],
)
def test_fix45_non_matching_navigate_errors_do_not_recover(
    tmp_path, label, failure, expected_error, expected_reason
) -> None:
    context = _workspace(tmp_path / label)
    fake = _fake()
    returncode, stdout, stderr = failure

    def exec_fn(argv, env, timeout, creationflags, cwd):
        result = fake(argv, env, timeout, creationflags, cwd)
        if argv[1] == "navigate":
            return FakeCompleted(returncode, stdout, stderr)
        return result

    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=exec_fn,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    driver = bsk.BskDriver(context, cfg, runner=runner)
    assert [note["note_id"] for note in driver.search_notes("设计")] == [NOTE_A]
    with pytest.raises(expected_error) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == expected_reason
    commands = fake.commands()
    assert "close" not in commands
    assert commands.count("open") == 1
    assert commands.count("navigate") == 1


@pytest.mark.parametrize(
    "close_payload",
    [
        {"code": "not_found", "data": {"reason": "session_stopped"}},
        {"code": "not_found"},
        {"code": "error", "message": "already ended", "data": {"reason": "session_stopped"}},
        {
            "code": "error",
            "message": "no active session in scope scope-1",
            "data": {"reason": "no_active_session"},
        },
    ],
)
def test_fix45_close_already_missing_still_reopens(tmp_path, close_payload) -> None:
    label = close_payload.get("data", {}).get("reason", "not-found-only")
    context = _workspace(tmp_path / label)
    fake = _fake(navigate_observation_changed=True)

    def exec_fn(argv, env, timeout, creationflags, cwd):
        if argv[1] == "close":
            fake.session_opened = False
            fake._fresh_after_close = True
            fake(argv, env, timeout, creationflags, cwd)
            return FakeCompleted(1, json.dumps(close_payload), "")
        return fake(argv, env, timeout, creationflags, cwd)

    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=exec_fn,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    driver = bsk.BskDriver(context, cfg, runner=runner)
    assert [note["note_id"] for note in driver.search_notes("设计")] == [NOTE_A]
    old_identity = (
        driver._session_id,
        driver._tab_id,
        driver._context_id,
        driver._observation_id,
    )
    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    assert fetched["note"]["note_id"] == NOTE_A
    commands = fake.commands()
    assert commands.count("close") == 1
    assert commands.count("open") == 2
    assert commands.count("navigate") == 1
    new_identity = (
        driver._session_id,
        driver._tab_id,
        driver._context_id,
        driver._observation_id,
    )
    assert new_identity != old_identity
    assert new_identity == (
        fake.session_id,
        fake.tab_id,
        fake.context_id,
        fake.observation_id,
    )
    assert driver.stats()["loads_used"] == 2


@pytest.mark.parametrize(
    "close_payload",
    [
        {
            "code": "permission_denied",
            "message": "close denied",
            "exit_code": 1,
            "data": {"reason": "action_failed"},
        },
        {
            "code": "not_found",
            "message": "no active session in scope 'scope-other'",
            "exit_code": 1,
            "data": {"reason": "session_stopped", "scope": "scope-other"},
        },
    ],
)
def test_fix45_close_failure_other_kind_propagates_without_open(
    tmp_path, close_payload
) -> None:
    label = close_payload["code"]
    context = _workspace(tmp_path / label)
    fake = _fake(navigate_observation_changed=True)

    def exec_fn(argv, env, timeout, creationflags, cwd):
        result = fake(argv, env, timeout, creationflags, cwd)
        if argv[1] == "close":
            return FakeCompleted(1, json.dumps(close_payload), "")
        return result

    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=exec_fn,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    driver = bsk.BskDriver(context, cfg, runner=runner)
    assert [note["note_id"] for note in driver.search_notes("设计")] == [NOTE_A]
    with pytest.raises(bsk.BskCliError) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == "bsk_cli_exit"
    assert caught.value.error_payload == close_payload
    commands = fake.commands()
    assert commands.count("close") == 1
    assert commands.count("open") == 1
    assert commands.count("navigate") == 1
    body_reads = [
        call
        for call in fake.calls
        if call["argv"][0] == "read"
        and "--selector" in call["argv"]
        and call["argv"][call["argv"].index("--selector") + 1] == "body"
    ]
    assert body_reads == []


def test_fix45_close_validation_accepts_only_exact_self_scoped_argv(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "allowlist")
    cfg = bsk.BskConfig.from_workspace(context)
    fake = FakeBsk(session_exists=True)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    assert runner._validate(["close", "--scope", "scope-1", "--json"]) is None
    calls_before = len(fake.calls)
    for argv in (
        ["close"],
        ["close", "--scope", "scope-1"],
        ["close", "--scope", "scope-1", "--json", "--all"],
        ["close", "--all"],
        ["close", "--all", "--scope", "scope-1", "--json"],
        ["close", "sess-1", "--scope", "scope-1", "--json"],
        ["close", "--scope", "scope-1", "--json", "sess-1"],
        ["close", "--session", "sess-1", "--scope", "scope-1", "--json"],
        ["close", "--scope", "scope-other", "--json"],
        ["close", "--scope", "scope-1", "--json", "--extra"],
        ["close", "--json", "--scope", "scope-1"],
        ["close", "--scope", "scope-1", "--focus", "--json"],
        ["close", "--scope", "scope-1", "--json", "--json"],
    ):
        with pytest.raises(bsk.BskCliError):
            runner._validate(argv)
    assert len(fake.calls) == calls_before

    payload = runner.close()
    assert payload["closed"] is True
    assert fake.calls[-1]["argv"] == ["close", "--scope", "scope-1", "--json"]


def test_fix45_close_is_unthrottled_and_keeps_page_load_clock(tmp_path) -> None:
    context = _workspace(tmp_path / "throttle", min_interval=None)
    cfg = bsk.BskConfig.from_workspace(context)
    fake = FakeBsk(session_exists=True)
    now = {"t": 0.0}
    sleeps: list[float] = []
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: now["t"],
        sleep_fn=sleeps.append,
    )
    now["t"] = 10.0
    runner.open("https://www.xiaohongshu.com/search_result?keyword=test")
    assert sleeps == []
    assert runner._last_call == 10.0

    now["t"] = 10.5
    assert runner.close()["closed"] is True
    assert sleeps == []
    assert runner._last_call == 10.0

    runner.navigate(
        "https://www.xiaohongshu.com/explore/" + NOTE_A, "ctx-1", "obs-0"
    )
    assert sleeps == [2.5]
    assert runner._last_call == 10.5


def test_fix45_normal_search_and_fetch_never_close(tmp_path) -> None:
    context = _workspace(tmp_path / "normal")
    fake = _fake()
    driver = _driver(context, fake)
    assert [note["note_id"] for note in driver.search_notes("设计")] == [NOTE_A]
    fetched = driver.fetch_note(NOTE_A, include_comments=False)
    assert fetched["note"]["note_id"] == NOTE_A
    commands = fake.commands()
    assert "close" not in commands
    assert commands.count("open") == 1
    assert commands.count("navigate") == 1
    assert driver.stats()["loads_used"] == 2
