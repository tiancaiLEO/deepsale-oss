"""2B third-review regressions: state ownership, BSK first-conflict walls,
paid identity/comment strictness, cache preflight and first-trial accounting."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import time
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from deepsale import drivers as drivers_module
from deepsale import state as state_module
from deepsale.drivers import xhs_bsk as bsk
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.env_guard import EnvironmentGuard
from deepsale.gates import EgressGate, GateError, RiskGuard, RunGuard
from deepsale.ledger import NoteLedger
from deepsale.workspace import WorkspaceContext, WorkspaceError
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
    web_v3_detail_data,
)

REPO = Path(__file__).resolve().parent.parent


def _bsk_workspace(root, *, interval="0", max_total_loads=10):
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root)
    context.secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(
                home,
                max_total_loads=max_total_loads,
                min_interval=interval,
                extra=["DEEPSALE_TIKHUB_API_KEY=synthetic"],
            )
            + llm_secrets_lines()
        )
        + "\n",
        encoding="utf-8",
    )
    return context, home


def _bsk_driver(context, exec_fn, **kwargs):
    cfg = bsk.BskConfig.from_workspace(context)
    runner = bsk.BskCliRunner(
        context,
        cfg,
        exec_fn=exec_fn,
        clock=lambda: 0.0,
        sleep_fn=lambda seconds: None,
    )
    return bsk.BskDriver(context, cfg, runner=runner, **kwargs)


def _paid_workspace(root, *, budget=10):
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


def _agency_pair(root):
    names = ("client_alpha", "client_beta")
    return [
        WorkspaceContext.open(
            root, mode="agency", client=name, clients=names, create=True
        )
        for name in names
    ]


def _write_agency_secrets(contexts):
    for context in contexts:
        home = make_bsk_home(context.root, name="home-" + context.client)
        context.secrets_path.write_text(
            "\n".join(
                bsk_secrets_lines(home, scope="scope-" + context.client)
                + llm_secrets_lines()
                + ["DEEPSALE_TIKHUB_API_KEY=synthetic"]
            )
            + "\n",
            encoding="utf-8",
        )


def _link_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    os.link(source, target)


# --- P0: every trusted workspace state file enforces physical ownership ----


def test_trusted_state_files_reject_hardlinks_and_preserve_both_sides(tmp_path):
    alpha, beta = _agency_pair(tmp_path / "linked")
    _write_agency_secrets((alpha, beta))
    beta_run = beta.base_dir / "run"
    alpha_run = alpha.base_dir / "run"

    beta_gate = EgressGate(beta)
    beta_gate.budget.set_budget(4)
    beta_gate.open()
    budget_bytes = (beta_run / "budget.json").read_bytes()
    egress_bytes = (beta_run / "egress.json").read_bytes()
    for name in ("budget.json", "egress.json"):
        _link_file(beta_run / name, alpha_run / name)
    alpha_gate = EgressGate(alpha)
    assert alpha_gate.is_open() is False
    assert alpha_gate.budget.snapshot()["available"] == 0
    assert alpha_gate.budget.snapshot()["abnormal"] is True
    with pytest.raises(GateError):
        alpha_gate.outbound_count()
    with pytest.raises(GateError):
        alpha_gate.open()
    transport = FakeTikHub()
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        tikhub.TikHubDriver(alpha, transport=transport).search_notes("本地")
    assert caught.value.reason in ("budget_state_abnormal", "egress_state_abnormal")
    assert transport.calls == []
    assert (beta_run / "budget.json").read_bytes() == budget_bytes
    assert (beta_run / "egress.json").read_bytes() == egress_bytes
    for name in ("budget.json", "egress.json"):
        (alpha_run / name).unlink()
    assert EgressGate(beta).is_open() is True
    assert EgressGate(beta).budget.snapshot() == {
        "budget": 4,
        "reserved": 0,
        "spent": 0,
        "available": 4,
    }

    beta_risk = RiskGuard(beta)
    beta_risk.record_round(datetime.now().astimezone())
    risk_bytes = (beta_run / "risk.json").read_bytes()
    _link_file(beta_run / "risk.json", alpha_run / "risk.json")
    alpha_risk = RiskGuard(alpha)
    risk_view = alpha_risk.status()
    assert risk_view["abnormal"] is True and risk_view["walled"] is True
    assert alpha_risk.can_start_round(datetime.now().astimezone()) is False
    with pytest.raises(GateError):
        alpha_risk.manual_resume(actor="human")
    with pytest.raises(GateError):
        alpha_risk.mark_wall("synthetic")
    assert (beta_run / "risk.json").read_bytes() == risk_bytes
    (alpha_run / "risk.json").unlink()

    beta_env = EnvironmentGuard(beta, cooldown_s=0)
    beta_env.record_environment_error("bsk_timeout")
    env_bytes = (beta_run / "env_guard.json").read_bytes()
    _link_file(beta_run / "env_guard.json", alpha_run / "env_guard.json")
    alpha_env = EnvironmentGuard(alpha, cooldown_s=0)
    assert alpha_env.status()["abnormal"] is True
    with pytest.raises(GateError):
        alpha_env.cooldown_remaining()
    with pytest.raises(GateError):
        alpha_env.record_environment_error("bsk_timeout")
    assert (beta_run / "env_guard.json").read_bytes() == env_bytes
    (alpha_run / "env_guard.json").unlink()

    beta_run_guard = RunGuard(beta)
    beta_run_guard.on_failure("synthetic")
    run_guard_bytes = (beta_run / "run_guard.json").read_bytes()
    _link_file(beta_run / "run_guard.json", alpha_run / "run_guard.json")
    with pytest.raises(WorkspaceError):
        RunGuard(alpha).is_paused()
    assert (beta_run / "run_guard.json").read_bytes() == run_guard_bytes
    (alpha_run / "run_guard.json").unlink()

    moment = datetime.now().astimezone()
    NoteLedger(beta).mark_read("note-a", moment, ttl_s=60)
    notes_bytes = (beta_run / "notes.json").read_bytes()
    _link_file(beta_run / "notes.json", alpha_run / "notes.json")
    with pytest.raises(WorkspaceError):
        NoteLedger(alpha).should_skip("note-a", moment)
    assert (beta_run / "notes.json").read_bytes() == notes_bytes
    (alpha_run / "notes.json").unlink()

    tikhub.ensure_trial_setting(beta)
    trial_bytes = (beta_run / "tikhub_trial.json").read_bytes()
    _link_file(beta_run / "tikhub_trial.json", alpha_run / "tikhub_trial.json")
    with pytest.raises(tikhub.TikHubTrialError) as caught:
        tikhub.read_trial_setting(alpha)
    assert caught.value.reason == "trial_state_abnormal"
    with pytest.raises(tikhub.TikHubTrialError) as caught:
        tikhub.ensure_trial_setting(alpha)
    assert caught.value.reason == "trial_state_abnormal"
    alpha_tikhub_view = tikhub.tikhub_status(alpha)
    assert alpha_tikhub_view["available"] is False
    assert alpha_tikhub_view["status"] == "state_abnormal"
    assert alpha_tikhub_view["reason"] == "trial_state_abnormal"
    assert (beta_run / "tikhub_trial.json").read_bytes() == trial_bytes
    (alpha_run / "tikhub_trial.json").unlink()

    # BSK usage hardlink fails closed before any CLI invocation.
    bsk_alpha, _ = _bsk_workspace(tmp_path / "bsk-alpha")
    bsk_beta, _ = _bsk_workspace(tmp_path / "bsk-beta")
    with _bsk_driver(bsk_beta, FakeBsk()) as driver:
        driver.search_notes("设计")
    beta_usage = bsk_beta.base_dir / "run" / "bsk_usage.json"
    usage_bytes = beta_usage.read_bytes()
    _link_file(beta_usage, bsk_alpha.base_dir / "run" / "bsk_usage.json")
    view = bsk.bsk_status(bsk_alpha)
    assert view["available"] is False and view["status"] == "state_abnormal"
    assert view["reason"] == "usage_state_abnormal"
    fake = FakeBsk()
    with pytest.raises(bsk.BskBlocked) as caught:
        with _bsk_driver(bsk_alpha, fake) as driver:
            driver.search_notes("新批")
    assert caught.value.reason == "usage_state_abnormal"
    assert fake.calls == []
    assert beta_usage.read_bytes() == usage_bytes
    (bsk_alpha.base_dir / "run" / "bsk_usage.json").unlink()

    # Paid cache hardlink is rejected before any transport call or cache write.
    cache_alpha, _ = _paid_workspace(tmp_path / "cache-alpha", budget=5)
    cache_beta, _ = _paid_workspace(tmp_path / "cache-beta", budget=5)
    transport_beta = FakeTikHub()
    beta_driver = tikhub.TikHubDriver(cache_beta, transport=transport_beta)
    beta_driver.bind_task_scope("shared")
    beta_driver.fetch_note(NOTE_A, include_comments=False)
    beta_cache = next(
        (cache_beta.base_dir / "cache" / "tikhub_paid").glob("*.json")
    )
    cache_bytes = beta_cache.read_bytes()
    alpha_cache = cache_alpha.base_dir / "cache" / "tikhub_paid" / beta_cache.name
    _link_file(beta_cache, alpha_cache)
    transport_alpha = FakeTikHub()
    alpha_driver = tikhub.TikHubDriver(cache_alpha, transport=transport_alpha)
    alpha_driver.bind_task_scope("shared")
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        alpha_driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == "cache_state_abnormal"
    assert transport_alpha.calls == []
    assert beta_cache.read_bytes() == cache_bytes
    alpha_cache.unlink()


@pytest.mark.skipif(os.name != "nt", reason="Windows junction directory replacement")
def test_directory_replacement_is_rejected_by_state_guards(tmp_path):
    import _winapi

    alpha, beta = _agency_pair(tmp_path / "junction")
    _write_agency_secrets((alpha, beta))
    beta_gate = EgressGate(beta)
    beta_gate.budget.set_budget(4)
    beta_gate.open()
    alpha_run = alpha.base_dir / "run"
    backup = alpha.base_dir / "run-backup"
    alpha_run.rename(backup)
    _winapi.CreateJunction(str(beta.base_dir / "run"), str(alpha_run))
    try:
        gate = EgressGate(alpha)
        assert gate.is_open() is False
        assert gate.budget.snapshot()["available"] == 0
        assert gate.budget.snapshot()["abnormal"] is True
        view = bsk.bsk_status(alpha)
        assert view["available"] is False
        with pytest.raises(tikhub.TikHubTrialError):
            tikhub.read_trial_setting(alpha)
        fake = FakeTikHub()
        with pytest.raises(tikhub.TikHubBlocked):
            tikhub.TikHubDriver(alpha, transport=fake).search_notes("本地")
        assert fake.calls == []
    finally:
        os.rmdir(alpha_run)
        backup.rename(alpha_run)
    assert EgressGate(alpha).is_open() is False


# --- P0: BSK first explicit conflict walls before any later CLI call -------


def _bsk_injected_case(root, name, mutate):
    context, _ = _bsk_workspace(root / name)
    fake = FakeBsk()

    def replay(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        mutate(argv, payload, fake)
        return fake._ok(payload)

    with pytest.raises(bsk.BskHumanRequired) as caught:
        with _bsk_driver(context, replay) as driver:
            driver.search_notes("离线")
            driver.fetch_note(NOTE_A, include_comments=True)
    assert RiskGuard(context).walled() is True
    return caught.value.reason, fake.commands()


def test_bsk_explicit_wrong_page_identity_walls_first_and_stops(tmp_path):
    def body_once(argv, payload, fake):
        if "body" in argv and sum("body" in call["argv"] for call in fake.calls) == 1:
            payload["page_url"] = "https://www.xiaohongshu.com/search_result/" + NOTE_B
            payload["frame_url"] = payload["page_url"]

    reason, commands = _bsk_injected_case(tmp_path, "other", body_once)
    assert reason == "page_identity_changed"
    assert commands[-1] == "read"
    assert commands.count("click") == 1
    assert commands.count("read") == 3  # search refs(2) + bad body(1)

    def wrong_frame_path(argv, payload, fake):
        if "--ref" in argv:
            payload["frame_url"] = fake.detail_url(NOTE_B)

    reason, commands = _bsk_injected_case(tmp_path, "frame_path", wrong_frame_path)
    assert reason == "page_identity_changed"
    assert "click" not in commands

    def wrong_frame_author(argv, payload, fake):
        if ".author-container a" in argv:
            payload["frame_url"] = fake.search_url()

    reason, commands = _bsk_injected_case(tmp_path, "frame_author", wrong_frame_author)
    assert reason == "page_identity_changed"
    assert commands.count("read") == 4  # refs(2) + body(1) + bad author(1)

    def wrong_open_query(argv, payload, fake):
        if argv[1] == "open":
            payload["url"] = fake.search_url()

    reason, commands = _bsk_injected_case(tmp_path, "open_query", wrong_open_query)
    assert reason == "page_identity_changed"
    assert commands == ["status", "sync", "open"]

    def wrong_search_on_error(argv, payload, fake):
        if "@e316" in argv:
            payload.update(
                page_url=fake.detail_url(NOTE_B),
                frame_url=fake.detail_url(NOTE_B),
                error="ordinary",
            )

    reason, commands = _bsk_injected_case(
        tmp_path, "search_error", wrong_search_on_error
    )
    assert reason == "page_identity_changed"
    assert "click" not in commands

    def err_click_tab(argv, payload, fake):
        if argv[1] == "click":
            payload.update(tab_id=2, error="ordinary")

    reason, commands = _bsk_injected_case(tmp_path, "err_click", err_click_tab)
    assert reason == "session_identity_changed"
    assert commands[-1] == "click"

    def click_ref(argv, payload, fake):
        if argv[1] == "click":
            payload["used_ref"] = "@e999"

    reason, commands = _bsk_injected_case(tmp_path, "click_ref", click_ref)
    assert reason == "click_ref_mismatch"
    assert commands[-1] == "click"

    def body_other(argv, payload, fake):
        if "body" in argv:
            payload["page_url"] = fake.detail_url(NOTE_B)

    reason, commands = _bsk_injected_case(tmp_path, "body_other", body_other)
    assert reason == "page_identity_changed"
    assert commands.count("click") == 1

    def old_body_other_id(argv, payload, fake):
        if "body" in argv:
            payload["page_url"] = "https://www.xiaohongshu.com/search_result/" + NOTE_B
            payload["frame_url"] = payload["page_url"]

    reason, commands = _bsk_injected_case(tmp_path, "old_body", old_body_other_id)
    assert reason == "page_identity_changed"
    assert commands.count("click") == 1


def test_bsk_current_dom_and_search_result_note_url_still_work(tmp_path):
    class SameSiteDetail(FakeBsk):
        def detail_url(self, note_id=None):
            return super().detail_url(note_id).replace("/explore/", "/search_result/")

    context, _ = _bsk_workspace(tmp_path / "same-site")
    fake = SameSiteDetail()
    reader = []

    def replay(argv, *args):
        result = fake(argv, *args)
        if result.returncode:
            return result
        payload = json.loads(result.stdout)
        if argv[1] == "read":
            assert payload["scope"] == "current_dom"
            reader.append(payload)
        return fake._ok(payload)

    with _bsk_driver(context, replay) as driver:
        notes = driver.search_notes("离线")
        fetched = driver.fetch_note(NOTE_A, include_comments=True)
    assert [note["note_id"] for note in notes] == [NOTE_A]
    assert fetched["note"]["note_id"] == NOTE_A
    assert fetched["note"]["title"] == "设计需求"
    assert RiskGuard(context).walled() is False
    assert reader and all(item["scope"] == "current_dom" for item in reader)


# --- P1: paid detail exact identity and strict comment container ----------


def test_paid_detail_and_comments_require_explicit_exact_identity(tmp_path):
    def run_case(name, detail_data=None, comment_data=None, include_comments=False):
        context, gate = _paid_workspace(tmp_path / name, budget=6)

        def handler(path, params, headers, timeout):
            if path == tikhub.DETAIL_PATH:
                return {
                    "status": 200,
                    "json": detail_data,
                    "error": None,
                }
            if path == tikhub.COMMENTS_PATH:
                return {
                    "status": 200,
                    "json": {"code": 200, "data": comment_data},
                    "error": None,
                }
            return FakeTikHub().get(path, params, headers, timeout)

        transport = FakeTikHub(handler=handler)
        driver = tikhub.TikHubDriver(context, transport=transport)
        driver.bind_task_scope(name)
        try:
            result = driver.fetch_note(
                NOTE_A, include_comments=include_comments, comment_limit=4
            )
            return ("accepted", result, transport)
        except tikhub.TikHubRequestError as error:
            return (error.reason, None, transport)

    valid_detail = {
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
                            "title": "A",
                            "desc": "A_BODY",
                            "user": {"user_id": "u"},
                        },
                    }
                ]
            },
        },
    }
    status, result, transport = run_case(
        "own_id_only",
        valid_detail,
    )
    assert status == "accepted" and result["note"]["note_id"] == NOTE_A
    assert result["note"]["body"] == "A_BODY"

    status, _, transport = run_case(
        "echo_only",
        {
            "code": 200,
            "data": {
                "ok": True,
                "status": 0,
                "code": 0,
                "success": True,
                "msg": "success",
                "data": {
                    "params": {"note_id": NOTE_A},
                    "items": [
                        {"title": "anonymous", "desc": "UNKNOWN", "user": {"user_id": "u"}}
                    ],
                },
            },
        },
    )
    assert status == "detail_unparseable" and len(transport.calls) == 1
    # The paid detail attempt is billed; rejection happens before cache/model use.
    status, _, _ = run_case("no_data", {"code": 200, "note_id": NOTE_A, "title": "top", "desc": "top"})
    assert status == "detail_unparseable"

    status, result, _ = run_case(
        "embedded_other",
        valid_detail,
        {"comments": [], "items": [{"id": COMMENT_B, "content": "unrelated"}]},
        include_comments=True,
    )
    assert status == "accepted" and result["comments"] == []

    status, _, _ = run_case(
        "bad_items",
        valid_detail,
        {"comments": [{"id": COMMENT_A, "payload": 123}]},
        include_comments=True,
    )
    assert status == "comment_unparseable"

    status, _, _ = run_case(
        "mixed_comment_id",
        valid_detail,
        {"comments": [{"comment_id": COMMENT_A, "id": COMMENT_B, "content": "ambiguous"}]},
        include_comments=True,
    )
    assert status == "comment_identity_mismatch"

    # Anonymous detail never enters cache or model input.
    context, gate = _paid_workspace(tmp_path / "anonymous-cache", budget=5)
    anonymous = "SYNTHETIC_ANONYMOUS_BODY"

    def handler(path, params, headers, timeout):
        if path == tikhub.DETAIL_PATH:
            detail = web_v3_detail_data(NOTE_A)
            detail["data"]["items"][0]["note_card"].pop("note_id")
            detail["data"]["items"][0]["note_card"]["desc"] = anonymous
            return {
                "status": 200,
                "json": {
                    "code": 200,
                    "data": detail,
                },
                "error": None,
            }
        return FakeTikHub().get(path, params, headers, timeout)

    transport = FakeTikHub(handler=handler)
    driver = tikhub.TikHubDriver(context, transport=transport)
    driver.bind_task_scope("anonymous")
    notes = driver.search_notes("本地")
    assert [item["note_id"] for item in notes] == [NOTE_A]
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver.fetch_note(NOTE_A, include_comments=False)
    assert caught.value.reason == "detail_unparseable"
    cache_file = next((context.base_dir / "cache" / "tikhub_paid").glob("*.json"))
    assert anonymous not in cache_file.read_text(encoding="utf-8")
    assert gate.budget.snapshot()["spent"] == 2
    assert len(transport.calls) == 2


def test_tikhub_rate_limit_stops_on_first_http_or_business_429(tmp_path):
    for name, status in (("http", 429), ("business", 200)):
        context, gate = _paid_workspace(tmp_path / name, budget=5)
        transport = FakeTikHub(
            handler=lambda path, params, headers, timeout, code=status: {
                "status": code,
                "json": {"code": 429},
                "error": None,
            }
        )
        driver = tikhub.TikHubDriver(
            context, transport=transport, max_retries=2, retry_backoff_s=0
        )
        with pytest.raises(tikhub.TikHubRequestError) as caught:
            driver.search_notes("本地")
        assert caught.value.reason == "rate_limited"
        assert len(transport.calls) == 1
        assert gate.budget.snapshot()["spent"] == 1
        assert gate.budget.snapshot()["reserved"] == 0


# --- P1: path boundaries rejected before spend and scratch names adapt ----


def test_state_scratch_names_adapt_to_long_parent_paths(tmp_path):
    short = tmp_path / "short.json"
    assert len(state_module._scratch_name(short)) == 20
    for target_len, name in ((251, "egress.json"), (252, "budget.json"), (256, "bsk_usage.json")):
        parent_len = target_len - 1 - len(name)
        pad = parent_len - len(str(tmp_path)) - 1
        assert pad > 0
        deep = tmp_path / ("d" * pad)
        deep.mkdir()
        target = deep / name
        state_module.StateStore(target).update(lambda data: {**data, "n": 1})
        assert state_module.StateStore(target).read() == {"n": 1}
        assert list(deep.iterdir()) == [target]


def test_cache_path_boundary_rejects_before_paid_and_allows_259(tmp_path):
    def make_root(limit):
        suffix = "/workspaces/default/cache/tikhub_paid/" + hashlib.sha1(b"repeat").hexdigest()[:24] + ".json"
        root_len = limit - len(suffix)
        pad = root_len - len(str(tmp_path)) - 1
        assert pad > 0
        return tmp_path / ("p" * pad)

    root259 = make_root(259)
    context259 = WorkspaceContext.open(
        root259, mode="self-hosted", client="default", create=True
    )
    context259.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=synthetic\n", encoding="utf-8"
    )
    gate259 = EgressGate(context259)
    gate259.budget.set_budget(8)
    gate259.open()
    transport259 = FakeTikHub()
    driver259 = tikhub.TikHubDriver(context259, transport=transport259)
    driver259.bind_task_scope("repeat")
    cache259 = driver259._cache.state.path
    assert len(str(cache259)) == 259
    driver259.search_notes("本地")
    driver259.search_notes("本地")
    assert len(transport259.calls) == 1
    assert gate259.budget.snapshot()["spent"] == 1
    assert cache259.is_file()

    root260 = make_root(260)
    context260 = WorkspaceContext.open(
        root260, mode="self-hosted", client="default", create=True
    )
    context260.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=synthetic\n", encoding="utf-8"
    )
    gate260 = EgressGate(context260)
    gate260.budget.set_budget(8)
    gate260.open()
    transport260 = FakeTikHub()
    driver260 = tikhub.TikHubDriver(context260, transport=transport260)
    driver260.bind_task_scope("repeat")
    cache260 = driver260._cache.state.path
    assert len(str(cache260)) == 260
    with pytest.raises(tikhub.TikHubRequestError) as caught:
        driver260.search_notes("本地")
    assert caught.value.reason == "cache_state_abnormal"
    assert transport260.calls == []
    snapshot = gate260.budget.snapshot()
    assert snapshot["spent"] == 0 and snapshot["reserved"] == 0
    assert not cache260.exists()


# --- P1/P2: first-trial preflight, stop/reconcile, final ledger ------------


def _trial_root(root):
    context = WorkspaceContext.open(
        root, mode="self-hosted", client="default", create=True
    )
    home = make_bsk_home(root, name="bsk-trial")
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


def _load_trial_tool():
    spec = importlib.util.spec_from_file_location(
        "first_trial_fix3", REPO / "tools" / "first_trial.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_trial(root, args, fake_bsk, fake_tikhub, fake_llm):
    trial = _load_trial_tool()
    from deepsale import launcher

    real_start = launcher.start_service
    started = []

    def start(*pos, **kwargs):
        kwargs["settings"] = service_settings(
            bsk_exec_fn=fake_bsk,
            tikhub_transport=fake_tikhub,
            llm_opener=fake_llm,
        )
        handle = real_start(*pos, **kwargs)
        started.append(handle.port)
        return handle

    output = io.StringIO()
    with patch.object(launcher, "start_service", start), redirect_stdout(output):
        rc = trial.main(["--root", str(root), *args])
    text = output.getvalue()
    return rc, json.loads(text), text, started


PAID_FLAGS = ["--source", "tikhub", "--enable-paid", "--confirm-paid", "--budget-usd", "0.42"]


def test_trial_preflight_rejects_bad_pack_and_task_combo_before_any_write(tmp_path):
    context = _trial_root(tmp_path / "bad-pack")
    transport = FakeTikHub()
    rc, doc, _, started = _run_trial(
        tmp_path / "bad-pack",
        PAID_FLAGS + ["--packs", "not-a-pack"],
        FakeBsk(),
        transport,
        FakeLLM(),
    )
    assert rc == 2 and doc["error"] == "pack_not_allowed"
    assert started == [] and transport.calls == []
    assert not EgressGate(context).is_open()
    assert tikhub.read_trial_setting(context) is None

    context2 = _trial_root(tmp_path / "bad-task")
    transport2 = FakeTikHub()
    rc, doc, _, started = _run_trial(
        tmp_path / "bad-task",
        PAID_FLAGS + ["--task-id", "fixed"],
        FakeBsk(),
        transport2,
        FakeLLM(),
    )
    assert rc == 2 and doc["error"] == "task_id_multiple_packs"
    assert started == [] and transport2.calls == []
    assert tikhub.read_trial_setting(context2) is None


def test_trial_final_ledger_timeout_and_blocked_verify(tmp_path):
    root = tmp_path / "full"
    _trial_root(root)
    transport = FakeTikHub()
    rc, doc, _, _ = _run_trial(
        root,
        PAID_FLAGS
        + ["--packs", "design", "--run-timeout", "30"],
        FakeBsk(),
        transport,
        FakeLLM(quote="预算充足"),
    )
    assert rc == 0 and doc["ok"] is True
    end = next(
        item for item in doc["readiness"]["sources"] if item["id"] == "tikhub"
    )
    assert doc["paid_source"]["budget"]["spent_cents"] == end["budget"]["spent_cents"]
    assert doc["paid_source"]["trial"]["requests_used"] == end["trial"]["requests_used"]
    assert doc["runs"][0]["counts"]["billable_requests"] == len(transport.calls)

    timeout_root = tmp_path / "timeout"
    _trial_root(timeout_root)

    def slow(path, params, *rest):
        if path == tikhub.SEARCH_PATH:
            time.sleep(1.8)
        return FakeTikHub().get(path, params, *rest)

    slow_transport = FakeTikHub(handler=slow)
    rc, doc, _, _ = _run_trial(
        timeout_root,
        PAID_FLAGS + ["--packs", "design", "--run-timeout", "1"],
        FakeBsk(),
        slow_transport,
        FakeLLM(),
    )
    assert rc == 4 and doc["ok"] is False
    assert len(slow_transport.calls) == 1
    assert doc["runs"][0]["status"] in ("stopped", "failed")
    assert doc["runs"][0]["counts"]["billable_requests"] == 1
    end = next(
        item for item in doc["readiness"]["sources"] if item["id"] == "tikhub"
    )
    assert doc["paid_source"]["budget"]["spent_cents"] == end["budget"]["spent_cents"] == 1
    assert doc["paid_source"]["trial"]["requests_used"] == end["trial"]["requests_used"] == 1

    blocked_root = tmp_path / "blocked"
    _trial_root(blocked_root)
    fake_bsk = FakeBsk()
    auth_transport = FakeTikHub(
        handler=lambda *args: {"status": 401, "json": {"code": 401}, "error": None}
    )
    rc, doc, _, _ = _run_trial(
        blocked_root,
        PAID_FLAGS + ["--packs", "design", "--verify-lead", "LEAD-SYNTHETIC"],
        fake_bsk,
        auth_transport,
        FakeLLM(),
    )
    assert rc == 4 and doc["ok"] is False
    assert doc["verify"] == []
    assert fake_bsk.calls == []
    assert len(auth_transport.calls) == 1
    assert doc["paid_source"]["budget"]["spent_cents"] == 1
