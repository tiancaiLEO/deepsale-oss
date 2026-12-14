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

The same server carries the local console surface under ``/api/v1``. Those
routes reuse the 1B-1D business entry points unchanged: a batch runs through
``ingest_batch`` and ``judge_batch``, a review goes through
``ReviewChannel.apply_decision`` and an export goes through
``export.export_csv``/``export_html``. Nothing here re-implements a rule, and
nothing here calls a network, an external table or a platform.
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
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import sample, stats
from .delivery import IM_CARD, WRITE_TABLE_ONLY
from .drivers.base import SourceItem, StaticDriver
from .errors import (
    AuthorizationInvalid,
    AuthorizationRequired,
    BatchReplayConflict,
    HumanApprovalRequired,
    LedgerError,
    ReviewConflict,
    ReviewRejected,
    UnauthorizedActor,
    WorkspaceMismatch,
)
from .export import export_csv, export_html
from .generic import GenericAdapter
from .ingest import ingest_batch
from .judge import judge_batch
from .packs.base import IndustryPack, PackError
from .packs.registry import PackRegistry
from .review import REVIEW_AND_AUTHORIZE, REVIEW_ONLY, ReviewChannel
from .store import Store
from .tasks import extract_task_spec
from .workspace import (
    WorkspaceContext,
    WorkspaceError,
    require_private_entry,
)

HOST = "127.0.0.1"
RESERVED_PORTS = frozenset({8520})
MAX_BODY = 65536
AUTH_HEADER = "X-Instance-Token"
IDENTITY_HEADERS = (
    ("X-Workspace", "workspace"),
    ("X-DeepSale-Workspace", "workspace"),
    ("X-Client", "client"),
    ("X-DeepSale-Client", "client"),
)
IDENTITY_DOCUMENT_FIELDS = (
    ("workspace", "workspace"),
    ("workspace_id", "workspace"),
    ("client", "client"),
    ("client_id", "client"),
)
IDENTITY_FIELDS = ("instance_id", "workspace", "start_nonce", "pid", "port")
PROOF_DOMAIN = "deepsale-b1-proof-v1"
CHALLENGE = re.compile(r"^[0-9a-f]{16,128}$")
PROOF = re.compile(r"^[0-9a-f]{64}$")

# The local console surface. Only these routes are served; anything else is a
# 404, so the credential-bearing connection cannot be steered elsewhere.
API_PREFIX = "/api/v1"
API_READ_ROUTES = frozenset(
    (
        "/api/v1/status",
        "/api/v1/funnel",
        "/api/v1/batches",
        "/api/v1/leads",
    )
)
API_RUN_ROUTE = "/api/v1/batches/run"
API_EXPORT_ROUTE = "/api/v1/export"
API_REVIEW_ROUTE = re.compile(r"^/api/v1/leads/([^/]+)/review$")
MAX_LIMIT = 500
TOKEN_FILENAME = "instance.token"
EXPORTS_DIR = "exports"
BASENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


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


class ApiError(ServiceError):
    """One refused console request, with the HTTP status it must answer."""

    def __init__(self, status: int, code: str, detail: str = "") -> None:
        self.status = int(status)
        self.code = code
        self.detail = detail
        super().__init__("%s: %s" % (code, detail) if detail else code)


def _status_for(error) -> tuple[int, str]:
    """Map a 1B-1D refusal to an HTTP status without inventing a new one."""
    code = getattr(error, "code", None) or type(error).__name__
    if isinstance(error, ApiError):
        return error.status, error.code
    if isinstance(error, (UnauthorizedActor, WorkspaceMismatch, AuthorizationRequired)):
        return 403, code
    if isinstance(error, (ReviewConflict, BatchReplayConflict)):
        return 409, code
    if isinstance(error, (ReviewRejected, AuthorizationInvalid, HumanApprovalRequired)):
        return 409, code
    if isinstance(error, (LedgerError, WorkspaceError, PackError, ValueError, TypeError)):
        return 400, code
    return 500, code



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

    # --- 1E: the local console surface, on the same verified connection ------

    def _v1(self, method: str, path: str, payload=None) -> dict:
        """Prove the peer, then call one console route on that same connection."""
        connection = self._open()
        try:
            self._challenge(connection)
            if connection.sock is None:
                raise ServiceError("peer_closed_after_identity")
            body = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if body is not None else {}
            headers[AUTH_HEADER] = self._token
            try:
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                status = response.status
                data = response.read(MAX_BODY * 8)
            except (OSError, http.client.HTTPException):
                raise ServiceError("credential_connection_lost") from None
        finally:
            connection.close()
        try:
            answer = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise PeerRejected("answer_is_not_json", status=status) from None
        if not isinstance(answer, dict):
            raise PeerRejected("answer_is_not_an_object", status=status)
        if str(answer.get("instance_id")) != str(self._expected["instance_id"]):
            raise IdentityMismatch("answer_instance_mismatch")
        if status != 200:
            raise ApiError(status, str(answer.get("error") or "http_%d" % status), str(answer.get("detail") or ""))
        return answer

    @staticmethod
    def _query(**fields) -> str:
        pairs = []
        for name in sorted(fields):
            value = fields[name]
            if value is None:
                continue
            pairs.append("%s=%s" % (name, quote(str(value), safe="")))
        return ("?" + "&".join(pairs)) if pairs else ""

    def v1_status(self, *, task_id=None, batch_id=None) -> dict:
        return self._v1("GET", "/api/v1/status" + self._query(task_id=task_id, batch_id=batch_id))

    def v1_funnel(self, *, task_id=None, batch_id=None) -> dict:
        return self._v1("GET", "/api/v1/funnel" + self._query(task_id=task_id, batch_id=batch_id))

    def v1_batches(self, *, task_id=None) -> dict:
        return self._v1("GET", "/api/v1/batches" + self._query(task_id=task_id))

    def v1_leads(self, *, task_id=None, batch_id=None, state=None, limit=None) -> dict:
        return self._v1(
            "GET",
            "/api/v1/leads"
            + self._query(task_id=task_id, batch_id=batch_id, state=state, limit=limit),
        )

    def v1_run_batch(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/batches/run", payload)

    def v1_review(self, lead_ref, payload: dict) -> dict:
        reference = quote(str(lead_ref), safe="")
        return self._v1("POST", "/api/v1/leads/%s/review" % reference, payload)

    def v1_export(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/export", payload)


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


class _Settings:
    """What the console may replay offline: replies and optional sample input."""

    def __init__(self, replies=None, sample_input=None) -> None:
        self.replies = dict(replies) if isinstance(replies, dict) else None
        self.sample_input = dict(sample_input) if isinstance(sample_input, dict) else None


class _State:
    def __init__(
        self,
        token: str,
        identity: dict,
        *,
        context: WorkspaceContext | None = None,
        settings: _Settings | None = None,
    ) -> None:
        self.lock = threading.Lock()
        self.token = token
        self.identity = identity
        self.context = context
        self.settings = settings or _Settings()
        self.business_count = 0
        self.requests = 0
        self.api_requests = 0
        # One SQLite connection per request, serialised here: the 1B store is
        # single-threaded by construction and this is the only place 1E opens it.
        self.db_lock = threading.Lock()
        self.stopping = False

    def status(self) -> dict:
        with self.lock:
            body = {
                "business_count": self.business_count,
                "requests": self.requests,
                "api_requests": self.api_requests,
            }
        body.update(self.identity)
        body["uptime_s"] = round(time.time() - self.identity["started_at"], 3)
        return body

    def public(self) -> dict:
        """The identity every console answer carries; no port, no credential."""
        context = self.context
        return {
            "instance_id": self.identity["instance_id"],
            "workspace": context.workspace if context is not None else self.identity.get("workspace"),
            "client": context.client if context is not None else None,
            "mode": context.mode if context is not None else None,
        }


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


def _platform_adapters(observations: list) -> dict:
    """One neutral adapter per platform the batch itself declares.

    The engine names no platform: the platform is the string the driver
    reported, and a platform-specific adapter stays an optional refinement
    supplied by whoever wires that platform's driver.
    """
    platforms = set()
    for entry in observations:
        fetch = entry.get("fetch")
        platform = fetch.get("platform") if isinstance(fetch, dict) else None
        if isinstance(platform, str) and platform:
            platforms.add(platform)
    if not platforms:
        raise ApiError(400, "observation_platform_missing")
    return {platform: GenericAdapter() for platform in sorted(platforms)}


def _signals(observations: list, adapters: dict) -> list:
    signals = []
    for entry in observations:
        item = SourceItem.from_record(entry["driver_id"], entry)
        adapter = adapters.get(item.platform)
        if adapter is None:
            raise ApiError(400, "unsupported_platform", item.platform)
        signals.append(adapter.to_signal(item))
    return signals



def _text_field(value, name: str, *, limit: int = 256) -> str | None:
    """One optional caller string: trimmed, bounded, never coerced from a type."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ApiError(400, "invalid_%s" % name)
    text = value.strip()
    if not text:
        return None
    if len(text) > limit:
        raise ApiError(400, "%s_too_long" % name)
    if any(ord(character) < 32 for character in text):
        raise ApiError(400, "invalid_%s" % name)
    return text


def _check_identity_value(value, expected: str, field: str) -> None:
    if value is None:
        return
    text = value if isinstance(value, str) else str(value)
    if not text.strip():
        return
    if text != expected:
        raise ApiError(403, "%s_mismatch" % field, text)


def identity_guard(state: _State, document=None, *, headers=None, query=None) -> None:
    """A caller naming another workspace or client is refused before any write."""
    if state.context is None:
        return
    context = state.context
    if headers is not None:
        for header, field in IDENTITY_HEADERS:
            if hasattr(headers, "get_all"):
                values = headers.get_all(header) or []
            else:
                values = [headers.get(header)]
            for value in values:
                _check_identity_value(value, getattr(context, field), field)
    for source in (query, document):
        if not isinstance(source, dict):
            continue
        for name, field in IDENTITY_DOCUMENT_FIELDS:
            if name in source:
                values = source[name]
                if not isinstance(values, list):
                    values = [values]
                for value in values:
                    _check_identity_value(value, getattr(context, field), field)


def query_fields(query: str) -> dict:
    parsed = parse_qs(query or "", keep_blank_values=True)
    return {name: values[-1] for name, values in parsed.items() if values}


def _observations(document: dict) -> list:
    if not isinstance(document, dict):
        raise ApiError(400, "batch_must_be_an_object")
    observations = document.get("observations")
    if not isinstance(observations, list) or not observations:
        raise ApiError(400, "observations_required")
    if len(observations) > MAX_LIMIT:
        raise ApiError(400, "observations_too_many")
    for entry in observations:
        if not isinstance(entry, dict):
            raise ApiError(400, "observation_not_an_object")
        driver = entry.get("driver_id")
        if not isinstance(driver, str) or not driver.strip():
            raise ApiError(400, "observation_driver_missing")
    return observations


def _drivers(observations: list) -> list:
    grouped: dict = {}
    platforms: dict = {}
    for entry in observations:
        driver_id = entry["driver_id"]
        grouped.setdefault(driver_id, []).append(entry)
        fetch = entry.get("fetch")
        platform = fetch.get("platform") if isinstance(fetch, dict) else None
        if isinstance(platform, str) and platform:
            platforms[driver_id] = platform
    drivers = []
    for driver_id, records in grouped.items():
        platform = platforms.get(driver_id)
        if platform is None:
            raise ApiError(400, "observation_platform_missing", driver_id)
        drivers.append(StaticDriver(driver_id, platform, records))
    return drivers


def _task_snapshot(store, task_id: str) -> dict | None:
    """Recover one task document from the batch snapshot that froze it."""
    row = store._connection.execute(
        "SELECT snapshot_json FROM batches WHERE task_id = ? ORDER BY rowid DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    if row is None:
        return None
    try:
        snapshot = json.loads(row["snapshot_json"])
    except ValueError:
        return None
    task = snapshot.get("task") if isinstance(snapshot, dict) else None
    return dict(task) if isinstance(task, dict) else None


def resolve_task_document(state: _State, store, task, payload: dict) -> dict:
    """The task this run is for, with this instance's client stamped on it."""
    if isinstance(task, dict):
        document = dict(task)
    elif isinstance(task, str) and task.strip():
        found = _task_snapshot(store, task.strip())
        if found is None:
            raise ApiError(404, "task_unknown", task.strip())
        document = found
    elif task is None:
        document = None
    else:
        raise ApiError(400, "task_invalid")
    if document is None:
        sample_input = state.settings.sample_input or {}
        sample_task_input = sample_input.get("task")
        document = (
            dict(sample_task_input)
            if isinstance(sample_task_input, dict)
            else sample.sample_task(
                client=state.context.client,
                workspace=state.context.client,
            )
        )
    declared_client = document.get("client_id")
    if declared_client is not None and str(declared_client) != state.context.client:
        raise ApiError(403, "client_mismatch", str(declared_client))
    document["client_id"] = state.context.client
    workspace = document.get("workspace_id")
    if workspace is not None and (not isinstance(workspace, str) or not workspace.strip()):
        raise ApiError(400, "invalid_workspace_id")
    if workspace is None:
        document["workspace_id"] = state.context.client
    task_id = document.get("task_id")
    if task_id is None:
        document["task_id"] = sample.SAMPLE_TASK_ID if document.get("goal") is None else None
        task_id = document["task_id"]
    if not isinstance(task_id, str) or not task_id.strip():
        raise ApiError(400, "invalid_task_id")
    return document


def install_pack(context: WorkspaceContext, document: dict) -> Path:
    """Validate a pack and write it into this workspace's ``packs/`` once."""
    pack = IndustryPack.from_dict(document)
    registry = PackRegistry(context)
    target = context.require_owned(registry.pack_path(pack.name, pack.version))
    if target.exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    if not Path(os.path.realpath(target.parent)).is_relative_to(
        Path(os.path.realpath(context.base_dir))
    ):
        raise ApiError(400, "path_escape")
    handle = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(document, stream, ensure_ascii=False, sort_keys=True)
    except BaseException:
        try:
            Path(target).unlink()
        except OSError:
            pass
        raise
    return target


def resolve_pack(state: _State, task: dict, pack_document) -> IndustryPack:
    """The pack this run uses: an explicit definition, or one already on disk."""
    registry = PackRegistry(state.context)
    declared = task.get("pack")
    if pack_document is not None:
        if not isinstance(pack_document, dict):
            raise ApiError(400, "pack_must_be_an_object")
        pack = IndustryPack.from_dict(pack_document)
        if isinstance(declared, dict):
            if (declared.get("name"), declared.get("version")) != (pack.name, pack.version):
                raise ApiError(400, "pack_identity_mismatch")
        elif declared is not None:
            raise ApiError(400, "pack_declaration_invalid")
        task["pack"] = {"name": pack.name, "version": pack.version}
        install_pack(state.context, pack_document)
        declared = task["pack"]
    if declared is None:
        sample_input = state.settings.sample_input or {}
        sample_pack_input = sample_input.get("pack")
        if isinstance(sample_pack_input, dict):
            install_pack(state.context, sample_pack_input)
            declared = {"name": sample_pack_input.get("name"), "version": sample_pack_input.get("version")}
            task["pack"] = dict(declared)
        else:
            document = sample.sample_pack_document()
            install_pack(state.context, document)
            declared = {"name": document["name"], "version": document["version"]}
            task["pack"] = dict(declared)
    if not isinstance(declared, dict):
        raise ApiError(400, "pack_declaration_invalid")
    name = declared.get("name")
    version = declared.get("version")
    if not isinstance(name, str) or not isinstance(version, str):
        raise ApiError(400, "pack_declaration_invalid")
    try:
        return registry.load(name, version)
    except PackError as error:
        if name == sample.SAMPLE_PACK_NAME:
            install_pack(state.context, sample.sample_pack_document())
            return registry.load(sample.SAMPLE_PACK_NAME, sample.SAMPLE_PACK_VERSION)
        raise ApiError(400, getattr(error, "code", "pack_invalid"), str(error)) from None


def resolve_replies(state: _State, override) -> dict:
    """Offline judge material: the request's own map, the sample input, or the built-in sample."""
    if override is not None:
        if not isinstance(override, dict):
            raise ApiError(400, "replies_must_be_an_object")
        return dict(override)
    if state.settings.replies is not None:
        return dict(state.settings.replies)
    sample_input = state.settings.sample_input or {}
    sample_replies_input = sample_input.get("replies")
    if isinstance(sample_replies_input, dict):
        return dict(sample_replies_input)
    return sample.sample_replies()


def run_batch(state: _State, payload: dict) -> dict:
    """One batch through ingest + judge, exactly as the CLI sample runs it."""
    task_input = payload.get("task")
    batch_input = payload.get("batch")
    marker = _text_field(payload.get("marker"), "marker", limit=120)
    now = datetime.now().astimezone()
    with state.db_lock:
        store = Store.open(state.context)
        try:
            task = resolve_task_document(state, store, task_input, payload)
            store.bind_task(task["task_id"], task["workspace_id"])
            pack = resolve_pack(state, task, payload.get("pack"))
            spec = extract_task_spec(task, pack, clock=now)
            sample_input = state.settings.sample_input or {}
            if isinstance(batch_input, dict):
                batch = dict(batch_input)
            elif batch_input in (None, "", "sample"):
                sample_batch_input = sample_input.get("batch")
                batch = (
                    dict(sample_batch_input)
                    if isinstance(sample_batch_input, dict)
                    else sample.sample_batch(now=now, marker=marker)
                )
            else:
                raise ApiError(400, "batch_invalid")
            observations = _observations(batch)
            adapters = _platform_adapters(observations)
            meta = {key: value for key, value in batch.items() if key != "observations"}
            batch_id = _text_field(meta.get("batch_id"), "batch_id")
            if batch_id is None:
                batch_id = sample.sample_batch(now=now, marker=marker)["batch_id"]
                meta["batch_id"] = batch_id
            written = ingest_batch(
                store, task, meta, _drivers(observations), adapters
            )
            replies = resolve_replies(state, payload.get("replies"))
            judged = judge_batch(
                store,
                spec,
                sample.ReplayJudge(replies),
                signals=_signals(observations, adapters),
            )
            funnel = stats.funnel(store, task_id=task["task_id"], batch_id=batch_id)
            leads = stats.lead_list(
                store, task_id=task["task_id"], batch_id=batch_id, limit=MAX_LIMIT
            )
        finally:
            store.close()
    return {
        "ok": True,
        "batch_id": written["batch_id"],
        "task_id": task["task_id"],
        "pack": {"name": spec.pack_name, "version": spec.pack_version},
        "lead_codes": sorted(set((written.get("codes") or {}).values())),
        "observations": len(observations),
        "dispositions": judged.get("dispositions") or {},
        "model_calls": judged.get("model_calls"),
        "cache_hits": judged.get("cache_hits"),
        "prefilter_rejects": judged.get("prefilter_rejects"),
        "marker": marker,
        "funnel": funnel,
        "leads": leads,
    }


def _resolve_lead_reference(store, lead_ref: str, task_id: str | None) -> dict:
    reference = str(lead_ref).strip()
    document = None
    if reference.isdigit():
        document = store.lead_context(int(reference))
    elif "|" in reference:
        if task_id is None:
            raise ApiError(400, "task_required_for_object_key")
        resolved = store.resolve_lead(task_id, reference)
        if resolved is not None:
            document = store.lead_context(resolved["lead_id"])
    else:
        document = store.lead_by_code(reference)
    if document is None:
        raise ApiError(404, "lead_missing", reference)
    if task_id is not None and document["task_id"] != task_id:
        raise ApiError(409, "task_mismatch", reference)
    return document


def review_lead(state: _State, lead_ref: str, payload: dict) -> dict:
    """One human decision through the 1D channel; never an implicit send."""
    if payload.get("actor") != "human":
        # Checked before the store is opened: a non-human actor writes nothing.
        raise ApiError(403, "unauthorized_actor")
    scope = payload.get("scope")
    scope = REVIEW_ONLY if scope in (None, "") else scope
    if scope not in (REVIEW_ONLY, REVIEW_AND_AUTHORIZE):
        raise ApiError(400, "invalid_scope")
    decision = payload.get("decision")
    if decision not in ("pass", "reject"):
        raise ApiError(400, "decision_invalid")
    task_id = _text_field(payload.get("task_id"), "task_id")
    target = _text_field(payload.get("target"), "target", limit=512)
    delivery_scope = payload.get("delivery_scope")
    if delivery_scope is not None and delivery_scope not in (IM_CARD, WRITE_TABLE_ONLY):
        raise ApiError(400, "delivery_scope_invalid")
    reason_code = _text_field(payload.get("reason_code"), "reason_code", limit=64)
    reason_text = _text_field(payload.get("reason_text"), "reason_text", limit=1000)
    batch_id = _text_field(payload.get("batch_id"), "batch_id")
    content_revision = _text_field(payload.get("content_revision"), "content_revision", limit=32)
    with state.db_lock:
        store = Store.open(state.context)
        try:
            lead = _resolve_lead_reference(store, lead_ref, task_id)
            result = ReviewChannel(store).apply_decision(
                actor="human",
                decision=decision,
                scope=scope,
                lead_id=lead["lead_id"],
                code=lead["code"],
                task_id=lead["task_id"],
                content_revision=content_revision or lead["content_revision"],
                batch_id=batch_id,
                target=target,
                delivery_scope=delivery_scope,
                reason_code=reason_code,
                reason_text=reason_text,
            )
            funnel = stats.funnel(store, task_id=lead["task_id"])
            refreshed = [
                document
                for document in stats.lead_list(store, task_id=lead["task_id"], limit=MAX_LIMIT)
                if document["lead_id"] == lead["lead_id"]
            ]
        finally:
            store.close()
    return {
        "ok": True,
        "decision": result,
        "funnel": funnel,
        "lead": refreshed[0] if refreshed else None,
    }


def export_report(state: _State, payload: dict) -> dict:
    """Write CSV/HTML under this workspace's ``exports/`` only."""
    chosen_format = payload.get("format") or "both"
    if chosen_format not in ("csv", "html", "both"):
        raise ApiError(400, "format_invalid")
    basename = _text_field(payload.get("basename"), "basename", limit=64) or "pipeline-export"
    if not BASENAME.match(basename):
        raise ApiError(400, "basename_invalid")
    task_id = _text_field(payload.get("task_id"), "task_id")
    object_keys = payload.get("object_keys")
    if object_keys is not None:
        if not isinstance(object_keys, list) or not all(
            isinstance(key, str) and key for key in object_keys
        ):
            raise ApiError(400, "object_keys_invalid")
    directory = state.context.base_dir / EXPORTS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    # A directory cannot go through ``require_owned`` (that entry is a regular
    # file), so the container is checked here and every written file below is
    # checked by ``require_owned`` itself.
    base_real = Path(os.path.realpath(state.context.base_dir))
    if not Path(os.path.realpath(directory)).is_relative_to(base_real):
        raise ApiError(400, "path_escape")
    if not Path(directory).is_dir():
        raise ApiError(400, "export_directory_unavailable")
    results = []
    with state.db_lock:
        store = Store.open(state.context)
        try:
            for fmt, suffix in (("csv", ".csv"), ("html", ".html")):
                if chosen_format not in (fmt, "both"):
                    continue
                destination = state.context.require_owned(directory / (basename + suffix))
                if not Path(destination).resolve().is_relative_to(Path(directory).resolve()):
                    raise ApiError(400, "path_escape")
                if fmt == "csv":
                    result = export_csv(
                        store, destination, task_id=task_id, object_keys=object_keys
                    )
                else:
                    result = export_html(
                        store, destination, task_id=task_id, object_keys=object_keys
                    )
                results.append(
                    {
                        "format": fmt,
                        "path": str(destination),
                        "relative_path": destination.relative_to(state.context.base_dir).as_posix(),
                        "rows": result.get("rows", result.get("documents")),
                        "execution_card_delta": result.get("execution_card_delta", 0),
                    }
                )
        finally:
            store.close()
    return {"ok": True, "exports": results, "execution_card_delta": 0}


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
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _api_send(self, status: int, payload: dict) -> None:
        """A console answer always names the instance, workspace, client and mode."""
        document = dict(self._state.public())
        document.update(payload)
        self._send(status, document)

    def _authorized(self) -> bool:
        provided = self.headers.get(AUTH_HEADER) or ""
        return hmac.compare_digest(provided.encode("utf-8"), self._state.token.encode("utf-8"))

    def _read_json_body(self):
        if self.headers.get("Transfer-Encoding") is not None:
            self.close_connection = True
            return None, (400, "transfer_encoding_unsupported")
        raw_length = self.headers.get("Content-Length")
        if raw_length in (None, ""):
            length = 0
        else:
            text = str(raw_length).strip()
            try:
                length = int(text)
            except ValueError:
                self.close_connection = True
                return None, (400, "invalid_content_length")
            if length < 0:
                self.close_connection = True
                return None, (400, "invalid_content_length")
        if length > MAX_BODY:
            self.close_connection = True
            return None, (413, "body_too_large")
        if not length:
            return {}, None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, (400, "invalid_json")
        if not isinstance(payload, dict):
            return None, (400, "body_must_be_an_object")
        return payload, None

    def _count(self) -> None:
        with self._state.lock:
            self._state.requests += 1

    def _answer_error(self, error) -> None:
        status, code = _status_for(error)
        detail = str(getattr(error, "detail", "") or "")[:300]
        self._api_send(status, {"ok": False, "error": code, "detail": detail})

    def _api_get(self, path: str, query: str) -> None:
        fields = query_fields(query)
        try:
            if not self._authorized():
                raise ApiError(401, "unauthorized")
            with self._state.lock:
                self._state.api_requests += 1
            identity_guard(
                self._state,
                fields,
                headers=self.headers,
                query=parse_qs(query or "", keep_blank_values=True),
            )
            task_id = _text_field(fields.get("task_id"), "task_id")
            batch_id = _text_field(fields.get("batch_id"), "batch_id")
            if path == "/api/v1/leads":
                limit_text = fields.get("limit")
                limit = MAX_LIMIT
                if limit_text not in (None, ""):
                    if not str(limit_text).isdigit():
                        raise ApiError(400, "invalid_limit")
                    limit = max(1, min(MAX_LIMIT, int(limit_text)))
                state = _text_field(fields.get("state"), "state", limit=32)
            with self._state.db_lock:
                store = Store.open(self._state.context)
                try:
                    if path == "/api/v1/status":
                        body = {"ok": True, "status": stats.workspace_status(
                            store, task_id=task_id, batch_id=batch_id
                        )}
                    elif path == "/api/v1/funnel":
                        body = {
                            "ok": True,
                            "task_id": task_id,
                            "batch_id": batch_id,
                            "funnel": stats.funnel(store, task_id=task_id, batch_id=batch_id),
                        }
                    elif path == "/api/v1/batches":
                        body = {
                            "ok": True,
                            "task_id": task_id,
                            "batches": stats.batches_summary(store, task_id=task_id),
                        }
                    else:
                        body = {
                            "ok": True,
                            "task_id": task_id,
                            "batch_id": batch_id,
                            "state": state,
                            "leads": stats.lead_list(
                                store,
                                task_id=task_id,
                                batch_id=batch_id,
                                state=state,
                                limit=limit,
                            ),
                        }
                finally:
                    store.close()
        except Exception as error:  # one refusal, one answer; nothing is retried
            self._answer_error(error)
            return
        self._api_send(200, body)

    def _api_post(self, path: str, query: str, payload: dict) -> None:
        try:
            if not self._authorized():
                raise ApiError(401, "unauthorized")
            with self._state.lock:
                self._state.api_requests += 1
            identity_guard(
                self._state,
                payload,
                headers=self.headers,
                query=parse_qs(query or "", keep_blank_values=True),
            )
            if path == API_RUN_ROUTE:
                body = run_batch(self._state, payload)
            elif path == API_EXPORT_ROUTE:
                body = export_report(self._state, payload)
            else:
                matched = API_REVIEW_ROUTE.match(path)
                if matched is None:
                    raise ApiError(404, "unknown_path")
                body = review_lead(self._state, unquote(matched.group(1)), payload)
        except Exception as error:
            self._answer_error(error)
            return
        self._api_send(200, body)

    def do_GET(self) -> None:
        self._count()
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/identity":
            self._send(
                200,
                {name: self._state.identity[name] for name in IDENTITY_FIELDS + ("started_at",)},
            )
            return
        if path == "/status":
            if not self._authorized():
                self._send(401, {"error": "unauthorized"})
                return
            self._send(200, self._state.status())
            return
        if path in API_READ_ROUTES:
            self._api_get(path, parsed.query)
            return
        self._send(404, {"error": "unknown_path"})

    def do_POST(self) -> None:
        self._count()
        parsed = urlsplit(self.path)
        path = parsed.path
        payload, body_error = self._read_json_body()
        if body_error is not None:
            status, code = body_error
            self._send(status, {"error": code})
            return
        if path == "/challenge":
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
        if path == "/handshake":
            self._send(200, {"verified": True})
            return
        if path == "/business":
            with self._state.lock:
                self._state.business_count += 1
                count = self._state.business_count
            self._send(200, {"accepted": True, "business_count": count})
            return
        if path == "/shutdown":
            self._state.stopping = True
            self._send(200, {"stopping": True})
            return
        if path in (API_RUN_ROUTE, API_EXPORT_ROUTE) or API_REVIEW_ROUTE.match(path):
            self._api_post(path, parsed.query, payload)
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


def serve(
    context: WorkspaceContext,
    identity: dict,
    credential: str,
    *,
    stop_requested,
    settings: _Settings | None = None,
) -> int:
    """Serve this workspace until this start is asked to stop."""
    requested_port = int(identity.get("port") or 0)
    check_bind(HOST, requested_port)
    if requested_port != 0:
        raise ForbiddenAddress("dynamic_port_only")
    state = _State(credential, identity, context=context, settings=settings)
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


if __name__ == "__main__":  # pragma: no cover - exercised through the launcher
    from .launcher import serve_main

    sys.exit(serve_main())
