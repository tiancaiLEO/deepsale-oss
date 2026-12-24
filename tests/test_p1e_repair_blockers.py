"""1E targeted repair regressions: framing, identity guards and task-scoped batches.

These tests talk only to loopback services started in-process inside the test
workspace and use the real engine/store paths. Against the 1E baseline they
reproduce the three blockers (keep-alive request smuggling/malformed length,
header and identifier impersonation, cross-task batch leakage) directly.
"""

from __future__ import annotations

import http.client
import json
import socket

import pytest

from d_harness import POST1, alpha, batch, custom_task, ingest, load_spec, observation, registry_for
from deepsale.launcher import start_service
from deepsale.service import HOST
from deepsale.stats import lead_list


@pytest.fixture
def service(tmp_path):
    handle = start_service(tmp_path / "instance", mode="self-hosted", client="default")
    try:
        yield handle
    finally:
        handle.stop()


@pytest.fixture
def agency(tmp_path):
    handle = start_service(
        tmp_path / "agency",
        mode="agency",
        clients=("client_alpha", "client_beta"),
        client="client_alpha",
        init=True,
    )
    try:
        yield handle
    finally:
        handle.stop()


def _raw(port, method, path, payload=None, *, credential=None, headers=None):
    connection = http.client.HTTPConnection(HOST, port, timeout=10)
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    prepared = {"Content-Type": "application/json"} if body is not None else {}
    if credential is not None:
        prepared["X-Instance-Token"] = credential
    if headers:
        prepared.update(headers)
    try:
        connection.request(method, path, body=body, headers=prepared)
        response = connection.getresponse()
        text = response.read()
        try:
            answer = json.loads(text.decode("utf-8"))
        except ValueError:
            answer = text
        return response.status, answer
    finally:
        connection.close()


def _raw_bytes(port, method, path, body, *, credential=None):
    connection = http.client.HTTPConnection(HOST, port, timeout=10)
    headers = {"Content-Type": "application/json"}
    if credential is not None:
        headers["X-Instance-Token"] = credential
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        text = response.read()
        try:
            answer = json.loads(text.decode("utf-8"))
        except ValueError:
            answer = text
        return response.status, answer
    finally:
        connection.close()


def _exchange(port, request, timeout=3.0):
    """Send raw bytes on one socket and read until EOF or timeout."""
    sock = socket.create_connection((HOST, port), timeout=timeout)
    try:
        sock.sendall(request)
        sock.settimeout(timeout)
        chunks = []
        eof = False
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                eof = True
                break
            chunks.append(chunk)
        return b"".join(chunks), eof
    finally:
        sock.close()


def _json_body(raw):
    _, _, body = raw.partition(b"\r\n\r\n")
    marker = body.find(b"HTTP/1.1 ")
    if marker != -1:
        body = body[:marker]
    return json.loads(body.decode("utf-8").strip())


def test_malformed_content_length_is_refused_without_crashing(service) -> None:
    for value in ("abc", "-1", "1.5"):
        request = (
                "POST /api/v1/export HTTP/1.1\r\n"
                "Host: 127.0.0.1:%d\r\n"
                "Content-Type: application/json\r\n"
                "Content-Length: %s\r\n"
                "\r\n"
            )
        request = (request % (service.port, value)).encode("ascii")
        raw, eof = _exchange(service.port, request)
        assert raw.startswith(b"HTTP/1.1 400"), (value, raw[:200])
        assert _json_body(raw)["error"] == "invalid_content_length", value
        assert b"Connection: close" in raw.split(b"\r\n\r\n", 1)[0], value
        assert eof is True, value
    status, answer = _raw(service.port, "GET", "/api/v1/status", credential=service.credential())
    assert status == 200 and answer["ok"] is True


def test_transfer_encoding_chunked_is_refused_and_closed(service) -> None:
    request = (
            "POST /api/v1/export HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n"
            "Transfer-Encoding: chunked\r\n"
            "Content-Type: application/json\r\n"
            "\r\n"
            "2\r\n{}\r\n0\r\n\r\n"
        ) % service.port
    raw, eof = _exchange(service.port, request.encode("ascii"))
    assert raw.startswith(b"HTTP/1.1 400"), raw[:200]
    assert raw.count(b"HTTP/1.1 ") == 1, raw[:400]
    assert eof is True
    status, answer = _raw(service.port, "GET", "/api/v1/status", credential=service.credential())
    assert status == 200 and answer["ok"] is True


def test_oversized_content_length_cannot_smuggle_a_keepalive_request(service) -> None:
    credentials = service.credential()
    request = (
        (
            "POST /api/v1/export HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n"
            "Content-Type: application/json\r\n"
            "X-Instance-Token: %s\r\n"
            "Content-Length: 70000\r\n"
            "Connection: keep-alive\r\n"
            "\r\n"
            "GET /identity HTTP/1.1\r\n"
            "Host: 127.0.0.1\r\n"
            "\r\n"
        )
        % (service.port, credentials)
    ).encode("utf-8")
    raw, eof = _exchange(service.port, request)
    assert raw.startswith(b"HTTP/1.1 413"), raw[:300]
    assert raw.count(b"HTTP/1.1 ") == 1, raw
    assert b"start_nonce" not in raw, raw
    assert _json_body(raw)["error"] == "body_too_large"
    assert eof is True
    status, answer = _raw(service.port, "GET", "/api/v1/status", credential=credentials)
    assert status == 200 and answer["ok"] is True


def test_invalid_json_and_non_objects_are_400_not_413(service) -> None:
    for body, expected in (
        (b"{not json", "invalid_json"),
        (b"[1, 2, 3]", "body_must_be_an_object"),
        (b'"text"', "body_must_be_an_object"),
    ):
        status, answer = _raw_bytes(
            service.port, "POST", "/api/v1/export", body, credential=service.credential()
        )
        assert status == 400, (body, status, answer)
        assert answer["error"] == expected
    status, answer = _raw(service.port, "GET", "/api/v1/status", credential=service.credential())
    assert status == 200 and answer["ok"] is True


def test_identity_headers_query_aliases_and_export_body_are_refused(agency) -> None:
    context = agency.context
    port = agency.port
    credential = agency.credential()
    assert context.workspace == "agency/client_alpha"
    assert context.client == "client_alpha"

    for header, value, code in (
        ("X-Workspace", "agency/client_beta", "workspace_mismatch"),
        ("X-DeepSale-Workspace", "agency/client_beta", "workspace_mismatch"),
        ("X-Client", "client_beta", "client_mismatch"),
        ("X-DeepSale-Client", "client_beta", "client_mismatch"),
    ):
        status, answer = _raw(
            port, "GET", "/api/v1/status", credential=credential, headers={header: value}
        )
        assert status == 403, (header, status, answer)
        assert answer["error"] == code, (header, answer)

    for query, code in (
        ("workspace=agency%2Fclient_beta", "workspace_mismatch"),
        ("workspace_id=agency%2Fclient_beta", "workspace_mismatch"),
        ("client=client_beta", "client_mismatch"),
        ("client_id=client_beta", "client_mismatch"),
    ):
        status, answer = _raw(port, "GET", "/api/v1/status?" + query, credential=credential)
        assert status == 403, (query, status, answer)
        assert answer["error"] == code, (query, answer)

    exports = context.base_dir / "exports"
    before = sorted(path.name for path in exports.glob("*")) if exports.is_dir() else []
    for payload, code in (
        (
            {"format": "both", "basename": "smuggled-client", "client_id": "client_beta"},
            "client_mismatch",
        ),
        (
            {"format": "both", "basename": "smuggled-workspace", "workspace_id": "agency/client_beta"},
            "workspace_mismatch",
        ),
    ):
        status, answer = _raw(port, "POST", "/api/v1/export", payload, credential=credential)
        assert status == 403, (payload, status, answer)
        assert answer["error"] == code, (payload, answer)
    after = sorted(path.name for path in exports.glob("*")) if exports.is_dir() else []
    assert after == before
    assert not (exports / "smuggled-client.csv").exists()
    assert not (exports / "smuggled-workspace.html").exists()

    # The exact matching declarations are still accepted.
    status, answer = _raw(
        port,
        "GET",
        "/api/v1/status",
        credential=credential,
        headers={
            "X-Workspace": context.workspace,
            "X-DeepSale-Workspace": context.workspace,
            "X-Client": context.client,
            "X-DeepSale-Client": context.client,
        },
    )
    assert status == 200 and answer["ok"] is True


def test_review_identity_aliases_and_headers_are_refused_before_any_write(agency) -> None:
    port = agency.port
    credential = agency.credential()
    client = agency.client()
    run = client.v1_run_batch({"marker": "IDENTITY-GUARD"})
    target = next(lead for lead in run["leads"] if lead["state"] == "pending_review")

    for payload, headers, code in (
        (
            {"actor": "human", "decision": "pass", "client_id": "client_beta"},
            None,
            "client_mismatch",
        ),
        (
            {"actor": "human", "decision": "pass", "workspace_id": "agency/client_beta"},
            None,
            "workspace_mismatch",
        ),
        (
            {"actor": "human", "decision": "pass"},
            {"X-Client": "client_beta"},
            "client_mismatch",
        ),
        (
            {"actor": "human", "decision": "pass"},
            {"X-DeepSale-Workspace": "agency/client_beta"},
            "workspace_mismatch",
        ),
    ):
        status, answer = _raw(
            port,
            "POST",
            "/api/v1/leads/%s/review" % target["lead_code"],
            payload,
            credential=credential,
            headers=headers,
        )
        assert status == 403, (payload, headers, status, answer)
        assert answer["error"] == code, (payload, headers, answer)

    funnel = client.v1_status()["status"]["funnel"]
    assert funnel["pending_review"] == 3
    assert funnel["approved"] == 0
    assert funnel["rejected_human"] == 0
    leads = {document["lead_code"]: document for document in client.v1_leads()["leads"]}
    assert leads[target["lead_code"]]["state"] == "pending_review"
    assert leads[target["lead_code"]]["decision"] is None


def test_batches_for_a_lead_never_mix_another_task(tmp_path) -> None:
    root, context, store, spec, task, data = alpha(tmp_path)
    other = custom_task(task_id="task-other", workspace_id="alpha", client_id="client_alpha")
    store.bind_task(other["task_id"], other["workspace_id"])
    pack = registry_for(context).load("design", "0.1.0")
    load_spec(other, pack)
    other_batch = batch(
        "batch-other-0001",
        [
            observation(
                "obs-other-different-source",
                "SRC-POST-0005",
                "A second task observes its own source and asks for packaging design help.",
                driver_id="sim-xhs-a",
            )
        ],
    )
    ingest(store, other, other_batch)
    try:
        first = next(
            document
            for document in lead_list(store, task_id=task["task_id"])
            if document["object_key"] == POST1
        )
        assert first["batches"] == ["batch-alpha-0001"]
        other_documents = lead_list(store, task_id=other["task_id"])
        assert other_documents
        assert all("batch-other-0001" in document["batches"] for document in other_documents)
        assert all("batch-alpha-0001" not in document["batches"] for document in other_documents)
    finally:
        store.close()
