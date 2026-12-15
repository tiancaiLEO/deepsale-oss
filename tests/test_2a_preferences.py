"""Phase 2A: client private preferences, suggestions and cross-batch protection."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from deepsale.feedback_profile import apply_feedback_calibration
from deepsale.packs.registry import PackRegistry
from deepsale.store import Store
from p2a_harness import (
    pending_leads,
    raw,
    rows,
    run_sample,
    scalar,
    settings,
    start_agency,
    start_single,
)

REPO = Path(__file__).resolve().parent.parent
DESIGN_PACK = REPO / "packs" / "design" / "pack.json"
TRAVEL_PACK = REPO / "packs" / "travel" / "pack.json"


@pytest.fixture
def service(tmp_path):
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        yield handle
    finally:
        handle.stop()


def _override_file(handle, pack="design"):
    return handle.context.base_dir / "config" / "feedback_overrides" / ("%s.json" % pack)


def test_preferences_zero_intrusion_five_fields_edit_and_clear(service) -> None:
    client = service.client()
    pack_hash_before = hashlib.sha256(DESIGN_PACK.read_bytes()).hexdigest()
    initial = client.v1_pack_preferences("design", version="1.0.0")
    assert initial["preferences"] == {
        "work_mode": "any",
        "contract_entity": "any",
        "excluded_subtypes": [],
        "min_budget_note": "",
        "extra_exclusions": [],
    }
    assert initial["overrides"]["has_override"] is False
    assert initial["overrides"]["feedback_hints"] == []
    assert initial["suggestions"] == [] and initial["pending_suggestions"] == []
    assert initial["explicit_only"] is True and initial["profile_source"] == "server"
    assert [field["key"] for field in initial["fields"]] == [
        "work_mode",
        "contract_entity",
        "excluded_subtypes",
        "min_budget_note",
        "extra_exclusions",
    ]
    assert not _override_file(service).exists()

    # Blank five-field card is a true no-op: no override file, zero intrusion.
    blank = client.v1_save_pack_preferences(
        "design",
        {
            "actor": "human",
            "confirm": True,
            "preferences": {
                "work_mode": "any",
                "contract_entity": "any",
                "excluded_subtypes": [],
                "min_budget_note": "",
                "extra_exclusions": [],
            },
        },
        version="1.0.0",
    )
    assert blank["applied"] is False
    assert blank["result"]["no_op"] is True
    assert not _override_file(service).exists()

    # Explicit actor and boolean confirm are enforced; forged hints are refused.
    refused = [
        ({"confirm": True, "work_mode": "remote_only"}, 403, "unauthorized_actor"),
        ({"actor": "model", "confirm": True, "work_mode": "remote_only"}, 403, "unauthorized_actor"),
        ({"actor": "human", "work_mode": "remote_only"}, 400, "confirm_required"),
        ({"actor": "human", "confirm": "true", "work_mode": "remote_only"}, 400, "invalid_confirm"),
        ({"actor": "human", "confirm": 1, "work_mode": "remote_only"}, 400, "invalid_confirm"),
        ({"actor": "human", "confirm": True, "feedback_hints": ["伪造提示"]}, 400, "field_not_allowed"),
        ({"actor": "human", "confirm": True, "feedback_exclude": ["伪造"]}, 400, "field_not_allowed"),
        ({"actor": "human", "confirm": True, "screening_hints": ["伪造"]}, 400, "field_not_allowed"),
        ({"actor": "human", "confirm": True, "work_mode": "onsite_only"}, 400, None),
        ({"actor": "human", "confirm": True, "contract_entity": "unknown"}, 400, None),
        ({"actor": "human", "confirm": True, "excluded_subtypes": "not-a-list"}, 400, None),
        ({"actor": "human", "confirm": True, "preferences": "not-an-object"}, 400, "invalid_client_preferences"),
        ({"actor": "human", "confirm": True, "preferences": {"unknown": 1}}, 400, "invalid_client_preferences"),
    ]
    for payload, expected_status, expected_code in refused:
        status, answer = raw(
            service.port,
            "POST",
            "/api/v1/packs/design/preferences?version=1.0.0",
            payload,
            credential=service.credential(),
        )
        assert status == expected_status, (payload, status, answer)
        if expected_code is not None:
            assert answer["error"] == expected_code, (payload, answer)
        assert not _override_file(service).exists()

    preview = client.v1_save_pack_preferences(
        "design",
        {"actor": "human", "confirm": False, "work_mode": "remote_only"},
        version="1.0.0",
    )
    assert preview["applied"] is False and preview["preview"] is True
    assert preview["confirmation_required"] is True
    assert preview["preferences_preview"]["work_mode"] == "remote_only"
    assert not _override_file(service).exists()

    # Save all five optional fields through the API.
    preferences = {
        "work_mode": "remote_only",
        "contract_entity": "individual_only",
        "excluded_subtypes": ["游戏UI设计", "礼盒生产厂"],
        "min_budget_note": "预算明确低于3000元",
        "extra_exclusions": ["明确要求大厂背景或硬性年龄门槛", "明确限定非本地区域线下对接"],
    }
    saved = client.v1_save_pack_preferences(
        "design",
        {"actor": "human", "confirm": True, "preferences": preferences},
        version="1.0.0",
    )
    assert saved["applied"] is True
    assert saved["preferences"] == {
        "work_mode": "remote_only",
        "contract_entity": "individual_only",
        "excluded_subtypes": ["游戏UI设计", "礼盒生产厂"],
        "min_budget_note": "预算明确低于3000元",
        "extra_exclusions": ["明确要求大厂背景或硬性年龄门槛", "明确限定非本地区域线下对接"],
    }
    hints = saved["overrides"]["feedback_hints"]
    assert len(hints) == 5
    assert saved["overrides"]["feedback_exclude"] == []
    for hint in hints:
        assert hint.startswith("客户私有偏好（显式命中才排除）：")
        assert "仅当作者本人原文明确写出该条件时排除" in hint
        assert "绝不拒单" in hint
        assert "严禁以路人评论数量多" in hint
        assert "路人的评论" not in hint
    assert any("仅接远程" in hint for hint in hints)
    assert any("仅个人接单" in hint for hint in hints)
    assert any("明确不接的细分品类" in hint for hint in hints)
    assert any("最低客单价红线" in hint for hint in hints)
    assert any("额外硬性资质或地域红线" in hint for hint in hints)
    override_path = _override_file(service)
    assert override_path.is_file()
    stored = json.loads(override_path.read_text(encoding="utf-8"))
    assert stored["confirmed_by"] == "human"
    assert stored["client_preferences"]["work_mode"] == "remote_only"
    # The committed public pack JSON is never modified.
    assert hashlib.sha256(DESIGN_PACK.read_bytes()).hexdigest() == pack_hash_before

    registry = PackRegistry(service.context, builtin_packs_dir=REPO / "packs")
    loaded = registry.load("design", "1.0.0")
    base_hints = json.loads(DESIGN_PACK.read_text(encoding="utf-8"))["feedback_hints"]
    assert len(loaded.feedback_hints) == len(base_hints) + 5
    assert loaded.feedback_exclude == ()
    assert all("绝不拒单" in hint for hint in loaded.feedback_hints[-5:])

    # Edit replaces compiled hints; clearing removes the override file.
    edited = client.v1_save_pack_preferences(
        "design",
        {
            "actor": "human",
            "confirm": True,
            "preferences": {
                "work_mode": "any",
                "contract_entity": "company_only",
                "excluded_subtypes": [],
                "min_budget_note": "预算明确低于5000元",
                "extra_exclusions": [],
            },
        },
        version="1.0.0",
    )
    assert edited["applied"] is True
    edited_hints = edited["overrides"]["feedback_hints"]
    assert len(edited_hints) == 2
    assert any("仅公司主体对接" in hint for hint in edited_hints)
    assert any("预算明确低于5000元" in hint for hint in edited_hints)
    assert not any("仅接远程" in hint for hint in edited_hints)

    cleared = client.v1_save_pack_preferences(
        "design", {"actor": "human", "confirm": True, "clear": True}, version="1.0.0"
    )
    assert cleared["applied"] is True and cleared["result"].get("cleared") is True
    assert cleared["preferences"]["work_mode"] == "any"
    assert cleared["overrides"]["has_override"] is False
    assert cleared["overrides"]["feedback_hints"] == []
    assert not override_path.exists()


def test_suggestions_threshold_denoise_explicit_selection_and_forged_profile(service) -> None:
    client = service.client()
    run_one = run_sample(client, "design", "1.0.0", marker="SUG-ONE", goal="建议批次一")
    first = client.v1_leads(task_id=run_one["task_id"])["leads"]
    pending_one = [lead for lead in first if lead["state"] == "pending_review"]
    failed_one = [lead for lead in first if lead["state"] == "needs_rejudge"][0]
    client.v1_review(
        pending_one[0]["lead_code"],
        {
            "actor": "human",
            "decision": "reject",
            "task_id": pending_one[0]["task_id"],
            "content_revision": pending_one[0]["content_revision"],
            "reason_code": "advertising",
            "reason_text": "同行广告",
        },
    )
    client.v1_review(
        pending_one[1]["lead_code"],
        {
            "actor": "human",
            "decision": "reject",
            "task_id": pending_one[1]["task_id"],
            "content_revision": pending_one[1]["content_revision"],
            "reason_code": "advertising",
            "reason_text": "同行广告",
        },
    )
    client.v1_review(
        failed_one["lead_code"],
        {
            "actor": "human",
            "decision": "reject",
            "task_id": failed_one["task_id"],
            "content_revision": failed_one["content_revision"],
            "reason_code": "expired",
            "reason_text": "过期",
        },
    )
    run_two = run_sample(client, "design", "1.0.0", marker="SUG-TWO", goal="建议批次二")
    pending_two = pending_leads(client, task_id=run_two["task_id"])
    client.v1_review(
        pending_two[0]["lead_code"],
        {
            "actor": "human",
            "decision": "reject",
            "task_id": pending_two[0]["task_id"],
            "content_revision": pending_two[0]["content_revision"],
            "reason_code": "schedule",
            "reason_text": "仅周末上门",
        },
    )
    client.v1_review(
        pending_two[1]["lead_code"],
        {
            "actor": "human",
            "decision": "reject",
            "task_id": pending_two[1]["task_id"],
            "content_revision": pending_two[1]["content_revision"],
            "reason_code": "competition",
            "reason_text": "竞争太激烈",
        },
    )

    doc = client.v1_pack_preferences("design", version="1.0.0")
    suggestions = doc["suggestions"]
    assert len(suggestions) == 1, suggestions
    suggestion = suggestions[0]
    assert suggestion["label"] == "同行广告" and suggestion["count"] == 2
    assert suggestion["apply_mode"] == "explicit_only"
    assert suggestion["suggestion_id"].startswith("sug_")
    assert "同行广告" in suggestion["hint_text"] and "显式命中才排除" in suggestion["hint_text"]
    labels = json.dumps(suggestions, ensure_ascii=False)
    for noise in ("过期", "竞争太激烈", "仅周末上门"):
        assert noise not in labels
    assert "uncategorized" not in labels
    assert doc["counts"]["human_reject"] == 5

    # Missing / empty / invalid / forged selections never degrade to full apply.
    status, answer = raw(
        service.port,
        "POST",
        "/api/v1/packs/design/suggestions/confirm?version=1.0.0",
        {"actor": "human", "confirm": True},
        credential=service.credential(),
    )
    assert status == 400 and answer["error"] == "selected_suggestions_required"
    assert not _override_file(service).exists()

    empty = client.v1_confirm_suggestions(
        "design",
        {"actor": "human", "confirm": True, "selected_suggestions": []},
        version="1.0.0",
    )
    assert empty["applied"] is False and empty["no_selection"] is True
    assert empty["overrides"]["feedback_hints"] == []
    assert not _override_file(service).exists()

    forged = {
        "pending_suggestions": [
            {"suggestion_id": "sug_forged", "label": "伪造标签", "count": 99, "hint_text": "伪造提示"}
        ],
        "screening_hints": ["伪造提示"],
        "workspace": "other/workspace",
    }
    for payload, expected_status, expected_code in (
        ({"actor": "human", "confirm": True, "selected_suggestions": ["sug_000000000000"]}, 400, "unknown_selected_suggestion"),
        ({"actor": "human", "confirm": True, "selected_suggestions": ["sug_forged"], "profile": forged}, 400, "unknown_selected_suggestion"),
        ({"actor": "human", "confirm": True, "selected_suggestions": [suggestion["suggestion_id"], "sug_forged"], "profile": forged}, 400, "unknown_selected_suggestion"),
        ({"actor": "human", "confirm": "true", "selected_suggestions": [suggestion["suggestion_id"]]}, 400, "invalid_confirm"),
        ({"actor": "model", "confirm": True, "selected_suggestions": [suggestion["suggestion_id"]]}, 403, "unauthorized_actor"),
        ({"confirm": True, "selected_suggestions": [suggestion["suggestion_id"]]}, 403, "unauthorized_actor"),
        ({"actor": "human", "confirm": True, "selected_suggestions": "sug_x"}, 400, "invalid_selected_suggestions"),
        ({"actor": "human", "confirm": True, "selected_suggestions": ["sug_1", "sug_2", "sug_3", "sug_4", "sug_5", "sug_6", "sug_7", "sug_8", "sug_9"]}, 400, "too_many_suggestions"),
        ({"actor": "human", "confirm": True, "feedback_hints": ["伪造提示"]}, 400, "field_not_allowed"),
    ):
        status, answer = raw(
            service.port,
            "POST",
            "/api/v1/packs/design/suggestions/confirm?version=1.0.0",
            payload,
            credential=service.credential(),
        )
        assert status == expected_status, (payload, status, answer)
        assert answer["error"] == expected_code, (payload, answer)
    assert not _override_file(service).exists()

    preview = client.v1_confirm_suggestions(
        "design",
        {"actor": "human", "confirm": False, "selected_suggestions": [suggestion["suggestion_id"]]},
        version="1.0.0",
    )
    assert preview["applied"] is False and preview["confirmation_required"] is True
    assert not _override_file(service).exists()

    # POST /preferences with forged profile but no explicit selection is a no-op.
    no_op = client.v1_save_pack_preferences(
        "design",
        {"actor": "human", "confirm": True, "profile": forged},
        version="1.0.0",
    )
    assert no_op["applied"] is False and no_op["preview"] is True
    assert not _override_file(service).exists()

    # Only the server-computed, explicitly ticked suggestion is written.
    applied = client.v1_save_pack_preferences(
        "design",
        {
            "actor": "human",
            "confirm": True,
            "selected_suggestions": [suggestion["suggestion_id"]],
            "profile": forged,
        },
        version="1.0.0",
    )
    assert applied["applied"] is True
    hints = applied["overrides"]["feedback_hints"]
    assert len(hints) == 1
    assert "同行广告" in hints[0] and "显式命中才排除" in hints[0]
    assert "绝不拒单" in hints[0]
    assert "伪造" not in json.dumps(applied, ensure_ascii=False)
    assert _override_file(service).exists()
    assert applied["suggestions"] == []

    # Re-confirming the same valid ID is idempotent and never duplicates hints.
    again = client.v1_confirm_suggestions(
        "design",
        {"actor": "human", "confirm": True, "selected_suggestions": [suggestion["suggestion_id"]]},
        version="1.0.0",
    )
    assert again["applied"] is True
    assert len(again["overrides"]["feedback_hints"]) == 1
    assert _override_file(service).exists()


def test_preferences_cap_baseline_priority_cross_pack_and_cross_client(tmp_path) -> None:
    handle = start_single(tmp_path / "single", settings=settings())
    try:
        client = handle.client()
        store = Store.open(handle.context)
        try:
            seeded = apply_feedback_calibration(
                store,
                "design",
                actor="human",
                confirm=True,
                feedback_hints=["旧提示%d" % index for index in range(1, 8)],
            )
            assert seeded["applied"] is True
        finally:
            store.close()
        saved = client.v1_save_pack_preferences(
            "design",
            {
                "actor": "human",
                "confirm": True,
                "preferences": {
                    "work_mode": "remote_only",
                    "contract_entity": "individual_only",
                    "excluded_subtypes": [],
                    "min_budget_note": "",
                    "extra_exclusions": [],
                },
            },
            version="1.0.0",
        )
        hints = saved["overrides"]["feedback_hints"]
        assert len(hints) == 8
        assert hints[0].startswith("客户私有偏好（显式命中才排除）：") and "仅接远程" in hints[0]
        assert hints[1].startswith("客户私有偏好（显式命中才排除）：") and "仅个人接单" in hints[1]
        assert "旧提示7" not in hints
        assert hints[2:] == ["旧提示%d" % index for index in range(1, 7)]

        other_pack = client.v1_pack_preferences("travel", version="1.0.0")
        assert other_pack["preferences"]["work_mode"] == "any"
        assert other_pack["overrides"]["has_override"] is False
        assert other_pack["overrides"]["feedback_hints"] == []
        assert not _override_file(handle, "travel").exists()
        # Cross-pack hints never leak into the travel pack instance.
        registry = PackRegistry(handle.context, builtin_packs_dir=REPO / "packs")
        travel_pack = registry.load("travel", "1.0.0")
        assert not any("客户私有偏好" in hint for hint in travel_pack.feedback_hints)

        # Path traversal in the pack name is refused without writing.
        for method, path in (
            ("GET", "/api/v1/packs/..%2Fdesign/preferences"),
            ("POST", "/api/v1/packs/..%2Fdesign/suggestions/confirm"),
        ):
            payload = {"actor": "human", "confirm": True, "selected_suggestions": []} if method == "POST" else None
            status, answer = raw(
                handle.port, method, path, payload, credential=handle.credential()
            )
            assert status == 400 and answer["error"] == "invalid_pack_name", (path, status, answer)
    finally:
        handle.stop()

    # Cross-client isolation in agency mode.
    agency_root = tmp_path / "agency"
    alpha = start_agency(agency_root, "client_alpha", settings=settings())
    beta = start_agency(agency_root, "client_beta", settings=settings())
    try:
        alpha_saved = alpha.client().v1_save_pack_preferences(
            "design",
            {
                "actor": "human",
                "confirm": True,
                "preferences": {"work_mode": "remote_only", "contract_entity": "any"},
            },
            version="1.0.0",
        )
        assert alpha_saved["applied"] is True
        assert _override_file(alpha).exists()
        beta_doc = beta.client().v1_pack_preferences("design", version="1.0.0")
        assert beta_doc["preferences"]["work_mode"] == "any"
        assert beta_doc["overrides"]["has_override"] is False
        assert not _override_file(beta).exists()
        alpha_pack = PackRegistry(alpha.context, builtin_packs_dir=REPO / "packs").load("design", "1.0.0")
        beta_pack = PackRegistry(beta.context, builtin_packs_dir=REPO / "packs").load("design", "1.0.0")
        assert any("仅接远程" in hint for hint in alpha_pack.feedback_hints)
        assert not any("客户私有偏好" in hint for hint in beta_pack.feedback_hints)

        status, answer = raw(
            alpha.port,
            "POST",
            "/api/v1/packs/design/preferences?version=1.0.0",
            {
                "actor": "human",
                "confirm": True,
                "work_mode": "remote_only",
                "client": "client_beta",
            },
            credential=alpha.credential(),
        )
        assert status == 403 and answer["error"] == "client_mismatch"
        status, answer = raw(
            beta.port,
            "GET",
            "/api/v1/packs/design/preferences?version=1.0.0&workspace=agency/client_alpha",
            credential=beta.credential(),
        )
        assert status == 403 and answer["error"] == "workspace_mismatch"
        assert not _override_file(beta).exists()
        assert beta.client().v1_pack_preferences("design", version="1.0.0")["preferences"]["work_mode"] == "any"
    finally:
        alpha.stop()
        beta.stop()


def test_new_batch_uses_preferences_and_old_batch_is_protected(service) -> None:
    client = service.client()
    old_run = run_sample(client, "design", "1.0.0", marker="OLD-BATCH", goal="旧批目标")
    old_leads = client.v1_leads(task_id=old_run["task_id"])["leads"]
    old_pending = [lead for lead in old_leads if lead["state"] == "pending_review"]
    old_failure = [lead for lead in old_leads if lead["state"] == "needs_rejudge"][0]
    for lead in old_pending:
        client.v1_review(
            lead["lead_code"],
            {"actor": "human", "decision": "reject", "reason_code": "advertising", "reason_text": "同行广告"},
        )
    queue_before = client.v1_rejudge_queue()
    assert queue_before["count"] == 1
    old_item = queue_before["queue"][0]
    old_fingerprint = old_item["rules_fingerprint"]
    old_judgment = rows(
        service,
        "SELECT disposition, rules_fingerprint, attempts FROM judgments WHERE judgment_id = ?",
        (old_item["judgment_id"],),
    )[0]
    assert old_judgment["disposition"] == "needs_rejudge"
    assert old_judgment["rules_fingerprint"] == old_fingerprint
    assert old_judgment["attempts"] == 3

    suggestion = client.v1_pack_preferences("design", version="1.0.0")["suggestions"][0]
    applied = client.v1_confirm_suggestions(
        "design",
        {"actor": "human", "confirm": True, "selected_suggestions": [suggestion["suggestion_id"]]},
        version="1.0.0",
    )
    assert applied["applied"] is True

    # Old batch failure has a stale rules fingerprint now: skipped with zero calls.
    skipped = client.v1_rejudge_run({})
    assert skipped["processed"] == 1
    assert skipped["model_calls"] == 0
    assert skipped["remaining"] == 1
    assert skipped["results"][0]["status"] == "skipped"
    assert skipped["results"][0]["reason"] == "rules_fingerprint_mismatch"
    old_after = rows(
        service,
        "SELECT disposition, rules_fingerprint, attempts FROM judgments WHERE judgment_id = ?",
        (old_item["judgment_id"],),
    )[0]
    assert old_after == old_judgment
    old_leads_after = client.v1_leads(task_id=old_run["task_id"])["leads"]
    still_failed = next(lead for lead in old_leads_after if lead["lead_id"] == old_failure["lead_id"])
    assert still_failed["state"] == "needs_rejudge"

    # A new batch uses the new pack snapshot and a new rules fingerprint.
    new_run = run_sample(client, "design", "1.0.0", marker="NEW-BATCH", goal="新批目标")
    assert new_run["counts"]["pending_review"] == 2
    assert new_run["counts"]["rejected"] == 2
    assert new_run["counts"]["needs_rejudge"] == 1
    run_row = rows(
        service, "SELECT pack_json, task_id FROM runs WHERE run_id = ?", (new_run["run_id"],)
    )[0]
    pack_doc = json.loads(run_row["pack_json"])
    assert any(
        "同行广告" in hint and "显式命中才排除" in hint and "绝不拒单" in hint
        for hint in pack_doc["feedback_hints"]
    )
    new_judgments = rows(
        service,
        "SELECT j.rules_fingerprint, j.disposition, l.task_id FROM judgments j "
        "JOIN leads l ON l.lead_id = j.lead_id WHERE l.task_id = ?",
        (new_run["task_id"],),
    )
    assert new_judgments
    new_fingerprints = {row["rules_fingerprint"] for row in new_judgments}
    assert len(new_fingerprints) == 1
    assert old_fingerprint not in new_fingerprints
    old_rows = rows(
        service,
        "SELECT j.rules_fingerprint, j.disposition FROM judgments j "
        "JOIN leads l ON l.lead_id = j.lead_id WHERE l.task_id = ?",
        (old_run["task_id"],),
    )
    assert any(
        row["rules_fingerprint"] == old_fingerprint and row["disposition"] == "needs_rejudge"
        for row in old_rows
    )
    assert all(row["rules_fingerprint"] == old_fingerprint for row in old_rows)
    # New batch's decisions/judgments do not alter old batch counts or records.
    assert len(client.v1_leads(task_id=old_run["task_id"])["leads"]) == 5
    assert len(client.v1_leads(task_id=new_run["task_id"])["leads"]) == 5
    assert client.v1_leads(task_id=old_run["task_id"], state="pending_review")["leads"] == []
    assert len(client.v1_leads(task_id=new_run["task_id"], state="pending_review")["leads"]) == 2
    assert len(client.v1_leads(task_id=new_run["task_id"], state="rejected_human")["leads"]) == 0
    assert len(client.v1_leads(task_id=old_run["task_id"], state="rejected_human")["leads"]) == 2
    assert scalar(
        service,
        "SELECT COUNT(*) FROM judgments WHERE judgment_id = ? AND disposition = 'needs_rejudge'",
        (old_item["judgment_id"],),
    ) == 1
