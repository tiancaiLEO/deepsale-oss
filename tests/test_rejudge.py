"""1C rejudge: only technical failures, protected write-back, no quality mixing."""

from __future__ import annotations

import sqlite3

import pytest

from c_harness import (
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
    DESIGN_PACK,
)
from deepsale.errors import JudgmentProtected
from deepsale.judge import judge_batch
from deepsale.rejudge import apply, queue, run_rejudge

TIMEOUT = "xiaohongshu|post|SRC-POST-0004"
POST1 = "xiaohongshu|post|SRC-POST-0001"

GOOD_REPLY = {
    "target_object_key": TIMEOUT,
    "transport": {"outcome": "ok", "attempts": 1, "error_code": None},
    "material": {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "need_evidence",
                "value": "packaging_design_outsource",
                "quote": "packaging design set",
                "evidence_basis": "text",
            },
            {
                "claim_id": "c2",
                "kind": "buyer_identity",
                "value": "self_brand_owner",
                "quote": "our bakery",
                "evidence_basis": "text",
            },
        ],
        "unknowns": ["region"],
    },
}


def _prepare(tmp_path):
    root = tmp_path / "instance"
    context = open_workspace(root)
    write_pack(context, DESIGN_PACK)
    store = open_store(root)
    store.bind_task("task-alpha-design", "alpha")
    pack = registry_for(context).load("design", "0.1.0")
    task = inbox()["task"]
    spec = load_spec(task, pack)
    data = inbox()
    ingest(store, task, data["batches"][0])
    return root, store, spec, task, data


def _batch1_judged(tmp_path):
    root, store, spec, task, data = _prepare(tmp_path)
    judge_batch(store, spec, RecordingJudgeClient(replies_by_key()), signals=signals_from_batch(data["batches"][0]))
    return root, store, spec, task, data


def _add_decision(path, lead_id, content_id, decision="approved") -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at) VALUES (?, ?, ?, ?, ?)",
            (lead_id, content_id, decision, "prepared by test", "2026-12-13T09:30:00+08:00"),
        )
        connection.commit()
    finally:
        connection.close()


def _timeout_lead(store, spec):
    return store.resolve_lead(spec.task_id, TIMEOUT)


def test_queue_selects_only_technical_failures(tmp_path) -> None:
    root, store, spec, task, data = _batch1_judged(tmp_path)
    items = queue(store)
    assert len(items) == 1
    assert items[0]["error_code"] == "JUDGE_TIMEOUT"
    lead = _timeout_lead(store, spec)
    assert items[0]["lead_id"] == lead["lead_id"]
    store.close()


def test_rejudge_rewrites_a_technical_failure_and_clears_the_queue(tmp_path) -> None:
    root, store, spec, task, data = _batch1_judged(tmp_path)
    item = queue(store)[0]
    good_client = RecordingJudgeClient({TIMEOUT: GOOD_REPLY})
    outcome = apply(store, item, spec, good_client)
    assert outcome["status"] == "rewritten"
    assert outcome["disposition"] == "pending_review"
    assert queue(store) == []
    judgment = store.judgment_for(item["lead_id"], item["content_id"], spec.rules_fingerprint, good_client.version)
    assert judgment["disposition"] == "pending_review"
    assert judgment["error_code"] is None
    store.close()


def test_rejudge_success_is_not_a_quality_rejection(tmp_path) -> None:
    root, store, spec, task, data = _batch1_judged(tmp_path)
    before = judge_batch(
        store,
        spec,
        RecordingJudgeClient(replies_by_key()),
        signals=signals_from_batch(data["batches"][0]),
    )
    assert before["quality_rejection_count_delta"] == 2
    assert before["failure_count_delta"] == 1

    run_rejudge(store, spec, RecordingJudgeClient({TIMEOUT: GOOD_REPLY}))
    after = judge_batch(
        store,
        spec,
        RecordingJudgeClient(replies_by_key()),
        signals=signals_from_batch(data["batches"][0]),
    )
    assert after["dispositions"].get("needs_rejudge", 0) == 0
    assert after["dispositions"]["pending_review"] == 4
    assert after["quality_rejection_count_delta"] == 2
    assert after["failure_count_delta"] == 0
    store.close()


def test_human_decision_protects_against_rejudge_overwrite(tmp_path) -> None:
    root, store, spec, task, data = _batch1_judged(tmp_path)
    item = queue(store)[0]
    _add_decision(store.path, item["lead_id"], item["content_id"], "approved")
    # The protected item drops out of the queue.
    assert queue(store) == []
    outcome = apply(store, item, spec, RecordingJudgeClient({TIMEOUT: GOOD_REPLY}))
    assert outcome["status"] == "protected"
    judgment = store.judgment_for(item["lead_id"], item["content_id"], spec.rules_fingerprint, "sim-1")
    assert judgment["disposition"] == "needs_rejudge"
    store.close()


def test_delivery_protects_against_rejudge_overwrite(tmp_path) -> None:
    root, store, spec, task, data = _batch1_judged(tmp_path)
    item = queue(store)[0]
    store.record_delivery(item["lead_id"], item["content_id"], "exec_group_alpha")
    assert queue(store) == []
    with pytest.raises(JudgmentProtected):
        store.rejudge_writeback(
            judgment_id=item["judgment_id"],
            disposition="pending_review",
            timeval_status="valid",
            evidence={"claims": []},
        )
    judgment = store.judgment_for(item["lead_id"], item["content_id"], spec.rules_fingerprint, "sim-1")
    assert judgment["disposition"] == "needs_rejudge"
    store.close()
