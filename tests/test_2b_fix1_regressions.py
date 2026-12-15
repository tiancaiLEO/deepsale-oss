"""2B fix1 root-cause regressions (P0/P1/P2).

Only synthetic, offline fixtures are used: local loopback servers for the
redirect/response-contract checks and the existing synthetic BSK/TikHub/LLM
fakes for everything else.
"""

from __future__ import annotations

import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from deepsale import llm_judge
from deepsale.drivers import xhs_bsk as bsk
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate, RiskGuard
from deepsale.workspace import WorkspaceContext
from p2b_harness import (
    AUTHOR_A,
    AUTHOR_B,
    NOTE_A,
    NOTE_B,
    FakeBsk,
    FakeLLMResponse,
    FakeTikHub,
    bsk_secrets_lines,
    make_bsk_home,
    rewind_bsk_batch_clock,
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
                api_key="SYNTHETIC-AUTH-MARKER",
                model="offline",
            )
            probe = llm_judge.probe_connectivity(cfg, timeout_s=2)
            assert probe["ok"] is False
            assert probe["error_code"] == "redirect_forbidden"
            assert other.requests == []
            assert all(
                request["authorization"] != "Bearer SYNTHETIC-AUTH-MARKER"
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
                return fake._ok({"session_id": "unproven", "tab_id": "other"})
            if result.returncode:
                return result
            data = json.loads(result.stdout)
            if name in ("switch", "settle") and argv[1] == "sync":
                if name == "switch" and fake.page_kind != "detail":
                    return result
                if name == "settle" and fake.page_kind != "search":
                    return result
                data.update(session_id="other", tab_id="other")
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
    fake = FakeBsk(browsers=[{"instance_id": "b-1"}])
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
