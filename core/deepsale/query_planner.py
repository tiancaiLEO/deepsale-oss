"""One task/pack-scoped query planner: split/merge, histogram tuning, audit, early stop.

Everything derives from the current task's conditions and the current pack's
declarative fields (plus this workspace's own review reasons). There is no
global active industry, no process environment read, and no cross-workspace
state: the small audit file lives under this workspace's ``config/query_plans``.
"""

from __future__ import annotations

import json
import hashlib
import os
import re
import secrets
from datetime import datetime

from .feedback_profile import build_feedback_profile

_SPLIT_RE = re.compile(r"[，,。；;、/\\|\n\r\t]+")
_WS_RE = re.compile(r"\s+")
_QUANTITY_PREFIX_RE = re.compile(
    r"^\s*(?:约|至少|大概|前)?\s*"
    r"[0-9一二两三四五六七八九十百千万]+\s*"
    r"(?:条|个|篇|份|家|批|单|位)\s*"
)
_FILLERS = (
    "高潜消费",
    "高潜",
    "想找",
    "寻找",
    "求推荐",
    "有没有推荐",
    "给我",
    "找到",
    "帮我",
    "请问",
    "需要",
    "潜客",
    "潜在",
    "意向",
    "精准",
    "真实",
    "一下",
    "几条",
    "几个",
    "找",
    "求",
    "推荐",
    "靠谱",
    "合作",
    "消费",
    "需求",
    "线索",
    "客户",
    "团队",
    "公司",
    "服务",
    "项目",
    "的",
    "和",
    "与",
    "及",
    "我们",
    "请",
)
DEFAULT_MAX_QUERIES = 4
DEFAULT_MIN_TUNING_COUNT = 2
DEFAULT_EARLY_STOP = {
    "max_empty_searches": 1,
    "max_duplicate_searches": 2,
}

_AD_CODE_MARKERS = (
    "advert",
    "seller",
    "self_promotion",
    "middleman",
    "dispatch",
    "广告",
    "派单",
    "中介",
    "抽成",
    "转包",
)
_JOB_CODE_MARKERS = ("fulltime", "job", "onsite", "hiring", "招聘", "求职", "坐班")
_CITY_CODE_MARKERS = ("city", "region", "城市", "地域")
_BUDGET_CODE_MARKERS = ("budget", "low_ticket", "low-ticket", "预算", "价")
_EXPIRED_CODE_MARKERS = ("expired", "stale", "过期")


def _clean_text(value, limit: int = 40) -> str:
    if not isinstance(value, str):
        return ""
    text = _WS_RE.sub(" ", value.replace("\x00", " ")).strip()
    if len(text) > limit:
        text = text[:limit].strip()
    return text


def _scratch_name(path=None) -> str:
    del path
    return "%s.tmp" % secrets.token_hex(8)


def _dedupe(items, limit: int | None = None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = _clean_text(item)
        if not text:
            continue
        folded = text.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        result.append(text)
        if limit is not None and len(result) >= limit:
            break
    return result


def split_terms(value: str, *, limit: int = 8) -> list[str]:
    """Split one goal string into compact terms without inventing words."""
    if not isinstance(value, str):
        return []
    filler_set = {filler.casefold() for filler in _FILLERS}
    terms: list[str] = []
    for chunk in _SPLIT_RE.split(value):
        cleaned = _WS_RE.sub(" ", chunk).strip()
        if not cleaned:
            continue
        # Split Chinese compounds on a few generic connectors while keeping the
        # original chunk first so a literal phrase is never lost.
        pieces = [cleaned]
        for filler in _FILLERS:
            next_pieces: list[str] = []
            for piece in pieces:
                if len(piece) > len(filler) and filler in piece:
                    for part in piece.split(filler):
                        part = part.strip()
                        if len(part) >= 2:
                            next_pieces.append(part)
                else:
                    next_pieces.append(piece)
            pieces = next_pieces
        for piece in pieces:
            candidate = _clean_text(_QUANTITY_PREFIX_RE.sub("", piece, count=1))
            if (
                candidate
                and candidate.casefold() not in filler_set
                and len(candidate) >= 2
            ):
                terms.append(candidate)
            if len(terms) >= limit:
                return _dedupe(terms, limit)
    return _dedupe(terms, limit)


def _render_seed(
    seed: str,
    city: str | None,
    *,
    default_city: str = "",
    city_terms=(),
) -> str:
    if not isinstance(seed, str):
        return ""
    explicit_city = _clean_text(city)
    default_city = _clean_text(default_city)
    text = seed.replace("{city}", explicit_city or default_city or "")
    if (
        explicit_city
        and default_city
        and explicit_city.casefold() != default_city.casefold()
    ):
        replacements = []
        for district in city_terms[1:] if city_terms else ():
            cleaned_district = _clean_text(district)
            if cleaned_district:
                replacements.append(
                    (default_city + cleaned_district, explicit_city)
                )
        replacements.append((default_city, explicit_city))
        for old, new in replacements:
            if old and old in text:
                text = text.replace(old, new)
    return _clean_text(text)


def _pack_vocabulary(pack) -> list[str]:
    """Declared pack words only: no industry or city literal lives here."""
    vocabulary: list[str] = []
    taxonomy = getattr(pack, "service_taxonomy", None)
    if hasattr(taxonomy, "items"):
        try:
            for key, value in taxonomy.items():
                if isinstance(key, str):
                    vocabulary.append(key)
                if isinstance(value, str):
                    vocabulary.append(value)
                elif isinstance(value, (list, tuple, set)):
                    vocabulary.extend(
                        item for item in value if isinstance(item, str)
                    )
        except Exception:
            pass
    for field_name in ("direct_demand", "indirect_intent", "search_seeds"):
        values = getattr(pack, field_name, ()) or ()
        if isinstance(values, str):
            values = (values,)
        for item in values:
            if isinstance(item, str):
                vocabulary.append(item)
    return [
        token.strip().casefold()
        for token in vocabulary
        if isinstance(token, str) and token.strip()
    ]


def _pack_relevance(term: str, vocabulary: list[str]) -> int:
    folded = term.casefold().strip()
    if not folded:
        return 0
    score = 0
    for token in vocabulary:
        if folded == token:
            score += 4
        elif token in folded:
            score += 3
        elif folded in token:
            score += 1
    return score


def _rank_goal_terms(pack, terms: list[str]) -> list[str]:
    """Stable relevance order against the current pack's own vocabulary."""
    vocabulary = _pack_vocabulary(pack)
    scored = [
        (index, term, _pack_relevance(term, vocabulary))
        for index, term in enumerate(terms)
    ]
    scored.sort(key=lambda item: (-item[2], item[0]))
    return [term for _index, term, _score in scored]


def build_base_queries(pack, task: dict, *, max_queries: int = DEFAULT_MAX_QUERIES) -> list[str]:
    task = task if isinstance(task, dict) else {}
    city_terms = tuple(getattr(pack, "city_terms", ()) or ())
    explicit_city = _clean_text(task.get("city"))
    default_city = _clean_text(city_terms[0]) if city_terms else ""
    city = explicit_city or default_city
    candidates: list[str] = []
    raw_goal = task.get("goal") or ""
    if isinstance(raw_goal, str) and "「" in raw_goal and "」" in raw_goal:
        quoted = _clean_text(raw_goal.split("「", 1)[1].split("」", 1)[0])
        goal_terms = [quoted] if quoted else split_terms(raw_goal)
    else:
        goal_terms = split_terms(raw_goal)
    vocabulary = _pack_vocabulary(pack)
    scored = [
        (index, term, _pack_relevance(term, vocabulary))
        for index, term in enumerate(goal_terms)
    ]
    matched_terms = [
        term
        for _index, term, score in sorted(
            scored, key=lambda item: (-item[2], item[0])
        )
        if score > 0
    ]
    unmatched_terms = [
        term
        for _index, term, score in sorted(scored, key=lambda item: item[0])
        if score == 0
    ]
    raw_buyer_cues = getattr(pack, "buyer_ask_cues", ()) or ()
    if isinstance(raw_buyer_cues, str):
        raw_buyer_cues = (raw_buyer_cues,)
    buyer_cues = [
        cue.strip()
        for cue in raw_buyer_cues
        if isinstance(cue, str) and cue.strip()
    ]
    buyer_ask = buyer_cues[0] if buyer_cues else ""

    def has_buyer_ask(term: str) -> bool:
        folded = term.casefold()
        return any(cue.casefold() in folded for cue in buyer_cues)

    for term in matched_terms:
        term_has_city = bool(explicit_city) and (
            explicit_city.casefold() in term.casefold()
        )
        plain = (
            "%s %s" % (explicit_city, term)
            if explicit_city and not term_has_city
            else term
        )
        if buyer_ask and not has_buyer_ask(term):
            if explicit_city and not term_has_city:
                candidates.append("%s %s %s" % (explicit_city, term, buyer_ask))
            else:
                candidates.append("%s %s" % (term, buyer_ask))
        candidates.append(plain)

    search_seeds = getattr(pack, "search_seeds", ()) or ()
    for seed in search_seeds:
        rendered = _render_seed(
            seed,
            explicit_city or city,
            default_city=default_city,
            city_terms=city_terms,
        )
        if rendered:
            candidates.append(rendered)
    taxonomy = getattr(pack, "service_taxonomy", {}) or {}
    if len(candidates) < max_queries:
        for key in list(taxonomy.keys()):
            candidates.append("%s %s" % (city, key) if city else key)
    if not search_seeds and not taxonomy:
        for term in unmatched_terms:
            candidates.append(term)
            if explicit_city and explicit_city.casefold() not in term.casefold():
                candidates.append("%s %s" % (explicit_city, term))
    return _dedupe(candidates, max_queries)


def reject_histogram(store, pack, *, task_id: str | None = None) -> dict:
    """Merge human rejection labels and automatic reject codes for this pack."""
    if store is None:
        return {}
    histogram: dict[str, int] = {}
    try:
        profile = build_feedback_profile(
            store,
            pack,
            task_id=task_id,
            pack_version=getattr(pack, "version", None),
        )
        for key, value in (profile.get("reject_reason_histogram") or {}).items():
            if isinstance(key, str) and key.strip() and isinstance(value, int) and value > 0:
                histogram[key.strip()] = histogram.get(key.strip(), 0) + value
    except Exception:
        pass
    try:
        client = store.context.client
        query = (
            "SELECT j.reject_code AS code, COUNT(*) AS n, "
            "b.snapshot_json AS snapshot_json FROM judgments j "
            "JOIN leads l ON l.lead_id = j.lead_id "
            "JOIN batches b ON b.batch_id = l.first_batch_id "
            "WHERE j.reject_code IS NOT NULL AND l.client = ? AND b.client = ? "
        )
        params: list = [client, client]
        if task_id is not None:
            query += "AND l.task_id = ? "
            params.append(str(task_id))
        query += "GROUP BY j.reject_code, b.batch_id"
        for row in store._connection.execute(query, params).fetchall():
            code = str(row["code"] or "").strip()
            if not code:
                continue
            try:
                snapshot = json.loads(row["snapshot_json"])
            except (TypeError, ValueError):
                continue
            if not _snapshot_matches_pack(snapshot, pack):
                continue
            if code:
                histogram[code] = histogram.get(code, 0) + int(row["n"] or 0)
    except Exception:
        pass
    return dict(sorted(histogram.items(), key=lambda item: (-item[1], item[0])))


def _marker_hit(code: str, markers) -> bool:
    folded = code.casefold()
    return any(marker.casefold() in folded for marker in markers)


def _snapshot_matches_pack(snapshot, pack) -> bool:
    name = getattr(pack, "name", None)
    version = getattr(pack, "version", None)
    if not isinstance(snapshot, dict):
        return False
    stack = [snapshot]
    seen = 0
    while stack and seen < 200:
        seen += 1
        current = stack.pop()
        if isinstance(current, dict):
            for key in ("pack", "pack_name"):
                if key not in current:
                    continue
                value = current.get(key)
                found_name = None
                found_version = None
                if isinstance(value, dict):
                    found_name = value.get("name")
                    found_version = value.get("version")
                elif isinstance(value, str) and value.strip():
                    text = value.strip()
                    if "@" in text:
                        found_name, _, found_version = text.partition("@")
                    else:
                        found_name = text
                if isinstance(found_name, str) and found_name.strip() == name:
                    if version in (None, ""):
                        return True
                    if (
                        found_version is not None
                        and str(found_version).strip() == str(version)
                    ):
                        return True
            for value in current.values():
                if isinstance(value, (dict, list)):
                    stack.append(value)
        elif isinstance(current, list):
            for item in current:
                if isinstance(item, (dict, list)):
                    stack.append(item)
    return False


def _tuning_terms(code: str, pack, query: str, city: str | None) -> tuple[str, list[str], str]:
    folded = query.casefold()
    if _marker_hit(code, _AD_CODE_MARKERS):
        cues = [c for c in (getattr(pack, "buyer_ask_cues", ()) or ()) if isinstance(c, str) and c.strip() and c.casefold() not in folded]
        added = [cues[0].strip()] if cues else []
        return "append_buyer_cue", added, "投放词/同行广告偏多：追加本包买家求购线索词"
    if _marker_hit(code, _JOB_CODE_MARKERS):
        added = []
        for token in getattr(pack, "direct_demand", ()) or ():
            if isinstance(token, str) and token.strip() and token.casefold() not in folded:
                added = [token.strip()]
                break
        if not added:
            added = ["外包"]
        return "append_demand_token", added, "招聘/坐班内容偏多：追加本包需求形态词"
    if _marker_hit(code, _CITY_CODE_MARKERS):
        if city and city.casefold() not in folded:
            return "prepend_city", [city], "非目标城市偏多：前置任务目标城市"
        return "no_change", [], "城市拒因已体现在查询中"
    if _marker_hit(code, _BUDGET_CODE_MARKERS):
        if "预算" not in folded:
            return "append_budget", ["预算"], "低预算/免费内容偏多：追加预算限定词"
        return "no_change", [], "预算拒因已体现在查询中"
    if _marker_hit(code, _EXPIRED_CODE_MARKERS):
        return "no_change", [], "过期内容偏多：保持查询并依赖时间窗口与早停"
    return "no_change", [], "记录拒因供人工调整词表"


def tune_queries(
    queries: list[str],
    histogram: dict,
    pack,
    *,
    city: str | None = None,
    max_queries: int = DEFAULT_MAX_QUERIES,
    min_tuning_count: int = DEFAULT_MIN_TUNING_COUNT,
) -> tuple[list[str], list[dict]]:
    tuned = list(queries)
    tuning: list[dict] = []
    for code, count in sorted(
        histogram.items(), key=lambda item: (-int(item[1]), str(item[0]))
    )[:8]:
        if not isinstance(count, int) or count < min_tuning_count:
            continue
        representative = tuned[0] if tuned else ""
        action, added, note = _tuning_terms(str(code), pack, representative, city)
        entry = {
            "code": str(code),
            "count": int(count),
            "action": action,
            "added_terms": list(added),
            "note": note,
        }
        tuning.append(entry)
        if not added:
            continue
        updated: list[str] = []
        for query in tuned:
            candidate = query
            if action == "prepend_city":
                candidate = "%s %s" % (added[0], query)
            else:
                if added[0].casefold() not in query.casefold():
                    candidate = "%s %s" % (query, added[0])
            updated.append(candidate)
        tuned = _dedupe(updated, max_queries)
    return tuned, tuning


def _plan_state_path(context, pack, task_id=None):
    task_text = (
        task_id.strip()
        if isinstance(task_id, str) and task_id.strip()
        else None
    )
    identity = json.dumps(
        {
            "version": 1,
            "pack": {"name": str(pack.name), "version": str(pack.version)},
            "task_id": task_text,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    filename = "qp-%s.json" % digest
    return (
        context.base_dir
        / "config"
        / "query_plans"
        / filename
    )


def _plan_task_identity(task_id):
    return (
        task_id.strip()
        if isinstance(task_id, str) and task_id.strip()
        else None
    )


def _load_plan_state(context, pack, task_id=None, *, strict: bool = False) -> dict:
    def invalid():
        if strict:
            raise ValueError("query_plan_state_abnormal")
        return {}

    try:
        path = _plan_state_path(context, pack, task_id)
        owned = context.require_owned(path)
        if not owned.exists():
            return {}
        payload = json.loads(owned.read_text(encoding="utf-8"))
    except Exception:
        return invalid()
    if not isinstance(payload, dict):
        return invalid()
    if payload.get("version") != 1:
        return invalid()
    declared = payload.get("pack")
    if (
        not isinstance(declared, dict)
        or declared.get("name") != pack.name
        or declared.get("version") != pack.version
        or payload.get("task_id") != _plan_task_identity(task_id)
    ):
        return invalid()
    queries = payload.get("queries")
    if not isinstance(queries, dict):
        return invalid()
    cleaned: dict[str, dict] = {}
    for name, stats in queries.items():
        if not isinstance(name, str) or not isinstance(stats, dict):
            continue
        runs = max(0, int(stats.get("runs", 0) or 0))
        kept = max(0, int(stats.get("kept", 0) or 0))
        if "zero_streak" in stats:
            zero_streak = max(0, int(stats.get("zero_streak", 0) or 0))
        else:
            zero_streak = 0 if kept > 0 else runs
        cleaned[name] = {
            "runs": runs,
            "discovered": max(0, int(stats.get("discovered", 0) or 0)),
            "fetched": max(0, int(stats.get("fetched", 0) or 0)),
            "kept": kept,
            "rejected": max(0, int(stats.get("rejected", 0) or 0)),
            "last_used": stats.get("last_used") if isinstance(stats.get("last_used"), str) else None,
            "zero_streak": zero_streak,
        }
    return cleaned


def _reconcile_queries(
    queries: list[str],
    state: dict,
    max_queries: int,
    *,
    rotate_untried: bool = True,
) -> tuple[list[str], dict]:
    zero_yield_all = sorted(
        query
        for query, stats in state.items()
        if isinstance(stats, dict)
        and int(stats.get("runs", 0) or 0) >= 2
        and int(stats.get("zero_streak", 0) or 0) >= 2
    )
    zero_yield = [query for query in queries if query in zero_yield_all]
    removed: list[str] = []
    active = list(queries)
    for query in zero_yield:
        if len(active) <= 1:
            break
        active.remove(query)
        removed.append(query)
    has_tried = rotate_untried and any(
        isinstance(stats, dict)
        and int(stats.get("runs", 0) or 0) > 0
        for stats in state.values()
    )
    if has_tried:
        indexed = list(enumerate(active))
        indexed.sort(
            key=lambda item: (
                int(
                    (
                        state.get(item[1])
                        if isinstance(state.get(item[1]), dict)
                        else {}
                    ).get("runs", 0)
                    or 0
                ),
                item[0],
            )
        )
        active = [query for _index, query in indexed]
    selected = active[:max_queries]
    audit = {
        "active": selected,
        "seen_before": sorted(state.keys()),
        "unused": [q for q in state.keys() if q not in selected],
        "zero_yield": zero_yield_all,
        "removed": removed,
        "suggested_drops": list(zero_yield_all),
    }
    return selected, audit


def build_plan(
    context,
    pack,
    task: dict,
    *,
    store=None,
    options: dict | None = None,
    histogram: dict | None = None,
    max_queries: int | None = None,
    min_tuning_count: int = DEFAULT_MIN_TUNING_COUNT,
    rotate_untried: bool = True,
) -> dict:
    options = options if isinstance(options, dict) else {}
    chosen_max = max_queries or int(options.get("max_queries") or DEFAULT_MAX_QUERIES)
    chosen_max = max(1, min(chosen_max, 10))
    city = _clean_text((task or {}).get("city") if isinstance(task, dict) else None) or None
    task_id = (
        (task or {}).get("task_id") if isinstance(task, dict) else None
    )
    state_task_id = (
        (task or {}).get("state_task_id")
        if isinstance(task, dict)
        else None
    )
    state = _load_plan_state(
        context, pack, state_task_id if state_task_id is not None else task_id
    )
    pool_limit = max(chosen_max, len(state) + chosen_max, 12)
    base_pool = build_base_queries(
        pack,
        task if isinstance(task, dict) else {},
        max_queries=pool_limit,
    )
    base = base_pool[:chosen_max]
    hist = (
        histogram
        if isinstance(histogram, dict)
        else reject_histogram(store, pack, task_id=task_id)
    )
    tuned, tuning = tune_queries(
        base_pool,
        hist,
        pack,
        city=city,
        max_queries=pool_limit,
        min_tuning_count=min_tuning_count,
    )
    active, audit = _reconcile_queries(
        tuned, state, chosen_max, rotate_untried=rotate_untried
    )
    return {
        "pack": {"name": pack.name, "version": pack.version},
        "goal": (task or {}).get("goal") if isinstance(task, dict) else None,
        "city": city,
        "base_queries": base,
        "queries": active,
        "tuning": tuning,
        "reject_histogram": hist,
        "min_tuning_count": int(min_tuning_count),
        "word_audit": audit,
        "early_stop": dict(DEFAULT_EARLY_STOP),
        "max_queries": chosen_max,
    }


def record_run(
    context,
    pack,
    *,
    outcomes: dict,
    now: datetime | None = None,
    task_id: str | None = None,
) -> dict:
    """Update the per-workspace/per-pack query audit state after a real run."""
    if not isinstance(outcomes, dict):
        return {}
    stamp = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
    path = _plan_state_path(context, pack, task_id)
    directory = path.parent
    base_real = os.path.realpath(context.base_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if not os.path.realpath(directory).startswith(base_real + os.sep) and os.path.realpath(directory) != base_real:
        raise ValueError("query_plan_directory_outside_workspace")
    state = _load_plan_state(context, pack, task_id, strict=True)
    for query, stats in outcomes.items():
        cleaned = _clean_text(query, 64)
        if not cleaned or not isinstance(stats, dict):
            continue
        entry = state.setdefault(
            cleaned,
            {
                "runs": 0,
                "discovered": 0,
                "fetched": 0,
                "kept": 0,
                "rejected": 0,
                "last_used": None,
                "zero_streak": 0,
            },
        )
        kept_added = max(0, int(stats.get("kept", 0) or 0))
        entry["runs"] += 1
        entry["discovered"] += max(0, int(stats.get("discovered", 0) or 0))
        entry["fetched"] += max(0, int(stats.get("fetched", 0) or 0))
        entry["kept"] += kept_added
        entry["rejected"] += max(0, int(stats.get("rejected", 0) or 0))
        entry["last_used"] = stamp
        if kept_added > 0:
            entry["zero_streak"] = 0
        else:
            entry["zero_streak"] = int(entry.get("zero_streak", 0) or 0) + 1
    owned = context.require_owned(path)
    text = json.dumps(
        {
            "version": 1,
            "pack": {"name": pack.name, "version": pack.version},
            "task_id": _plan_task_identity(task_id),
            "queries": state,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    scratch = None
    handle = None
    for _ in range(10):
        candidate = owned.with_name(_scratch_name(owned))
        try:
            context.require_owned(candidate)
            handle = os.open(
                str(candidate),
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError:
            continue
        scratch = candidate
        break
    if handle is None or scratch is None:
        raise ValueError("query_plan_scratch_name_exhausted")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            handle = None
            stream.write(text)
        context.require_owned(owned)
        os.replace(scratch, owned)
    except BaseException:
        if handle is not None:
            try:
                os.close(handle)
            except OSError:
                pass
        if scratch is not None:
            try:
                scratch.unlink()
            except OSError:
                pass
        raise
    return state


def should_early_stop(
    *,
    empty_streak: int,
    duplicate_streak: int,
    early_stop: dict | None = None,
) -> bool:
    config = early_stop if isinstance(early_stop, dict) else DEFAULT_EARLY_STOP
    max_empty = int(config.get("max_empty_searches", DEFAULT_EARLY_STOP["max_empty_searches"]))
    max_duplicate = int(
        config.get("max_duplicate_searches", DEFAULT_EARLY_STOP["max_duplicate_searches"])
    )
    return int(empty_streak) >= max_empty or int(duplicate_streak) >= max_duplicate


def plan_payload(context, pack, task: dict, *, store=None, options: dict | None = None) -> dict:
    plan = build_plan(context, pack, task, store=store, options=options)
    return {
        "ok": True,
        "plan": plan,
        "notice": "查询计划仅基于当前任务条件、当前行业包与本工作区拒因统计生成；不读取其他工作区或全局行业。",
    }
