"""Completeness and consistency checks for the §5.2 synthetic sample.

These tests never run a pipeline and never derive an outcome from the inputs.
They check that the inputs, the simulated judge material and the independently
authored expectations describe one coherent situation, that reuse is computed
from the recorded observations and material rather than asserted twice, and that
the expectations would fail if a documented rule were quietly broken.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INBOX_PATH = REPO_ROOT / "tests" / "fixtures" / "inbox.json"
REPLIES_PATH = REPO_ROOT / "tests" / "fixtures" / "model_replies.json"
EXPECTED_PATH = REPO_ROOT / "tests" / "expected" / "expectations.json"

APPROVED_POST = "xiaohongshu|post|SRC-POST-0001"
REJECTED_COMMENT = "xiaohongshu|comment|SRC-CMT-0001"
UNTOUCHED_COMMENT = "xiaohongshu|comment|SRC-CMT-0002"
AD = "xiaohongshu|post|SRC-POST-0003"
JOB = "generic_jobs|job|SRC-JOB-0001"
TIMEOUT = "xiaohongshu|post|SRC-POST-0004"
NEW_POST = "xiaohongshu|post|SRC-POST-0005"
PARENT_POST = "SRC-POST-0002"


def _load(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _inbox() -> dict:
    return _load(INBOX_PATH)


def _replies_doc() -> dict:
    return _load(REPLIES_PATH)


def _expected() -> dict:
    return _load(EXPECTED_PATH)


def _object_key(observation: dict) -> str:
    fetch = observation["fetch"]
    return "|".join(
        (fetch["platform"], fetch["object_type"], fetch["stable_source_id"])
    )


def _batch(index: int) -> dict:
    return _inbox()["batches"][index]


def _observations() -> list[tuple[str, dict]]:
    rows: list[tuple[str, dict]] = []
    for batch in _inbox()["batches"]:
        for observation in batch["observations"]:
            rows.append((batch["batch_id"], observation))
    return rows


def _observation_by_id() -> dict[str, dict]:
    return {observation["observation_id"]: observation for _, observation in _observations()}


def _text_by_key() -> dict[str, str]:
    return {_object_key(observation): observation["fetch"]["text"] for _, observation in _observations()}


def _expectation_by_key() -> dict[str, dict]:
    return {item["object_key"]: item for item in _expected()["object_expectations"]}


def _reply_by_key() -> dict[str, dict]:
    return {reply["target_object_key"]: reply for reply in _replies_doc()["replies"]}


def _material_claims(key: str) -> list[dict]:
    reply = _reply_by_key().get(key)
    if reply is None or reply["material"] is None:
        return []
    return list(reply["material"]["claims"])


def _keys_of_batch(index: int) -> set[str]:
    return {_object_key(observation) for observation in _batch(index)["observations"]}


# --------------------------------------------------------------------------
# Inputs are inputs, not answers
# --------------------------------------------------------------------------


def test_inputs_are_synthetic_and_hold_no_expected_outcome() -> None:
    inbox = _inbox()
    assert inbox["synthetic"] is True
    assert inbox["contains_real_data"] is False
    assert inbox["network_used"] is False
    blob = json.dumps(inbox, ensure_ascii=False)
    for token in ("disposition", "pending_review", "needs_rejudge", "reject_reason"):
        assert token not in blob, token


def _json_keys(node: object):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _json_keys(value)
    elif isinstance(node, list):
        for value in node:
            yield from _json_keys(value)


def test_model_replies_hold_material_and_no_cache_accounting() -> None:
    document = _replies_doc()
    contract = document["contract"]
    assert contract["material_only"] is True
    assert contract["claims_must_cite_text"] is True
    # A reply records that one call produced material. Cache counts and reuse
    # expectations belong to the expectations file, not to an input file. Prose
    # may mention caching; no key may carry a cache or reuse measurement.
    assert "reuse" not in document
    for key in _json_keys(document):
        lowered = key.lower()
        assert "cache" not in lowered, key
        assert lowered not in {"reuse", "reused", "judge_calls_made"}, key
    for reply in document["replies"]:
        forbidden = set(contract["forbidden_material_keys"])
        material = reply["material"]
        if material is None:
            assert reply["transport"]["outcome"] == "timeout"
            continue
        assert reply["transport"]["outcome"] == "ok"
        assert not (set(material) & forbidden), reply["reply_id"]
        for claim in material["claims"]:
            assert not (set(claim) & forbidden), claim["claim_id"]
            assert claim["evidence_basis"] == "text"


def test_material_presence_matches_the_declared_requirement() -> None:
    replies = _reply_by_key()
    for key, item in _expectation_by_key().items():
        if item["disposition"] == "needs_rejudge":
            assert replies[key]["transport"]["outcome"] == "timeout"
            assert replies[key]["material"] is None
            continue
        if item["material_required"]:
            assert replies[key]["material"] is not None, key
        else:
            # A rejected object may be decided before any judge call runs.
            assert key not in replies or replies[key].get("optional") is True, key


def test_rejected_object_never_requires_a_judge_call() -> None:
    document = _replies_doc()
    not_applicable = {item["object_key"] for item in document["not_applicable"]}
    assert not_applicable == {AD}
    for key, item in _expectation_by_key().items():
        if item["disposition"] != "rejected":
            continue
        assert item["material_required"] is False, key
        assert item["reject_reason"]["stage"] == "prefilter_or_judge", key


# --------------------------------------------------------------------------
# Observation -> object identity
# --------------------------------------------------------------------------


def test_seven_batch_one_observations_collapse_to_six_objects() -> None:
    batch = _batch(0)
    assert batch["batch_id"] == "batch-alpha-0001"
    assert len(batch["observations"]) == 7
    assert len(_keys_of_batch(0)) == 6
    drivers = sorted(
        observation["driver_id"]
        for observation in batch["observations"]
        if _object_key(observation) == APPROVED_POST
    )
    assert drivers == ["sim-xhs-a", "sim-xhs-b"]


def test_comments_share_a_parent_which_is_context_only() -> None:
    inbox = _inbox()
    observations = _observation_by_id()
    comments = [item for item in _expected()["object_expectations"] if item["object_type"] == "comment"]
    assert len(comments) == 2
    parents = {
        observations[obs_id]["fetch"]["parent_stable_source_id"]
        for item in comments
        for obs_id in item["observations"]
    }
    assert parents == {PARENT_POST}
    assert f"xiaohongshu|post|{PARENT_POST}" not in _expectation_by_key()
    context = inbox["context_sources"][0]
    assert context["stable_source_id"] == PARENT_POST
    assert context["role"] == "parent_context_only"


def test_comment_identity_comes_from_its_own_stable_id() -> None:
    comments = [item for item in _expected()["object_expectations"] if item["object_type"] == "comment"]
    assert len({item["object_key"].split("|")[2] for item in comments}) == len(comments)
    texts = {_text_by_key()[item["object_key"]] for item in comments}
    assert len(texts) == len(comments)


def test_expectations_cover_every_observation_exactly_once() -> None:
    observed_ids = [observation["observation_id"] for _, observation in _observations()]
    left = _observation_by_id()
    covered: list[str] = []
    for item in _expected()["object_expectations"]:
        assert item["observations"], item["object_key"]
        for obs_id in item["observations"]:
            covered.append(obs_id)
            assert _object_key(left[obs_id]) == item["object_key"], obs_id
    assert Counter(covered) == Counter(observed_ids)


# --------------------------------------------------------------------------
# Dispositions and their recorded semantics
# --------------------------------------------------------------------------


def test_batch_one_has_the_required_three_two_one_split() -> None:
    counts = Counter(_expectation_by_key()[key]["disposition"] for key in _keys_of_batch(0))
    assert counts == {"pending_review": 3, "rejected": 2, "needs_rejudge": 1}


def test_timeout_is_not_a_quality_rejection_and_stays_counted() -> None:
    items = _expected()["object_expectations"]
    rejected = [item for item in items if item["disposition"] == "rejected"]
    assert {item["reject_reason"]["code"] for item in rejected} == {
        "advertising",
        "fulltime_onsite_position",
    }
    assert all(item["reject_reason"]["text"] for item in rejected)

    pending = [item for item in items if item["disposition"] == "needs_rejudge"]
    assert len(pending) == 1
    failure = pending[0]["technical_failure"]
    assert "reject_reason" not in pending[0]
    assert failure["quality_rejection_count_delta"] == 0
    assert failure["failure_count_delta"] == 1
    assert failure["needs_rejudge_total_delta"] == 1
    assert "buyer_quality_rejection_rate" in failure["excluded_from"]
    assert "failure_count" in failure["still_queryable_as"]
    assert failure["rejudge_writes_back_to_same_object"] is True
    assert failure["rejudge_touches_only_technical_failures"] is True


def test_every_quote_traces_to_its_source_text() -> None:
    texts = _text_by_key()
    for item in _expected()["object_expectations"]:
        key = item["object_key"]
        for quote in item["evidence_quotes"]:
            assert quote in texts[key], (key, quote)
        for claim in _material_claims(key):
            assert claim["quote"] in texts[key], (key, claim["claim_id"])


def test_region_claims_respect_text_versus_structured_provenance() -> None:
    expectations = _expectation_by_key()
    replies = _reply_by_key()
    for _, observation in _observations():
        key = _object_key(observation)
        fetch = observation["fetch"]
        claims = [claim for claim in _material_claims(key) if claim["kind"] == "region"]
        mode = expectations[key]["region_evidence"]
        if mode == "text_and_structured":
            assert fetch["structured_city_visible_in_text"] is True, key
            assert fetch["structured_city"] in fetch["text"], key
            if key in replies or expectations[key]["material_required"]:
                assert claims, key
            for claim in claims:
                assert claim["value"] == fetch["structured_city"], key
                assert fetch["structured_city"] in claim["quote"], key
        elif mode == "structured_only":
            assert fetch["structured_city_visible_in_text"] is False, key
            assert not claims, key
            if key in replies and replies[key]["material"] is not None:
                assert "region" in replies[key]["material"]["unknowns"], key
        else:
            assert mode == "unknown", key
            assert replies[key]["material"] is None, key


def test_pack_lexicon_separates_demand_from_exclusion() -> None:
    lexicon = _inbox()["task"]["lexicon"]
    texts = _text_by_key()
    for item in _expected()["object_expectations"]:
        lowered = texts[item["object_key"]].lower()
        match = item["lexicon_match"]
        assert [token for token in lexicon["direct_demand"] if token in lowered] == match["direct"]
        assert [token for token in lexicon["indirect_intent"] if token in lowered] == match["indirect"]
        assert [token for token in lexicon["exclude"] if token in lowered] == match["exclude"]
        if item["disposition"] == "pending_review":
            assert match["direct"] and not match["exclude"], item["object_key"]
        if item["disposition"] == "rejected":
            assert match["exclude"], item["object_key"]


def test_job_keeps_its_extended_evidence_fields() -> None:
    item = _expectation_by_key()[JOB]
    observation = _observation_by_id()[item["observations"][0]]
    extended = observation["fetch"]["extended"]
    assert item["preserved_extended"] == {"city": "SAMPLE-CITY-A", "salary": "20-30K"}
    for field, value in item["preserved_extended"].items():
        assert extended[field] == value
    assert extended["employment_type"] == "full_time_onsite"


# --------------------------------------------------------------------------
# Clock and ordering
# --------------------------------------------------------------------------


def test_clock_window_and_collection_order_hold() -> None:
    inbox = _inbox()
    frozen_now = datetime.fromisoformat(inbox["clock"]["frozen_now"])
    assert _expected()["clock_id"] == _replies_doc()["clock_id"] == inbox["clock"]["clock_id"]
    window_days = inbox["task"]["time_window_days"]
    batch_ids = [batch["batch_id"] for batch in inbox["batches"]]
    assert len(batch_ids) == len(set(batch_ids)) == 2

    for batch in inbox["batches"]:
        assert datetime.fromisoformat(batch["run_at"]) <= frozen_now
        for observation in batch["observations"]:
            collected = datetime.fromisoformat(observation["collected_at"])
            published = datetime.fromisoformat(observation["fetch"]["published_at"])
            assert published <= collected <= frozen_now, observation["observation_id"]
            assert (frozen_now - published).days <= window_days


def test_collection_reply_and_rerun_happen_in_order() -> None:
    inbox = _inbox()
    replies = _replies_doc()["replies"]
    first, second = inbox["batches"]

    def times(rows: list[dict], field: str) -> list[datetime]:
        return [datetime.fromisoformat(row[field]) for row in rows]

    first_collected = times(first["observations"], "collected_at")
    second_collected = times(second["observations"], "collected_at")
    first_replies = [
        datetime.fromisoformat(row["captured_at"])
        for row in replies
        if row["batch_id"] == first["batch_id"]
    ]
    second_replies = [
        datetime.fromisoformat(row["captured_at"])
        for row in replies
        if row["batch_id"] == second["batch_id"]
    ]
    assert first_replies and second_replies
    run_first = datetime.fromisoformat(first["run_at"])
    run_second = datetime.fromisoformat(second["run_at"])
    assert run_first <= min(first_collected)
    assert max(first_collected) < min(first_replies)
    # The whole first batch, replies included, must finish before the rerun starts.
    assert max(first_replies) < run_second
    assert run_second <= min(second_collected)
    assert max(second_collected) < max(second_replies)
    assert max(second_replies) <= datetime.fromisoformat(inbox["clock"]["frozen_now"])


def test_object_keys_and_lead_refs_are_unique() -> None:
    expected = _expected()
    keys = [item["object_key"] for item in expected["object_expectations"]]
    assert len(keys) == len(set(keys)) == expected["tally"]["source_objects_total"]
    refs = expected["lead_identity"]["refs"]
    assert len(set(refs.values())) == len(refs)
    for key, ref in refs.items():
        assert _expectation_by_key()[key]["lead_ref"] == ref


# --------------------------------------------------------------------------
# Review, export and table scenarios
# --------------------------------------------------------------------------


def test_review_records_only_real_decisions_and_leaves_one_untouched() -> None:
    review = _expected()["review_scenario"]
    decided = {item["object_key"]: item["decision"] for item in review["human_decisions"]}
    assert decided == {APPROVED_POST: "pass", REJECTED_COMMENT: "reject"}
    for decision in review["human_decisions"]:
        assert decision["actor"] == "human"
        assert decision["decision"] in {"pass", "reject"}
        assert decision["scope"] == "review_only"
        assert decision["batch_id"] == _batch(0)["batch_id"]
        assert decision["content_revision"] == "rev-1"

    assert review["untouched_objects"] == [UNTOUCHED_COMMENT]
    assert UNTOUCHED_COMMENT not in decided
    expected = review["expected"]
    assert expected["untouched_object_has_any_decision"] is False
    assert expected["still_pending_without_decision"] == [UNTOUCHED_COMMENT]
    assert expected["decisions_recorded"] == len(review["human_decisions"]) == 2


def test_review_keeps_the_state_tally_consistent() -> None:
    expected = _expected()
    batch_one = expected["tally"]["batch_1"]
    review = expected["review_scenario"]["expected"]
    assert review["pending_review"] == batch_one["pending_review"] - 1 - 1
    assert review["passed_not_pushed"] == 1
    assert review["rejected_total"] == batch_one["rejected"] + 1
    assert review["needs_rejudge"] == batch_one["needs_rejudge"]
    assert (
        review["pending_review"]
        + review["passed_not_pushed"]
        + review["rejected_total"]
        + review["needs_rejudge"]
    ) == expected["tally"]["batch_1_objects"]
    assert review["outbound_tasks"] == 0
    assert review["execution_cards"] == 0
    assert review["review_only_created_delivery_authorization"] is False


def test_export_contains_only_the_approved_item() -> None:
    export = _expected()["export_scenario"]["expected"]
    assert export["html_documents"] == [APPROVED_POST]
    assert export["csv_rows"] == [APPROVED_POST]
    assert APPROVED_POST not in export["excluded_object_keys"]
    assert set(export["excluded_object_keys"]) == _keys_of_batch(0) - {APPROVED_POST}
    assert export["execution_card_delta"] == 0
    assert export["export_count_delta"] == 2


def test_table_supplement_never_creates_a_card() -> None:
    scenario = _expected()["table_scenario"]
    expected = scenario["expected"]
    assert expected["rows_before_authorization"] == 0
    assert expected["rows_after_recovery"] == 1
    assert expected["rows_only_contain"] == [APPROVED_POST]
    assert expected["execution_cards_total"] == 0
    assert expected["outbound_im_dispatches"] == 0
    assert expected["retry_scope"] == "write_table_only"
    assert expected["retry_created_card"] is False
    assert [step["customer_table_rows"] for step in scenario["steps"]] == [0, 0, 0, 1]
    authorize = next(step for step in scenario["steps"] if step["effect"] == "authorize")
    assert authorize["authorization_scope"] == "write_table_only"


# --------------------------------------------------------------------------
# Delivery binding, feedback and cross-client branches
# --------------------------------------------------------------------------


def test_delivery_chain_binds_one_approved_object_version_and_target() -> None:
    scenario = _expected()["delivery_scenario"]
    decision, authorization = scenario["prerequisites"]
    expected = scenario["expected"]

    reviews = _expected()["review_scenario"]["human_decisions"]
    approved, = (row for row in reviews if row["decision"] == "pass")
    for field in ("decision_id", "decision", "object_key", "content_revision"):
        assert decision[field] == approved[field]
    assert decision["kind"] == "human_decision"
    assert decision["decision"] == "pass"
    assert authorization["kind"] == "delivery_authorization"
    assert authorization["actor"] == "human"
    assert authorization["explicit"] is True

    assert decision["object_key"] == authorization["object_key"] == expected["delivered_object_key"]
    assert (
        decision["content_revision"]
        == authorization["content_revision"]
        == expected["delivered_content_revision"]
    )
    assert authorization["target"] == expected["delivered_target"]
    assert authorization["authorization_id"] == expected["delivered_authorization_id"]

    assert len(scenario["operator_actions"]) == 2
    for action in scenario["operator_actions"]:
        assert action["authorization_id"] == authorization["authorization_id"]
        assert action["object_key"] == authorization["object_key"]
        assert action["content_revision"] == authorization["content_revision"]
        assert action["target"] == authorization["target"]

    assert expected["operator_actions"] == 2
    assert expected["outbound_dispatches"] == 1
    assert expected["successful_deliveries"] == 1
    assert expected["suppressed_duplicates"] == 1
    assert "send_attempts" not in expected
    assert expected["pending_push_after"] == 0
    assert expected["delivery_without_authorization"] == 0


def test_d_branch_has_an_explicit_human_approval_chain() -> None:
    branch = _expected()["feedback_d_branch"]
    assert branch["independent_branch"] is True
    assert branch["shares_counters_with"] == []
    kinds = [item["kind"] for item in branch["prerequisites"]]
    assert kinds == ["human_decision", "delivery_authorization", "delivery"]
    decision, authorization, delivery = branch["prerequisites"]
    assert decision["decision"] == "pass"
    assert decision["actor"] == "human"
    assert decision["object_key"] == authorization["object_key"] == delivery["object_key"]
    assert (
        decision["content_revision"]
        == authorization["content_revision"]
        == delivery["content_revision"]
        == "rev-1"
    )
    assert authorization["target"] == "exec_group_alpha"
    assert authorization["actor"] == "human"
    assert authorization["explicit"] is True
    assert delivery["authorization_id"] == authorization["authorization_id"]
    assert delivery["result"] == "success"
    assert branch["expected"]["deliveries_without_human_pass"] == 0
    assert branch["expected"]["deliveries_without_authorization"] == 0
    assert branch["expected"]["deals_after"] == 1
    step, = branch["steps"]
    assert step["reply"] == "D"
    assert step["delivery_id"] == delivery["delivery_id"]
    assert step["expected"]["deals"] == branch["expected"]["deals_after"]


def test_feedback_states_are_the_documented_four() -> None:
    semantics = _expected()["feedback_semantics"]
    assert semantics["reply_states"] == {
        "A": "contacted",
        "B": "not_contacted",
        "C": "not_interested",
        "D": "deal",
    }
    assert semantics["withdrawal_is_a_reply"] is False
    assert semantics["b_is_not_withdrawal"] is True
    assert semantics["withdrawal_action"]["changes_feedback_state"] is False
    assert semantics["withdrawal_action"]["blocks_future_sends"] is True
    assert semantics["withdrawal_action"]["keeps_sent_fact"] is True


def test_a_is_contacted_and_never_a_deal() -> None:
    scenario = _expected()["feedback_scenario"]
    final = scenario["expected_final"]
    assert final["contacted"] == 1
    assert final["deals"] == 0
    assert final["a_counts_as_deal"] is False
    assert final["deal_counts_on"] == "D"
    assert final["feedback_rows"] == 1
    delivery_id = _expected()["delivery_scenario"]["expected"]["delivery_id"]
    assert scenario["target_delivery"] == delivery_id
    initial, replay, withdrawal = scenario["steps"]
    assert initial["reply"] == replay["reply"] == "A"
    assert replay["repeat"] and replay["expected"]["duplicate_ignored"]
    assert withdrawal["action"] == "revoke_authorization"
    assert withdrawal["reply"] is None
    assert withdrawal["expected"]["feedback_state_unchanged"] == "contacted"
    for step in scenario["steps"]:
        assert step["delivery_id"] == delivery_id
        assert step["expected"]["contacted"] == 1
        assert step["expected"]["deals"] == 0


def test_cross_client_same_number_is_attributable_to_one_owner() -> None:
    branch = _expected()["cross_client_scenario"]
    alpha = branch["records"]["client_alpha"]
    beta = branch["records"]["client_beta"]
    message = branch["original_message"]

    assert alpha["lead_number"] == beta["lead_number"] == message["lead_number"]
    assert alpha["workspace"] != beta["workspace"]
    assert alpha["object_key"] != beta["object_key"]
    for name, record in branch["records"].items():
        assert record["client_id"] == name
        assert record["workspace"] in {"alpha", "beta"}
        assert record["batch_id"] and record["content_revision"]

    # The original message belongs to alpha; rewriting its workspace to beta or
    # resolving its number against beta must be detectable as a wrong owner.
    assert message["workspace"] == "alpha" == alpha["workspace"]
    assert message["client_id"] == alpha["client_id"]
    assert message["object_key"] == alpha["object_key"]
    assert message["batch_id"] == alpha["batch_id"]
    assert message["content_revision"] == alpha["content_revision"]
    assert message["target"] == "exec_group_alpha"
    assert message["workspace"] != beta["workspace"]
    assert message["object_key"] != beta["object_key"]

    ownership = branch["ownership"]
    assert ownership["same_number_is_real"] is True
    assert ownership["number_alone_is_not_a_recipient"] is True
    assert branch["expected"]["reply_resolved_into_beta"] is False
    assert branch["expected"]["cross_client_write_attempts"] == 0
    assert branch["expected"]["beta_changed_fields"] == []

    orders = [item["order"] for item in branch["ordering"]]
    assert orders == list(range(1, len(orders) + 1))
    switched = next(item["order"] for item in branch["ordering"] if "switches" in item["event"])
    late = next(item["order"] for item in branch["ordering"] if "late reply" in item["event"])
    replay = next(item["order"] for item in branch["ordering"] if "replayed" in item["event"])
    assert switched < late < replay
    assert branch["expected"]["alpha_feedback_postings_for_message"] == 1
    assert branch["expected"]["replay_extra_postings"] == 0


# --------------------------------------------------------------------------
# Second batch: reuse derived from the recorded data
# --------------------------------------------------------------------------


def test_second_batch_reuse_is_derived_from_observations_and_material() -> None:
    replies = _replies_doc()["replies"]
    first_material = {
        reply["target_object_key"]
        for reply in replies
        if reply["batch_id"] == "batch-alpha-0001" and reply["material"] is not None
    }
    second_material = {
        reply["target_object_key"]
        for reply in replies
        if reply["batch_id"] == "batch-alpha-0002" and reply["material"] is not None
    }

    repeated = _keys_of_batch(1) & _keys_of_batch(0)
    fresh = _keys_of_batch(1) - _keys_of_batch(0)
    reusable = repeated & first_material
    screened_only = repeated - reusable

    assert len(_batch(1)["observations"]) == 4
    assert repeated == {APPROVED_POST, UNTOUCHED_COMMENT, AD}
    assert fresh == {NEW_POST}
    # A cheap screening is not a judgement: an object with no prior material has
    # nothing to reuse, so it costs neither a call nor a cache hit.
    assert screened_only == {AD}
    # The new object is exactly the object that needed new judgement.
    assert second_material == fresh

    expected = _expected()["batch_2"]["expected"]
    assert expected["objects_total_in_batch"] == len(_keys_of_batch(1))
    assert expected["objects_reobserved"] == len(repeated)
    assert expected["objects_unchanged"] == len(repeated)
    assert expected["new_objects"] == len(fresh)
    assert expected["reused_existing_judgments"] == len(reusable)
    assert expected["new_judgments"] == len(fresh)
    assert expected["prefilter_only_without_judgment"] == len(screened_only)
    assert expected["total_model_calls"] == len(second_material)
    assert expected["extra_calls_for_cached_objects"] == 0

    # Reuse requires the same effective input: same text, same run conditions.
    task = _inbox()["task"]
    snapshot = {
        "pack": "{name}@{version}".format(**task["pack"]),
        "city": task["city"],
        "time_window_days": task["time_window_days"],
    }
    assert _batch(0)["task_snapshot"] == _batch(1)["task_snapshot"] == snapshot
    assert _batch(1)["same_task"] == task["task_id"]
    for key in repeated:
        records = [o["fetch"] for _, o in _observations() if _object_key(o) == key]
        assert all(rec == records[0] for rec in records), key


def test_second_batch_state_tally_closes() -> None:
    expected = _expected()
    values = expected["batch_2"]["expected"]
    total = (
        values["pending_review"]
        + values["passed_not_pushed"]
        + values["delivered"]
        + values["rejected_total"]
        + values["needs_rejudge"]
    )
    assert total == values["state_total"] == len(expected["object_expectations"])
    assert values["delivered"] == expected["delivery_scenario"]["expected"]["successful_deliveries"]
    assert values["rejected_total"] == expected["review_scenario"]["expected"]["rejected_total"]


def test_rerun_checks_would_fail_on_the_documented_regressions() -> None:
    expected = _expected()
    checks = {item["check_id"]: item["expected"] for item in expected["rerun_batch_2_checks"]["checks"]}
    refs = expected["lead_identity"]["refs"]
    assert checks["rr-number-reuse-post"] == {"lead_ref_after": "lead-ref-1", "number_reissued": False}
    assert checks["rr-number-reuse-comment"]["lead_ref_after"] == refs[UNTOUCHED_COMMENT]
    assert checks["rr-number-reuse-comment"]["number_reissued"] is False
    assert checks["rr-human-decision-preserved"]["decision"] == "pass"
    assert checks["rr-human-decision-preserved"]["overwritten_by_rerun"] is False
    # The untouched comment must still have no decision after the rerun.
    assert checks["rr-untouched-preserved"]["decision"] is None
    assert checks["rr-untouched-preserved"]["still_pending_after_rerun"] is True
    assert checks["rr-untouched-preserved"]["decision_created_by_rerun"] is False
    assert checks["rr-reject-preserved"]["duplicate_reject_rows"] == 0
    assert checks["rr-delivery-preserved"]["silent_resend"] is False
    assert checks["rr-delivery-preserved"]["pending_review_again"] is False
    assert checks["rr-new-object-gets-new-identity"]["reuses_existing_lead_ref"] is False
    assert checks["rr-new-object-gets-new-identity"]["lead_ref"] == refs[NEW_POST]
    assert checks["rr-revision-unchanged"]["content_revision_after"] == (
        expected["delivery_scenario"]["expected"]["delivered_content_revision"]
    )
    assert checks["rr-revision-unchanged"]["reapproval_required"] is False
