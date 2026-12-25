"""Real read-only source run orchestration (BSK free line / TikHub paid line).

Slow network or browser CLI I/O happens outside the service's database lock.
Each short database phase opens one Store and closes it immediately, so status
polls, stop requests and other clients stay responsive. The real judge's HTTP
call briefly releases the workspace lock through a narrow proxy, keeping the
same single judge flow, evidence checks and admission cache.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import replace
from datetime import datetime

from . import demand
from . import drivers as drivers_module
from . import query_planner
from . import runs as runs_module
from .drivers.base import SourceItem, StaticDriver
from .gates import RiskGuard
from .ingest import ingest_batch
from .judge import judge_batch
from .store import Store
from .tasks import extract_task_spec
from .timeval import list_time_age_days

DEFAULTS = {
    "max_queries": 1,
    "max_notes": 10,
    "max_pages": 1,
    "include_comments": True,
    "max_comments": 20,
    "max_requests": 21,
    "max_retries": 0,
    "refresh": False,
}
SOURCE_DEFAULTS = {
    "bsk": {
        "max_queries": 3,
        "max_notes": 15,
        "max_pages": 1,
        "include_comments": True,
        "max_comments": 10,
        "max_requests": 200,
        "max_retries": 0,
        "max_duration_s": 600,
        "refresh": False,
        "query_cooldown_s": None,
    },
    "tikhub": {
        "max_queries": 1,
        "max_notes": 10,
        "max_pages": 1,
        "include_comments": True,
        "max_comments": 20,
        "max_requests": 21,
        "max_retries": 0,
        "refresh": False,
        "small_trial": False,
        "max_cost_cents": None,
    },
}
_INT_BOUNDS = {
    "max_queries": (1, 10),
    "max_notes": (1, 100),
    "max_pages": (1, 5),
    "max_comments": (0, 100),
    "max_requests": (1, 200),
    "max_retries": (0, 3),
}
SOURCE_BOUNDS = {
    "bsk": {
        "max_queries": (1, 6),
        "max_notes": (1, 25),
        "max_pages": (1, 1),
        "max_comments": (0, 20),
        "max_requests": (1, 300),
        "max_retries": (0, 0),
        "max_duration_s": (30, 1200),
        "query_cooldown_s": (0, 7 * 86400),
    },
    "tikhub": {
        "max_queries": (1, 2),
        "max_notes": (1, 20),
        "max_pages": (1, 1),
        "max_comments": (0, 100),
        "max_requests": (1, 200),
        "max_retries": (0, 3),
    },
}


class OptionsError(ValueError):
    code = "invalid_options"


def _small_trial_conflict(key: str, value, caps: dict) -> bool:
    if key == "max_queries":
        return value > caps["max_queries"]
    if key == "max_notes":
        return value > caps["max_notes"]
    if key == "max_pages":
        return value > caps["max_pages"]
    if key == "max_requests":
        return value > caps["max_requests"]
    if key == "max_retries":
        return value != 0
    if key == "include_comments":
        return value is not True
    if key == "max_comments":
        return value < 1 or value > caps["max_comments"]
    return False


def parse_options(raw, source: str | None = None) -> dict:
    defaults = dict(SOURCE_DEFAULTS.get(source or "", DEFAULTS))
    bounds = SOURCE_BOUNDS.get(source or "", _INT_BOUNDS)
    if raw is None:
        return dict(defaults)
    if not isinstance(raw, dict):
        raise OptionsError("options_must_be_an_object")
    unknown = sorted(set(raw) - set(defaults))
    if unknown:
        raise OptionsError("unknown_options:%s" % ",".join(unknown[:6]))
    validated = {}
    for key, value in raw.items():
        if key in ("include_comments", "refresh", "small_trial"):
            if not isinstance(value, bool):
                raise OptionsError("%s_must_be_boolean" % key)
            validated[key] = value
            continue
        if key == "query_cooldown_s" and value is None:
            validated[key] = None
            continue
        if key == "max_cost_cents":
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or value <= 0
            ):
                raise OptionsError(
                    "small_trial_quote_invalid"
                    if raw.get("small_trial") is True
                    else "max_cost_cents_invalid"
                )
            validated[key] = value
            continue
        low, high = bounds[key]
        if isinstance(value, bool) or not isinstance(value, int) or not (low <= value <= high):
            raise OptionsError("%s_out_of_range" % key)
        validated[key] = value
    if source == "tikhub" and validated.get("small_trial") is True:
        if "max_cost_cents" not in validated:
            raise OptionsError("small_trial_quote_required")
        caps = drivers_module.small_trial_defaults(source)
        preset = dict(caps)
        preset["small_trial"] = True
        for key, value in validated.items():
            if key == "small_trial":
                continue
            if key != "max_cost_cents" and _small_trial_conflict(key, value, caps):
                raise OptionsError("small_trial_conflict_%s" % key)
            preset[key] = value
        return preset
    if "max_cost_cents" in validated:
        raise OptionsError("max_cost_cents_requires_small_trial")
    options = dict(defaults)
    options.update(validated)
    return options


def validate_small_trial_cost(context, options) -> None:
    """Validate the user-visible small-trial cost ceiling against current unit cost."""
    if not (
        isinstance(options, dict)
        and options.get("small_trial") is True
    ):
        return
    quote = options.get("max_cost_cents")
    if isinstance(quote, bool) or not isinstance(quote, int) or quote <= 0:
        raise OptionsError("small_trial_quote_invalid")
    try:
        unit_cost_cents = drivers_module.source_unit_cost_cents("tikhub", context)
    except drivers_module.DriverBuildError as error:
        raise OptionsError("small_trial_cost_unavailable_%s" % error.reason) from None
    expected = int(options.get("max_requests") or 0) * int(unit_cost_cents)
    if expected <= 0 or quote != expected:
        raise OptionsError("small_trial_quote_stale")


def persisted_small_trial_mode(options, source: str | None = None) -> bool:
    """Validate a persisted small-trial config without silently falling back."""
    if source != "tikhub" or not isinstance(options, dict):
        return False
    if "small_trial" in options and not isinstance(options.get("small_trial"), bool):
        raise OptionsError("small_trial_must_be_boolean")
    has_quote = (
        "max_cost_cents" in options
        and options.get("max_cost_cents") is not None
    )
    if options.get("small_trial") is True:
        return True
    if has_quote:
        raise OptionsError("small_trial_required_for_quote")
    return False


def validate_plan_options(plan, options, source: str | None = None) -> None:
    """Keep the persisted plan's query list within the persisted options cap."""
    if not isinstance(plan, dict):
        raise OptionsError("plan_invalid")
    queries = plan.get("queries")
    if queries is None:
        return
    if not isinstance(queries, list):
        raise OptionsError("plan_queries_invalid")
    for query in queries:
        if not isinstance(query, str) or not query.strip():
            raise OptionsError("plan_queries_invalid")
    configured = options.get("max_queries") if isinstance(options, dict) else None
    if configured is None:
        configured = SOURCE_DEFAULTS.get(
            source or "", DEFAULTS
        ).get("max_queries", DEFAULTS["max_queries"])
    if (
        isinstance(configured, bool)
        or not isinstance(configured, int)
        or configured < 1
    ):
        raise OptionsError("plan_max_queries_invalid")
    plan_max = plan.get("max_queries")
    if plan_max is not None and (
        isinstance(plan_max, bool)
        or not isinstance(plan_max, int)
        or plan_max != configured
    ):
        raise OptionsError("plan_max_queries_mismatch")
    if len(queries) > configured:
        raise OptionsError("plan_queries_exceed_max_queries")


def validate_persisted_paid_config(config, *, config_ok: bool, source: str):
    """Validate the exact enqueue-time config for a paid source without defaults."""
    if source != "tikhub":
        return None, None
    if not config_ok or not isinstance(config, dict):
        raise OptionsError("persisted_config_invalid")
    if "options" not in config or "plan" not in config:
        raise OptionsError("persisted_config_incomplete")
    options = config.get("options")
    plan = config.get("plan")
    if not isinstance(options, dict):
        raise OptionsError("persisted_options_invalid")
    if not isinstance(plan, dict):
        raise OptionsError("persisted_plan_invalid")
    required = set(SOURCE_DEFAULTS["tikhub"])
    if not options or not required <= set(options):
        raise OptionsError("persisted_options_incomplete")
    if set(options) - required:
        raise OptionsError("persisted_options_unknown")
    for key in ("include_comments", "refresh", "small_trial"):
        if not isinstance(options.get(key), bool):
            raise OptionsError("%s_must_be_boolean" % key)
    bounds = SOURCE_BOUNDS["tikhub"]
    for key in (
        "max_queries", "max_notes", "max_pages",
        "max_comments", "max_requests", "max_retries",
    ):
        value = options.get(key)
        low, high = bounds[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not (low <= value <= high)
        ):
            raise OptionsError("%s_out_of_range" % key)
    return options, plan


def _detail_cached(driver, source_id: str, started_at: str | None = None) -> bool:
    cache = getattr(driver, "_cache", None)
    if cache is None:
        return False
    try:
        state = cache.load_state()
        entry = cache.cached_note(source_id, state)
    except Exception:
        return False
    if not isinstance(entry, dict) or not isinstance(entry.get("note"), dict):
        return False
    if isinstance(started_at, str) and started_at:
        fetched_at = entry.get("detail_fetched_at")
        if not isinstance(fetched_at, str) or fetched_at < started_at:
            return False
    return True


def build_real_task(
    pack,
    *,
    task_id: str,
    client: str,
    source: str,
    goal: str | None = None,
    city: str | None = None,
) -> dict:
    platform = drivers_module.source_platform(source)
    label = pack.display_name or pack.name
    goal_text = goal or ("寻找「%s」的真实客户需求" % label)
    window_days, explicit_window = demand.time_window_from_goal(
        goal_text, default=int(pack.time_window_days)
    )
    document = {
        "task_id": task_id,
        "workspace_id": client,
        "client_id": client,
        "goal": goal_text,
        "platforms": [platform],
        "pack": {"name": pack.name, "version": pack.version},
        "time_window_days": window_days,
        "strict_time_window": explicit_window,
        "review_required": True,
    }
    if city is not None:
        document["city"] = city
    return document


def _safe_error(error) -> str:
    code = getattr(error, "code", None)
    reason = getattr(error, "reason", None)
    if isinstance(reason, str) and reason:
        label = code or type(error).__name__
        return "%s: %s" % (label, reason[:120])
    if isinstance(code, str) and code:
        return code
    return type(error).__name__


_TIKHUB_STAGES = ("search", "detail", "comments")
_BSK_CLI_COMMANDS = frozenset(
    {"status", "open", "sync", "navigate", "read", "click", "close"}
)
_BSK_CLI_DETAIL_CODES = frozenset(
    {"daemon_not_running", "browser_offline", "cli_argument_error"}
)
_SUPPLY_TITLE_CUE_KEYS = (
    "price_table",
    "guide_or_recap",
    "seller_voice",
    "middleman",
)


def _as_text_tuple(values) -> tuple[str, ...]:
    if isinstance(values, str):
        values = (values,)
    if not isinstance(values, (list, tuple, set, frozenset)):
        return ()
    return tuple(
        item.strip()
        for item in values
        if isinstance(item, str) and item.strip()
    )


def _title_hits_cues(title, cues) -> bool:
    if not isinstance(title, str) or not title.strip():
        return False
    folded = title.casefold()
    return any(cue.casefold() in folded for cue in _as_text_tuple(cues))


def _bsk_title_prefiltered(pack, title) -> bool:
    """Skip obvious supply/guide/price/middleman titles unless buyer cues hit."""
    buyer_cues = _as_text_tuple(getattr(pack, "buyer_ask_cues", ()) or ())
    if _title_hits_cues(title, buyer_cues):
        return False
    supply = getattr(pack, "supply_and_middleman_cues", None)
    if supply is None:
        return False
    supply_cues: list[str] = []
    for key in _SUPPLY_TITLE_CUE_KEYS:
        try:
            values = supply.get(key, ())
        except AttributeError:
            values = getattr(supply, key, ())
        supply_cues.extend(_as_text_tuple(values))
    return _title_hits_cues(title, supply_cues)


def _bsk_title_priority(pack, title) -> int:
    cues = _as_text_tuple(getattr(pack, "buyer_ask_cues", ()) or ()) + _as_text_tuple(
        getattr(pack, "direct_demand", ()) or ()
    )
    return 0 if _title_hits_cues(title, cues) else 1


def _bsk_note_sort_key(pack, note, *, focus=None, spec=None) -> tuple:
    title = note.get("title") if isinstance(note, dict) else ""
    focus_miss = 0
    if focus is not None and getattr(focus, "categories", ()):
        focus_miss = 0 if focus.text_matches(title) else 1
    cue_miss = _bsk_title_priority(pack, title)
    age = None
    if spec is not None and isinstance(note, dict):
        for value in (note.get("list_time"), note.get("published_at")):
            if value in (None, ""):
                continue
            age = list_time_age_days(
                value,
                now=spec.now,
                timezone=getattr(spec, "timezone", None),
            )
            if age is not None:
                break
    if age is None:
        freshness = 1
    elif age <= getattr(spec, "time_window_days", 30):
        freshness = 0
    else:
        freshness = 2
    return (
        focus_miss,
        cue_miss,
        freshness,
        age if age is not None else float("inf"),
    )


def _bsk_card_stale(spec, note) -> bool:
    if spec is None or not isinstance(note, dict):
        return False
    for value in (note.get("list_time"), note.get("published_at")):
        if value in (None, ""):
            continue
        age = list_time_age_days(
            value, now=spec.now, timezone=getattr(spec, "timezone", None)
        )
        if age is None:
            continue
        return age > getattr(spec, "time_window_days", 30)
    return False


def _tikhub_auth_kind(error) -> str:
    status = getattr(error, "http_status", 0)
    if isinstance(status, bool) or not isinstance(status, int):
        return ""
    if status == 401:
        return "http_401"
    if status == 403:
        return "http_403"
    if 200 <= status < 300:
        return "business_auth"
    return ""


def _tikhub_auth_text(error, stage: str) -> str:
    kind = _tikhub_auth_kind(error)
    if stage not in _TIKHUB_STAGES or not kind:
        return ""
    return "tikhub_%s_failed: auth_failed:%s" % (stage, kind)


def _bsk_cli_diagnostic(error) -> str:
    if getattr(error, "reason", None) != "bsk_cli_exit":
        return ""
    command = getattr(error, "cli_command", None)
    exit_code = getattr(error, "exit_code", None)
    if not isinstance(command, str) or command not in _BSK_CLI_COMMANDS:
        return ""
    if isinstance(exit_code, bool) or not isinstance(exit_code, int):
        return ""
    if not (0 <= exit_code <= 255):
        return ""
    detail = getattr(error, "detail", None)
    suffix = (
        " detail=%s" % detail
        if isinstance(detail, str) and detail in _BSK_CLI_DETAIL_CODES
        else ""
    )
    return " [command=%s exit=%d%s]" % (command, exit_code, suffix)


class _ReleasingJudgeClient:
    """Release the workspace DB lock only around the slow model HTTP call."""

    def __init__(self, inner, lock) -> None:
        self._inner = inner
        self._lock = lock
        self.version = inner.version

    def judge(self, signal, spec) -> dict:
        self._lock.release()
        try:
            return self._inner.judge(signal, spec)
        finally:
            self._lock.acquire()

    def review_borderline(self, signal, spec, prior_packet=None):
        hook = getattr(self._inner, "review_borderline", None)
        if not callable(hook):
            return None
        self._lock.release()
        try:
            try:
                return hook(signal, spec, prior_packet)
            except TypeError:
                return hook(signal, spec)
        finally:
            self._lock.acquire()


def _update_run(state, run_id: str, **fields):
    lock = state.db_lock
    workspace = state.context.workspace
    with lock:
        store = Store.open(state.context)
        try:
            return runs_module.update_run(store, run_id, workspace, **fields)
        finally:
            store.close()


def _finish(state, run_id: str, *, status: str, stage: str, error=None, counts=None) -> None:
    _update_run(
        state,
        run_id,
        status=status,
        stage=stage,
        error=error,
        finished_at=runs_module.now_iso(),
        counts=counts,
    )


def _records_to_signals(records: list[dict], driver) -> list:
    adapter = getattr(driver, "adapter", None)
    if adapter is None:
        raise RuntimeError("driver_adapter_missing")
    signals = []
    for record in records:
        item = SourceItem.from_record(record["driver_id"], record)
        if item.platform != driver.platform:
            raise ValueError("driver_platform_mismatch")
        signals.append(adapter.to_signal(item))
    return signals


def run_real_worker(state, run_id: str, event: threading.Event) -> None:
    context = state.context
    workspace = context.workspace
    lock = state.db_lock
    delay = float(getattr(state.settings, "run_step_delay", 0.0) or 0.0)
    counts = runs_module.initial_counts()
    driver = None
    source = "sample"
    pack = None
    task = None
    options = {}
    plan = {}
    spec = None
    current_query = None
    per_query = {}

    def should_stop() -> bool:
        if event.is_set() or getattr(state, "shutdown_event", threading.Event()).is_set():
            return True
        return False

    def checkpoint() -> bool:
        if should_stop():
            return True
        if delay > 0:
            deadline = time.monotonic() + delay
            while time.monotonic() < deadline:
                if should_stop():
                    return True
                event.wait(min(0.02, max(0.0, deadline - time.monotonic())))
        return should_stop()

    try:
        with lock:
            store = Store.open(context)
            try:
                row = runs_module.get_run_row(store, run_id, workspace)
                if row is None or row["status"] != "queued":
                    return
                source = row["source"]
                task = json.loads(row["task_json"])
                pack_document = json.loads(row["pack_json"])
                pack = runs_module.pack_from_snapshot(pack_document)
                raw_config = row["config_json"] if "config_json" in row.keys() else "{}"
                config_ok = True
                try:
                    config = json.loads(raw_config or "{}")
                except (TypeError, ValueError):
                    config = {}
                    config_ok = False
                if not isinstance(config, dict):
                    config = {}
                    config_ok = False
                if source == "tikhub":
                    try:
                        options, plan = validate_persisted_paid_config(
                            config, config_ok=config_ok, source=source
                        )
                    except OptionsError as error:
                        runs_module.update_run(
                            store,
                            run_id,
                            workspace,
                            status="failed",
                            stage="failed",
                            error="invalid_options:%s" % error,
                            counts=runs_module.initial_counts(),
                            finished_at=runs_module.now_iso(),
                        )
                        return
                else:
                    options = config.get("options") if isinstance(config, dict) else {}
                    options = options if isinstance(options, dict) else dict(DEFAULTS)
                    plan = config.get("plan") if isinstance(config, dict) else {}
                    plan = plan if isinstance(plan, dict) else {}
                spec = extract_task_spec(task, pack, clock=datetime.now().astimezone())
                counts = runs_module.initial_counts()
                counts["queries_planned"] = len(plan.get("queries") or [])
                if row["stop_requested"]:
                    runs_module.update_run(
                        store,
                        run_id,
                        workspace,
                        status="stopped",
                        stage="stopped",
                        counts=counts,
                        finished_at=runs_module.now_iso(),
                    )
                    return
                runs_module.update_run(
                    store,
                    run_id,
                    workspace,
                    status="running",
                    stage="preparing",
                    counts=counts,
                    started_at=runs_module.now_iso(),
                    error=None,
                )
            finally:
                store.close()

        persisted_small_trial = False
        if source == "tikhub" and isinstance(options, dict):
            try:
                persisted_small_trial = persisted_small_trial_mode(options, source)
                if persisted_small_trial:
                    options = parse_options(options, source)
            except OptionsError as error:
                _finish(
                    state,
                    run_id,
                    status="failed",
                    stage="failed",
                    error="invalid_options:%s" % error,
                    counts=counts,
                )
                return
        try:
            validate_plan_options(plan, options, source)
        except OptionsError as error:
            _finish(
                state,
                run_id,
                status="failed",
                stage="failed",
                error="invalid_options:%s" % error,
                counts=counts,
            )
            return
        strict_small_trial = persisted_small_trial

        from . import llm_judge

        try:
            if strict_small_trial:
                judge_config = replace(
                    llm_judge.LLMJudgeConfig.from_workspace(context),
                    max_attempts=1,
                    fallback_models=(),
                )
                judge_client = llm_judge.OpenAICompatibleJudgeClient(
                    judge_config,
                    feedback_hints=(),
                    opener=getattr(state.settings, "llm_opener", None),
                    should_stop=should_stop,
                )
            else:
                judge_client = llm_judge.build_judge_client_from_workspace(
                    context,
                    opener=getattr(state.settings, "llm_opener", None),
                    should_stop=should_stop,
                )
        except llm_judge.LLMConfigError as error:
            _finish(
                state,
                run_id,
                status="failed",
                stage="failed",
                error="judge_not_configured:%s" % error.reason,
                counts=counts,
            )
            return
        try:
            driver = drivers_module.build_driver(
                source,
                context,
                settings=state.settings,
                should_stop=should_stop,
                options=options,
            )
        except drivers_module.DriverBuildError as error:
            _finish(
                state,
                run_id,
                status="failed",
                stage="failed",
                error="source_not_available:%s" % error.reason,
                counts=counts,
            )
            return

        if strict_small_trial:
            quote = options.get("max_cost_cents")
            driver_config = getattr(driver, "config", None)
            actual_cost = int(
                getattr(driver_config, "cost_cents", 0) or 0
            )
            expected_cost = int(options.get("max_requests") or 0) * actual_cost
            if (
                isinstance(quote, bool)
                or not isinstance(quote, int)
                or quote <= 0
                or actual_cost <= 0
                or quote != expected_cost
            ):
                _finish(
                    state,
                    run_id,
                    status="failed",
                    stage="failed",
                    error="invalid_options:small_trial_quote_stale",
                    counts=counts,
                )
                return

        binder = getattr(driver, "bind_task_scope", None)
        if callable(binder):
            binder(
                task.get("task_id") if isinstance(task, dict) else None,
                refresh=bool(options.get("refresh", False)),
            )
        run_started_at = runs_module.now_iso()

        queries = [q for q in (plan.get("queries") or []) if isinstance(q, str) and q.strip()]
        early_stop = plan.get("early_stop") if isinstance(plan.get("early_stop"), dict) else {}
        max_notes = int(options.get("max_notes", DEFAULTS["max_notes"]))
        max_pages = int(options.get("max_pages", DEFAULTS["max_pages"]))
        max_comments = int(options.get("max_comments", DEFAULTS["max_comments"]))
        include_comments = bool(options.get("include_comments", True))
        max_duration_s = int(
            options.get(
                "max_duration_s",
                SOURCE_DEFAULTS.get(source, {}).get("max_duration_s", 600),
            )
            or 0
        )
        per_query = {
            query: {"discovered": 0, "fetched": 0, "kept": 0, "rejected": 0}
            for query in queries
        }
        executed_queries: list[str] = []
        note_query: dict[str, str] = {}
        records: list[dict] = []
        seen_notes: set[str] = set()
        seen_objects: set[str] = set()
        fetched_notes = 0
        empty_streak = 0
        duplicate_streak = 0
        stopped_reason = None
        circuit_reason = None
        error_text = None
        retryable_400_skips = 0
        skipped_retryable_400 = False
        last_skippable_reason = ""
        fetch_started_monotonic = time.monotonic()
        time_budget_hit = False

        def time_budget_exceeded() -> bool:
            return (
                max_duration_s > 0
                and time.monotonic() - fetch_started_monotonic >= max_duration_s
            )

        _update_run(
            state,
            run_id,
            stage="fetching" if source in ("bsk", "tikhub") else "fetching",
            counts=counts,
        )

        def handle_environment_error(error) -> None:
            nonlocal circuit_reason, error_text
            guard = getattr(driver, "env_guard", None)
            tripped = False
            diagnostic = _bsk_cli_diagnostic(error)
            if guard is not None:
                outcome = guard.record_environment_error(error.reason)
                tripped = bool(outcome.get("tripped"))
            if tripped or RiskGuard(context).walled():
                counts["circuit_open"] = True
                circuit_reason = error.reason
                error_text = "circuit_open: %s%s" % (error.reason, diagnostic)
            else:
                error_text = "environment_error: %s%s" % (error.reason, diagnostic)

        def handle_human_required(error) -> None:
            nonlocal circuit_reason, error_text
            guard = getattr(driver, "env_guard", None)
            if guard is not None:
                guard.record_human_required(error.reason)
            else:
                RiskGuard(context).mark_wall("human_required:%s" % error.reason)
            counts["circuit_open"] = True
            circuit_reason = error.reason
            error_text = "human_required: %s" % error.reason

        def handle_blocked_reason(reason: str, kind: str) -> None:
            nonlocal stopped_reason, circuit_reason, error_text
            if reason == "stopped":
                stopped_reason = "stopped"
            elif reason in ("risk_wall", "cooldown_active", "batch_cooldown"):
                counts["circuit_open"] = True
                circuit_reason = reason
                error_text = "circuit_open: %s" % reason
            elif reason == "budget_exhausted":
                counts["budget_exhausted"] = True
                stopped_reason = "budget_exhausted"
                error_text = "budget_exhausted"
            elif reason in ("request_limit_reached", "load_limit_reached"):
                if reason == "load_limit_reached":
                    counts["load_limit_reached"] = True
                stopped_reason = reason
                error_text = reason
            elif reason == "egress_closed":
                error_text = "source_not_available: egress_closed"
            else:
                error_text = str(reason or kind)

        def refresh_driver_stats() -> None:
            stats = drivers_module.driver_stats(driver)
            for key in ("requests_made", "billable_requests", "cost_cents"):
                if key in stats:
                    counts[key] = int(stats.get(key) or 0)
            for key in (
                "loads_used",
                "searches_made",
                "details_made",
                "skipped_query_cooldown",
            ):
                if key in stats:
                    counts[key] = int(stats.get(key) or 0)
            for key in (
                "reused_searches",
                "reused_details",
                "reused_comments",
                "comment_backfills",
            ):
                if key in stats:
                    counts[key] = int(stats.get(key) or 0)

        goal_focus = demand.service_focus(
            pack, task.get("goal") if isinstance(task, dict) else None
        )
        for query_index, query in enumerate(queries):
            if fetched_notes >= max_notes:
                break
            if time_budget_exceeded():
                counts["early_stopped"] = True
                time_budget_hit = True
                break
            if checkpoint():
                stopped_reason = "stopped"
                break
            current_query = query
            notes = []
            search_failed = False
            notes_skipped = False
            query_cooldown_skipped = False
            for page in range(1, max_pages + 1):
                if checkpoint():
                    stopped_reason = "stopped"
                    break
                requests_before = int(getattr(driver, "requests_made", 0) or 0)
                try:
                    page_notes = driver.search_notes(query, page=page)
                except Exception as error:
                    kind = getattr(error, "code", None)
                    reason = getattr(error, "reason", None)
                    if kind == "bsk_human_required":
                        handle_human_required(error)
                    elif kind in ("bsk_environment_error", "bsk_cli_error"):
                        handle_environment_error(error)
                    elif kind in ("bsk_blocked", "tikhub_blocked"):
                        handle_blocked_reason(reason, kind)
                    elif kind == "bsk_config_error":
                        error_text = "bsk_config_error: %s" % (reason or "invalid")
                    elif kind == "bsk_note_unavailable":
                        counts["technical_failures"] += 1
                    elif kind == "tikhub_request_error":
                        counts["technical_failures"] += 1
                        if reason == "auth_failed":
                            error_text = _tikhub_auth_text(error, "search") or "tikhub_auth_failed"
                        else:
                            error_text = "tikhub_search_failed: %s" % (
                                drivers_module.safe_source_error_reason(
                                    "tikhub", reason
                                )
                            )
                    else:
                        error_text = _safe_error(error)
                    search_failed = True
                    break
                if int(getattr(driver, "requests_made", 0) or 0) > requests_before:
                    if query not in executed_queries:
                        executed_queries.append(query)
                if getattr(driver, "last_search_status", None) == "skipped_query_cooldown":
                    query_cooldown_skipped = True
                    break
                if page_notes:
                    notes.extend(page_notes)
                elif page > 1:
                    break
            if search_failed or stopped_reason or circuit_reason:
                break
            if query_cooldown_skipped:
                counts["skipped_query_cooldown"] = int(
                    counts.get("skipped_query_cooldown", 0) or 0
                ) + 1
                refresh_driver_stats()
                _update_run(state, run_id, counts=counts)
                continue
            counts["queries_done"] += 1
            refresh_driver_stats()
            if not notes:
                counts["empty_searches"] += 1
                empty_streak += 1
                _update_run(state, run_id, counts=counts)
                if query_planner.should_early_stop(
                    empty_streak=empty_streak,
                    duplicate_streak=duplicate_streak,
                    early_stop=early_stop,
                ):
                    counts["early_stopped"] = True
                    break
                continue
            empty_streak = 0
            fresh = []
            for note in notes:
                source_id = drivers_module.candidate_id(driver, note)
                if not isinstance(source_id, str) or source_id in seen_notes:
                    counts["duplicates_skipped"] += 1
                    continue
                seen_notes.add(source_id)
                fresh.append(note)
            counts["discovered_total"] += len(fresh)
            per_query[query]["discovered"] += len(fresh)
            if not fresh:
                duplicate_streak += 1
                if query_planner.should_early_stop(
                    empty_streak=empty_streak,
                    duplicate_streak=duplicate_streak,
                    early_stop=early_stop,
                ):
                    counts["early_stopped"] = True
                    break
                continue
            duplicate_streak = 0
            if source == "bsk":
                fresh.sort(
                    key=lambda item: _bsk_note_sort_key(
                        pack, item, focus=goal_focus, spec=spec
                    )
                )
            remaining_queries = max(1, len(queries) - query_index)
            remaining_budget = max(0, max_notes - fetched_notes)
            query_cap = max(
                1, (remaining_budget + remaining_queries - 1) // remaining_queries
            )
            query_limit = min(max_notes, fetched_notes + query_cap)
            for note in fresh:
                if fetched_notes >= query_limit:
                    break
                if time_budget_exceeded():
                    counts["early_stopped"] = True
                    time_budget_hit = True
                    break
                if checkpoint():
                    stopped_reason = "stopped"
                    break
                source_id = drivers_module.candidate_id(driver, note)
                if source_id is None:
                    counts["technical_failures"] += 1
                    continue
                if source == "bsk" and _bsk_title_prefiltered(
                    pack, note.get("title") if isinstance(note, dict) else ""
                ):
                    counts["prefilter_rejects"] = (
                        int(counts.get("prefilter_rejects", 0) or 0) + 1
                    )
                    counts["filtered_total"] = (
                        int(counts.get("filtered_total", 0) or 0) + 1
                    )
                    per_query[query]["rejected"] += 1
                    continue
                if source == "bsk" and _bsk_card_stale(spec, note):
                    counts["prefilter_rejects"] = (
                        int(counts.get("prefilter_rejects", 0) or 0) + 1
                    )
                    counts["filtered_total"] = (
                        int(counts.get("filtered_total", 0) or 0) + 1
                    )
                    per_query[query]["rejected"] += 1
                    continue
                skip_fn = getattr(driver, "skip_reason", None)
                if callable(skip_fn):
                    try:
                        skip = skip_fn(note)
                    except Exception as error:
                        if getattr(error, "code", None) == "bsk_blocked":
                            handle_blocked_reason(
                                getattr(error, "reason", ""), "bsk_blocked"
                            )
                            break
                        raise
                    if skip == "already_read":
                        counts["skipped_reads"] = int(counts.get("skipped_reads", 0) or 0) + 1
                        notes_skipped = True
                        continue
                try:
                    fetched = driver.fetch_note(
                        source_id,
                        include_comments=include_comments,
                        comment_limit=max_comments,
                    )
                except Exception as error:
                    kind = getattr(error, "code", None)
                    reason = getattr(error, "reason", None)
                    if kind == "bsk_human_required":
                        handle_human_required(error)
                        break
                    if kind in ("bsk_environment_error", "bsk_cli_error"):
                        handle_environment_error(error)
                        break
                    if kind in ("bsk_blocked", "tikhub_blocked"):
                        handle_blocked_reason(reason, kind)
                        break
                    if kind in ("bsk_note_unavailable", "tikhub_request_error"):
                        counts["technical_failures"] += 1
                    if kind == "bsk_note_unavailable":
                        continue
                    if kind == "tikhub_request_error":
                        stage = getattr(error, "stage", "")
                        if stage not in _TIKHUB_STAGES:
                            stage = (
                                "comments"
                                if strict_small_trial
                                and _detail_cached(driver, source_id, run_started_at)
                                else "detail"
                            )
                        if reason == "detail_business_failed":
                            error_text = "详情服务未返回可用笔记，已停止，未重试"
                            break
                        if reason == "auth_failed":
                            auth_text = _tikhub_auth_text(error, stage)
                            if auth_text:
                                error_text = auth_text
                            elif strict_small_trial and _detail_cached(
                                driver, source_id, run_started_at
                            ):
                                error_text = "tikhub_comments_failed: auth_failed"
                            else:
                                error_text = "tikhub_auth_failed"
                            break
                        if (
                            stage == "detail"
                            and reason
                            in (
                                "http_400_upstream_retryable",
                                "detail_empty",
                            )
                            and not getattr(error, "fatal", False)
                        ):
                            skippable_reason = (
                                drivers_module.safe_source_error_reason(
                                    "tikhub", reason
                                )
                                if isinstance(reason, str) and reason
                                else "error"
                            )
                            last_skippable_reason = skippable_reason
                            if retryable_400_skips < 2:
                                retryable_400_skips += 1
                                skipped_retryable_400 = True
                                continue
                            error_text = (
                                "tikhub_detail_failed: "
                                "%s" % last_skippable_reason
                            )
                            break
                        if getattr(error, "fatal", False) or strict_small_trial:
                            safe_reason = (
                                drivers_module.safe_source_error_reason(
                                    "tikhub", reason
                                )
                                if isinstance(reason, str) and reason
                                else ""
                            )
                            if stage == "comments":
                                error_text = "tikhub_comments_failed: %s" % (
                                    safe_reason or "comment_error"
                                )
                            else:
                                error_text = "tikhub_detail_failed: %s" % (
                                    safe_reason or "error"
                                )
                            break
                        continue
                    if kind == "bsk_config_error":
                        error_text = "bsk_config_error: %s" % (reason or "invalid")
                        break
                    error_text = _safe_error(error)
                    break
                if fetched.get("skipped") == "already_read":
                    counts["skipped_reads"] = int(counts.get("skipped_reads", 0) or 0) + 1
                    notes_skipped = True
                    continue
                note_payload = fetched.get("note") or {}
                if note_payload.get("_comment_error"):
                    counts["technical_failures"] += 1
                records_for_note = driver.to_records(
                    note_payload,
                    fetched.get("comments") or [],
                    collected_at=runs_module.now_iso(),
                    include_comments=include_comments,
                    comment_limit=max_comments,
                )
                # DeepSale dedup rule: one post = one lead. Comments are
                # enrichment/context for the post only; they are attached to the
                # post's extended material (so the judge can separate author
                # comments from bystanders) and never become source objects or
                # leads of their own.
                post_records: list = []
                comments_by_parent: dict = {}
                for record in records_for_note:
                    fetch = record.get("fetch") or {}
                    if fetch.get("object_type") == "comment":
                        parent = fetch.get("parent_stable_source_id")
                        text = fetch.get("text") or ""
                        if not parent or not text:
                            continue
                        extended = fetch.get("extended") or {}
                        comments_by_parent.setdefault(
                            (fetch.get("platform"), parent), []
                        ).append(
                            {
                                "content": text,
                                "author": fetch.get("author_display") or "",
                                "author_id": fetch.get("author_handle") or "",
                                "by_author": bool(extended.get("by_author")),
                                "published_at": fetch.get("published_at"),
                            }
                        )
                    else:
                        post_records.append(record)
                for record in post_records:
                    fetch = record.get("fetch") or {}
                    entries = comments_by_parent.get(
                        (fetch.get("platform"), fetch.get("stable_source_id"))
                    )
                    if entries:
                        extended = dict(fetch.get("extended") or {})
                        extended["comments"] = entries
                        fetch["extended"] = extended
                added = []
                comment_added = 0
                for record in post_records:
                    fetch = record.get("fetch") or {}
                    key = "%s|%s|%s" % (
                        fetch.get("platform"),
                        fetch.get("object_type"),
                        fetch.get("stable_source_id"),
                    )
                    if key in seen_objects:
                        continue
                    seen_objects.add(key)
                    added.append(record)
                    comment_added += len(
                        comments_by_parent.get(
                            (fetch.get("platform"), fetch.get("stable_source_id")), []
                        )
                    )
                if added:
                    records.extend(added)
                    counts["posts_fetched"] += len(added)
                    counts["comments_fetched"] += comment_added
                    counts["fetched_total"] += len(added) + comment_added
                    per_query[query]["fetched"] += len(added) + comment_added
                    note_query[source_id] = query
                    fetched_notes += 1
                refresh_driver_stats()
                _update_run(state, run_id, counts=counts)
                comments_blocked = fetched.get("_comments_blocked")
                if isinstance(comments_blocked, str) and comments_blocked:
                    if comments_blocked == "budget_exhausted":
                        counts["budget_exhausted"] = True
                        stopped_reason = "budget_exhausted"
                        error_text = "budget_exhausted"
                    else:
                        error_text = "tikhub_comments_blocked: %s" % comments_blocked
                    break
                if strict_small_trial and note_payload.get("_comment_error"):
                    error_text = error_text or "tikhub_comments_failed: comment_error"
                    break
                if fetched_notes >= max_notes:
                    break
            if notes_skipped and fetched_notes == 0:
                counts["early_stopped"] = True
            if (
                fetched_notes == 0
                and skipped_retryable_400
                and not error_text
                and not stopped_reason
                and not circuit_reason
            ):
                error_text = "tikhub_detail_failed: %s" % (
                    last_skippable_reason or "error"
                )
            if stopped_reason or circuit_reason or error_text:
                break
            if time_budget_hit:
                break
            if fetched_notes >= max_notes:
                break
        current_query = None
        if checkpoint() and not stopped_reason and not circuit_reason:
            stopped_reason = "stopped"

        # Persist every fetched record (even partial after a stop) in one batch.
        batch_id = "batch-%s-%s-%s" % (
            source,
            pack.name,
            secrets.token_hex(4),
        )
        batch_meta = {
            "batch_id": batch_id,
            "run_at": runs_module.now_iso(),
            "trigger": "run:%s" % source,
            "task_snapshot": {
                "pack": "%s@%s" % (pack.name, pack.version),
                "goal": task.get("goal"),
                "city": task.get("city"),
                "time_window_days": task.get("time_window_days"),
                "source": source,
            },
        }
        signals = _records_to_signals(records, driver) if records else []
        pending_signals: list = []
        if not stopped_reason and not circuit_reason and not error_text:
            with lock:
                store = Store.open(context)
                try:
                    rows = store._connection.execute(
                        "SELECT l.lead_id, l.content_id FROM leads l "
                        "JOIN sources s ON s.source_id = l.source_id "
                        "WHERE l.task_id = ? AND l.client = ? AND s.platform = ? "
                        "AND NOT EXISTS (SELECT 1 FROM judgments j "
                        "WHERE j.lead_id = l.lead_id AND j.content_id = l.content_id) "
                        "AND NOT EXISTS (SELECT 1 FROM decisions d "
                        "WHERE d.lead_id = l.lead_id AND d.content_id = l.content_id) "
                        "AND NOT EXISTS (SELECT 1 FROM deliveries v "
                        "WHERE v.lead_id = l.lead_id AND v.content_id = l.content_id) "
                        "ORDER BY l.lead_id",
                        (
                            task.get("task_id") if isinstance(task, dict) else None,
                            context.client,
                            driver.platform,
                        ),
                    ).fetchall()
                    for row in rows:
                        stored_signal = store.signal_for_lead(
                            int(row["lead_id"]), int(row["content_id"])
                        )
                        if stored_signal is not None and (
                            stored_signal.locator.platform == driver.platform
                        ):
                            pending_signals.append(stored_signal)
                finally:
                    store.close()
        if records:
            with lock:
                store = Store.open(context)
                try:
                    row = runs_module.get_run_row(store, run_id, workspace)
                    if row is None or row["status"] != "running":
                        return
                    adapters = {driver.platform: driver.adapter}
                    static_driver = StaticDriver(driver.driver_id, driver.platform, records)
                    written = ingest_batch(
                        store, task, batch_meta, [static_driver], adapters
                    )
                    counts["observations_total"] = len(records)
                    counts["observations_ingested"] = len(records)
                    counts["leads_total"] = len(set((written.get("codes") or {}).values()))
                    runs_module.update_run(
                        store,
                        run_id,
                        workspace,
                        stage="judging",
                        batch_id=written["batch_id"],
                        counts=counts,
                    )
                finally:
                    store.close()

        # Judge only if the run was not stopped/circuited/budget-stopped.
        if not stopped_reason and not circuit_reason and not error_text:
            proxy = _ReleasingJudgeClient(judge_client, lock)
            unique_signals = []
            seen_keys = set()
            for signal in [*signals, *pending_signals]:
                if signal.object_key in seen_keys:
                    continue
                seen_keys.add(signal.object_key)
                unique_signals.append(signal)
            for signal in unique_signals:
                if checkpoint():
                    stopped_reason = "stopped"
                    break
                dispositions = {}
                with lock:
                    store = Store.open(context)
                    try:
                        row = runs_module.get_run_row(store, run_id, workspace)
                        if row is None or row["status"] != "running":
                            return
                        if row["stop_requested"] or event.is_set():
                            stopped_reason = "stopped"
                            break
                        if getattr(state, "shutdown_event", threading.Event()).is_set():
                            stopped_reason = "stopped"
                            break
                        result = judge_batch(store, spec, proxy, signals=[signal])
                        dispositions = result.get("dispositions") or {}
                        objects = result.get("objects") or {}
                        counts["judged_total"] += len(objects)
                        counts["pending_review"] += int(dispositions.get("pending_review", 0))
                        counts["rejected"] += int(dispositions.get("rejected", 0))
                        counts["needs_rejudge"] += int(dispositions.get("needs_rejudge", 0))
                        counts["technical_failures"] += int(result.get("failure_count_delta", 0) or 0)
                        counts["filtered_total"] += int(result.get("prefilter_rejects", 0) or 0)
                        counts["model_calls"] += int(result.get("model_calls", 0) or 0)
                        counts["cache_hits"] += int(result.get("cache_hits", 0) or 0)
                        counts["prefilter_rejects"] += int(result.get("prefilter_rejects", 0) or 0)
                        # Per-query kept/rejected tally for the word audit.
                        stable = signal.locator.stable_source_id
                        parent_note = stable.split(":", 1)[0]
                        owner_query = note_query.get(parent_note)
                        if owner_query in per_query:
                            if dispositions.get("pending_review", 0):
                                per_query[owner_query]["kept"] += 1
                            if dispositions.get("rejected", 0):
                                per_query[owner_query]["rejected"] += 1
                        refresh_driver_stats()
                        runs_module.update_run(store, run_id, workspace, counts=counts)
                    finally:
                        store.close()
                if should_stop():
                    stopped_reason = "stopped"
                    break
                if strict_small_trial and int(
                    dispositions.get("needs_rejudge", 0) or 0
                ) > 0:
                    error_text = "tikhub_judge_failed: needs_rejudge"
                    break

        refresh_driver_stats()
        try:
            if executed_queries:
                query_planner.record_run(
                    context,
                    pack,
                    outcomes={
                        query: per_query[query] for query in executed_queries
                    },
                    task_id=task.get("task_id") if isinstance(task, dict) else None,
                )
        except Exception:
            pass

        if stopped_reason == "stopped":
            _finish(state, run_id, status="stopped", stage="stopped", counts=counts)
        elif stopped_reason == "budget_exhausted":
            counts["budget_exhausted"] = True
            _finish(
                state,
                run_id,
                status="stopped",
                stage="budget_exhausted",
                error="budget_exhausted",
                counts=counts,
            )
        elif stopped_reason in ("request_limit_reached", "load_limit_reached"):
            _finish(
                state,
                run_id,
                status="stopped",
                stage="stopped",
                error=stopped_reason,
                counts=counts,
            )
        elif circuit_reason:
            counts["circuit_open"] = True
            _finish(
                state,
                run_id,
                status="failed",
                stage="circuit_open",
                error=error_text or ("circuit_open: %s" % circuit_reason),
                counts=counts,
            )
        elif error_text:
            _finish(
                state,
                run_id,
                status="failed",
                stage="failed",
                error=error_text,
                counts=counts,
            )
        else:
            _finish(state, run_id, status="completed", stage="completed", counts=counts)
    except Exception as error:
        try:
            _finish(
                state,
                run_id,
                status="failed",
                stage="failed",
                error=_safe_error(error),
                counts=counts,
            )
        except Exception:
            pass
    finally:
        if driver is not None:
            close = getattr(driver, "close_session", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
        state.release_run(run_id)


def verify_lead(state, lead: dict, *, policy: dict | None = None) -> dict:
    return drivers_module.verify_lead_live(
        state.context,
        lead,
        settings=getattr(state, "settings", None),
        policy=policy,
    )
