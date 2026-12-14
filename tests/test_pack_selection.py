"""1C pack selection: per-workspace loading, isolation and no-fallback behaviour."""

from __future__ import annotations

from datetime import datetime

import pytest

from c_harness import (
    DESIGN_PACK,
    RecordingJudgeClient,
    load_spec,
    open_store,
    open_workspace,
    registry_for,
    signals_from_batch,
    write_pack,
)
from deepsale.ingest import ingest_batch
from deepsale.judge import judge_batch
from deepsale.models import LeadSignal, SourceLocator
from deepsale.packs.base import InvalidPack, PackNotFound
from deepsale.prefilter import prefilter_list_item
from deepsale.tasks import extract_task_spec

from c_harness import build_adapters, drivers_for


def _signal(text, *, object_type="post", city="SAMPLE-CITY-A"):
    return LeadSignal(
        locator=SourceLocator("xiaohongshu", object_type, "SRC-X"),
        canonical_url="https://example.invalid/xhs/post/SRC-X",
        text=text,
        author_id="sample_author",
        author_display="SAMPLE AUTHOR",
        published_at="2026-12-10T10:00:00+08:00",
        observed_at="2026-12-13T08:00:00+08:00",
        city=city,
        parent_stable_source_id=None,
        extended={},
        driver_id="sim-x",
        observation_id="obs-x",
    )


def _task(task_id="task-x", ws_id="alpha", client_id="client_alpha"):
    return {
        "task_id": task_id,
        "workspace_id": ws_id,
        "client_id": client_id,
        "platforms": ["xiaohongshu"],
        "pack": {"name": "design", "version": "0.1.0"},
        "city": "SAMPLE-CITY-A",
    }


def _spec(pack, task=None, clock=None):
    base = _task()
    if task:
        base.update(task)
    return extract_task_spec(base, pack, clock=clock or datetime.fromisoformat("2026-12-13T09:00:00+08:00"))


def test_interleaved_packs_in_one_process(tmp_path) -> None:
    context = open_workspace(tmp_path / "interleaved")
    write_pack(context, DESIGN_PACK)
    travel = dict(DESIGN_PACK)
    travel["name"] = "travel"
    travel["direct_demand"] = ["private car", "car rental"]
    travel["exclude"] = ["packaging"]
    travel["exclude_codes"] = {"packaging": "not_travel_demand"}
    write_pack(context, travel)

    registry = registry_for(context)
    design = registry.load("design", "0.1.0")
    travel_pack = registry.load("travel", "0.1.0")
    design_spec = _spec(design)
    travel_spec = _spec(travel_pack)

    design_text = "We are outsourcing packaging design for our own brand."
    travel_text = "We need a private car for a group tour next month."
    assert prefilter_list_item(design_spec, _signal(design_text)) is None
    assert prefilter_list_item(design_spec, _signal(travel_text)) is None
    assert prefilter_list_item(travel_spec, _signal(travel_text)) is None
    reason = prefilter_list_item(travel_spec, _signal(design_text))
    assert reason is not None and reason.code == "not_travel_demand"

    # The two specs keep their own rules when used alternately.
    assert design_spec.rules_fingerprint != travel_spec.rules_fingerprint
    assert prefilter_list_item(design_spec, _signal(design_text)) is None


def test_two_clients_same_name_different_rules_are_isolated(tmp_path) -> None:
    root = tmp_path / "two-clients"
    alpha_context = open_workspace(root, "client_alpha")
    beta_context = open_workspace(root, "client_beta")
    alpha_pack = dict(DESIGN_PACK)
    beta_pack = dict(DESIGN_PACK)
    beta_pack["exclude"] = ["packaging"]
    beta_pack["exclude_codes"] = {"packaging": "beta_excludes_design"}
    write_pack(alpha_context, alpha_pack)
    write_pack(beta_context, beta_pack)

    alpha = registry_for(alpha_context).load("design", "0.1.0")
    beta = registry_for(beta_context).load("design", "0.1.0")
    assert alpha.name == beta.name == "design"
    assert alpha.version == beta.version == "0.1.0"
    assert alpha.rules_fingerprint != beta.rules_fingerprint

    text = "We are outsourcing packaging design."
    assert prefilter_list_item(_spec(alpha), _signal(text)) is None
    reason = prefilter_list_item(_spec(beta), _signal(text))
    assert reason is not None and reason.code == "beta_excludes_design"


def test_a_custom_pack_runs_prefilter_judge_and_ingest_without_any_sample_pack(tmp_path) -> None:
    root = tmp_path / "custom"
    context = open_workspace(root, "client_alpha")
    custom = {
        "name": "custom-industry",
        "version": "0.0.1",
        "direct_demand": ["coffee roasting"],
        "indirect_intent": ["beans"],
        "exclude": ["hiring"],
        "exclude_codes": {"hiring": "fulltime_onsite_position"},
        "exclude_signals": [],
        "city_terms": ["SAMPLE-CITY-A"],
        "time_window_days": 30,
        "timezone": "+08:00",
        "urgency_hours": 96,
    }
    write_pack(context, custom)
    store = open_store(root)
    store.bind_task("task-custom", "alpha")
    registry = registry_for(context)
    pack = registry.load("custom-industry", "0.0.1")
    task = _task(task_id="task-custom")
    task["pack"] = {"name": "custom-industry", "version": "0.0.1"}
    spec = load_spec(task, pack)

    batch = {
        "batch_id": "batch-custom-1",
        "run_at": "2026-12-13T08:00:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {"pack": "custom-industry@0.0.1", "city": "SAMPLE-CITY-A", "time_window_days": 30},
        "observations": [
            {
                "observation_id": "obs-custom",
                "driver_id": "sim-x",
                "collected_at": "2026-12-13T08:01:00+08:00",
                "fetch": {
                    "platform": "xiaohongshu",
                    "object_type": "post",
                    "stable_source_id": "CUSTOM-S1",
                    "parent_stable_source_id": None,
                    "canonical_url": "https://example.invalid/xhs/post/CUSTOM-S1",
                    "author_handle": "custom_owner",
                    "author_display": "CUSTOM OWNER",
                    "published_at": "2026-12-11T10:00:00+08:00",
                    "structured_city": "SAMPLE-CITY-A",
                    "text": "We roast coffee beans in-house and want to outsource the packaging.",
                    "extended": {},
                },
            }
        ],
    }
    ingest_batch(store, task, {k: v for k, v in batch.items() if k != "observations"}, drivers_for(batch), build_adapters())
    client = RecordingJudgeClient(
        {
            "xiaohongshu|post|CUSTOM-S1": {
                "transport": {"outcome": "ok", "attempts": 1, "error_code": None},
                "material": {
                    "claims": [
                        {
                            "claim_id": "c1",
                            "kind": "need_evidence",
                            "value": "coffee_roasting",
                            "quote": "roast coffee beans",
                            "evidence_basis": "text",
                        }
                    ],
                    "unknowns": [],
                },
            }
        }
    )
    result = judge_batch(store, spec, client, signals=signals_from_batch(batch))
    assert result["dispositions"] == {"pending_review": 1}
    assert result["model_calls"] == 1
    store.close()


def test_missing_and_invalid_packs_fail_only_for_that_task(tmp_path) -> None:
    context = open_workspace(tmp_path / "errors")
    write_pack(context, DESIGN_PACK)
    registry = registry_for(context)

    with pytest.raises(PackNotFound):
        registry.load("does-not-exist", "1.0")

    bad_dir = context.base_dir / "packs" / "broken" / "1.0.json"
    bad_dir.parent.mkdir(parents=True, exist_ok=True)
    bad_dir.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(InvalidPack):
        registry.load("broken", "1.0")

    # A valid pack still loads after the failures, so the failure was isolated.
    assert registry.load("design", "0.1.0").name == "design"
