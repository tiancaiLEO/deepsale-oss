"""Completeness and consistency checks for the §5.2 synthetic sample.

These tests never run a pipeline and never derive an outcome from the inputs.
They check that the inputs, the simulated judge replies and the independently
authored expectations describe one coherent situation, and that the recorded
expectations would actually fail if a documented semantic rule were broken.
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
HELD_COMMENT = "xiaohongshu|comment|SRC-CMT-0002"
PARENT_POST = "SRC-POST-0002"


def _load(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _inbox() -> dict:
    return _load(INBOX_PATH)


def _replies() -> dict:
    return _load(REPLIES_PATH)


def _expected() -> dict:
    return _load(EXPECTED_PATH)


def _object_key(observation: dict) -> str:
    fetch = observation["fetch"]
    return "|".join(
        (fetch["platform"], fetch["object_type"], fetch["stable_source_id"])
    )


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
    return {reply["target_object_key"]: reply for reply in _replies()["replies"]}


def _material_claims(key: str) -> list[dict]:
    reply = _reply_by_key()[key]
    material = reply["material"]
    return [] if material is None else list(material["claims"])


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


def test_model_replies_carry_material_only() -> None:
    document = _replies()
    contract = document["contract"]
    assert contract["material_only"] is True
    assert contract["claims_must_cite_text"] is True
    forbidden = set(contract["forbidden_material_keys"])
    for reply in document["replies"]:
        material = reply["material"]
        if material is None:
            assert reply["transport"]["outcome"] == "timeout"
            continue
        assert reply["transport"]["outcome"] == "ok"
        assert not (set(material) & forbidden), reply["reply_id"]
        for claim in material["claims"]:
            assert not (set(claim) & forbidden), claim["claim_id"]
            assert claim["evidence_basis"] == "text"


# --------------------------------------------------------------------------
# Observation -> object identity
# --------------------------------------------------------------------------


def test_seven_batch_one_observations_collapse_to_six_objects() -> None:
    batch = _inbox()["batches"][0]
    assert batch["batch_id"] == "batch-alpha-0001"
    assert len(batch["observations"]) == 7
    keys = {_object_key(observation) for observation in batch["observations"]}
    assert len(keys) == 6
    post_drivers = sorted(
        observation["driver_id"]
        for observation in batch["observations"]
        if _object_key(observation) == APPROVED_POST
    )
    assert post_drivers == ["sim-xhs-a", "sim-xhs-b"]


def test_comments_share_a_parent_which_is_context_only() -> None:
    inbox = _inbox()
    expectations = _expected()["object_expectations"]
    observations = _observation_by_id()
    comments = [item for item in expectations if item["object_type"] == "comment"]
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
    stable_ids = {item["object_key"].split("|")[2] for item in comments}
    assert len(stable_ids) == len(comments)
    texts = {item["object_key"]: _text_by_key()[item["object_key"]] for item in comments}
    assert texts  # different buyers wrote different text
    assert len(set(texts.values())) == len(texts)


def test_expectations_cover_every_observation_exactly_once() -> None:
    observations = _observations()
    observed_ids = [observation["observation_id"] for _, observation in observations]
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
    expected = _expected()
    assert expected["tally"]["batch_1"] == {
        "pending_review": 3,
        "rejected": 2,
        "needs_rejudge": 1,
    }
    batch_one_keys = {
        _object_key(observation) for observation in _inbox()["batches"][0]["observations"]
    }
    counts = Counter(
        _expectation_by_key()[key]["disposition"] for key in batch_one_keys
    )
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
            assert claims, key
            for claim in claims:
                assert claim["value"] == fetch["structured_city"], key
                assert fetch["structured_city"] in claim["quote"], key
        elif mode == "structured_only":
            assert fetch["structured_city_visible_in_text"] is False, key
            assert not claims, key
            assert "region" in replies[key]["material"]["unknowns"], key
        else:
            assert mode == "unknown", key
            assert replies[key]["material"] is None, key


def test_pack_lexicon_separates_demand_from_exclusion() -> None:
    lexicon = _inbox()["task"]["lexicon"]
    texts = _text_by_key()
    for item in _expected()["object_expectations"]:
        lowered = texts[item["object_key"]].lower()
        direct = [token for token in lexicon["direct_demand"] if token in lowered]
        indirect = [token for token in lexicon["indirect_intent"] if token in lowered]
        excluded = [token for token in lexicon["exclude"] if token in lowered]
        match = item["lexicon_match"]
        assert direct == match["direct"], item["object_key"]
        assert indirect == match["indirect"], item["object_key"]
        assert excluded == match["exclude"], item["object_key"]
        if item["disposition"] == "pending_review":
            assert direct and not excluded, item["object_key"]
        if item["disposition"] == "rejected":
            assert excluded, item["object_key"]


def test_job_keeps_its_extended_evidence_fields() -> None:
    key = "generic_jobs|job|SRC-JOB-0001"
    item = _expectation_by_key()[key]
    observation = _observation_by_id()[item["observations"][0]]
    extended = observation["fetch"]["extended"]
    assert item["preserved_extended"] == {"city": "SAMPLE-CITY-A", "salary": "20-30K"}
    for field, value in item["preserved_extended"].items():
        assert extended[field] == value
    assert extended["employment_type"] == "full_time_onsite"


# --------------------------------------------------------------------------
# Clock and corpus shape
# --------------------------------------------------------------------------


def test_clock_window_and_collection_order_hold() -> None:
    inbox = _inbox()
    expected = _expected()
    replies = _replies()
    clock_id = inbox["clock"]["clock_id"]
    assert expected["clock_id"] == clock_id
    assert replies["clock_id"] == clock_id

    frozen_now = datetime.fromisoformat(inbox["clock"]["frozen_now"])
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


def test_review_records_only_real_decisions() -> None:
    review = _expected()["review_scenario"]
    batch_ids = {batch["batch_id"] for batch in _inbox()["batches"]}
    for decision in review["human_decisions"]:
        assert decision["actor"] == "human"
        assert decision["scope"] == "review_only"
        assert decision["batch_id"] in batch_ids
        assert decision["content_revision"] == "rev-1"
    assert review["expected"]["decisions_recorded"] == 2
    assert review["expected"]["hold_is_a_decision"] is False
    held = [d for d in review["human_decisions"] if d["decision"] == "hold"]
    assert len(held) == 1 and held[0]["object_key"] == HELD_COMMENT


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
    batch_one_objects = {
        _object_key(observation) for observation in _inbox()["batches"][0]["observations"]
    }
    assert export["html_documents"] == [APPROVED_POST]
    assert export["csv_rows"] == [APPROVED_POST]
    assert APPROVED_POST not in export["excluded_object_keys"]
    assert set(export["excluded_object_keys"]) == batch_one_objects - {APPROVED_POST}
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
    rows = [step["customer_table_rows"] for step in scenario["steps"]]
    assert rows == [0, 0, 0, 1]
    authorize = next(step for step in scenario["steps"] if step["effect"] == "authorize")
    assert authorize["authorization_scope"] == "write_table_only"


# --------------------------------------------------------------------------
# Delivery, feedback and cross-client branches
# --------------------------------------------------------------------------


def test_double_click_is_two_actions_but_one_dispatch() -> None:
    scenario = _expected()["delivery_scenario"]
    expected = scenario["expected"]
    assert len(scenario["operator_actions"]) == 2
    assert expected["operator_actions"] == 2
    assert expected["outbound_dispatches"] == 1
    assert expected["successful_deliveries"] == 1
    assert expected["suppressed_duplicates"] == 1
    assert expected["outbound_dispatches"] == expected["successful_deliveries"]
    assert "send_attempts" not in expected
    assert expected["pending_push_after"] == 0
    assert expected["delivery_without_authorization"] == 0
    kinds = [item["kind"] for item in scenario["prerequisites"]]
    assert kinds == ["human_decision", "delivery_authorization"]
    assert scenario["prerequisites"][1]["explicit"] is True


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
    for step in scenario["steps"]:
        if step.get("action") == "revoke_authorization":
            assert step["reply"] is None
            assert step["expected"]["feedback_state_unchanged"] == "contacted"
        else:
            assert step["reply"] in ("A", "B", "C", "D")


def test_d_branch_has_an_explicit_human_approval_chain() -> None:
    branch = _expected()["feedback_d_branch"]
    assert branch["independent_branch"] is True
    assert branch["shares_counters_with"] == []
    kinds = [item["kind"] for item in branch["prerequisites"]]
    assert kinds == ["human_decision", "delivery_authorization", "delivery"]
    decision, authorization, delivery = branch["prerequisites"]
    assert decision["decision"] == "pass"
    assert decision["actor"] == "human"
    assert decision["content_revision"] == "rev-1"
    assert authorization["content_revision"] == decision["content_revision"]
    assert authorization["target"] == "exec_group_alpha"
    assert authorization["explicit"] is True
    assert delivery["authorization_id"] == authorization["authorization_id"]
    assert delivery["object_key"] == decision["object_key"] == authorization["object_key"]
    assert delivery["result"] == "success"
    assert branch["expected"]["deliveries_without_human_pass"] == 0
    assert branch["expected"]["deliveries_without_authorization"] == 0
    assert branch["expected"]["deals_after"] == 1
    assert branch["steps"][0]["reply"] == "D"


def test_late_reply_posts_once_and_leaves_the_other_client_intact() -> None:
    branch = _expected()["cross_client_scenario"]
    assert branch["same_lead_number"]["by_construction"] is True
    assert branch["clients"] == ["client_alpha", "client_beta"]
    message = branch["original_message"]
    for field in (
        "message_id",
        "workspace",
        "target",
        "object_key",
        "batch_id",
        "content_revision",
        "delivery_id",
        "authorization_id",
    ):
        assert message[field], field
    assert branch["records"]["client_alpha"]["object_key"] == message["object_key"]
    assert branch["records"]["client_beta"]["object_key"] != message["object_key"]

    orders = [item["order"] for item in branch["ordering"]]
    assert orders == list(range(1, len(orders) + 1))
    switched = next(item["order"] for item in branch["ordering"] if "switches" in item["event"])
    late = next(item["order"] for item in branch["ordering"] if "late reply" in item["event"])
    replay = next(item["order"] for item in branch["ordering"] if "replayed" in item["event"])
    assert switched < late < replay

    expected = branch["expected"]
    assert expected["alpha_feedback_postings_for_message"] == 1
    assert expected["replay_extra_postings"] == 0
    assert expected["alpha_contacted"] == 1
    assert expected["alpha_deals"] == 0
    assert expected["beta_changed_fields"] == []
    assert expected["cross_client_write_attempts"] == 0
    assert expected["ambiguous_reply_guessed_from_selected_client"] is False


# --------------------------------------------------------------------------
# Second batch
# --------------------------------------------------------------------------


def test_second_batch_reuses_identity_and_hits_the_cache() -> None:
    inbox = _inbox()
    expected = _expected()
    batch_two = inbox["batches"][1]
    assert batch_two["batch_id"] == "batch-alpha-0002"
    assert batch_two["same_task"] == inbox["task"]["task_id"]
    assert len(batch_two["observations"]) == 4

    scenario = expected["batch_2"]
    assert scenario["input_conditions"]["batch_id"] == batch_two["batch_id"]
    assert scenario["input_conditions"]["pack"] == "design@0.1.0"
    values = scenario["expected"]
    assert values["objects_reobserved"] == 3
    assert values["objects_total_in_batch"] == len(batch_two["observations"])
    assert values["new_objects"] == 1
    assert values["duplicate_deliveries"] == 0

    reuse = _replies()["reuse"]["batch_alpha_0002"]
    assert reuse["judge_calls_made"] == 1
    assert reuse["cache_hits"] == 3
    assert len(reuse["reused_object_keys"]) == 3
    assert values["judge_calls_made"] == reuse["judge_calls_made"]
    assert values["cache_hits"] == reuse["cache_hits"]
    assert values["extra_calls_for_cached_objects"] == 0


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
    assert total == values["state_total"]
    assert total == len(expected["object_expectations"])
    assert values["delivered"] == expected["delivery_scenario"]["expected"]["successful_deliveries"]
    assert values["rejected_total"] == expected["review_scenario"]["expected"]["rejected_total"]


def test_rerun_checks_would_fail_on_the_documented_regressions() -> None:
    expected = _expected()
    checks = {item["check_id"]: item["expected"] for item in expected["rerun_batch_2_checks"]["checks"]}
    refs = expected["lead_identity"]["refs"]
    assert checks["rr-number-reuse-post"] == {"lead_ref_after": "lead-ref-1", "number_reissued": False}
    assert checks["rr-number-reuse-comment"]["lead_ref_after"] == refs[HELD_COMMENT]
    assert checks["rr-number-reuse-comment"]["number_reissued"] is False
    assert checks["rr-human-decision-preserved"]["overwritten_by_rerun"] is False
    assert checks["rr-hold-preserved"]["returned_to_queue_as_new"] is False
    assert checks["rr-reject-preserved"]["duplicate_reject_rows"] == 0
    assert checks["rr-delivery-preserved"]["silent_resend"] is False
    assert checks["rr-delivery-preserved"]["pending_review_again"] is False
    assert checks["rr-new-object-gets-new-identity"]["reuses_existing_lead_ref"] is False
    assert checks["rr-new-object-gets-new-identity"]["lead_ref"] == refs["xiaohongshu|post|SRC-POST-0005"]
    assert checks["rr-revision-unchanged"]["reapproval_required"] is False
