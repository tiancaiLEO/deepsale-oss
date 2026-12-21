"""2B fix1 root-cause regressions (P0/P1/P2).

Only synthetic, offline fixtures are used: local loopback servers for the
redirect/response-contract checks and the existing synthetic BSK/TikHub/LLM
fakes for everything else.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from deepsale import llm_judge
from deepsale import query_planner
from deepsale.drivers import xhs_bsk as bsk
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.evidence import MaterialInvalid, build_evidence_packet
from deepsale.gates import EgressGate, RiskGuard
from deepsale.models import LeadSignal, SourceLocator
from deepsale.workspace import WorkspaceContext
from p2a_harness import raw as raw_http
from p2a_harness import settings as service_settings
from p2a_harness import start_single
from p2b_harness import (
    AUTHOR_A,
    AUTHOR_B,
    NOTE_A,
    NOTE_B,
    FakeBsk,
    FakeLLM,
    FakeLLMResponse,
    FakeTikHub,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
    recent_date,
    rewind_bsk_batch_clock,
    app_v2_detail_data,
)


def _ws(root: Path, *, extra=(), interval="0", max_total_loads=10):
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root)
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(
                home, min_interval=interval, extra=list(extra), max_total_loads=max_total_loads
            )
        )
        + "\n",
        encoding="utf-8",
    )
    return context, home


def _driver(context, fake, **kwargs):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=fake,
        clock=lambda: 0.0,
        sleep_fn=kwargs.pop("runner_sleep", lambda seconds: None),
    )
    return bsk.BskDriver(context, cfg, runner=runner, **kwargs)


class _LocalServer:
    """Tiny loopback server for redirect/response-contract tests."""

    def __init__(self, handler):
        outer = self
        self.requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _handle(self):
                outer.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "authorization": self.headers.get("Authorization"),
                    }
                )
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                status, headers, body = handler(self)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            do_GET = _handle
            do_POST = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.port = self.server.server_port
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


# --- P0: LLM redirect and response contract -------------------------------


def test_llm_probe_and_judge_never_follow_cross_port_redirect() -> None:
    other = _LocalServer(
        lambda handler: (200, {"Content-Type": "application/json"}, b"{}")
    )
    try:
        target = "http://127.0.0.1:%d/chat/completions" % other.port

        def redirect(handler):
            return (302, {"Location": target}, b"")

        source = _LocalServer(redirect)
        try:
            cfg = llm_judge.LLMJudgeConfig(
                base_url="http://127.0.0.1:%d/v1" % source.port,
                api_key="fake-marker-value",
                model="offline",
            )
            probe = llm_judge.probe_connectivity(cfg, timeout_s=2)
            assert probe["ok"] is False
            assert probe["error_code"] == "redirect_forbidden"
            assert other.requests == []
            assert all(
                request["authorization"] != "Bearer fake-marker-value"
                for request in other.requests
            )

            # A supplied opener that returns 3xx without raising is refused too.
            custom = llm_judge.probe_connectivity(
                cfg,
                opener=lambda request, timeout=None: FakeLLMResponse(302, {}),
            )
            assert custom["ok"] is False and custom["error_code"] == "redirect_forbidden"

            # The judge client uses the same no-redirect transport.
            client = llm_judge.OpenAICompatibleJudgeClient(cfg)
            with pytest.raises(llm_judge._AttemptFailure) as caught:
                client._perform_http({"model": "offline", "messages": []}, 2)
            assert caught.value.kind == "redirect_forbidden"
            assert other.requests == []
        finally:
            source.close()
    finally:
        other.close()


def test_llm_probe_validates_response_contract_not_empty_object() -> None:
    cfg = llm_judge.LLMJudgeConfig(
        base_url="http://127.0.0.1:9/v1",
        api_key="SYNTHETIC",
        model="offline",
    )
    empty = llm_judge.probe_connectivity(
        cfg, opener=lambda request, timeout=None: FakeLLMResponse(200, {})
    )
    assert empty["ok"] is False and empty["error_code"] == "invalid_response"
    no_content = llm_judge.probe_connectivity(
        cfg,
        opener=lambda request, timeout=None: FakeLLMResponse(
            200, {"choices": [{"message": {"content": ""}}]}
        ),
    )
    assert no_content["ok"] is False and no_content["error_code"] == "invalid_response"
    valid = llm_judge.probe_connectivity(
        cfg,
        opener=lambda request, timeout=None: FakeLLMResponse(
            200, {"choices": [{"message": {"content": "pong"}}]}
        ),
    )
    assert valid == {**valid, "ok": True, "error_code": None}


# --- P0: BSK directory/browser ownership and first-signal stop -------------


def test_bsk_refuses_foreign_workspace_home_before_lock_or_cli(tmp_path) -> None:
    root = tmp_path / "agency"
    alpha = WorkspaceContext.open(
        root,
        mode="agency",
        client="client_alpha",
        clients=("client_alpha", "client_beta"),
        create=True,
    )
    beta = WorkspaceContext.open(
        root,
        mode="agency",
        client="client_beta",
        clients=("client_alpha", "client_beta"),
        create=True,
    )
    foreign = beta.base_dir / "tmp" / "dedicated"
    foreign.mkdir(parents=True)
    alpha.secrets_path.write_text(
        "\n".join(bsk_secrets_lines(foreign)) + "\n", encoding="utf-8"
    )
    fake = FakeBsk()
    with pytest.raises(bsk.BskConfigError) as caught:
        bsk.BskDriver(alpha, exec_fn=fake)
    assert caught.value.reason == "bsk_home_foreign_workspace"
    assert fake.calls == []
    assert list(foreign.glob(".deepsale-*.lock")) == []
    assert not (foreign / ".deepsale-owner.json").exists()


def test_bsk_external_home_binds_to_first_workspace(tmp_path) -> None:
    root = tmp_path / "shared"
    shared = make_bsk_home(root, name="dedicated")
    first = WorkspaceContext.open(root / "a", mode="self-hosted", client="default", create=True)
    second = WorkspaceContext.open(root / "b", mode="self-hosted", client="default", create=True)
    for context, scope in ((first, "scope-a"), (second, "scope-b")):
        context.secrets_path.write_text(
            "\n".join(bsk_secrets_lines(shared, scope=scope)) + "\n",
            encoding="utf-8",
        )
    fake = FakeBsk(scope="scope-a")
    with _driver(first, fake) as driver:
        assert driver.search_notes("设计")
    assert (shared / ".deepsale-owner.json").is_file()
    with pytest.raises(bsk.BskConfigError) as caught:
        bsk.BskDriver(second, exec_fn=fake)
    assert caught.value.reason == "bsk_home_owned_by_other"


def test_bsk_identity_and_page_signals_stop_and_wall_on_first_signal(tmp_path) -> None:
    def make_case(root, name):
        context, _ = _ws(root / name)
        fake = FakeBsk(open_search_links=[] if name == "settle" else None)

        def replay(argv, *args):
            was_opened = fake.session_opened
            result = fake(argv, *args)
            if name == "empty_sync" and argv[1] == "sync" and not was_opened:
                return fake._ok({"session_id": "unproven", "tab_id": 99})
            if result.returncode:
                return result
            data = json.loads(result.stdout)
            if name in ("switch", "settle") and argv[1] == "sync":
                if name == "switch" and fake.page_kind != "detail":
                    return result
                if name == "settle" and fake.page_kind != "search":
                    return result
                data.update(session_id="other", tab_id=2)
            if name == "login" and ".author-container a" in argv:
                data["page_url"] = "https://www.xiaohongshu.com/login"
            if name == "comment" and ".comments-container .comment-item" in argv:
                data["page_url"] = fake.detail_url(NOTE_B)
            if name == "signed_out" and argv[1] == "open":
                data["title"] = "未登录"
            if name == "missing_owner":
                data.pop("session_id", None)
                data.pop("tab_id", None)
            return fake._ok(data)

        return context, fake, replay

    for name, where, reason in (
        ("signed_out", "search", "login_required"),
        ("empty_sync", "search", "session_unverified"),
        ("missing_owner", "search", "session_identity_missing"),
        ("switch", "fetch", "session_identity_changed"),
        ("login", "fetch", "login_required"),
        ("comment", "fetch", "page_identity_changed"),
        ("settle", "search", "session_identity_changed"),
    ):
        context, fake, replay = make_case(tmp_path, name)
        with pytest.raises(bsk.BskHumanRequired) as caught:
            with bsk.BskDriver(context, exec_fn=replay) as driver:
                driver.search_notes("本地")
                if where == "fetch":
                    driver.fetch_note(NOTE_A)
        assert caught.value.reason == reason, name
        assert RiskGuard(context).walled() is True, name
        commands = fake.commands()
        if name == "empty_sync":
            assert commands == ["status", "sync"]
        if name == "signed_out":
            assert "read" not in commands and "click" not in commands
        if name == "missing_owner":
            assert "read" not in commands and "click" not in commands
        if name == "login":
            assert not any(
                ".comments-container .comment-item" in call["argv"] for call in fake.calls
            )

    context, fake, replay = make_case(tmp_path, "old_url")
    with bsk.BskDriver(context, exec_fn=replay) as driver:
        driver.search_notes("本地")
        driver.close_session()
    rewind_bsk_batch_clock(context)
    fake.page_url = "https://www.xiaohongshu.com/login"
    fake.calls.clear()
    with pytest.raises(bsk.BskHumanRequired) as caught:
        with bsk.BskDriver(context, exec_fn=replay) as driver:
            driver.search_notes("本地")
    assert caught.value.reason == "login_required"
    assert "navigate" not in fake.commands()
    assert "open" not in fake.commands()
    assert RiskGuard(context).walled() is True


def test_bsk_missing_ws_port_blocks_preflight_and_updates_status(tmp_path) -> None:
    context, _ = _ws(tmp_path / "port")
    fake = FakeBsk(ws_port=None)
    driver = _driver(context, fake)
    with pytest.raises(bsk.BskEnvironmentError) as caught:
        driver.search_notes("本地")
    assert caught.value.reason == "browser_endpoint_unavailable"
    assert fake.commands() == ["status"]
    view = bsk.bsk_status(context)
    assert view["login_status"] == "browser_unavailable"


# --- P0: stop after waits before outbound and gate close mutual exclusion --


def test_bsk_stop_during_throttle_prevents_open(tmp_path) -> None:
    context, _ = _ws(tmp_path / "stop", interval="1")
    fake = FakeBsk()
    stop = threading.Event()
    seen = []

    def sleep(seconds):
        if len(fake.calls) == 2:
            seen.append(fake.commands())
            stop.set()

    with bsk.BskDriver(
        context, exec_fn=fake, should_stop=stop.is_set, sleep_fn=sleep
    ) as driver:
        with pytest.raises(bsk.BskBlocked) as caught:
            driver.search_notes("本地")
    assert caught.value.reason == "stopped"
    assert seen == [["status", "sync"]]
    assert fake.commands() == ["status", "sync"]


def test_paid_stop_after_reserve_before_send_releases_reservation(tmp_path) -> None:
    context, _ = _ws(tmp_path / "paidstop")
    context.secrets_path.write_text(
        context.secrets_path.read_text(encoding="utf-8")
        + "DEEPSALE_TIKHUB_API_KEY=synthetic\n",
        encoding="utf-8",
    )
    gate = EgressGate(context)
    gate.budget.set_budget(3)
    gate.open()
    fake = FakeTikHub()
    stopped = threading.Event()
    ready = threading.Event()
    go = threading.Event()
    original = gate.budget.reserve

    def wait_reserve(amount):
        ready.set()
        assert go.wait(5)
        return original(amount)

    gate.budget.reserve = wait_reserve
    driver = tikhub.TikHubDriver(
        context, transport=fake, gate=gate, should_stop=stopped.is_set
    )
    errors = []

    def run():
        try:
            driver.search_notes("本地")
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    assert ready.wait(5)
    gate.close()
    stopped.set()
    go.set()
    thread.join(5)
    assert isinstance(errors[0], tikhub.TikHubBlocked)
    assert fake.calls == []
    assert gate.is_open() is False
    assert gate.budget.snapshot() == {
        "budget": 3,
        "reserved": 0,
        "spent": 0,
        "available": 3,
    }


def test_judge_stop_prevents_retry_after_timeout(tmp_path) -> None:
    from c_harness import (
        DESIGN_PACK,
        inbox,
        load_spec,
        open_workspace,
        registry_for,
        signals_from_batch,
        write_pack,
    )

    context = open_workspace(tmp_path / "spec", "client_alpha")
    write_pack(context, DESIGN_PACK)
    pack = registry_for(context).load("design", "0.1.0")
    data = inbox()
    spec = load_spec(data["task"], pack)
    signal = signals_from_batch(data["batches"][0])[0]
    cfg = llm_judge.LLMJudgeConfig(
        base_url="http://127.0.0.1:9/v1",
        api_key="SYNTHETIC",
        model="offline",
        timeout_s=5,
        max_attempts=3,
    )
    calls = []
    stopped = {"value": False}

    def opener(request, timeout=None):
        calls.append(request)
        stopped["value"] = True
        raise TimeoutError("synthetic timeout")

    client = llm_judge.OpenAICompatibleJudgeClient(
        cfg, opener=opener, should_stop=lambda: stopped["value"]
    )
    receipt = client.judge(signal, spec)
    assert receipt["transport"]["outcome"] == "stopped"
    assert receipt["transport"]["error_code"] == "STOPPED"
    assert len(calls) == 1


# --- P0: abnormal ledgers and states fail closed and keep the file --------


def test_budget_ledger_abnormal_states_lock_and_preserve_file(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "inst", mode="self-hosted", client="default", create=True
    )
    context.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=synthetic\n", encoding="utf-8"
    )
    gate = EgressGate(context)
    gate.budget.set_budget(5)
    gate.open()
    path = context.base_dir / "run" / "budget.json"
    for payload in (
        '{"budget":5,"spent":4,"reserved":1,"reservations":{}}',
        '{"budget":5,"spent":-1,"reserved":0}',
        '{"budget":"5","spent":0,"reserved":0}',
    ):
        path.write_text(payload, encoding="utf-8")
        before = path.read_bytes()
        snapshot = gate.budget.snapshot()
        assert snapshot["available"] == 0 and snapshot.get("abnormal") is True
        assert tikhub.reconcile_on_startup(context) == 0
        assert path.read_bytes() == before
        fake = FakeTikHub()
        with pytest.raises(tikhub.TikHubBlocked) as caught:
            tikhub.TikHubDriver(context, transport=fake).search_notes("本地")
        assert caught.value.reason in ("budget_state_abnormal", "budget_exhausted")
        assert fake.calls == []
        assert tikhub.tikhub_status(context)["available"] is False

    # A string "false" is not an open gate.
    path.write_text('{"budget":5,"spent":0,"reserved":0}', encoding="utf-8")
    (context.base_dir / "run" / "egress.json").write_text(
        '{"enabled":"false"}', encoding="utf-8"
    )
    assert gate.is_open() is False
    with pytest.raises(tikhub.TikHubBlocked):
        tikhub.TikHubDriver(context, transport=FakeTikHub()).search_notes("本地")


def test_bsk_usage_corrupt_loads_and_clock_fail_closed_preserving_file(tmp_path) -> None:
    context, _ = _ws(tmp_path / "usage")
    fake = FakeBsk()
    with _driver(context, fake) as driver:
        driver.search_notes("设计")
        driver.fetch_note(NOTE_A)
    path = context.base_dir / "run" / "bsk_usage.json"
    for field, value in (("loads", "bad"), ("loads", -1), ("last_batch_at", "bad")):
        data = json.loads(path.read_text(encoding="utf-8"))
        data[field] = value
        path.write_text(json.dumps(data), encoding="utf-8")
        before = path.read_bytes()
        view = bsk.bsk_status(context)
        assert view["available"] is False and view["status"] == "state_abnormal"
        with pytest.raises(bsk.BskBlocked) as caught:
            _driver(context, FakeBsk()).search_notes("新批")
        assert caught.value.reason == "usage_state_abnormal"
        assert path.read_bytes() == before


def test_bsk_history_keeps_subsecond_precision_and_usage_error_counts_once(tmp_path) -> None:
    context, _ = _ws(tmp_path / "history")
    cfg = bsk.BskConfig.from_workspace(context)
    start = __import__("datetime").datetime.now().astimezone().replace(microsecond=900000)
    assert bsk.BskUsage(context).begin_batch(cfg, now=start)["started"] is True
    before_ready = start + __import__("datetime").timedelta(seconds=2399.2)
    with pytest.raises(bsk.BskBlocked) as caught:
        bsk.BskUsage(context).begin_batch(cfg, now=before_ready)
    assert caught.value.reason == "batch_cooldown"
    after_ready = start + __import__("datetime").timedelta(seconds=2400)
    assert bsk.BskUsage(context).begin_batch(cfg, now=after_ready)["started"] is True


def test_bsk_second_run_missing_owned_identity_is_not_reused(tmp_path) -> None:
    context, _ = _ws(tmp_path / "missing")
    fake = FakeBsk()
    with bsk.BskDriver(context, exec_fn=fake) as driver:
        driver.search_notes("设计")
        driver.close_session()
    rewind_bsk_batch_clock(context)
    before = len(fake.calls)

    def strip_identity(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        payload.pop("session_id", None)
        payload.pop("tab_id", None)
        return fake._ok(payload)

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with bsk.BskDriver(context, exec_fn=strip_identity) as driver:
            driver.search_notes("设计")
    assert caught.value.reason == "session_identity_missing"
    commands = [call["argv"][0] for call in fake.calls[before:]]
    assert commands == ["status", "sync"]
    assert "navigate" not in commands and "read" not in commands
    assert RiskGuard(context).walled() is True


# --- P1: paid identity, reuse/backfill/refresh, and response errors --------


def _paid_workspace(root: Path, *, budget: int = 10):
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


def test_tikhub_identity_limited_to_data_node_and_comments_parent(tmp_path) -> None:
    context, gate = _paid_workspace(tmp_path / "identity")
    seen_paths = []

    def handle(path, params, headers, timeout):
        seen_paths.append(path.rsplit("/", 1)[-1])
        if path == tikhub.SEARCH_PATH:
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "data": {
                        "data": {
                            "items": [
                                {
                                    "note_id": NOTE_A,
                                    "title": "A",
                                    "user": {"id": NOTE_B, "name": "also user"},
                                }
                            ]
                        }
                    },
                },
                "error": None,
            }
        if path == tikhub.DETAIL_PATH:
            detail = app_v2_detail_data(NOTE_A, title="B", body="B-only")
            detail["data"][0]["id"] = NOTE_B
            return {
                "status": 200,
                "json": {"code": 200, "data": detail},
                "error": None,
            }
        return {
            "status": 200,
            "json": {
                "code": 200,
                "data": {
                    "code": 0,
                    "success": True,
                    "data": {
                        "comments": [
                            {
                                "id": "c" * 24,
                                "note_id": NOTE_B,
                                "content": "B-comment",
                            }
                        ]
                    },
                }
            },
            "error": None,
        }

    driver = tikhub.TikHubDriver(
        context, transport=FakeTikHub(handler=handle)
    )
    notes = driver.search_notes("本地")
    assert [note["note_id"] for note in notes] == [NOTE_A]
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A)
    assert caught.value.reason == "note_identity_mismatch"
    assert caught.value.fatal is True
    assert seen_paths == ["search_notes", "get_image_note_detail"]
    assert gate.budget.snapshot()["spent"] == 2
    assert gate.budget.snapshot()["reserved"] == 0

    # Detail is real, but the comments payload belongs to another note.
    context2, gate2 = _paid_workspace(tmp_path / "comments")

    def comments_other(path, params, headers, timeout):
        if path == tikhub.DETAIL_PATH:
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "data": app_v2_detail_data(NOTE_A),
                },
                "error": None,
            }
        return {
            "status": 200,
            "json": {
                "code": 200,
                "data": {
                    "code": 0,
                    "success": True,
                    "data": {
                        "comments": [
                            {
                                "id": "c" * 24,
                                "note_id": NOTE_B,
                                "content": "B-comment",
                            }
                        ]
                    },
                },
            },
            "error": None,
        }

    driver2 = tikhub.TikHubDriver(
        context2, transport=FakeTikHub(handler=comments_other)
    )
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver2.fetch_note(NOTE_A)
    assert caught.value.reason == "comment_identity_mismatch"
    assert gate2.budget.snapshot()["spent"] == 2

    # Business-code auth errors and malformed search envelopes stop safely.
    context3, gate3 = _paid_workspace(tmp_path / "business")
    driver3 = tikhub.TikHubDriver(
        context3,
        transport=FakeTikHub(
            handler=lambda *args: {
                "status": 200,
                "json": {"code": 401, "message": "synthetic denial"},
                "error": None,
            }
        ),
    )
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver3.search_notes("本地")
    assert caught.value.reason == "auth_failed" and caught.value.fatal is True
    assert gate3.budget.snapshot()["spent"] == 1
    assert gate3.budget.snapshot()["reserved"] == 0


def test_tikhub_paid_result_reuse_backfill_refresh_and_zero_comments(tmp_path) -> None:
    context, gate = _paid_workspace(tmp_path / "reuse", budget=2)
    fake = FakeTikHub(note_ids=[NOTE_A], comments_per_note=1)
    driver = tikhub.TikHubDriver(context, transport=fake)
    driver.bind_task_scope("task-1")
    notes = driver.search_notes("设计")
    assert [n["note_id"] for n in notes] == [NOTE_A]
    partial = driver.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    assert partial["note"]["note_id"] == NOTE_A
    assert partial["comments"] == []
    assert partial.get("_comments_blocked") == "budget_exhausted"
    assert len(fake.calls) == 2
    assert gate.budget.snapshot()["spent"] == 2

    gate.budget.set_budget(10)
    calls_before = len(fake.calls)
    driver2 = tikhub.TikHubDriver(context, transport=fake)
    driver2.bind_task_scope("task-1")
    assert [n["note_id"] for n in driver2.search_notes("设计")] == [NOTE_A]
    backfilled = driver2.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    assert len(backfilled["comments"]) == 1
    assert len(fake.calls) == calls_before + 1
    assert fake.calls[-1]["path"] == tikhub.COMMENTS_PATH
    assert driver2.reused_searches == 1 and driver2.reused_details == 1
    assert driver2.comment_backfills == 1
    assert gate.budget.snapshot()["spent"] == 3

    driver3 = tikhub.TikHubDriver(context, transport=fake, refresh=True)
    driver3.bind_task_scope("task-1", refresh=True)
    driver3.search_notes("设计")
    refreshed = driver3.fetch_note(NOTE_A, include_comments=True, comment_limit=4)
    assert len(refreshed["comments"]) == 1
    assert len(fake.calls) == calls_before + 4  # 1 backfill + 3 refresh requests
    assert driver3.reused_searches == 0 and driver3.reused_details == 0

    context2, gate2 = _paid_workspace(tmp_path / "zero", budget=10)
    fake2 = FakeTikHub(note_ids=[NOTE_A])
    driver4 = tikhub.TikHubDriver(context2, transport=fake2)
    driver4.bind_task_scope("task-zero")
    driver4.search_notes("设计")
    fetched = driver4.fetch_note(NOTE_A, include_comments=True, comment_limit=0)
    assert fetched["comments"] == []
    assert [call["path"] for call in fake2.calls] == [
        tikhub.SEARCH_PATH,
        tikhub.DETAIL_PATH,
    ]
    assert gate2.budget.snapshot()["spent"] == 2


# --- P1: judge material, error safety, failure accumulation, concurrency ---


def test_judge_material_contract_and_claim_error_sanitization() -> None:
    signal = LeadSignal(
        locator=SourceLocator("xiaohongshu", "post", "note-1"),
        canonical_url="https://www.xiaohongshu.com/explore/note-1",
        text="想找靠谱团队做方案",
        author_id="a",
        author_display="a",
        published_at="2026-12-10T10:00:00+08:00",
        observed_at="2026-12-11T10:00:00+08:00",
        city=None,
        parent_stable_source_id=None,
        extended={},
        driver_id="bsk-readonly",
        observation_id="obs-1",
    )
    with pytest.raises(MaterialInvalid) as caught:
        build_evidence_packet(signal, {})
    assert "material_contract_missing" in str(caught.value)
    marker = "SYNTHETIC_MODEL_CLAIM_MARKER"
    with pytest.raises(MaterialInvalid) as caught:
        build_evidence_packet(
            signal,
            {
                "claims": [
                    {
                        "claim_id": marker,
                        "kind": "need_evidence",
                        "value": "x",
                        "quote": "不在原文中的伪造引用",
                        "evidence_basis": "text",
                    }
                ]
            },
        )
    assert marker not in str(caught.value)
    assert "quote_not_in_source#1" in str(caught.value)
    packet = build_evidence_packet(
        signal,
        {
            "claims": [
                {
                    "claim_id": marker,
                    "kind": "need_evidence",
                    "value": "x",
                    "quote": "想找靠谱团队做方案",
                    "evidence_basis": "text",
                    "extra": marker,
                }
            ]
        },
    )
    assert packet["claims"][0]["claim_id"] == "claim-1"
    assert packet["claims"][0]["status"] == "VERIFIED"
    assert marker not in json.dumps(packet, ensure_ascii=False)


def test_judge_concurrent_rejudge_claims_once(tmp_path) -> None:
    fake_model = FakeLLM(timeout_times=100)
    slow = {"on": False}
    calls = []

    def opener(*args, **kwargs):
        if slow["on"]:
            calls.append(1)
            time.sleep(0.15)
        return fake_model(*args, **kwargs)

    handle = start_single(
        tmp_path / "concurrent",
        settings=service_settings(
            bsk_exec_fn=FakeBsk(),
            llm_opener=opener,
            tikhub_transport=FakeTikHub(),
        ),
    )
    try:
        context = handle.context
        home = make_bsk_home(tmp_path, name="bsk-home")
        context.secrets_path.write_text(
            "\n".join(
                bsk_secrets_lines(home) + llm_secrets_lines()
            )
            + "\n",
            encoding="utf-8",
        )
        client = handle.client()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {"include_comments": False},
            }
        )
        deadline = time.monotonic() + 8
        run = None
        while time.monotonic() < deadline:
            run = client.v1_run(started["run_id"])["run"]
            if run["status"] in ("completed", "failed", "stopped"):
                break
            time.sleep(0.02)
        assert run and run["counts"]["needs_rejudge"] == 1
        assert client.v1_rejudge_queue()["count"] == 1
        fake_model.timeout_times = 0
        slow["on"] = True
        results = []

        def go():
            status, doc = raw_http(
                handle.port,
                "POST",
                "/api/v1/rejudge/run",
                {"actor": "human"},
                credential=handle.credential(),
            )
            results.append((status, doc))

        threads = [threading.Thread(target=go) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(8)
        assert len(results) == 2
        statuses = sorted(
            item.get("status")
            for _, doc in results
            for item in (doc.get("results") or [])
        )
        assert statuses == ["rewritten", "skipped"]
        assert len(calls) == 1
        assert client.v1_rejudge_queue()["count"] == 0
    finally:
        handle.stop()


# --- P1: stopped run resumes local pending item, verify, planner ------------


def test_stopped_bsk_run_resumes_pending_idempotent_judgement(tmp_path) -> None:
    waiting = threading.Event()
    go = threading.Event()
    fake_bsk = FakeBsk()

    def blocking_exec(argv, *args):
        if ".author-container a" in argv:
            waiting.set()
            assert go.wait(6)
        return fake_bsk(argv, *args)

    handle = start_single(
        tmp_path / "resume",
        settings=service_settings(
            bsk_exec_fn=blocking_exec,
            llm_opener=FakeLLM(),
            tikhub_transport=FakeTikHub(),
        ),
    )
    try:
        context = handle.context
        home = make_bsk_home(tmp_path, name="bsk-home")
        context.secrets_path.write_text(
            "\n".join(bsk_secrets_lines(home) + llm_secrets_lines()) + "\n",
            encoding="utf-8",
        )
        client = handle.client()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {"include_comments": False},
            }
        )
        assert waiting.wait(6)
        stop = client.v1_stop_run(started["run_id"])
        go.set()
        first = client.v1_run(started["run_id"])["run"]
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and first["status"] not in (
            "stopped",
            "completed",
            "failed",
        ):
            time.sleep(0.02)
            first = client.v1_run(started["run_id"])["run"]
        assert stop["stop_requested"] is True
        assert first["status"] == "stopped"
        assert first["counts"]["judged_total"] == 0
        rewind_bsk_batch_clock(handle)
        second = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "task_id": first["task_id"],
                "options": {"include_comments": False},
            }
        )
        deadline = time.monotonic() + 8
        second_run = None
        while time.monotonic() < deadline:
            second_run = client.v1_run(second["run_id"])["run"]
            if second_run["status"] in ("completed", "failed", "stopped"):
                break
            time.sleep(0.02)
        assert second_run["status"] == "completed"
        assert second_run["counts"]["judged_total"] == 1
        assert second_run["counts"]["model_calls"] == 1
        assert client.v1_rejudge_queue()["count"] == 0
        lead = client.v1_leads()["leads"][0]
        assert lead["state"] == "pending_review"
    finally:
        handle.stop()


def test_verify_lead_checks_time_window_author_and_comment_unsupported(tmp_path) -> None:
    fake_bsk = FakeBsk()
    fake_transport = FakeTikHub()
    handle = start_single(
        tmp_path / "verify",
        settings=service_settings(
            bsk_exec_fn=fake_bsk,
            llm_opener=FakeLLM(),
            tikhub_transport=fake_transport,
        ),
    )
    try:
        context = handle.context
        home = make_bsk_home(tmp_path, name="bsk-home")
        context.secrets_path.write_text(
            "\n".join(
                bsk_secrets_lines(home)
                + llm_secrets_lines()
                + ["DEEPSALE_TIKHUB_API_KEY=synthetic"]
            )
            + "\n",
            encoding="utf-8",
        )
        client = handle.client()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {"include_comments": True},
            }
        )
        deadline = time.monotonic() + 8
        run = None
        while time.monotonic() < deadline:
            run = client.v1_run(started["run_id"])["run"]
            if run["status"] in ("completed", "failed", "stopped"):
                break
            time.sleep(0.02)
        assert run and run["status"] == "completed"
        leads = client.v1_leads()["leads"]
        post = next(lead for lead in leads if lead["object_type"] == "post")
        comment = next(lead for lead in leads if lead["object_type"] == "comment")

        fake_bsk.date = recent_date(400)
        stale = client.v1_verify_lead(post["lead_code"], {})
        assert stale["allowed"] is False
        assert stale["verification"]["status"] == "expired"
        assert stale["verification"]["reason"] == "outside_time_window"

        fake_bsk.date = recent_date()
        fake_bsk.author_id = AUTHOR_B
        changed = client.v1_verify_lead(post["lead_code"], {})
        assert changed["allowed"] is False
        assert changed["verification"]["status"] == "changed"
        assert changed["verification"]["reason"] == "author_changed"

        comment_verify = client.v1_verify_lead(comment["lead_code"], {})
        assert comment_verify["allowed"] is False
        assert (
            comment_verify["verification"]["reason"]
            == "comment_verification_unsupported"
        )
        assert fake_transport.calls == []
    finally:
        handle.stop()


def test_query_planner_task_pack_scope_actual_queries_and_mismatch(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "q", mode="self-hosted", client="default", create=True
    )
    from deepsale.packs.registry import PackRegistry

    packs_dir = Path(__file__).resolve().parent.parent / "packs"
    registry = PackRegistry(context, builtin_packs_dir=packs_dir)
    design = registry.load("design", "1.0.0")
    travel = registry.load("travel", "1.0.0")
    q_design_a = query_planner.build_base_queries(
        design, {"goal": "海报设计", "task_id": "t-a"}, max_queries=1
    )
    q_design_b = query_planner.build_base_queries(
        design, {"goal": "包装定制", "task_id": "t-b"}, max_queries=1
    )
    assert q_design_a != q_design_b
    query_planner.record_run(
        context,
        design,
        task_id="t-a",
        outcomes={"海报设计": {"discovered": 1, "fetched": 1, "kept": 0, "rejected": 1}},
    )
    query_planner.record_run(
        context,
        design,
        task_id="t-a",
        outcomes={"海报设计": {"discovered": 1, "fetched": 1, "kept": 0, "rejected": 1}},
    )
    same_task = query_planner.build_plan(
        context, design, {"task_id": "t-a", "goal": "海报设计"}, histogram={}, max_queries=4
    )
    other_task = query_planner.build_plan(
        context, design, {"task_id": "t-b", "goal": "包装定制"}, histogram={}, max_queries=4
    )
    assert "海报设计" in same_task["word_audit"]["suggested_drops"]
    assert "海报设计" not in other_task["word_audit"]["suggested_drops"]
    # A different pack never sees another pack's task state.
    travel_plan = query_planner.build_plan(
        context, travel, {"task_id": "t-a", "goal": "新疆包车"}, histogram={}, max_queries=4
    )
    assert travel_plan["word_audit"]["suggested_drops"] == []

    handle = start_single(
        tmp_path / "s",
        settings=service_settings(
            bsk_exec_fn=FakeBsk(),
            llm_opener=FakeLLM(),
            tikhub_transport=FakeTikHub(
                handler=lambda *args: {
                    "status": 200,
                    "json": {"code": 200, "data": {"items": []}},
                    "error": None,
                }
            ),
        ),
    )
    try:
        service_context = handle.context
        home = make_bsk_home(tmp_path, name="h")
        service_context.secrets_path.write_text(
            "\n".join(
                bsk_secrets_lines(home)
                + llm_secrets_lines()
                + ["DEEPSALE_TIKHUB_API_KEY=synthetic"]
            )
            + "\n",
            encoding="utf-8",
        )
        client = handle.client()
        client.v1_configure_source(
            {"actor": "human", "source": "tikhub", "enabled": True, "confirm": True, "budget_cents": 20}
        )
        task_id = "task-qp"
        sample = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "task_id": task_id,
            }
        )
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            run = client.v1_run(sample["run_id"])["run"]
            if run["status"] in ("completed", "failed", "stopped"):
                break
            time.sleep(0.02)
        assert run["status"] == "completed"
        planned = list(
            client.v1_query_plan(
                pack="design",
                version="1.0.0",
                task_id=task_id,
                max_queries=2,
            )["plan"]["queries"]
        )
        assert len(planned) == 2
        for _ in range(2):
            payload = {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": task_id,
                "options": {
                    "include_comments": False,
                    "max_queries": 2,
                    "refresh": _ > 0,
                },
            }
            started = client.v1_start_run(payload)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                run = client.v1_run(started["run_id"])["run"]
                if run["status"] in ("completed", "failed", "stopped"):
                    break
                time.sleep(0.02)
            assert run["status"] == "completed"
        preview = client.v1_query_plan(
            pack="design", version="1.0.0", task_id=task_id, max_queries=2
        )["plan"]
        assert preview["word_audit"]["suggested_drops"] == [planned[0]]

        # Previewing a pack against a task frozen under another pack is refused.
        design_run = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
            }
        )
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            design_doc = client.v1_run(design_run["run_id"])["run"]
            if design_doc["status"] in ("completed", "failed", "stopped"):
                break
            time.sleep(0.02)
        with pytest.raises(Exception) as caught:
            client.v1_query_plan(
                pack="travel", version="1.0.0", task_id=design_doc["task_id"]
            )
        assert "task_pack_mismatch" in str(caught.value)
    finally:
        handle.stop()
