"""Phase 2B: isolated first-trial entry safety and privacy-redacted summary."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from p2b_harness import bsk_secrets_lines, llm_secrets_lines, make_bsk_home

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "first_trial.py"


def _run(*args):
    return subprocess.run(
        [sys.executable, "-B", str(TOOL), *args],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def _load_module():
    spec = importlib.util.spec_from_file_location("first_trial_tool", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_trial_prepare_creates_workspace_and_prints_key_names_only(tmp_path) -> None:
    root = tmp_path / "trial-root"
    done = _run("--prepare", "--root", str(root))
    assert done.returncode == 0, done.stdout + done.stderr
    payload = json.loads(done.stdout)
    assert payload["ok"] is True and payload["prepared"] is True
    secrets_path = Path(payload["secrets_path"])
    assert secrets_path == root / "workspaces" / "default" / "secrets.env"
    assert payload["secrets_present"] is False
    assert "DEEPSALE_LLM_API_KEY" in payload["required_keys"]
    assert "DEEPSALE_BSK_HOME" in payload["required_keys"]
    assert (root / "workspaces" / "default").is_dir()
    assert not secrets_path.exists()


def test_trial_refuses_unsafe_roots_before_creating_anything(tmp_path, monkeypatch) -> None:
    done = _run("--prepare", "--root", str(REPO))
    assert done.returncode == 2
    assert json.loads(done.stdout)["error"] == "git_root_forbidden"

    relative = _run("--prepare", "--root", "relative/trial")
    assert relative.returncode == 2
    assert json.loads(relative.stdout)["error"] == "root_must_be_absolute"

    default_home = _run("--prepare", "--root", str(Path.home() / ".bsk" / "trial"))
    assert default_home.returncode == 2
    assert json.loads(default_home.stdout)["error"] == "default_host_directory_forbidden"

    monkeypatch.setenv("DSH_HOME", str(tmp_path / "host-dsh"))
    blocked = _run("--prepare", "--root", str(tmp_path / "host-dsh" / "trial"))
    assert blocked.returncode == 2
    assert json.loads(blocked.stdout)["error"] == "default_host_directory_forbidden"


def test_trial_requires_secrets_and_paid_flags_without_leaking_values(tmp_path) -> None:
    root = tmp_path / "trial-root"
    assert _run("--prepare", "--root", str(root)).returncode == 0
    missing = _run("--root", str(root), "--status-only")
    assert missing.returncode == 2
    assert json.loads(missing.stdout)["error"] == "workspace_secrets_missing"

    home = tmp_path / "bsk-home"
    home.mkdir()
    secret_value = "fake-judge-key-0000"
    secrets_path = root / "workspaces" / "default" / "secrets.env"
    secrets_path.write_text(
        "\n".join(
            [
                "DEEPSALE_LLM_BASE_URL=http://127.0.0.1:9/v1",
                "DEEPSALE_LLM_API_KEY=" + secret_value,
                "DEEPSALE_LLM_MODEL=test-model",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    incomplete = _run("--root", str(root), "--status-only")
    assert incomplete.returncode == 2
    body = json.loads(incomplete.stdout)
    assert body["error"] == "workspace_secrets_incomplete"
    assert "DEEPSALE_BSK_HOME" in body["missing_keys"]
    assert secret_value not in incomplete.stdout

    secrets_path.write_text(
        "\n".join(
            [
                "DEEPSALE_LLM_BASE_URL=http://127.0.0.1:9/v1",
                "DEEPSALE_LLM_API_KEY=" + secret_value,
                "DEEPSALE_LLM_MODEL=test-model",
                "DEEPSALE_BSK_HOME=" + str(home),
                "DEEPSALE_BSK_BROWSER=b-1",
                "DEEPSALE_BSK_SCOPE=scope-1",
                "DEEPSALE_BSK_DEDICATED=1",
                "DEEPSALE_TIKHUB_API_KEY=fake-tikhub-key-0000",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    paid = _run("--root", str(root), "--source", "tikhub", "--status-only")
    assert paid.returncode == 2
    assert json.loads(paid.stdout)["error"] == "paid_source_requires_explicit_enable_and_confirm"
    assert "fake-tikhub-key-0000" not in paid.stdout


def test_trial_status_only_redacts_and_reports_data_paths(tmp_path) -> None:
    root = tmp_path / "trial-root"
    assert _run("--prepare", "--root", str(root)).returncode == 0
    home = tmp_path / "bsk-home"
    home.mkdir()
    secret_value = "fake-judge-key-0000"
    secrets_path = root / "workspaces" / "default" / "secrets.env"
    secrets_path.write_text(
        "\n".join(
            [
                "DEEPSALE_LLM_BASE_URL=http://127.0.0.1:9/v1",
                "DEEPSALE_LLM_API_KEY=" + secret_value,
                "DEEPSALE_LLM_MODEL=test-model",
                "DEEPSALE_BSK_HOME=" + str(home),
                "DEEPSALE_BSK_BROWSER=b-1",
                "DEEPSALE_BSK_SCOPE=scope-1",
                "DEEPSALE_BSK_DEDICATED=1",
                "DEEPSALE_BSK_MAX_TOTAL_LOADS=4",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    done = _run("--root", str(root), "--status-only")
    assert done.returncode == 0, done.stdout + done.stderr
    summary = json.loads(done.stdout)
    assert summary["ok"] is True and summary["blocked"] is None
    assert summary["runs"] == []
    assert summary["source"] == "bsk"
    assert summary["readiness"]["judge"]["real_model_ready"] is True
    bsk = next(item for item in summary["readiness"]["sources"] if item["id"] == "bsk")
    assert bsk["available"] is True and bsk["configured"] is True
    assert "limits" in bsk and bsk["limits"]["max_comments"] == 10
    assert summary["workspace"]["storage"]["db_path"].endswith("deepsale.db")
    assert Path(summary["data_check"]["db_file"]).name == "deepsale.db"
    assert Path(summary["data_check"]["exports_dir"]).name == "exports"
    assert summary["data_check"]["summary_file"] == "trial-summary.json"
    assert summary["root"] == "redacted"
    assert not Path(summary["workspace"]["storage"]["db_path"]).is_absolute()
    assert (root / summary["data_check"]["summary_file"]).is_file()
    text = done.stdout
    assert secret_value not in text
    assert "http://127.0.0.1:9/v1" not in text
    assert str(home) not in text
    assert "b-1" not in text and "scope-1" not in text
    assert str(root) not in text


def test_trial_redaction_helper_drops_unexpected_fields() -> None:
    module = _load_module()
    raw = {
        "mode": "real",
        "judge": {
            "mode": "real_model_configured",
            "status": "configured",
            "real_model_configured": True,
            "real_model_ready": True,
            "api_key": "fake-key-must-not-leak",
            "base_url": "http://private.invalid/v1",
        },
        "risk": {"walled": False, "rounds_today": 1, "api_key": "fake-key-must-not-leak"},
        "sources": [
            {
                "id": "bsk",
                "available": True,
                "configured": True,
                "status": "ready",
                "home": "/private/home",
                "credential": "fake-key-must-not-leak",
                "limits": {"max_comments": 4, "secret": "fake-key-must-not-leak"},
            },
            {
                "id": "tikhub",
                "available": False,
                "budget": {"budget_cents": 42, "hidden": "fake-key-must-not-leak"},
                "cost_usd": "0.01",
            },
        ],
    }
    cleaned = module._redacted_readiness(raw)
    text = json.dumps(cleaned, ensure_ascii=False)
    assert "fake-key-must-not-leak" not in text
    assert "private.invalid" not in text
    assert "/private/home" not in text
    assert cleaned["sources"][0]["limits"] == {"max_comments": 4}
    assert cleaned["sources"][1]["budget"] == {"budget_cents": 42}
    assert "home" not in cleaned["sources"][0]
    assert "credential" not in cleaned["sources"][0]


def test_trial_tikhub_requires_exact_042_and_keeps_explicit_trial_cap(tmp_path) -> None:
    root = tmp_path / "trial-tikhub"
    assert _run("--prepare", "--root", str(root)).returncode == 0
    home = make_bsk_home(tmp_path, name="bsk-trial-home")
    secrets_path = root / "workspaces" / "default" / "secrets.env"
    secrets_path.write_text(
        "\n".join(
            bsk_secrets_lines(home)
            + llm_secrets_lines()
            + ["DEEPSALE_TIKHUB_API_KEY=fake-tikhub-key-0000"]
        )
        + "\n",
        encoding="utf-8",
    )
    trial_path = root / "workspaces" / "default" / "run" / "tikhub_trial.json"

    wrong = _run(
        "--root",
        str(root),
        "--status-only",
        "--source",
        "tikhub",
        "--enable-paid",
        "--confirm-paid",
        "--budget-usd",
        "0.43",
    )
    assert wrong.returncode == 2
    assert json.loads(wrong.stdout)["error"] == "trial_budget_must_equal_0.42"
    assert not trial_path.exists()
    assert "fake-tikhub-key-0000" not in wrong.stdout

    ok = _run(
        "--root",
        str(root),
        "--status-only",
        "--source",
        "tikhub",
        "--enable-paid",
        "--confirm-paid",
        "--budget-usd",
        "0.42",
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    summary = json.loads(ok.stdout)
    assert summary["ok"] is True
    trial = json.loads(trial_path.read_text(encoding="utf-8"))
    assert trial["version"] == 1
    assert trial["max_requests"] == 42 and trial["budget_cents"] == 42
    assert summary["paid_source"]["trial"]["max_requests"] == 42
    assert summary["paid_source"]["trial"]["budget_cents"] == 42
    assert summary["paid_source"]["budget"]["budget_cents"] == 42
    assert "fake-tikhub-key-0000" not in ok.stdout

    # A pre-existing lower explicit cap is never auto-raised by the tool.
    lowered = dict(trial)
    lowered["max_requests"] = 30
    lowered["budget_cents"] = 30
    trial_path.write_text(json.dumps(lowered), encoding="utf-8")
    before = trial_path.read_bytes()
    kept = _run(
        "--root",
        str(root),
        "--status-only",
        "--source",
        "tikhub",
        "--enable-paid",
        "--confirm-paid",
        "--budget-usd",
        "0.42",
    )
    assert kept.returncode == 0, kept.stdout + kept.stderr
    kept_summary = json.loads(kept.stdout)
    assert kept_summary["paid_source"]["trial"]["max_requests"] == 30
    assert kept_summary["paid_source"]["trial"]["budget_cents"] == 30
    assert kept_summary["paid_source"]["budget"]["budget_cents"] == 30
    assert trial_path.read_bytes() == before

    trial_path.write_text("{broken", encoding="utf-8")
    broken_before = trial_path.read_bytes()
    broken = _run(
        "--root",
        str(root),
        "--status-only",
        "--source",
        "tikhub",
        "--enable-paid",
        "--confirm-paid",
        "--budget-usd",
        "0.42",
    )
    assert broken.returncode == 2
    assert json.loads(broken.stdout)["error"] == "trial_state_abnormal"
    assert trial_path.read_bytes() == broken_before
