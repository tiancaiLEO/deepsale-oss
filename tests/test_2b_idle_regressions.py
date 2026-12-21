"""2B regressions: dedicated-scope natural session idle expiry at new-batch preflight."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepsale.drivers import xhs_bsk as bsk
from deepsale.gates import RiskGuard
from deepsale.workspace import WorkspaceContext
from p2b_harness import (
    NOTE_A,
    FakeBsk,
    FakeCompleted,
    bsk_secrets_lines,
    make_bsk_home,
    rewind_bsk_batch_clock,
)


def _workspace(tmp_path: Path, *, extra=None, **cfg):
    root = tmp_path / "inst"
    context = WorkspaceContext.open(
        root, mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(tmp_path)
    context.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(home, extra=extra, **cfg)) + "\n",
        encoding="utf-8",
    )
    return context


def _driver(context, fake, **kwargs):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner, **kwargs)


def _idle_payload(
    *,
    code="not_found",
    reason="session_idle_timeout",
    session_id="sess-1",
    scope="scope-1",
    message=None,
    include_ok=True,
    ok=False,
    has_data=True,
    include_reason=True,
    include_session=True,
    data_scope=None,
    data_override=None,
    top_scope=None,
):
    if message is None:
        message = (
            "session %s in scope %s has ended (session_idle_timeout). "
            "run bsk open --browser b-1 --scope %s --json"
        ) % (session_id, scope, scope)
    payload = {"code": code, "message": message}
    if include_ok:
        payload["ok"] = ok
    if top_scope is not None:
        payload["scope"] = top_scope
    if has_data:
        if data_override is not None:
            data = data_override
        else:
            data = {}
            if include_reason:
                data["reason"] = reason
            if include_session:
                data["session_id"] = session_id
            if data_scope is not None:
                data["scope"] = data_scope
        payload["data"] = data
    return payload


class IdleErrorFakeBsk(FakeBsk):
    def __init__(
        self,
        *,
        idle_payload=None,
        idle_sync_calls=(),
        idle_returncode=1,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.idle_payload = idle_payload
        self.idle_sync_calls = set(idle_sync_calls)
        self.idle_returncode = int(idle_returncode)
        self._sync_calls = 0

    def __call__(self, argv, env, timeout, creationflags, cwd):
        if argv[1] == "sync":
            self._sync_calls += 1
            if self._sync_calls in self.idle_sync_calls:
                self.calls.append(
                    {
                        "argv": list(argv[1:]),
                        "env": dict(env),
                        "timeout": timeout,
                        "creationflags": creationflags,
                        "cwd": str(cwd),
                    }
                )
                return FakeCompleted(
                    self.idle_returncode,
                    json.dumps(self.idle_payload, ensure_ascii=False),
                    "",
                )
        return super().__call__(argv, env, timeout, creationflags, cwd)


def _prepare_second_batch(context, **driver_kwargs):
    first_fake = FakeBsk()
    first = _driver(context, first_fake, **driver_kwargs)
    assert [note["note_id"] for note in first.search_notes("设计")] == [NOTE_A]
    assert first.loads_used == 1
    rewind_bsk_batch_clock(context, minutes=120)
    return first


def test_idle_timeout_new_batch_preflight_opens_owned_search_with_normal_budget(
    tmp_path,
):
    context = _workspace(tmp_path, max_total_loads=10)
    _prepare_second_batch(context)
    fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(),
        idle_sync_calls={1},
        search_links=[("@e315", "设计需求")],
    )
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    commands = fake.commands()
    assert commands[:3] == ["status", "sync", "open"]
    assert commands.count("open") == 1
    assert commands.count("sync") == 1
    assert "navigate" not in commands and "click" not in commands
    assert driver.loads_used == 2
    session = driver.usage.session_record()
    assert session["session_id"] == "sess-1" and session["tab_id"] == 1


@pytest.mark.parametrize(
    "reason",
    [
        "user_cancelled",
        "takeover",
        "permission_denied",
        "session_abnormal",
        "risk_limited",
        "login_required",
        "unknown_reason",
        "SESSION_IDLE_TIMEOUT",
        "session_idle_timeout_extra",
    ],
)
def test_idle_timeout_never_generalizes_non_whitelisted_reasons(tmp_path, reason):
    context = _workspace(tmp_path)
    _prepare_second_batch(context)
    fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(reason=reason),
        idle_sync_calls={1},
    )
    driver = _driver(context, fake)
    with pytest.raises((bsk.BskCliError, bsk.BskHumanRequired)):
        driver.search_notes("设计")
    assert fake.commands() == ["status", "sync"]
    assert driver.usage.loads() == 1
    human_wall_reasons = {
        "user_cancelled",
        "takeover",
        "risk_limited",
        "login_required",
    }
    assert RiskGuard(context).walled() is (reason in human_wall_reasons)


@pytest.mark.parametrize(
    "payload",
    [
        _idle_payload(code="internal_error"),
        _idle_payload(ok=True),
        _idle_payload(has_data=False),
        _idle_payload(include_reason=False),
        _idle_payload(include_session=False),
        _idle_payload(data_override={"reason": "session_idle_timeout", "session_id": 123}),
        _idle_payload(data_override={"reason": ["session_idle_timeout"], "session_id": "sess-1"}),
        _idle_payload(data_override={"reason": "session_idle_timeout", "session_id": "sess-other"}),
        _idle_payload(data_override="not-an-object"),
        _idle_payload(data_scope="scope-other"),
        _idle_payload(top_scope="scope-other"),
        _idle_payload(
            message="session sess-1 in scope scope-other has ended (session_idle_timeout)"
        ),
        _idle_payload(
            message="session sess-other in scope scope-1 has ended (session_idle_timeout)"
        ),
        _idle_payload(message="session sess-1 in scope scope-1 has ended"),
        _idle_payload(
            message="no active session in scope scope-1",
            data_override={
                "reason": "session_abnormal",
                "session_id": "sess-1",
            },
        ),
    ],
)
def test_idle_timeout_rejects_malformed_or_mismatched_structures(tmp_path, payload):
    context = _workspace(tmp_path)
    _prepare_second_batch(context)
    fake = IdleErrorFakeBsk(idle_payload=payload, idle_sync_calls={1})
    driver = _driver(context, fake)
    with pytest.raises((bsk.BskCliError, bsk.BskHumanRequired)):
        driver.search_notes("设计")
    assert fake.commands() == ["status", "sync"]
    assert driver.usage.loads() == 1


def test_idle_timeout_requires_matching_stored_owned_scope_and_session(tmp_path):
    context = _workspace(tmp_path)
    _prepare_second_batch(context)
    scope_changed = context.secrets_path.read_text(encoding="utf-8").replace(
        "DEEPSALE_BSK_SCOPE=scope-1", "DEEPSALE_BSK_SCOPE=scope-2"
    )
    context.secrets_path.write_text(scope_changed, encoding="utf-8")
    fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(scope="scope-2"),
        idle_sync_calls={1},
    )
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskCliError):
        driver.search_notes("设计")
    assert fake.commands() == ["status", "sync"]
    assert driver.usage.loads() == 1

    fresh_context = _workspace(tmp_path / "fresh")
    fresh_fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(),
        idle_sync_calls={1},
    )
    fresh_driver = _driver(fresh_context, fresh_fake)
    with pytest.raises(bsk.BskCliError):
        fresh_driver.search_notes("设计")
    assert fresh_fake.commands() == ["status", "sync"]
    assert fresh_driver.usage.loads() == 0


def test_idle_timeout_requires_nonzero_cli_failure_shape(tmp_path):
    context = _workspace(tmp_path)
    _prepare_second_batch(context)
    fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(),
        idle_sync_calls={1},
        idle_returncode=0,
    )
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskCliError):
        driver.search_notes("设计")
    assert fake.commands() == ["status", "sync"]
    assert driver.usage.loads() == 1


def test_idle_timeout_preserves_batch_cooldown_load_cap_and_env_cooldown(tmp_path):
    context = _workspace(tmp_path / "cooldown")
    first_fake = FakeBsk()
    first = _driver(context, first_fake)
    assert [note["note_id"] for note in first.search_notes("设计")] == [NOTE_A]
    idle_fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(),
        idle_sync_calls={1},
    )
    second = _driver(context, idle_fake)
    with pytest.raises(bsk.BskBlocked) as blocked:
        second.search_notes("设计")
    assert blocked.value.reason == "batch_cooldown"
    assert idle_fake.calls == []
    assert second.usage.loads() == 1
    rewind_bsk_batch_clock(context, minutes=120)
    assert [note["note_id"] for note in second.search_notes("设计")] == [NOTE_A]
    assert second.loads_used == 2

    limited = _workspace(tmp_path / "limit", max_total_loads=1)
    limited_first = _driver(limited, FakeBsk())
    assert [note["note_id"] for note in limited_first.search_notes("设计")] == [NOTE_A]
    rewind_bsk_batch_clock(limited, minutes=120)
    limited_fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(),
        idle_sync_calls={1},
    )
    limited_second = _driver(limited, limited_fake)
    with pytest.raises(bsk.BskBlocked) as capped:
        limited_second.search_notes("设计")
    assert capped.value.reason == "load_limit_reached"
    assert limited_fake.calls == []
    assert limited_second.usage.loads() == 1

    env_context = _workspace(tmp_path / "env")
    env_first = _driver(env_context, FakeBsk())
    assert [note["note_id"] for note in env_first.search_notes("设计")] == [NOTE_A]
    rewind_bsk_batch_clock(env_context, minutes=120)
    env_fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(),
        idle_sync_calls={1},
    )
    env_second = _driver(env_context, env_fake)
    env_second.env_guard.record_environment_error("bsk_cli_exit")
    before = env_second.env_guard.status()
    with pytest.raises(bsk.BskBlocked) as env_blocked:
        env_second.search_notes("设计")
    assert env_blocked.value.reason == "cooldown_active"
    assert env_fake.calls == []
    assert env_second.usage.loads() == 1
    after = env_second.env_guard.status()
    assert after["cooldown_remaining_s"] > 0 or before["cooldown_remaining_s"] > 0
    assert after["streak"] == before["streak"]
    assert RiskGuard(env_context).walled() is False


def test_mid_run_sync_idle_timeout_does_not_retry_or_reload(tmp_path):
    context = _workspace(tmp_path / "settle")
    fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(),
        idle_sync_calls={2},
        search_links=[],
    )
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskCliError):
        driver.search_notes("设计")
    assert fake.commands() == ["status", "sync", "open", "sync"]
    assert driver.loads_used == 1

    reload_context = _workspace(tmp_path / "reload")
    reload_fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(),
        idle_sync_calls={2},
        search_links=[("@e315", "设计需求")],
    )
    reload_driver = _driver(reload_context, reload_fake)
    assert [n["note_id"] for n in reload_driver.search_notes("设计")] == [NOTE_A]
    assert reload_fake.commands().count("open") == 1
    reload_fake.idle_sync_calls = {2}
    with pytest.raises(bsk.BskCliError):
        reload_driver._reload_search_page("设计")
    assert reload_fake.commands().count("open") == 1
    assert reload_driver.loads_used == 1

    detail_context = _workspace(tmp_path / "detail")
    _prepare_second_batch(detail_context)
    detail_fake = IdleErrorFakeBsk(
        idle_payload=_idle_payload(),
        idle_sync_calls={1},
    )
    detail_driver = _driver(detail_context, detail_fake)
    with pytest.raises(bsk.BskCliError):
        detail_driver._open_url(
            bsk.canonical_note_url(NOTE_A),
            kind="detail",
            expected_note_id=NOTE_A,
        )
    assert detail_fake.commands() == ["status", "sync"]
    assert detail_driver.usage.loads() == 1


@pytest.mark.parametrize(
    ("field", "value", "expected_reason"),
    [
        ("session_id", "sess-other", "session_identity_changed"),
        ("session_id", None, "session_identity_missing"),
        ("session_id", True, "session_identity_invalid"),
        ("session_id", "", "session_identity_invalid"),
        ("tab_id", 2, "session_identity_changed"),
        ("tab_id", None, "session_identity_missing"),
        ("tab_id", True, "session_identity_invalid"),
        ("tab_id", "1", "session_identity_invalid"),
        ("tab_id", 0, "session_identity_invalid"),
        ("scope", "scope-other", "scope_mismatch"),
        ("scope", None, "scope_mismatch"),
        ("scope", 1, "scope_mismatch"),
        ("data.session_id", "sess-other", "session_identity_changed"),
        ("data.session_id", None, "session_identity_missing"),
        ("data.session_id", 123, "session_identity_invalid"),
        ("data.tab_id", 2, "session_identity_changed"),
        ("data.tab_id", True, "session_identity_invalid"),
        ("data.tab_id", "1", "session_identity_invalid"),
        ("data.tab_id", None, "session_identity_missing"),
        ("data.scope", "scope-other", "scope_mismatch"),
        ("data.scope", None, "scope_mismatch"),
        ("data.scope", 1, "scope_mismatch"),
        ("logged_in", False, "login_required"),
        ("data.logged_in", False, "login_required"),
        ("title", "登录", "login_required"),
        ("error", "login_required", "login_required"),
        ("data.error", "risk_limited", "restricted_page"),
        ("risk_limited", True, "restricted_page"),
    ],
)
def test_idle_preflight_explicit_login_risk_and_identity_conflicts_wall_before_open(
    tmp_path, field, value, expected_reason
):
    context = _workspace(tmp_path)
    _prepare_second_batch(context)
    payload = _idle_payload()
    target = payload
    parts = field.split(".")
    for part in parts[:-1]:
        target = target[part]
    target[parts[-1]] = value
    fake = IdleErrorFakeBsk(idle_payload=payload, idle_sync_calls={1})
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == expected_reason
    assert fake.commands() == ["status", "sync"]
    assert driver.usage.loads() == 1
    assert RiskGuard(context).walled() is True
    record = driver.usage.session_record()
    assert record["session_id"] == "sess-1" and record["tab_id"] == 1


def test_idle_preflight_accepts_matching_explicit_identity_fields_and_opens(tmp_path):
    context = _workspace(tmp_path, max_total_loads=10)
    _prepare_second_batch(context)
    payload = _idle_payload(data_scope="scope-1")
    payload.update(
        session_id="sess-1",
        tab_id=1,
        scope="scope-1",
    )
    payload["data"]["tab_id"] = 1
    fake = IdleErrorFakeBsk(
        idle_payload=payload,
        idle_sync_calls={1},
        search_links=[("@e315", "设计需求")],
    )
    fake.session_id = "sess-new"
    fake.tab_id = 3
    driver = _driver(context, fake)
    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    assert fake.commands()[:3] == ["status", "sync", "open"]
    assert driver.usage.loads() == 2
    assert RiskGuard(context).walled() is False
    session = driver.usage.session_record()
    assert session["session_id"] == "sess-new" and session["tab_id"] == 3


def _no_active_session_payload(*, message=None, data=None):
    payload = {
        "code": "not_found",
        "message": message
        or (
            "no active session in scope 'scope-1'; run 'bsk open <url>' first "
            "(or pass --session <id>)"
        ),
        "hint": "run bsk open <url>",
        "exit_code": 1,
        "data": {"reason": "no_active_session"} if data is None else dict(data),
    }
    return payload


def test_no_active_session_structured_sync_is_missing_not_idle_timeout(tmp_path):
    context = _workspace(tmp_path)
    payload = _no_active_session_payload()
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
    non_missing = (
        _idle_payload(),
        _idle_payload(
            message="no active session in scope scope-1",
            data_override={"reason": "session_abnormal", "session_id": "sess-1"},
        ),
        _no_active_session_payload(data={"reason": "scope_mismatch"}),
        _no_active_session_payload(data={"reason": "rate_limited"}),
        _no_active_session_payload(data={"reason": "captcha_required"}),
        _no_active_session_payload(data={"reason": "not_found"}),
        _no_active_session_payload(
            message="no active session (session_idle_timeout) in scope 'scope-1'"
        ),
    )
    for candidate in non_missing:
        assert bsk._payload_missing_session(candidate) is False

    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=lambda *args, **kwargs: FakeCompleted(
            1, json.dumps(payload, ensure_ascii=False), ""
        ),
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    with pytest.raises(bsk.BskCliError) as caught:
        runner.sync()
    error = caught.value
    assert error.reason == "bsk_cli_exit"
    assert error.session_missing is True
    assert error.session_idle_timeout is False
    assert error.idle_sid is None
    assert error.error_payload == payload
    assert error.cli_command == "sync"
    assert error.exit_code == 1
    assert error.detail is None


def test_no_active_session_structured_probe_returns_none_with_stale_usage_and_opens(
    tmp_path,
):
    context = _workspace(tmp_path, max_total_loads=10)
    _prepare_second_batch(context)
    stale = bsk.BskUsage(context).session_record()
    assert stale["session_id"] == "sess-1" and stale["tab_id"] == 1

    fake = IdleErrorFakeBsk(
        idle_payload=_no_active_session_payload(),
        idle_sync_calls={1, 2},
        search_links=[("@e315", "设计需求")],
    )
    fake.session_id = "sess-new"
    fake.tab_id = 3
    driver = _driver(context, fake)
    assert driver._probe_sync(allow_idle_timeout=True) is None
    assert bsk.BskUsage(context).session_record()["session_id"] == "sess-1"

    notes = driver.search_notes("设计")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    commands = fake.commands()
    assert commands[:4] == ["sync", "status", "sync", "open"]
    assert commands.count("sync") == 2
    assert commands.count("open") == 1
    assert driver.usage.loads() == 2
    session = driver.usage.session_record()
    assert session["session_id"] == "sess-new" and session["tab_id"] == 3
    assert RiskGuard(context).walled() is False


@pytest.mark.parametrize(
    ("payload", "expected_error", "expected_reason"),
    [
        (
            _idle_payload(session_id="sess-other"),
            bsk.BskHumanRequired,
            "session_identity_changed",
        ),
        (
            _no_active_session_payload(
                data={"reason": "session_idle_timeout", "session_id": "sess-1"}
            ),
            bsk.BskCliError,
            None,
        ),
        (
            _no_active_session_payload(data={"reason": "scope_mismatch"}),
            bsk.BskCliError,
            None,
        ),
        (
            _no_active_session_payload(
                data={"reason": "scope_mismatch", "scope": "scope-other"}
            ),
            bsk.BskHumanRequired,
            "scope_mismatch",
        ),
        (
            _no_active_session_payload(
                data={"reason": "no_active_session", "session_id": "sess-other"}
            ),
            bsk.BskHumanRequired,
            "session_identity_changed",
        ),
        (
            _no_active_session_payload(
                data={"reason": "no_active_session", "scope": "scope-other"}
            ),
            bsk.BskHumanRequired,
            "scope_mismatch",
        ),
        (
            _no_active_session_payload(data={"reason": "rate_limited"}),
            bsk.BskHumanRequired,
            "rate_limited",
        ),
        (
            _no_active_session_payload(data={"reason": "captcha_required"}),
            bsk.BskHumanRequired,
            "captcha_required",
        ),
        (
            _no_active_session_payload(data={"reason": "not_found"}),
            bsk.BskCliError,
            None,
        ),
    ],
)
def test_no_active_session_structured_sync_never_bypasses_guards(
    tmp_path, payload, expected_error, expected_reason
):
    context = _workspace(tmp_path)
    _prepare_second_batch(context)
    fake = IdleErrorFakeBsk(idle_payload=payload, idle_sync_calls={1})
    driver = _driver(context, fake)
    with pytest.raises(expected_error) as caught:
        driver.search_notes("设计")
    if expected_reason is not None:
        assert caught.value.reason == expected_reason
    assert fake.commands() == ["status", "sync"]
    assert "open" not in fake.commands()
    assert driver.usage.loads() == 1
    assert RiskGuard(context).walled() is (expected_error is bsk.BskHumanRequired)


def test_probe_sync_still_rejects_active_foreign_scope_and_session(tmp_path):
    context = _workspace(tmp_path)
    _prepare_second_batch(context)

    class ForeignScopeBsk(FakeBsk):
        def __call__(self, argv, env, timeout, creationflags, cwd):
            completed = super().__call__(argv, env, timeout, creationflags, cwd)
            if argv[1] == "sync" and completed.returncode == 0:
                payload = json.loads(completed.stdout)
                payload["scope"] = "scope-other"
                return FakeCompleted(
                    0, json.dumps(payload, ensure_ascii=False), ""
                )
            return completed

    fake = ForeignScopeBsk(session_exists=True)
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskHumanRequired) as caught:
        driver.search_notes("设计")
    assert caught.value.reason == "scope_mismatch"
    assert fake.commands() == ["status", "sync"]
    assert driver.usage.loads() == 1
    assert RiskGuard(context).walled() is True


@pytest.mark.parametrize(
    "payload",
    [
        {
            "code": "not_found",
            "message": "no active session in scope 'scope-1'",
            "error": "scope_mismatch",
            "exit_code": 1,
            "data": {"reason": "no_active_session"},
        },
        {
            "code": "not_found",
            "message": "no active session in scope 'scope-1'",
            "exit_code": 1,
            "data": {
                "reason": "no_active_session",
                "detail": "session_idle_timeout",
            },
        },
        {
            "code": "not_found",
            "message": "no active session in scope 'scope-1'",
            "exit_code": 1,
            "data": {
                "reason": "no_active_session",
                "nested": {"error": "session_identity_changed"},
            },
        },
        {
            "code": "not_found",
            "message": (
                "no active session in scope 'FOREIGN-SCOPE'; "
                "run 'bsk open <url>' first"
            ),
            "exit_code": 1,
            "data": {"reason": "no_active_session"},
        },
        {
            "code": "not_found",
            "message": (
                "ensure daemon is running: automatic daemon startup "
                "is disabled; no active session"
            ),
            "exit_code": 1,
            "data": {"reason": "no_active_session"},
        },
    ],
)
def test_no_active_session_conflict_guards_never_open_with_stale_usage(
    tmp_path, payload
):
    context = _workspace(tmp_path, max_total_loads=10)
    _prepare_second_batch(context)
    fake = IdleErrorFakeBsk(idle_payload=payload, idle_sync_calls={1})
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskCliError):
        driver.search_notes("设计")
    assert fake.commands() == ["status", "sync"]
    assert "open" not in fake.commands()
    assert driver.usage.loads() == 1
    assert RiskGuard(context).walled() is False
