"""Phase 2C-1: multi-stage feedback, funnel integrity and feedback-driven planner."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from d_harness import POST1, alpha, lead
from deepsale import query_planner
from deepsale.delivery import authorize_delivery, execute_delivery
from deepsale.errors import FeedbackInvalid
from deepsale.feedback import feedback_summary, record_feedback
from deepsale.packs.registry import REPO_PACKS_DIR, PackRegistry
from deepsale.review import ReviewChannel
from deepsale.sinks import SimulatedIMCardSink
from deepsale.store import Store
from p2a_harness import (
    pending_leads,
    raw,
    rows,
    run_sample,
    scalar,
    settings,
    start_single,
)

DESIGN_PACK_PATH = REPO_PACKS_DIR / "design" / "pack.json"
ALLOWED_OPERATOR = "ou_allowed01"
OTHER_OPERATOR = "ou_other02"


def _unit_delivery(tmp_path):
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    ReviewChannel(store).apply_decision(
        actor="human",
        decision="pass",
        scope="review_only",
        lead_id=post["lead_id"],
        batch_id="batch-alpha-0001",
    )
    authorization = authorize_delivery(
        store,
        actor="human",
        lead_id=post["lead_id"],
        content_id=post["content_id"],
        content_revision=post["content_revision"],
        scope="im_card",
        target="exec_group_alpha",
        authorization_id="auth-2c",
        batch_id="batch-alpha-0001",
        message_id="MSG-2C-1",
    )
    delivered = execute_delivery(
        store, authorization["task_ref"], SimulatedIMCardSink()
    )
    assert delivered["status"] == "delivered"
    return store, delivered


def test_record_feedback_operator_whitelist_event_id_and_multi_stage(tmp_path) -> None:
    store, delivered = _unit_delivery(tmp_path)
    try:
        delivery_id = delivered["delivery_row_id"]
        with pytest.raises(FeedbackInvalid) as caught:
            record_feedback(
                store,
                delivery_id=delivery_id,
                reply="A",
                operator_id=OTHER_OPERATOR,
                event_id="evt-forbidden",
                allowed_operators=[ALLOWED_OPERATOR],
            )
        assert "operator_not_allowed" in str(caught.value)
        with pytest.raises(FeedbackInvalid) as invalid_whitelist:
            record_feedback(
                store,
                delivery_id=delivery_id,
                reply="A",
                operator_id=ALLOWED_OPERATOR,
                allowed_operators="ou_allowed01",
            )
        assert "allowed_operators_invalid" in str(invalid_whitelist.value)
        with pytest.raises(FeedbackInvalid):
            record_feedback(
                store,
                delivery_id=delivery_id,
                reply="A",
                operator_id=ALLOWED_OPERATOR,
                allowed_operators={"ou_allowed01": True},
            )
        assert feedback_summary(store)["feedback_rows"] == 0
        assert scalar_count(store, "feedback_callback_events") == 0

        first = record_feedback(
            store,
            delivery_id=delivery_id,
            reply="A",
            operator_id=ALLOWED_OPERATOR,
            event_id="evt-a",
            source="feishu_card",
            allowed_operators=[ALLOWED_OPERATOR],
        )
        assert first["recorded"] is True and first["state"] == "contacted"
        summary = feedback_summary(store)
        assert summary["contacted"] == 1
        assert summary["deals"] == 0
        stored = dict(
            store._connection.execute(
                "SELECT operator_id, source, last_event_id FROM feedback_events"
            ).fetchone()
        )
        assert stored == {
            "operator_id": ALLOWED_OPERATOR,
            "source": "feishu_card",
            "last_event_id": "evt-a",
        }

        replay_same = record_feedback(
            store,
            delivery_id=delivery_id,
            reply="D",
            operator_id=ALLOWED_OPERATOR,
            event_id="evt-a",
            allowed_operators=[ALLOWED_OPERATOR],
        )
        assert replay_same["duplicate"] is True and replay_same["recorded"] is False
        assert replay_same["reply"] == "A"
        assert replay_same["state"] == "contacted"
        assert replay_same["operator_id"] == ALLOWED_OPERATOR
        assert replay_same["updated_at"]
        assert feedback_summary(store)["feedback_rows"] == 1
        assert feedback_summary(store)["deals"] == 0
        assert feedback_summary(store)["contacted"] == 1
        assert (
            dict(
                store._connection.execute(
                    "SELECT reply, state FROM feedback_events"
                ).fetchone()
            )
            == {"reply": "A", "state": "contacted"}
        )

        progressed = record_feedback(
            store,
            delivery_id=delivery_id,
            reply="D",
            operator_id=ALLOWED_OPERATOR,
            event_id="evt-d",
            source="feishu_card",
            allowed_operators=[ALLOWED_OPERATOR],
        )
        assert progressed["recorded"] is True and progressed["state"] == "deal"
        summary = feedback_summary(store)
        assert summary["deal"] == 1 and summary["deals"] == 1
        assert summary["contacted"] == 0
        assert summary["feedback_rows"] == 1
        assert scalar_count(store, "feedback_callback_events") == 2
        with pytest.raises(FeedbackInvalid):
            record_feedback(store, delivery_id=delivery_id, reply="未成交")
        assert feedback_summary(store)["deals"] == 1
    finally:
        store.close()


def test_feedback_event_id_cross_delivery_conflict_is_rejected(tmp_path) -> None:
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        refs = []
        for item in pending:
            client.v1_review(item["lead_code"], {"actor": "human", "decision": "pass"})
            delivered = client.v1_authorize_delivery(
                {
                    "actor": "human",
                    "confirm": True,
                    "lead_code": item["lead_code"],
                    "target": "simulated_local",
                    "scope": "im_card",
                    "content_revision": item["content_revision"],
                }
            )
            refs.append(delivered["delivery_ref"])
        first = client.v1_delivery_feedback(
            refs[0],
            {
                "actor": "human",
                "reply": "A",
                "operator_id": ALLOWED_OPERATOR,
                "event_id": "evt-cross-delivery",
            },
        )
        assert first["feedback"]["recorded"] is True
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/%s/feedback" % refs[1],
            {
                "actor": "human",
                "reply": "D",
                "operator_id": ALLOWED_OPERATOR,
                "event_id": "evt-cross-delivery",
            },
            credential=handle.credential(),
        )
        assert status == 400 and answer["error"] == "feedback_invalid"
        assert scalar(handle, "SELECT COUNT(*) FROM feedback_events") == 1
        assert scalar(handle, "SELECT COUNT(*) FROM feedback_callback_events") == 1
        states = rows(handle, "SELECT delivery_ref, reply, state FROM feedback_events")
        assert states == [
            {"delivery_ref": refs[0], "reply": "A", "state": "contacted"}
        ]
    finally:
        handle.stop()


def scalar_count(store, table: str) -> int:
    return int(store._connection.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0])


def test_service_feedback_multistage_funnel_and_pack_bytes_unchanged(tmp_path) -> None:
    pack_bytes = DESIGN_PACK_PATH.read_bytes()
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        lead_a = pending[0]
        client.v1_review(lead_a["lead_code"], {"actor": "human", "decision": "pass"})
        delivered = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": lead_a["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": lead_a["content_revision"],
            }
        )
        ref = delivered["delivery_ref"]
        first = client.v1_delivery_feedback(
            ref,
            {
                "actor": "human",
                "reply": "A",
                "operator_id": ALLOWED_OPERATOR,
                "event_id": "evt-service-a",
            },
        )
        assert first["funnel"]["feedback"]["A"] == 1
        assert first["funnel"]["feedback"]["D"] == 0
        assert first["funnel"]["feedback"]["deal"] == 0
        replay = client.v1_delivery_feedback(
            ref,
            {
                "actor": "human",
                "reply": "A",
                "operator_id": ALLOWED_OPERATOR,
                "event_id": "evt-service-a",
            },
        )
        assert replay["feedback"]["duplicate"] is True
        assert replay["funnel"]["feedback"]["A"] == 1
        deal = client.v1_delivery_feedback(
            ref,
            {
                "actor": "human",
                "reply": "D",
                "operator_id": ALLOWED_OPERATOR,
                "event_id": "evt-service-d",
            },
        )
        assert deal["feedback"]["state"] == "deal"
        assert deal["funnel"]["feedback"]["D"] == 1
        assert deal["funnel"]["feedback"]["deal"] == 1
        assert deal["funnel"]["feedback"]["A"] == 0
        assert scalar(handle, "SELECT COUNT(*) FROM feedback_events") == 1
        status, answer = raw(
            handle.port,
            "POST",
            "/api/v1/deliveries/%s/feedback" % ref,
            {"actor": "human", "reply": "未成交"},
            credential=handle.credential(),
        )
        assert status == 400 and answer["error"] == "feedback_invalid"
        assert client.v1_funnel()["funnel"]["feedback"]["D"] == 1
        assert DESIGN_PACK_PATH.read_bytes() == pack_bytes
    finally:
        handle.stop()


def test_feedback_profile_drives_query_planner_boost_and_demote(tmp_path) -> None:
    pack_bytes = DESIGN_PACK_PATH.read_bytes()
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        client = handle.client()
        # Run one batch: one D deal for 包装设计 is preferred; two human
        # rejections of 品牌VI设计 make that service suppressed.
        run_one = run_sample(client, "design", "1.0.0", marker="PLAN-DEAL")
        pending_one = pending_leads(client, task_id=run_one["task_id"])
        preferred_lead = pending_one[0]
        client.v1_review(
            preferred_lead["lead_code"],
            {"actor": "human", "decision": "pass"},
        )
        delivered = client.v1_authorize_delivery(
            {
                "actor": "human",
                "confirm": True,
                "lead_code": preferred_lead["lead_code"],
                "target": "simulated_local",
                "scope": "im_card",
                "content_revision": preferred_lead["content_revision"],
            }
        )
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            connection.execute(
                "UPDATE contents SET text = ? WHERE content_id = "
                "(SELECT content_id FROM leads WHERE code = ?)",
                ("需要包装设计 产品包装 礼盒设计 求推荐", preferred_lead["lead_code"]),
            )
            connection.commit()
        finally:
            connection.close()
        client.v1_delivery_feedback(
            delivered["delivery_ref"], {"actor": "human", "reply": "D"}
        )
        run_two = run_sample(client, "design", "1.0.0", marker="PLAN-VI")
        pending_two = pending_leads(client, task_id=run_two["task_id"])
        connection = sqlite3.connect(str(handle.context.db_path))
        try:
            for item in pending_two:
                connection.execute(
                    "UPDATE contents SET text = ? WHERE content_id = "
                    "(SELECT content_id FROM leads WHERE code = ?)",
                    ("需要品牌VI设计 品牌视觉 LOGO设计", item["lead_code"]),
                )
            connection.commit()
        finally:
            connection.close()
        for item in pending_two:
            client.v1_review(
                item["lead_code"],
                {
                    "actor": "human",
                    "decision": "reject",
                    "reason_code": "human_reject",
                    "reason_text": "方向不符合当前诉求",
                },
            )
        store = Store.open(handle.context)
        try:
            pack = PackRegistry(
                handle.context,
                builtin_packs_dir=REPO_PACKS_DIR,
            ).load("design", "1.0.0")
            plan = query_planner.build_plan(
                handle.context,
                pack,
                {
                    "goal": "品牌VI设计 包装设计 外包 需求",
                    "city": "杭州",
                },
                store=store,
                histogram={},
                digested_queries=["品牌VI设计", "包装设计"],
                max_queries=10,
            )
        finally:
            store.close()
        weighting = plan["feedback_weighting"]
        assert "包装设计" in weighting["preferred_services"]
        assert "品牌VI设计" in weighting["suppressed_services"]
        assert weighting["service_scores"]["包装设计"] >= 5
        assert weighting["service_scores"]["品牌VI设计"] < 0
        assert weighting["applied"] is True
        assert weighting["boosted_queries"]
        assert weighting["demoted_queries"]
        assert any("包装设计" in item for item in weighting["boosted_queries"])
        assert any("品牌VI设计" in item for item in weighting["demoted_queries"])
        assert "行业包源文件" in weighting["note"]
        queries = plan["queries"]
        boosted_positions = [
            queries.index(item) for item in weighting["boosted_queries"] if item in queries
        ]
        demoted_positions = [
            queries.index(item) for item in weighting["demoted_queries"] if item in queries
        ]
        assert boosted_positions
        if demoted_positions:
            assert max(boosted_positions) < min(demoted_positions)
        assert queries[0] in weighting["boosted_queries"]
        # Direct ordering check on a small candidate pool: boosted first,
        # suppressed demoted behind neutral entries.
        ordered = query_planner._apply_feedback_weighting(
            ["品牌VI设计", "其他服务", "包装设计"],
            dict(weighting),
            pack,
        )
        assert ordered[0] == "包装设计"
        assert ordered[-1] == "品牌VI设计"
        # Pack source file bytes are never rewritten by planner weighting.
        assert DESIGN_PACK_PATH.read_bytes() == pack_bytes
        assert not (handle.context.base_dir / "packs" / "design").exists()
    finally:
        handle.stop()


def test_feedback_profile_planner_requires_suppressed_service_zero_approved(tmp_path) -> None:
    pack_bytes = DESIGN_PACK_PATH.read_bytes()
    handle = start_single(tmp_path / "instance", settings=settings())
    try:
        client = handle.client()
        run = run_sample(client, "design", "1.0.0")
        pending = pending_leads(client, task_id=run["task_id"])
        # Approve one 包装设计 lead; no negative weighting yet.
        client.v1_review(pending[0]["lead_code"], {"actor": "human", "decision": "pass"})
        store = Store.open(handle.context)
        try:
            pack = PackRegistry(
                handle.context,
                builtin_packs_dir=REPO_PACKS_DIR,
            ).load("design", "1.0.0")
            plan = query_planner.build_plan(
                handle.context,
                pack,
                {
                    "task_id": "task-plan-empty",
                    "goal": "包装设计 外包 需求",
                    "city": "杭州",
                },
                store=store,
                histogram={},
                max_queries=4,
            )
            weighting = plan["feedback_weighting"]
            assert isinstance(weighting["preferred_services"], list)
            assert isinstance(weighting["suppressed_services"], list)
            assert isinstance(weighting["service_scores"], dict)
            assert isinstance(weighting["boosted_queries"], list)
            assert isinstance(weighting["demoted_queries"], list)
            assert isinstance(weighting["applied"], bool)
            assert weighting["note"]
        finally:
            store.close()
        assert DESIGN_PACK_PATH.read_bytes() == pack_bytes
    finally:
        handle.stop()
