"""Phase 2B: isolated BSK free read-only driver contract and safety limits."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from deepsale import source_runs
from deepsale.drivers import xhs_bsk as bsk
from deepsale.env_guard import EnvironmentGuard
from deepsale.gates import RiskGuard
from deepsale.workspace import WorkspaceContext
from p2b_harness import (
    AUTHOR_A,
    AUTHOR_B,
    COMMENT_A,
    NOTE_A,
    NOTE_B,
    TOKEN_MARK,
    FakeBsk,
    bsk_secrets_lines,
    make_bsk_home,
    recent_date,
    rewind_bsk_batch_clock,
)


def _workspace(tmp_path: Path, *, extra: list[str] | None = None, **cfg):
    root = tmp_path / "inst"
    context = WorkspaceContext.open(root, mode="self-hosted", client="default", create=True)
    home = make_bsk_home(tmp_path)
    lines = bsk_secrets_lines(home, extra=extra, **cfg)
    context.secrets_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return context, home


def _driver(context, fake: FakeBsk, **kwargs):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner, **kwargs)


def test_bsk_config_requires_explicit_dedicated_isolated_environment(tmp_path, monkeypatch) -> None:
    context = WorkspaceContext.open(
        tmp_path / "inst", mode="self-hosted", client="default", create=True
    )
    status = bsk.bsk_status(context)
    assert status["configured"] is False and status["available"] is False
    assert status["status"] == "not_configured"
    assert "DEEPSALE_BSK_HOME" in status["missing_keys"]
    with pytest.raises(bsk.BskConfigError) as caught:
        bsk.BskConfig.from_workspace(context)
    assert caught.value.reason.startswith("missing:")

    home = make_bsk_home(tmp_path)
    context.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(home, dedicated="0")) + "\n", encoding="utf-8"
    )
    with pytest.raises(bsk.BskConfigError) as caught:
        bsk.BskConfig.from_workspace(context)
    assert caught.value.reason == "dedicated_not_confirmed"

    context.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(Path("relative-bsk-home"))) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(bsk.BskConfigError) as caught:
        bsk.BskConfig.from_workspace(context)
    assert caught.value.reason == "bsk_home_not_absolute"

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    default_home = tmp_path / ".bsk"
    default_home.mkdir()
    context.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(default_home)) + "\n", encoding="utf-8"
    )
    with pytest.raises(bsk.BskConfigError) as caught:
        bsk.BskConfig.from_workspace(context)
    assert caught.value.reason == "default_bsk_home_forbidden"

    context.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(home, browser="--focus")) + "\n", encoding="utf-8"
    )
    with pytest.raises(bsk.BskConfigError) as caught:
        bsk.BskConfig.from_workspace(context)
    assert caught.value.reason == "invalid_browser"

    context.secrets_path.write_text(
        "\n".join(
                bsk_secrets_lines(
                    home,
                    extra=["DEEPSALE_BSK_MIN_BATCH_INTERVAL_S=-1"],
                )
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(bsk.BskConfigError) as caught:
        bsk.BskConfig.from_workspace(context)
    assert caught.value.reason == "invalid_batch_interval"

    context.secrets_path.write_text(
        "\n".join(
            [
                "DEEPSALE_BSK_HOME=" + str(home),
                "DEEPSALE_BSK_BROWSER=b-1",
                "DEEPSALE_BSK_SCOPE=scope-1",
                "DEEPSALE_BSK_DEDICATED=1",
                "DEEPSALE_BSK_MAX_TOTAL_LOADS=not-a-number",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(bsk.BskConfigError) as caught:
        bsk.BskConfig.from_workspace(context)
    assert caught.value.reason == "invalid_max_total_loads"

    context.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(home, browser="b-1", scope="scope-1")) + "\n",
        encoding="utf-8",
    )
    view = bsk.bsk_status(context)
    text = json.dumps(view, ensure_ascii=False)
    assert view["configured"] is True and view["available"] is True
    assert str(home) not in text
    assert "b-1" not in text and "scope-1" not in text


def test_bsk_search_detail_real_cli_contract_and_token_isolation(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DSH_HOME", "must-not-leak")
    monkeypatch.setenv("BSK_HOME", "must-not-leak")
    context, home = _workspace(tmp_path)
    comments = [
        {
            "id": "comment-" + "%024x" % i,
            "content": "首屏评论 %d" % i,
            "date": recent_date(),
            "author_href": "/user/profile/%s?x=1" % (AUTHOR_A if i % 2 else AUTHOR_B),
        }
        for i in range(1, 6)
    ]
    fake = FakeBsk(comments=comments, token=TOKEN_MARK)
    driver = _driver(context, fake)
    notes = driver.search_notes("设计 团队")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    fetched = driver.fetch_note(NOTE_A, include_comments=True, comment_limit=10)
    assert fetched["note"]["title"] == "设计需求"
    assert fetched["note"]["body"].startswith("想找靠谱团队做方案")
    assert fetched["note"]["author_id"] == AUTHOR_A
    assert len(fetched["comments"]) <= 10
    assert fetched["comments"][0]["comment_id"] == "%024x" % 1

    commands = fake.commands()
    assert commands[0] == "status"
    assert commands[1] == "sync"
    assert "open" in commands and "click" in commands and "read" in commands
    assert "close" not in commands and "daemon" not in commands
    assert all(command in {"status", "open", "sync", "navigate", "read", "click"} for command in commands)
    for call in fake.calls:
        argv = call["argv"]
        assert "--focus" not in argv
        assert "--image-x" not in argv and "--image-y" not in argv
        assert call["env"].get("BSK_AUTO_START") == "0"
        assert call["env"].get("BSK_HOME") == str(home)
        assert "DSH_HOME" not in call["env"]
        assert call["env"].get("BSK_HOME") != "must-not-leak"
        assert "must-not-leak" not in json.dumps(call["env"], ensure_ascii=False)
        if os.name == "nt":
            assert int(call["creationflags"]) != 0
        assert TOKEN_MARK not in " ".join(argv)

    open_call = next(c for c in fake.calls if c["argv"][0] == "open")
    assert open_call["argv"][1].startswith("https://www.xiaohongshu.com/search_result?")
    assert open_call["argv"][2:4] == ["--browser", "b-1"]
    assert open_call["argv"][4:6] == ["--scope", "scope-1"]
    assert open_call["argv"][6:] == ["--no-focus", "--json"]

    click_call = next(c for c in fake.calls if c["argv"][0] == "click")
    assert click_call["argv"][1] == "@e315"
    assert "--context" in click_call["argv"] and "--observation" in click_call["argv"]
    assert "--selector" not in click_call["argv"]
    for call in fake.calls:
        argv = call["argv"]
        if argv[0] == "read":
            assert "--observation" not in argv
            assert "--context" in argv and "--scope" in argv
        if argv[0] in ("navigate", "click"):
            assert "--context" in argv and "--observation" in argv

    read_ref = [c for c in fake.calls if c["argv"][0] == "read" and "--ref" in c["argv"]]
    assert read_ref and all(c["argv"][2] == "@e315" or c["argv"][2] == "@e316" for c in read_ref)
    fields_call = next(
        c
        for c in fake.calls
        if c["argv"][0] == "read"
        and "--selector" in c["argv"]
        and c["argv"][c["argv"].index("--selector") + 1] == "body"
    )
    fields = json.loads(fields_call["argv"][fields_call["argv"].index("--fields-json") + 1])
    assert fields == [
        {"key": "title", "selector": "#detail-title", "read": "text"},
        {"key": "desc", "selector": "#detail-desc", "read": "text"},
        {"key": "date", "selector": ".note-content .date", "read": "text"},
    ]
    comments_call = next(
        c
        for c in fake.calls
        if c["argv"][0] == "read"
        and "--selector" in c["argv"]
        and c["argv"][c["argv"].index("--selector") + 1] == ".comments-container .comment-item"
    )
    assert comments_call["argv"][comments_call["argv"].index("--max-nodes") + 1] == "10"

    records = driver.to_records(
        fetched["note"], fetched["comments"], comment_limit=10
    )
    assert records[0]["fetch"]["object_type"] == "post"
    assert records[0]["fetch"]["stable_source_id"] == NOTE_A
    assert records[0]["fetch"]["canonical_url"] == "https://www.xiaohongshu.com/explore/%s" % NOTE_A
    assert records[0]["fetch"]["author_handle"] == AUTHOR_A
    assert all("?" not in record["fetch"]["canonical_url"] for record in records)
    assert records[1]["fetch"]["object_type"] == "comment"
    assert records[1]["fetch"]["parent_stable_source_id"] == NOTE_A
    assert records[1]["fetch"]["stable_source_id"] == "%s:%s" % (NOTE_A, "%024x" % 1)
    assert TOKEN_MARK not in json.dumps(records, ensure_ascii=False)
    assert driver.usage.seen(NOTE_A) is True
    assert driver.stats()["loads_used"] == 2


def test_bsk_build_child_env_keeps_isolation_and_ignores_host_systemroot_path(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("SYSTEMROOT", "")
    monkeypatch.setenv("WINDIR", "synthetic-root")
    monkeypatch.setenv("PATH", "host-untrusted-bin;another-host-path")
    monkeypatch.setenv("DSH_HOME", "must-not-leak")
    monkeypatch.setenv("DEEPSALE_BSK_HOME", "must-not-leak")
    monkeypatch.setenv("BSK_HOME", "must-not-leak")
    context, home = _workspace(tmp_path)
    config = bsk.BskConfig.from_workspace(context)
    env = bsk.build_child_env(context, config)

    assert env["BSK_HOME"] == str(home)
    assert env["BSK_AUTO_START"] == "0"
    assert "SYSTEMROOT" not in env
    assert env["WINDIR"] == "synthetic-root"
    assert env["PATH"] == os.path.join("synthetic-root", "System32")
    assert env["HOME"] == str(context.base_dir / "tmp" / "bsk-profile")
    assert env["USERPROFILE"] == str(context.base_dir / "tmp" / "bsk-profile")
    assert env["TEMP"] == str(context.base_dir / "tmp" / "bsk-tmp")
    assert "host-untrusted-bin" not in env["PATH"]
    assert "DSH_HOME" not in env
    assert "DEEPSALE_BSK_HOME" not in env
    assert env["BSK_HOME"] != "must-not-leak"
    assert "must-not-leak" not in json.dumps(env, ensure_ascii=False)


class _Completed:
    def __init__(self, returncode: int, stdout: str, stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_bsk_cli_exit_detail_reason_is_whitelisted_and_redacted(tmp_path) -> None:
    cases = (
        (
            {
                "message": (
                    "ensure daemon is running: automatic daemon startup is "
                    "disabled (BSK_AUTO_START=0); synthetic-private-path "
                    "synthetic-marker SECRET_TOKEN"
                )
            },
            "daemon_not_running",
        ),
        (
            {"message": "no browser available for SECRET_BROWSER https://example.invalid"},
            "browser_offline",
        ),
        (
            {"message": "browser not connected: synthetic-private-profile"},
            "browser_offline",
        ),
        (
            {"message": "error: unexpected argument '--flag SECRET_TOKEN' found"},
            "cli_argument_error",
        ),
        ({"message": "unrecognized SECRET_VALUE"}, "cli_argument_error"),
        ({"message": "unknown failure synthetic-private-path SECRET_TOKEN"}, None),
        ({"hint": "SECRET_HINT"}, None),
    )
    for index, (payload, expected) in enumerate(cases):
        context, home = _workspace(tmp_path / ("case%d" % index))
        config = bsk.BskConfig.from_workspace(context)
        stdout = json.dumps(payload)
        runner = bsk.BskCliRunner(
            context,
            config,
            exec_fn=lambda *args, **_kwargs: _Completed(2, stdout),
            clock=lambda: 0.0,
            sleep_fn=lambda seconds: None,
        )
        with pytest.raises(bsk.BskCliError) as caught:
            runner.status()
        error = caught.value
        assert error.reason == "bsk_cli_exit"
        assert error.cli_command == "status" and error.exit_code == 2
        assert error.detail == expected
        diagnostic = source_runs._bsk_cli_diagnostic(error)
        if expected:
            assert diagnostic == " [command=status exit=2 detail=%s]" % expected
        else:
            assert diagnostic == " [command=status exit=2]"
        assert "SECRET" not in diagnostic
        assert "synthetic-private" not in diagnostic
        assert "https://" not in diagnostic

        if expected == "daemon_not_running":
            text = "environment_error: bsk_cli_exit" + diagnostic
            assert "SECRET_TOKEN" not in text
            assert "synthetic-private" not in text

    bad = bsk.BskCliError(
        "bsk_cli_exit",
        cli_command="status",
        exit_code=2,
        detail="raw SECRET_TOKEN snippet",
    )
    assert bad.detail is None
    assert source_runs._bsk_cli_diagnostic(bad) == " [command=status exit=2]"


def test_bsk_status_real_cli_exit_two_detail_does_not_leak_stderr(tmp_path) -> None:
    context, home = _workspace(tmp_path)
    config = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        config,
        exec_fn=lambda *args, **_kwargs: _Completed(
            2, "", "SECRET_STDERR_TOKEN --api-key=LEAK"
        ),
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    with pytest.raises(bsk.BskCliError) as caught:
        runner.status()
    error = caught.value
    assert error.detail is None
    diagnostic = source_runs._bsk_cli_diagnostic(error)
    assert diagnostic == " [command=status exit=2]"
    assert "SECRET_STDERR_TOKEN" not in diagnostic and "LEAK" not in diagnostic


def test_bsk_existing_scope_sync_navigate_and_no_repeated_open(tmp_path) -> None:
    context, _ = _workspace(tmp_path)
    fake = FakeBsk()
    first = _driver(context, fake)
    notes = first.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    assert fake.commands().count("open") == 1
    first.close_session()
    rewind_bsk_batch_clock(context)
    before = len(fake.calls)
    second = _driver(context, fake)
    notes = second.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    commands = [c["argv"][0] for c in fake.calls[before:]]
    second_commands = [
        c["argv"] for c in fake.calls[before:]
    ]
    assert "open" not in commands
    assert commands[0] == "status"
    assert commands[1] == "sync"
    assert "navigate" in commands
    first_sync = next(argv for argv in second_commands if argv[0] == "sync")
    assert first_sync == ["sync", "--scope", "scope-1", "--json"]
    navigate = next(argv for argv in second_commands if argv[0] == "navigate")
    assert navigate[1].startswith("https://www.xiaohongshu.com/search_result?")
    assert "--context" in navigate and "--observation" in navigate
    syncs = [argv for argv in second_commands if argv[0] == "sync"]
    assert len(syncs) >= 2
    assert second.loads_used == 2


def test_bsk_single_search_single_detail_no_pagination_and_bounded_links(tmp_path) -> None:
    context, _ = _workspace(
        tmp_path, extra=["DEEPSALE_BSK_MAX_LINK_READS=3"], max_total_loads=20
    )
    fake = FakeBsk()
    driver = _driver(context, fake, max_searches=1, max_details=1)
    with pytest.raises(bsk.BskBlocked) as caught:
        driver.search_notes("设计", page=2)
    assert caught.value.reason == "pagination_forbidden"
    assert fake.calls == []
    driver.search_notes("设计")
    count = len(fake.calls)
    with pytest.raises(bsk.BskBlocked) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "search_limit_reached"
    assert len(fake.calls) == count
    driver.fetch_note(NOTE_A)
    after_first = len(fake.calls)
    with pytest.raises(bsk.BskBlocked) as caught:
        driver.fetch_note(NOTE_B)
    assert caught.value.reason == "detail_limit_reached"
    assert len(fake.calls) == after_first

    context2, _ = _workspace(
        tmp_path / "links",
        extra=["DEEPSALE_BSK_MAX_LINK_READS=3"],
        max_total_loads=20,
    )
    fake2 = FakeBsk(
        search_links=[
            ("@e316", "用户"),
            ("@e318", "恶意外链"),
            ("@e319", "短ID"),
            ("@e315", "设计需求"),
        ]
    )
    driver2 = _driver(context2, fake2)
    notes = driver2.search_notes("设计")
    read_refs = [
        c for c in fake2.calls if c["argv"][0] == "read" and "--ref" in c["argv"]
    ]
    assert len(read_refs) == 3
    assert notes == []
    assert not any(c["argv"][0] == "click" for c in fake2.calls)


def test_bsk_bad_links_never_clicked_and_valid_link_selected(tmp_path) -> None:
    context, _ = _workspace(
        tmp_path, extra=["DEEPSALE_BSK_MAX_LINK_READS=10"], max_total_loads=20
    )
    fake = FakeBsk(
        search_links=[
            ("@e318", "恶意外链"),
            ("@e319", "短ID"),
            ("@e316", "用户主页"),
            ("@e315", "设计需求"),
        ]
    )
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [n["note_id"] for n in notes] == [NOTE_A]
    assert not any(c["argv"][0] == "click" for c in fake.calls)
    fetched = driver.fetch_note(NOTE_A)
    click = next(c for c in fake.calls if c["argv"][0] == "click")
    assert click["argv"][1] == "@e315"
    assert fetched["note"]["note_id"] == NOTE_A


def test_bsk_batch_interval_load_cap_read_skip_and_state_survive_restart(tmp_path) -> None:
    context, original_home = _workspace(tmp_path, max_total_loads=2)
    fake = FakeBsk()
    driver = _driver(context, fake)
    driver.search_notes("设计")
    fetch_calls = len(fake.calls)
    skipped = driver.fetch_note(NOTE_A)
    assert skipped["note"]["note_id"] == NOTE_A
    assert driver.usage.loads() == 2
    assert len(fake.calls) > fetch_calls

    # New driver simulates a process restart: cap is exhausted, no CLI is called.
    fake_calls = len(fake.calls)
    restarted = _driver(context, fake)
    with pytest.raises(bsk.BskBlocked) as caught:
        restarted.search_notes("设计")
    assert caught.value.reason == "load_limit_reached"
    assert len(fake.calls) == fake_calls
    view = bsk.bsk_status(context)
    assert view["available"] is False and view["status"] == "load_cap_reached"

    # Raising the configured cap does not reset the persisted load counter;
    # batch cooldown still gates the next batch until 40 minutes pass.
    context.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(original_home, max_total_loads=4)) + "\n",
        encoding="utf-8",
    )
    immediately = _driver(context, fake)
    with pytest.raises(bsk.BskBlocked) as caught:
        immediately.search_notes("设计")
    assert caught.value.reason == "batch_cooldown"
    rewind_bsk_batch_clock(context)
    fresh = _driver(context, fake)
    before = len(fake.calls)
    notes = fresh.search_notes("设计")
    assert [n["note_id"] for n in notes] == [NOTE_A]
    assert len(fake.calls) > before
    assert fresh.usage.loads() == 3
    # Already-read note is skipped with no detail load or CLI call.
    before_skip = len(fake.calls)
    loads_before = fresh.usage.loads()
    skipped_again = fresh.fetch_note(NOTE_A)
    assert skipped_again["skipped"] == "already_read"
    assert len(fake.calls) == before_skip
    assert fresh.usage.loads() == loads_before


def test_bsk_usage_state_abnormal_fails_closed(tmp_path) -> None:
    context, _ = _workspace(tmp_path)
    (context.base_dir / "run" / "bsk_usage.json").write_text("{broken", encoding="utf-8")
    view = bsk.bsk_status(context)
    assert view["available"] is False and view["status"] == "state_abnormal"
    fake = FakeBsk()
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskBlocked) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "usage_state_abnormal"
    assert fake.calls == []


def test_bsk_zero_output_search_stops_without_detail_or_retry(tmp_path) -> None:
    context, _ = _workspace(tmp_path)
    fake = FakeBsk(search_links=[])
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert notes == []
    commands = fake.commands()
    assert commands[:3] == ["status", "sync", "open"]
    assert commands.count("open") == 1
    assert "click" not in commands and "read" not in commands
    assert commands.count("sync") == 1 + driver.config.max_settle_steps
    assert driver.usage.loads() == 1


@pytest.mark.parametrize(
    "marker,expected",
    [
        ("登录后查看", "login_required"),
        ("请完成滑块验证", "captcha_required"),
        ("请求过于频繁，请稍后再试", "rate_limited"),
        ("当前页面无法访问，风控拦截", "restricted_page"),
        ("takeover conflict", "takeover_abnormal"),
        ("user_aborted", "user_aborted"),
    ],
)
def test_bsk_human_signals_stop_first_and_wall_immediately(tmp_path, marker, expected) -> None:
    context, _ = _workspace(tmp_path)
    fake = FakeBsk(human_on={"open": marker})
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == expected
    assert RiskGuard(context).walled() is True
    outcome = driver.env_guard.record_human_required(expected)
    assert outcome["tripped"] is True
    assert RiskGuard(context).walled() is True
    view = bsk.bsk_status(context)
    assert view["available"] is False and view["status"] == "risk_wall"
    before = len(fake.calls)
    with pytest.raises(bsk.BskBlocked) as blocked:
        _driver(context, fake).search_notes("设计")
    assert blocked.value.reason == "risk_wall"
    assert len(fake.calls) == before


def test_bsk_environment_errors_trip_on_second_and_resume_resets_streak(tmp_path) -> None:
    context, _ = _workspace(tmp_path)
    guard = EnvironmentGuard(context, cooldown_s=0)
    first = guard.record_environment_error("bsk_timeout")
    assert first["tripped"] is False
    assert RiskGuard(context).walled() is False
    second = guard.record_environment_error("bsk_timeout")
    assert second["tripped"] is True
    assert RiskGuard(context).walled() is True
    resumed = RiskGuard(context).manual_resume(actor="human")
    assert resumed["changed"] is True
    guard.reset()
    assert RiskGuard(context).walled() is False
    assert guard.status()["streak"] == 0
    after = guard.record_environment_error("bsk_timeout")
    assert after["tripped"] is False

    # A normal environment error sets a cooldown; no CLI call happens during it.
    context_cool, _ = _workspace(tmp_path / "cooldown")
    fake_cool = FakeBsk(fail_env_on={"open": "boom"})
    cool_driver = _driver(context_cool, fake_cool)
    with pytest.raises(bsk.BskCliError):
        cool_driver.search_notes("设计")
    cool_driver.env_guard.record_environment_error("bsk_cli_exit")
    status_cool = bsk.bsk_status(context_cool)
    assert status_cool["status"] == "cooldown" and status_cool["available"] is False
    before_cool = len(fake_cool.calls)
    with pytest.raises(bsk.BskBlocked) as blocked_cool:
        _driver(context_cool, fake_cool).search_notes("设计")
    assert blocked_cool.value.reason == "cooldown_active"
    assert len(fake_cool.calls) == before_cool

    fake = FakeBsk(fail_env_on={"open": "boom"})
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskCliError):
        driver.search_notes("设计")
    assert driver.usage.loads() == 1
    assert all(c["argv"][0] in {"status", "sync", "open"} for c in fake.calls)


def test_bsk_page_url_mismatch_click_mismatch_and_ambiguous_author(tmp_path) -> None:
    context, _ = _workspace(tmp_path)
    fake = FakeBsk(page_url_override="https://www.xiaohongshu.com/explore/%s" % NOTE_B)
    driver = _driver(context, fake)
    driver.search_notes("设计")
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.fetch_note(NOTE_A)
    assert caught.value.reason == "page_identity_changed"
    assert RiskGuard(context).walled() is True
    assert driver.usage.seen(NOTE_A) is False
    assert driver.usage.loads() == 2

    context2, _ = _workspace(tmp_path / "click", max_total_loads=20)
    fake2 = FakeBsk(click_used_ref_override="@e999")
    driver2 = _driver(context2, fake2)
    driver2.search_notes("设计")
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver2.fetch_note(NOTE_A)
    assert caught.value.reason == "click_ref_mismatch"
    assert RiskGuard(context2).walled() is True
    assert not any(
        c["argv"][0] == "read" and "--selector" in c["argv"] for c in fake2.calls
    )

    context3, _ = _workspace(tmp_path / "author", max_total_loads=20)
    fake3 = FakeBsk(detail_author_ids=[AUTHOR_A, AUTHOR_B])
    driver3 = _driver(context3, fake3)
    driver3.search_notes("设计")
    fetched = driver3.fetch_note(NOTE_A)
    assert fetched["note"]["author_id"] == ""
    assert fetched["note"]["author_display"] == ""
    records = driver3.to_records(fetched["note"], fetched["comments"])
    assert records[0]["fetch"]["author_handle"] not in {AUTHOR_A, AUTHOR_B}
    assert records[0]["fetch"]["author_handle"].startswith("author_")


def test_bsk_verify_live_deleted_expired_changed_and_unconfirmed(tmp_path) -> None:
    context, _ = _workspace(tmp_path, max_total_loads=20)
    fake = FakeBsk(session_exists=False)
    driver = _driver(context, fake)
    expected = {
        "text": "设计需求\n想找靠谱团队做方案，预算充足，欢迎推荐。",
        "extended": {
            "title": "设计需求",
            "body": "想找靠谱团队做方案，预算充足，欢迎推荐。",
        },
    }
    live = driver.verify_note(NOTE_A, expected)
    assert live["ok"] is True and live["status"] == "live"
    assert driver.usage.loads() == 1
    assert "click" not in fake.commands()

    changed = driver.verify_note(
        NOTE_A, {**expected, "text": "设计需求\n已经完全不同的内容"}
    )
    assert changed["ok"] is False and changed["status"] == "changed"
    assert changed["reason"] == "content_changed"

    missing = driver.verify_note(NOTE_A, {"text": "", "extended": {}})
    assert missing["ok"] is False and missing["status"] == "unconfirmed"
    assert missing["reason"] == "expected_missing"
    bad = driver.verify_note("bad id", expected)
    assert bad["ok"] is False and bad["reason"] == "invalid_note_id"

    context2, _ = _workspace(tmp_path / "deleted", max_total_loads=20)
    deleted_fake = FakeBsk(session_exists=False, body="笔记不存在")
    deleted = _driver(context2, deleted_fake).verify_note(NOTE_A, expected)
    assert deleted["ok"] is False and deleted["status"] == "deleted"

    context3, _ = _workspace(tmp_path / "expired", max_total_loads=20)
    expired_fake = FakeBsk(session_exists=False, body="内容已过期")
    expired = _driver(context3, expired_fake).verify_note(NOTE_A, expected)
    assert expired["ok"] is False and expired["status"] == "expired"

    context4, _ = _workspace(tmp_path / "cap", max_total_loads=0)
    capped = _driver(context4, FakeBsk(session_exists=False)).verify_note(NOTE_A, expected)
    assert capped["ok"] is False and capped["reason"] == "load_limit_reached"

    context5, _ = _workspace(tmp_path / "human", max_total_loads=20)
    human = _driver(
        context5, FakeBsk(session_exists=False, human_on={"open": "登录后查看"})
    ).verify_note(NOTE_A, expected)
    assert human["ok"] is False and human["status"] == "unconfirmed"
    assert human["reason"].startswith("human_required:")
    assert RiskGuard(context5).walled() is True


def test_bsk_allowlist_rejects_forbidden_cli_usage(tmp_path) -> None:
    context, _ = _workspace(tmp_path)
    cfg = bsk.BskConfig.from_workspace(context)
    calls = []
    fake = FakeBsk()
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=lambda *args: calls.append(args) or fake(*args),
        clock=lambda: 0.0,
        sleep_fn=lambda s: None,
    )
    for argv in (
        ["daemon", "start"],
        ["evaluate", "1+1"],
        ["close", "--scope", "scope-1"],
        ["click", "@e1", "--selector", "#x", "--context", "c", "--observation", "o", "--scope", "scope-1", "--json"],
        ["navigate", "https://evil.example/x", "--scope", "scope-1", "--context", "c", "--observation", "o", "--json"],
        ["read", "--selector", ".evil", "--fields-json", "[]", "--scope", "scope-1", "--context", "c", "--json"],
        ["read", "--selector", "body", "--scope", "scope-1", "--context", "c", "--observation", "o", "--json"],
    ):
        with pytest.raises(bsk.BskCliError):
            runner.invoke(argv)
    with pytest.raises(bsk.BskCliError):
        runner.read(context_id="c", ref="@e1; rm")
    with pytest.raises(bsk.BskCliError):
        runner.click("e315", "c", "o")
    assert calls == []

    # A URL-like keyword never becomes a navigation target: host stays official.
    fake2 = FakeBsk()
    driver = _driver(context, fake2)
    notes = driver.search_notes("https://evil.example/x")
    assert [n["note_id"] for n in notes] == [NOTE_A]
    open_call = next(c for c in fake2.calls if c["argv"][0] == "open")
    assert open_call["argv"][1].startswith(
        "https://www.xiaohongshu.com/search_result?keyword="
    )
    assert "evil.example" not in open_call["argv"][1].split("?")[0]


def test_bsk_login_url_and_detail_login_text_stop_immediately(tmp_path) -> None:
    assert bsk._url_human_signal("https://www.xiaohongshu.com/login?next=x") == "login_required"
    assert bsk._url_human_signal("https://www.xiaohongshu.com/explore/%s" % NOTE_A) is None
    assert bsk._url_human_signal("https://evil.example/login") is None
    context, _ = _workspace(tmp_path)
    fake = FakeBsk(body="请先登录后查看完整内容")
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.search_notes("设计")
        driver.fetch_note(NOTE_A)
    assert caught.value.reason == "login_required"
    assert RiskGuard(context).walled() is True


def test_adapter_normalizes_comment_prefix_for_cross_source_dedupe() -> None:
    from deepsale.adapters.xiaohongshu import build_comment_records
    from p2b_harness import COMMENT_A

    records = build_comment_records(
        "bsk-readonly",
        NOTE_A,
        [
            {
                "comment_id": "comment-" + COMMENT_A,
                "content": "同求推荐",
                "author_id": AUTHOR_B,
            }
        ],
        note_author_id=AUTHOR_A,
    )
    assert records[0]["fetch"]["object_type"] == "comment"
    assert records[0]["fetch"]["parent_stable_source_id"] == NOTE_A
    assert records[0]["fetch"]["stable_source_id"] == "%s:%s" % (NOTE_A, COMMENT_A)


def test_bsk_empty_scope_top_level_not_found_then_open_without_browser(tmp_path) -> None:
    context, _ = _workspace(tmp_path)
    fake = FakeBsk(
        sync_missing_json={
            "code": "not_found",
            "message": 'no active session in scope "scope-1"',
        }
    )
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [item["note_id"] for item in notes] == [NOTE_A]
    sync_argv = next(c["argv"] for c in fake.calls if c["argv"][0] == "sync")
    assert sync_argv == ["sync", "--scope", "scope-1", "--json"]
    assert "--browser" not in sync_argv
    assert fake.commands().count("open") == 1
    open_argv = next(c["argv"] for c in fake.calls if c["argv"][0] == "open")
    assert "--browser" in open_argv and "--no-focus" in open_argv
    assert driver.loads_used == 1


def test_bsk_search_initial_nav_only_uses_bounded_read_only_settle(tmp_path) -> None:
    context, _ = _workspace(
        tmp_path, extra=["DEEPSALE_BSK_MAX_SETTLE_STEPS=2"], max_total_loads=10
    )
    fake = FakeBsk(
        open_search_links=[("@e1", "首页"), ("@e2", "登录"), ("@e3", "注册")],
        search_links=[("@e315", "设计需求"), ("@e316", "用户主页")],
    )
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [item["note_id"] for item in notes] == [NOTE_A]
    assert fake.commands().count("open") == 1
    assert fake.commands().count("navigate") == 0
    assert fake.commands().count("click") == 0
    read_refs = [
        c["argv"][c["argv"].index("--ref") + 1]
        for c in fake.calls
        if c["argv"][0] == "read" and "--ref" in c["argv"]
    ]
    assert "@e1" not in read_refs and "@e2" not in read_refs and "@e3" not in read_refs
    assert "@e315" in read_refs
    assert driver.loads_used == 1
    assert fake.commands().count("sync") == 2  # empty-scope probe + one same-page settle

    context2, _ = _workspace(
        tmp_path / "still-nav",
        extra=["DEEPSALE_BSK_MAX_SETTLE_STEPS=2"],
        max_total_loads=10,
    )
    fake2 = FakeBsk(
        open_search_links=[("@e1", "首页"), ("@e2", "登录"), ("@e3", "注册")],
        search_links=[("@e1", "首页"), ("@e2", "登录"), ("@e3", "注册")],
    )
    driver2 = _driver(context2, fake2)
    assert driver2.search_notes("设计") == []
    assert fake2.commands().count("sync") == 1 + driver2.config.max_settle_steps
    assert fake2.commands().count("open") == 1
    assert "click" not in fake2.commands() and "read" not in fake2.commands()
    assert driver2.loads_used == 1


def test_bsk_detail_click_unrendered_bounded_wait_and_bound_failure(tmp_path) -> None:
    context, _ = _workspace(
        tmp_path, extra=["DEEPSALE_BSK_MAX_SETTLE_STEPS=2"], max_total_loads=10
    )
    fake = FakeBsk(detail_sync_pending=1, detail_read_pending=1)
    driver = _driver(context, fake)
    driver.search_notes("设计")
    fetched = driver.fetch_note(NOTE_A)
    assert fetched["note"]["title"] == "设计需求"
    assert driver.loads_used == 2
    assert fake.commands().count("open") == 1  # search open only; detail clicked
    assert fake.commands().count("navigate") == 0
    assert fake.commands().count("click") == 1
    body_reads = [
        c
        for c in fake.calls
        if c["argv"][0] == "read"
        and "--selector" in c["argv"]
        and c["argv"][c["argv"].index("--selector") + 1] == "body"
    ]
    assert len(body_reads) == 2

    context2, _ = _workspace(
        tmp_path / "never",
        extra=[
            "DEEPSALE_BSK_MAX_SETTLE_STEPS=2",
            "DEEPSALE_BSK_SETTLE_DELAY_S=0",
        ],
        max_total_loads=10,
    )
    fake2 = FakeBsk(detail_sync_pending=10, detail_read_pending=10)
    driver2 = _driver(context2, fake2)
    driver2.search_notes("设计")
    with pytest.raises(bsk.BskEnvironmentError) as caught:
        driver2.fetch_note(NOTE_A)
    assert caught.value.reason in ("page_url_mismatch", "detail_unparseable")
    assert driver2.loads_used == 2
    assert fake2.commands().count("click") == 1
    assert fake2.commands().count("navigate") == 0
    body_reads2 = [
        c
        for c in fake2.calls
        if c["argv"][0] == "read"
        and "--selector" in c["argv"]
        and c["argv"][c["argv"].index("--selector") + 1] == "body"
    ]
    assert len(body_reads2) == 1 + driver2.config.max_settle_steps
    assert driver2.usage.seen(NOTE_A) is False


def test_bsk_detail_wait_stops_immediately_on_human_or_identity_change(tmp_path) -> None:
    context, _ = _workspace(
        tmp_path, extra=["DEEPSALE_BSK_MAX_SETTLE_STEPS=3"], max_total_loads=10
    )
    fake = FakeBsk(detail_sync_human_marker="请先登录")
    driver = _driver(context, fake)
    driver.search_notes("设计")
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.fetch_note(NOTE_A)
    assert caught.value.reason == "login_required"
    assert RiskGuard(context).walled() is True
    assert driver.loads_used == 2
    body_reads = [
        c
        for c in fake.calls
        if c["argv"][0] == "read"
        and "--selector" in c["argv"]
        and c["argv"][c["argv"].index("--selector") + 1] == "body"
    ]
    assert body_reads == []
    sync_count = fake.commands().count("sync")
    with pytest.raises(bsk.BskBlocked) as blocked_second:
        _driver(context, fake).fetch_note(NOTE_A)
    assert blocked_second.value.reason == "risk_wall"
    assert fake.commands().count("sync") == sync_count

    context2, _ = _workspace(
        tmp_path / "identity", max_total_loads=10
    )
    fake2 = FakeBsk(
        detail_sync_pending=1,
        detail_sync_url_override="https://www.xiaohongshu.com/explore/%s" % NOTE_B
    )
    driver2 = _driver(context2, fake2)
    driver2.search_notes("设计")
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver2.fetch_note(NOTE_A)
    assert caught.value.reason == "page_identity_changed"
    assert RiskGuard(context2).walled() is True
    assert driver2.loads_used == 2
    assert not any(
        c["argv"][0] == "read" and "--selector" in c["argv"]
        for c in fake2.calls
    )


def test_bsk_ordinary_footer_body_not_false_positive_and_error_page_rejected(tmp_path) -> None:
    context, _ = _workspace(tmp_path)
    ordinary = "如何解决登录、注册、验证码、风控和限流问题？"
    fake = FakeBsk(
        title="运营笔记：常见问题",
        body=ordinary,
        open_search_links=[("@e1", "首页"), ("@e2", "登录"), ("@e3", "隐私")],
        search_links=[("@e315", "设计需求"), ("@e316", "用户主页")],
    )
    driver = _driver(context, fake)
    driver.search_notes("设计")
    assert RiskGuard(context).walled() is False
    fetched = driver.fetch_note(NOTE_A)
    assert fetched["note"]["body"] == ordinary
    assert RiskGuard(context).walled() is False
    verify = driver.verify_note(
        NOTE_A,
        {
            "text": "运营笔记：常见问题\n" + ordinary,
            "extended": {"title": "运营笔记：常见问题", "body": ordinary},
        },
    )
    assert verify["ok"] is True

    context2, _ = _workspace(tmp_path / "errorpage")
    error_fake = FakeBsk(body="页面不存在")
    error_driver = _driver(context2, error_fake)
    error_driver.search_notes("设计")
    with pytest.raises(bsk.BskEnvironmentError) as caught:
        error_driver.fetch_note(NOTE_A)
    assert caught.value.reason == "error_page"
    assert error_driver.usage.seen(NOTE_A) is False
    blocked = error_driver.verify_note(
        NOTE_A,
        {"text": "设计需求\n页面不存在", "extended": {"title": "设计需求"}},
    )
    assert blocked["ok"] is False


def test_bsk_unowned_session_refused_and_identity_changes_stop(tmp_path) -> None:
    context, _ = _workspace(tmp_path)
    unowned_fake = FakeBsk(session_exists=True)
    unowned = _driver(context, unowned_fake)
    with pytest.raises(bsk.BskHumanRequired) as caught:
        unowned.search_notes("设计")
    assert caught.value.reason == "unowned_session"
    assert RiskGuard(context).walled() is True
    assert unowned_fake.commands() == ["status", "sync"]
    assert unowned.loads_used == 0

    context2, _ = _workspace(tmp_path / "owned")
    fake = FakeBsk()
    first = _driver(context2, fake)
    first.search_notes("设计")
    first.close_session()
    fake.session_id = "sess-other"
    rewind_bsk_batch_clock(context2)
    before = len(fake.calls)
    with pytest.raises(bsk.BskHumanRequired) as caught:
        _driver(context2, fake).search_notes("设计")
    assert caught.value.reason == "session_identity_changed"
    after_commands = [c["argv"][0] for c in fake.calls[before:]]
    assert after_commands == ["status", "sync"]

    context3, _ = _workspace(tmp_path / "cross")
    other = WorkspaceContext.open(
        tmp_path / "cross" / "other", mode="self-hosted", client="default", create=True
    )
    shared_home = make_bsk_home(tmp_path / "cross", name="shared-home")
    secret_lines = "\n".join(
        bsk_secrets_lines(shared_home, scope="shared-scope")
    ) + "\n"
    context3.secrets_path.write_text(secret_lines, encoding="utf-8")
    other.secrets_path.write_text(secret_lines, encoding="utf-8")
    shared_fake = FakeBsk(scope="shared-scope")
    owner = _driver(context3, shared_fake)
    owner.search_notes("设计")
    owner.close_session()
    before = len(shared_fake.calls)
    with pytest.raises(bsk.BskConfigError) as caught:
        _driver(other, shared_fake)
    assert caught.value.reason == "bsk_home_owned_by_other"
    assert shared_fake.calls[before:] == []
    assert bsk.BskUsage(other).loads() == 0


def test_bsk_browser_lease_blocks_concurrent_browser_and_releases(tmp_path) -> None:
    import threading

    root = tmp_path / "lease"
    shared_home = make_bsk_home(root, name="shared-home")
    workspace_a = WorkspaceContext.open(
        root / "a", mode="self-hosted", client="default", create=True
    )
    workspace_a.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(shared_home, scope="scope-a")) + "\n",
        encoding="utf-8",
    )
    started = threading.Event()
    finished = threading.Event()
    fake_a = FakeBsk(delay_on={"open": 0.25}, scope="scope-a")
    fake_b = FakeBsk(scope="scope-a")
    results = {}

    def hold_browser():
        driver = _driver(workspace_a, fake_a)
        started.set()
        try:
            results["a"] = driver.search_notes("设计")
        finally:
            driver.close_session()
        finished.set()

    worker = threading.Thread(target=hold_browser)
    worker.start()
    assert started.wait(2)
    # Wait until thread A has entered the delayed open call.
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not any(
        call["argv"][0] == "open" for call in fake_a.calls
    ):
        time.sleep(0.01)
    assert any(call["argv"][0] == "open" for call in fake_a.calls)
    blocked = _driver(workspace_a, fake_b)
    with pytest.raises(bsk.BskBlocked) as caught:
        blocked.search_notes("设计")
    assert caught.value.reason == "browser_busy"
    assert fake_b.calls == []
    assert blocked.usage.loads() == 1
    finished.wait(5)
    worker.join(timeout=5)
    assert results["a"] and results["a"][0]["note_id"] == NOTE_A
    rewind_bsk_batch_clock(workspace_a)
    retry = _driver(workspace_a, fake_b)
    notes = retry.search_notes("设计")
    assert [item["note_id"] for item in notes] == [NOTE_A]
    retry.close_session()


def test_bsk_limits_and_batch_clock_survive_failure_and_restart(tmp_path) -> None:
    context, _ = _workspace(tmp_path, max_total_loads=2)
    failing = FakeBsk(fail_env_on={"open": "boom"})
    driver = _driver(context, failing)
    with pytest.raises(bsk.BskCliError):
        driver.search_notes("设计")
    assert driver.usage.loads() == 1
    saved = json.loads((context.base_dir / "run" / "bsk_usage.json").read_text(encoding="utf-8"))
    assert saved["loads"] == 1 and saved["last_batch_at"]
    before_calls = len(failing.calls)
    restarted = _driver(context, failing)
    with pytest.raises(bsk.BskBlocked) as caught:
        restarted.search_notes("设计")
    assert caught.value.reason == "batch_cooldown"
    assert len(failing.calls) == before_calls
    rewind_bsk_batch_clock(context)
    healthy = FakeBsk()
    second = _driver(context, healthy)
    assert [n["note_id"] for n in second.search_notes("设计")] == [NOTE_A]
    assert second.usage.loads() == 2
    second.close_session()


class _StatusCliErrorBsk(FakeBsk):
    def __init__(self, payload, *, returncode: int = 2, **kwargs) -> None:
        super().__init__(**kwargs)
        self.status_payload = dict(payload)
        self.status_returncode = int(returncode)

    def __call__(self, argv, env, timeout, creationflags, cwd):
        if argv[1] == "status":
            self.calls.append(
                {
                    "argv": list(argv[1:]),
                    "env": dict(env),
                    "timeout": timeout,
                    "creationflags": creationflags,
                    "cwd": str(cwd),
                }
            )
            return _Completed(
                self.status_returncode,
                json.dumps(self.status_payload, ensure_ascii=False),
                "",
            )
        return super().__call__(argv, env, timeout, creationflags, cwd)


def test_bsk_preflight_failure_does_not_write_batch_clock_or_lock_cooldown(
    tmp_path,
) -> None:
    daemon_context, _ = _workspace(tmp_path / "daemon")
    daemon_fake = _StatusCliErrorBsk(
        {
            "code": "error",
            "message": (
                "ensure daemon is running: automatic daemon startup "
                "is disabled (BSK_AUTO_START=0)"
            ),
        }
    )
    daemon_driver = _driver(daemon_context, daemon_fake)
    with pytest.raises(bsk.BskCliError) as caught:
        daemon_driver.search_notes("设计")
    assert caught.value.detail == "daemon_not_running"
    assert daemon_fake.commands() == ["status"]
    assert daemon_driver.usage.loads() == 0
    usage_path = daemon_context.base_dir / "run" / "bsk_usage.json"
    if usage_path.exists():
        assert (
            json.loads(usage_path.read_text(encoding="utf-8")).get("last_batch_at")
            is None
        )
    view = bsk.bsk_status(daemon_context)
    assert view["available"] is True and view["status"] == "ready"
    fresh = _driver(daemon_context, FakeBsk())
    assert [note["note_id"] for note in fresh.search_notes("设计")] == [NOTE_A]
    assert fresh.usage.loads() == 1

    browser_context, _ = _workspace(tmp_path / "browser")
    browser_fake = FakeBsk(browsers=[])
    browser_driver = _driver(browser_context, browser_fake)
    with pytest.raises(bsk.BskEnvironmentError) as caught_browser:
        browser_driver.search_notes("设计")
    assert caught_browser.value.reason == "configured_browser_not_connected"
    assert browser_fake.commands() == ["status"]
    saved = json.loads(
        (browser_context.base_dir / "run" / "bsk_usage.json").read_text(
            encoding="utf-8"
        )
    )
    assert saved["loads"] == 0 and saved.get("last_batch_at") is None
    assert saved.get("login_status") == "browser_unavailable"
    view_browser = bsk.bsk_status(browser_context)
    assert view_browser["available"] is True and view_browser["status"] == "ready"
    fresh_browser = _driver(browser_context, FakeBsk())
    assert [
        note["note_id"] for note in fresh_browser.search_notes("设计")
    ] == [NOTE_A]
    assert fresh_browser.usage.loads() == 1


def test_bsk_navigate_failure_keeps_batch_clock_and_gates_zero_cli(tmp_path) -> None:
    context, _ = _workspace(tmp_path, max_total_loads=10)
    first = _driver(context, FakeBsk())
    assert [note["note_id"] for note in first.search_notes("设计")] == [NOTE_A]
    first.close_session()
    rewind_bsk_batch_clock(context)
    before_clock = json.loads(
        (context.base_dir / "run" / "bsk_usage.json").read_text(encoding="utf-8")
    )["last_batch_at"]
    navigating = FakeBsk(session_exists=True, fail_env_on={"navigate": "boom"})
    driver = _driver(context, navigating)
    with pytest.raises(bsk.BskCliError):
        driver.search_notes("设计")
    assert "navigate" in navigating.commands()
    saved = json.loads(
        (context.base_dir / "run" / "bsk_usage.json").read_text(encoding="utf-8")
    )
    assert saved["loads"] == 2
    assert saved["last_batch_at"] and saved["last_batch_at"] != before_clock
    blocked_fake = FakeBsk()
    with pytest.raises(bsk.BskBlocked) as blocked:
        _driver(context, blocked_fake).search_notes("设计")
    assert blocked.value.reason == "batch_cooldown"
    assert blocked_fake.calls == []


def test_bsk_existing_batch_gates_fail_with_zero_cli_calls(tmp_path) -> None:
    context, _ = _workspace(tmp_path / "load", max_total_loads=1)
    first = _driver(context, FakeBsk())
    assert [note["note_id"] for note in first.search_notes("设计")] == [NOTE_A]
    rewind_bsk_batch_clock(context)
    capped_fake = FakeBsk()
    with pytest.raises(bsk.BskBlocked) as capped:
        _driver(context, capped_fake).search_notes("设计")
    assert capped.value.reason == "load_limit_reached"
    assert capped_fake.calls == []

    cooldown_context, _ = _workspace(tmp_path / "cooldown", max_total_loads=5)
    second = _driver(cooldown_context, FakeBsk())
    assert [note["note_id"] for note in second.search_notes("设计")] == [NOTE_A]
    cooldown_fake = FakeBsk()
    with pytest.raises(bsk.BskBlocked) as cooldown:
        _driver(cooldown_context, cooldown_fake).search_notes("设计")
    assert cooldown.value.reason == "batch_cooldown"
    assert cooldown_fake.calls == []

    abnormal_context, _ = _workspace(tmp_path / "abnormal", max_total_loads=5)
    (abnormal_context.base_dir / "run" / "bsk_usage.json").write_text(
        "{broken", encoding="utf-8"
    )
    abnormal_fake = FakeBsk()
    with pytest.raises(bsk.BskBlocked) as abnormal:
        _driver(abnormal_context, abnormal_fake).search_notes("设计")
    assert abnormal.value.reason == "usage_state_abnormal"
    assert abnormal_fake.calls == []


REAL_NO_ACTIVE_SESSION_PAYLOAD = {
    "code": "not_found",
    "message": (
        "no active session in scope 'scope-1'; run 'bsk open <url>' first "
        "(or pass --session <id>)"
    ),
    "hint": "run bsk open <url>",
    "exit_code": 1,
    "data": {"reason": "no_active_session"},
}


class _StructuredSyncErrorBsk(FakeBsk):
    def __init__(self, payload, *, returncode: int = 1, **kwargs) -> None:
        super().__init__(**kwargs)
        self.structured_payload = dict(payload)
        self.structured_returncode = int(returncode)

    def __call__(self, argv, env, timeout, creationflags, cwd):
        if argv[1] == "sync" and not self.session_opened:
            self.calls.append(
                {
                    "argv": list(argv[1:]),
                    "env": dict(env),
                    "timeout": timeout,
                    "creationflags": creationflags,
                    "cwd": str(cwd),
                }
            )
            return _Completed(
                self.structured_returncode,
                json.dumps(self.structured_payload, ensure_ascii=False),
                "",
            )
        return super().__call__(argv, env, timeout, creationflags, cwd)


def test_bsk_structured_no_active_session_sync_exit_marks_session_missing(
    tmp_path,
) -> None:
    context, _ = _workspace(tmp_path)
    config = bsk.BskConfig.from_workspace(context)
    payload = dict(REAL_NO_ACTIVE_SESSION_PAYLOAD)
    calls = []

    def exec_fn(argv, env, timeout, creationflags, cwd):
        calls.append(argv[1:])
        return _Completed(1, json.dumps(payload, ensure_ascii=False), "")

    runner = bsk.BskCliRunner(
        context,
        config,
        exec_fn=exec_fn,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    with pytest.raises(bsk.BskCliError) as caught:
        runner.invoke(["sync", "--scope", "scope-1", "--json"])
    error = caught.value
    assert error.reason == "bsk_cli_exit"
    assert error.session_missing is True
    assert error.session_idle_timeout is False
    assert error.idle_sid is None
    assert error.error_payload == payload
    assert error.cli_command == "sync"
    assert error.exit_code == 1
    assert calls == [["sync", "--scope", "scope-1", "--json"]]
    assert bsk._payload_missing_session(payload) is True
    assert (
        bsk._payload_missing_session(
            {
                "code": "not_found",
                "message": (
                    "no active session in scope 'scope-1'; "
                    "run 'bsk open <url>' first"
                ),
            }
        )
        is True
    )


def test_bsk_structured_no_active_session_probe_sync_none_with_stale_usage_and_opens(
    tmp_path,
) -> None:
    context, _ = _workspace(tmp_path, max_total_loads=10)
    first = _driver(context, FakeBsk())
    assert [n["note_id"] for n in first.search_notes("设计")] == [NOTE_A]
    stale = bsk.BskUsage(context).session_record()
    assert stale["session_id"] == "sess-1" and stale["tab_id"] == 1
    rewind_bsk_batch_clock(context)

    stale_fake = _StructuredSyncErrorBsk(REAL_NO_ACTIVE_SESSION_PAYLOAD)
    stale_fake.session_id = "sess-new"
    stale_fake.tab_id = 3
    driver = _driver(context, stale_fake)
    assert driver._probe_sync(allow_idle_timeout=True) is None
    assert bsk.BskUsage(context).session_record()["session_id"] == "sess-1"

    notes = driver.search_notes("设计")
    assert [n["note_id"] for n in notes] == [NOTE_A]
    commands = stale_fake.commands()
    assert commands[:4] == ["sync", "status", "sync", "open"]
    assert commands.count("sync") == 2
    assert commands.count("open") == 1
    assert driver.usage.loads() == 2
    new_record = driver.usage.session_record()
    assert new_record["session_id"] == "sess-new" and new_record["tab_id"] == 3
    assert RiskGuard(context).walled() is False


@pytest.mark.parametrize(
    ("payload", "expected_error", "expected_reason"),
    [
        (
            {
                "code": "not_found",
                "message": (
                    "session sess-1 in scope scope-1 has ended "
                    "(session_idle_timeout). run bsk open --scope scope-1 --json"
                ),
                "data": {
                    "reason": "session_idle_timeout",
                    "session_id": "sess-1",
                    "scope": "scope-1",
                },
            },
            bsk.BskCliError,
            None,
        ),
        (
            {
                "code": "not_found",
                "message": "no active session in scope 'scope-other'",
                "data": {"reason": "scope_mismatch"},
            },
            bsk.BskCliError,
            None,
        ),
        (
            {
                "code": "not_found",
                "message": "no active session (session_idle_timeout) in scope 'scope-1'",
                "data": {"reason": "no_active_session"},
            },
            bsk.BskCliError,
            None,
        ),
        (
            {
                "code": "not_found",
                "message": "no active session in scope 'scope-1'",
                "data": {"reason": "rate_limited"},
            },
            bsk.BskHumanRequired,
            "rate_limited",
        ),
        (
            {
                "code": "not_found",
                "message": "no active session in scope 'scope-1'",
                "data": {"reason": "captcha_required"},
            },
            bsk.BskHumanRequired,
            "captcha_required",
        ),
        (
            {
                "code": "not_found",
                "message": "target note not found",
                "data": {"reason": "note_not_found"},
            },
            bsk.BskCliError,
            None,
        ),
    ],
)
def test_bsk_structured_errors_never_masquerade_as_missing_session(
    tmp_path, payload, expected_error, expected_reason
) -> None:
    assert bsk._payload_missing_session(payload) is False
    context, _ = _workspace(tmp_path)
    config = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        config,
        exec_fn=lambda *args, **kwargs: _Completed(
            1, json.dumps(payload, ensure_ascii=False), ""
        ),
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    with pytest.raises(expected_error) as caught:
        runner.invoke(["sync", "--scope", "scope-1", "--json"])
    error = caught.value
    if expected_error is bsk.BskCliError:
        assert error.reason == "bsk_cli_exit"
        assert error.session_missing is False
        if payload["data"]["reason"] == "session_idle_timeout":
            assert error.session_idle_timeout is True
            assert error.idle_sid == "sess-1"
        else:
            assert error.session_idle_timeout is False
    else:
        assert error.reason == expected_reason


def _run_search_with_sync_payload(tmp_path, returncode, sync_payload):
    context, _ = _workspace(
        tmp_path,
        max_total_loads=10,
        extra=["DEEPSALE_BSK_MAX_SETTLE_STEPS=0"],
    )
    calls = []

    def exec_fn(argv, env, timeout, creationflags, cwd):
        command = argv[1] if len(argv) > 1 else ""
        calls.append(command)
        if command == "status":
            return _Completed(
                0,
                json.dumps(
                    {
                        "ws_port": 9222,
                        "browsers": [
                            {
                                "instance_id": "b-1",
                                "version_skew": False,
                                "unresponsive": False,
                            }
                        ],
                    }
                ),
            )
        if command == "sync":
            return _Completed(
                returncode,
                json.dumps(sync_payload, ensure_ascii=False),
                "",
            )
        if command == "open":
            return _Completed(
                0,
                json.dumps(
                    {
                        "session_id": "sess-opened",
                        "tab_id": 9,
                        "context_id": "ctx-1",
                        "observation_id": "obs-1",
                        "url": bsk.canonical_search_url("设计"),
                        "title": "搜索结果",
                        "vom": {"text": ""},
                    }
                ),
            )
        return _Completed(0, "{}")

    config = bsk.BskConfig.from_workspace(context)
    driver = bsk.BskDriver(
        context,
        config,
        exec_fn=exec_fn,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    error = None
    try:
        driver.search_notes("设计")
    except Exception as caught:
        error = caught
    finally:
        driver.close_session()
    return error, calls


def _sync_invoke_error(tmp_path, returncode, payload):
    context, _ = _workspace(tmp_path, max_total_loads=10)
    config = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        config,
        exec_fn=lambda *args, **kwargs: _Completed(
            returncode, json.dumps(payload, ensure_ascii=False), ""
        ),
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    with pytest.raises(bsk.BskCliError) as caught:
        runner.sync()
    return caught.value


def test_bsk_live_no_active_session_and_plain_text_missing_session_still_open(
    tmp_path,
) -> None:
    error, calls = _run_search_with_sync_payload(
        tmp_path / "live",
        1,
        REAL_NO_ACTIVE_SESSION_PAYLOAD,
    )
    assert error is None
    assert calls.count("open") == 1

    context, _ = _workspace(tmp_path / "plain", max_total_loads=10)
    fake = FakeBsk()
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    assert fake.commands()[:3] == ["status", "sync", "open"]
    assert driver.usage.loads() == 1


@pytest.mark.parametrize(
    ("returncode", "payload"),
    [
        (
            2,
            {
                "code": "not_found",
                "message": (
                    "ensure daemon is running: automatic daemon startup "
                    "is disabled; no active session"
                ),
                "exit_code": 2,
                "data": {"reason": "no_active_session"},
            },
        ),
        (
            2,
            {
                "code": "not_found",
                "message": "no active session in scope 'scope-1'",
                "exit_code": 2,
                "data": {"reason": "no_active_session"},
            },
        ),
        (
            1,
            {
                "code": "not_found",
                "message": "no active session in scope 'scope-1'",
                "exit_code": 2,
                "data": {"reason": "no_active_session"},
            },
        ),
        (
            1,
            {
                "code": "not_found",
                "message": (
                    "ensure daemon is running: automatic daemon startup "
                    "is disabled; no active session"
                ),
                "exit_code": 1,
                "data": {"reason": "no_active_session"},
            },
        ),
        (
            1,
            {
                "code": 500,
                "message": "internal error",
                "exit_code": 1,
                "data": {"reason": "no_active_session"},
            },
        ),
        (
            1,
            {
                "code": 403,
                "message": "denied",
                "exit_code": 1,
                "data": {"reason": "no_active_session"},
            },
        ),
        (
            1,
            {
                "code": "not_found",
                "ok": True,
                "message": "no active session",
                "exit_code": 1,
                "data": {"reason": "no_active_session"},
            },
        ),
        (
            1,
            {
                "code": "not_found",
                "message": "no active session in scope 'scope-1'",
                "error": "scope_mismatch",
                "exit_code": 1,
                "data": {"reason": "no_active_session"},
            },
        ),
        (
            1,
            {
                "code": "not_found",
                "message": "no active session in scope 'scope-1'",
                "exit_code": 1,
                "data": {
                    "reason": "no_active_session",
                    "detail": "session_idle_timeout",
                },
            },
        ),
        (
            1,
            {
                "code": "not_found",
                "message": "no active session in scope 'scope-1'",
                "exit_code": 1,
                "data": {
                    "reason": "no_active_session",
                    "nested": {"error": "session_identity_changed"},
                },
            },
        ),
        (
            1,
            {
                "code": "not_found",
                "message": "no active session (scope_mismatch)",
            },
        ),
        (
            1,
            {
                "code": "not_found",
                "message": "no active session (session_idle_timeout)",
            },
        ),
        (
            1,
            {"code": "internal_error", "message": "no active session"},
        ),
    ],
)
def test_bsk_round38_strict_sync_error_vectors_never_open(
    tmp_path, returncode, payload
) -> None:
    assert bsk._payload_missing_session(payload) is False
    invoked = _sync_invoke_error(tmp_path / "runner", returncode, payload)
    assert invoked.reason == "bsk_cli_exit"
    assert invoked.session_missing is False
    assert invoked.session_idle_timeout is False
    error, calls = _run_search_with_sync_payload(
        tmp_path / "driver", returncode, payload
    )
    assert isinstance(error, bsk.BskCliError)
    assert "open" not in calls


def test_bsk_round38_foreign_scope_message_and_bool_exit_code_rejected(
    tmp_path,
) -> None:
    foreign = {
        "code": "not_found",
        "message": (
            "no active session in scope 'FOREIGN-SCOPE'; "
            "run 'bsk open <url>' first"
        ),
        "exit_code": 1,
        "data": {"reason": "no_active_session"},
    }
    assert bsk._payload_scope_mismatch(foreign, "scope-1") is True
    assert bsk._payload_scope_mismatch(foreign, "FOREIGN-SCOPE") is False
    error, calls = _run_search_with_sync_payload(tmp_path / "foreign", 1, foreign)
    assert isinstance(error, bsk.BskCliError)
    assert error.session_missing is False
    assert "open" not in calls

    for exit_code in (True, False, "1", None, 2):
        payload = dict(REAL_NO_ACTIVE_SESSION_PAYLOAD)
        payload["exit_code"] = exit_code
        assert bsk._payload_missing_session(payload) is False
