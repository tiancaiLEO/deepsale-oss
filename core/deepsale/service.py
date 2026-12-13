"""Loopback-only transport for one workspace instance.

The service binds 127.0.0.1 on a dynamically assigned port, publishes its public
identity into the workspace, and answers only a few endpoints. Every business,
status and shutdown call is preceded, on the same connection, by a full identity
comparison, so a credential is never sent to a peer that has not proved it is
this exact start of this exact workspace. A mis-directed peer therefore only
ever sees the public identity probe.

Clients use ``http.client`` directly: no environment proxy is consulted and a
redirect is never followed, because the peer is this workspace's own service or
it is the wrong service.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from .workspace import WorkspaceContext, WorkspaceError, require_private_entry

HOST = "127.0.0.1"
RESERVED_PORTS = frozenset({8520})
MAX_BODY = 65536
AUTH_HEADER = "X-Instance-Token"
IDENTITY_FIELDS = ("instance_id", "workspace", "start_nonce", "pid", "port")
PROOF_DOMAIN = "deepsale-b1-proof-v1"
CHALLENGE = re.compile(r"^[0-9a-f]{16,128}$")
PROOF = re.compile(r"^[0-9a-f]{64}$")


class ServiceError(RuntimeError):
    code = "service_error"


class ForbiddenAddress(ServiceError):
    code = "forbidden_address"

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__("%s: %s" % (reason, detail) if detail else reason)


class PeerRejected(ServiceError):
    code = "peer_rejected"

    def __init__(self, reason: str, status: int | None = None) -> None:
        self.reason = reason
        self.status = status
        super().__init__("%s (%s)" % (reason, status) if status else reason)


class IdentityMismatch(ServiceError):
    code = "identity_mismatch"


def check_bind(host, port: int) -> tuple[str, int]:
    """The service may only listen on the literal loopback address."""
    if str(host) != HOST:
        raise ForbiddenAddress("bind_not_loopback", str(host))
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ForbiddenAddress("bind_port_out_of_range")
    if port in RESERVED_PORTS:
        raise ForbiddenAddress("reserved_port", str(port))
    return HOST, port


def check_endpoint(host, port: int) -> tuple[str, int]:
    """A client target must be loopback, explicit and never a reserved port."""
    if str(host) != HOST:
        raise ForbiddenAddress("endpoint_not_loopback", str(host))
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ForbiddenAddress("endpoint_port_out_of_range")
    if port in RESERVED_PORTS:
        raise ForbiddenAddress("reserved_port", str(port))
    return HOST, port


def proof_for(credential: str, identity: dict, challenge: str) -> str:
    """HMAC-SHA256 over the expected identity fields and the live challenge."""
    message = "|".join(
        (
            PROOF_DOMAIN,
            str(identity["instance_id"]),
            str(identity["workspace"]),
            str(identity["start_nonce"]),
            str(identity["pid"]),
            str(identity["port"]),
            str(challenge),
        )
    )
    return hmac.new(credential.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def _scratch_name(path: Path) -> str:
    """A short, random, same-directory scratch name (16 hex characters)."""
    del path
    return "%s.tmp" % secrets.token_hex(8)


def write_json(path: Path, payload: dict) -> None:
    """Atomically write one workspace record through an exclusive random temp."""
    path = Path(path)
    require_private_entry(path)
    scratch = None
    handle = None
    for _ in range(10):
        candidate = path.with_name(_scratch_name(path))
        try:
            handle = os.open(str(candidate), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        scratch = candidate
        break
    if handle is None or scratch is None:
        raise ServiceError("scratch_name_exhausted")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True)
        for attempt in range(10):
            try:
                os.replace(scratch, path)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.01)
    except BaseException:
        try:
            scratch.unlink()
        except OSError:
            pass
        raise


def read_json(path: Path):
    """Read one workspace record, refusing a linked or shared entry."""
    path = require_private_entry(Path(path))
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError):
        return None
    except ValueError:
        return None


class InstanceClient:
    """Direct loopback client bound to one complete expected instance identity."""

    def __init__(self, host, port, expected: dict, token: str, *, timeout: float = 15.0) -> None:
        self._host, self._port = check_endpoint(host, port)
        self._timeout = float(timeout)
        self._expected: dict = {}
        if not isinstance(expected, dict):
            raise IdentityMismatch("expected_identity_missing")
        values = {}
        for name in IDENTITY_FIELDS:
            value = expected.get(name)
            if value is None or (isinstance(value, str) and not value.strip()):
                raise IdentityMismatch("expected_identity_incomplete", name)
            values[name] = value
        try:
            expected_port = int(values["port"])
        except (TypeError, ValueError):
            raise IdentityMismatch("expected_port_invalid") from None
        if expected_port != self._port:
            raise IdentityMismatch("expected_port_mismatch")
        self._expected = values
        self._token = str(token)

    def __repr__(self) -> str:
        return "<InstanceClient %s:%d instance=%r>" % (
            self._host,
            self._port,
            self._expected.get("instance_id"),
        )

    def _open(self) -> http.client.HTTPConnection:
        connection = http.client.HTTPConnection(self._host, self._port, timeout=self._timeout)
        connection.connect()
        # A credential may only travel on the connection whose identity was just
        # checked. Never let http.client reopen silently.
        connection.auto_open = 0
        return connection

    def _request(self, connection, method: str, path: str, payload=None, *, token: bool) -> dict:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if token:
            headers[AUTH_HEADER] = self._token
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        status = response.status
        data = response.read(MAX_BODY * 4)
        if status != 200:
            raise PeerRejected("http_%d" % status, status=status)
        try:
            answer = json.loads(data.decode("utf-8"))
        except ValueError:
            raise PeerRejected("answer_is_not_json", status=status) from None
        if not isinstance(answer, dict):
            raise PeerRejected("answer_is_not_an_object", status=status)
        return answer

    def _check_identity(self, peer: dict) -> None:
        for name in IDENTITY_FIELDS:
            if name not in peer:
                raise PeerRejected("identity_incomplete", status=200)
            if str(peer[name]) != str(self._expected[name]):
                raise IdentityMismatch("peer_%s_mismatch" % name)

    def _challenge(self, connection) -> dict:
        """Prove the peer holds this start's secret before anything is sent.

        The peer must echo the fresh random challenge and return an HMAC-SHA256
        over this expected identity and that challenge. A public identity echo is
        not enough, and an old challenge cannot be replayed.
        """
        nonce = secrets.token_hex(16)
        try:
            peer = self._request(connection, "POST", "/challenge", {"challenge": nonce}, token=False)
        except (OSError, http.client.HTTPException):
            raise ServiceError("proof_exchange_failed") from None
        self._check_identity(peer)
        if peer.get("challenge") != nonce:
            raise ServiceError("challenge_mismatch")
        proof = peer.get("proof")
        if not isinstance(proof, str) or not proof:
            raise ServiceError("proof_missing")
        if not PROOF.match(proof):
            raise ServiceError("proof_malformed")
        if not hmac.compare_digest(proof, proof_for(self._token, self._expected, nonce)):
            raise ServiceError("proof_invalid")
        return peer

    def _send_verified(self, connection, method: str, path: str, payload: dict) -> dict:
        """Send a credentialed request on the very connection just verified."""
        if connection.sock is None:
            raise ServiceError("peer_closed_after_identity")
        try:
            return self._request(connection, method, path, payload, token=True)
        except (OSError, http.client.HTTPException):
            raise ServiceError("credential_connection_lost") from None

    def _call(self, method: str, path: str, payload: dict) -> dict:
        """Prove, then send the credential, both on the same connection."""
        connection = self._open()
        try:
            self._challenge(connection)
            answer = self._send_verified(connection, method, path, payload)
        finally:
            connection.close()
        if str(answer.get("instance_id")) != str(self._expected["instance_id"]):
            raise IdentityMismatch("answer_instance_mismatch")
        return answer

    def identity(self) -> dict:
        connection = self._open()
        try:
            peer = self._request(connection, "GET", "/identity", token=False)
        except (OSError, http.client.HTTPException):
            raise ServiceError("identity_exchange_failed") from None
        finally:
            connection.close()
        self._check_identity(peer)
        return peer

    def handshake(self) -> dict:
        connection = self._open()
        try:
            peer = self._challenge(connection)
            answer = self._send_verified(connection, "POST", "/handshake", {})
        finally:
            connection.close()
        if answer.get("verified") is not True:
            raise PeerRejected("handshake_not_verified")
        return {"verified": True, "peer": peer}

    def business(self, sequence: int) -> dict:
        return self._call("POST", "/business", {"seq": int(sequence)})

    def stats(self) -> dict:
        return self._call("GET", "/status", {})

    def stop(self) -> dict:
        return self._call("POST", "/shutdown", {})


def probe_identity(host, port: int, *, timeout: float = 5.0) -> dict:
    """Read the public identity of a loopback peer, refusing anything else first."""
    target_host, target_port = check_endpoint(host, port)
    connection = http.client.HTTPConnection(target_host, target_port, timeout=timeout)
    try:
        connection.request("GET", "/identity")
        response = connection.getresponse()
        status = response.status
        data = response.read(MAX_BODY)
    finally:
        connection.close()
    if status != 200:
        raise PeerRejected("http_%d" % status, status=status)
    try:
        peer = json.loads(data.decode("utf-8"))
    except ValueError:
        raise PeerRejected("identity_not_json", status=status) from None
    if not isinstance(peer, dict):
        raise PeerRejected("identity_not_an_object", status=status)
    for name in ("instance_id", "workspace", "start_nonce"):
        if name not in peer:
            raise PeerRejected("identity_incomplete", status=status)
    return peer


class _State:
    def __init__(self, token: str, identity: dict) -> None:
        self.lock = threading.Lock()
        self.token = token
        self.identity = identity
        self.business_count = 0
        self.requests = 0
        self.stopping = False

    def status(self) -> dict:
        with self.lock:
            body = {"business_count": self.business_count, "requests": self.requests}
        body.update(self.identity)
        body["uptime_s"] = round(time.time() - self.identity["started_at"], 3)
        return body


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 8

    def server_bind(self) -> None:
        """Bind, then check the dynamic allocation, then (only then) listen."""
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        try:
            check_bind(*self.server_address)
            if int(self.server_address[1]) == 0:
                raise ForbiddenAddress("allocated_port_invalid")
        except BaseException:
            self.server_close()
            raise
        self.server_name = HOST
        self.server_port = int(self.server_address[1])


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "deepsale-b1"
    sys_version = ""

    def log_message(self, *args) -> None:
        pass

    def log_error(self, *args) -> None:
        pass

    @property
    def _state(self) -> _State:
        return self.server.state

    def _send(self, status: int, payload: dict) -> None:
        document = {"instance_id": self._state.identity["instance_id"]}
        document.update(payload)
        data = json.dumps(document, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        provided = self.headers.get(AUTH_HEADER) or ""
        return hmac.compare_digest(provided.encode("utf-8"), self._state.token.encode("utf-8"))

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > MAX_BODY:
            return None
        if not length:
            return {}
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    def _count(self) -> None:
        with self._state.lock:
            self._state.requests += 1

    def do_GET(self) -> None:
        self._count()
        if self.path == "/identity":
            self._send(
                200,
                {name: self._state.identity[name] for name in IDENTITY_FIELDS + ("started_at",)},
            )
            return
        if self.path == "/status":
            if not self._authorized():
                self._send(401, {"error": "unauthorized"})
                return
            self._send(200, self._state.status())
            return
        self._send(404, {"error": "unknown_path"})

    def do_POST(self) -> None:
        self._count()
        payload = self._read_json_body()
        if payload is None:
            self._send(413, {"error": "body_rejected"})
            return
        if self.path == "/challenge":
            challenge = payload.get("challenge")
            if not isinstance(challenge, str) or not CHALLENGE.match(challenge):
                self._send(400, {"error": "challenge_rejected"})
                return
            answer = {name: self._state.identity[name] for name in IDENTITY_FIELDS + ("started_at",)}
            answer["challenge"] = challenge
            answer["proof"] = proof_for(self._state.token, self._state.identity, challenge)
            self._send(200, answer)
            return
        if not self._authorized():
            self._send(401, {"error": "unauthorized"})
            return
        if self.path == "/handshake":
            self._send(200, {"verified": True})
            return
        if self.path == "/business":
            with self._state.lock:
                self._state.business_count += 1
                count = self._state.business_count
            self._send(200, {"accepted": True, "business_count": count})
            return
        if self.path == "/shutdown":
            self._state.stopping = True
            self._send(200, {"stopping": True})
            return
        self._send(404, {"error": "unknown_path"})


def _watch_for_stop(server: _Server, state: _State, context: WorkspaceContext, stop_requested) -> None:
    nonce = str(state.identity["start_nonce"])
    while True:
        if state.stopping or stop_requested.is_set():
            server.shutdown()
            return
        try:
            if context.stop_path.exists():
                flag = read_json(context.stop_path)
                if isinstance(flag, dict) and str(flag.get("start_nonce")) == nonce:
                    server.shutdown()
                    return
        except WorkspaceError:
            pass
        time.sleep(0.05)


def serve(context: WorkspaceContext, identity: dict, credential: str, *, stop_requested) -> int:
    """Serve this workspace until this start is asked to stop."""
    requested_port = int(identity.get("port") or 0)
    check_bind(HOST, requested_port)
    if requested_port != 0:
        raise ForbiddenAddress("dynamic_port_only")
    state = _State(credential, identity)
    server = _Server((HOST, requested_port), _Handler)
    server.state = state
    identity["port"] = server.server_address[1]
    write_json(context.service_path, identity)
    threading.Thread(
        target=_watch_for_stop,
        args=(server, state, context, stop_requested),
        daemon=True,
    ).start()
    try:
        server.serve_forever(0.05)
    finally:
        server.server_close()
    return 0
