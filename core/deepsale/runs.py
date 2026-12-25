"""Offline async runs: pack-driven synthetic sample and durable run records.

Every sample observation is generated from the selected pack's public
definition (boundary examples, demand cues, taxonomy) and judged through the
same ingest, prefilter, evidence and disposition path a real batch uses. The
sample transport is always labelled synthetic; no network call is made and no
real platform is imitated.

Run rows are durable in this workspace's SQLite database. A worker updates
stage and counters in short transactions between steps, so a slow step never
holds the service's global database lock and a browser refresh can always
re-read the run. On the next start of a workspace, rows left queued/running by
a previous process are marked interrupted explicitly.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta

from . import sample
from .evidence import SEMANTIC_CLASSIFICATIONS
from .packs.base import IndustryPack, focus_shapes_document

SAMPLE_PLATFORM = "sample_feed"
SAMPLE_DRIVER = "sample-driver"
SAMPLE_SOURCE = "sample"
RUN_ACTIVE_STATUSES = ("queued", "running")
RUN_TERMINAL_STATUSES = ("completed", "stopped", "failed", "interrupted")
RUN_STAGES = (
    "queued",
    "preparing",
    "fetching",
    "ingesting",
    "judging",
    "completed",
    "stopped",
    "failed",
    "interrupted",
    "circuit_open",
    "budget_exhausted",
)
RUN_NOTICE = "离线样例运行（合成素材，未访问任何真实平台）"
REAL_SOURCE_NOTICES = {
    "bsk": "真实只读免费线运行（BSK 隔离浏览器会话，仅打开公开搜索/详情/首屏评论，无任何写操作）",
    "tikhub": "付费只读接口运行（TikHub App V2 只读搜索/图文详情/评论，逐请求预留并扣减预算，默认锁闭）",
}


def run_notice(source: str) -> str:
    if source in REAL_SOURCE_NOTICES:
        return REAL_SOURCE_NOTICES[source]
    return RUN_NOTICE


class RunInProgress(RuntimeError):
    """This workspace already has a queued/running run."""

    code = "run_in_progress"

    def __init__(self, existing_run_id: str) -> None:
        self.existing_run_id = existing_run_id
        super().__init__("run_in_progress: %s" % existing_run_id)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_run_id() -> str:
    return "run-%s" % secrets.token_hex(8)


def initial_counts(observations: int = 0) -> dict:
    return {
        "observations_total": int(observations),
        "observations_ingested": 0,
        "leads_total": 0,
        "judged_total": 0,
        "pending_review": 0,
        "rejected": 0,
        "needs_rejudge": 0,
        "model_calls": 0,
        "cache_hits": 0,
        "prefilter_rejects": 0,
        "discovered_total": 0,
        "fetched_total": 0,
        "posts_fetched": 0,
        "comments_fetched": 0,
        "filtered_total": 0,
        "technical_failures": 0,
        "queries_planned": 0,
        "queries_done": 0,
        "empty_searches": 0,
        "duplicates_skipped": 0,
        "skipped_reads": 0,
        "skipped_query_cooldown": 0,
        "early_stopped": False,
        "circuit_open": False,
        "budget_exhausted": False,
        "load_limit_reached": False,
        "requests_made": 0,
        "billable_requests": 0,
        "cost_cents": 0,
        "reused_searches": 0,
        "reused_details": 0,
        "reused_comments": 0,
        "comment_backfills": 0,
        "loads_used": 0,
        "searches_made": 0,
        "details_made": 0,
    }


def pack_snapshot(pack: IndustryPack) -> dict:
    """A JSON snapshot of the exact pack instance (including feedback overrides)."""
    return {
        "name": pack.name,
        "version": pack.version,
        "direct_demand": list(pack.direct_demand),
        "indirect_intent": list(pack.indirect_intent),
        "exclude": list(pack.exclude),
        "exclude_signals": list(pack.exclude_signals),
        "exclude_codes": dict(pack.exclude_codes),
        "city_terms": list(pack.city_terms),
        "time_window_days": int(pack.time_window_days),
        "timezone": pack.timezone,
        "urgency_hours": int(pack.urgency_hours),
        "display_name": pack.display_name,
        "buyer_profile": pack.buyer_profile,
        "service_taxonomy": {
            key: list(value) for key, value in pack.service_taxonomy.items()
        },
        "supply_and_middleman_cues": {
            key: list(value) for key, value in pack.supply_and_middleman_cues.items()
        },
        "buyer_ask_cues": list(pack.buyer_ask_cues),
        "hard_rules": [rule.document() for rule in pack.hard_rules],
        "soft_preferences": [pref.document() for pref in pack.soft_preferences],
        "excluded_sides": list(pack.excluded_sides),
        "required_fields": list(pack.required_fields),
        "boundary_examples": [
            {"text": item["text"], "expected": item["expected"], "why": item["why"]}
            for item in pack.boundary_examples
        ],
        "feedback_exclude": list(pack.feedback_exclude),
        "feedback_hints": list(pack.feedback_hints),
        "search_seeds": list(pack.search_seeds),
        "service_search_seeds": {
            key: list(value) for key, value in pack.service_search_seeds.items()
        },
        "service_focus_notes": dict(pack.service_focus_notes),
        "service_focus_shapes": focus_shapes_document(pack.service_focus_shapes),
    }


def pack_from_snapshot(document: dict) -> IndustryPack:
    return IndustryPack.from_dict(document)


def sample_task_document(
    pack: IndustryPack,
    *,
    task_id: str,
    client: str,
    goal: str | None = None,
    city: str | None = None,
) -> dict:
    label = pack.display_name or pack.name
    document = {
        "task_id": task_id,
        "workspace_id": client,
        "client_id": client,
        "goal": goal or ("寻找「%s」的真实客户需求（离线样例任务）" % label),
        "platforms": [SAMPLE_PLATFORM],
        "pack": {"name": pack.name, "version": pack.version},
        "time_window_days": int(pack.time_window_days),
        "review_required": True,
    }
    if city is not None:
        document["city"] = city
    return document


def _quote(text: str) -> str:
    cleaned = text.strip()
    if len(cleaned) <= 80:
        return cleaned
    return cleaned[:80]


def _semantic_material(
    text: str,
    *,
    classification: str,
    worth_following: bool,
    side: str,
    reason: str,
) -> dict:
    return {
        "transport": {"outcome": "ok", "attempts": 1, "error_code": None},
        "material": {
            "task_match": True,
            "classification": classification,
            "side": side,
            "window": "open",
            "worth_following": worth_following,
            "confidence": 0.92 if worth_following else 0.9,
            "evidence_quote": _quote(text),
            "reason": reason,
            "missing_fields": [],
            "unknowns": [],
        },
    }


def _observation(
    observation_id: str,
    stable_source_id: str,
    text: str,
    *,
    now: datetime,
    author_handle: str,
    author_display: str,
    city: str | None,
    object_type: str = "post",
    parent_stable_source_id: str | None = None,
) -> dict:
    stamp = lambda value: value.isoformat(timespec="seconds")
    return {
        "observation_id": observation_id,
        "driver_id": SAMPLE_DRIVER,
        "collected_at": stamp(now - timedelta(minutes=5)),
        "fetch": {
            "platform": SAMPLE_PLATFORM,
            "object_type": object_type,
            "stable_source_id": stable_source_id,
            "parent_stable_source_id": parent_stable_source_id,
            "canonical_url": "https://example.invalid/%s/%s/%s"
            % (SAMPLE_PLATFORM, object_type, stable_source_id),
            "author_handle": author_handle,
            "author_display": author_display,
            "published_at": stamp(now - timedelta(days=2)),
            "structured_city": city,
            "text": text,
            "extended": {"sample": True, "synthetic": True},
        },
    }


def _unique_texts(texts: list[str], fallback: str) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for text in texts:
        cleaned = text.strip() if isinstance(text, str) else ""
        if not cleaned:
            cleaned = fallback
        candidate = cleaned
        suffix = 2
        while candidate.casefold() in seen:
            candidate = "%s（样例%d）" % (cleaned, suffix)
            suffix += 1
        seen.add(candidate.casefold())
        result.append(candidate)
    while len(result) < 2:
        base = fallback if not result else "%s（续）" % fallback
        candidate = base
        suffix = 2
        while candidate.casefold() in seen:
            candidate = "%s（样例%d）" % (base, suffix)
            suffix += 1
        seen.add(candidate.casefold())
        result.append(candidate)
    return result[:2]


def build_sample(
    pack: IndustryPack,
    task: dict,
    *,
    now: datetime | None = None,
    marker: str | None = None,
) -> dict:
    """Build one deterministic offline sample for any pack, with zero hardcoding."""
    clock = sample.sample_clock(now)
    if pack.service_taxonomy:
        topic = next(iter(pack.service_taxonomy.keys()))
    elif pack.direct_demand:
        topic = pack.direct_demand[0]
    elif pack.indirect_intent:
        topic = pack.indirect_intent[0]
    else:
        topic = "相关服务"
    task_city = (
        task.get("city").strip()
        if isinstance(task.get("city"), str) and task.get("city").strip()
        else ""
    )
    city_terms = tuple(
        item.strip()
        for item in (getattr(pack, "city_terms", ()) or ())
        if isinstance(item, str) and item.strip()
    )
    default_city = city_terms[0] if city_terms else ""
    city = task_city or default_city or None

    boundary = [dict(item) for item in pack.boundary_examples]
    positive_texts: list[str] = [
        item["text"] for item in boundary if item.get("expected") == "buyer_active"
    ]
    if (
        task_city
        and default_city
        and task_city.casefold()
        not in {term.casefold() for term in city_terms}
    ):
        replacements = [
            (default_city + district, task_city)
            for district in city_terms[1:]
        ]
        replacements.append((default_city, task_city))
        overridden: list[str] = []
        for raw_text in positive_texts:
            if not isinstance(raw_text, str):
                continue
            text = raw_text
            for old, new in replacements:
                if old and old in text:
                    text = text.replace(old, new)
            overridden.append(text)
        positive_texts = overridden
    negative_items = [
        item for item in boundary if item.get("expected") != "buyer_active"
    ]
    negative_texts: list[tuple[str, str]] = []
    for item in negative_items:
        expected = str(item.get("expected") or "noise")
        classification = (
            expected if expected in SEMANTIC_CLASSIFICATIONS else "noise"
        )
        negative_texts.append((item["text"], classification))

    positive_texts = _unique_texts(
        positive_texts,
        "想找%s合作，求推荐靠谱团队，预算充足，希望尽快联系" % topic,
    )
    used = {text.casefold() for text in positive_texts}
    cleaned_negatives: list[tuple[str, str]] = []
    fallback_negatives = [
        ("专业承接%s业务，欢迎咨询报价" % topic, "seller_ad"),
        ("整理过往%s案例参考，供大家了解" % topic, "past_recap"),
    ]
    candidates = list(negative_texts[:2])
    for fallback in fallback_negatives:
        if len(candidates) >= 2:
            break
        candidates.append(fallback)
    for raw_text, classification in candidates[:2]:
        base = raw_text.strip() if isinstance(raw_text, str) and raw_text.strip() else "非买方样例内容"
        candidate = base
        suffix = 2
        while candidate.casefold() in used:
            candidate = "%s（样例行%d）" % (base, suffix)
            suffix += 1
        used.add(candidate.casefold())
        cleaned_negatives.append((candidate, classification))
    negative_texts = cleaned_negatives

    failure_text = "想先咨询%s相关服务流程和报价，了解合作方式" % topic
    candidate = failure_text
    suffix = 2
    while candidate.casefold() in used:
        candidate = "%s（样例行%d）" % (failure_text, suffix)
        suffix += 1
    failure_text = candidate
    used.add(failure_text.casefold())

    if isinstance(marker, str) and marker.strip():
        positive_texts[0] = "%s [run-marker:%s]" % (positive_texts[0], marker.strip())

    # Synthetic sample ids are scoped to the task so repeated demo runs create
    # distinct simulated posts instead of collapsing into one workspace lead.
    task_scope = task.get("task_id") if isinstance(task.get("task_id"), str) else ""
    prefix = "OBJ-%s%s" % (pack.name, ("-" + task_scope) if task_scope else "")
    observations = [
        _observation(
            "OBS-1",
            "%s-P1" % prefix,
            positive_texts[0],
            now=clock,
            author_handle="sample_author_one",
            author_display="SAMPLE AUTHOR ONE",
            city=city,
        ),
        _observation(
            "OBS-2",
            "%s-P2" % prefix,
            positive_texts[1],
            now=clock,
            author_handle="sample_author_two",
            author_display="SAMPLE AUTHOR TWO",
            city=city,
        ),
        _observation(
            "OBS-3",
            "%s-N1" % prefix,
            negative_texts[0][0],
            now=clock,
            author_handle="sample_author_three",
            author_display="SAMPLE AUTHOR THREE",
            city=city,
        ),
        _observation(
            "OBS-4",
            "%s-N2" % prefix,
            negative_texts[1][0],
            now=clock,
            author_handle="sample_author_four",
            author_display="SAMPLE AUTHOR FOUR",
            city=city,
        ),
        _observation(
            "OBS-5",
            "%s-F1" % prefix,
            failure_text,
            now=clock,
            author_handle="sample_author_five",
            author_display="SAMPLE AUTHOR FIVE",
            city=city,
        ),
    ]
    key = lambda stable: "%s|post|%s" % (SAMPLE_PLATFORM, stable)
    p1_key = key("%s-P1" % prefix)
    p2_key = key("%s-P2" % prefix)
    n1_key = key("%s-N1" % prefix)
    n2_key = key("%s-N2" % prefix)
    f1_key = key("%s-F1" % prefix)
    replies = {
        p1_key: _semantic_material(
            positive_texts[0],
            classification="buyer_active",
            worth_following=True,
            side="client",
            reason="离线样例合成判定材料：买方主动需求",
        ),
        p2_key: _semantic_material(
            positive_texts[1],
            classification="buyer_active",
            worth_following=True,
            side="client",
            reason="离线样例合成判定材料：买方主动需求",
        ),
        n1_key: _semantic_material(
            negative_texts[0][0],
            classification=negative_texts[0][1],
            worth_following=False,
            side="unknown",
            reason="离线样例合成判定材料：非买方需求",
        ),
        n2_key: _semantic_material(
            negative_texts[1][0],
            classification=negative_texts[1][1],
            worth_following=False,
            side="unknown",
            reason="离线样例合成判定材料：非买方需求",
        ),
        f1_key: {
            "transport": {
                "outcome": "timeout",
                "attempts": 3,
                "error_code": "JUDGE_TIMEOUT",
            },
            "material": None,
        },
    }
    recovery_replies = {
        f1_key: _semantic_material(
            failure_text,
            classification="buyer_active",
            worth_following=True,
            side="client",
            reason="离线样例合成判定材料：重判恢复成功",
        )
    }
    batch_id = "batch-sample-%s-%s-%s" % (
        pack.name,
        clock.strftime("%Y%m%dT%H%M%S"),
        secrets.token_hex(3),
    )
    batch = {
        "batch_id": batch_id,
        "run_at": clock.isoformat(timespec="seconds"),
        "trigger": "sample_run",
        "task_snapshot": {
            "pack": "%s@%s" % (pack.name, pack.version),
            "goal": task.get("goal"),
            "city": task.get("city"),
            "time_window_days": task.get("time_window_days"),
        },
        "observations": observations,
    }
    return {
        "batch": batch,
        "replies": replies,
        "recovery_replies": recovery_replies,
        "failure_object_key": f1_key,
        "synthetic": True,
    }


# --- durable run records ----------------------------------------------------


def _row_document(row) -> dict:
    counts = {}
    try:
        counts = json.loads(row["counts_json"])
    except (TypeError, ValueError):
        counts = {}
    config = {}
    try:
        raw_config = row["config_json"]
    except (KeyError, IndexError):
        raw_config = None
    if isinstance(raw_config, str) and raw_config.strip():
        try:
            parsed = json.loads(raw_config)
            if isinstance(parsed, dict):
                config = parsed
        except (TypeError, ValueError):
            config = {}
    task = {}
    try:
        parsed_task = json.loads(row["task_json"])
        if isinstance(parsed_task, dict):
            task = parsed_task
    except (TypeError, ValueError, KeyError):
        task = {}
    source = row["source"]
    conditions = {
        "goal": task.get("goal"),
        "city": task.get("city"),
        "time_window_days": task.get("time_window_days"),
        "platforms": list(task.get("platforms") or []),
        "review_required": bool(task.get("review_required", False)),
    }
    return {
        "run_id": row["run_id"],
        "task_id": row["task_id"],
        "pack": {"name": row["pack_name"], "version": row["pack_version"]},
        "source": source,
        "synthetic": source == SAMPLE_SOURCE,
        "notice": run_notice(source),
        "status": row["status"],
        "stage": row["stage"],
        "marker": row["marker"],
        "batch_id": row["batch_id"],
        "counts": counts,
        "conditions": conditions,
        "options": config.get("options") or {},
        "plan": config.get("plan") or {},
        "error": row["error"],
        "stop_requested": bool(row["stop_requested"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def create_run(
    store,
    *,
    run_id: str,
    workspace: str,
    client: str,
    task: dict,
    batch: dict | None,
    pack_document: dict,
    replies: dict | None = None,
    recovery_replies: dict | None = None,
    marker: str | None,
    source: str = SAMPLE_SOURCE,
    config: dict | None = None,
    counts: dict | None = None,
) -> dict:
    """Persist one queued run, enforcing one active run per workspace."""
    stamp = now_iso()
    batch = dict(batch) if isinstance(batch, dict) else {}
    replies = dict(replies) if isinstance(replies, dict) else {}
    recovery_replies = dict(recovery_replies) if isinstance(recovery_replies, dict) else {}
    config = dict(config) if isinstance(config, dict) else {}
    if counts is None:
        counts = initial_counts(len(batch.get("observations") or ()))
    else:
        merged = initial_counts(int(counts.get("observations_total") or 0))
        merged.update(counts)
        counts = merged
    with store._transaction() as connection:
        active = connection.execute(
            "SELECT run_id FROM runs WHERE workspace_id = ? AND status IN ('queued', 'running') "
            "ORDER BY created_at, run_id LIMIT 1",
            (workspace,),
        ).fetchone()
        if active is not None:
            raise RunInProgress(active["run_id"])
        connection.execute(
            "INSERT INTO runs(run_id, workspace_id, client_id, task_id, pack_name, "
            "pack_version, source, status, stage, marker, task_json, batch_json, "
            "pack_json, replies_json, recovery_replies_json, counts_json, config_json, error, "
            "stop_requested, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 'queued', ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, ?, ?)",
            (
                run_id,
                workspace,
                client,
                task["task_id"],
                task["pack"]["name"],
                task["pack"]["version"],
                source,
                marker,
                json.dumps(task, ensure_ascii=False, sort_keys=True),
                json.dumps(batch, ensure_ascii=False, sort_keys=True),
                json.dumps(pack_document, ensure_ascii=False, sort_keys=True),
                json.dumps(replies, ensure_ascii=False, sort_keys=True),
                json.dumps(recovery_replies, ensure_ascii=False, sort_keys=True),
                json.dumps(counts, sort_keys=True),
                json.dumps(config, ensure_ascii=False, sort_keys=True),
                stamp,
                stamp,
            ),
        )
        row = connection.execute(
            "SELECT * FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return _row_document(row)


def active_run_id(store, workspace: str) -> str | None:
    row = store._connection.execute(
        "SELECT run_id FROM runs WHERE workspace_id = ? "
        "AND status IN ('queued', 'running') ORDER BY created_at, run_id LIMIT 1",
        (workspace,),
    ).fetchone()
    return row["run_id"] if row is not None else None


def get_run_row(store, run_id: str, workspace: str):
    row = store._connection.execute(
        "SELECT * FROM runs WHERE run_id = ? AND workspace_id = ?",
        (run_id, workspace),
    ).fetchone()
    return dict(row) if row is not None else None


def get_run(store, run_id: str, workspace: str) -> dict | None:
    row = get_run_row(store, run_id, workspace)
    return _row_document(row) if row is not None else None


def list_runs(
    store, workspace: str, *, limit: int = 100, client: str | None = None
) -> list[dict]:
    query = "SELECT * FROM runs WHERE workspace_id = ?"
    params: list = [workspace]
    if client is not None:
        query += " AND client_id = ?"
        params.append(str(client))
    query += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
    params.append(int(limit))
    rows = store._connection.execute(query, params).fetchall()
    return [_row_document(row) for row in rows]


def update_run(store, run_id: str, workspace: str, **fields) -> dict | None:
    allowed = {
        "status",
        "stage",
        "batch_id",
        "counts",
        "error",
        "stop_requested",
        "started_at",
        "finished_at",
    }
    columns = {"counts": "counts_json"}
    updates = []
    params: list = []
    for name, value in fields.items():
        if name not in allowed:
            continue
        if name == "counts":
            value = json.dumps(value, sort_keys=True)
        elif name == "stop_requested":
            value = 1 if value else 0
        updates.append("%s = ?" % columns.get(name, name))
        params.append(value)
    if not updates:
        return get_run(store, run_id, workspace)
    updates.append("updated_at = ?")
    params.append(now_iso())
    params.extend([run_id, workspace])
    with store._transaction() as connection:
        connection.execute(
            "UPDATE runs SET %s WHERE run_id = ? AND workspace_id = ?" % ", ".join(updates),
            params,
        )
        row = connection.execute(
            "SELECT * FROM runs WHERE run_id = ? AND workspace_id = ?",
            (run_id, workspace),
        ).fetchone()
        return _row_document(row) if row is not None else None


def request_stop(store, run_id: str, workspace: str) -> dict | None:
    row = get_run_row(store, run_id, workspace)
    if row is None:
        return None
    if row["status"] in RUN_ACTIVE_STATUSES:
        with store._transaction() as connection:
            connection.execute(
                "UPDATE runs SET stop_requested = 1, updated_at = ? "
                "WHERE run_id = ? AND workspace_id = ? AND status IN ('queued', 'running')",
                (now_iso(), run_id, workspace),
            )
    return get_run(store, run_id, workspace)


def recover_stale_runs(store, workspace: str, active_run_ids) -> list[str]:
    """Mark queued/running rows owned by a dead process as interrupted."""
    active = {str(item) for item in (active_run_ids or ())}
    rows = store._connection.execute(
        "SELECT run_id FROM runs WHERE workspace_id = ? AND status IN ('queued', 'running')",
        (workspace,),
    ).fetchall()
    stale = [row["run_id"] for row in rows if row["run_id"] not in active]
    if not stale:
        return []
    stamp = now_iso()
    with store._transaction() as connection:
        for run_id in stale:
            connection.execute(
                "UPDATE runs SET status = 'interrupted', stage = 'interrupted', "
                "error = 'service_restarted', finished_at = ?, updated_at = ? "
                "WHERE run_id = ? AND workspace_id = ? "
                "AND status IN ('queued', 'running')",
                (stamp, stamp, run_id, workspace),
            )
    return stale


def recovery_replies_for_task(store, task_id: str, workspace: str) -> dict | None:
    row = store._connection.execute(
        "SELECT recovery_replies_json FROM runs WHERE task_id = ? AND workspace_id = ? "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (task_id, workspace),
    ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["recovery_replies_json"])
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def recovery_replies_for_batch(store, batch_id: str, workspace: str) -> dict | None:
    """Recovery material keyed by the original observed batch, not last task run."""
    row = store._connection.execute(
        "SELECT recovery_replies_json FROM runs WHERE batch_id = ? AND workspace_id = ? "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (batch_id, workspace),
    ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["recovery_replies_json"])
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None
