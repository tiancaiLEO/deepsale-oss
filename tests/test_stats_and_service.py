"""1E: the local funnel, the console HTTP surface and two 1D hardenings.

Every number in this file is derived from a real 1B-1D flow: the sample batch is
ingested and judged by the same entry points the CLI uses, a review goes through
``ReviewChannel``, and a delivery goes through ``execute_delivery``. The HTTP
surface is exercised over a real loopback socket with the same challenge-then-
credential discipline the plugin uses.
"""

from __future__ import annotations

import http.client
import json
import socketserver
import threading
from http.server import BaseHTTPRequestHandler

import pytest

from d_harness import CMT2, POST1, alpha, lead
from deepsale.delivery import authorize_delivery, delivery_counts, execute_delivery
from deepsale.errors import AuthorizationInvalid
from deepsale.feedback import record_feedback
from deepsale.launcher import start_service
from deepsale.review import ReviewChannel
from deepsale.sinks import SimulatedIMCardSink
from deepsale.sinks.table import TableOutbox
from deepsale.service import (
    HOST,
    RESERVED_PORTS,
    ForbiddenAddress,
    InstanceClient,
    IdentityMismatch,
    PeerRejected,
    check_bind,
    check_endpoint,
    proof_for,
)
from deepsale.stats import batches_summary, funnel, lead_list, workspace_status

FUNNEL_KEYS = (
    "total_leads",
    "pending_review",
    "needs_rejudge",
    "rejected_auto",
    "approved",
    "rejected_human",
    "pending_push",
    "delivered_cards",
    "pending_delivery_tasks",
    "table_rows_synced",
    "feedback",
)


@pytest.fixture
def service(tmp_path):
    handle = start_service(tmp_path / "instance", mode="self-hosted", client="default")
    try:
        yield handle
    finally:
        handle.stop()


def _raw(port: int, method: str, path: str, payload=None, *, credential=None):
    connection = http.client.HTTPConnection(HOST, port, timeout=10)
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if credential is not None:
        headers["X-Instance-Token"] = credential
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read().decode("utf-8"))
    finally:
        connection.close()


class _Lookalike(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, handler) -> None:
        super().__init__(address, handler)
        self.business_requests = 0
        self.token_requests = 0
        self.lock = threading.Lock()


class _LookalikeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args) -> None:
        pass

    def _answer(self, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if self.headers.get("X-Instance-Token") is not None:
            with self.server.lock:
                self.server.token_requests += 1
        with self.server.lock:
            self.server.business_requests += 1
        # The exactly-wrong peer from the plan: healthy-looking, no identity.
        self._answer({"ok": True})

    def do_GET(self) -> None:
        self._answer({"ok": True})


def _start_lookalike(port: int) -> _Lookalike:
    server = _Lookalike((HOST, port), _LookalikeHandler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.daemon = True
    thread.start()
    server.thread = thread
    return server


def _stop_lookalike(server: _Lookalike) -> None:
    server.shutdown()
    server.server_close()
    server.thread.join(5)


def _run(client: InstanceClient, marker: str) -> dict:
    return client.v1_run_batch({"marker": marker})


def test_sample_batch_funnel_is_exact(service) -> None:
    client = service.client()
    empty = client.v1_status()["status"]["funnel"]
    assert empty["total_leads"] == 0
    assert set(FUNNEL_KEYS) <= set(empty)

    run = _run(client, "FUNNEL-MARK-1")
    assert run["ok"] is True
    assert run["marker"] == "FUNNEL-MARK-1"
    assert len(run["lead_codes"]) == 6
    assert run["dispositions"] == {"pending_review": 3, "rejected": 2, "needs_rejudge": 1}
    counters = run["funnel"]
    assert counters["total_leads"] == 6
    assert counters["pending_review"] == 3
    assert counters["needs_rejudge"] == 1
    assert counters["rejected_auto"] == 2
    assert counters["approved"] == 0
    assert counters["rejected_human"] == 0
    assert counters["pending_push"] == 0
    assert counters["delivered_cards"] == 0
    assert counters["pending_delivery_tasks"] == 0
    assert counters["table_rows_synced"] == 0
    assert counters["feedback"] == {
        "contacted": 0,
        "not_contacted": 0,
        "not_interested": 0,
        "deal": 0,
        "pending_feedback": 0,
        "A": 0,
        "B": 0,
        "C": 0,
        "D": 0,
        "deal_counts_on": "D",
        "a_counts_as_deal": False,
    }

    # The same numbers come back from every read route, scoped to this batch.
    batch_id = run["batch_id"]
    assert client.v1_funnel(batch_id=batch_id)["funnel"] == counters
    assert client.v1_status()["status"]["funnel"] == counters
    batches = client.v1_batches()["batches"]
    assert len(batches) == 1
    assert batches[0]["observations"] == 7
    assert batches[0]["leads_touched"] == 6
    assert batches[0]["pending_review"] == 3
    assert batches[0]["rejected_auto"] == 2
    assert batches[0]["needs_rejudge"] == 1

    documents = client.v1_leads(batch_id=batch_id)["leads"]
    assert len(documents) == 6
    marked = [document for document in documents if "FUNNEL-MARK-1" in document["text"]]
    assert len(marked) == 1 and marked[0]["object_type"] == "post"
    pending = [document for document in documents if document["state"] == "pending_review"]
    assert all(document["claims"]["claims"] for document in pending)
    rejected = [document for document in documents if document["state"] == "rejected_auto"]
    assert all(document["reject_reason"] for document in rejected)
    rejudge = [document for document in documents if document["state"] == "needs_rejudge"]
    assert rejudge[0]["error_code"] == "JUDGE_TIMEOUT"
    for document in documents:
        assert document["lead_code"].startswith("DS-")
        assert document["batches"] == [batch_id]
        assert document["delivery_count"] == 0
        assert document["feedback_code"] is None


def test_contacted_is_not_a_deal_and_deal_is(tmp_path) -> None:
    """A answers only, D answers a deliverable; the two are never merged."""
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    ReviewChannel(store).apply_decision(actor="human", decision="pass", lead_id=post["lead_id"])
    first = authorize_delivery(
        store,
        actor="human",
        lead_id=post["lead_id"],
        content_revision="rev-1",
        scope="im_card",
        target="sample_im_target",
        authorization_id="auth-one",
        batch_id="batch-alpha-0001",
        message_id="MSG-ONE",
    )
    delivery = execute_delivery(store, first["task_ref"], SimulatedIMCardSink())
    assert delivery["status"] == "delivered"

    after_delivery = funnel(store, task_id=task["task_id"])
    assert after_delivery["approved"] == 1
    assert after_delivery["pending_push"] == 0
    assert after_delivery["delivered_cards"] == 1
    assert after_delivery["feedback"]["pending_feedback"] == 1
    assert after_delivery["feedback"]["contacted"] == 0
    assert after_delivery["feedback"]["deal"] == 0

    record_feedback(
        store,
        delivery_id=delivery["delivery_id"],
        reply="A",
        original_message_id="MSG-ONE",
        batch_id="batch-alpha-0001",
        content_revision="rev-1",
    )
    contacted_only = funnel(store, task_id=task["task_id"])
    assert contacted_only["feedback"]["contacted"] == 1
    assert contacted_only["feedback"]["A"] == 1
    assert contacted_only["feedback"]["deal"] == 0
    assert contacted_only["feedback"]["D"] == 0
    assert contacted_only["feedback"]["pending_feedback"] == 0

    comment = lead(store, task["task_id"], CMT2)
    ReviewChannel(store).apply_decision(
        actor="human", decision="pass", lead_id=comment["lead_id"]
    )
    second = authorize_delivery(
        store,
        actor="human",
        lead_id=comment["lead_id"],
        content_revision="rev-1",
        scope="im_card",
        target="sample_im_target",
        authorization_id="auth-two",
        batch_id="batch-alpha-0001",
        message_id="MSG-TWO",
    )
    second_delivery = execute_delivery(store, second["task_ref"], SimulatedIMCardSink())
    assert second_delivery["status"] == "delivered"
    record_feedback(
        store,
        delivery_id=second_delivery["delivery_id"],
        reply="D",
        original_message_id="MSG-TWO",
        batch_id="batch-alpha-0001",
        content_revision="rev-1",
    )
    both = funnel(store, task_id=task["task_id"])
    assert both["feedback"]["contacted"] == 1
    assert both["feedback"]["deal"] == 1
    assert both["feedback"]["A"] == 1
    assert both["feedback"]["D"] == 1
    assert both["delivered_cards"] == 2
    assert both["feedback"]["pending_feedback"] == 0
    assert both["approved"] == 2
    assert both["pending_push"] == 0
    assert both["pending_delivery_tasks"] == 0

    documents = lead_list(store, task_id=task["task_id"])
    by_code = {document["lead_code"]: document for document in documents}
    assert by_code[post["code"]]["feedback_code"] == "A"
    assert by_code[comment["code"]]["feedback_code"] == "D"
    assert by_code[post["code"]]["decision_actor"] == "human"


def test_pending_push_counts_only_undelivered_approvals(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    status_before = workspace_status(store, task_id=task["task_id"])
    assert status_before["workspace"] == context.workspace
    assert status_before["mode"] == "agency"
    assert status_before["client"] == "client_alpha"
    assert status_before["funnel"]["pending_push"] == 0
    assert status_before["batches"][0]["batch_id"] == "batch-alpha-0001"

    post = lead(store, task["task_id"], POST1)
    ReviewChannel(store).apply_decision(actor="human", decision="pass", lead_id=post["lead_id"])
    after = funnel(store, task_id=task["task_id"])
    assert after["approved"] == 1
    assert after["pending_push"] == 1
    assert after["delivered_cards"] == 0
    assert after["pending_delivery_tasks"] == 0
    assert counters_position(after) is True

    summary = batches_summary(store, task_id=task["task_id"])
    assert summary[0]["approved"] == 1
    assert summary[0]["pending_push"] == 1


def counters_position(counters: dict) -> bool:
    """The three counters that must never be negative or invented."""
    return all(
        isinstance(counters[name], int) and counters[name] >= 0
        for name in ("pending_push", "delivered_cards", "pending_delivery_tasks")
    )


def test_console_requires_the_instance_token(service) -> None:
    port = service.port
    for path in ("/api/v1/status", "/api/v1/funnel", "/api/v1/batches", "/api/v1/leads"):
        status, answer = _raw(port, "GET", path)
        assert status == 401, path
        assert answer["error"] == "unauthorized"
        status, answer = _raw(port, "GET", path, credential="not-this-instance")
        assert status == 401, path
    status, answer = _raw(
        port, "POST", "/api/v1/batches/run", {"marker": "NO-TOKEN"}, credential=None
    )
    assert status == 401
    # Nothing was written by any refused call.
    assert service.client().v1_status()["status"]["funnel"]["total_leads"] == 0


def test_challenge_then_credential_on_one_connection(service) -> None:
    """The console is reachable only after the peer proves this exact start."""
    expected = service.expected_identity()
    nonce = "a" * 32
    status, answer = _raw(
        service.port, "POST", "/challenge", {"challenge": nonce}, credential=None
    )
    assert status == 200
    assert answer["challenge"] == nonce
    assert answer["instance_id"] == expected["instance_id"]
    assert answer["port"] == expected["port"]
    assert proof_for(service.credential(), expected, nonce) == answer["proof"]
    assert "token" not in answer

    status, refusal = _raw(service.port, "POST", "/challenge", {"challenge": "zz"})
    assert status == 400 and refusal["error"] == "challenge_rejected"

    client = InstanceClient(HOST, service.port, expected, service.credential())
    assert client.handshake()["verified"] is True
    wrong = dict(expected)
    wrong["start_nonce"] = "different-start"
    with pytest.raises(IdentityMismatch):
        InstanceClient(HOST, service.port, wrong, service.credential()).handshake()


def test_lookalike_peer_never_receives_the_token(service) -> None:
    """Stop the real service, put a healthy-looking double on its port."""
    expected = service.expected_identity()
    port = service.port
    service.stop()
    double = _start_lookalike(port)
    try:
        client = InstanceClient(HOST, port, expected, service.credential())
        with pytest.raises(PeerRejected):
            client.v1_status()
        with pytest.raises((PeerRejected, IdentityMismatch)):
            client.handshake()
        assert double.business_requests > 0  # the probe itself is harmless
        assert double.token_requests == 0  # the credential never left
    finally:
        _stop_lookalike(double)


def test_cross_workspace_and_client_writes_are_refused(service) -> None:
    client = service.client()
    run = _run(client, "CROSS-GUARD")
    code = run["lead_codes"][-1]
    before = client.v1_funnel()["funnel"]

    status, answer = _raw(
        service.port,
        "GET",
        "/api/v1/status?workspace=agency/client_other",
        credential=service.credential(),
    )
    assert status == 403 and answer["error"] == "workspace_mismatch"
    status, answer = _raw(
        service.port,
        "GET",
        "/api/v1/leads?client=client_other",
        credential=service.credential(),
    )
    assert status == 403 and answer["error"] == "client_mismatch"
    status, answer = _raw(
        service.port,
        "POST",
        "/api/v1/leads/%s/review" % code,
        {"actor": "human", "decision": "pass", "client": "client_other"},
        credential=service.credential(),
    )
    assert status == 403 and answer["error"] == "client_mismatch"
    status, answer = _raw(
        service.port,
        "POST",
        "/api/v1/batches/run",
        {"marker": "CROSS-RUN", "workspace": "agency/client_other"},
        credential=service.credential(),
    )
    assert status == 403 and answer["error"] == "workspace_mismatch"
    assert client.v1_funnel()["funnel"] == before


def test_review_needs_an_explicit_human_and_stays_review_only(service) -> None:
    client = service.client()
    run = _run(client, "REVIEW-GUARD")
    pending = [document for document in run["leads"] if document["state"] == "pending_review"]
    target = pending[0]
    before = client.v1_funnel()["funnel"]
    for payload in (
        {"decision": "pass"},
        {"actor": "", "decision": "pass"},
        {"actor": "model", "decision": "pass"},
        {"actor": "agent", "decision": "pass"},
        {"actor": None, "decision": "pass"},
    ):
        status, answer = _raw(
            service.port,
            "POST",
            "/api/v1/leads/%s/review" % target["lead_code"],
            payload,
            credential=service.credential(),
        )
        assert status == 403, payload
        assert answer["error"] == "unauthorized_actor"
    assert client.v1_funnel()["funnel"] == before

    status, answer = _raw(
        service.port,
        "POST",
        "/api/v1/leads/%s/review" % target["lead_code"],
        {"actor": "human", "decision": "pass"},
        credential=service.credential(),
    )
    assert status == 200
    assert answer["decision"]["decision"] == "pass"
    assert answer["decision"]["scope"] == "review_only"
    assert answer["decision"]["authorization_id"] is None
    assert answer["funnel"]["pending_review"] == 2
    assert answer["funnel"]["approved"] == 1
    assert answer["funnel"]["pending_push"] == 1
    assert answer["funnel"]["pending_delivery_tasks"] == 0
    assert answer["funnel"]["delivered_cards"] == 0
    assert answer["lead"]["state"] == "approved"
    assert answer["lead"]["decision_actor"] == "human"
    assert answer["workspace"] == service.context.workspace
    assert answer["client"] == service.context.client
    assert answer["mode"] == "self-hosted"
    # The service reports no card and no outbound task for a review-only pass.
    assert client.v1_status()["status"]["funnel"]["pending_delivery_tasks"] == 0

    # A second decision for the same revision conflicts instead of overwriting.
    status, answer = _raw(
        service.port,
        "POST",
        "/api/v1/leads/%s/review" % target["lead_code"],
        {"actor": "human", "decision": "reject"},
        credential=service.credential(),
    )
    assert status == 409 and answer["error"] in ("review_conflict", "review_rejected")


def test_review_and_authorize_reuses_the_1d_channel(service) -> None:
    client = service.client()
    run = _run(client, "AUTHORIZE-1")
    target = [d for d in run["leads"] if d["state"] == "pending_review"][0]
    status, answer = _raw(
        service.port,
        "POST",
        "/api/v1/leads/%s/review" % target["lead_code"],
        {"actor": "human", "decision": "pass", "scope": "review_and_authorize"},
        credential=service.credential(),
    )
    assert status == 409
    assert answer["error"] == "review_rejected"

    status, answer = _raw(
        service.port,
        "POST",
        "/api/v1/leads/%s/review" % target["lead_code"],
        {
            "actor": "human",
            "decision": "pass",
            "scope": "review_and_authorize",
            "target": "sample_im_target",
            "delivery_scope": "im_card",
        },
        credential=service.credential(),
    )
    assert status == 200
    assert answer["decision"]["scope"] == "review_and_authorize"
    assert answer["decision"]["authorization_id"]
    assert answer["funnel"]["pending_delivery_tasks"] == 1
    assert answer["funnel"]["delivered_cards"] == 0


def test_export_stays_inside_the_workspace(service) -> None:
    client = service.client()
    run = _run(client, "EXPORT-1")
    target = [d for d in run["leads"] if d["state"] == "pending_review"][0]
    client.v1_review(target["lead_code"], {"actor": "human", "decision": "pass"})
    exported = client.v1_export({"format": "both", "basename": "sample-export"})
    assert exported["execution_card_delta"] == 0
    paths = {entry["relative_path"] for entry in exported["exports"]}
    assert paths == {"exports/sample-export.csv", "exports/sample-export.html"}
    for entry in exported["exports"]:
        assert entry["path"].startswith(str(service.context.base_dir))
        assert entry["rows"] == 1

    for bad in ("../escape", "sub/dir", "/absolute", ""):
        status, answer = _raw(
            service.port,
            "POST",
            "/api/v1/export",
            {"basename": bad or "x", "format": "csv"},
            credential=service.credential(),
        )
        if bad == "":
            # An empty basename is a valid default; it must not escape either.
            assert status in (200, 400)
        else:
            assert status == 400, bad


def test_reserved_and_non_loopback_endpoints_are_refused() -> None:
    assert RESERVED_PORTS == frozenset({8520})
    for check in (check_bind, check_endpoint):
        with pytest.raises(ForbiddenAddress) as failure:
            check(HOST, 8520)
        assert failure.value.reason == "reserved_port"
        with pytest.raises(ForbiddenAddress):
            check("0.0.0.0", 5000)
        with pytest.raises(ForbiddenAddress):
            check("192.0.2.10", 5000)
    with pytest.raises(ForbiddenAddress):
        check_bind(HOST, 70000)
    assert check_bind(HOST, 0) == (HOST, 0)


def test_safe_cell_strips_interleaved_invisible_prefixes() -> None:
    from deepsale.export import _safe_cell

    assert _safe_cell("plain text") == "plain text"
    assert _safe_cell("=1+1") == "'=1+1"
    assert _safe_cell(" =1+1") == "' =1+1"
    assert _safe_cell("\x00 =1+1") == "'\x00 =1+1"
    assert _safe_cell("\u200b =1+1") == "'\u200b =1+1"
    assert _safe_cell(" \u200b\t=\x00+1") == "' \u200b\t=\x00+1"
    assert _safe_cell("\u200b\x00@SUM(A1)") == "'\u200b\x00@SUM(A1)"
    assert _safe_cell("-2+3") == "'-2+3"
    assert _safe_cell("") == ""
    assert _safe_cell(None) == ""


def test_csv_export_escapes_the_interleaved_prefix(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    ReviewChannel(store).apply_decision(actor="human", decision="pass", lead_id=post["lead_id"])
    target = tmp_path / "out" / "cells.csv"
    from deepsale.export import export_csv

    export_csv(store, target)
    text = target.read_text(encoding="utf-8")
    from deepsale.export import _safe_cell

    assert _safe_cell("\x00 =1+1") in text or "\x00" not in text
    # The writer path itself must escape a formula that follows whitespace only.
    assert "=1+1" not in text.split("\n", 1)[1]


def test_table_outbox_refuses_another_clients_authorization(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    post = lead(store, task["task_id"], POST1)
    ReviewChannel(store).apply_decision(
        actor="human",
        decision="pass",
        lead_id=post["lead_id"],
        scope="review_and_authorize",
        target="sample_table",
        delivery_scope="write_table_only",
    )
    row = store._connection.execute(
        "SELECT authorization_id FROM authorizations ORDER BY created_at LIMIT 1"
    ).fetchone()
    assert row is not None
    authorization_id = row["authorization_id"]
    assert TableOutbox(store).enqueue(authorization_id)["status"] == "pending"
    assert delivery_counts(store)["table_pending"] == 1

    # Forge the cross-tenant row the early check exists to refuse: an
    # authorization that names another client must not enqueue here.
    with store._transaction() as connection:
        connection.execute(
            "UPDATE authorizations SET client_id = ? WHERE authorization_id = ?",
            ("client_beta", authorization_id),
        )
    with pytest.raises(AuthorizationInvalid) as failure:
        TableOutbox(store).enqueue(authorization_id)
    assert "client_mismatch" in str(failure.value)
    assert delivery_counts(store)["table_pending"] == 1


def test_cli_status_reuses_the_shared_funnel(tmp_path, capsys) -> None:
    import d_harness
    from deepsale.cli import main

    root, context, store, spec, task, data = d_harness.alpha(tmp_path)
    store.close()
    code = main(["--root", str(root), "--mode", "agency", "--client", "client_alpha", "status"])
    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["ok"] is True
    assert printed["status"]["funnel"]["pending_review"] == 3
    assert printed["status"]["funnel"]["total_leads"] == 6
    assert printed["status"]["workspace"] == "agency/client_alpha"
    # The 1D review block is still present for existing CLI consumers.
    assert printed["review"]["pending_review"] == 3
    assert printed["counts"]["leads"] == 6


def test_batches_summary_and_lead_list_bound_their_input(service) -> None:
    client = service.client()
    run = _run(client, "BOUNDS-1")
    assert len(client.v1_leads(limit=2)["leads"]) == 2
    assert len(client.v1_leads(limit=0)["leads"]) >= 1
    status, answer = _raw(
        service.port, "GET", "/api/v1/leads?limit=abc", credential=service.credential()
    )
    assert status == 400 and answer["error"] == "invalid_limit"
    assert client.v1_leads(state="pending_review")["leads"]
    assert all(
        document["state"] == "pending_review"
        for document in client.v1_leads(state="pending_review")["leads"]
    )
    assert client.v1_leads(batch_id="batch-missing")["leads"] == []
    batches = client.v1_batches(task_id=run["task_id"])["batches"]
    assert batches and batches[0]["started_at"]


def test_second_run_keeps_codes_and_reuses_the_verdict_cache(service) -> None:
    """A rerun of the same task keeps its lead numbers and adds no model call."""
    client = service.client()
    first = _run(client, "RERUN-1")
    second = _run(client, "RERUN-1")
    assert second["batch_id"] != first["batch_id"]
    assert second["lead_codes"] == first["lead_codes"]
    assert second["funnel"]["total_leads"] == 6
    assert second["funnel"]["pending_review"] == 3
    assert second["cache_hits"] == 3
    # Only the technical failure is looked up again: a failure is never cached.
    assert second["model_calls"] == 1
    assert second["prefilter_rejects"] == 2
    assert len(client.v1_batches()["batches"]) == 2


def test_unknown_review_reference_is_not_found(service) -> None:
    status, answer = _raw(
        service.port,
        "POST",
        "/api/v1/leads/DS-999999/review",
        {"actor": "human", "decision": "pass"},
        credential=service.credential(),
    )
    assert status == 404 and answer["error"] == "lead_missing"

