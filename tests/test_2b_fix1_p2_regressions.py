"""2B fix1 P2 regressions: lifetime cap, corrupt restart, trial redaction."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate
from deepsale.workspace import WorkspaceContext
from p2a_harness import settings as service_settings
from p2a_harness import start_single
from p2b_harness import (
    FakeLLM,
    FakeTikHub,
    bsk_secrets_lines,
    llm_secrets_lines,
    make_bsk_home,
)


def test_tikhub_trial_42_request_cap_spans_driver_instances(tmp_path) -> None:
    context = WorkspaceContext.open(
        tmp_path / "cap" / "inst", mode="self-hosted", client="default", create=True
    )
    context.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=synthetic\n", encoding="utf-8"
    )
    gate = EgressGate(context)
    gate.budget.set_budget(100)
    gate.open()
    trial = tikhub.ensure_trial_setting(
        context, max_requests=42, budget_cents=42
    )
    assert trial["max_requests"] == 42 and trial["budget_cents"] == 42
    fake = FakeTikHub(
        handler=lambda *args: {
            "status": 200,
            "json": {"code": 200, "data": {"items": []}},
            "error": None,
        }
    )
    for _ in range(2):
        driver = tikhub.TikHubDriver(context, transport=fake)
        for _ in range(21):
            driver.search_notes("设计")
    assert len(fake.calls) == 42
    third = tikhub.TikHubDriver(context, transport=fake)
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        third.search_notes("设计")
    assert caught.value.reason == "request_limit_reached"
    assert len(fake.calls) == 42
    assert gate.budget.snapshot()["spent"] == 42
    assert gate.budget.snapshot()["reserved"] == 0


def test_service_restart_with_corrupt_budget_stays_locked(tmp_path) -> None:
    root = tmp_path / "restart"
    context = WorkspaceContext.open(
        root, mode="self-hosted", client="default", create=True
    )
    context.secrets_path.write_text(
        "\n".join(llm_secrets_lines() + ["DEEPSALE_TIKHUB_API_KEY=synthetic"])
        + "\n",
        encoding="utf-8",
    )
    gate = EgressGate(context)
    gate.budget.set_budget(3)
    gate.open()
    path = context.base_dir / "run" / "budget.json"
    path.write_text(
        '{"budget":3,"spent":2,"reserved":1,"reservations":{}}', encoding="utf-8"
    )
    before = path.read_bytes()
    fake = FakeTikHub()
    handle = start_single(
        root, settings=service_settings(tikhub_transport=fake, llm_opener=FakeLLM())
    )
    try:
        snapshot = EgressGate(handle.context).budget.snapshot()
        assert snapshot["available"] == 0 and snapshot.get("abnormal") is True
        assert path.read_bytes() == before
        readiness = handle.client().v1_readiness()
        view = next(item for item in readiness["sources"] if item["id"] == "tikhub")
        assert view["available"] is False
        assert view["reason"] == "budget_state_abnormal"
        with pytest.raises(Exception) as caught:
            handle.client().v1_start_run(
                {"pack": {"name": "design", "version": "1.0.0"}, "source": "tikhub"}
            )
        assert "source_not_available" in str(caught.value)
        assert fake.calls == []
        assert path.read_bytes() == before
    finally:
        handle.stop()


def test_trial_verify_failure_exits_nonzero_and_redacts_paths(tmp_path) -> None:
    tool = Path(__file__).resolve().parent.parent / "tools" / "first_trial.py"
    root = tmp_path / "trial-root"
    prepared = subprocess.run(
        [sys.executable, "-B", str(tool), "--prepare", "--root", str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
    home = make_bsk_home(tmp_path, name="bsk-trial")
    (root / "workspaces" / "default" / "secrets.env").write_text(
        "\n".join(
            bsk_secrets_lines(home)
            + llm_secrets_lines()
            + ["DEEPSALE_TIKHUB_API_KEY=synthetic"]
        )
        + "\n",
        encoding="utf-8",
    )
    done = subprocess.run(
        [
            sys.executable,
            "-B",
            str(tool),
            "--root",
            str(root),
            "--status-only",
            "--verify-lead",
            "absent",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == 5, done.stdout + done.stderr
    payload = json.loads(done.stdout)
    assert payload["ok"] is False and payload["verify_ok"] is False
    assert payload["verify"][0]["allowed"] is False
    assert payload["root"] == "redacted"
    assert str(root) not in done.stdout
    assert str(home) not in done.stdout
    assert "fake-judge-key" not in done.stdout
    assert payload["data_check"]["db_file"] == "workspaces/default/deepsale.db"
