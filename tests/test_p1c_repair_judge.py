"""1C rework, part 2: admission-cache identity, judgment write-back, claim gates.

These cases reproduce the three judge-family blockers found against ``5171c99``:

1. a ``post`` and a ``job`` carrying identical text shared one ``signal_digest``,
   so the ``job`` reused the ``post`` verdict and skipped its own screening;
   a cache hit also wrote no ``judgments`` row and dropped ``reject_reason``;
2. ``rejudge_writeback`` overwrote any row and ``rejudge.apply`` paid for a model
   call on rows a human had already decided or delivered;
3. an empty ``claims`` list could still reach ``pending_review`` on body keywords
   alone, and a job or an "in-house team" phrase was treated as buyer demand.
"""

from __future__ import annotations

import sqlite3

import pytest

from c_harness import (
    DESIGN_PACK,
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
from deepsale.errors import JudgmentProtected
from deepsale.judge import decide_disposition, judge_batch, worth_promoting
from deepsale.models import LeadSignal, SourceLocator
from deepsale.rejudge import apply, queue

POST1 = "xiaohongshu|post|SRC-POST-0001"
AD = "xiaohongshu|post|SRC-POST-0003"
TIMEOUT = "xiaohongshu|post|SRC-POST-0004"

POST = "xiaohongshu|post|REPAIR-POST-1"
JOB = "generic_jobs|job|REPAIR-JOB-1"
TWIN_A = "xiaohongshu|post|REPAIR-TWIN-A"
TWIN_B = "xiaohongshu|post|REPAIR-TWIN-B"

SHARED_TEXT = "We are outsourcing packaging design for our new brand and want a design team."
REJECT_TEXT = "We are refurbishing our shop window next spring."


# --- fixtures -------------------------------------------------------------


def _prepare(tmp_path):
    root = tmp_path / "instance"
    context = open_workspace(root)
    write_pack(context, DESIGN_PACK)
    store = open_store(root)
    store.bind_task("task-alpha-design", "alpha")
    pack = registry_for(context).load("design", "0.1.0")
    task = inbox()["task"]
    spec = load_spec(task, pack)
    return root, context, store, spec, task


def _spec_only(tmp_path):
    context = open_workspace(tmp_path / "spec", "client_alpha")
    write_pack(context, DESIGN_PACK)
    pack = registry_for(context).load("design", "0.1.0")
    return load_spec(inbox()["task"], pack)


def _sample_judged(tmp_path):
    root, context, store, spec, task = _prepare(tmp_path)
    data = inbox()
    ingest(store, task, data["batches"][0])
    judge_batch(
        store,
        spec,
        RecordingJudgeClient(replies_by_key()),
        signals=signals_from_batch(data["batches"][0]),
    )
    return root, context, store, spec, task, data


def _observation(
    observation_id: str,
    object_type: str,
    stable_source_id: str,
    text: str,
    *,
    driver_id: str = "sim-xhs",
    platform: str = "xiaohongshu",
    extended: dict | None = None,
    city: str = "SAMPLE-CITY-A",
) -> dict:
    return {
        "observation_id": observation_id,
        "driver_id": driver_id,
        "collected_at": "2026-12-13T08:01:00+08:00",
        "fetch": {
            "platform": platform,
            "object_type": object_type,
            "stable_source_id": stable_source_id,
            "parent_stable_source_id": None,
            "canonical_url": "https://example.invalid/%s/%s/%s" % (platform, object_type, stable_source_id),
            "author_handle": "sample_owner",
            "author_display": "SAMPLE OWNER",
            "published_at": "2026-12-11T10:00:00+08:00",
            "structured_city": city,
            "text": text,
            "extended": extended or {},
        },
    }


def _batch(batch_id: str, observations: list[dict]) -> dict:
    return {
        "batch_id": batch_id,
        "run_at": "2026-12-13T08:00:00+08:00",
        "trigger": "manual_run",
        "task_snapshot": {"pack": "design@0.1.0", "city": "SAMPLE-CITY-A", "time_window_days": 30},
        "observations": observations,
    }


def _reply(*quotes: str, kind: str = "need_evidence", value: str = "packaging_design_outsource") -> dict:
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


def _signal(text: str, *, object_type: str = "post", extended: dict | None = None) -> LeadSignal:
    return LeadSignal(
        locator=SourceLocator("xiaohongshu", object_type, "SRC-X"),
        canonical_url="https://example.invalid/xhs/post/SRC-X",
        text=text,
        author_id="sample_author",
        author_display="SAMPLE AUTHOR",
        published_at="2026-12-10T10:00:00+08:00",
        observed_at="2026-12-13T08:00:00+08:00",
        city="SAMPLE-CITY-A",
        parent_stable_source_id=None,
        extended=extended or {},
        driver_id="sim-x",
        observation_id="obs-x",
    )


def _packet(quote: str, *, kind: str = "need_evidence", status: str = "VERIFIED", value: str = "x") -> dict:
    return {
        "claims": [
            {
                "claim_id": "c1",
                "kind": kind,
                "value": value,
                "quote": quote,
                "evidence_basis": "text",
                "status": status,
            }
        ],
        "unknowns": [],
        "region_basis": "unknown",
    }


def _add_decision(path, lead_id: int, content_id: int, decision: str = "approved") -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at) VALUES (?, ?, ?, ?, ?)",
            (lead_id, content_id, decision, "prepared by test", "2026-12-13T09:30:00+08:00"),
        )
        connection.commit()
    finally:
        connection.close()


# --- blocker 4: the cache is keyed on object identity, and a hit is recorded --


def test_same_text_post_and_job_do_not_share_a_cache_entry(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    batch = _batch(
        "batch-repair-identity",
        [
            _observation("obs-post", "post", "REPAIR-POST-1", SHARED_TEXT),
            _observation(
                "obs-job",
                "job",
                "REPAIR-JOB-1",
                SHARED_TEXT,
                driver_id="sim-jobs",
                platform="generic_jobs",
            ),
        ],
    )
    ingest(store, task, batch)
    client = RecordingJudgeClient(
        {
            POST: _reply("outsourcing packaging design", "our new brand"),
            JOB: _reply("outsourcing packaging design", "our new brand"),
        }
    )
    result = judge_batch(store, spec, client, signals=signals_from_batch(batch))

    assert result["objects"][POST]["disposition"] == "pending_review"
    assert result["objects"][POST]["model_calls"] == 1
    assert result["objects"][POST]["from_cache"] is False

    # The job is a different object with its own verdict: no inherited cache hit.
    assert result["objects"][JOB]["from_cache"] is False
    assert result["objects"][JOB]["model_calls"] == 1
    assert result["objects"][JOB]["disposition"] == "rejected"
    assert result["objects"][JOB]["reject_reason"]["code"] == "fulltime_onsite_position"
    assert result["model_calls"] == 2
    assert sorted(client.calls) == sorted([POST, JOB])
    store.close()


def test_cache_hit_is_written_to_judgments_and_keeps_the_reject_reason(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    batch = _batch(
        "batch-repair-cache",
        [
            _observation("obs-twin-a", "post", "REPAIR-TWIN-A", REJECT_TEXT),
            _observation("obs-twin-b", "post", "REPAIR-TWIN-B", REJECT_TEXT),
        ],
    )
    ingest(store, task, batch)
    client = RecordingJudgeClient({TWIN_A: _reply("our shop window", kind="region", value="SAMPLE-CITY-A")})
    result = judge_batch(store, spec, client, signals=signals_from_batch(batch))

    assert result["objects"][TWIN_A]["model_calls"] == 1
    assert result["objects"][TWIN_B]["from_cache"] is True
    assert result["objects"][TWIN_B]["model_calls"] == 0
    assert result["objects"][TWIN_B]["disposition"] == "rejected"
    assert result["objects"][TWIN_B]["reject_reason"] is not None
    assert result["objects"][TWIN_B]["reject_reason"]["code"] == "no_verified_demand_evidence"

    lead = store.resolve_lead(spec.task_id, TWIN_B)
    judgment = store.judgment_for(lead["lead_id"], lead["content_id"], spec.rules_fingerprint, "sim-1")
    assert judgment is not None, "a cache hit must persist a judgment row"
    assert judgment["disposition"] == "rejected"
    assert judgment["reject_code"] == "no_verified_demand_evidence"
    assert judgment["reject_text"]
    store.close()


def test_cache_hit_does_not_overwrite_a_protected_judgment(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    batch = _batch(
        "batch-repair-protected",
        [
            _observation("obs-twin-a", "post", "REPAIR-TWIN-A", SHARED_TEXT),
            _observation("obs-twin-b", "post", "REPAIR-TWIN-B", SHARED_TEXT),
        ],
    )
    ingest(store, task, batch)
    lead_a = store.resolve_lead(spec.task_id, TWIN_A)
    lead_b = store.resolve_lead(spec.task_id, TWIN_B)
    store.record_delivery(lead_b["lead_id"], lead_b["content_id"], "exec_group_alpha")

    client = RecordingJudgeClient({TWIN_A: _reply("outsourcing packaging design", "our new brand")})
    result = judge_batch(store, spec, client, signals=signals_from_batch(batch))

    assert result["objects"][TWIN_B]["from_cache"] is True
    assert store.judgment_for(lead_b["lead_id"], lead_b["content_id"], spec.rules_fingerprint, "sim-1") is None
    assert store.judgment_for(lead_a["lead_id"], lead_a["content_id"], spec.rules_fingerprint, "sim-1") is not None
    store.close()


def test_the_cache_key_covers_the_effective_task_conditions(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    store.close()

    other_city = load_spec({**task, "city": "SAMPLE-CITY-B"}, spec.pack)
    other_window = load_spec({**task, "time_window_days": 7}, spec.pack)
    other_platforms = load_spec({**task, "platforms": ["xiaohongshu"]}, spec.pack)
    other_exclusions = load_spec({**task, "exclude_signals": ["seller_self_promotion"]}, spec.pack)
    assert spec.city != other_city.city
    assert spec.rules_fingerprint not in {
        other_city.rules_fingerprint,
        other_window.rules_fingerprint,
        other_platforms.rules_fingerprint,
        other_exclusions.rules_fingerprint,
    }
    # An unchanged task keeps one stable fingerprint.
    assert load_spec(dict(task), spec.pack).rules_fingerprint == spec.rules_fingerprint


# --- blocker 5: write-back only lands on a live technical failure ----------


def test_rejudge_writeback_refuses_rows_that_are_not_needs_rejudge(tmp_path) -> None:
    root, context, store, spec, task, data = _sample_judged(tmp_path)
    for object_key in (POST1, AD):
        lead = store.resolve_lead(spec.task_id, object_key)
        judgment = store.judgment_for(lead["lead_id"], lead["content_id"], spec.rules_fingerprint, "sim-1")
        assert judgment is not None
        with pytest.raises(JudgmentProtected) as refusal:
            store.rejudge_writeback(
                judgment_id=judgment["judgment_id"],
                disposition="pending_review",
                timeval_status="valid",
                evidence={"claims": []},
            )
        assert "not_needs_rejudge" in str(refusal.value)
        after = store.judgment_for(lead["lead_id"], lead["content_id"], spec.rules_fingerprint, "sim-1")
        assert after["judgment_id"] == judgment["judgment_id"]
        assert after["disposition"] == judgment["disposition"]
    store.close()


def test_rejudge_writeback_refuses_a_mismatched_rule_or_judge_identity(tmp_path) -> None:
    root, context, store, spec, task, data = _sample_judged(tmp_path)
    item = queue(store)[0]
    for extra in (
        {"expected_rules_fingerprint": "some-other-fingerprint"},
        {"expected_judge_version": "sim-9"},
    ):
        with pytest.raises(JudgmentProtected):
            store.rejudge_writeback(
                judgment_id=item["judgment_id"],
                disposition="pending_review",
                timeval_status="valid",
                evidence={},
                **extra,
            )
    judgment = store.judgment_for(item["lead_id"], item["content_id"], spec.rules_fingerprint, "sim-1")
    assert judgment["disposition"] == "needs_rejudge"
    store.close()


def test_rejudge_apply_makes_no_model_call_for_a_protected_row(tmp_path) -> None:
    root, context, store, spec, task, data = _sample_judged(tmp_path)
    client = RecordingJudgeClient(replies_by_key())

    # A normal pending_review row is not a technical failure.
    lead = store.resolve_lead(spec.task_id, POST1)
    normal = store.judgment_for(lead["lead_id"], lead["content_id"], spec.rules_fingerprint, "sim-1")
    outcome = apply(
        store,
        {
            "judgment_id": normal["judgment_id"],
            "lead_id": lead["lead_id"],
            "content_id": lead["content_id"],
            "error_code": None,
            "attempts": None,
            "failure_reason": None,
            "rules_fingerprint": spec.rules_fingerprint,
            "judge_version": "sim-1",
        },
        spec,
        client,
    )
    assert outcome["status"] == "protected"
    assert outcome["reason"] == "not_needs_rejudge"
    assert client.calls == []

    # A queued failure a human already decided is never re-run.
    item = queue(store)[0]
    _add_decision(store.path, item["lead_id"], item["content_id"])
    outcome = apply(store, item, spec, client)
    assert outcome["status"] == "protected"
    assert outcome["reason"] == "human_decision_or_delivery_exists"
    assert client.calls == []
    judgment = store.judgment_for(item["lead_id"], item["content_id"], spec.rules_fingerprint, "sim-1")
    assert judgment["disposition"] == "needs_rejudge"
    store.close()


def test_rejudge_apply_skips_a_mismatched_rule_or_judge_version(tmp_path) -> None:
    root, context, store, spec, task, data = _sample_judged(tmp_path)
    item = queue(store)[0]
    client = RecordingJudgeClient(replies_by_key())

    assert apply(store, {**item, "rules_fingerprint": "stale-fingerprint"}, spec, client)["status"] == "skipped"
    assert apply(store, {**item, "judge_version": "sim-9"}, spec, client)["status"] == "skipped"
    assert client.calls == []
    judgment = store.judgment_for(item["lead_id"], item["content_id"], spec.rules_fingerprint, "sim-1")
    assert judgment["disposition"] == "needs_rejudge"

    # The matching item still goes through, so the skip was identity-specific.
    good = RecordingJudgeClient({TIMEOUT: _reply("packaging design set", "our bakery")})
    outcome = apply(store, item, spec, good)
    assert outcome["status"] == "rewritten"
    assert good.calls == [TIMEOUT]
    store.close()


# --- blocker 6: the decision needs verified demand evidence ----------------


def test_empty_claims_cannot_reach_pending_review(tmp_path) -> None:
    spec = _spec_only(tmp_path)
    signal = _signal("We are outsourcing packaging design for our brand and want a design team.")
    empty = {"claims": [], "unknowns": [], "region_basis": "unknown"}

    assert decide_disposition(signal, spec, empty, "valid") == (
        "rejected",
        "no_verified_demand_evidence",
        "No verified buyer or demand evidence in the packet.",
    )
    assert decide_disposition(signal, spec, {}, "valid")[0] == "rejected"
    assert decide_disposition(signal, spec, {"claims": None}, "valid")[0] == "rejected"

    # Only an unverified claim is not evidence either.
    unverified = _packet("packaging design", status="INFERRED")
    assert decide_disposition(signal, spec, unverified, "valid")[0] == "rejected"

    # A verified claim about the seller, or about the region alone, is not demand.
    assert decide_disposition(signal, spec, _packet("packaging design", kind="region"), "valid")[0] == "rejected"
    assert (
        decide_disposition(
            signal, spec, _packet("packaging design", kind="buyer_identity", value="design_studio_seller"), "valid"
        )[0]
        == "rejected"
    )

    # A verified substantive claim does reach review on the same text.
    assert decide_disposition(signal, spec, _packet("packaging design"), "valid")[0] == "pending_review"


def test_a_full_time_onsite_job_is_rejected_even_with_direct_demand(tmp_path) -> None:
    spec = _spec_only(tmp_path)
    text = "We need a packaging design team on site."
    packet = _packet("packaging design team")

    job = _signal(text, object_type="job")
    assert decide_disposition(job, spec, packet, "valid")[:2] == ("rejected", "fulltime_onsite_position")

    employed = _signal(text, extended={"employment_type": "full_time_onsite"})
    assert decide_disposition(employed, spec, packet, "valid")[:2] == ("rejected", "fulltime_onsite_position")

    # The same text as an ordinary post is still a buyer lead.
    plain = _signal(text)
    assert decide_disposition(plain, spec, packet, "valid")[0] == "pending_review"


def test_an_in_house_team_is_not_evidence_of_buyer_demand(tmp_path) -> None:
    spec = _spec_only(tmp_path)
    text = "We have an in-house team for our store brand."
    signal = _signal(text)
    packet = _packet("in-house team")

    assert worth_promoting(signal, spec, packet) is False
    assert decide_disposition(signal, spec, packet, "valid")[0] == "rejected"

    # The real buyer phrasing still promotes.
    buyer = _signal("We have no in-house designer for our store brand, any suggestions?")
    assert worth_promoting(buyer, spec, _packet("no in-house designer")) is True


def test_worth_promoting_requires_a_verified_substantive_claim(tmp_path) -> None:
    spec = _spec_only(tmp_path)
    text = "We run our own store brand and are looking for someone to refresh the labels, any suggestions?"
    signal = _signal(text)

    assert worth_promoting(signal, spec, {"claims": []}) is False
    assert worth_promoting(signal, spec, {"claims": None}) is False
    assert worth_promoting(signal, spec, _packet("looking for someone", status="UNKNOWN")) is False
    assert worth_promoting(signal, spec, _packet("looking for someone", status="INFERRED")) is False
    assert worth_promoting(signal, spec, _packet("looking for someone", kind="region")) is False
    assert worth_promoting(signal, spec, _packet("looking for someone")) is True


def test_the_two_batch_sample_still_matches_the_expectations(tmp_path) -> None:
    root, context, store, spec, task = _prepare(tmp_path)
    data = inbox()
    replies = replies_by_key()

    ingest(store, task, data["batches"][0])
    first = judge_batch(store, spec, RecordingJudgeClient(replies), signals=signals_from_batch(data["batches"][0]))
    assert first["dispositions"] == {"pending_review": 3, "rejected": 2, "needs_rejudge": 1}
    assert first["model_calls"] == 4

    ingest(store, task, data["batches"][1])
    second = judge_batch(store, spec, RecordingJudgeClient(replies), signals=signals_from_batch(data["batches"][1]))
    assert second["model_calls"] == 1
    assert second["cache_hits"] == 2
    assert second["prefilter_rejects"] == 1
    assert second["dispositions"] == {"pending_review": 3, "rejected": 1}
    assert second["objects"]["xiaohongshu|post|SRC-POST-0005"]["disposition"] == "pending_review"
    store.close()
