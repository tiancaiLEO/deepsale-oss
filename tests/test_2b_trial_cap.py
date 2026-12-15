"""Workspace trial cap and normal-product cumulative budget regressions."""

from __future__ import annotations

import json

import pytest

from deepsale import source_runs
from deepsale.drivers import xhs_tikhub as tikhub
from deepsale.gates import EgressGate, GateError
from deepsale.workspace import WorkspaceContext
from p2a_harness import settings as service_settings
from p2a_harness import start_single
from p2b_harness import FakeLLM, FakeTikHub


def _context(root) -> WorkspaceContext:
    context = WorkspaceContext.open(
        root / "inst", mode="self-hosted", client="default", create=True
    )
    context.secrets_path.write_text(
        "DEEPSALE_TIKHUB_API_KEY=fake-tikhub-key-0000\n", encoding="utf-8"
    )
    return context


def _open_budget(context, cents: int) -> EgressGate:
    gate = EgressGate(context)
    gate.budget.set_budget(cents)
    gate.open()
    return gate


def _empty_transport() -> FakeTikHub:
    return FakeTikHub(
        handler=lambda *args: {
            "status": 200,
            "json": {"code": 200, "data": {"items": []}},
            "error": None,
        }
    )


def test_workspace_trial_setting_is_explicit_and_never_auto_increases(tmp_path) -> None:
    context = _context(tmp_path / "trial")
    path = context.base_dir / "run" / "tikhub_trial.json"
    trial = tikhub.ensure_trial_setting(context)
    assert trial["version"] == 1
    assert trial["max_requests"] == 42 and trial["budget_cents"] == 42
    assert tikhub.read_trial_setting(context)["max_requests"] == 42
    first_bytes = path.read_bytes()
    assert tikhub.ensure_trial_setting(context) == trial
    assert path.read_bytes() == first_bytes

    # An existing lower explicit cap is left untouched; nothing raises it.
    lowered = json.loads(path.read_text(encoding="utf-8"))
    lowered["max_requests"] = 30
    lowered["budget_cents"] = 30
    path.write_text(json.dumps(lowered), encoding="utf-8")
    before = path.read_bytes()
    kept = tikhub.ensure_trial_setting(context)
    assert kept["max_requests"] == 30 and kept["budget_cents"] == 30
    assert path.read_bytes() == before
    with pytest.raises(tikhub.TikHubTrialError) as caught:
        tikhub.ensure_trial_setting(context, max_requests=20, budget_cents=20)
    assert caught.value.reason == "trial_state_abnormal"
    assert path.read_bytes() == before
    for bad in (True, 43, 0, "42"):
        with pytest.raises(tikhub.TikHubTrialError) as caught:
            tikhub.ensure_trial_setting(context, max_requests=bad)
        assert caught.value.reason == "trial_cap_invalid"
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "payload",
    [
        "{broken",
        "[]",
        "{}",
        '{"version":1,"max_requests":true,"budget_cents":42}',
        '{"version":1,"max_requests":42,"budget_cents":"42"}',
        '{"version":1,"max_requests":43,"budget_cents":42}',
        '{"version":1,"max_requests":42,"budget_cents":43}',
        '{"version":2,"max_requests":42,"budget_cents":42}',
        '{"version":1,"max_requests":42,"budget_cents":42,"extra":1}',
        '{"version":1,"max_requests":42,"budget_cents":42,"created_at":123}',
    ],
)
def test_abnormal_trial_setting_fails_closed_preserving_file(tmp_path, payload) -> None:
    context = _context(tmp_path / ("abnormal-%s" % abs(hash(payload))))
    path = context.base_dir / "run" / "tikhub_trial.json"
    path.write_text(payload, encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(tikhub.TikHubTrialError) as caught:
        tikhub.read_trial_setting(context)
    assert caught.value.reason == "trial_state_abnormal"
    with pytest.raises(tikhub.TikHubTrialError) as caught:
        tikhub.ensure_trial_setting(context)
    assert caught.value.reason == "trial_state_abnormal"
    view = tikhub.tikhub_status(context)
    assert view["available"] is False
    assert view["status"] == "state_abnormal"
    assert view["reason"] == "trial_state_abnormal"
    fake = _empty_transport()
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        tikhub.TikHubDriver(context, transport=fake).search_notes("设计")
    assert caught.value.reason == "trial_state_abnormal"
    assert fake.calls == []
    assert path.read_bytes() == before


def test_trial_caps_persist_across_driver_instances_and_task_switches(tmp_path) -> None:
    context = _context(tmp_path / "cap")
    gate = _open_budget(context, 100)
    tikhub.ensure_trial_setting(context, max_requests=42, budget_cents=42)
    fake = _empty_transport()
    for task_id in ("task-a", "task-b"):
        driver = tikhub.TikHubDriver(context, transport=fake, max_requests=21)
        driver.bind_task_scope(task_id)
        for index in range(21):
            driver.search_notes("设计-%s-%d" % (task_id, index))
    assert len(fake.calls) == 42
    assert gate.budget.snapshot()["spent"] == 42
    assert gate.outbound_count() == 42
    third = tikhub.TikHubDriver(context, transport=fake, max_requests=50)
    third.bind_task_scope("task-c")
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        third.search_notes("设计")
    assert caught.value.reason == "request_limit_reached"
    assert len(fake.calls) == 42
    assert gate.budget.snapshot() == {
        "budget": 100,
        "reserved": 0,
        "spent": 42,
        "available": 58,
    }
    view = tikhub.tikhub_status(context)
    assert view["available"] is False
    assert view["reason"] == "request_limit_reached"
    assert view["trial"]["max_requests"] == 42
    assert view["trial"]["budget_cents"] == 42
    assert view["trial"]["requests_used"] == 42
    assert view["trial"]["requests_remaining"] == 0

    # Trial budget cap is also independent of a larger workspace wallet and
    # persisted in cents across instances.
    context2 = _context(tmp_path / "trial-budget")
    with context2.secrets_path.open("a", encoding="utf-8") as handle:
        handle.write("DEEPSALE_TIKHUB_CALL_COST_CENTS=2\n")
    gate2 = _open_budget(context2, 100)
    tikhub.ensure_trial_setting(context2, max_requests=42, budget_cents=42)
    fake2 = _empty_transport()
    driver2 = tikhub.TikHubDriver(context2, transport=fake2, max_requests=50)
    for _ in range(21):
        driver2.search_notes("设计")
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        driver2.search_notes("设计")
    assert caught.value.reason == "budget_exhausted"
    assert len(fake2.calls) == 21
    assert gate2.budget.snapshot() == {
        "budget": 100,
        "reserved": 0,
        "spent": 42,
        "available": 58,
    }
    view2 = tikhub.tikhub_status(context2)
    assert view2["available"] is False
    assert view2["reason"] == "budget_below_unit_cost"
    assert view2["trial"]["requests_used"] == 21
    assert view2["trial"]["budget_remaining_cents"] == 0


def test_normal_product_uses_explicit_budget_and_batch_cap_across_tasks(tmp_path) -> None:
    context = _context(tmp_path / "normal")
    (context.base_dir / "run" / "budget.json").write_text(
        '{"budget":50,"spent":0,"reserved":0,"reservations":{}}',
        encoding="utf-8",
    )
    (context.base_dir / "run" / "egress.json").write_text(
        '{"enabled":true,"outbound":0}', encoding="utf-8"
    )
    assert tikhub.read_trial_setting(context) is None
    fake = _empty_transport()
    first = tikhub.TikHubDriver(context, transport=fake, max_requests=25)
    first.bind_task_scope("task-a")
    for index in range(25):
        first.search_notes("任务A-%d" % index)
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        first.search_notes("设计")
    assert caught.value.reason == "request_limit_reached"
    assert len(fake.calls) == 25

    second = tikhub.TikHubDriver(context, transport=fake, max_requests=20)
    second.bind_task_scope("task-b")
    for index in range(20):
        second.search_notes("任务B-%d" % index)
    assert len(fake.calls) == 45
    assert EgressGate(context).budget.snapshot()["spent"] == 45

    third = tikhub.TikHubDriver(context, transport=fake, max_requests=10)
    third.bind_task_scope("task-c")
    for index in range(5):
        third.search_notes("任务C-%d" % index)
    with pytest.raises(tikhub.TikHubBlocked) as caught:
        third.search_notes("设计")
    assert caught.value.reason == "budget_exhausted"
    assert len(fake.calls) == 50
    gate = EgressGate(context)
    assert gate.budget.snapshot() == {
        "budget": 50,
        "reserved": 0,
        "spent": 50,
        "available": 0,
    }
    assert gate.outbound_count() == 50
    view = tikhub.tikhub_status(context)
    assert view["available"] is False
    assert view["reason"] == "budget_below_unit_cost"
    assert view["trial"] is None
    assert view["limits"]["max_requests"] is None
    assert view["limits"]["batch_max_requests"] == 200
    assert source_runs.parse_options({"max_requests": 60}, "tikhub")["max_requests"] == 60
    with pytest.raises(source_runs.OptionsError):
        source_runs.parse_options({"max_requests": 201}, "tikhub")


def test_abnormal_egress_ledger_fails_closed_preserving_file(tmp_path) -> None:
    context = _context(tmp_path / "egress-bad")
    path = context.base_dir / "run" / "egress.json"
    for payload in ("{broken", '{"enabled":true,"outbound":true}', '{"enabled":true,"outbound":"3"}'):
        path.write_text(payload, encoding="utf-8")
        before = path.read_bytes()
        view = tikhub.tikhub_status(context)
        assert view["available"] is False
        assert view["status"] == "state_abnormal"
        assert view["reason"] == "egress_state_abnormal"
        fake = _empty_transport()
        with pytest.raises(tikhub.TikHubBlocked) as caught:
            tikhub.TikHubDriver(context, transport=fake).search_notes("设计")
        assert caught.value.reason == "egress_state_abnormal"
        assert fake.calls == []
        with pytest.raises(GateError):
            EgressGate(context).open()
        assert path.read_bytes() == before


def test_service_source_configuration_respects_trial_budget_and_state(tmp_path) -> None:
    root = tmp_path / "service"
    handle = start_single(
        root,
        settings=service_settings(
            tikhub_transport=_empty_transport(), llm_opener=FakeLLM()
        ),
    )
    try:
        context = handle.context
        context.secrets_path.write_text(
            "DEEPSALE_TIKHUB_API_KEY=fake-tikhub-key-0000\n", encoding="utf-8"
        )
        tikhub.ensure_trial_setting(context, max_requests=42, budget_cents=42)
        client = handle.client()
        with pytest.raises(Exception) as caught:
            client.v1_configure_source(
                {
                    "actor": "human",
                    "confirm": True,
                    "source": "tikhub",
                    "enabled": True,
                    "budget_usd": "0.50",
                }
            )
        assert "trial_budget_exceeded" in str(caught.value)
        assert EgressGate(context).is_open() is False
        assert EgressGate(context).budget.snapshot()["budget"] == 0
        answer = client.v1_configure_source(
            {
                "actor": "human",
                "confirm": True,
                "source": "tikhub",
                "enabled": True,
                "budget_usd": "0.42",
            }
        )
        assert answer["enabled"] is True and answer["available"] is True
        assert answer["budget"]["budget_cents"] == 42
        assert answer["trial"]["active"] is True
        assert answer["trial"]["max_requests"] == 42
        assert answer["trial"]["budget_cents"] == 42
    finally:
        handle.stop()

    root2 = tmp_path / "service-abnormal"
    handle2 = start_single(
        root2,
        settings=service_settings(
            tikhub_transport=_empty_transport(), llm_opener=FakeLLM()
        ),
    )
    try:
        context2 = handle2.context
        context2.secrets_path.write_text(
            "DEEPSALE_TIKHUB_API_KEY=fake-tikhub-key-0000\n", encoding="utf-8"
        )
        path = context2.base_dir / "run" / "tikhub_trial.json"
        path.write_text("{broken", encoding="utf-8")
        before = path.read_bytes()
        with pytest.raises(Exception) as caught:
            handle2.client().v1_configure_source(
                {
                    "actor": "human",
                    "confirm": True,
                    "source": "tikhub",
                    "enabled": True,
                    "budget_usd": "0.42",
                }
            )
        assert "trial_state_abnormal" in str(caught.value)
        assert EgressGate(context2).is_open() is False
        assert path.read_bytes() == before
    finally:
        handle2.stop()
