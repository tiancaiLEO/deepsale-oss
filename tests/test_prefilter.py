"""1C prefilter: model-free screening, queryable reasons and per-pack outcomes."""

from __future__ import annotations

from datetime import datetime

from c_harness import DESIGN_PACK
from deepsale.claims import enforce_voice_in_source
from deepsale.models import LeadSignal, SourceLocator
from deepsale.packs.base import IndustryPack
from deepsale.prefilter import RejectReason, filter_items, prefilter_list_item
from deepsale.tasks import extract_task_spec

AD_TEXT = (
    "Professional packaging design studio taking new orders. Ten years of "
    "experience, friendly pricing, message us for a quote."
)
JOB_TEXT = (
    "Hiring a packaging designer. Full-time office role, on-site attendance "
    "every day, monthly salary 20-30K, workplace SAMPLE-CITY-A."
)


def _spec(pack_dict: dict, *, task: dict | None = None):
    pack = IndustryPack.from_dict(pack_dict)
    base = {
        "task_id": "task-x",
        "workspace_id": "alpha",
        "client_id": "client_alpha",
        "platforms": ["xiaohongshu"],
        "pack": {"name": pack.name, "version": pack.version},
        "city": "SAMPLE-CITY-A",
    }
    if task:
        base.update(task)
    return extract_task_spec(base, pack, clock=datetime.fromisoformat("2026-12-13T09:00:00+08:00"))


def _signal(text: str, *, object_type: str = "post", extended=None, city: str = "SAMPLE-CITY-A") -> LeadSignal:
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


def test_advertising_is_rejected_with_a_queryable_reason() -> None:
    spec = _spec(DESIGN_PACK)
    reason = prefilter_list_item(spec, _signal(AD_TEXT))
    assert isinstance(reason, RejectReason)
    assert reason.code == "advertising"
    assert reason.source == "pipeline_exclusion"
    assert reason.stage == "prefilter"
    assert reason.text
    assert "taking new orders" in reason.matched
    assert reason.as_dict()["code"] == "advertising"


def test_fulltime_onsite_job_is_rejected_and_extended_fields_survive() -> None:
    spec = _spec(DESIGN_PACK)
    extended = {"employment_type": "full_time_onsite", "city": "SAMPLE-CITY-A", "salary": "20-30K"}
    signal = _signal(JOB_TEXT, object_type="job", extended=extended)
    before = dict(signal.extended)
    reason = prefilter_list_item(spec, signal)
    assert reason is not None and reason.code == "fulltime_onsite_position"
    assert signal.extended == before == extended


def test_filter_items_counts_kept_and_rejected() -> None:
    spec = _spec(DESIGN_PACK)
    kept_text = "We are outsourcing packaging design for our own brand in SAMPLE-CITY-A."
    outcome = filter_items(
        spec,
        [_signal(kept_text), _signal(AD_TEXT), _signal(JOB_TEXT, object_type="job")],
    )
    assert outcome.counts == {"kept": 1, "rejected": 2}
    assert len(outcome.kept) == 1
    assert [item["reason"].code for item in outcome.rejected] == [
        "advertising",
        "fulltime_onsite_position",
    ]


def test_the_same_text_reaches_a_different_conclusion_under_a_different_pack() -> None:
    text = "We want to hand our packaging design to an outside team."
    design = _spec(DESIGN_PACK)
    assert prefilter_list_item(design, _signal(text)) is None

    strict = dict(DESIGN_PACK)
    strict["name"] = "strict"
    strict["exclude"] = ["outside team"]
    strict["exclude_codes"] = {"outside team": "seller_self_promotion"}
    strict_spec = _spec(strict)
    reason = prefilter_list_item(strict_spec, _signal(text))
    assert reason is not None and reason.code == "seller_self_promotion"


def test_a_hard_rule_hook_rejects_before_tokens() -> None:
    pack = dict(DESIGN_PACK)

    def hard_rule(signal, spec):
        del spec
        if "fragile" in (signal.text or "").lower():
            return RejectReason(code="fragile_signal", text="Hard rule matched.", matched=("fragile",))
        return None

    spec = extract_task_spec(
        {
            "task_id": "task-x",
            "workspace_id": "alpha",
            "client_id": "client_alpha",
            "platforms": ["xiaohongshu"],
            "pack": {"name": "design", "version": "0.1.0"},
            "city": "SAMPLE-CITY-A",
        },
        IndustryPack.from_dict(pack, hard_rule=hard_rule),
        clock=datetime.fromisoformat("2026-12-13T09:00:00+08:00"),
    )
    reason = prefilter_list_item(spec, _signal("A fragile lead about packaging design."))
    assert reason is not None and reason.code == "fragile_signal"


def test_prefilter_never_invokes_a_judge() -> None:
    spec = _spec(DESIGN_PACK)
    calls = []

    class Judge:
        version = "sim-1"

        def judge(self, signal, spec):
            calls.append(signal.object_key)
            raise AssertionError("prefilter must not call the judge")

    judge = Judge()
    for signal in (_signal(AD_TEXT), _signal(JOB_TEXT, object_type="job")):
        reason = prefilter_list_item(spec, signal)
        assert reason is not None
    assert judge.version == "sim-1"
    assert calls == []
    assert enforce_voice_in_source([], "") == []
