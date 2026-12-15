"""Real bsk 0.6.0 Read-only CLI shape regressions.

The CLI returns ws_port only at the top level, uses integer tab ids, and
rejects --observation on read. Identity fields are normalized strictly at
every entry point and reads must validate scope/tab/page_url against the
current owned session.
"""

from __future__ import annotations

import json

import pytest

from deepsale.drivers import xhs_bsk as bsk
from deepsale.gates import RiskGuard
from deepsale.workspace import WorkspaceContext
from p2b_harness import (
    NOTE_A,
    NOTE_B,
    FakeBsk,
    bsk_secrets_lines,
    make_bsk_home,
    rewind_bsk_batch_clock,
)


def _workspace(root):
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root)
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home, browser="b-1", scope="scope-1")
        )
        + "\n",
        encoding="utf-8",
    )
    return context, home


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


def test_status_uses_top_level_ws_port_and_unique_browser_match(tmp_path) -> None:
    context, _ = _workspace(tmp_path / "ok")
    fake = FakeBsk(
        browsers=[
            {
                "instance_id": "b-1",
                "version_skew": False,
                "unresponsive": False,
            }
        ],
        ws_port=9333,
    )
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    driver.close_session()
    status = bsk.bsk_status(context)
    assert status["login_status"] == "session_active"
    assert fake.commands()[0] == "status"


@pytest.mark.parametrize(
    "fake_kwargs, reason",
    [
        ({"ws_port": None}, "browser_endpoint_unavailable"),
        ({"ws_port": True}, "browser_endpoint_unavailable"),
        ({"ws_port": "9222"}, "browser_endpoint_unavailable"),
        ({"ws_port": 0}, "browser_endpoint_unavailable"),
        ({"ws_port": 65536}, "browser_endpoint_unavailable"),
        (
            {
                "browsers": [
                    {"instance_id": "b-1", "version_skew": False, "unresponsive": False},
                    {"instance_id": "b-1", "version_skew": False, "unresponsive": False},
                ]
            },
            "browser_identity_ambiguous",
        ),
        (
            {
                "browsers": [
                    {"instance_id": "b-1", "version_skew": True, "unresponsive": False}
                ]
            },
            "browser_version_skew",
        ),
        (
            {
                "browsers": [
                    {"instance_id": "b-1", "version_skew": False, "unresponsive": True}
                ]
            },
            "browser_unresponsive",
        ),
        (
            {
                "browsers": [
                    {"instance_id": "b-1", "version_skew": 0, "unresponsive": False}
                ]
            },
            "browser_state_invalid",
        ),
        (
            {"browsers": [{"instance_id": "b-1"}]},
            "browser_state_invalid",
        ),
        (
            {"browsers": [{"instance_id": "other", "version_skew": False, "unresponsive": False}]},
            "configured_browser_not_connected",
        ),
        (
            {
                "browsers": [
                    {
                        "instance_id": "b-1",
                        "version_skew": False,
                        "unresponsive": False,
                        "ws_port": 9222,
                    }
                ],
                "ws_port": None,
            },
            "browser_endpoint_unavailable",
        ),
    ],
)
def test_status_rejects_invalid_port_duplicate_or_unusable_browser(
    tmp_path, fake_kwargs, reason
) -> None:
    context, _ = _workspace(tmp_path / ("case-%s" % abs(hash(reason))))
    fake = FakeBsk(**fake_kwargs)
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskEnvironmentError) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == reason
    assert fake.commands() == ["status"]
    assert RiskGuard(context).walled() is False
    view = bsk.bsk_status(context)
    assert view["login_status"] == "browser_unavailable"


@pytest.mark.parametrize(
    "field, value",
    [
        ("session_id", True),
        ("session_id", 123),
        ("session_id", ""),
        ("tab_id", True),
        ("tab_id", "1"),
        ("tab_id", 0),
        ("tab_id", -1),
        ("tab_id", 1.0),
        ("context_id", True),
        ("context_id", 123),
        ("context_id", ""),
        ("observation_id", False),
        ("observation_id", ""),
    ],
)
def test_open_identity_rejects_bool_and_wrong_types(tmp_path, field, value) -> None:
    context, _ = _workspace(tmp_path / ("open-%s-%r" % (field, value)))
    fake = FakeBsk()
    state = {"done": False}

    def exec_fn(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if argv[1] == "open" and not state["done"]:
            payload[field] = value
            state["done"] = True
        return fake._ok(payload)

    driver = _driver(context, exec_fn)
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.search_notes("设计")
    assert caught.value.reason in (
        "session_identity_invalid",
        "session_identity_missing",
    )
    assert RiskGuard(context).walled() is True
    assert "read" not in fake.commands()


@pytest.mark.parametrize(
    "field, value, reason",
    [
        ("tab_id", True, "session_identity_invalid"),
        ("tab_id", "1", "session_identity_invalid"),
        ("tab_id", 2, "session_identity_changed"),
        ("session_id", True, "session_identity_invalid"),
        ("session_id", "sess-other", "session_identity_changed"),
        ("context_id", False, "session_identity_invalid"),
    ],
)
def test_existing_sync_identity_rejects_invalid_types_and_changes(
    tmp_path, field, value, reason
) -> None:
    context, _ = _workspace(tmp_path / ("sync-%s-%r" % (field, value)))
    fake = FakeBsk()
    with _driver(context, fake) as driver:
        driver.search_notes("设计")
    rewind_bsk_batch_clock(context)
    state = {"done": False}

    def exec_fn(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if argv[1] == "sync" and not state["done"]:
            payload[field] = value
            state["done"] = True
        return fake._ok(payload)

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with _driver(context, exec_fn) as driver:
            driver.search_notes("设计")
    assert caught.value.reason == reason
    assert RiskGuard(context).walled() is True


@pytest.mark.parametrize(
    "session_override",
    [
        {"tab_id": "1"},
        {"tab_id": True},
        {"tab_id": 0},
        {"session_id": True},
        {"session_id": ""},
    ],
)
def test_persisted_session_usage_rejects_wrong_types_preserving_file(
    tmp_path, session_override
) -> None:
    context, _ = _workspace(tmp_path / ("usage-%s" % abs(hash(str(session_override)))))
    with _driver(context, FakeBsk()) as driver:
        driver.search_notes("设计")
    path = context.base_dir / "run" / "bsk_usage.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["session"].update(session_override)
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(bsk.BskBlocked) as caught:
        bsk.BskUsage(context).snapshot()
    assert caught.value.reason == "usage_state_abnormal"
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "override, reason",
    [
        ({"tab_id": None}, "session_identity_missing"),
        ({"tab_id": True}, "session_identity_invalid"),
        ({"tab_id": "1"}, "session_identity_invalid"),
        ({"tab_id": 2}, "session_identity_changed"),
        ({"session_id": "sess-other"}, "session_identity_changed"),
        ({"session_id": False}, "session_identity_invalid"),
    ],
)
def test_click_identity_requires_positive_int_tab_and_walls_before_detail(
    tmp_path, override, reason
) -> None:
    context, _ = _workspace(tmp_path / ("click-%s" % abs(hash(str(override)))))
    fake = FakeBsk()
    state = {"done": False}

    def exec_fn(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if argv[1] == "click" and not state["done"]:
            for key, value in override.items():
                if value is None:
                    payload.pop(key, None)
                else:
                    payload[key] = value
            state["done"] = True
        return fake._ok(payload)

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with _driver(context, exec_fn) as driver:
            driver.search_notes("设计")
            driver.fetch_note(NOTE_A)
    assert caught.value.reason == reason
    assert RiskGuard(context).walled() is True
    commands = fake.commands()
    assert commands[-1] == "click"
    assert "read" not in commands[commands.index("click") + 1 :]


@pytest.mark.parametrize(
    "override, reason",
    [
        ({"tab_id": 2}, "session_identity_changed"),
        ({"tab_id": True}, "session_identity_invalid"),
        ({"session_id": "sess-other"}, "session_identity_changed"),
    ],
)
def test_sync_after_click_keeps_session_and_tab_stable(tmp_path, override, reason) -> None:
    context, _ = _workspace(tmp_path / ("postclick-%s" % abs(hash(str(override)))))
    fake = FakeBsk()
    state = {"clicked": False, "done": False}

    def exec_fn(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if argv[1] == "click":
            state["clicked"] = True
        elif argv[1] == "sync" and state["clicked"] and not state["done"]:
            payload.update(override)
            state["done"] = True
        return fake._ok(payload)

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with _driver(context, exec_fn) as driver:
            driver.search_notes("设计")
            driver.fetch_note(NOTE_A)
    assert caught.value.reason == reason
    assert RiskGuard(context).walled() is True
    assert not any(
        "--selector" in call["argv"]
        for call in fake.calls
        if call["argv"][0] == "read"
    )


def test_positive_click_changes_context_read_uses_latest_without_observation(
    tmp_path,
) -> None:
    context, _ = _workspace(tmp_path / "flow")
    fake = FakeBsk()
    with _driver(context, fake) as driver:
        notes = driver.search_notes("设计")
        assert [note["note_id"] for note in notes] == [NOTE_A]
        fetched = driver.fetch_note(NOTE_A, include_comments=True)
        assert fetched["note"]["body"].startswith("想找靠谱团队")
        assert len(fetched["comments"]) == 1
        driver.close_session()
    click_index = next(
        index for index, call in enumerate(fake.calls) if call["argv"][0] == "click"
    )
    click_argv = fake.calls[click_index]["argv"]
    assert click_argv[2:] == [
        "--context",
        "ctx-1",
        "--observation",
        "obs-1",
        "--scope",
        "scope-1",
        "--json",
    ]
    assert "navigate" not in fake.commands()
    before_reads = [
        call["argv"]
        for call in fake.calls[:click_index]
        if call["argv"][0] == "read"
    ]
    after_reads = [
        call["argv"]
        for call in fake.calls[click_index + 1 :]
        if call["argv"][0] == "read"
    ]
    assert before_reads and after_reads
    for argv in before_reads:
        assert "--observation" not in argv
        assert argv[argv.index("--context") + 1] == "ctx-1"
        assert argv[argv.index("--scope") + 1] == "scope-1"
    for argv in after_reads:
        assert "--observation" not in argv
        assert argv[argv.index("--context") + 1] == "ctx-2"
        assert argv[argv.index("--scope") + 1] == "scope-1"
    sync_calls = [call for call in fake.calls if call["argv"][0] == "sync"]
    assert len(sync_calls) >= 2
    assert fake.tab_id == 1 and fake.session_id == "sess-1"
    assert fake.context_id == "ctx-2"


@pytest.mark.parametrize(
    "override, exception, reason",
    [
        ({"tab_id": None}, bsk.BskHumanRequired, "session_identity_missing"),
        ({"tab_id": True}, bsk.BskHumanRequired, "session_identity_invalid"),
        ({"tab_id": "1"}, bsk.BskHumanRequired, "session_identity_invalid"),
        ({"tab_id": 2}, bsk.BskHumanRequired, "session_identity_changed"),
        ({"scope": "other-scope"}, bsk.BskHumanRequired, "scope_mismatch"),
        ({"scope": "scope-1"}, bsk.BskHumanRequired, "scope_mismatch"),
        ({"scope": None}, bsk.BskHumanRequired, "scope_mismatch"),
        ({"page_url": None}, bsk.BskHumanRequired, "page_identity_changed"),
        (
            {"page_url": "https://www.xiaohongshu.com/login"},
            bsk.BskHumanRequired,
            "login_required",
        ),
        (
            {"page_url": "https://www.xiaohongshu.com/explore/%s" % NOTE_A},
            bsk.BskHumanRequired,
            "page_identity_changed",
        ),
        ({"frame_url": 123}, bsk.BskHumanRequired, "page_identity_changed"),
        (
            {"frame_url": "https://evil.example/x"},
            bsk.BskEnvironmentError,
            "unexpected_host",
        ),
        ({"items": "bad"}, bsk.BskCliError, "bsk_output_invalid"),
        ({"truncated": "no"}, bsk.BskCliError, "bsk_output_invalid"),
        ({"session_id": "sess-other"}, bsk.BskHumanRequired, "session_identity_changed"),
        ({"session_id": True}, bsk.BskHumanRequired, "session_identity_invalid"),
    ],
)
def test_read_identity_scope_page_and_frame_url_strict_validation(
    tmp_path, override, exception, reason
) -> None:
    context, _ = _workspace(tmp_path / ("read-%s-%r" % (reason, sorted(override))))
    fake = FakeBsk()
    state = {"done": False}

    def exec_fn(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if argv[1] == "read" and not state["done"]:
            for key, value in override.items():
                if value is None:
                    payload.pop(key, None)
                else:
                    payload[key] = value
            state["done"] = True
        return fake._ok(payload)

    with pytest.raises(exception) as caught:
        with _driver(context, exec_fn) as driver:
            driver.search_notes("设计")
    assert caught.value.reason == reason
    if exception is bsk.BskHumanRequired:
        assert RiskGuard(context).walled() is True


@pytest.mark.parametrize(
    "selector, override, reason",
    [
        (
            ".author-container a",
            {"page_url": "https://www.xiaohongshu.com/login"},
            "login_required",
        ),
        (
            ".author-container a",
            {"page_url": None},
            "page_identity_changed",
        ),
        (
            ".comments-container .comment-item",
            {"page_url": "https://www.xiaohongshu.com/explore/%s" % NOTE_B},
            "page_identity_changed",
        ),
        (
            ".comments-container .comment-item",
            {"scope": "other-scope"},
            "scope_mismatch",
        ),
    ],
)
def test_detail_author_and_comment_reads_validate_identity_and_page(
    tmp_path, selector, override, reason
) -> None:
    context, _ = _workspace(tmp_path / ("detail-read-%s" % abs(hash(str(override)))))
    fake = FakeBsk()
    state = {"done": False}

    def exec_fn(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if (
            argv[1] == "read"
            and "--selector" in argv
            and argv[argv.index("--selector") + 1] == selector
            and not state["done"]
        ):
            for key, value in override.items():
                if value is None:
                    payload.pop(key, None)
                else:
                    payload[key] = value
            state["done"] = True
        return fake._ok(payload)

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with _driver(context, exec_fn) as driver:
            driver.search_notes("设计")
            driver.fetch_note(NOTE_A, include_comments=True)
    assert caught.value.reason == reason
    assert RiskGuard(context).walled() is True


def test_read_contract_full_current_dom_shape_and_no_session_id(tmp_path) -> None:
    context, _ = _workspace(tmp_path / "shape")
    fake = FakeBsk()
    reads = []
    clicks = []

    def exec_fn(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if argv[1] == "read":
            reads.append((argv, payload))
        elif argv[1] == "click":
            clicks.append((argv, payload))
        return result

    with _driver(context, exec_fn) as driver:
        assert [n["note_id"] for n in driver.search_notes("设计")] == [NOTE_A]
        fetched = driver.fetch_note(NOTE_A, include_comments=True)
        assert fetched["note"]["title"] == "设计需求"
        driver.close_session()
    assert reads and clicks
    required = {
        "tab_id",
        "page_url",
        "frame_url",
        "frame_id",
        "title",
        "captured_at",
        "items",
        "truncated",
        "scope",
    }
    for argv, payload in reads:
        assert required <= set(payload), payload.keys()
        assert payload["scope"] == "current_dom"
        assert payload["frame_url"] == payload["page_url"]
        assert "session_id" not in payload
        assert argv[argv.index("--scope") + 1] == "scope-1"
    for argv, payload in clicks:
        assert "--context" in argv and "--observation" in argv
        assert set(payload) == {"tab_id", "used_ref", "x", "y"}


def test_read_command_scope_confirmation_stays_on_configured_session_scope(
    tmp_path,
) -> None:
    context, _ = _workspace(tmp_path / "command-scope")
    cfg = bsk.BskConfig.from_workspace(context)
    calls = []
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=lambda *args: calls.append(args),
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    fields = json.dumps(
        [{"key": "href", "read": "attribute", "attribute": "href"}]
    )
    with pytest.raises(bsk.BskCliError):
        runner.invoke(
            [
                "read",
                "--ref",
                "@e1",
                "--fields-json",
                fields,
                "--scope",
                "other-scope",
                "--context",
                "ctx-1",
                "--json",
            ]
        )
    assert calls == []
    # A read carrying the configured custom scope builds argv without
    # --observation and reaches the transport (fake returns None -> no JSON).
    with pytest.raises(bsk.BskCliError):
        runner.invoke(
            [
                "read",
                "--ref",
                "@e1",
                "--fields-json",
                fields,
                "--scope",
                "scope-1",
                "--context",
                "ctx-1",
                "--json",
            ]
        )
    assert len(calls) == 1
    sent = calls[0][0][1:]
    assert sent[0] == "read" and "--observation" not in sent
    assert sent[sent.index("--scope") + 1] == "scope-1"
