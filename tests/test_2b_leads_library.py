"""2B 线索库 backend alignment: library totals, pack counts, pagination and scope.

These offline synthetic tests cover the read-only ``/api/v1/leads?library=1``
contract that the live 「线索库」 view consumes: exact totals, pack counts,
include flags, offset pagination and scope=ran alignment with ``/status``.
The current DSH preview engine predates this endpoint and the client degrades
honestly; this suite proves the upgraded backend answers the same truth.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from p2a_harness import raw, run_sample, settings, start_single


@pytest.fixture
def service(tmp_path):
    handle = start_single(tmp_path / "instance", settings=settings(run_step_delay=0.0))
    try:
        yield handle
    finally:
        handle.stop()


def _get(service, path):
    return raw(service.port, "GET", path, credential=service.credential())


def _time_key(lead):
    text = str(lead.get("created_at") or lead.get("published_at") or "").strip()
    epoch = 0.0
    if text:
        try:
            parsed = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            epoch = parsed.timestamp()
        except ValueError:
            epoch = 0.0
    return (epoch, int(lead.get("lead_id") or 0))


def _assert_library_shape(document):
    library = document["library"]
    for key in (
        "total",
        "library_total",
        "offset",
        "limit",
        "has_more",
        "counts",
        "pack_counts",
    ):
        assert key in library, key
    assert {"all", "design", "travel", "aivideo", "other"} <= set(library["pack_counts"])
    assert library["pack_counts"]["all"] == library["library_total"]
    assert sum(count for key, count in library["pack_counts"].items() if key != "all") == library["library_total"]
    counts = library["counts"]
    assert counts["deal"] == counts["feedback"]["D"]
    assert (
        counts["pending_review"]
        + counts["needs_rejudge"]
        + counts["unresolved"]
        + counts["rejected_auto"]
        + counts["approved"]
        + counts["rejected_human"]
    ) == library["library_total"]
    assert document["scope"] in ("all", "ran")


def test_lead_library_contract_pagination_and_pack_counts(service) -> None:
    client = service.client()
    run = run_sample(client, "design", "1.0.0")
    task_id = run["task_id"]
    funnel = client.v1_funnel(task_id=task_id)["funnel"]

    status, full = _get(service, "/api/v1/leads?library=1&limit=500&task_id=" + task_id)
    assert status == 200 and full["ok"] is True
    assert full["scope"] == "all"
    _assert_library_shape(full)
    library = full["library"]
    assert library["total"] == library["library_total"] == funnel["total_leads"] == 5
    assert library["pack_counts"]["all"] == 5
    assert library["pack_counts"]["design"] == 5
    assert library["pack_counts"]["travel"] == 0
    assert library["pack_counts"]["aivideo"] == 0
    assert library["pack_counts"]["other"] == 0
    assert library["counts"]["pending_review"] == funnel["pending_review"] == 2
    assert library["counts"]["rejected_auto"] == funnel["rejected_auto"] == 2
    assert library["counts"]["needs_rejudge"] == funnel["needs_rejudge"] == 1
    assert library["counts"]["approved"] == 0 and library["counts"]["deal"] == 0
    assert library["has_more"] is False

    # Newest-first ordering matches created_at/published_at then lead_id desc.
    returned = full["leads"]
    assert len(returned) == 5
    ordered = sorted(returned, key=_time_key, reverse=True)
    assert [lead["lead_id"] for lead in returned] == [lead["lead_id"] for lead in ordered]
    # Library rows carry the same display fields as /leads.
    for key in ("lead_code", "state", "pack_name", "pack_version", "created_at"):
        assert key in returned[0], key

    # Offset pages walk the same ordered list without overlap.
    pages = []
    for offset in (0, 2, 4):
        status, page = _get(
            service,
            "/api/v1/leads?library=1&limit=2&offset=%d&task_id=%s" % (offset, task_id),
        )
        assert status == 200
        _assert_library_shape(page)
        page_library = page["library"]
        assert page_library["offset"] == offset
        assert page_library["limit"] == 2
        assert page_library["total"] == 5 and page_library["library_total"] == 5
        assert page_library["has_more"] is (offset + len(page["leads"]) < 5)
        pages.extend(lead["lead_id"] for lead in page["leads"])
    assert pages == [lead["lead_id"] for lead in returned]
    status, beyond = _get(service, "/api/v1/leads?library=1&limit=2&offset=99&task_id=" + task_id)
    assert status == 200 and beyond["leads"] == []
    assert beyond["library"]["has_more"] is False
    assert beyond["library"]["total"] == 5

    # Pack filter narrows leads/total while pack chips keep whole-library counts.
    status, travel = _get(service, "/api/v1/leads?library=1&pack=travel&task_id=" + task_id)
    assert status == 200
    assert travel["leads"] == [] and travel["library"]["total"] == 0
    assert travel["library"]["library_total"] == 5
    assert travel["library"]["pack_counts"]["design"] == 5
    assert travel["library"]["pack_counts"]["travel"] == 0
    status, design = _get(service, "/api/v1/leads?library=1&pack=design@1.0.0&task_id=" + task_id)
    assert status == 200
    assert design["library"]["total"] == 5
    assert all(lead["pack_name"] == "design" for lead in design["leads"])


def test_lead_library_include_flags_filter_rows_but_keep_counts(service) -> None:
    client = service.client()
    run = run_sample(client, "design", "1.0.0")
    task_id = run["task_id"]
    base = "/api/v1/leads?library=1&task_id=" + task_id

    status, no_pending = _get(service, base + "&include_pending=0")
    assert status == 200
    assert no_pending["library"]["total"] == 3
    assert no_pending["library"]["library_total"] == 5
    assert no_pending["library"]["counts"]["pending_review"] == 2
    assert all(lead["state"] != "pending_review" for lead in no_pending["leads"])

    status, no_rejected = _get(service, base + "&include_rejected=0")
    assert status == 200
    assert no_rejected["library"]["total"] == 3
    assert all(
        lead["state"] not in ("rejected_human", "rejected_auto") for lead in no_rejected["leads"]
    )

    status, only_middle = _get(service, base + "&include_pending=0&include_rejected=0")
    assert status == 200
    assert only_middle["library"]["total"] == 1
    assert [lead["state"] for lead in only_middle["leads"]] == ["needs_rejudge"]
    assert only_middle["library"]["counts"]["pending_review"] == 2

    status, truthy = _get(service, base + "&include_pending=true&include_rejected=true")
    assert status == 200
    assert truthy["library"]["total"] == 5


def test_lead_library_invalid_parameters_fail_closed(service) -> None:
    base = "/api/v1/leads?library=1"
    for query, error in (
        ("&offset=abc", "invalid_offset"),
        ("&offset=-1", "invalid_offset"),
        ("&include_pending=maybe", "invalid_include_pending"),
        ("&include_rejected=2", "invalid_include_rejected"),
        ("&pack=bad/pack", "invalid_pack_filter"),
        ("&scope=bogus", "invalid_scope"),
    ):
        status, answer = _get(service, base + query)
        assert status == 400, query
        assert answer["ok"] is False and answer["error"] == error, query

    # Non-library requests keep their original compact shape (no library envelope).
    status, legacy = _get(service, "/api/v1/leads?limit=5")
    assert status == 200 and "library" not in legacy and "leads" in legacy


def test_lead_library_scope_ran_aligns_with_status_and_hides_legacy_batch(service) -> None:
    client = service.client()
    credential = service.credential()
    run = run_sample(client, "design", "1.0.0")
    # Sample run has 2 pending; approve one so approved/funnel alignment is exercised too.
    all_pending = [
        lead for lead in client.v1_leads(task_id=run["task_id"], state="pending_review")["leads"]
        if lead["state"] == "pending_review"
    ]
    assert len(all_pending) == 2
    approved_code = all_pending[0]["lead_code"]
    approved_id = int(all_pending[0]["lead_id"])
    client.v1_review(approved_code, {"actor": "human", "decision": "pass"})

    status, all_lib = _get(service, "/api/v1/leads?library=1&limit=50&scope=all")
    assert status == 200 and all_lib["scope"] == "all"
    assert all_lib["library"]["library_total"] == 5
    assert all_lib["library"]["counts"]["approved"] == 1
    assert all_lib["library"]["counts"]["pending_review"] == 1

    status, ran_lib = _get(service, "/api/v1/leads?library=1&limit=50&scope=ran")
    assert status == 200 and ran_lib["scope"] == "ran"
    status, ran_status = _get(service, "/api/v1/status?scope=ran")
    assert status == 200 and ran_status["scope"] == "ran"
    ran_funnel = ran_status["status"]["funnel"]
    assert ran_lib["library"]["library_total"] == ran_funnel["total_leads"] == 5
    assert ran_lib["library"]["counts"]["pending_review"] == ran_funnel["pending_review"]
    assert ran_lib["library"]["counts"]["rejected_auto"] == ran_funnel["rejected_auto"]

    # Move the approved lead to a historical batch that is not in `runs`.
    connection = sqlite3.connect(str(service.context.db_path))
    try:
        connection.execute(
            "UPDATE leads SET first_batch_id = ? WHERE lead_id = ?",
            ("batch-legacy-history", approved_id),
        )
        connection.commit()
    finally:
        connection.close()

    status, all_lib = _get(service, "/api/v1/leads?library=1&limit=50&scope=all")
    status, ran_lib = _get(service, "/api/v1/leads?library=1&limit=50&scope=ran")
    status, ran_status = _get(service, "/api/v1/status?scope=ran")
    status, all_status = _get(service, "/api/v1/status?scope=all")
    assert all_lib["library"]["library_total"] == all_status["status"]["funnel"]["total_leads"] == 5
    assert ran_lib["library"]["library_total"] == ran_status["status"]["funnel"]["total_leads"] == 4
    assert ran_lib["library"]["counts"]["approved"] == 0
    assert approved_code not in [lead["lead_code"] for lead in ran_lib["leads"]]
    assert approved_code in [lead["lead_code"] for lead in all_lib["leads"]]

    # include flags compose with scope=ran.
    status, ran_no_pending = _get(
        service, "/api/v1/leads?library=1&limit=50&scope=ran&include_pending=0"
    )
    assert status == 200
    assert ran_no_pending["library"]["library_total"] == 4
    assert ran_no_pending["library"]["total"] == 3
    assert all(lead["state"] != "pending_review" for lead in ran_no_pending["leads"])
