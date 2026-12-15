"""Phase 2A: dynamic packs, workspace/readiness, risk guard, async runs and isolation."""

from __future__ import annotations

import copy
import json
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from deepsale.gates import RiskGuard
from deepsale.service import HOST, _Settings
from p2a_harness import (
    pending_leads,
    raw,
    rows,
    run_sample,
    scalar,
    settings,
    start_agency,
    start_run,
    start_single,
    wait_run,
)

REPO = Path(__file__).resolve().parent.parent

CUSTOM_PACK = {
    "name": "custom_scope",
    "version": "1.0.0",
    "display_name": "自定义行业包",
    "buyer_profile": "寻找专业工程咨询服务的真实买方。",
    "service_taxonomy": {"工程咨询": ["工程咨询", "项目评估"]},
    "supply_and_middleman_cues": {
        "seller_voice": ["长期接单"],
        "merchant_nick": ["咨询公司"],
        "middleman_nick": [],
        "middleman": [],
        "guide_or_recap": [],
        "price_table": [],
        "share_reco": [],
    },
    "buyer_ask_cues": ["求推荐", "想找"],
    "direct_demand": ["求推荐"],
    "indirect_intent": ["工程咨询"],
    "exclude": [],
    "city_terms": [],
    "exclude_signals": [],
    "hard_rules": [],
    "soft_preferences": [],
    "excluded_sides": ["agency", "headhunter"],
    "required_fields": [],
    "boundary_examples": [
        {"text": "想找工程咨询团队，求推荐靠谱合作方，预算充足", "expected": "buyer_active", "why": "样例"},
        {"text": "正在寻找项目评估服务，欢迎推荐合作方", "expected": "buyer_active", "why": "样例"},
        {"text": "工程咨询公司长期承接各类项目，欢迎咨询", "expected": "seller_ad", "why": "样例"},
        {"text": "整理过往工程咨询案例参考", "expected": "past_recap", "why": "样例"},
    ],
    "time_window_days": 30,
    "timezone": "+08:00",
    "urgency_hours": 96,
    "feedback_exclude": [],
    "feedback_hints": [],
    "search_seeds": [],
}


@pytest.fixture
def service(tmp_path):
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        yield handle
    finally:
        handle.stop()


def test_packs_workspace_readiness_truthful_and_secret_free(service, tmp_path) -> None:
    client = service.client()
    packs = client.v1_packs()
    names = {item["name"] for item in packs["packs"]}
    assert {"design", "travel", "aivideo", "dental"} <= names
    for item in packs["packs"]:
        assert item["version"] == "1.0.0"
        assert item["source"] == "builtin"
        assert item["status"] == "active"
        assert item["display_name"]
        assert not item["name"].startswith("_") and "template" not in item["name"]

    workspace = client.v1_workspace()
    base = workspace["storage"]
    assert base["base_dir"] == str(service.context.base_dir)
    assert base["db_path"] == str(service.context.db_path) and base["db_size_bytes"] > 0
    assert base["exports_dir"] == str(service.context.base_dir / "exports")
    assert base["export_count"] == 0 and workspace["exports"] == []
    labels = {entry["label"]: entry["path"] for entry in workspace["paths"]}
    assert labels["工作区目录"] == str(service.context.base_dir)
    assert labels["主数据库"] == str(service.context.db_path)
    assert labels["导出目录"] == str(service.context.base_dir / "exports")

    readiness = client.v1_readiness()
    assert readiness["mode"] == "offline_sample" and readiness["sample_mode"] is True
    assert readiness["real_integrations_ready"] is False
    assert readiness["judge"]["available"] is True and readiness["judge"]["real_model_configured"] is False
    sources = {entry["id"]: entry for entry in readiness["sources"]}
    assert sources["sample"]["available"] is True and sources["sample"]["synthetic"] is True
    assert sources["bsk"]["available"] is False and sources["bsk"]["status"] == "not_implemented"
    assert sources["tikhub"]["available"] is False and sources["tikhub"]["enabled"] is False
    sinks = {entry["id"]: entry for entry in readiness["sinks"]}
    assert sinks["simulated_local"]["available"] is True and sinks["simulated_local"]["real_outbound"] is False
    assert sinks["wecom"]["available"] is False and sinks["feishu"]["available"] is False
    assert readiness["risk"]["status"] == "closed" and readiness["risk"]["can_start_round"] is True

    # A workspace with synthetic configured credentials must only report booleans.
    secret_value = "SYNTHETIC-SECRET-VALUE-ZZZ-000"
    secrets_file = service.context.base_dir / "secrets.env"
    secrets_file.write_text(
        "DEEPSALE_LLM_BASE_URL=https://example.invalid/v1\n"
        "DEEPSALE_LLM_API_KEY=%s\n"
        "DEEPSALE_LLM_MODEL=synthetic-model\n"
        "DEEPSALE_TIKHUB_API_KEY=%s\n"
        "DEEPSALE_WECOM_WEBHOOK=%s\n" % (secret_value, secret_value, secret_value),
        encoding="utf-8",
    )
    readiness_two = client.v1_readiness()
    assert readiness_two["judge"]["real_model_configured"] is True
    tikhub = {entry["id"]: entry for entry in readiness_two["sources"]}["tikhub"]
    assert tikhub["configured"] is True and tikhub["available"] is False
    assert {entry["id"]: entry for entry in readiness_two["sinks"]}["wecom"]["configured"] is True
    for payload in (
        readiness_two,
        client.v1_workspace(),
        client.v1_packs(),
        client.v1_status(),
        client.v1_deliveries(),
    ):
        text = json.dumps(payload, ensure_ascii=False)
        assert secret_value not in text
        assert service.credential() not in text
        assert "synthetic-model" not in text


def test_no_builtin_packs_custom_pack_works_and_templates_are_hidden(tmp_path) -> None:
    empty_builtin = tmp_path / "no-builtin"
    empty_builtin.mkdir()
    handle = start_single(
        tmp_path / "instance",
        settings=_Settings(builtin_packs_dir=empty_builtin, run_step_delay=0.0),
    )
    try:
        client = handle.client()
        assert client.v1_packs()["packs"] == []
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"},
            credential=handle.credential(),
        )
        assert status == 404 and answer["error"] == "pack_not_found"
        status, answer = raw(
            handle.port, "POST", "/api/v1/runs", {"source": "sample"}, credential=handle.credential()
        )
        assert status == 400 and answer["error"] == "pack_required"
        assert client.v1_runs()["runs"] == []
        assert scalar(handle, "SELECT COUNT(*) FROM runs") == 0
        assert scalar(handle, "SELECT COUNT(*) FROM leads") == 0

        packs_dir = handle.context.base_dir / "packs"
        custom_dir = packs_dir / "custom_scope"
        custom_dir.mkdir(parents=True)
        (custom_dir / "pack.json").write_text(json.dumps(CUSTOM_PACK, ensure_ascii=False), encoding="utf-8")
        template_dir = packs_dir / "_template"
        template_dir.mkdir()
        (template_dir / "pack.json").write_text(json.dumps(CUSTOM_PACK, ensure_ascii=False), encoding="utf-8")
        template_named = packs_dir / "template_demo"
        template_named.mkdir()
        template_doc = copy.deepcopy(CUSTOM_PACK)
        template_doc["name"] = "template_demo"
        (template_named / "pack.json").write_text(json.dumps(template_doc, ensure_ascii=False), encoding="utf-8")
        malformed = packs_dir / "broken_pack"
        malformed.mkdir()
        (malformed / "pack.json").write_text("{not json", encoding="utf-8")

        discovered = client.v1_packs()["packs"]
        assert [(item["name"], item["version"], item["source"]) for item in discovered] == [
            ("custom_scope", "1.0.0", "workspace")
        ]

        run = run_sample(client, "custom_scope", "1.0.0", marker="CUSTOM-MARK")
        assert run["status"] == "completed", run
        assert run["pack"] == {"name": "custom_scope", "version": "1.0.0"}
        assert run["synthetic"] is True and run["source"] == "sample"
        assert run["counts"]["pending_review"] == 2
        assert run["counts"]["rejected"] == 2
        assert run["counts"]["needs_rejudge"] == 1
        assert run["counts"]["observations_total"] == 5
        leads = client.v1_leads(task_id=run["task_id"])["leads"]
        assert len(leads) == 5
        assert len([lead for lead in leads if "CUSTOM-MARK" in lead["text"]]) == 1
        assert {lead["pack_name"] for lead in leads} == {"custom_scope"}
        pending = [lead for lead in leads if lead["state"] == "pending_review"]
        assert all(lead["claims"]["claims"] for lead in pending)
        rejected = [lead for lead in leads if lead["state"] == "rejected_auto"]
        assert all(lead["reject_reason"] for lead in rejected)
        failed = [lead for lead in leads if lead["state"] == "needs_rejudge"][0]
        assert failed["error_code"] == "JUDGE_TIMEOUT"

        # Removing the custom pack leaves no fallback pack and refuses a new run.
        for child in custom_dir.iterdir():
            child.unlink()
        custom_dir.rmdir()
        assert client.v1_packs()["packs"] == []
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/runs",
            {"pack": {"name": "custom_scope", "version": "1.0.0"}, "source": "sample"},
            credential=handle.credential(),
        )
        assert status == 404 and answer["error"] == "pack_not_found"
        assert len(client.v1_runs()["runs"]) == 1
    finally:
        handle.stop()


def test_workspace_pack_overrides_builtin_discovery(service) -> None:
    workspace_pack = service.context.base_dir / "packs" / "design" / "1.0.0.json"
    workspace_pack.parent.mkdir(parents=True, exist_ok=True)
    document = json.loads((REPO / "packs" / "design" / "pack.json").read_text(encoding="utf-8"))
    document["display_name"] = "工作区覆盖行业包"
    workspace_pack.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    packs = [item for item in service.client().v1_packs()["packs"] if item["name"] == "design"]
    assert len(packs) == 1
    assert packs[0]["source"] == "workspace"
    assert packs[0]["display_name"] == "工作区覆盖行业包"


def test_design_and_travel_runs_isolated_and_workspace_mutex(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.12))
    try:
        client = handle.client()
        started = start_run(client, "design", "1.0.0", marker="DESIGN-MARK", goal="设计目标", city="杭州")
        assert started["ok"] and started["run_id"].startswith("run-")
        assert started["run"]["status"] in ("queued", "running")
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/runs",
            {"pack": {"name": "travel", "version": "1.0.0"}, "source": "sample"},
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "run_in_progress"
        assert answer["detail"] == started["run_id"]
        assert len(client.v1_runs()["runs"]) == 1

        # A slow run must not hold the HTTP handler or global database lock.
        began = time.monotonic()
        status_doc = client.v1_status()
        elapsed = time.monotonic() - began
        assert status_doc["status"]["funnel"]["total_leads"] >= 0
        assert elapsed < 0.6, elapsed
        assert client.v1_runs()["runs"][0]["run_id"] == started["run_id"]

        design_run = wait_run(client, started["run_id"], timeout=15)
        assert design_run["status"] == "completed", design_run
        assert design_run["pack"] == {"name": "design", "version": "1.0.0"}
        assert design_run["counts"]["pending_review"] == 2
        assert design_run["counts"]["rejected"] == 2
        assert design_run["counts"]["needs_rejudge"] == 1
        assert design_run["counts"]["observations_total"] == 5
        assert design_run["error"] is None

        design_leads = client.v1_leads(pack="design@1.0.0")["leads"]
        assert len(design_leads) == 5
        assert all(lead["pack_name"] == "design" and lead["pack_version"] == "1.0.0" for lead in design_leads)
        assert len(client.v1_leads(pack="travel@1.0.0")["leads"]) == 0
        assert len([lead for lead in design_leads if "DESIGN-MARK" in lead["text"]]) == 1
        assert len(client.v1_leads(task_id=design_run["task_id"])["leads"]) == 5

        travel_started = start_run(client, "travel", "1.0.0", marker="TRAVEL-MARK")
        travel_run = wait_run(client, travel_started["run_id"], timeout=15)
        assert travel_run["status"] == "completed", travel_run
        assert travel_run["pack"] == {"name": "travel", "version": "1.0.0"}
        assert travel_run["counts"]["pending_review"] == 2
        assert travel_run["counts"]["rejected"] == 2
        assert travel_run["counts"]["needs_rejudge"] == 1
        assert travel_run["task_id"] != design_run["task_id"]

        travel_leads = client.v1_leads(pack="travel@1.0.0")["leads"]
        assert len(travel_leads) == 5
        assert all(lead["pack_name"] == "travel" for lead in travel_leads)
        assert len(client.v1_leads(pack="design@1.0.0")["leads"]) == 5
        assert not any("DESIGN-MARK" in lead["text"] for lead in travel_leads)
        assert len([lead for lead in travel_leads if "TRAVEL-MARK" in lead["text"]]) == 1
        design_texts = {lead["text"] for lead in design_leads}
        assert not design_texts.intersection({lead["text"] for lead in travel_leads})
        pending_design = client.v1_leads(pack="design@1.0.0", state="pending_review")["leads"]
        assert len(pending_design) == 2
        assert len(client.v1_leads(pack="travel@1.0.0", state="pending_review")["leads"]) == 2
        overall = client.v1_funnel()["funnel"]
        assert overall["total_leads"] == 10
        assert overall["pending_review"] == 4
        assert overall["needs_rejudge"] == 2
        assert overall["rejected_auto"] == 4
        status, answer = raw(
            handle.port, "GET", "/api/v1/leads?pack=bad/pack", credential=handle.credential()
        )
        assert status == 400 and answer["error"] == "invalid_pack_filter"
    finally:
        handle.stop()


def test_parallel_agency_workspaces_isolated_and_real_sources_refused(tmp_path) -> None:
    root = tmp_path / "agency"
    alpha = start_agency(root, "client_alpha", settings=settings(run_step_delay=0.1))
    beta = start_agency(root, "client_beta", settings=settings(run_step_delay=0.1))
    try:
        alpha_client = alpha.client()
        beta_client = beta.client()
        alpha_run = start_run(alpha_client, "design", "1.0.0", marker="ALPHA-2A")
        beta_run = start_run(beta_client, "travel", "1.0.0", marker="BETA-2A")
        completed = {}
        errors = []

        def collect(name, client, run_id):
            try:
                completed[name] = wait_run(client, run_id, timeout=15)
            except BaseException as error:  # pragma: no cover - surfaced below
                errors.append((name, repr(error)))

        threads = [
            threading.Thread(target=collect, args=("alpha", alpha_client, alpha_run["run_id"])),
            threading.Thread(target=collect, args=("beta", beta_client, beta_run["run_id"])),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        assert errors == []
        assert completed["alpha"]["status"] == "completed"
        assert completed["beta"]["status"] == "completed"
        assert completed["alpha"]["counts"]["pending_review"] == 2
        assert completed["beta"]["counts"]["pending_review"] == 2

        alpha_leads = alpha_client.v1_leads()["leads"]
        beta_leads = beta_client.v1_leads()["leads"]
        assert len(alpha_leads) == 5 and len(beta_leads) == 5
        assert {lead["pack_name"] for lead in alpha_leads} == {"design"}
        assert {lead["pack_name"] for lead in beta_leads} == {"travel"}
        assert any("ALPHA-2A" in lead["text"] for lead in alpha_leads)
        assert not any("BETA-2A" in lead["text"] for lead in alpha_leads)
        assert any("BETA-2A" in lead["text"] for lead in beta_leads)
        assert not any("ALPHA-2A" in lead["text"] for lead in beta_leads)
        assert len(alpha_client.v1_runs()["runs"]) == 1
        assert len(beta_client.v1_runs()["runs"]) == 1
        assert alpha_client.v1_funnel()["funnel"]["total_leads"] == 5
        assert beta_client.v1_funnel()["funnel"]["total_leads"] == 5

        # Cross-workspace attempts on the new routes are refused before any write.
        before = len(alpha_client.v1_runs()["runs"])
        status, answer = raw(
            alpha.port,
            "POST",
            "/api/v1/runs",
            {"pack": {"name": "travel", "version": "1.0.0"}, "source": "sample", "workspace": "agency/client_beta"},
            credential=alpha.credential(),
        )
        assert status == 403 and answer["error"] == "workspace_mismatch"
        status, answer = raw(
            alpha.port,
            "POST",
            "/api/v1/deliveries/authorize",
            {"actor": "human", "confirm": True, "lead_code": "DS-000001", "target": "simulated_local", "client": "client_beta"},
            credential=alpha.credential(),
        )
        assert status == 403 and answer["error"] == "client_mismatch"
        status, answer = raw(
            alpha.port,
            "GET",
            "/api/v1/readiness?workspace=agency/client_beta",
            credential=alpha.credential(),
        )
        assert status == 403 and answer["error"] == "workspace_mismatch"
        assert len(alpha_client.v1_runs()["runs"]) == before
        assert scalar(alpha, "SELECT COUNT(*) FROM deliveries") == 0
        assert scalar(beta, "SELECT COUNT(*) FROM deliveries") == 0
    finally:
        alpha.stop()
        beta.stop()


def test_run_refuses_real_sources_and_unknown_payload_fields(service) -> None:
    client = service.client()
    before_runs = len(client.v1_runs()["runs"])
    before_leads = len(client.v1_leads()["leads"])
    for payload, code in (
        ({"pack": {"name": "design", "version": "1.0.0"}, "source": "bsk"}, "source_not_available"),
        ({"pack": {"name": "design", "version": "1.0.0"}, "source": "tikhub"}, "source_not_available"),
        ({"pack": {"name": "design", "version": "1.0.0"}, "source": "real"}, "source_not_available"),
        (
            {
                "pack": {"name": "design", "version": "1.0.0"},
                "source": "sample",
                "observations": [{"driver_id": "fake"}],
            },
            "field_not_allowed",
        ),
        (
            {"pack": {"name": "design", "version": "9.9.9"}, "source": "sample"},
            "pack_not_found",
        ),
        ({"pack": {"name": "design", "version": "../x"}, "source": "sample"}, "invalid_pack_version"),
    ):
        status, answer = raw(
            handle := service.port,
            "POST",
            "/api/v1/runs",
            payload,
            credential=service.credential(),
        )
        assert status in (400, 404), (payload, status, answer)
        assert answer["error"] == code, (payload, answer)
    assert len(client.v1_runs()["runs"]) == before_runs
    assert len(client.v1_leads()["leads"]) == before_leads
    assert scalar(service, "SELECT COUNT(*) FROM runs") == 0
    assert scalar(service, "SELECT COUNT(*) FROM batches") == 0


def test_run_stop_midway_http_responsive_and_restart_interrupted(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.12))
    try:
        client = handle.client()
        started = start_run(client, "design", "1.0.0", marker="STOP-MARK")
        run_id = started["run_id"]
        deadline = time.monotonic() + 8
        partial = None
        while time.monotonic() < deadline:
            partial = client.v1_run(run_id)["run"]
            if partial["status"] in ("queued", "running") and partial["counts"]["judged_total"] >= 1:
                break
            if partial["status"] not in ("queued", "running"):
                break
            time.sleep(0.02)
        assert partial["status"] == "running", partial
        began = time.monotonic()
        client.v1_status()
        assert time.monotonic() - began < 0.6
        stopped = client.v1_stop_run(run_id, {})
        assert stopped["ok"] is True
        final = wait_run(client, run_id, timeout=10)
        assert final["status"] == "stopped" and final["stage"] == "stopped", final
        assert final["error"] is None
        judged = final["counts"]["judged_total"]
        assert 1 <= judged < 5, final["counts"]
        assert final["counts"]["observations_ingested"] == 5
        assert final["counts"]["leads_total"] == 5
        time.sleep(0.25)
        again = client.v1_run(run_id)["run"]
        assert again["status"] == "stopped"
        assert again["counts"]["judged_total"] == judged
        assert client.v1_stop_run(run_id, {})["ok"] is True
    finally:
        handle.stop()

    # A new service start sees explicit interrupted state after a shutdown mid-run.
    handle2 = start_single(tmp_path / "instance2", settings=settings(run_step_delay=0.15))
    try:
        client2 = handle2.client()
        started = start_run(client2, "travel", "1.0.0", marker="RESTART-MARK")
        run_id = started["run_id"]
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            current = client2.v1_run(run_id)["run"]
            if current["status"] == "running" and current["counts"]["judged_total"] >= 1:
                break
            time.sleep(0.02)
    finally:
        handle2.stop()

    handle3 = start_single(tmp_path / "instance2", settings=settings(run_step_delay=0.0))
    handle4 = None
    handle5 = None
    try:
        client3 = handle3.client()
        listed = client3.v1_runs()["runs"]
        assert len(listed) == 1
        recovered = listed[0]
        assert recovered["run_id"] == run_id
        assert recovered["status"] == "interrupted" and recovered["stage"] == "interrupted"
        assert recovered["error"] in ("service_stopped", "service_restarted", "service_stopped: service_stopped")
        detail = client3.v1_run(run_id)["run"]
        assert detail["status"] == "interrupted"

        # A hard crash row left running is recovered on the next startup while
        # the workspace lock is held; reading runs alone never mutates state.
        connection = __import__("sqlite3").connect(str(handle3.context.db_path))
        try:
            connection.execute(
                "UPDATE runs SET status = 'running', stage = 'judging', error = NULL, finished_at = NULL "
                "WHERE run_id = ?",
                (run_id,),
            )
            connection.commit()
        finally:
            connection.close()
        handle3.stop()
        handle3 = None
        handle4 = start_single(tmp_path / "instance2", settings=settings(run_step_delay=0.0))
        client4 = handle4.client()
        listed_two = client4.v1_runs()["runs"]
        assert listed_two[0]["status"] == "interrupted"
        assert listed_two[0]["error"] == "service_restarted"

        # Even if POST /runs is the first call after a crash, startup recovery
        # has already released the stale row before the workspace mutex check.
        connection = __import__("sqlite3").connect(str(handle4.context.db_path))
        try:
            connection.execute(
                "UPDATE runs SET status = 'running', stage = 'judging', error = NULL, finished_at = NULL "
                "WHERE run_id = ?",
                (run_id,),
            )
            connection.commit()
        finally:
            connection.close()
        handle4.stop()
        handle4 = None
        handle5 = start_single(tmp_path / "instance2", settings=settings(run_step_delay=0.0))
        client5 = handle5.client()
        immediate = start_run(client5, "travel", "1.0.0", marker="POST-AFTER-CRASH")
        immediate_done = wait_run(client5, immediate["run_id"], timeout=10)
        assert immediate_done["status"] == "completed"
        recovered_row = next(
            run for run in client5.v1_runs()["runs"] if run["run_id"] == run_id
        )
        assert recovered_row["status"] == "interrupted"
        assert recovered_row["error"] == "service_restarted"

        # The workspace mutex is free again and a fresh run completes.
        completed = run_sample(client5, "design", "1.0.0", marker="AFTER-RESTART")
        assert completed["status"] == "completed"
        assert completed["run_id"] != run_id
    finally:
        for active in (handle3, handle4, handle5):
            if active is not None:
                active.stop()


def test_risk_guard_is_single_source_and_resume_preserves_state(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        client = handle.client()
        guard = RiskGuard(handle.context)
        now = datetime.now().astimezone()
        guard.configure(daily_limit=3, cooldown_s=3600)
        guard.record_round(now)
        guard.mark_wall("模拟风控命中")
        stored_before = guard.state.read()
        assert stored_before["wall"] is True and stored_before["risk_hits"] == 1
        assert stored_before["rounds_today"] == 1 and stored_before["daily_limit"] == 3
        assert (handle.context.base_dir / "run" / "risk.json").is_file()
        assert not (handle.context.base_dir / "config" / "risk_state.json").exists()

        readiness = client.v1_readiness()
        risk = readiness["risk"]
        assert risk["walled"] is True and risk["wall_reason"] == "模拟风控命中"
        assert risk["tripped"] is True
        assert risk["blocked_reason"] == "wall" and risk["can_resume"] is True
        assert risk["can_start_round"] is False
        assert risk["risk_hits"] == 1 and risk["rounds_today"] == 1
        assert risk["daily_limit"] == 3 and risk["cooldown_s"] == 3600
        assert risk["day"] == stored_before["day"] and risk["last_round_at"] == stored_before["last_round_at"]

        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"},
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "risk_blocked"
        assert "wall" in answer["detail"] and "模拟风控命中" in answer["detail"]
        client.v1_status()
        assert scalar(handle, "SELECT COUNT(*) FROM runs") == 0
        assert scalar(handle, "SELECT COUNT(*) FROM leads") == 0

        for payload in ({"actor": "model"}, {}, {"actor": "agent"}):
            status, answer = raw(
                handle.port,
                "POST",
                "/api/v1/risk/resume",
                payload,
                credential=handle.credential(),
            )
            assert status == 403 and answer["error"] == "unauthorized_actor"
        assert RiskGuard(handle.context).walled() is True

        resumed = client.v1_risk_resume({"actor": "human"})
        assert resumed["changed"] is True
        assert resumed["risk"]["walled"] is False
        # Cooldown and counters survive the manual resume.
        assert resumed["risk"]["blocked_reason"] == "cooldown"
        assert resumed["risk"]["can_start_round"] is False
        stored_after = guard.state.read()
        assert stored_after["wall"] is False
        assert stored_after["risk_hits"] == 1
        assert stored_after["rounds_today"] == 1
        assert stored_after["daily_limit"] == 3
        assert stored_after["cooldown_s"] == 3600
        assert stored_after["day"] == stored_before["day"]
        assert stored_after["last_round_at"] == stored_before["last_round_at"]
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"},
            credential=handle.credential(),
        )
        assert status == 409 and answer["error"] == "risk_blocked" and "cooldown" in answer["detail"]
        assert scalar(handle, "SELECT COUNT(*) FROM runs") == 0

        # Daily limit also blocks and a second resume cannot reset it.
        guard.configure(daily_limit=1, cooldown_s=0)
        readiness = client.v1_readiness()
        assert readiness["risk"]["blocked_reason"] == "daily_limit"
        assert readiness["risk"]["rounds_today"] == 1
        again = client.v1_risk_resume({"actor": "human"})
        assert again["changed"] is False
        assert guard.state.read()["rounds_today"] == 1
        assert guard.state.read()["risk_hits"] == 1
    finally:
        handle.stop()

    # A normal run counts one round and the configured daily quota truly gates.
    handle2 = start_single(tmp_path / "instance-daily", settings=settings())
    try:
        client2 = handle2.client()
        RiskGuard(handle2.context).configure(daily_limit=1, cooldown_s=0)
        first = run_sample(client2, "design", "1.0.0")
        assert first["status"] == "completed"
        risk_state = RiskGuard(handle2.context).status()
        assert risk_state["rounds_today"] == 1 and risk_state["can_start_round"] is False
        status, answer = raw(
            handle2.port,
            "POST",
            "/api/v1/runs",
            {"pack": {"name": "travel", "version": "1.0.0"}, "source": "sample"},
            credential=handle2.credential(),
        )
        assert status == 409 and answer["error"] == "risk_blocked"
        assert "daily_limit" in answer["detail"]
        assert len(client2.v1_runs()["runs"]) == 1
    finally:
        handle2.stop()

    # Abnormal stored state fails closed and is never overwritten by resume.
    handle3 = start_single(tmp_path / "instance-abnormal", settings=settings())
    try:
        risk_file = handle3.context.base_dir / "run" / "risk.json"
        risk_file.parent.mkdir(parents=True, exist_ok=True)
        risk_file.write_text("{corrupt-risk-state", encoding="utf-8")
        readiness = handle3.client().v1_readiness()
        risk = readiness["risk"]
        assert risk["abnormal"] is True and risk["walled"] is True
        assert risk["blocked_reason"] == "state_abnormal"
        assert risk["can_start_round"] is False and risk["can_resume"] is False
        status, answer = raw(
            handle3.port,
            "POST",
            "/api/v1/runs",
            {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"},
            credential=handle3.credential(),
        )
        assert status == 409 and answer["error"] == "risk_blocked"
        assert "state_abnormal" in answer["detail"]
        status, answer = raw(
            handle3.port,
            "POST",
            "/api/v1/risk/resume",
            {"actor": "human"},
            credential=handle3.credential(),
        )
        assert status == 409 and answer["error"] == "risk_state_abnormal"
        assert risk_file.read_text(encoding="utf-8") == "{corrupt-risk-state"
        handle3.client().v1_status()
        assert scalar(handle3, "SELECT COUNT(*) FROM runs") == 0
        assert RiskGuard(handle3.context).can_start_round(datetime.now().astimezone()) is False
    finally:
        handle3.stop()


def test_new_routes_require_instance_token_and_bad_token_writes_nothing(service) -> None:
    client = service.client()
    client.v1_status()
    before = {
        "runs": scalar(service, "SELECT COUNT(*) FROM runs"),
        "leads": scalar(service, "SELECT COUNT(*) FROM leads"),
        "deliveries": scalar(service, "SELECT COUNT(*) FROM deliveries"),
        "authorizations": scalar(service, "SELECT COUNT(*) FROM authorizations"),
        "exports": scalar(service, "SELECT COUNT(*) FROM export_logs"),
    }
    routes = [
        ("GET", "/api/v1/packs", None),
        ("GET", "/api/v1/workspace", None),
        ("GET", "/api/v1/readiness", None),
        ("GET", "/api/v1/runs", None),
        ("GET", "/api/v1/runs/run-abcdef12", None),
        ("GET", "/api/v1/rejudge/queue", None),
        ("GET", "/api/v1/deliveries", None),
        ("GET", "/api/v1/packs/design/preferences", None),
        ("GET", "/api/v1/packs/design/suggestions", None),
        ("POST", "/api/v1/runs", {"pack": {"name": "design", "version": "1.0.0"}, "source": "sample"}),
        ("POST", "/api/v1/runs/run-abcdef12/stop", {}),
        ("POST", "/api/v1/rejudge/run", {}),
        (
            "POST",
            "/api/v1/deliveries/authorize",
            {
                "actor": "human",
                "confirm": True,
                "lead_code": "DS-000001",
                "target": "simulated_local",
            },
        ),
        ("POST", "/api/v1/deliveries/delivery-1/execute", {"actor": "human", "confirm": True}),
        ("POST", "/api/v1/deliveries/task-1/cancel", {"actor": "human"}),
        ("POST", "/api/v1/deliveries/delivery-1/feedback", {"actor": "human", "reply": "D"}),
        (
            "POST",
            "/api/v1/packs/design/preferences",
            {"actor": "human", "confirm": True, "work_mode": "remote_only"},
        ),
        (
            "POST",
            "/api/v1/packs/design/suggestions/confirm",
            {"actor": "human", "confirm": True, "selected_suggestions": ["sug_x"]},
        ),
        ("POST", "/api/v1/risk/resume", {"actor": "human"}),
    ]
    for method, path, payload in routes:
        for credential in (None, "wrong-token-not-this-instance-0000"):
            status, answer = raw(
                service.port,
                method,
                path,
                payload,
                credential=credential,
            )
            assert status == 401, (method, path, credential, status, answer)
            assert answer["error"] == "unauthorized"
    after = {
        "runs": scalar(service, "SELECT COUNT(*) FROM runs"),
        "leads": scalar(service, "SELECT COUNT(*) FROM leads"),
        "deliveries": scalar(service, "SELECT COUNT(*) FROM deliveries"),
        "authorizations": scalar(service, "SELECT COUNT(*) FROM authorizations"),
        "exports": scalar(service, "SELECT COUNT(*) FROM export_logs"),
    }
    assert after == before
    assert not (service.context.base_dir / "config" / "feedback_overrides" / "design.json").exists()
    risk = RiskGuard(service.context).state.read()
    assert risk.get("wall") is not True
