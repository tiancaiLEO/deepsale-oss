"""B1 attestation: the peer must prove it holds this start's secret.

A public identity can be echoed by any old process, so the client sends a fresh
random challenge and requires an HMAC-SHA256 proof bound to the expected
identity and that challenge. The credential is only sent after the proof checks
out, on the same connection, and never after a reconnect.

The bind check is exercised with an in-memory socket double: the number in the
counterexample is never bound, probed or connected to.
"""

from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path

import pytest

import b1_harness as H
from deepsale import runtime as R
from deepsale import service as S
from deepsale import workspace as W

SELF = W.SELF_HOSTED
HOST = "127.0.0.1"


def new_instance(root: Path, *, instance_id: str):
    return R.start_instance(root=root, mode=SELF, client="default", instance_id=instance_id, timeout=25.0)


class _AllocatedSocket:
    """In-memory result of a dynamic bind; nothing touches the network."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.bound: tuple | None = None
        self.closed = False
        self.listened = False

    def bind(self, address) -> None:
        self.bound = address

    def getsockname(self):
        return (HOST, self.port)

    def listen(self, backlog) -> None:
        self.listened = True

    def close(self) -> None:
        self.closed = True


def _server_with(socket_double) -> S._Server:
    server = S._Server.__new__(S._Server)
    server.socket = socket_double
    server.server_address = (HOST, 0)
    return server


def test_allocated_reserved_port_is_refused_before_listen() -> None:
    double = _AllocatedSocket(8520)
    server = _server_with(double)
    with pytest.raises(S.ForbiddenAddress) as refused:
        server.server_bind()
    assert double.closed is True
    assert double.listened is False
    assert double.bound == (HOST, 0)
    H.record(
        "bind_guard",
        {
            "allocated_port": 8520,
            "reason": refused.value.reason,
            "socket_closed": double.closed,
            "listen_called": double.listened,
            "bounded_address": list(double.bound),
        },
    )


def test_allocated_ephemeral_port_is_accepted_then_listened() -> None:
    double = _AllocatedSocket(49152)
    server = _server_with(double)
    server.server_bind()
    assert double.listened is False
    server.server_activate()
    assert double.listened is True
    H.record(
        "bind_accept",
        {"allocated_port": 49152, "listen_called_after_activate": double.listened, "socket_closed": double.closed},
    )


def test_serve_refuses_a_pinned_reserved_port_without_publishing(tmp_path: Path) -> None:
    context = W.WorkspaceContext.open(tmp_path / "pinned", mode=SELF)
    identity = {
        "instance_id": "b1-pinned",
        "workspace": context.workspace,
        "start_nonce": "f" * 16,
        "pid": 0,
        "port": 8520,
        "started_at": 0.0,
    }
    with pytest.raises(S.ForbiddenAddress) as refused:
        S.serve(context, identity, "fictional-credential", stop_requested=threading.Event())
    assert not context.service_path.exists()
    H.record(
        "serve_refuses_pinned_port",
        {"reason": refused.value.reason, "ready_file_written": context.service_path.exists()},
    )


def _peer(scripts: Path, state: Path, mode: str, secret: str | None = None):
    script = H.write_script(scripts, "proof_peer.py", H.PROOF_PEER)
    proc = H.spawn(script, mode, state, H.CORE_DIR, cwd=state.parent)
    if secret is not None:
        proc.stdin.write(secret + "\n")
        proc.stdin.flush()
    ready = H.wait_until(lambda: H.read_json(state / "ready.json"))
    identity = H.read_json(state / "identity.json")
    return proc, int(ready["port"]), identity


@pytest.mark.parametrize(
    "mode,error_name,reason",
    [
        ("no_proof", "ServiceError", "proof_missing"),
        ("malformed_proof", "ServiceError", "proof_malformed"),
        ("wrong_secret", "ServiceError", "proof_invalid"),
        ("replay", "ServiceError", "challenge_mismatch"),
        ("wrong_identity", "IdentityMismatch", "peer_instance_id_mismatch"),
        ("drop", "ServiceError", "proof_exchange_failed"),
    ],
)
def test_peer_without_the_secret_never_receives_a_credential(
    scripts: Path, tmp_path: Path, mode: str, error_name: str, reason: str
) -> None:
    state = tmp_path / ("peer-" + mode)
    proc, port, identity = _peer(scripts, state, mode)
    try:
        client = S.InstanceClient(HOST, port, identity, "fictional-credential")
        with pytest.raises(S.ServiceError) as refused:
            client.handshake()
        rows = (state / "requests.txt").read_text(encoding="utf-8").splitlines()
        assert rows == ["POST /challenge auth=0"], rows
        assert type(refused.value).__name__ == error_name
        assert reason in str(refused.value)
        H.record(
            "attestation_" + mode,
            {
                "mode": mode,
                "error": type(refused.value).__name__,
                "message": str(refused.value),
                "requests": rows,
                "credential_requests": sum(1 for row in rows if row.endswith("auth=1")),
                "business_requests": 0,
            },
        )
    finally:
        if proc.poll() is None:
            H.finish(proc, "stop")


def test_verified_peer_that_closes_is_never_reconnected(scripts: Path, tmp_path: Path) -> None:
    state = tmp_path / "peer-halfclose"
    secret = "fictional-live-credential"
    proc, port, identity = _peer(scripts, state, "halfclose", secret)
    try:
        client = S.InstanceClient(HOST, port, identity, secret)
        errors = []
        for call in (lambda: client.business(101), client.stats, client.stop, client.handshake):
            with pytest.raises(S.ServiceError) as error:
                call()
            errors.append([type(error.value).__name__, str(error.value)])
        rows = (state / "requests.txt").read_text(encoding="utf-8").splitlines()
        assert len(rows) == 4, rows
        assert all(row == "POST /challenge auth=0" for row in rows), rows
        H.record(
            "attestation_halfclose",
            {
                "calls": 4,
                "errors": errors,
                "requests": rows,
                "credential_requests": sum(1 for row in rows if row.endswith("auth=1")),
            },
        )
    finally:
        if proc.poll() is None:
            H.finish(proc, "stop")


def test_server_still_rejects_a_bad_credential(legacy, tmp_path: Path) -> None:
    instance = new_instance(tmp_path / "server-401", instance_id="b1-401")
    try:
        session = H.read_json(instance.context.session_path)
        connection = http.client.HTTPConnection(HOST, instance.port, timeout=10)
        try:
            connection.request("GET", "/status", headers={S.AUTH_HEADER: "fictional-wrong-credential"})
            response = connection.getresponse()
            bad_status = response.status
            response.read()
        finally:
            connection.close()
        connection = http.client.HTTPConnection(HOST, instance.port, timeout=10)
        try:
            connection.request("GET", "/status", headers={S.AUTH_HEADER: session["token"]})
            response = connection.getresponse()
            good_status = response.status
            body = json.loads(response.read().decode("utf-8"))
        finally:
            connection.close()
        assert bad_status == 401
        assert good_status == 200
        assert body["instance_id"] == "b1-401"
        assert body["business_count"] == 0
        H.record(
            "server_401",
            {
                "bad_credential_status": bad_status,
                "good_credential_status": good_status,
                "business_count": body["business_count"],
            },
        )
    finally:
        assert instance.stop() == 0


def test_identity_call_still_rejects_a_wrong_instance(legacy, tmp_path: Path) -> None:
    instance = new_instance(tmp_path / "identity-check", instance_id="b1-identity")
    try:
        wrong = dict(instance.expected_identity())
        wrong["instance_id"] = "b1-somebody-else"
        with pytest.raises(S.IdentityMismatch) as refused:
            S.InstanceClient(HOST, instance.port, wrong, "fictional-credential").identity()
        assert "peer_instance_id_mismatch" in str(refused.value)
        H.record(
            "identity_rejection",
            {"error": type(refused.value).__name__, "message": str(refused.value)},
        )
    finally:
        assert instance.stop() == 0


def test_public_identity_carries_no_proof(legacy, tmp_path: Path) -> None:
    instance = new_instance(tmp_path / "public-identity", instance_id="b1-public")
    try:
        peer = S.probe_identity(HOST, instance.port)
        assert "proof" not in peer and "token" not in peer
        H.record(
            "public_identity",
            {
                "fields": sorted(peer),
                "has_proof": "proof" in peer,
                "has_credential": "token" in peer,
            },
        )
    finally:
        assert instance.stop() == 0
