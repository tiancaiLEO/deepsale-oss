"""Phase 2B: real-source runs through the service, API, judge and isolation."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from deepsale.gates import EgressGate, RiskGuard
from deepsale.env_guard import EnvironmentGuard
from deepsale.service import HOST
from p2a_harness import (
    raw,
    rows,
    scalar,
    settings,
    start_agency,
    start_single,
    wait_run,
)
from p2b_harness import (
    AUTHOR_A,
    COMMENT_A,
    NOTE_A,
    NOTE_B,
    TOKEN_MARK,
    FakeBsk,
    FakeCompleted,
    FakeLLM,
    FakeTikHub,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
    recent_date,
    rewind_bsk_batch_clock,
)

FAKE_KEY = "fake-tikhub-key-0000"
LLM_BASE = "http://127.0.0.1:9/v1"


def _post(handle, path, payload=None):
    return raw(handle.port, "POST", path, payload or {}, credential=handle.credential())


def _get(handle, path):
    return raw(handle.port, "GET", path, credential=handle.credential())


def _write_secrets(handle, lines):
    handle.context.secrets_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _bsk_service(tmp_path, fake_bsk, fake_llm, *, options=None, name="inst", **cfg):
    handle = start_single(
        tmp_path / name,
        settings=settings(bsk_exec_fn=fake_bsk, llm_opener=fake_llm),
    )
    home = make_bsk_home(tmp_path, name="bsk-home-" + name)
    lines = bsk_secrets_lines(home, **cfg) + llm_secrets_lines(base_url=LLM_BASE)
    _write_secrets(handle, lines)
    return handle, home


def test_bsk_real_run_judges_caches_read_skip_and_redacts(tmp_path) -> None:
    comment_text = "同求推荐，想找靠谱团队做方案"
    fake_bsk = FakeBsk(
        comments=[
            {
                "id": "comment-" + COMMENT_A,
                "content": comment_text,
                "date": recent_date(),
                "author_href": "/user/profile/%s?x=1" % AUTHOR_A,
            }
        ],
        token=TOKEN_MARK,
    )
    fake_llm = FakeLLM(quote="想找靠谱团队做方案")
    handle, home = _bsk_service(tmp_path, fake_bsk, fake_llm)
    try:
        client = handle.client()
        readiness = client.v1_readiness()
        bsk_view = next(s for s in readiness["sources"] if s["id"] == "bsk")
        assert bsk_view["available"] is True and bsk_view["status"] == "ready"
        assert bsk_view["login_guide"]
        assert bsk_view["limits"]["max_searches_per_round"] == 3
        assert bsk_view["limits"]["max_details_per_round"] == 15
        assert bsk_view["limits"]["max_comments"] == 10
        assert bsk_view["limits"]["min_batch_interval_s"] == 45
        readiness_text = json.dumps(readiness, ensure_ascii=False)
        assert str(home) not in readiness_text
        assert "b-1" not in readiness_text and "scope-1" not in readiness_text
        assert TOKEN_MARK not in readiness_text
        assert "fake-judge-key" not in readiness_text

        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "goal": "设计 方案",
                "options": {"include_comments": True},
            }
        )
        assert started["synthetic"] is False and started["source"] == "bsk"
        assert started["notice"] and "只读" in started["notice"]
        run = wait_run(client, started["run_id"], timeout=15)
        assert run["status"] == "completed", run
        assert run["synthetic"] is False and run["source"] == "bsk"
        counts = run["counts"]
        assert counts["posts_fetched"] == 1 and counts["comments_fetched"] == 1
        assert counts["discovered_total"] >= 1
        assert counts["queries_done"] == 3 and counts["queries_planned"] == 3
        assert counts["model_calls"] >= 1
        assert counts["cache_hits"] == 0
        assert counts["needs_rejudge"] == 0
        assert counts["pending_review"] >= 1
        assert counts["loads_used"] == 4
        assert counts["requests_made"] >= 1
        assert fake_llm.calls >= 1

        leads_response = client.v1_leads()
        leads = leads_response["leads"]
        assert {lead["object_type"] for lead in leads} == {"post", "comment"}
        post_lead = next(lead for lead in leads if lead["object_type"] == "post")
        comment_lead = next(lead for lead in leads if lead["object_type"] == "comment")
        assert post_lead["platform"] == "xiaohongshu"
        assert post_lead["state"] == "pending_review"
        assert post_lead["source_url"] == "https://www.xiaohongshu.com/explore/%s" % NOTE_A
        assert post_lead["parent_source_url"] == ""
        assert post_lead["comment_locator"] is None
        # Fix49: a comment stays an independent lead but never borrows the
        # parent post URL as its own openable link; the parent URL is context
        # only and the comment is located by parent id + comment id.
        expected_comment_stable = "%s:%s" % (NOTE_A, COMMENT_A)
        assert comment_lead["source_url"] == ""
        assert comment_lead["parent_source_url"] == post_lead["source_url"]
        assert comment_lead["stable_source_id"] == expected_comment_stable
        assert comment_lead["parent_stable_source_id"] == NOTE_A
        assert comment_lead["comment_locator"] == {
            "parent_stable_source_id": NOTE_A,
            "comment_id": COMMENT_A,
            "stable_source_id": expected_comment_stable,
        }
        assert comment_lead["text"] == comment_text
        assert post_lead["claims"]["claims"]
        assert post_lead["content_revision"]
        leads_text = json.dumps(leads_response, ensure_ascii=False)
        assert TOKEN_MARK not in leads_text
        assert str(home) not in leads_text
        assert "fake-judge-key" not in leads_text
        run_text = json.dumps(client.v1_run(started["run_id"]), ensure_ascii=False)
        assert TOKEN_MARK not in run_text and "fake-judge-key" not in run_text

        # Second run after the persisted 45s batch interval: the read
        # ledger skips the detail with no extra detail CLI call or model cost.
        rewind_bsk_batch_clock(handle)
        before_commands = list(fake_bsk.calls)
        second = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "task_id": post_lead["task_id"],
                "options": {"include_comments": True},
            }
        )
        second_run = wait_run(client, second["run_id"], timeout=15)
        assert second_run["status"] == "completed"
        assert second_run["counts"]["skipped_reads"] == 1
        assert second_run["counts"]["early_stopped"] is True
        assert second_run["counts"]["model_calls"] == 0
        new_commands = [c["argv"][0] for c in fake_bsk.calls[len(before_commands) :]]
        assert "click" not in new_commands
        assert "sync" in new_commands
        assert fake_bsk.commands().count("open") == 1  # session reused via sync/navigate
    finally:
        handle.stop()


def test_bsk_human_signal_walls_immediately_and_ordinary_env_two_strikes(tmp_path) -> None:
    fake_bsk = FakeBsk(human_on={"open": "登录后查看"})
    fake_llm = FakeLLM()
    handle, _ = _bsk_service(tmp_path, fake_bsk, fake_llm)
    try:
        client = handle.client()
        started = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        run = wait_run(client, started["run_id"], timeout=10)
        assert run["status"] == "failed" and run["stage"] == "circuit_open"
        assert "human_required" in (run["error"] or "")
        assert "login_required" in (run["error"] or "")
        assert run["counts"]["circuit_open"] is True
        assert RiskGuard(handle.context).walled() is True
        readiness = client.v1_readiness()
        assert readiness["risk"]["walled"] is True
        assert "login_required" in (readiness["risk"]["wall_reason"] or "")
        bsk_view = next(s for s in readiness["sources"] if s["id"] == "bsk")
        assert bsk_view["available"] is False and bsk_view["status"] == "risk_wall"
        calls_before = len(fake_bsk.calls)
        status, answer = _post(
            handle,
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"},
        )
        assert status == 409 and answer["error"] == "risk_blocked"
        assert "login_required" in answer["detail"]
        assert len(fake_bsk.calls) == calls_before

        status, answer = _post(handle, "/api/v1/risk/resume", {"actor": "human"})
        assert status == 200 and answer["changed"] is True
        assert answer["risk"]["walled"] is False
        assert RiskGuard(handle.context).walled() is False
        # Batch clock is intentionally preserved: the next real batch must wait.
        rewind_bsk_batch_clock(handle)
        fake_bsk.human_on = {}
        second = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        second_run = wait_run(client, second["run_id"], timeout=10)
        assert second_run["status"] == "completed"
    finally:
        handle.stop()

    # Ordinary environment errors: one strike fails, the second walls.
    context = tmp_path / "env"
    fake_env = FakeBsk(fail_env_on={"open": "synthetic env failure"})
    fake_llm2 = FakeLLM()
    handle2, _ = _bsk_service(
        context,
        fake_env,
        fake_llm2,
        max_total_loads=10,
        extra=["DEEPSALE_BSK_COOLDOWN_S=0"],
    )
    try:
        client = handle2.client()
        first = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        first_run = wait_run(client, first["run_id"], timeout=10)
        assert first_run["status"] == "failed" and first_run["stage"] == "failed"
        assert first_run["error"].startswith("environment_error:")
        assert RiskGuard(handle2.context).walled() is False
        rewind_bsk_batch_clock(handle2)
        second = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        second_run = wait_run(client, second["run_id"], timeout=10)
        assert second_run["status"] == "failed" and second_run["stage"] == "circuit_open"
        assert second_run["counts"]["circuit_open"] is True
        assert RiskGuard(handle2.context).walled() is True
        status, answer = _post(handle2, "/api/v1/risk/resume", {"actor": "human"})
        assert status == 200 and answer["risk"]["walled"] is False
        fake_env.fail_env_on = {}
        rewind_bsk_batch_clock(handle2)
        third = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        third_run = wait_run(client, third["run_id"], timeout=10)
        assert third_run["status"] == "completed"
    finally:
        handle2.stop()


def test_risk_wall_blocks_all_sources_and_human_resume_preserves_quotas_and_counts(
    tmp_path,
) -> None:
    fake_bsk = FakeBsk()
    fake_llm = FakeLLM(quote="想找靠谱团队做方案")
    fake_transport = FakeTikHub(comments_per_note=1)
    handle = start_single(
        tmp_path / "inst",
        settings=settings(
            bsk_exec_fn=fake_bsk,
            llm_opener=fake_llm,
            tikhub_transport=fake_transport,
        ),
    )
    try:
        home = make_bsk_home(tmp_path)
        _write_secrets(
            handle,
            bsk_secrets_lines(home, max_total_loads=10)
            + llm_secrets_lines(base_url=LLM_BASE)
            + ["DEEPSALE_TIKHUB_API_KEY=" + FAKE_KEY],
        )
        status_code, configured = _post(
            handle,
            "/api/v1/settings/sources",
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget_usd": 0.42,
            },
        )
        assert status_code == 200 and configured["available"] is True

        client = handle.client()
        started = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        run = wait_run(client, started["run_id"], timeout=15)
        assert run["status"] == "completed", run
        assert run["counts"]["loads_used"] == 4

        gate = EgressGate(handle.context)
        reservation = gate.budget.reserve(5)
        gate.budget.settle(reservation)
        assert gate.budget.snapshot()["spent"] == 5

        # Two consecutive BSK environment errors trip the shared risk wall.
        env_guard = EnvironmentGuard(handle.context)
        env_guard.record_environment_error("bsk_cli_exit")
        tripped = env_guard.record_environment_error("bsk_cli_exit")
        assert tripped["tripped"] is True
        risk = RiskGuard(handle.context).status()
        assert risk["wall"] is True and risk["walled"] is True
        assert risk["blocked_reason"] == "wall"
        assert risk["can_resume"] is True
        assert "environment_error:bsk_cli_exit" in (risk["wall_reason"] or "")
        rounds_today = risk["rounds_today"]
        risk_hits = risk["risk_hits"]

        readiness = client.v1_readiness()
        assert readiness["risk"]["wall"] is True
        assert "environment_error:bsk_cli_exit" in (
            readiness["risk"]["wall_reason"] or ""
        )
        bsk_view = next(s for s in readiness["sources"] if s["id"] == "bsk")
        assert bsk_view["available"] is False and bsk_view["status"] == "risk_wall"
        assert bsk_view["limits"]["loads_used"] == 4
        tikhub_view = next(
            s for s in readiness["sources"] if s["id"] == "tikhub"
        )
        # Backend keeps per-source readiness; the shared wall is enforced on
        # /runs and rendered uniformly by the client from readiness.risk.wall.
        assert tikhub_view["available"] is True and tikhub_view["status"] == "ready"
        assert tikhub_view["budget"]["spent_cents"] == 5

        # Every capture source is blocked conservatively by the shared wall.
        for source in ("sample", "bsk", "tikhub"):
            calls_before = len(fake_bsk.calls) + len(fake_transport.calls)
            status_code, answer = _post(
                handle,
                "/api/v1/runs",
                {"pack": {"name": "design", "version": "1.0.0"}, "source": source},
            )
            assert status_code == 409, (source, answer)
            assert answer["error"] == "risk_blocked"
            assert "wall: environment_error:bsk_cli_exit" == answer["detail"]
            assert len(fake_bsk.calls) + len(fake_transport.calls) == calls_before

        # Non-human actors cannot resume and leave the wall intact.
        for payload in ({}, {"actor": "agent"}, {"actor": "model"}):
            status_code, answer = _post(handle, "/api/v1/risk/resume", payload)
            assert status_code == 403 and answer["error"] == "unauthorized_actor"
            assert RiskGuard(handle.context).walled() is True

        status_code, answer = _post(
            handle, "/api/v1/risk/resume", {"actor": "human"}
        )
        assert status_code == 200 and answer["ok"] is True
        assert answer["changed"] is True
        assert answer["risk"]["wall"] is False
        assert answer["risk"]["walled"] is False
        assert answer["risk"]["blocked_reason"] != "wall"
        for term in ("已用额度", "当日计数", "累计命中", "加载计数"):
            assert term in answer["notice"], answer["notice"]
        assert RiskGuard(handle.context).walled() is False
        env_status = EnvironmentGuard(handle.context).status()
        assert env_status["streak"] == 0
        assert env_status["cooldown_remaining_s"] == 0

        after = client.v1_readiness()
        assert after["risk"]["rounds_today"] == rounds_today
        assert after["risk"]["risk_hits"] == risk_hits
        bsk_after = next(s for s in after["sources"] if s["id"] == "bsk")
        assert bsk_after["limits"]["loads_used"] == 4
        assert bsk_after["status"] != "risk_wall"
        tikhub_after = next(
            s for s in after["sources"] if s["id"] == "tikhub"
        )
        assert tikhub_after["available"] is True
        assert tikhub_after["budget"]["spent_cents"] == 5
        assert tikhub_after["budget"]["available_cents"] == 37

        status_code, again = _post(
            handle, "/api/v1/risk/resume", {"actor": "human"}
        )
        assert status_code == 200 and again["changed"] is False
        assert "已用额度" in again["notice"]
        final = client.v1_readiness()
        assert final["risk"]["rounds_today"] == rounds_today
        assert final["risk"]["risk_hits"] == risk_hits
    finally:
        handle.stop()


def test_bsk_status_exit_two_surfaces_safe_daemon_detail_without_raw_payload(
    tmp_path,
) -> None:
    class StatusDaemonDownBsk(FakeBsk):
        def __call__(self, argv, env, timeout, creationflags, cwd):
            if len(argv) > 1 and argv[1] == "status":
                return FakeCompleted(
                    2,
                    json.dumps(
                        {
                            "code": None,
                            "message": (
                                "ensure daemon is running: automatic daemon "
                                "startup is disabled (BSK_AUTO_START=0); "
                                "synthetic-marker SECRET_PATH SECRET_TOKEN"
                            ),
                            "hint": "SECRET_HINT https://example.invalid/x",
                            "exit_code": 2,
                        }
                    ),
                    "",
                )
            return super().__call__(argv, env, timeout, creationflags, cwd)

    fake = StatusDaemonDownBsk()
    handle, home = _bsk_service(tmp_path, fake, FakeLLM())
    try:
        client = handle.client()
        started = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        run = wait_run(client, started["run_id"], timeout=10)
        assert run["status"] == "failed" and run["stage"] == "failed"
        assert run["error"] == (
            "environment_error: bsk_cli_exit "
            "[command=status exit=2 detail=daemon_not_running]"
        )
        text = json.dumps(run, ensure_ascii=False)
        for forbidden in (
            "SECRET_TOKEN",
            "SECRET_HINT",
            "SECRET_PATH",
            "example.invalid",
            "automatic daemon startup is disabled",
            str(home),
        ):
            assert forbidden not in text
    finally:
        handle.stop()


def test_real_run_manual_stop_prevents_new_requests_and_http_stays_responsive(tmp_path) -> None:
    fake_bsk = FakeBsk(delay_on={"read": 0.35})
    fake_llm = FakeLLM()
    handle, _ = _bsk_service(tmp_path, fake_bsk, fake_llm)
    try:
        client = handle.client()
        started = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        run_id = started["run_id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if any(call["argv"][0] == "read" for call in fake_bsk.calls):
                break
            time.sleep(0.01)
        assert any(call["argv"][0] == "read" for call in fake_bsk.calls)

        # Slow read I/O must not hold the HTTP/SQLite lock.
        began = time.monotonic()
        status_code, status_body = _get(handle, "/api/v1/status")
        assert status_code == 200 and status_body["ok"] is True
        assert time.monotonic() - began < 0.25
        began = time.monotonic()
        status_code, stop_body = _post(
            handle, "/api/v1/runs/%s/stop" % run_id, {}
        )
        assert status_code == 200 and stop_body["ok"] is True
        assert time.monotonic() - began < 0.25

        run = wait_run(client, run_id, timeout=10)
        assert run["status"] in ("stopped", "completed")
        if run["status"] == "stopped":
            assert run["stage"] == "stopped"
        # After the stop request has been served, no new CLI request is issued.
        seen_after_stop = len(fake_bsk.calls)
        time.sleep(0.15)
        assert len(fake_bsk.calls) == seen_after_stop
        assert fake_bsk.commands().count("open") <= 1
    finally:
        handle.stop()


def test_tikhub_paid_gate_api_validation_and_sample_cost_isolation(tmp_path) -> None:
    fake_transport = FakeTikHub(comments_per_note=1)
    fake_llm = FakeLLM()
    handle = start_single(
        tmp_path / "inst",
        settings=settings(tikhub_transport=fake_transport, llm_opener=fake_llm),
    )
    try:
        client = handle.client()
        _write_secrets(handle, llm_secrets_lines(base_url=LLM_BASE))
        readiness = client.v1_readiness()
        tikhub_view = next(s for s in readiness["sources"] if s["id"] == "tikhub")
        assert tikhub_view["available"] is False and tikhub_view["enabled"] is False
        assert tikhub_view["status"] == "disabled" and tikhub_view["configured"] is False

        # Default closed: asking for the paid source is refused with no request.
        status, answer = _post(
            handle,
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "tikhub"},
        )
        assert status == 400 and answer["error"] == "source_not_available"
        assert fake_transport.calls == []

        # Sample run and connectivity probe never charge or call the paid line.
        sample = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"}
        )
        assert wait_run(client, sample["run_id"])["status"] == "completed"
        probe = client.v1_test_llm({"actor": "human"})
        assert probe["ok"] is True
        assert fake_transport.calls == []
        assert EgressGate(handle.context).budget.snapshot()["spent"] == 0

        # Permission/confirmation/budget validation writes nothing.
        for payload, code, status_code in (
            ({"source": "tikhub", "enabled": True, "budget_usd": 0.42}, "unauthorized_actor", 403),
            ({"actor": "human", "source": "tikhub", "enabled": True, "budget_usd": 0.42}, "confirmation_required", 403),
            ({"actor": "human", "confirm": True, "source": "other", "enabled": True, "budget_usd": 0.42}, "source_not_configurable", 400),
            ({"actor": "human", "confirm": True, "source": "tikhub", "enabled": True}, "budget_required", 400),
            ({"actor": "human", "confirm": True, "source": "tikhub", "enabled": True, "budget_usd": -1}, "invalid_budget_usd", 400),
            ({"actor": "human", "confirm": True, "source": "tikhub", "enabled": True, "budget_usd": "0.005"}, "budget_precision_invalid", 400),
            ({"actor": "human", "confirm": True, "source": "tikhub", "enabled": True, "budget": True}, "invalid_budget", 400),
        ):
            status_code_actual, answer = _post(handle, "/api/v1/settings/sources", payload)
            assert status_code_actual == status_code, (payload, answer)
            assert answer["error"] == code, (payload, answer)
        assert EgressGate(handle.context).is_open() is False
        assert EgressGate(handle.context).budget.snapshot()["budget"] == 0

        # Enabling still needs credentials; opening without key is truthful.
        status_code, answer = _post(
            handle,
            "/api/v1/settings/sources",
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget_usd": 0.42,
            },
        )
        assert status_code == 200 and answer["enabled"] is True
        assert answer["available"] is False and answer["status"] == "credential_missing"
        assert answer["budget"]["budget_cents"] == 42
        assert "fake-judge-key" not in json.dumps(answer)
        assert EgressGate(handle.context).budget.snapshot()["budget"] == 42

        status_code, answer = _post(
            handle,
            "/api/v1/settings/sources",
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": False,
            },
        )
        assert status_code == 200 and answer["enabled"] is False
        _write_secrets(
            handle,
            llm_secrets_lines(base_url=LLM_BASE)
            + ["DEEPSALE_TIKHUB_API_KEY=" + FAKE_KEY],
        )
        status_code, answer = _post(
            handle,
            "/api/v1/settings/sources",
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget_usd": 0.42,
            },
        )
        assert status_code == 200 and answer["available"] is True
        assert answer["budget"]["budget_cents"] == 42
        assert FAKE_KEY not in json.dumps(answer)
        readiness_text = json.dumps(client.v1_readiness(), ensure_ascii=False)
        assert FAKE_KEY not in readiness_text

        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "options": {"include_comments": True},
            }
        )
        assert started["synthetic"] is False and started["source"] == "tikhub"
        run = wait_run(client, started["run_id"], timeout=15)
        assert run["status"] == "completed", run
        counts = run["counts"]
        assert counts["billable_requests"] == 3 and counts["cost_cents"] == 3
        assert counts["requests_made"] == 3
        assert counts["posts_fetched"] == 1 and counts["comments_fetched"] == 1
        assert len(fake_transport.calls) == 3
        assert EgressGate(handle.context).budget.snapshot()["spent"] == 3
        assert FAKE_KEY not in json.dumps(client.v1_run(started["run_id"]), ensure_ascii=False)

        # Closing the gate stops paid runs without touching the sample source.
        _post(
            handle,
            "/api/v1/settings/sources",
            {"actor": "human", "confirm": True, "source": "tikhub", "enabled": False},
        )
        calls_before = len(fake_transport.calls)
        status, answer = _post(
            handle,
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "tikhub"},
        )
        assert status == 400 and answer["error"] == "source_not_available"
        assert len(fake_transport.calls) == calls_before
        sample2 = client.v1_start_run(
            {"pack": {"name": "travel", "version": "1.0.0"}, "source": "sample"}
        )
        assert wait_run(client, sample2["run_id"])["status"] == "completed"
        assert EgressGate(handle.context).budget.snapshot()["spent"] == 3
    finally:
        handle.stop()


def test_real_judge_timeout_rejudge_cross_source_dedupe_and_cache(tmp_path) -> None:
    fake_transport = FakeTikHub(note_ids=[NOTE_A], comments_per_note=0)
    fake_llm = FakeLLM(quote="想找靠谱团队做方案", timeout_times=10)
    fake_bsk = FakeBsk(note_id=NOTE_A)
    handle = start_single(
        tmp_path / "inst",
        settings=settings(
            tikhub_transport=fake_transport,
            llm_opener=fake_llm,
            bsk_exec_fn=fake_bsk,
        ),
    )
    try:
        client = handle.client()
        _write_secrets(
            handle,
            llm_secrets_lines(base_url=LLM_BASE)
            + ["DEEPSALE_TIKHUB_API_KEY=" + FAKE_KEY],
        )
        status, answer = _post(
            handle,
            "/api/v1/settings/sources",
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget_usd": 0.42,
            },
        )
        assert status == 200 and answer["available"] is True

        task_id = "task-2b-same"
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "task_id": task_id,
                "options": {"include_comments": False},
            }
        )
        run = wait_run(client, started["run_id"], timeout=15)
        assert run["status"] == "completed", run
        assert run["counts"]["needs_rejudge"] == 1
        assert run["counts"]["technical_failures"] == 1
        assert run["counts"]["billable_requests"] == 2

        queue = client.v1_rejudge_queue()
        assert queue["count"] == 1
        item = queue["queue"][0]
        assert item["judge_version"].startswith("llm:")
        assert item["failure_count"] == 1
        assert item["last_failure_at"] and item["next_retry_at"]
        assert item["error_code"]

        lead = client.v1_leads()["leads"][0]
        assert lead["state"] == "needs_rejudge"
        assert lead["decision_actor"] is None
        assert lead["failure_count"] == 1 and lead["next_retry_at"]
        assert lead["error_code"]

        status, answer = _post(
            handle,
            "/api/v1/rejudge/run",
            {"actor": "human", "replies": {"object": "fake"}},
        )
        assert status == 400 and answer["error"] == "replies_not_allowed_for_real_judge"
        assert fake_llm.calls == 2  # two bounded transport attempts in the run

        fake_llm.timeout_times = 0
        status, answer = _post(handle, "/api/v1/rejudge/run", {"actor": "human"})
        assert status == 200 and answer["processed"] == 1
        assert answer["results"][0]["status"] == "rewritten"
        assert answer["model_calls"] == 1
        refreshed = client.v1_leads()["leads"][0]
        assert refreshed["state"] == "pending_review"
        assert client.v1_rejudge_queue()["count"] == 0

        # Free BSK source sees the same post under the same task: cross-source
        # dedupe keeps one lead, and the admission cache avoids a model call.
        home = make_bsk_home(tmp_path, name="bsk-home")
        _write_secrets(
            handle,
            bsk_secrets_lines(home)
            + llm_secrets_lines(base_url=LLM_BASE)
            + ["DEEPSALE_TIKHUB_API_KEY=" + FAKE_KEY],
        )
        model_calls_before = fake_llm.calls
        bsk_run = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "task_id": task_id,
                "options": {"include_comments": False},
            }
        )
        bsk_done = wait_run(client, bsk_run["run_id"], timeout=15)
        assert bsk_done["status"] == "completed", bsk_done
        assert bsk_done["counts"]["model_calls"] == 0
        assert bsk_done["counts"]["cache_hits"] >= 1
        assert fake_llm.calls == model_calls_before
        leads = client.v1_leads()["leads"]
        assert len(leads) == 1
        assert scalar(handle, "SELECT COUNT(*) FROM sources") == 1
        assert EgressGate(handle.context).budget.snapshot()["spent"] == 2
    finally:
        handle.stop()


def test_settings_test_llm_workspace_only_and_query_plan_route_auth(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSALE_LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("DEEPSALE_LLM_API_KEY", "fake-env-key-0000")
    monkeypatch.setenv("DEEPSALE_LLM_MODEL", "env-model")
    fake_llm = FakeLLM()
    handle = start_single(tmp_path / "inst", settings=settings(llm_opener=fake_llm))
    try:
        client = handle.client()
        readiness = client.v1_readiness()
        assert readiness["judge"]["real_model_configured"] is False
        assert readiness["judge"]["real_model_ready"] is False
        status, answer = _post(handle, "/api/v1/settings/test-llm", {})
        assert status == 400 and answer["error"] == "llm_not_configured"
        assert fake_llm.calls == 0

        _write_secrets(handle, llm_secrets_lines(base_url=LLM_BASE))
        result = client.v1_test_llm({"actor": "human"})
        assert result["ok"] is True and result["configured"] is True
        assert result["reachable"] is True and result["error_code"] is None
        assert isinstance(result["latency_ms"], int)
        text = json.dumps(result, ensure_ascii=False)
        assert "fake-judge-key" not in text and LLM_BASE not in text
        assert client.v1_readiness()["judge"]["real_model_ready"] is True

        fake_llm.status = 401
        denied = client.v1_test_llm({"actor": "human"})
        assert denied["ok"] is False and denied["error_code"] == "http_401"
        assert denied["reachable"] is True
        fake_llm.status = 200
        fake_llm.error_payload = {"error": {"message": "synthetic"}}
        api_error = client.v1_test_llm({"actor": "human"})
        assert api_error["ok"] is False and api_error["error_code"] == "api_error"
        fake_llm.error_payload = None

        # New read route requires the instance token as well.
        status_no_token, _ = raw(handle.port, "GET", "/api/v1/query-plan?pack=design")
        assert status_no_token == 401
        plan = client.v1_query_plan(pack="design", goal="品牌VI 求推荐", city="上海")
        assert plan["ok"] is True and plan["plan"]["pack"]["name"] == "design"
        assert plan["plan"]["queries"] and plan["plan"]["early_stop"]
        status_bad, answer_bad = _get(handle, "/api/v1/query-plan?pack=design&evil=1")
        assert status_bad == 400 and answer_bad["error"] == "field_not_allowed"
    finally:
        handle.stop()


def test_agency_workspaces_isolate_sources_budgets_and_usage(tmp_path) -> None:
    root = tmp_path / "agency"
    fake_alpha = FakeBsk()
    fake_llm_alpha = FakeLLM()
    alpha = start_agency(
        root,
        "client_alpha",
        settings=settings(bsk_exec_fn=fake_alpha, llm_opener=fake_llm_alpha),
    )
    fake_transport_alpha = FakeTikHub()
    beta = start_agency(
        root,
        "client_beta",
        settings=settings(tikhub_transport=fake_transport_alpha, llm_opener=FakeLLM()),
    )
    try:
        home_alpha = make_bsk_home(tmp_path, name="bsk-alpha")
        _write_secrets(
            alpha,
            bsk_secrets_lines(home_alpha)
            + llm_secrets_lines(base_url=LLM_BASE)
            + ["DEEPSALE_TIKHUB_API_KEY=" + FAKE_KEY],
        )
        _write_secrets(beta, llm_secrets_lines(base_url=LLM_BASE))
        status, answer = _post(
            alpha,
            "/api/v1/settings/sources",
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget": 42,
            },
        )
        assert status == 200 and answer["enabled"] is True
        assert EgressGate(alpha.context).budget.snapshot()["budget"] == 42
        assert EgressGate(beta.context).budget.snapshot()["budget"] == 0
        assert EgressGate(beta.context).is_open() is False

        beta_client = beta.client()
        beta_readiness = beta_client.v1_readiness()
        beta_bsk = next(s for s in beta_readiness["sources"] if s["id"] == "bsk")
        beta_tikhub = next(s for s in beta_readiness["sources"] if s["id"] == "tikhub")
        assert beta_bsk["available"] is False and beta_tikhub["available"] is False
        status, answer = _post(
            beta,
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "tikhub"},
        )
        assert status == 400 and answer["error"] == "source_not_available"
        assert fake_transport_alpha.calls == []

        alpha_client = alpha.client()
        started = alpha_client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        run = wait_run(alpha_client, started["run_id"], timeout=15)
        assert run["status"] == "completed"
        assert fake_alpha.commands()
        assert fake_transport_alpha.calls == []  # BSK run never touches paid line
        assert EgressGate(alpha.context).budget.snapshot()["spent"] == 0
        assert scalar(alpha, "SELECT COUNT(*) FROM leads") >= 1
        beta_client.v1_runs()
        beta_client.v1_leads()
        assert scalar(beta, "SELECT COUNT(*) FROM leads") == 0
        assert not (beta.context.base_dir / "run" / "bsk_usage.json").exists()
    finally:
        alpha.stop()
        beta.stop()


def test_verify_lead_endpoint_uses_free_line_only_and_fails_closed(tmp_path) -> None:
    fake_bsk = FakeBsk()
    fake_transport = FakeTikHub()
    fake_llm = FakeLLM()
    handle = start_single(
        tmp_path / "inst",
        settings=settings(
            bsk_exec_fn=fake_bsk,
            tikhub_transport=fake_transport,
            llm_opener=fake_llm,
        ),
    )
    try:
        home = make_bsk_home(tmp_path, name="bsk-verify")
        _write_secrets(
            handle,
            bsk_secrets_lines(home)
            + llm_secrets_lines(base_url=LLM_BASE)
            + ["DEEPSALE_TIKHUB_API_KEY=" + FAKE_KEY],
        )
        client = handle.client()
        started = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        run = wait_run(client, started["run_id"], timeout=15)
        assert run["status"] == "completed"
        post_lead = next(
            lead for lead in client.v1_leads()["leads"] if lead["object_type"] == "post"
        )
        code = post_lead["lead_code"]
        loads_before = len(
            [c for c in fake_bsk.calls if c["argv"][0] in ("open", "navigate", "click")]
        )
        live = client.v1_verify_lead(code, {})
        assert live["ok"] is True and live["allowed"] is True
        assert live["verification"]["status"] == "live"
        assert live["verification"]["source"] == "bsk-readonly"
        assert fake_transport.calls == []
        assert (
            len([c for c in fake_bsk.calls if c["argv"][0] in ("open", "navigate", "click")])
            > loads_before
        )

        fake_bsk.body = "内容已经变化，不再匹配原帖"
        changed = client.v1_verify_lead(code, {})
        assert changed["allowed"] is False
        assert changed["verification"]["status"] == "changed"
        assert changed["verification"]["reason"] == "content_changed"
        assert fake_transport.calls == []

        fake_bsk.body = "内容已过期"
        expired = client.v1_verify_lead(code, {})
        assert expired["allowed"] is False
        assert expired["verification"]["status"] == "expired"
        assert fake_transport.calls == []

        status, answer = _post(
            handle, "/api/v1/leads/%s/verify" % code, {"extra": "not-allowed"}
        )
        assert status == 400 and answer["error"] == "field_not_allowed"
    finally:
        handle.stop()

    # A sample-platform lead is not applicable; a real xiaohongshu lead with
    # no free-line configuration is unconfirmed and never falls back to paid.
    fallback_transport = FakeTikHub()
    handle2 = start_single(
        tmp_path / "other-inst",
        settings=settings(
            tikhub_transport=fallback_transport, llm_opener=FakeLLM()
        ),
    )
    try:
        client = handle2.client()
        _write_secrets(
            handle2,
            llm_secrets_lines(base_url=LLM_BASE)
            + ["DEEPSALE_TIKHUB_API_KEY=" + FAKE_KEY],
        )
        sample = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"}
        )
        assert wait_run(client, sample["run_id"], timeout=15)["status"] == "completed"
        lead = client.v1_leads()["leads"][0]
        answer = client.v1_verify_lead(lead["lead_code"], {})
        assert answer["allowed"] is False
        assert answer["verification"]["status"] in ("unconfirmed", "not_applicable")
        assert fallback_transport.calls == []
        status, _ = _post(
            handle2,
            "/api/v1/settings/sources",
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget": 2,
            },
        )
        assert status == 200
        paid = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "tikhub",
                "options": {"include_comments": False},
            }
        )
        assert wait_run(client, paid["run_id"], timeout=15)["status"] == "completed"
        real_lead = next(
            item
            for item in client.v1_leads()["leads"]
            if item["object_type"] == "post"
            and item["task_id"] != lead["task_id"]
        )
        paid_calls = len(fallback_transport.calls)
        unconfirmed = client.v1_verify_lead(real_lead["lead_code"], {})
        assert unconfirmed["allowed"] is False
        assert unconfirmed["verification"]["status"] == "unconfirmed"
        assert str(unconfirmed["verification"]["reason"]).startswith("missing:")
        assert len(fallback_transport.calls) == paid_calls
    finally:
        handle2.stop()


def test_real_run_restart_reconciles_outstanding_paid_reservation(tmp_path) -> None:
    root = tmp_path / "inst"
    handle = start_single(root, settings=settings(llm_opener=FakeLLM()))
    try:
        gate = EgressGate(handle.context)
        gate.budget.set_budget(5)
        gate.open()
        gate.budget.reserve(2)
        assert gate.budget.snapshot()["reserved"] == 2
    finally:
        handle.stop()
    restarted = start_single(root, settings=settings(llm_opener=FakeLLM()))
    try:
        snapshot = EgressGate(restarted.context).budget.snapshot()
        assert snapshot == {"budget": 5, "reserved": 0, "spent": 2, "available": 3}
        readiness = restarted.client().v1_readiness()
        tikhub_view = next(s for s in readiness["sources"] if s["id"] == "tikhub")
        assert tikhub_view["budget"]["spent_cents"] == 2
        assert tikhub_view["budget"]["available_cents"] == 3
    finally:
        restarted.stop()


def test_bsk_zero_output_batch_cooldown_and_load_cap_status(tmp_path) -> None:
    fake_bsk = FakeBsk(search_links=[])
    fake_llm = FakeLLM()
    handle, _ = _bsk_service(
        tmp_path, fake_bsk, fake_llm, max_total_loads=2
    )
    try:
        client = handle.client()
        started = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        run = wait_run(client, started["run_id"], timeout=10)
        assert run["status"] == "completed"
        assert run["counts"]["empty_searches"] == 1
        assert run["counts"]["early_stopped"] is True
        assert run["counts"]["loads_used"] == 1
        assert run["counts"]["details_made"] == 0
        commands = fake_bsk.commands()
        assert commands[:3] == ["status", "sync", "open"]
        assert commands.count("open") == 1
        assert "click" not in commands and "read" not in commands
        assert commands.count("sync") <= 1 + 2
        calls_before = len(fake_bsk.calls)
        status, answer = _post(
            handle,
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"},
        )
        assert status == 400 and answer["error"] == "source_not_available"
        assert answer["detail"] == "batch_cooldown"
        assert len(fake_bsk.calls) == calls_before

        rewind_bsk_batch_clock(handle)
        second = client.v1_start_run(
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}
        )
        second_run = wait_run(client, second["run_id"], timeout=10)
        assert second_run["status"] == "completed"
        assert second_run["counts"]["loads_used"] == 2
        calls_before = len(fake_bsk.calls)
        status, answer = _post(
            handle,
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"},
        )
        assert status == 400 and answer["error"] == "source_not_available"
        assert answer["detail"] == "load_limit_reached"
        assert len(fake_bsk.calls) == calls_before
        readiness = client.v1_readiness()
        bsk_view = next(s for s in readiness["sources"] if s["id"] == "bsk")
        assert bsk_view["available"] is False
        assert bsk_view["status"] == "load_cap_reached"
    finally:
        handle.stop()


def test_real_judge_material_fields_fabricated_quote_queue_and_manual_rejudge(
    tmp_path,
) -> None:
    fake_llm = FakeLLM(quote="正文中不存在的伪造引用")
    fake_bsk = FakeBsk()
    handle, _ = _bsk_service(tmp_path, fake_bsk, fake_llm)
    try:
        client = handle.client()
        started = client.v1_start_run(
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "bsk",
                "options": {"include_comments": False},
            }
        )
        run = wait_run(client, started["run_id"], timeout=15)
        assert run["status"] == "completed", run
        counts = run["counts"]
        assert counts["needs_rejudge"] == 1
        assert counts["technical_failures"] >= 1
        assert counts["pending_review"] == 0
        assert counts["rejected"] == 0
        assert counts["judged_total"] == 1
        assert fake_llm.calls == 1

        lead = client.v1_leads()["leads"][0]
        assert lead["state"] == "needs_rejudge"
        assert lead["decision_actor"] is None
        assert lead["error_code"] == "MATERIAL_UNVERIFIABLE"
        assert lead["failure_count"] == 1
        assert lead["next_retry_at"]
        assert not lead.get("claims") or not lead["claims"].get("claims")

        queue = client.v1_rejudge_queue()
        assert queue["count"] == 1
        item = queue["queue"][0]
        assert item["error_code"] == "MATERIAL_UNVERIFIABLE"
        assert item["failure_count"] == 1
        assert item["judge_version"].startswith("llm:")

        status, answer = _post(
            handle,
            "/api/v1/rejudge/run",
            {"actor": "human", "replies": {"object": "forged"}},
        )
        assert status == 400 and answer["error"] == "replies_not_allowed_for_real_judge"
        assert fake_llm.calls == 1

        status, answer = _post(handle, "/api/v1/rejudge/run", {"actor": "human"})
        assert status == 200 and answer["processed"] == 1
        assert answer["results"][0]["status"] != "rewritten"
        assert client.v1_rejudge_queue()["count"] == 1
        assert client.v1_leads()["leads"][0]["failure_count"] >= 2
        calls_before = fake_llm.calls

        fake_llm.quote = "想找靠谱团队做方案"
        status, answer = _post(handle, "/api/v1/rejudge/run", {"actor": "human"})
        assert status == 200 and answer["processed"] == 1
        assert answer["results"][0]["status"] == "rewritten"
        assert answer["model_calls"] == 1
        assert fake_llm.calls == calls_before + 1
        refreshed = client.v1_leads()["leads"][0]
        assert refreshed["state"] == "pending_review"
        assert refreshed["error_code"] is None
        assert refreshed["claims"]["claims"]
        assert "想找靠谱团队做方案" in json.dumps(refreshed, ensure_ascii=False)
        assert "正文中不存在的伪造引用" not in json.dumps(refreshed, ensure_ascii=False)
        assert client.v1_rejudge_queue()["count"] == 0
    finally:
        handle.stop()
