"""2B: dashboard extras, per-batch lead counts/reject reasons and scope alignment.

The twelve-key ``funnel`` contract stays exact; every extra aggregate lives in a
separate ``dashboard`` document beside it and derives from the same scoped
SQLite records. Raw rejection codes never reach the human labels.
"""

from __future__ import annotations

import json
import re

import pytest

from deepsale.stats import FUNNEL_KEYS, reject_code_label
from p2a_harness import run_sample, start_run, start_single, wait_run


@pytest.fixture
def service(tmp_path):
    handle = start_single(tmp_path / "instance")
    try:
        yield handle
    finally:
        handle.stop()


def _no_raw_codes(labels) -> bool:
    return all(":" not in label and not re.search(r"[a-z]{3,}", label) for label in labels)


def test_dashboard_extras_align_with_funnel_and_never_leak_raw_codes(service) -> None:
    client = service.client()
    empty_status = client.v1_status()["status"]
    empty_funnel = empty_status["funnel"]
    assert "dashboard" not in empty_funnel
    assert set(FUNNEL_KEYS) <= set(empty_funnel)
    dashboard = empty_status["dashboard"]
    assert dashboard["overview"]["total_leads"] == 0
    assert dashboard["conversion"]["manual_pass"] == {"num": 0, "den": 0}
    assert dashboard["pack_distribution"] == []
    assert dashboard["daily_runs"]["rows"] == []
    assert dashboard["daily_runs"]["totals"]["runs"] == 0
    assert dashboard["daily_runs"]["totals"]["pass_rate"] is None
    assert dashboard["batch_compare"] == []
    assert dashboard["keyword_effects"] == []
    assert dashboard["top_reject_reasons"] == []
    assert "dashboard" not in client.v1_funnel()["funnel"]
    assert client.v1_funnel()["dashboard"]["overview"]["total_leads"] == 0

    started = client.v1_start_run({"pack": {"name": "design", "version": "1.0.0"}, "source": "sample", "goal": "设计目标"})
    run = wait_run(client, started["run_id"])
    assert run["status"] == "completed"
    batch_id = run["batch_id"]
    task_id = run["task_id"]

    status_doc = client.v1_status()["status"]
    counters = status_doc["funnel"]
    assert counters["total_leads"] == 5
    assert status_doc["funnel"] == client.v1_funnel()["funnel"]
    # Cross-check with the sample-run counters through a directly scoped funnel.
    assert counters["pending_review"] == 2
    assert counters["rejected_auto"] == 2
    assert counters["needs_rejudge"] == 1

    dash = status_doc["dashboard"]
    overview = dash["overview"]
    assert overview["total_leads"] == counters["total_leads"] == 5
    assert overview["rejected_auto"] == counters["rejected_auto"] == 2
    assert overview["entered_manual"] == 3
    assert overview["pending_review"] == 2
    assert overview["needs_rejudge"] == 1
    assert overview["approved"] == 0
    assert overview["delivered_cards"] == 0
    assert overview["feedback_total"] == 0
    assert overview["archived"] == 2
    assert dash["conversion"] == {
        "manual_pass": {"num": 0, "den": 3},
        "push": {"num": 0, "den": 0},
        "feedback": {"num": 0, "den": 0},
        "deal": {"num": 0, "den": 0},
    }
    assert dash["details"]["pending_review"] == 2
    assert dash["details"]["pending_push"] == 0
    assert dash["details"]["feedback_breakdown"] == {"A": 0, "B": 0, "C": 0, "D": 0}
    # 2C Tencent-sheet numbering is not part of 2B: fields are honest nulls, never invented.
    assert dash["details"]["numbered"] is None
    assert dash["details"]["unnumbered"] is None
    assert dash["details"]["numbering_available"] is False
    assert dash["pack_distribution"] == [{"pack": "design", "count": 5}]
    daily = dash["daily_runs"]
    assert len(daily["rows"]) == 1 and daily["totals"]["runs"] == 1
    day = daily["rows"][0]
    assert len(day["date"]) == 10 and day["date"][4] == "-"
    assert day["qualified"] == 2
    assert day["ingested"] == 5
    assert day["cards"] > 0
    assert day["pass_rate"] == round(day["qualified"] / day["cards"], 4)
    assert day["ingest_rate"] == round(day["ingested"] / day["cards"], 4)
    assert daily["totals"]["qualified"] == 2
    assert daily["totals"]["pass_rate"] == day["pass_rate"]
    compare = dash["batch_compare"]
    assert len(compare) == 1
    assert compare[0]["goal"] == "设计目标"
    assert compare[0]["pack"] == {"name": "design", "version": "1.0.0"}
    first_batch = compare[0]["batches"][0]
    assert first_batch["index"] == 1 and first_batch["label"] == "第 1 批"
    assert first_batch["delta"] == {"discovered": 0, "cards": 0, "qualified": 0, "ingested": 0}
    reasons = dash["top_reject_reasons"]
    assert reasons and sum(item["count"] for item in reasons) == 2
    assert _no_raw_codes([item["label"] for item in reasons])
    assert sum(item["count"] for item in reasons) == 2
    # Sample runs do not write query plan state; only real read-only runs do.
    assert dash["keyword_effects"] == []

    scoped_status = client.v1_status(task_id=task_id, batch_id=batch_id)["status"]
    assert scoped_status["dashboard"]["overview"] == overview
    assert scoped_status["dashboard"]["daily_runs"]["rows"] == daily["rows"]
    scoped_funnel = client.v1_funnel(task_id=task_id, batch_id=batch_id)
    assert scoped_funnel["dashboard"]["overview"] == overview
    assert "dashboard" not in scoped_funnel["funnel"]

    missing = client.v1_status(task_id="task-does-not-exist")["status"]
    assert missing["dashboard"]["overview"]["total_leads"] == 0
    assert missing["dashboard"]["daily_runs"]["rows"] == []
    assert missing["dashboard"]["batch_compare"] == []
    assert missing["dashboard"]["pack_distribution"] == []


def test_dashboard_conversion_details_follow_review_delivery_and_feedback(service) -> None:
    client = service.client()
    started = start_run(client, "design", "1.0.0", marker="CONV-MARK", goal="设计目标")
    run = wait_run(client, started["run_id"])
    task_id = run["task_id"]
    pending = [
        lead
        for lead in client.v1_leads(task_id=task_id, state="pending_review")["leads"]
        if lead["state"] == "pending_review"
    ]
    assert len(pending) == 2
    client.v1_review(pending[0]["lead_code"], {"actor": "human", "decision": "pass"})
    client.v1_review(
        pending[1]["lead_code"],
        {
            "actor": "human",
            "decision": "reject",
            "reason_code": "human_reject",
            "reason_text": "不是目标客户",
        },
    )
    approved = [
        lead
        for lead in client.v1_leads(task_id=task_id, state="approved")["leads"]
        if lead["state"] == "approved"
    ][0]
    delivered = client.v1_authorize_delivery(
        {
            "actor": "human",
            "confirm": True,
            "lead_code": approved["lead_code"],
            "target": "simulated_local",
            "scope": "im_card",
            "content_revision": approved["content_revision"],
        }
    )
    client.v1_delivery_feedback(delivered["delivery_ref"], {"actor": "human", "reply": "D"})

    dash = client.v1_status()["status"]["dashboard"]
    overview = dash["overview"]
    assert overview["total_leads"] == 5
    assert overview["entered_manual"] == 3
    assert overview["approved"] == 1
    assert overview["rejected_human"] == 1
    assert overview["rejected_auto"] == 2
    assert overview["delivered_cards"] == 1
    assert overview["feedback_total"] == 1
    assert overview["archived"] == 4  # 1 human reject + 2 auto rejects + D feedback
    assert overview["pending_push"] == 0
    assert dash["conversion"] == {
        "manual_pass": {"num": 1, "den": 3},
        "push": {"num": 1, "den": 1},
        "feedback": {"num": 1, "den": 1},
        "deal": {"num": 1, "den": 1},
    }
    assert dash["details"]["feedback_breakdown"] == {"A": 0, "B": 0, "C": 0, "D": 1}
    labels = {item["label"]: item["count"] for item in dash["top_reject_reasons"]}
    assert labels.get("不是目标客户") == 1
    assert _no_raw_codes(list(labels))
    compare = dash["batch_compare"]
    assert len(compare) == 1 and compare[0]["goal"] == "设计目标"
    assert len(compare[0]["batches"]) == 1


def test_runs_list_and_detail_carry_batch_lead_count_and_human_reject_reasons(service) -> None:
    client = service.client()
    run_a = run_sample(client, "design", "1.0.0", marker="RUN-A", goal="设计目标")
    run_b = run_sample(
        client,
        "design",
        "1.0.0",
        marker="RUN-B",
        goal="设计目标",
        task_id=run_a["task_id"],
    )
    assert run_b["task_id"] == run_a["task_id"]
    listed = client.v1_runs()["runs"]
    assert [item["run_id"] for item in listed[:2]] == [run_b["run_id"], run_a["run_id"]]
    for item in listed[:2]:
        assert item["lead_count"] == 5
        reasons = item["reject_reasons"]
        assert isinstance(reasons, list) and reasons
        assert len(reasons) <= 5
        assert sum(entry["count"] for entry in reasons) == 2
        assert _no_raw_codes([entry["label"] for entry in reasons])
    detail = client.v1_run(run_b["run_id"])["run"]
    assert detail["lead_count"] == 5
    assert detail["reject_reasons"] == listed[0]["reject_reasons"]

    # Two batches under one task: the comparison is chronological and relative to batch 1.
    dash = client.v1_status(task_id=run_a["task_id"])["status"]["dashboard"]
    compare = dash["batch_compare"]
    assert len(compare) == 1
    batches = compare[0]["batches"]
    assert [batch["label"] for batch in batches] == ["第 1 批", "第 2 批"]
    assert batches[0]["delta"] == {"discovered": 0, "cards": 0, "qualified": 0, "ingested": 0}
    for field in ("discovered", "cards", "qualified", "ingested"):
        assert batches[1]["delta"][field] == batches[1][field] - batches[0][field]
    daily = dash["daily_runs"]
    assert daily["totals"]["runs"] == 2
    assert sum(row["runs"] for row in daily["rows"]) == 2


def test_dashboard_keyword_effects_aggregate_query_plan_files_and_ignore_bad_files(service) -> None:
    client = service.client()
    directory = service.context.base_dir / "config" / "query_plans"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "qp-good-one.json").write_text(
        json.dumps(
            {
                "version": 1,
                "pack": {"name": "design", "version": "1.0.0"},
                "task_id": "task-a",
                "queries": {
                    "设计 外包": {"runs": 2, "discovered": 12, "kept": 4, "rejected": 6},
                    "旅游 设计": {"runs": 1, "discovered": 5, "kept": 1, "rejected": 2},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (directory / "qp-good-two.json").write_text(
        json.dumps(
            {
                "version": 1,
                "pack": {"name": "travel", "version": "1.0.0"},
                "task_id": None,
                "queries": {
                    "设计 外包": {"runs": 1, "discovered": 8, "kept": 1, "rejected": 2},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (directory / "qp-bad.json").write_text("{not json", encoding="utf-8")
    (directory / "qp-version.json").write_text(
        json.dumps({"version": 99, "queries": {"忽略词": {"runs": 9, "kept": 9}}}),
        encoding="utf-8",
    )
    (directory / "unrelated.json").write_text(
        json.dumps({"version": 1, "queries": {"另一个忽略词": {"runs": 9, "kept": 9}}}),
        encoding="utf-8",
    )
    effects = client.v1_status()["status"]["dashboard"]["keyword_effects"]
    assert [item["keyword"] for item in effects] == ["设计 外包", "旅游 设计"]
    assert effects[0] == {
        "keyword": "设计 外包",
        "runs": 3,
        "discovered": 20,
        "kept": 5,
        "rejected": 8,
    }
    assert effects[1] == {
        "keyword": "旅游 设计",
        "runs": 1,
        "discovered": 5,
        "kept": 1,
        "rejected": 2,
    }


def test_reject_code_label_is_human_and_covers_semantic_codes() -> None:
    assert reject_code_label("semantic_classification:seller_ad") == "商家/同行广告"
    assert reject_code_label("semantic_window:expired") == "需求已过期"
    assert reject_code_label("excluded_side:seller") == "不属于目标需求方"
    assert reject_code_label("expired") == "已超出任务时间范围"
    assert reject_code_label("seller_self_promotion") == "商家自我推广"
    assert reject_code_label("some_new_code") == "其他原因"
    assert reject_code_label("") == ""
    assert reject_code_label(None) == ""
    assert "semantic" not in reject_code_label("semantic_classification:unknown_kind")
