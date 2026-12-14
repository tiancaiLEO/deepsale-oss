"""The built-in synthetic sample the sidebar's first batch runs through 1B-1D.

This is sample *input* only: raw observations, one industry pack definition and
the material an offline judge returns. It carries no expected outcome and no
business state, so the batch it produces is decided by the same prefilter, judge
verification and persistence path a real input uses. Nothing here reaches a
network, a real platform or a private service, and nothing here names a real
platform: the two feed labels are synthetic.

Timestamps are derived from the run clock so the sample stays inside the pack's
time window however long after the release it is used. ``marker`` is appended to
the first synthetic post so a host-side scenario can match the text it started
against the text that comes back.
"""

from __future__ import annotations

import copy
import json
import secrets
from datetime import datetime, timedelta
from pathlib import Path

SAMPLE_CITY = "SAMPLE-CITY-A"
SAMPLE_PACK_NAME = "sample_design"
SAMPLE_PACK_VERSION = "0.1.0"
SAMPLE_TASK_ID = "task-sample-design"
SAMPLE_FEED = "sample_feed"
SAMPLE_JOBS = "sample_jobs"
SAMPLE_PLATFORMS = (SAMPLE_FEED, SAMPLE_JOBS)

_PACK = {
    "name": SAMPLE_PACK_NAME,
    "version": SAMPLE_PACK_VERSION,
    "direct_demand": ["packaging design", "design team"],
    "indirect_intent": ["brand", "store"],
    "exclude": ["hiring", "full-time", "taking new orders"],
    "exclude_codes": {
        "hiring": "fulltime_onsite_position",
        "full-time": "fulltime_onsite_position",
        "taking new orders": "advertising",
    },
    "exclude_signals": ["seller_self_promotion", "full_time_onsite_employment"],
    "city_terms": [SAMPLE_CITY],
    "time_window_days": 30,
    "timezone": "+08:00",
    "urgency_hours": 96,
}

_POST_TEXT = (
    "Our new cold-brew tea brand launches next month and the packaging design is "
    "still up in the air. Looking for a design team that has done beverage "
    "packaging. Ideally we can talk in person once. Located in " + SAMPLE_CITY + "."
)
_COMMENT_A_TEXT = (
    "Same question here. We are also looking for packaging design, for pet snacks, "
    "and would like a reliable team recommendation."
)
_COMMENT_B_TEXT = (
    "Bookmarking this. We roast coffee beans and are also outsourcing packaging "
    "design right now, so we would take a price reference."
)
_AD_TEXT = (
    "Professional packaging design studio taking new orders. Ten years of "
    "experience, friendly pricing, message us for a quote."
)
_JOB_TEXT = (
    "Hiring a packaging designer. Full-time office role, on-site attendance every "
    "day, monthly salary 20-30K, workplace " + SAMPLE_CITY + "."
)
_TIMEOUT_TEXT = (
    "We want a packaging design set for our bakery and have no idea who to ask, so "
    "asking here first."
)

_POST_ID = "OBJ-P-0001"
_COMMENT_A_ID = "OBJ-C-0001"
_COMMENT_B_ID = "OBJ-C-0002"
_AD_ID = "OBJ-P-0002"
_JOB_ID = "OBJ-J-0001"
_TIMEOUT_ID = "OBJ-P-0003"

SAMPLE_JUDGE_VERSION = "sim-1"


def sample_pack_document() -> dict:
    """The pack definition, as data a caller could equally have supplied."""
    return copy.deepcopy(_PACK)


def sample_clock(now: datetime | None = None) -> datetime:
    """The run clock: the caller's value, or the current aware local time."""
    chosen = now or datetime.now().astimezone()
    if not isinstance(chosen, datetime):
        raise ValueError("now_must_be_a_datetime")
    return chosen


def _stamp(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def sample_task(
    *,
    client: str,
    workspace: str,
    task_id: str = SAMPLE_TASK_ID,
) -> dict:
    """The synthetic task document: conditions only, no expected outcome."""
    return {
        "task_id": task_id,
        "workspace_id": str(workspace),
        "client_id": client,
        "goal": "Find owners of their own brand who are currently outsourcing packaging design.",
        "platforms": list(SAMPLE_PLATFORMS),
        "pack": {"name": SAMPLE_PACK_NAME, "version": SAMPLE_PACK_VERSION},
        "city": SAMPLE_CITY,
        "time_window_days": 30,
        "exclude_signals": ["seller_self_promotion", "full_time_onsite_employment"],
        "review_required": True,
    }


def _observation(
    observation_id: str,
    driver_id: str,
    stable_source_id: str,
    text: str,
    *,
    now: datetime,
    object_type: str = "post",
    platform: str = SAMPLE_FEED,
    parent_stable_source_id: str | None = None,
    author_handle: str = "sample_author",
    author_display: str = "SAMPLE AUTHOR",
    city: str | None = SAMPLE_CITY,
    published_at: datetime | None = None,
    extended: dict | None = None,
) -> dict:
    return {
        "observation_id": observation_id,
        "driver_id": driver_id,
        "collected_at": _stamp(now - timedelta(minutes=5)),
        "fetch": {
            "platform": platform,
            "object_type": object_type,
            "stable_source_id": stable_source_id,
            "parent_stable_source_id": parent_stable_source_id,
            "canonical_url": "https://example.invalid/%s/%s/%s"
            % (platform, object_type, stable_source_id),
            "author_handle": author_handle,
            "author_display": author_display,
            "published_at": _stamp(published_at or (now - timedelta(days=2))),
            "structured_city": city,
            "text": text,
            "extended": extended or {},
        },
    }


def sample_batch(
    *,
    now: datetime | None = None,
    marker: str | None = None,
    batch_id: str | None = None,
) -> dict:
    """Seven observations of six source objects, exactly as the plan's sample."""
    clock = sample_clock(now)
    post_text = _POST_TEXT
    if marker not in (None, ""):
        # The marker goes into the observable text, so every surface can prove
        # it is showing this run's object rather than a look-alike.
        post_text = "%s [run-marker:%s]" % (_POST_TEXT, str(marker))
    chosen_batch = batch_id or (
        "batch-sample-%s-%s" % (clock.strftime("%Y%m%dT%H%M%S"), secrets.token_hex(3))
    )
    published_early = clock - timedelta(days=2)
    published_late = clock - timedelta(hours=30)
    observations = [
        _observation(
            "OBS-P1-A",
            "sample-driver-a",
            _POST_ID,
            post_text,
            now=clock,
            author_handle="sample_brand_owner_a",
            author_display="SAMPLE BRAND OWNER A",
            published_at=published_early,
        ),
        _observation(
            "OBS-P1-B",
            "sample-driver-b",
            _POST_ID,
            post_text,
            now=clock,
            author_handle="sample_brand_owner_a",
            author_display="SAMPLE BRAND OWNER A",
            published_at=published_early,
        ),
        _observation(
            "OBS-C1",
            "sample-driver-a",
            _COMMENT_A_ID,
            _COMMENT_A_TEXT,
            now=clock,
            object_type="comment",
            parent_stable_source_id="OBJ-P-0009",
            author_handle="sample_buyer_cmt_a",
            author_display="SAMPLE BUYER COMMENT A",
            published_at=published_late,
        ),
        _observation(
            "OBS-C2",
            "sample-driver-a",
            _COMMENT_B_ID,
            _COMMENT_B_TEXT,
            now=clock,
            object_type="comment",
            parent_stable_source_id="OBJ-P-0009",
            author_handle="sample_buyer_cmt_b",
            author_display="SAMPLE BUYER COMMENT B",
            published_at=published_late,
        ),
        _observation(
            "OBS-AD",
            "sample-driver-a",
            _AD_ID,
            _AD_TEXT,
            now=clock,
            author_handle="sample_design_studio",
            author_display="SAMPLE DESIGN STUDIO",
            published_at=published_late,
        ),
        _observation(
            "OBS-JOB",
            "sample-jobs-driver",
            _JOB_ID,
            _JOB_TEXT,
            now=clock,
            object_type="job",
            platform=SAMPLE_JOBS,
            author_handle="sample_employer",
            author_display="SAMPLE EMPLOYER",
            published_at=published_early,
            extended={
                "employment_type": "full_time_onsite",
                "city": SAMPLE_CITY,
                "salary": "20-30K",
            },
        ),
        _observation(
            "OBS-TIMEOUT",
            "sample-driver-a",
            _TIMEOUT_ID,
            _TIMEOUT_TEXT,
            now=clock,
            author_handle="sample_bakery_owner",
            author_display="SAMPLE BAKERY OWNER",
            published_at=published_late,
        ),
    ]
    return {
        "batch_id": chosen_batch,
        "run_at": _stamp(clock),
        "trigger": "manual_run",
        "task_snapshot": {
            "pack": "%s@%s" % (SAMPLE_PACK_NAME, SAMPLE_PACK_VERSION),
            "city": SAMPLE_CITY,
            "time_window_days": 30,
        },
        "observations": observations,
    }


def object_key(platform: str, object_type: str, stable_source_id: str) -> str:
    return "%s|%s|%s" % (platform, object_type, stable_source_id)


def _ok(claims: list, unknowns: list) -> dict:
    return {
        "transport": {"outcome": "ok", "attempts": 1, "error_code": None},
        "material": {"claims": claims, "unknowns": unknowns},
    }


def _claim(claim_id: str, kind: str, value, quote: str) -> dict:
    return {
        "claim_id": claim_id,
        "kind": kind,
        "value": value,
        "quote": quote,
        "evidence_basis": "text",
    }


def sample_replies() -> dict:
    """Deterministic offline judge material keyed by object key.

    A ``None`` entry means the prefilter decides that object before any judge
    call, so no material can exist for it. The timeout entry is a failed
    transport: the object stays ``needs_rejudge`` rather than being recorded as
    a quality rejection.
    """
    return {
        object_key(SAMPLE_FEED, "post", _POST_ID): _ok(
            [
                _claim("c-post-1", "buyer_identity", "self_brand_owner", "Our new cold-brew tea brand"),
                _claim("c-post-2", "need_evidence", "packaging_design_outsource", "packaging design is still up in the air"),
                _claim("c-post-3", "task_match", "design_packaging", "design team that has done beverage packaging"),
                _claim("c-post-4", "region", SAMPLE_CITY, "Located in " + SAMPLE_CITY),
            ],
            ["budget_range", "delivery_deadline"],
        ),
        object_key(SAMPLE_FEED, "comment", _COMMENT_A_ID): _ok(
            [
                _claim("c-cmt-a-1", "buyer_identity", "third_party_buyer", "We are also looking for packaging design"),
                _claim("c-cmt-a-2", "need_evidence", "supplier_search", "reliable team recommendation"),
                _claim("c-cmt-a-3", "task_match", "design_packaging", "for pet snacks"),
            ],
            ["budget_range", "region"],
        ),
        object_key(SAMPLE_FEED, "comment", _COMMENT_B_ID): _ok(
            [
                _claim("c-cmt-b-1", "need_evidence", "packaging_design_outsource", "outsourcing packaging design right now"),
                _claim("c-cmt-b-2", "buyer_identity", "third_party_buyer", "We roast coffee beans"),
                _claim("c-cmt-b-3", "intent", "price_reference_requested", "take a price reference"),
            ],
            ["region"],
        ),
        object_key(SAMPLE_JOBS, "job", _JOB_ID): _ok(
            [
                _claim("c-job-1", "employment_type", "full_time_onsite", "Full-time office role"),
                _claim("c-job-2", "attendance_required", True, "on-site attendance every day"),
                _claim("c-job-3", "compensation", "20-30K", "monthly salary 20-30K"),
            ],
            [],
        ),
        object_key(SAMPLE_FEED, "post", _AD_ID): None,
        object_key(SAMPLE_FEED, "post", _TIMEOUT_ID): {
            "transport": {
                "outcome": "timeout",
                "attempts": 3,
                "error_code": "JUDGE_TIMEOUT",
            },
            "material": None,
        },
    }


class ReplayJudge:
    """The offline judge client: material only, keyed by object key, no network."""

    def __init__(self, replies: dict | None = None, *, version: str = SAMPLE_JUDGE_VERSION) -> None:
        self.version = version
        self._replies = dict(replies or {})
        self.calls: list[str] = []

    def judge(self, signal, spec) -> dict:
        del spec
        self.calls.append(signal.object_key)
        reply = self._replies.get(signal.object_key)
        if reply is None:
            return {
                "transport": {"outcome": "error", "attempts": 1, "error_code": "NO_REPLY"},
                "material": None,
            }
        return copy.deepcopy(reply)


def load_replies(path) -> dict:
    """Read an offline reply file: ``{object_key: reply}`` or a reply list."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("replies_file_must_be_an_object")
    replies = payload.get("replies")
    if isinstance(replies, list):
        mapping = {}
        for entry in replies:
            if not isinstance(entry, dict):
                continue
            key = entry.get("target_object_key") or entry.get("object_key")
            if not isinstance(key, str) or not key:
                continue
            mapping[key] = {
                "transport": entry.get("transport")
                or {"outcome": "ok", "attempts": 1, "error_code": None},
                "material": entry.get("material"),
            }
        return mapping
    if isinstance(replies, dict):
        return copy.deepcopy(replies)
    return copy.deepcopy(payload)
