"""1C judge contract: the full two-batch sample, evidence, cache and hardening."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime

import pytest

import b2_harness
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
from deepsale.admission import cache_lookup
from deepsale.errors import UnsupportedPlatform, UntrustedField
from deepsale.evidence import MaterialInvalid, build_evidence_packet, region_basis
from deepsale.judge import decide_disposition, judge_batch, worth_promoting
from deepsale.models import LeadSignal, SourceLocator
from deepsale.timeval import TimeValue, compute

POST1 = "xiaohongshu|post|SRC-POST-0001"
CMT1 = "xiaohongshu|comment|SRC-CMT-0001"
CMT2 = "xiaohongshu|comment|SRC-CMT-0002"
AD = "xiaohongshu|post|SRC-POST-0003"
JOB = "generic_jobs|job|SRC-JOB-0001"
TIMEOUT = "xiaohongshu|post|SRC-POST-0004"
POST5 = "xiaohongshu|post|SRC-POST-0005"


def _prepare(tmp_path):
    root = tmp_path / "instance"
    context = open_workspace(root)
    write_pack(context, DESIGN_PACK)
    store = open_store(root)
    store.bind_task("task-alpha-design", "alpha")
    registry = registry_for(context)
    pack = registry.load("design", "0.1.0")
    task = inbox()["task"]
    spec = load_spec(task, pack)
    return root, context, store, spec, task


def _signal(text, *, object_type="post", extended=None, city="SAMPLE-CITY-A"):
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
        extended=extended or {},
        driver_id="sim-x",
        observation_id="obs-x",
    )


def test_full_two_batch_sample_flow(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    data = inbox()
    first_batch = data["batches"][0]
    second_batch = data["batches"][1]
    replies = replies_by_key()

    ingest(store, task, first_batch)
    first_client = RecordingJudgeClient(replies)
    first = judge_batch(store, spec, first_client, signals=signals_from_batch(first_batch))

    assert first["dispositions"] == {"pending_review": 3, "rejected": 2, "needs_rejudge": 1}
    assert first["model_calls"] == 4
    assert first["failure_count_delta"] == 1
    assert first["quality_rejection_count_delta"] == 2
    for key in (POST1, CMT1, CMT2):
        assert first["objects"][key]["disposition"] == "pending_review"
    assert first["objects"][AD]["reject_reason"]["code"] == "advertising"
    assert first["objects"][JOB]["reject_reason"]["code"] == "fulltime_onsite_position"
    timeout = first["objects"][TIMEOUT]
    assert timeout["disposition"] == "needs_rejudge"
    assert timeout["error_code"] == "JUDGE_TIMEOUT"
    assert timeout["retryable"] is True
    assert timeout["attempts"] == 3

    ingest(store, task, second_batch)
    second_client = RecordingJudgeClient(replies)
    second = judge_batch(store, spec, second_client, signals=signals_from_batch(second_batch))
    assert second["model_calls"] == 1
    assert second["cache_hits"] == 2
    assert second["prefilter_rejects"] == 1
    assert second["objects"][POST5]["disposition"] == "pending_review"
    assert second["objects"][POST5]["model_calls"] == 1
    assert second["objects"][AD]["disposition"] == "rejected"
    assert second["objects"][POST1]["from_cache"] is True
    assert second["objects"][CMT2]["from_cache"] is True
    store.close()


def test_restart_preserves_the_cache_with_zero_model_calls(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    data = inbox()
    replies = replies_by_key()
    ingest(store, task, data["batches"][0])
    judge_batch(store, spec, RecordingJudgeClient(replies), signals=signals_from_batch(data["batches"][0]))
    ingest(store, task, data["batches"][1])
    judge_batch(store, spec, RecordingJudgeClient(replies), signals=signals_from_batch(data["batches"][1]))
    store.close()

    reopened = open_store(root)
    try:
        fresh = RecordingJudgeClient(replies)
        again = judge_batch(reopened, spec, fresh, signals=signals_from_batch(data["batches"][1]))
        assert fresh.calls == []
        assert again["model_calls"] == 0
        assert again["cache_hits"] == 3
        assert again["prefilter_rejects"] == 1
    finally:
        reopened.close()


def test_changed_pack_version_invalidates_the_cache(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    data = inbox()
    replies = replies_by_key()
    ingest(store, task, data["batches"][0])
    judge_batch(store, spec, RecordingJudgeClient(replies), signals=signals_from_batch(data["batches"][0]))

    changed = dict(DESIGN_PACK)
    changed["version"] = "0.2.0"
    changed["direct_demand"] = ["packaging design", "design team", "logo refresh"]
    write_pack(context, changed)
    pack2 = registry_for(context).load("design", "0.2.0")
    spec2 = load_spec(task, pack2)
    assert spec2.rules_fingerprint != spec.rules_fingerprint

    fresh = RecordingJudgeClient(replies)
    again = judge_batch(store, spec2, fresh, signals=signals_from_batch(data["batches"][0]))
    assert again["model_calls"] == 4
    assert POST1 in fresh.calls
    store.close()


def test_deleting_the_source_fragment_fails_verification() -> None:
    text = "Our new cold-brew tea brand launches next month and the packaging design is still up in the air."
    material = {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "need_evidence",
                "value": "packaging_design_outsource",
                "quote": "packaging design is still up in the air",
                "evidence_basis": "text",
            }
        ],
        "unknowns": [],
    }
    tampered = text.replace("packaging design is still up in the air", "the design brief is settled")
    with pytest.raises(MaterialInvalid):
        build_evidence_packet(_signal(tampered), material)
    packet = build_evidence_packet(_signal(text), material)
    assert packet["claims"][0]["status"] == "VERIFIED"


def test_structured_city_is_not_text_evidence() -> None:
    text = "We are also looking for packaging design, for pet snacks."
    signal = _signal(text, city="SAMPLE-CITY-A")
    material = {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "need_evidence",
                "value": "supplier_search",
                "quote": "looking for packaging design",
                "evidence_basis": "text",
            }
        ],
        "unknowns": ["region"],
    }
    packet = build_evidence_packet(signal, material)
    assert packet["region_basis"] == "structured_only"
    assert region_basis(signal, material) == "structured_only"

    # A claim that cites the structured city as if it were text must fail: the
    # city is not in the source text.
    bogus = {
        "claims": [
            {
                "claim_id": "c2",
                "kind": "region",
                "value": "SAMPLE-CITY-A",
                "quote": "SAMPLE-CITY-A",
                "evidence_basis": "text",
            }
        ],
        "unknowns": [],
    }
    with pytest.raises(MaterialInvalid):
        build_evidence_packet(signal, bogus)


def test_forbidden_state_key_is_hard_rejected() -> None:
    signal = _signal("We want a packaging design team.")
    for key in ("status", "verdict", "disposition", "decision", "approved", "rejected",
                "pending_review", "needs_rejudge", "final_state", "ingest_status"):
        material = {"claims": [], "unknowns": [], key: "should-never-arrive"}
        with pytest.raises(MaterialInvalid):
            build_evidence_packet(signal, material)
    nested = {"claims": [{"claim_id": "c", "kind": "x", "value": "y", "quote": "z", "evidence_basis": "text", "status": "rejected"}]}
    with pytest.raises(MaterialInvalid):
        build_evidence_packet(signal, nested)


def test_worth_promoting_positive_and_negative(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    store.close()

    def packet_with(text: str, quote: str) -> dict:
        # A real packet is always annotated by ``build_evidence_packet``; a claim
        # that is not VERIFIED is not evidence of buyer demand.
        return {
            "claims": [
                {
                    "claim_id": "c",
                    "kind": "intent",
                    "value": "x",
                    "quote": quote,
                    "evidence_basis": "text",
                    "status": "VERIFIED",
                }
            ]
        }

    positive = _signal("We run our own store brand and are looking for someone to refresh the labels, any suggestions?")
    assert worth_promoting(positive, spec, packet_with(positive.text, "looking for someone")) is True
    assert decide_disposition(positive, spec, packet_with(positive.text, "looking for someone"), "valid")[0] == "pending_review"

    excluded = _signal("We run our own store brand but are taking new orders right now.")
    assert worth_promoting(excluded, spec, packet_with(excluded.text, "taking new orders")) is False

    job = _signal("We need a designer.", object_type="job")
    assert worth_promoting(job, spec, packet_with(job.text, "need a designer")) is False

    employed = _signal("We need a designer for our brand.", extended={"employment_type": "full_time_onsite"})
    assert worth_promoting(employed, spec, packet_with(employed.text, "need a designer")) is False

    no_help = _signal("We own a store brand.")
    assert worth_promoting(no_help, spec, packet_with(no_help.text, "store brand")) is False

    broken_quote = _signal("We own a store brand and are looking for help.")
    assert worth_promoting(broken_quote, spec, packet_with(broken_quote.text, "not in the text")) is False


def test_timeval_computes_valid_urgent_expired_and_unknown() -> None:
    now = datetime.fromisoformat("2026-12-13T09:00:00+08:00")
    recent = "2026-12-10T10:00:00+08:00"
    assert compute(recent, now=now, timezone="+08:00", time_window_days=30, urgency_hours=96).status == "valid"
    urgent = "2026-12-05T10:00:00+08:00"
    assert compute(urgent, now=now, timezone="+08:00", time_window_days=30, urgency_hours=96).status == "urgent"
    stale = "2026-10-01T10:00:00+08:00"
    assert compute(stale, now=now, timezone="+08:00", time_window_days=30, urgency_hours=96).status == "expired"
    assert compute(None, now=now, timezone="+08:00", time_window_days=30, urgency_hours=96).status == "unknown"
    assert compute("not a date", now=now, timezone="+08:00", time_window_days=30, urgency_hours=96).status == "unknown"
    assert compute("2 days ago", now=now, timezone="+08:00", time_window_days=30, urgency_hours=96).status == "valid"
    value = compute("3 hours ago", now=now, timezone="+08:00", time_window_days=30, urgency_hours=2)
    assert value.status == "urgent"
    assert isinstance(value, TimeValue)


# --- 1B hardening carried into 1C -----------------------------------------


def test_lead_signal_rejects_bad_identity_and_extended() -> None:
    signal = _signal("text")
    with pytest.raises(ValueError):
        replace(signal, observation_id="")
    with pytest.raises(ValueError):
        replace(signal, driver_id="a|b")
    with pytest.raises(ValueError):
        replace(signal, observation_id=None)
    with pytest.raises(TypeError):
        replace(signal, extended="not-a-dict")


def test_same_batch_double_observation_counts_only_as_new(tmp_path) -> None:
    store = b2_harness.open_store(tmp_path / "double")
    store.bind_task("task-alpha-design", "alpha")
    records = [
        b2_harness.record("o1", "S1", "shared text"),
        b2_harness.record("o2", "S1", "shared text"),
    ]
    result = b2_harness.ingest(store, b2_harness.batch_of("batch-1"), records)
    assert result["new_codes"] == ["DS-000001"]
    assert result["reused_codes"] == []
    store.close()


def test_fast_path_reopen_reapplies_wal(tmp_path) -> None:
    root = tmp_path / "wal-fast"
    store = open_store(root)
    store.bind_task("task-x", "alpha")
    store.close()
    connection = sqlite3.connect(str(store.path))
    try:
        connection.execute("PRAGMA journal_mode = DELETE")
        connection.commit()
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "delete"
    finally:
        connection.close()
    reopened = open_store(root)
    probe = sqlite3.connect(str(reopened.path))
    try:
        mode = probe.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        probe.close()
    reopened.close()
    assert mode.lower() == "wal"


def test_cache_lookup_reevaluates_the_time_window(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    stale_spec = load_spec(task, spec.pack, clock=datetime.fromisoformat("2027-01-13T09:00:00+08:00"))
    store.cache_put(
        store.context.workspace,
        "deadbeef",
        spec.rules_fingerprint,
        "sim-1",
        "pending_review",
        "valid",
        {"claims": []},
    )
    hit = cache_lookup(
        store,
        workspace=store.context.workspace,
        digest="deadbeef",
        rules_fingerprint=spec.rules_fingerprint,
        judge_version="sim-1",
        spec=stale_spec,
        published_at="2026-12-10T10:00:00+08:00",
    )
    assert hit is None
    store.close()


def test_verify_authority_checks_the_declared_task_platforms(tmp_path) -> None:
    """The direct batch authority check must read ``task.platforms`` itself."""
    root, context, store, spec, task = _prepare(tmp_path)
    data = inbox()
    batch = data["batches"][0]
    signals = signals_from_batch(batch)
    assert {signal.locator.platform for signal in signals} == {"xiaohongshu", "generic_jobs"}

    # Both declared platforms pass, and the transaction identity comes back.
    declared = {**task, "platforms": ["xiaohongshu", "generic_jobs"]}
    assert store._verify_authority(store._connection, declared, batch, signals) == (
        "task-alpha-design",
        "batch-alpha-0001",
    )

    # Narrowing the task to one platform must refuse the other, here and not
    # only at the ingest entry point.
    narrowed = {**task, "platforms": ["xiaohongshu"]}
    with pytest.raises(UnsupportedPlatform):
        store._verify_authority(store._connection, narrowed, batch, signals)

    # An absent list means "no platform restriction"; a malformed one does not.
    unrestricted = {key: value for key, value in task.items() if key != "platforms"}
    assert store._verify_authority(store._connection, unrestricted, batch, signals)[0] == "task-alpha-design"
    for broken in ("xiaohongshu", ["xiaohongshu", 7], {"xiaohongshu": True}):
        with pytest.raises(UntrustedField):
            store._verify_authority(store._connection, {**task, "platforms": broken}, batch, signals)
    store.close()
