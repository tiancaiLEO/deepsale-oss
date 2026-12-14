"""1D test support: the sample pipeline plus review, delivery and export helpers."""

from __future__ import annotations

import json
from pathlib import Path

from c_harness import (
    DESIGN_PACK,
    FROZEN_NOW,
    RecordingJudgeClient,
    inbox,
    ingest,
    load_spec,
    open_store,
    open_workspace,
    registry_for,
    replies_by_key,
    signals_from_batch,
    write_pack,
)
from deepsale.judge import judge_batch

POST1 = "xiaohongshu|post|SRC-POST-0001"
CMT1 = "xiaohongshu|comment|SRC-CMT-0001"
CMT2 = "xiaohongshu|comment|SRC-CMT-0002"
AD = "xiaohongshu|post|SRC-POST-0003"
JOB = "generic_jobs|job|SRC-JOB-0001"
TIMEOUT = "xiaohongshu|post|SRC-POST-0004"
POST5 = "xiaohongshu|post|SRC-POST-0005"
BETA_KEY = "xiaohongshu|post|SAMPLE-BETA-0001"


def alpha(tmp_path, *, second_batch: bool = False):
    """The §5.2 sample: batch one judged, optionally the second batch too."""
    root = tmp_path / "instance"
    context = open_workspace(root)
    write_pack(context, DESIGN_PACK)
    store = open_store(root)
    store.bind_task("task-alpha-design", "alpha")
    pack = registry_for(context).load("design", "0.1.0")
    task = inbox()["task"]
    spec = load_spec(task, pack)
    data = inbox()
    replies = replies_by_key()
    ingest(store, task, data["batches"][0])
    judge_batch(store, spec, RecordingJudgeClient(replies), signals=signals_from_batch(data["batches"][0]))
    if second_batch:
        ingest(store, task, data["batches"][1])
        judge_batch(store, spec, RecordingJudgeClient(replies), signals=signals_from_batch(data["batches"][1]))
    return root, context, store, spec, task, data


def lead(store, task_id: str, object_key: str) -> dict:
    resolved = store.resolve_lead(task_id, object_key)
    assert resolved is not None, object_key
    document = store.lead_context(resolved["lead_id"])
    assert document is not None
    return document


def observation(
    observation_id: str,
    stable_source_id: str,
    text: str,
    *,
    object_type: str = "post",
    platform: str = "xiaohongshu",
    driver_id: str = "sim-xhs-a",
    extended: dict | None = None,
    city: str = "SAMPLE-CITY-A",
    parent_stable_source_id: str | None = None,
    published_at: str = "2026-12-10T10:00:00+08:00",
) -> dict:
    return {
        "observation_id": observation_id,
        "driver_id": driver_id,
        "collected_at": "2026-12-13T08:05:00+08:00",
        "fetch": {
            "platform": platform,
            "object_type": object_type,
            "stable_source_id": stable_source_id,
            "parent_stable_source_id": parent_stable_source_id,
            "canonical_url": "https://example.invalid/%s/%s/%s"
            % (platform, object_type, stable_source_id),
            "author_handle": "sample_author",
            "author_display": "SAMPLE AUTHOR",
            "published_at": published_at,
            "structured_city": city,
            "structured_city_visible_in_text": city in text if city else False,
            "text": text,
            "extended": extended or {},
        },
    }


def batch(batch_id: str, observations: list[dict], *, run_at: str = "2026-12-13T08:05:00+08:00") -> dict:
    return {
        "batch_id": batch_id,
        "run_at": run_at,
        "trigger": "manual_run",
        "task_snapshot": {"pack": "design@0.1.0", "city": "SAMPLE-CITY-A", "time_window_days": 30},
        "observations": observations,
    }


def judge_reply(*quotes: str, kind: str = "need_evidence", value: str = "packaging_design_outsource") -> dict:
    return {
        "transport": {"outcome": "ok", "attempts": 1, "error_code": None},
        "material": {
            "claims": [
                {
                    "claim_id": "c-%d" % index,
                    "kind": kind,
                    "value": value,
                    "quote": quote,
                    "evidence_basis": "text",
                }
                for index, quote in enumerate(quotes, start=1)
            ],
            "unknowns": [],
        },
    }


def custom_task(*, task_id="task-custom", workspace_id="alpha", client_id="client_alpha") -> dict:
    document = json.loads(json.dumps(inbox()["task"]))
    document["task_id"] = task_id
    document["workspace_id"] = workspace_id
    document["client_id"] = client_id
    return document


def custom(
    tmp_path,
    observations: list[dict],
    *,
    replies: dict,
    task=None,
    client: str = "client_alpha",
    directory: str = "custom",
):
    """A one-batch workspace for extended fields, XSS text and changed revisions."""
    root = tmp_path / directory
    context = open_workspace(root, client)
    write_pack(context, DESIGN_PACK)
    store = open_store(root, client)
    document = task or inbox()["task"]
    store.bind_task(document["task_id"], document["workspace_id"])
    pack = registry_for(context).load("design", "0.1.0")
    spec = load_spec(document, pack)
    ingest(store, document, batch("batch-%s-0001" % directory, observations))
    judge_batch(
        store,
        spec,
        RecordingJudgeClient(replies),
        signals=signals_from_batch(batch("batch-%s-0001" % directory, observations)),
    )
    return root, context, store, spec, document


def beta(tmp_path, root: Path, *, text: str | None = None):
    """A second client holding a lead number that may collide with alpha's."""
    context = open_workspace(root, "client_beta")
    write_pack(context, DESIGN_PACK)
    store = open_store(root, "client_beta")
    task = custom_task(
        task_id="task-beta-design", workspace_id="beta", client_id="client_beta"
    )
    store.bind_task(task["task_id"], task["workspace_id"])
    pack = registry_for(context).load("design", "0.1.0")
    spec = load_spec(task, pack)
    content = text or (
        "Our new store brand needs packaging design and we have no in-house designer."
    )
    document = batch(
        "batch-beta-0001",
        [observation("obs-beta-1", "SAMPLE-BETA-0001", content, driver_id="sim-xhs-a")],
    )
    ingest(store, task, document)
    judge_batch(
        store,
        spec,
        RecordingJudgeClient(
            {BETA_KEY: judge_reply("need packaging design", "no in-house designer")}
        ),
        signals=signals_from_batch(document),
    )
    return context, store, spec, task


def add_changed_revision(store, spec, task, *, text: str | None = None) -> dict:
    changed = text or (
        "Our cold-brew tea brand has a new direction and packaging design is still "
        "open; we need a design team for a different bottle line."
    )
    document = batch(
        "batch-alpha-0009",
        [observation("obs-post-changed", "SRC-POST-0001", changed, driver_id="sim-xhs-b")],
        run_at="2026-12-13T08:06:00+08:00",
    )
    ingest(store, task, document)
    judge_batch(
        store,
        spec,
        RecordingJudgeClient(
            {
                POST1: judge_reply(
                    "packaging design is still open",
                    "need a design team",
                )
            }
        ),
        signals=signals_from_batch(document),
    )
    return document


__all__ = [
    "AD",
    "BETA_KEY",
    "CMT1",
    "CMT2",
    "FROZEN_NOW",
    "JOB",
    "POST1",
    "POST5",
    "TIMEOUT",
    "add_changed_revision",
    "alpha",
    "batch",
    "beta",
    "custom",
    "custom_task",
    "judge_reply",
    "lead",
    "observation",
]
