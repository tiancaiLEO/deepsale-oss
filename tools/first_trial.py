#!/usr/bin/env python3
"""Isolated first-trial entry for Phase 2B real sources.

Runs the real engine on one explicit, isolated instance root, asks the real
``/runs`` route for the ``design`` and ``travel`` packs (BSK free line by
default), waits for each run, and writes a privacy-redacted summary. It never
reads or writes a default DSH/BSK home, never prints credentials or raw source
content, never bypasses the 40-minute batch interval or the persisted load cap,
and never makes a TikHub request unless the operator explicitly enables and
confirms the paid source with a positive budget.

Typical flow (isolated directory prepared by the operator):

  1. python -B tools/first_trial.py --prepare --root <abs-isolated-root>
     Fill <root>/workspaces/default/secrets.env with the LLM and BSK keys
     printed by --prepare (values are never printed).
  2. python -B tools/first_trial.py --root <abs-isolated-root> --packs design
     After at least 40 minutes (or with --wait-between):
     python -B tools/first_trial.py --root <abs-isolated-root> --packs travel
  3. The summary JSON contains readiness, run counts, redacted errors and the
     local data-check paths (deepsale.db / exports); it excludes credentials,
     private keys, raw posts, comments, authors and link query tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from decimal import Decimal, InvalidOperation
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CORE = REPO / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

SAFE_PACKS = ("design", "travel")
TERMINAL_STATUSES = ("completed", "stopped", "failed", "interrupted")
REQUIRED_LLM_KEYS = (
    "DEEPSALE_LLM_BASE_URL",
    "DEEPSALE_LLM_API_KEY",
    "DEEPSALE_LLM_MODEL",
)
REQUIRED_BSK_KEYS = (
    "DEEPSALE_BSK_HOME",
    "DEEPSALE_BSK_BROWSER",
    "DEEPSALE_BSK_SCOPE",
    "DEEPSALE_BSK_DEDICATED",
)
OPTIONAL_SECRET_KEYS = (
    "DEEPSALE_TIKHUB_API_KEY",
    "DEEPSALE_BSK_MAX_TOTAL_LOADS",
    "DEEPSALE_BSK_MAX_LINK_READS",
    "DEEPSALE_BSK_MIN_INTERVAL_S",
    "DEEPSALE_BSK_COOLDOWN_S",
    "DEEPSALE_BSK_MAX_SETTLE_STEPS",
    "DEEPSALE_BSK_SETTLE_DELAY_S",
    "DEEPSALE_LLM_TIMEOUT_S",
)
SAFE_TEXT = re.compile(r"^[A-Za-z0-9_.:,\-+= ]{0,160}$")
COUNT_KEYS = (
    "discovered_total",
    "posts_fetched",
    "comments_fetched",
    "fetched_total",
    "filtered_total",
    "judged_total",
    "pending_review",
    "rejected",
    "needs_rejudge",
    "technical_failures",
    "duplicates_skipped",
    "skipped_reads",
    "empty_searches",
    "early_stopped",
    "circuit_open",
    "budget_exhausted",
    "load_limit_reached",
    "model_calls",
    "cache_hits",
    "prefilter_rejects",
    "requests_made",
    "billable_requests",
    "cost_cents",
    "reused_searches",
    "reused_details",
    "reused_comments",
    "comment_backfills",
    "loads_used",
    "queries_planned",
    "queries_done",
    "leads_total",
    "observations_ingested",
    "observations_total",
    "searches_made",
    "details_made",
    "billable_requests",
)
BSK_OPTIONS = {
    "max_queries": 1,
    "max_notes": 1,
    "max_pages": 1,
    "include_comments": True,
    "max_comments": 4,
    "max_requests": 40,
    "max_retries": 0,
}
TIKHUB_OPTIONS = {
    "max_queries": 1,
    "max_notes": 10,
    "max_pages": 1,
    "include_comments": True,
    "max_comments": 20,
    "max_requests": 21,
    "max_retries": 0,
}
TRIAL_BUDGET_USD = "0.42"
TRIAL_BUDGET_CENTS = 42
TRIAL_MAX_REQUESTS = 42


class TrialError(RuntimeError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _validated_trial_budget(raw) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise TrialError("trial_budget_must_equal_0.42")
    try:
        amount = Decimal(raw.strip())
    except (InvalidOperation, ValueError):
        raise TrialError("trial_budget_must_equal_0.42") from None
    if (
        not amount.is_finite()
        or amount != Decimal(TRIAL_BUDGET_USD)
    ):
        raise TrialError("trial_budget_must_equal_0.42")
    return TRIAL_BUDGET_USD


def _safe_text(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    if len(text) > 160:
        text = text[:160]
    if not SAFE_TEXT.match(text):
        cleaned = re.sub(r"[^A-Za-z0-9_.:,\-+= ]+", "_", text)
        return cleaned[:160]
    return text


def _absolute_root(raw: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise TrialError("root_required")
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise TrialError("root_must_be_absolute")
    resolved = Path(os.path.realpath(candidate))
    if resolved == Path(resolved.anchor):
        raise TrialError("root_must_not_be_drive_root")
    home = Path(os.path.realpath(Path.home()))
    forbidden: list[Path] = []
    for name in (".dsh", ".dsh-home", ".dsh-agents", ".bsk", ".deepseek"):
        forbidden.append(home / name)
    for env_key in ("DSH_HOME", "DSH_AGENTS_HOME", "BSK_HOME"):
        value = os.environ.get(env_key)
        if isinstance(value, str) and value.strip():
            forbidden.append(Path(os.path.realpath(Path(value).expanduser())))
    for path in forbidden:
        if resolved == path or path in resolved.parents:
            raise TrialError("default_host_directory_forbidden")
    if resolved == home:
        raise TrialError("home_as_root_forbidden")
    if resolved == Path(os.path.realpath(REPO)) or (resolved / ".git").exists():
        raise TrialError("git_root_forbidden")
    return resolved


def _workspace_secrets(root: Path) -> Path:
    return root / "workspaces" / "default" / "secrets.env"


def _missing_secret_names(context, source: str) -> list[str]:
    required = list(REQUIRED_LLM_KEYS) + list(REQUIRED_BSK_KEYS)
    if source == "tikhub":
        required.append("DEEPSALE_TIKHUB_API_KEY")
    missing: list[str] = []
    for name in required:
        try:
            value = context.read_credential(name)
        except Exception:
            value = None
        if not isinstance(value, str) or not value.strip():
            missing.append(name)
    return missing


def _prepare(root: Path) -> dict:
    from deepsale.workspace import WorkspaceContext

    context = WorkspaceContext.open(
        root, mode="self-hosted", client="default", create=True
    )
    secrets_path = context.secrets_path
    exists = secrets_path.is_file()
    return {
        "ok": True,
        "prepared": True,
        "root": str(root),
        "secrets_path": str(secrets_path),
        "secrets_present": exists,
        "required_keys": list(REQUIRED_LLM_KEYS) + list(REQUIRED_BSK_KEYS),
        "optional_keys": list(OPTIONAL_SECRET_KEYS),
        "paid_key_required_only_for_tikhub": "DEEPSALE_TIKHUB_API_KEY",
        "notice": (
            "请仅在本工作区 secrets.env 中填写键值；本工具不会回显或记录任何值，"
            "也不会读取进程环境或默认宿主目录。BSK 需先由人工在隔离浏览器完成登录。"
        ),
    }


def _redacted_readiness(readiness: dict) -> dict:
    judge = readiness.get("judge") or {}
    risk = readiness.get("risk") or {}
    sources = []
    for item in readiness.get("sources") or []:
        if not isinstance(item, dict):
            continue
        entry = {
            "id": _safe_text(item.get("id")),
            "available": bool(item.get("available")),
            "configured": bool(item.get("configured")),
            "status": _safe_text(item.get("status")),
            "reason": _safe_text(item.get("reason")),
            "synthetic": bool(item.get("synthetic")),
        }
        for key in ("missing_keys", "login_guide", "detail", "login_status", "ocr"):
            if key in item:
                entry[key] = item.get(key)
        limits = item.get("limits")
        if isinstance(limits, dict):
            entry["limits"] = {
                key: limits.get(key)
                for key in (
                    "max_searches_per_round",
                    "max_details_per_round",
                    "max_comments",
                    "pagination",
                    "retry",
                    "min_batch_interval_s",
                    "max_total_loads",
                    "loads_used",
                    "loads_remaining",
                    "batch_cooldown_remaining_s",
                    "cooldown_remaining_s",
                    "failure_streak",
                    "failure_threshold",
                    "max_settle_steps",
                    "max_requests",
                    "batch_max_requests",
                    "trial_max_requests",
                    "trial_budget_cents",
                    "max_retries_default",
                )
                if key in limits
            }
            if "max_requests" in limits:
                entry["limits"].setdefault("max_requests", limits["max_requests"])
        trial = item.get("trial")
        if isinstance(trial, dict):
            entry["trial"] = {
                key: trial.get(key)
                for key in (
                    "active",
                    "max_requests",
                    "budget_cents",
                    "requests_used",
                    "requests_remaining",
                    "budget_remaining_cents",
                )
                if key in trial
            }
        budget = item.get("budget")
        if isinstance(budget, dict):
            entry["budget"] = {
                key: budget.get(key)
                for key in (
                    "budget_cents",
                    "spent_cents",
                    "reserved_cents",
                    "available_cents",
                    "budget_usd",
                    "spent_usd",
                    "reserved_usd",
                    "available_usd",
                )
                if key in budget
            }
        for key in ("cost_cents", "cost_usd", "unit_cost_floor_cents", "enabled"):
            if key in item:
                entry[key] = item.get(key)
        sources.append(entry)
    return {
        "mode": _safe_text(readiness.get("mode")),
        "sample_mode": bool(readiness.get("sample_mode")),
        "synthetic_only": bool(readiness.get("synthetic_only")),
        "real_integrations_ready": bool(readiness.get("real_integrations_ready")),
        "judge": {
            "mode": _safe_text(judge.get("mode")),
            "status": _safe_text(judge.get("status")),
            "real_model_configured": bool(judge.get("real_model_configured")),
            "real_model_ready": bool(judge.get("real_model_ready")),
            "error_code": _safe_text(judge.get("error_code")),
        },
        "risk": {
            "walled": bool(risk.get("walled")),
            "wall_reason": _safe_text(risk.get("wall_reason")),
            "blocked_reason": _safe_text(risk.get("blocked_reason")),
            "rounds_today": risk.get("rounds_today"),
            "daily_limit": risk.get("daily_limit"),
            "risk_hits": risk.get("risk_hits"),
            "cooldown_s": risk.get("cooldown_s"),
            "can_resume": bool(risk.get("can_resume")),
        },
        "sources": sources,
    }


def _redacted_run(pack: str, version: str, source: str, document: dict) -> dict:
    counts = document.get("counts") if isinstance(document.get("counts"), dict) else {}
    terminal = document.get("status") in TERMINAL_STATUSES
    selected_counts = {}
    for key in dict.fromkeys(COUNT_KEYS):
        if key in counts:
            value = counts.get(key)
            selected_counts[key] = (
                (value if isinstance(value, bool) else int(value or 0))
                if terminal
                else None
            )
    return {
        "pack": pack,
        "version": version,
        "source": source,
        "run_id": document.get("run_id"),
        "status": _safe_text(document.get("status")),
        "stage": _safe_text(document.get("stage")),
        "synthetic": bool(document.get("synthetic")),
        "error": _safe_text(document.get("error")),
        "counts": selected_counts,
        "counts_complete": terminal,
        "stop_requested": bool(document.get("stop_requested")),
        "created_at": _safe_text(document.get("created_at")),
        "started_at": _safe_text(document.get("started_at")),
        "finished_at": _safe_text(document.get("finished_at")),
    }


def _redacted_relative_path(value, root: Path):
    if not isinstance(value, str) or not value:
        return value
    try:
        candidate = Path(value)
        if candidate.is_absolute():
            relative = candidate.resolve().relative_to(Path(root).resolve())
            return relative.as_posix()
    except Exception:
        return "redacted"
    return candidate.as_posix()


def _redacted_workspace(workspace: dict, *, root: Path | None = None) -> dict:
    storage = workspace.get("storage") if isinstance(workspace.get("storage"), dict) else {}
    paths = []
    for entry in workspace.get("paths") or []:
        if isinstance(entry, dict):
            paths.append(
                {
                    "label": entry.get("label"),
                    "path": (
                        _redacted_relative_path(entry.get("path"), root)
                        if root is not None
                        else "redacted"
                    ),
                }
            )
    return {
        "paths": paths,
        "storage": {
            "base_dir": (
                _redacted_relative_path(storage.get("base_dir"), root)
                if root is not None
                else "redacted"
            ),
            "db_path": (
                _redacted_relative_path(storage.get("db_path"), root)
                if root is not None
                else "redacted"
            ),
            "exports_dir": (
                _redacted_relative_path(storage.get("exports_dir"), root)
                if root is not None
                else "redacted"
            ),
            "db_size_bytes": storage.get("db_size_bytes"),
            "export_count": storage.get("export_count"),
        },
    }


def _find_pack(packs: list, name: str) -> str:
    entries = [
        item
        for item in packs
        if isinstance(item, dict) and item.get("name") == name and item.get("version")
    ]
    if not entries:
        raise TrialError("pack_not_found:%s" % name)
    return str(entries[0]["version"])


def _wait_for_run(client, run_id: str, timeout_s: float) -> dict:
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = client.v1_run(run_id).get("run") or {}
        if last.get("status") in TERMINAL_STATUSES:
            return last
        time.sleep(0.25)
    return last or {}


def _summary_payload(
    *,
    root: Path,
    readiness: dict,
    workspace: dict,
    runs: list,
    blocked: str | None,
    source: str,
    paid_state: dict | None,
    verify_results: list,
) -> dict:
    verify_ok = all(bool(item.get("allowed")) for item in verify_results)
    return {
        "ok": blocked is None and verify_ok,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "root": "redacted",
        "source": source,
        "blocked": blocked,
        "verify_ok": verify_ok,
        "readiness": _redacted_readiness(readiness),
        "workspace": _redacted_workspace(workspace, root=root),
        "paid_source": paid_state,
        "runs": runs,
        "verify": verify_results,
        "data_check": {
            "db_file": "workspaces/default/deepsale.db",
            "exports_dir": "workspaces/default/exports",
            "summary_file": None,
        },
        "redaction": {
            "excluded": [
                "credentials",
                "private endpoints",
                "query tokens",
                "raw posts",
                "raw comments",
                "author identities",
                "raw model responses",
            ]
        },
    }


def _write_summary(path: Path, payload: dict) -> None:
    payload.setdefault("data_check", {})["summary_file"] = path.name
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(path.name + ".tmp-%d" % os.getpid())
    scratch.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(scratch, path)


def _reconcile_final_state(context, readiness, paid_state, runs) -> None:
    """Refresh summary counters from the settled workspace ledger after stop."""
    from deepsale import drivers as drivers_module
    from deepsale import runs as runs_module
    from deepsale.store import Store

    if runs:
        try:
            store = Store.open(context)
            try:
                for entry in runs:
                    run_id = entry.get("run_id")
                    if not run_id:
                        continue
                    final_doc = runs_module.get_run(store, run_id, context.workspace)
                    if isinstance(final_doc, dict) and final_doc:
                        updated = _redacted_run(
                            entry.get("pack"),
                            entry.get("version"),
                            entry.get("source") or "bsk",
                            final_doc,
                        )
                        updated["run_id"] = run_id
                        entry.clear()
                        entry.update(updated)
            finally:
                store.close()
        except Exception:
            pass
    if not isinstance(readiness, dict):
        return
    sources = readiness.get("sources")
    if not isinstance(sources, list):
        sources = []
        readiness["sources"] = sources
    for source_id in ("bsk", "tikhub"):
        try:
            status = drivers_module.source_status(source_id, context)
            view = _redacted_readiness({"sources": [status]})["sources"][0]
        except Exception:
            continue
        for index, item in enumerate(sources):
            if isinstance(item, dict) and item.get("id") == source_id:
                sources[index] = view
                break
        else:
            sources.append(view)
        if source_id == "tikhub" and isinstance(paid_state, dict):
            paid_state["budget"] = view.get("budget")
            paid_state["trial"] = view.get("trial")
            for key in ("configured", "available", "status", "reason", "enabled"):
                if key in view:
                    paid_state[key] = view.get(key)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Absolute isolated instance root")
    parser.add_argument("--prepare", action="store_true", help="Create workspace scaffold and print required key names only")
    parser.add_argument("--status-only", action="store_true", help="Read readiness/workspace/status without starting a run")
    parser.add_argument("--packs", default="", help="Comma-separated subset of design,travel (default both)")
    parser.add_argument("--source", default="bsk", choices=["bsk", "tikhub"])
    parser.add_argument("--goal", default="")
    parser.add_argument("--city", default="")
    parser.add_argument("--task-id", default="")
    parser.add_argument("--wait-between", action="store_true", help="Wait out the persisted 40-minute BSK batch interval between packs")
    parser.add_argument("--run-timeout", type=float, default=600.0)
    parser.add_argument("--summary", default="")
    parser.add_argument("--enable-paid", action="store_true")
    parser.add_argument("--confirm-paid", action="store_true")
    parser.add_argument("--budget-usd", default="0.42")
    parser.add_argument("--verify-lead", action="append", default=[])
    args = parser.parse_args(argv)

    try:
        root = _absolute_root(args.root)
    except TrialError as error:
        print(json.dumps({"ok": False, "error": error.reason}, ensure_ascii=False))
        return 2
    summary_path = Path(args.summary) if args.summary else root / "trial-summary.json"
    if args.summary and not summary_path.is_absolute():
        print(json.dumps({"ok": False, "error": "summary_must_be_absolute"}, ensure_ascii=False))
        return 2

    if args.prepare:
        try:
            result = _prepare(root)
        except Exception as error:
            print(json.dumps({"ok": False, "error": type(error).__name__}, ensure_ascii=False))
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    raw_packs = (
        [item.strip() for item in args.packs.split(",") if item.strip()]
        if args.packs
        else ([] if args.status_only else list(SAFE_PACKS))
    )
    packs = list(dict.fromkeys(raw_packs))
    invalid = [name for name in packs if name not in SAFE_PACKS]
    if invalid:
        print(json.dumps({"ok": False, "error": "pack_not_allowed", "packs": invalid}, ensure_ascii=False))
        return 2
    if not args.status_only and not packs:
        print(json.dumps({"ok": False, "error": "no_packs_requested"}, ensure_ascii=False))
        return 2
    if args.task_id and len(packs) > 1:
        print(
            json.dumps(
                {"ok": False, "error": "task_id_multiple_packs"},
                ensure_ascii=False,
            )
        )
        return 2

    from deepsale.launcher import ServiceError, start_service
    from deepsale.service import _Settings
    from deepsale.workspace import WorkspaceContext

    secrets_path = _workspace_secrets(root)
    if not secrets_path.is_file():
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "workspace_secrets_missing",
                    "secrets_path": str(secrets_path),
                    "hint": "Run --prepare first, then fill the printed key names in this isolated file.",
                },
                ensure_ascii=False,
            )
        )
        return 2
    try:
        context = WorkspaceContext.open(
            root, mode="self-hosted", client="default", create=True
        )
    except Exception as error:
        print(json.dumps({"ok": False, "error": type(error).__name__}, ensure_ascii=False))
        return 2
    missing = _missing_secret_names(context, args.source)
    if missing:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "workspace_secrets_incomplete",
                    "missing_keys": missing,
                    "secrets_path": str(secrets_path),
                },
                ensure_ascii=False,
            )
        )
        return 2

    if args.source == "tikhub" and not (args.enable_paid and args.confirm_paid):
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "paid_source_requires_explicit_enable_and_confirm",
                },
                ensure_ascii=False,
            )
        )
        return 2

    budget_usd = TRIAL_BUDGET_USD
    if args.source == "tikhub":
        try:
            budget_usd = _validated_trial_budget(args.budget_usd)
        except TrialError as error:
            print(
                json.dumps(
                    {"ok": False, "error": error.reason},
                    ensure_ascii=False,
                )
            )
            return 2
        from deepsale.drivers import xhs_tikhub

        try:
            effective_trial = xhs_tikhub.ensure_trial_setting(
                context,
                max_requests=TRIAL_MAX_REQUESTS,
                budget_cents=TRIAL_BUDGET_CENTS,
            )
            budget_usd = xhs_tikhub.cents_to_usd(
                int(effective_trial["budget_cents"])
            )
        except xhs_tikhub.TikHubTrialError as error:
            print(
                json.dumps(
                    {"ok": False, "error": _safe_text(error.reason)},
                    ensure_ascii=False,
                )
            )
            return 2

    handle = None
    exit_code = 0
    summary = None
    runs_out: list = []
    verify_out: list = []
    blocked: str | None = None
    paid_state = None
    try:
        try:
            handle = start_service(
                root,
                mode="self-hosted",
                client="default",
                settings=_Settings(run_step_delay=0.0),
            )
        except ServiceError as error:
            print(json.dumps({"ok": False, "error": "service_start_failed", "detail": _safe_text(str(error))}, ensure_ascii=False))
            return 2
        if int(handle.port) == 8520:
            print(json.dumps({"ok": False, "error": "reserved_port_forbidden"}, ensure_ascii=False))
            return 2
        client = handle.client()
        readiness = client.v1_readiness()
        workspace = client.v1_workspace()
        paused = None

        if args.source == "tikhub":
            try:
                answer = client.v1_configure_source(
                    {
                        "actor": "human",
                        "confirm": True,
                        "source": "tikhub",
                        "enabled": True,
                        "budget_usd": budget_usd,
                    }
                )
                redacted_source = _redacted_readiness(
                    {
                        "sources": [
                            {
                                "id": "tikhub",
                                "budget": answer.get("budget"),
                                "cost_cents": answer.get("cost_cents"),
                            }
                        ]
                    }
                )["sources"][0]
                paid_state = {
                    "enabled": bool(answer.get("enabled")),
                    "configured": bool(answer.get("configured")),
                    "available": bool(answer.get("available")),
                    "status": _safe_text(answer.get("status")),
                    "reason": _safe_text(answer.get("reason")),
                    "budget": redacted_source.get("budget"),
                    "cost_cents": redacted_source.get("cost_cents"),
                }
                trial_view = answer.get("trial")
                if isinstance(trial_view, dict):
                    paid_state["trial"] = {
                        key: trial_view.get(key)
                        for key in (
                            "active",
                            "max_requests",
                            "budget_cents",
                            "requests_used",
                            "requests_remaining",
                            "budget_remaining_cents",
                        )
                        if key in trial_view
                    }
            except Exception as error:
                blocked = "paid_configuration_failed:%s" % _safe_text(getattr(error, "code", type(error).__name__))
                paid_state = {"enabled": False, "error": _safe_text(getattr(error, "code", type(error).__name__))}
            readiness = client.v1_readiness()

        if not args.status_only and blocked is None:
            try:
                pack_list = client.v1_packs().get("packs") or []
            except Exception:
                pack_list = []
            for pack in packs:
                try:
                    version = _find_pack(pack_list, pack)
                except TrialError as error:
                    blocked = error.reason
                    break
                # Check readiness right before each batch; never bypass limits.
                readiness = client.v1_readiness()
                source_view = next(
                    (
                        item
                        for item in (readiness.get("sources") or [])
                        if isinstance(item, dict) and item.get("id") == args.source
                    ),
                    {},
                )
                limits = source_view.get("limits") if isinstance(source_view, dict) else {}
                remaining = (
                    int(limits.get("batch_cooldown_remaining_s") or 0)
                    if isinstance(limits, dict)
                    else 0
                )
                if not source_view.get("available") and args.source == "bsk" and source_view.get("reason") == "batch_cooldown" and args.wait_between:
                    while remaining > 0:
                        time.sleep(min(remaining + 1, 300))
                        readiness = client.v1_readiness()
                        source_view = next(
                            (
                                item
                                for item in (readiness.get("sources") or [])
                                if isinstance(item, dict) and item.get("id") == args.source
                            ),
                            {},
                        )
                        limits = source_view.get("limits") if isinstance(source_view, dict) else {}
                        remaining = int(limits.get("batch_cooldown_remaining_s") or 0) if isinstance(limits, dict) else 0
                if not source_view.get("available"):
                    blocked = "source_not_available:%s" % _safe_text(source_view.get("reason") or source_view.get("status"))
                    break
                judge_ready = bool((readiness.get("judge") or {}).get("real_model_ready"))
                if not judge_ready:
                    blocked = "judge_not_configured"
                    break
                payload = {
                    "pack": {"name": pack, "version": version},
                    "source": args.source,
                    "options": dict(BSK_OPTIONS if args.source == "bsk" else TIKHUB_OPTIONS),
                }
                if args.goal:
                    payload["goal"] = args.goal
                if args.city:
                    payload["city"] = args.city
                if args.task_id:
                    payload["task_id"] = args.task_id
                try:
                    started = client.v1_start_run(payload)
                except Exception as error:
                    code = getattr(error, "code", None) or type(error).__name__
                    detail = getattr(error, "detail", "") or str(error)
                    blocked = "run_start_refused:%s:%s" % (_safe_text(code), _safe_text(detail))
                    break
                run_id = started.get("run_id")
                document = _wait_for_run(client, run_id, max(1.0, float(args.run_timeout)))
                if document.get("status") not in TERMINAL_STATUSES:
                    try:
                        client.v1_stop_run(run_id, {})
                    except Exception:
                        try:
                            client.v1_stop_run(run_id)
                        except Exception:
                            pass
                    document = _wait_for_run(client, run_id, 5.0)
                normalized = _redacted_run(pack, version, args.source, document)
                normalized["run_id"] = run_id
                runs_out.append(normalized)
                if document.get("status") != "completed":
                    blocked = "run_not_completed:%s:%s" % (
                        _safe_text(document.get("status")),
                        _safe_text(document.get("error")),
                    )
                    # Stop immediately on a circuit/human wall, budget or failure.
                    break
        if blocked is None and not args.status_only and not packs:
            blocked = "no_packs_requested"

        if blocked is None:
            for lead_code in args.verify_lead:
                try:
                    result = client.v1_verify_lead(lead_code, {})
                    verification = result.get("verification") or {}
                    verify_out.append(
                        {
                            "lead_code": _safe_text(result.get("lead_code") or lead_code),
                            "allowed": bool(result.get("allowed")),
                            "status": _safe_text(verification.get("status")),
                            "reason": _safe_text(verification.get("reason")),
                            "checked_at": _safe_text(verification.get("checked_at")),
                            "source": _safe_text(verification.get("source")),
                        }
                    )
                except Exception as error:
                    verify_out.append(
                        {
                            "lead_code": _safe_text(lead_code),
                            "allowed": False,
                            "status": "unconfirmed",
                            "reason": _safe_text(getattr(error, "code", None) or type(error).__name__),
                        }
                    )
        readiness = client.v1_readiness()
        workspace = client.v1_workspace()
    except KeyboardInterrupt:
        blocked = "interrupted_by_operator"
        exit_code = 130
    except Exception as error:
        blocked = "trial_failed:%s" % _safe_text(getattr(error, "code", None) or type(error).__name__)
        exit_code = 1
        readiness = readiness if "readiness" in locals() else {}
        workspace = workspace if "workspace" in locals() else {}
    finally:
        if handle is not None:
            try:
                handle.stop()
            except Exception:
                pass
            try:
                _reconcile_final_state(
                    context,
                    readiness if "readiness" in locals() else {},
                    paid_state,
                    runs_out,
                )
            except Exception:
                pass

    summary = _summary_payload(
        root=root,
        readiness=readiness if "readiness" in locals() else {},
        workspace=workspace if "workspace" in locals() else {},
        runs=runs_out,
        blocked=blocked,
        source=args.source,
        paid_state=paid_state,
        verify_results=verify_out,
    )
    try:
        _write_summary(summary_path, summary)
    except OSError:
        exit_code = exit_code or 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if exit_code:
        return exit_code
    if blocked:
        return 3 if "batch_cooldown" in blocked or "source_not_available" in blocked else 4
    if not all(bool(item.get("allowed")) for item in verify_out):
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
