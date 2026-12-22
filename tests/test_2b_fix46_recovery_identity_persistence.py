"""Phase 2B Fix 46: persist recovered open identity before page validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepsale import source_runs
from deepsale.drivers import xhs_bsk as bsk
from deepsale.gates import RiskGuard
from deepsale.workspace import WorkspaceContext
from p2b_harness import (
    AUTHOR_A,
    NOTE_A,
    NOTE_B,
    TOKEN_MARK,
    FakeBsk,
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


def _card(note_id: str) -> dict:
    return {
        "values": {
            "title_href": "/explore/%s?xsec_token=%s" % (note_id, TOKEN_MARK),
            "title": "设计需求 %s" % note_id[:4],
            "author": "作者",
        }
    }


def _notes(*note_ids: str) -> dict:
    return {
        note_id: {
            "title": "设计需求 %s" % note_id[:4],
            "body": "想找靠谱团队做方案，预算充足",
            "author_id": AUTHOR_A,
        }
        for note_id in note_ids
    }


def _driver(context, exec_fn):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=exec_fn,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner)


def _mutate_recovery_open(fake: FakeBsk, mutate):
    def exec_fn(argv, env, timeout, creationflags, cwd):
        result = fake(argv, env, timeout, creationflags, cwd)
        if (
            argv[1] == "open"
            and "/explore/" in argv[2]
            and result.returncode == 0
        ):
            payload = json.loads(result.stdout)
            mutate(payload)
            return fake._ok(payload)
        return result

    return exec_fn


def _assert_identity_matches(driver: bsk.BskDriver, fake: FakeBsk) -> None:
    record = driver.usage.session_record()
    assert record["session_id"] == fake.session_id
    assert record["tab_id"] == fake.tab_id
    assert (
        driver._session_id,
        driver._tab_id,
        driver._context_id,
        driver._observation_id,
    ) == (
        fake.session_id,
        fake.tab_id,
        fake.context_id,
        fake.observation_id,
    )


def test_fix46_deleted_recovery_open_persists_new_session_before_error(
    tmp_path,
) -> None:
    context = _workspace(tmp_path / "deleted")
    fake = FakeBsk(
        search_card_items=[_card(NOTE_A), _card(NOTE_B)],
        search_links=[],
        notes=_notes(NOTE_A, NOTE_B),
        body="内容已删除",
        navigate_observation_changed=True,
    )
    driver = _driver(context, fake)
    assert [note["note_id"] for note in driver.search_notes("设计")] == [
        NOTE_A,
        NOTE_B,
    ]
    assert (fake.session_id, fake.tab_id) == ("sess-1", 1)

    with pytest.raises(bsk.BskNoteUnavailable) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == "deleted"
    assert (fake.session_id, fake.tab_id) == ("sess-2", 2)
    _assert_identity_matches(driver, fake)

    fetched = driver.fetch_note(NOTE_B, include_comments=False)
    assert fetched["note"]["note_id"] == NOTE_B
    assert fetched["note"]["body"] == "想找靠谱团队做方案，预算充足"
    commands = fake.commands()
    assert commands.count("close") == 1
    assert commands.count("open") == 2
    assert commands.count("navigate") == 2
    _assert_identity_matches(driver, fake)


@pytest.mark.parametrize(
    ("label", "override_fields", "expected_error", "expected_reason"),
    [
        (
            "login-wall",
            {"title": "请先登录"},
            bsk.BskHumanRequired,
            "login_required",
        ),
        (
            "error-page",
            {"vom": {"text": "页面不存在"}},
            bsk.BskEnvironmentError,
            "error_page",
        ),
    ],
)
def test_fix46_recovery_open_validation_failure_keeps_new_identity(
    tmp_path, label, override_fields, expected_error, expected_reason
) -> None:
    context = _workspace(tmp_path / label)
    fake = FakeBsk(
        search_card_items=[_card(NOTE_A)],
        search_links=[],
        notes=_notes(NOTE_A),
        navigate_observation_changed=True,
    )

    def mutate(payload):
        payload.update(override_fields)

    driver = _driver(context, _mutate_recovery_open(fake, mutate))
    assert [note["note_id"] for note in driver.search_notes("设计")] == [NOTE_A]

    with pytest.raises(expected_error) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == expected_reason
    assert (fake.session_id, fake.tab_id) == ("sess-2", 2)
    _assert_identity_matches(driver, fake)

    if expected_error is bsk.BskHumanRequired:
        RiskGuard(context).manual_resume(actor="human")
        driver.env_guard.reset()
    payload = driver._probe_sync()
    assert payload is not None
    assert payload["session_id"] == "sess-2"
    assert payload["tab_id"] == 2


def _drop_identity_and_login_wall(payload) -> None:
    payload["title"] = "请先登录"
    payload.pop("session_id", None)
    payload.pop("tab_id", None)


def _bad_identity_and_error_page(payload) -> None:
    payload["vom"] = {"text": "页面不存在"}
    payload["session_id"] = 123


@pytest.mark.parametrize(
    ("label", "mutate", "expected_error", "expected_reason"),
    [
        (
            "human-missing-identity",
            _drop_identity_and_login_wall,
            bsk.BskHumanRequired,
            "login_required",
        ),
        (
            "error-invalid-identity",
            _bad_identity_and_error_page,
            bsk.BskEnvironmentError,
            "error_page",
        ),
    ],
)
def test_fix46_invalid_open_identity_is_not_recorded_and_original_error_remains(
    tmp_path, label, mutate, expected_error, expected_reason
) -> None:
    context = _workspace(tmp_path / label)
    fake = FakeBsk(
        search_card_items=[_card(NOTE_A)],
        search_links=[],
        notes=_notes(NOTE_A),
        navigate_observation_changed=True,
    )
    driver = _driver(context, _mutate_recovery_open(fake, mutate))
    assert [note["note_id"] for note in driver.search_notes("设计")] == [NOTE_A]
    assert (fake.session_id, fake.tab_id) == ("sess-1", 1)

    with pytest.raises(expected_error) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == expected_reason
    assert (fake.session_id, fake.tab_id) == ("sess-2", 2)
    record = driver.usage.session_record()
    assert (record["session_id"], record["tab_id"]) == ("sess-1", 1)


def test_fix46_normal_fresh_open_failure_persists_new_identity(tmp_path) -> None:
    context = _workspace(tmp_path / "fresh")
    fake = FakeBsk(
        session_exists=False,
        body="内容已删除",
        notes=_notes(NOTE_A),
    )
    driver = _driver(context, fake)
    driver.usage.record_session(driver._scope_fingerprint, "sess-1", 1)
    fake.session_id = "sess-2"
    fake.tab_id = 2

    with pytest.raises(bsk.BskNoteUnavailable) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == "deleted"
    assert (fake.session_id, fake.tab_id) == ("sess-2", 2)
    _assert_identity_matches(driver, fake)
    payload = driver._probe_sync()
    assert payload is not None
    assert payload["session_id"] == "sess-2"
    assert payload["tab_id"] == 2


def test_fix46_close_diagnostic_is_whitelisted() -> None:
    error = bsk.BskCliError("bsk_cli_exit", cli_command="close", exit_code=1)
    assert source_runs._bsk_cli_diagnostic(error) == " [command=close exit=1]"
