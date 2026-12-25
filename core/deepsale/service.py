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
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import rejudge as rejudge_module
from . import runs as runs_module
from . import drivers as drivers_module
from . import card_copy
from . import query_planner
from . import scheduler as scheduler_module
from . import sample, stats
from . import source_runs
from .env_guard import EnvironmentGuard
from .delivery import (
    IM_CARD,
    WRITE_TABLE_ONLY,
    authorize_delivery,
    execute_delivery,
    revision_label,
    revoke_authorization,
)
from .drivers.base import SourceItem, StaticDriver
from .errors import (
    AuthorizationInvalid,
    AuthorizationRequired,
    BatchReplayConflict,
    DeliveryRefused,
    FeedbackInvalid,
    HumanApprovalRequired,
    JudgmentProtected,
    LedgerError,
    ReviewConflict,
    ReviewRejected,
    UnauthorizedActor,
    WorkspaceMismatch,
)
from .export import export_csv, export_html
from .feedback import record_feedback
from .feedback_profile import (
    FeedbackCalibrationDenied,
    FeedbackCalibrationError,
    apply_feedback_calibration,
    apply_onboarding_preferences,
    build_feedback_profile,
    build_onboarding_preferences,
    load_feedback_override,
)
from .gates import EgressGate, GateError, RiskGuard
from .generic import GenericAdapter
from .ingest import ingest_batch
from .judge import judge_batch
from .llm_judge import (
    LLMConfigError,
    LLMJudgeConfig,
    build_judge_client_from_workspace,
    probe_connectivity,
)
from .models import validate_identifier
from .packs.base import IndustryPack, PackError, PackNotFound
from .packs.registry import REPO_PACKS_DIR, PackRegistry, discover_packs
from .review import REVIEW_AND_AUTHORIZE, REVIEW_ONLY, ReviewChannel
from .sinks import SimulatedIMCardSink
from .sinks import config as sinks_config
from .sinks.feishu import (
    FeishuCardSink,
    build_feishu_card,
    list_bot_chats,
    patch_card_message,
    send_test_card,
)
from .sinks.wecom import (
    WeComAppSink,
    WeComWebhookSink,
    send_test_message as send_wecom_test_message,
)
from .feishu_ws import FeishuWSConfigError, FeishuWSManager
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
        "/api/v1/packs",
        "/api/v1/workspace",
        "/api/v1/readiness",
        "/api/v1/runs",
        "/api/v1/rejudge/queue",
        "/api/v1/deliveries",
        "/api/v1/query-plan",
        "/api/v1/settings/sinks",
        "/api/v1/sinks/feishu/chats",
        "/api/v1/schedules",
    )
)
API_RUN_ROUTE = "/api/v1/batches/run"
API_EXPORT_ROUTE = "/api/v1/export"
API_REVIEW_ROUTE = re.compile(r"^/api/v1/leads/([^/]+)/review$")
API_RUN_START_ROUTE = "/api/v1/runs"
API_RUN_STOP_ROUTE = re.compile(r"^/api/v1/runs/([^/]+)/stop$")
API_RUN_DETAIL_ROUTE = re.compile(r"^/api/v1/runs/([^/]+)$")
API_REJUDGE_RUN_ROUTE = "/api/v1/rejudge/run"
API_DELIVERY_AUTHORIZE_ROUTE = "/api/v1/deliveries/authorize"
API_DELIVERY_ACTION_ROUTE = re.compile(
    r"^/api/v1/deliveries/([^/]+)/(execute|cancel|feedback)$"
)
API_PREFERENCES_ROUTE = re.compile(r"^/api/v1/packs/([^/]+)/preferences$")
API_SUGGESTIONS_ROUTE = re.compile(r"^/api/v1/packs/([^/]+)/suggestions$")
API_SUGGESTIONS_CONFIRM_ROUTE = re.compile(
    r"^/api/v1/packs/([^/]+)/suggestions/confirm$"
)
API_RISK_RESUME_ROUTE = "/api/v1/risk/resume"
API_SETTINGS_TEST_LLM_ROUTE = "/api/v1/settings/test-llm"
API_SETTINGS_SOURCES_ROUTE = "/api/v1/settings/sources"
API_SETTINGS_SINKS_ROUTE = "/api/v1/settings/sinks"
API_SINKS_FEISHU_CHATS_ROUTE = "/api/v1/sinks/feishu/chats"
API_SINKS_FEISHU_WS_ROUTE = "/api/v1/sinks/feishu/ws"
API_SINKS_TEST_ROUTE = "/api/v1/sinks/test"
API_SCHEDULES_ROUTE = "/api/v1/schedules"
API_SCHEDULE_DETAIL_ROUTE = re.compile(r"^/api/v1/schedules/([^/]+)$")
API_SCHEDULE_TRIGGER_ROUTE = re.compile(r"^/api/v1/schedules/([^/]+)/trigger$")
API_LEAD_COPY_ROUTE = re.compile(r"^/api/v1/leads/([^/]+)/copy$")
API_VERIFY_ROUTE = re.compile(r"^/api/v1/leads/([^/]+)/verify$")
MAX_LIMIT = 500
REJUDGE_SYNC_BUDGET_S = 45.0
TOKEN_FILENAME = "instance.token"
EXPORTS_DIR = "exports"
BASENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PACK_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RUN_ID_PATTERN = re.compile(r"^run-[0-9a-f]{6,32}$")
DELIVERY_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,96}$")
REJUDGE_PAYLOAD_FIELDS = frozenset(
    {"replies", "actor", "workspace", "workspace_id", "client", "client_id"}
)
RUN_PAYLOAD_FIELDS = frozenset(
    {
        "pack",
        "pack_name",
        "pack_version",
        "source",
        "marker",
        "goal",
        "city",
        "task_id",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
        "options",
    }
)
SETTINGS_TEST_LLM_FIELDS = frozenset(
    {"actor", "workspace", "workspace_id", "client", "client_id"}
)
SETTINGS_SOURCE_FIELDS = frozenset(
    {
        "actor",
        "confirm",
        "source",
        "enabled",
        "budget",
        "budget_usd",
        "budget_cents",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
    }
)
VERIFY_PAYLOAD_FIELDS = frozenset(
    {"workspace", "workspace_id", "client", "client_id"}
)
DELIVERY_AUTHORIZE_FIELDS = frozenset(
    {
        "actor",
        "confirm",
        "confirm_unverified",
        "lead_code",
        "lead_id",
        "code",
        "target",
        "scope",
        "content_revision",
        "payload_hash",
        "card_material_hash",
        "execute",
        "task_id",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
    }
)
DELIVERY_ACTION_FIELDS = frozenset(
    {
        "actor",
        "confirm",
        "confirm_unverified",
        "target",
        "payload_hash",
        "card_material_hash",
        "content_revision",
        "reply",
        "reason",
        "operator_id",
        "event_id",
        "source",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
    }
)
LEAD_COPY_FIELDS = frozenset(
    {
        "actor",
        "regenerate",
        "task_id",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
    }
)
SETTINGS_SINKS_FIELDS = frozenset(
    {
        "actor",
        "confirm",
        "feishu",
        "wecom",
        "credentials",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
        *sinks_config.CREDENTIAL_KEYS,
    }
)
SINKS_TEST_FIELDS = frozenset(
    {
        "actor",
        "confirm",
        "sink",
        "target",
        "mode",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
    }
)
SINKS_WS_FIELDS = frozenset(
    {
        "actor",
        "action",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
    }
)
SCHEDULE_WRITE_FIELDS = scheduler_module.WRITE_FIELDS
SCHEDULE_PAYLOAD_FIELDS = frozenset(scheduler_module.WRITE_FIELDS)
PREFERENCE_FIELDS = frozenset(
    {
        "actor",
        "confirm",
        "clear",
        "preferences",
        "work_mode",
        "contract_entity",
        "excluded_subtypes",
        "min_budget_note",
        "extra_exclusions",
        "selected_suggestions",
        "profile",
        "version",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
    }
)
FORBIDDEN_PREFERENCE_FIELDS = frozenset(
    {"feedback_hints", "feedback_exclude", "screening_hints"}
)
SIMULATED_TARGETS = (
    {"id": "simulated_local", "label": "本地模拟出口（无真实外发）"},
)
SIMULATED_TARGET_IDS = frozenset(item["id"] for item in SIMULATED_TARGETS)
REAL_TARGETS = (
    {"id": "feishu_im", "label": "飞书执行反馈卡（长连接 Card 2.0）"},
    {"id": "wecom_webhook", "label": "企业微信群机器人 Webhook"},
    {"id": "wecom_app", "label": "企业微信自建应用模板卡片"},
)
REAL_TARGET_IDS = frozenset(item["id"] for item in REAL_TARGETS)
ALL_TARGET_IDS = SIMULATED_TARGET_IDS | REAL_TARGET_IDS
SIMULATED_NOTICE = (
    "本地模拟出口：仅写入本工作区记录，未向企微/飞书或任何外部通道发送，"
    "不代表真实推送成功"
)
_LEGACY_WECOM_WEBHOOK_ENV = "WECOM_WEBHOOK"
_LEGACY_FEISHU_WEBHOOK_ENV = "FEISHU_WEBHOOK"
REAL_OUTBOUND_NOTICE = "真实出口：已按工作区配置向外部通道发送；请以平台回执为准。"
PREFERENCES_NOTICE = (
    "五项偏好全部选填，留空不增加任何限制；仅对本工作区当前行业包生效；"
    "所有写入都需要显式 actor=human 且 confirm=true。"
)
REJUDGE_NOTICE = "仅重判技术失败项（needs_rejudge）；已人审或已交付的线索受保护且不会被覆盖。"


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
    if isinstance(error, scheduler_module.ScheduleNotFound):
        return 404, code
    if isinstance(error, scheduler_module.ScheduleBlocked):
        return 409, error.reason
    if isinstance(error, scheduler_module.ScheduleValidationError):
        return 400, "invalid_schedule"
    if isinstance(error, scheduler_module.ScheduleStateError):
        return 409, code
    if isinstance(error, FeedbackCalibrationDenied):
        return 403, code
    if isinstance(error, FeedbackCalibrationError):
        return 400, code
    if isinstance(error, FeedbackInvalid):
        return 400, code
    if isinstance(error, PackNotFound):
        return 404, code
    if isinstance(error, (DeliveryRefused, JudgmentProtected, GateError)):
        return 409, code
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

    def v1_leads(self, *, task_id=None, batch_id=None, state=None, pack=None, limit=None) -> dict:
        return self._v1(
            "GET",
            "/api/v1/leads"
            + self._query(
                task_id=task_id,
                batch_id=batch_id,
                state=state,
                pack=pack,
                limit=limit,
            ),
        )

    def v1_run_batch(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/batches/run", payload)

    def v1_review(self, lead_ref, payload: dict) -> dict:
        reference = quote(str(lead_ref), safe="")
        return self._v1("POST", "/api/v1/leads/%s/review" % reference, payload)

    def v1_export(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/export", payload)

    def v1_packs(self) -> dict:
        return self._v1("GET", "/api/v1/packs")

    def v1_workspace(self) -> dict:
        return self._v1("GET", "/api/v1/workspace")

    def v1_readiness(self) -> dict:
        return self._v1("GET", "/api/v1/readiness")

    def v1_risk_resume(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/risk/resume", payload)

    def v1_runs(self) -> dict:
        return self._v1("GET", "/api/v1/runs")

    def v1_run(self, run_id: str) -> dict:
        return self._v1("GET", "/api/v1/runs/%s" % quote(str(run_id), safe=""))

    def v1_start_run(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/runs", payload)

    def v1_stop_run(self, run_id: str, payload=None) -> dict:
        return self._v1(
            "POST", "/api/v1/runs/%s/stop" % quote(str(run_id), safe=""), payload or {}
        )

    def v1_rejudge_queue(self) -> dict:
        return self._v1("GET", "/api/v1/rejudge/queue")

    def v1_rejudge_run(self, payload=None) -> dict:
        return self._v1("POST", "/api/v1/rejudge/run", payload or {})

    def v1_deliveries(self) -> dict:
        return self._v1("GET", "/api/v1/deliveries")

    def v1_authorize_delivery(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/deliveries/authorize", payload)

    def v1_execute_delivery(self, delivery_id: str, payload=None) -> dict:
        return self._v1(
            "POST",
            "/api/v1/deliveries/%s/execute" % quote(str(delivery_id), safe=""),
            payload or {},
        )

    def v1_cancel_delivery(self, delivery_id: str, payload=None) -> dict:
        return self._v1(
            "POST",
            "/api/v1/deliveries/%s/cancel" % quote(str(delivery_id), safe=""),
            payload or {},
        )

    def v1_delivery_feedback(self, delivery_id: str, payload: dict) -> dict:
        return self._v1(
            "POST",
            "/api/v1/deliveries/%s/feedback" % quote(str(delivery_id), safe=""),
            payload,
        )

    def v1_pack_preferences(self, pack: str, *, version=None) -> dict:
        return self._v1(
            "GET",
            "/api/v1/packs/%s/preferences%s"
            % (quote(str(pack), safe=""), self._query(version=version)),
        )

    def v1_save_pack_preferences(self, pack: str, payload: dict, *, version=None) -> dict:
        return self._v1(
            "POST",
            "/api/v1/packs/%s/preferences%s"
            % (quote(str(pack), safe=""), self._query(version=version)),
            payload,
        )

    def v1_pack_suggestions(self, pack: str, *, version=None) -> dict:
        return self._v1(
            "GET",
            "/api/v1/packs/%s/suggestions%s"
            % (quote(str(pack), safe=""), self._query(version=version)),
        )

    def v1_confirm_suggestions(self, pack: str, payload: dict, *, version=None) -> dict:
        return self._v1(
            "POST",
            "/api/v1/packs/%s/suggestions/confirm%s"
            % (quote(str(pack), safe=""), self._query(version=version)),
            payload,
        )

    def v1_query_plan(self, *, pack=None, version=None, task_id=None, goal=None, city=None, max_queries=None) -> dict:
        return self._v1(
            "GET",
            "/api/v1/query-plan"
            + self._query(
                pack=pack,
                version=version,
                task_id=task_id,
                goal=goal,
                city=city,
                max_queries=max_queries,
            ),
        )

    def v1_test_llm(self, payload=None) -> dict:
        return self._v1("POST", "/api/v1/settings/test-llm", payload or {})

    def v1_configure_source(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/settings/sources", payload)

    def v1_lead_copy(self, lead_ref, *, regenerate: bool = False) -> dict:
        reference = quote(str(lead_ref), safe="")
        if regenerate:
            return self._v1(
                "POST",
                "/api/v1/leads/%s/copy" % reference,
                {"regenerate": True},
            )
        return self._v1("GET", "/api/v1/leads/%s/copy" % reference)

    def v1_settings_sinks(self) -> dict:
        return self._v1("GET", "/api/v1/settings/sinks")

    def v1_update_sinks(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/settings/sinks", payload)

    def v1_feishu_chats(self) -> dict:
        return self._v1("GET", "/api/v1/sinks/feishu/chats")

    def v1_feishu_ws(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/sinks/feishu/ws", payload)

    def v1_sink_test(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/sinks/test", payload)

    def v1_verify_lead(self, lead_ref, payload=None) -> dict:
        return self._v1(
            "POST",
            "/api/v1/leads/%s/verify" % quote(str(lead_ref), safe=""),
            payload or {},
        )

    def v1_schedules(self) -> dict:
        return self._v1("GET", "/api/v1/schedules")

    def v1_create_schedule(self, payload: dict) -> dict:
        return self._v1("POST", "/api/v1/schedules", payload)

    def v1_update_schedule(self, schedule_id: str, payload: dict) -> dict:
        return self._v1(
            "PATCH", "/api/v1/schedules/%s" % quote(str(schedule_id), safe=""), payload
        )

    def v1_delete_schedule(self, schedule_id: str) -> dict:
        return self._v1(
            "DELETE",
            "/api/v1/schedules/%s" % quote(str(schedule_id), safe=""),
            {},
        )

    def v1_trigger_schedule(self, schedule_id: str, payload=None) -> dict:
        return self._v1(
            "POST",
            "/api/v1/schedules/%s/trigger" % quote(str(schedule_id), safe=""),
            payload or {},
        )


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

    def __init__(
        self,
        replies=None,
        sample_input=None,
        *,
        builtin_packs_dir=None,
        run_step_delay: float = 0.18,
        bsk_exec_fn=None,
        bsk_ocr_fn=None,
        tikhub_transport=None,
        llm_opener=None,
        query_llm_opener=None,
        feishu_opener=None,
        wecom_opener=None,
        ws_client_factory=None,
        ws_dispatcher_factory=None,
        scheduler_enabled: bool = True,
        scheduler_clock=None,
        scheduler_poll_interval: float = 0.2,
        scheduler_rejudge_interval_s: float = 60.0,
        max_rejudge_per_tick: int = rejudge_module.DEFAULT_MAX_REJUDGE_PER_TICK,
        scheduler_runner=None,
        scheduler_rejudge_runner=None,
    ) -> None:
        self.replies = dict(replies) if isinstance(replies, dict) else None
        self.sample_input = dict(sample_input) if isinstance(sample_input, dict) else None
        self.builtin_packs_dir = (
            Path(builtin_packs_dir) if builtin_packs_dir is not None else None
        )
        try:
            delay = float(run_step_delay)
        except (TypeError, ValueError):
            delay = 0.18
        self.run_step_delay = max(0.0, delay)
        self.bsk_exec_fn = bsk_exec_fn
        self.bsk_ocr_fn = bsk_ocr_fn
        self.tikhub_transport = tikhub_transport
        self.llm_opener = llm_opener
        self.query_llm_opener = query_llm_opener
        self.feishu_opener = feishu_opener
        self.wecom_opener = wecom_opener
        self.ws_client_factory = ws_client_factory
        self.ws_dispatcher_factory = ws_dispatcher_factory
        self.scheduler_enabled = bool(scheduler_enabled)
        self.scheduler_clock = scheduler_clock
        try:
            self.scheduler_poll_interval = max(0.01, float(scheduler_poll_interval))
        except (TypeError, ValueError):
            self.scheduler_poll_interval = 0.2
        try:
            self.scheduler_rejudge_interval_s = max(
                0.0, float(scheduler_rejudge_interval_s)
            )
        except (TypeError, ValueError):
            self.scheduler_rejudge_interval_s = 60.0
        self.max_rejudge_per_tick = max(0, int(max_rejudge_per_tick))
        self.scheduler_runner = scheduler_runner
        self.scheduler_rejudge_runner = scheduler_rejudge_runner


ServiceSettings = _Settings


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
        self.db_lock = threading.RLock()
        self.stopping = False
        self.run_lock = threading.Lock()
        self.run_events: dict = {}
        self.run_threads: dict = {}
        self.shutdown_event = threading.Event()
        self.ws_manager: FeishuWSManager | None = None
        self.scheduler = None

    def feishu_ws_manager(self) -> FeishuWSManager:
        with self.lock:
            if self.ws_manager is None:
                self.ws_manager = FeishuWSManager(
                    client_factory=self.settings.ws_client_factory,
                    dispatcher_factory=self.settings.ws_dispatcher_factory,
                    opener=self.settings.feishu_opener,
                )
            return self.ws_manager

    def shutdown_sinks(self) -> None:
        manager = self.ws_manager
        if manager is not None:
            try:
                manager.shutdown()
            except Exception:
                pass

    def shutdown_scheduler(self) -> None:
        scheduler = self.scheduler
        if scheduler is not None:
            try:
                scheduler.stop()
            except Exception:
                pass

    def active_run_ids(self) -> list:
        with self.run_lock:
            return [
                run_id
                for run_id, thread in self.run_threads.items()
                if thread is not None and thread.is_alive()
            ]

    def register_run(self, run_id: str, event, thread) -> None:
        with self.run_lock:
            self.run_events[run_id] = event
            self.run_threads[run_id] = thread

    def release_run(self, run_id: str) -> None:
        with self.run_lock:
            self.run_events.pop(run_id, None)
            self.run_threads.pop(run_id, None)

    def stop_run_event(self, run_id: str) -> None:
        with self.run_lock:
            event = self.run_events.get(run_id)
        if event is not None:
            event.set()

    def shutdown_runs(self) -> None:
        self.shutdown_event.set()
        with self.run_lock:
            threads = list(self.run_threads.values())
        deadline = time.monotonic() + 10.0
        for thread in threads:
            if thread is not None and thread.is_alive():
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    thread.join(remaining)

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


def _frozen_task_binding_store(store, workspace: str, task_id: str) -> tuple:
    """Return the frozen task document and every pack seen for this task."""
    rows = store._connection.execute(
        "SELECT task_json, pack_name, pack_version FROM runs "
        "WHERE workspace_id = ? AND task_id = ? ORDER BY rowid",
        (workspace, task_id),
    ).fetchall()
    packs: set[tuple[str, str]] = set()
    latest_doc = None
    for row in rows:
        name = row["pack_name"]
        version = row["pack_version"]
        if (
            isinstance(name, str)
            and name.strip()
            and isinstance(version, str)
            and version.strip()
        ):
            packs.add((name.strip(), version.strip()))
        try:
            document = json.loads(row["task_json"])
        except (TypeError, ValueError):
            document = None
        if isinstance(document, dict):
            latest_doc = document
            declared = document.get("pack")
            if isinstance(declared, dict):
                name = declared.get("name")
                version = declared.get("version")
                if isinstance(name, str) and name.strip() and isinstance(version, str) and version.strip():
                    packs.add((name.strip(), version.strip()))
    snapshot = _task_snapshot(store, task_id)
    if isinstance(snapshot, dict):
        latest_doc = snapshot
        name, version = _pack_reference(snapshot, {})
        if name and version:
            packs.add((name, version))
    return (latest_doc if isinstance(latest_doc, dict) else None), packs


def _frozen_task_binding(state: _State, task_id: str) -> tuple:
    with state.db_lock:
        store = Store.open(state.context)
        try:
            return _frozen_task_binding_store(
                store, state.context.workspace, task_id
            )
        finally:
            store.close()


def _task_has_real_run(state: _State, task_id: str) -> bool:
    with state.db_lock:
        store = Store.open(state.context)
        try:
            row = store._connection.execute(
                "SELECT 1 FROM runs WHERE workspace_id = ? AND task_id = ? "
                "AND source != ? LIMIT 1",
                (state.context.workspace, task_id, runs_module.SAMPLE_SOURCE),
            ).fetchone()
            return row is not None
        finally:
            store.close()


def _check_task_pack_match(
    requested: tuple[str, str], packs: set[tuple[str, str]]
) -> None:
    if not packs:
        return
    if packs == {requested}:
        return
    names = sorted(packs)
    first = names[0]
    raise ApiError(
        400,
        "task_pack_mismatch",
        "%s@%s != %s@%s"
        % (first[0], first[1], requested[0], requested[1]),
    )


def _task_from_frozen(
    frozen: dict,
    pack: IndustryPack,
    context: WorkspaceContext,
    *,
    source_platform: str,
) -> dict:
    task = dict(frozen)
    task["task_id"] = frozen.get("task_id")
    task["workspace_id"] = context.client
    task["client_id"] = context.client
    task["pack"] = {"name": pack.name, "version": pack.version}
    platforms = task.get("platforms")
    if not isinstance(platforms, list) or not platforms:
        task["platforms"] = [source_platform]
    elif all(
        isinstance(item, str) and item == runs_module.SAMPLE_PLATFORM
        for item in platforms
    ):
        task["platforms"] = [source_platform]
    if task.get("time_window_days") is None:
        task["time_window_days"] = int(pack.time_window_days)
    task.setdefault("review_required", True)
    return task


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
    # Legacy callers that omit content_revision predate revision-aware review:
    # they can only have reviewed the initial revision (rev-1). Passing rev-1
    # explicitly keeps their compatible calls working while refusing to let an
    # omitted version silently approve a newer, unseen revision.
    effective_revision = content_revision if content_revision is not None else "rev-1"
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
                content_revision=effective_revision,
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
    applied_filters = {}
    if task_id is not None:
        applied_filters["task_id"] = task_id
    if object_keys is not None:
        applied_filters["object_keys"] = list(object_keys)
    if applied_filters:
        parts = []
        if task_id is not None:
            parts.append("task_id=%s" % task_id)
        if object_keys is not None:
            parts.append("object_keys=%d" % len(object_keys))
        export_scope = "filtered"
        export_scope_notice = (
            "导出仅包含指定筛选范围（%s）内实际匹配的已通过项，不代表全工作区。"
            % "，".join(parts)
        )
    else:
        export_scope = "workspace_all_approved"
        export_scope_notice = "导出包含当前工作区全部已通过项，不受线索库界面筛选影响。"
    return {
        "ok": True,
        "exports": results,
        "execution_card_delta": 0,
        "scope": export_scope,
        "scope_notice": export_scope_notice,
        "filters": applied_filters,
    }


# --- 2A: packs, workspace, readiness, risk, runs, rejudge, deliveries and
# --- client preferences. All of them reuse the existing core entry points.


def _builtin_packs_dir(state: _State) -> Path:
    return state.settings.builtin_packs_dir or REPO_PACKS_DIR


def _discover_state_packs(state: _State) -> list:
    return discover_packs(
        state.context,
        _builtin_packs_dir(state),
        exclude_names=(sample.SAMPLE_PACK_NAME,),
    )


def _load_pack(state: _State, name, version=None) -> IndustryPack:
    if not isinstance(name, str) or not PACK_SEGMENT.match(name):
        raise ApiError(400, "invalid_pack_name")
    if version is not None and (not isinstance(version, str) or not PACK_SEGMENT.match(version)):
        raise ApiError(400, "invalid_pack_version")
    registry = PackRegistry(state.context, builtin_packs_dir=_builtin_packs_dir(state))
    chosen = version
    if chosen is None:
        entries = [
            item for item in _discover_state_packs(state) if item["name"] == name
        ]
        if not entries:
            raise ApiError(404, "pack_not_found", name)
        chosen = sorted(item["version"] for item in entries)[-1]
    try:
        return registry.load(name, chosen)
    except PackNotFound:
        raise ApiError(404, "pack_not_found", "%s@%s" % (name, chosen)) from None
    except PackError as error:
        raise ApiError(400, getattr(error, "code", "pack_invalid"), str(error)) from None


def _try_load_pack(state: _State, name, version) -> IndustryPack | None:
    try:
        return registry_load(state, name, version)
    except (PackError, ApiError, ValueError, TypeError):
        return None


def registry_load(state: _State, name, version) -> IndustryPack:
    if not isinstance(name, str) or not PACK_SEGMENT.match(name):
        raise PackError("invalid_pack_name")
    if not isinstance(version, str) or not PACK_SEGMENT.match(version):
        raise PackError("invalid_pack_version")
    registry = PackRegistry(state.context, builtin_packs_dir=_builtin_packs_dir(state))
    return registry.load(name, version)


def packs_payload(state: _State) -> dict:
    return {"ok": True, "packs": _discover_state_packs(state)}


def _file_size(path: Path) -> int:
    try:
        return int(path.stat().st_size) if path.exists() else 0
    except OSError:
        return 0


def _local_timestamp_text(value) -> str:
    """Render stored UTC/SQLite or aware timestamps with an explicit local offset."""
    if not isinstance(value, str) or not value.strip():
        return value if isinstance(value, str) else ""
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(
            text[:-1] + "+00:00" if text.endswith("Z") else text
        )
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone().isoformat(timespec="seconds")


def _lexically_within(child: Path, parent: Path) -> bool:
    """Pure lexical containment check; touches no filesystem metadata."""
    try:
        child_text = os.path.normcase(os.path.abspath(os.path.normpath(str(child))))
        parent_text = os.path.normcase(os.path.abspath(os.path.normpath(str(parent))))
        if child_text == parent_text:
            return False
        return os.path.commonpath([child_text, parent_text]) == parent_text
    except (OSError, ValueError):
        return False


def _owned_export_path(context, exports_dir: Path, raw_path) -> Path | None:
    """Return an owned export file path or None; never probe foreign paths."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    lexical = Path(raw_path)
    if not lexical.is_absolute():
        return None
    # First filter lexically by the exports directory itself, before any
    # stat/lstat/exists call, then apply the shared link-safe ownership check.
    if not _lexically_within(lexical, exports_dir):
        return None
    try:
        owned = context.require_owned(lexical)
        exports_real = Path(os.path.realpath(exports_dir))
        if not owned.is_relative_to(exports_real) or owned == exports_real:
            return None
    except (WorkspaceError, OSError, ValueError):
        return None
    return owned


def workspace_payload(state: _State) -> dict:
    context = state.context
    base = context.base_dir
    exports_dir = base / EXPORTS_DIR
    with state.db_lock:
        store = Store.open(context)
        try:
            rows = store._connection.execute(
                "SELECT export_id, kind, path, item_count, execution_card_delta, "
                "exported_at FROM export_logs WHERE workspace_id = ? AND client_id = ? "
                "ORDER BY export_id DESC LIMIT 100",
                (context.workspace, context.client),
            ).fetchall()
            stats_rows = store.stats()
        finally:
            store.close()
    history = []
    for row in rows:
        file_path = _owned_export_path(context, exports_dir, row["path"])
        if file_path is None:
            continue
        try:
            relative = file_path.relative_to(Path(os.path.realpath(base))).as_posix()
        except (ValueError, OSError):
            relative = file_path.name
        history.append(
            {
                "export_id": int(row["export_id"]),
                "kind": row["kind"],
                "path": str(file_path),
                "relative_path": relative,
                "file_name": file_path.name,
                "item_count": int(row["item_count"]),
                "execution_card_delta": int(row["execution_card_delta"]),
                "exported_at": _local_timestamp_text(row["exported_at"]),
                "exists": file_path.is_file(),
                "size_bytes": _file_size(file_path),
            }
        )
    db_main = _file_size(context.db_path)
    db_total = db_main + sum(
        _file_size(Path(str(context.db_path) + suffix))
        for suffix in ("-wal", "-shm", "-journal")
    )
    return {
        "ok": True,
        "storage": {
            "mode": context.mode,
            "client": context.client,
            "workspace": context.workspace,
            "base_dir": str(base),
            "db_path": str(context.db_path),
            "db_size_bytes": db_total,
            "db_main_bytes": db_main,
            "exports_dir": str(exports_dir),
            "packs_dir": str(base / "packs"),
            "config_dir": str(base / "config"),
            "export_count": len(history),
            "table_counts": stats_rows,
        },
        "exports": history,
        "paths": [
            {"label": "工作区目录", "path": str(base)},
            {"label": "主数据库", "path": str(context.db_path)},
            {"label": "导出目录", "path": str(exports_dir)},
            {"label": "行业包目录", "path": str(base / "packs")},
            {"label": "配置目录", "path": str(base / "config")},
        ],
        "notice": "以上均为本机工作区路径，仅本工作区可读写；接口不返回任何密钥内容。",
    }


def _secret_configured(context, keys) -> bool:
    for key in keys:
        try:
            value = context.read_credential(key)
        except Exception:
            continue
        if isinstance(value, str) and value.strip():
            return True
    return False


def _risk_now() -> datetime:
    return datetime.now().astimezone()


def readiness_payload(state: _State) -> dict:
    context = state.context
    guard = RiskGuard(context)
    risk = guard.status(_risk_now())
    llm_keys = ("DEEPSALE_LLM_BASE_URL", "DEEPSALE_LLM_API_KEY", "DEEPSALE_LLM_MODEL")
    llm_configured = all(_secret_configured(context, (key,)) for key in llm_keys)
    llm_ready = False
    llm_error = None
    try:
        LLMJudgeConfig.from_workspace(context)
        llm_ready = True
    except LLMConfigError as error:
        llm_error = error.reason
    try:
        bsk = drivers_module.source_status("bsk", context)
    except Exception:
        bsk = {
            "id": "bsk",
            "label": "BSK 免费只读线",
            "available": False,
            "configured": False,
            "status": "not_configured",
            "reason": "status_unavailable",
            "synthetic": False,
            "detail": "状态读取失败；不会回退样例抓取。",
        }
    try:
        tikhub = drivers_module.source_status("tikhub", context)
    except Exception:
        tikhub = {
            "id": "tikhub",
            "label": "TikHub 付费线",
            "available": False,
            "configured": False,
            "enabled": False,
            "status": "disabled",
            "reason": "status_unavailable",
            "synthetic": False,
            "detail": "状态读取失败；默认不发起任何请求。",
        }
    wecom_configured = _secret_configured(
        context, (sinks_config.WECOM_WEBHOOK_KEY, _LEGACY_WECOM_WEBHOOK_ENV)
    )
    feishu_configured = _secret_configured(
        context, ("DEEPSALE_FEISHU_WEBHOOK", _LEGACY_FEISHU_WEBHOOK_ENV)
    )
    real_ready = bool(llm_ready or bsk.get("available") or tikhub.get("available"))
    return {
        "ok": True,
        "mode": "offline_sample" if not real_ready else "real_capabilities_configured",
        "sample_mode": not real_ready,
        "synthetic_only": not real_ready,
        "real_integrations_ready": real_ready,
        "judge": {
            "mode": "real_model_configured" if llm_ready else "offline_sample",
            "status": "configured" if llm_ready else "sample_only",
            "available": True,
            "synthetic": not llm_ready,
            "real_model_configured": llm_configured,
            "real_model_ready": llm_ready,
            "error_code": llm_error,
            "detail": (
                "已检测到本工作区真实模型配置；请在设置页测试连通性，真实来源不会回退样例判定。"
                if llm_ready
                else "未检测到可用的真实模型配置；样例源继续使用离线样例判官，真实来源不会回退样例判定。"
            ),
            "boundary": "离线回放仅验证真实提示词/规则指纹/判定入口与可控合成对照，不调用真实模型，不代表生产模型判定效果。",
        },
        "sources": [
            {
                "id": "sample",
                "label": "离线样例（合成素材）",
                "available": True,
                "configured": True,
                "status": "ready",
                "synthetic": True,
                "detail": runs_module.RUN_NOTICE,
            },
            bsk,
            tikhub,
        ],
        "sinks": [
            {
                "id": "simulated_local",
                "label": "本地模拟出口（无真实外发）",
                "available": True,
                "configured": True,
                "simulated": True,
                "real_outbound": False,
                "status": "ready",
            },
            {
                "id": "wecom",
                "label": "企业微信",
                "available": False,
                "configured": wecom_configured,
                "status": "not_implemented",
                "detail": "2C 接入，当前不会向企业微信发送。",
            },
            {
                "id": "feishu",
                "label": "飞书",
                "available": False,
                "configured": feishu_configured,
                "status": "not_implemented",
                "detail": "2C 接入，当前不会向飞书发送。",
            },
        ],
        "risk": risk,
        "notice": "离线样例源与本地模拟出口可用；真实来源未配置、未开闸或未就绪时如实标注且不会回退样例判定；付费源默认零请求。",
    }


def risk_resume_payload(state: _State, payload: dict) -> dict:
    if payload.get("actor") != "human":
        raise ApiError(403, "unauthorized_actor")
    guard = RiskGuard(state.context)
    try:
        result = guard.manual_resume(actor="human")
    except GateError as error:
        message = str(error)
        if "risk_state_abnormal" in message:
            raise ApiError(409, "risk_state_abnormal") from None
        raise ApiError(409, getattr(error, "code", "gate_error"), message) from None
    if result.get("changed"):
        cleared_cooldowns = 0
        try:
            cleared_cooldowns = drivers_module.clear_human_wall_cooldowns(
                state.context
            )
        except Exception:
            cleared_cooldowns = 0
        EnvironmentGuard(state.context).reset()
    else:
        cleared_cooldowns = 0
    return {
        "ok": True,
        "changed": bool(result.get("changed")),
        "risk": result["risk"],
        "source_cooldowns_cleared": cleared_cooldowns,
        "schedules_auto_reenabled": False,
        "notice": "人工解除熔断清除熔断墙并重置环境失败计数/冷却；已用额度、当日计数、累计命中与加载计数保持不变。",
    }


def test_llm_payload(state: _State, payload: dict) -> dict:
    unknown = sorted(
        key
        for key in payload
        if key not in SETTINGS_TEST_LLM_FIELDS
    )
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    if "actor" in payload and payload.get("actor") != "human":
        raise ApiError(403, "unauthorized_actor")
    try:
        config = LLMJudgeConfig.from_workspace(state.context)
    except LLMConfigError as error:
        raise ApiError(400, "llm_not_configured", error.reason) from None
    try:
        result = probe_connectivity(
            config, opener=getattr(state.settings, "llm_opener", None)
        )
    except LLMConfigError as error:
        raise ApiError(400, "llm_not_configured", error.reason) from None
    except Exception:
        result = {
            "ok": False,
            "configured": True,
            "reachable": False,
            "error_code": "PROBE_FAILED",
            "latency_ms": 0,
        }
    return {
        "ok": bool(result.get("ok")),
        "configured": True,
        "reachable": bool(result.get("reachable")),
        "error": result.get("error_code"),
        "error_code": result.get("error_code"),
        "latency_ms": int(result.get("latency_ms") or 0),
        "notice": "连通检测仅验证本工作区 secrets.env 中配置的模型端点；不返回密钥、地址或响应原文。",
    }


def _parse_budget_payload(payload: dict) -> tuple[bool, int | None]:
    from decimal import Decimal, InvalidOperation

    provided: list[int] = []
    for name in ("budget", "budget_cents"):
        if name in payload and payload.get(name) is not None:
            value = payload.get(name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ApiError(400, "invalid_budget")
            provided.append(int(value))
    if "budget_usd" in payload and payload.get("budget_usd") not in (None, ""):
        raw = payload.get("budget_usd")
        if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
            raise ApiError(400, "invalid_budget_usd")
        try:
            amount = Decimal(str(raw).strip())
        except (InvalidOperation, ValueError):
            raise ApiError(400, "invalid_budget_usd") from None
        if not amount.is_finite() or amount < 0:
            raise ApiError(400, "invalid_budget_usd")
        cents = amount * 100
        if cents != cents.to_integral_value():
            raise ApiError(400, "budget_precision_invalid")
        value = int(cents)
        if value > 100000000:
            raise ApiError(400, "invalid_budget_usd")
        provided.append(value)
    if not provided:
        return False, None
    if len(set(provided)) > 1:
        raise ApiError(400, "budget_conflict")
    return True, provided[0]


def configure_source_payload(state: _State, payload: dict) -> dict:
    unknown = sorted(key for key in payload if key not in SETTINGS_SOURCE_FIELDS)
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    if payload.get("actor") != "human":
        raise ApiError(403, "unauthorized_actor")
    if payload.get("confirm") is not True:
        raise ApiError(403, "confirmation_required")
    source = payload.get("source")
    if source != "tikhub":
        raise ApiError(400, "source_not_configurable")
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        raise ApiError(400, "enabled_must_be_boolean")
    provided_budget, cents = _parse_budget_payload(payload)
    gate = EgressGate(state.context)
    try:
        gate.outbound_count()
    except GateError:
        raise ApiError(409, "egress_state_abnormal", "egress_state_abnormal") from None
    before = gate.budget.snapshot()
    if before.get("abnormal"):
        raise ApiError(409, "budget_state_abnormal", "budget_state_abnormal")
    try:
        trial = drivers_module.read_trial_setting("tikhub", state.context)
    except drivers_module.TrialSettingError:
        raise ApiError(409, "trial_state_abnormal", "trial_state_abnormal") from None
    if (
        trial is not None
        and provided_budget
        and int(cents) > int(trial["budget_cents"])
    ):
        raise ApiError(400, "trial_budget_exceeded", "trial_budget_exceeded")
    resulting_budget = cents if provided_budget else int(before["budget"])
    if enabled and resulting_budget <= 0:
        raise ApiError(400, "budget_required")
    if provided_budget:
        try:
            gate.budget.set_budget(int(cents))
        except GateError as error:
            code = getattr(error, "code", None) or "budget_state_abnormal"
            detail = str(error) if "abnormal" in str(error) else "budget_state_abnormal"
            raise ApiError(409, "budget_state_abnormal", detail) from None
    if enabled:
        try:
            gate.open()
        except GateError:
            raise ApiError(409, "egress_state_abnormal", "egress_state_abnormal") from None
    else:
        try:
            gate.close()
        except GateError:
            raise ApiError(409, "egress_state_abnormal", "egress_state_abnormal") from None
    gate.ledger.update(
        lambda data: {
            **data,
            "updated_by": "human",
            "updated_at": runs_module.now_iso(),
        }
    )
    status = drivers_module.source_status("tikhub", state.context)
    return {
        "ok": True,
        "source": "tikhub",
        "enabled": bool(enabled),
        "budget": status.get("budget"),
        "cost_cents": status.get("cost_cents"),
        "configured": bool(status.get("configured")),
        "available": bool(status.get("available")),
        "status": status.get("status"),
        "reason": status.get("reason"),
        "trial": status.get("trial"),
        "notice": "付费来源仅在本工作区设置开关与预算；本次操作不发起任何外部请求。",
    }


def _query_planner_llm_context(state: _State, *, llm_config=None):
    query_opener = getattr(state.settings, "query_llm_opener", None)
    use_llm_planner = (query_opener is not None) or (
        getattr(state.settings, "llm_opener", None) is None
    )
    if not use_llm_planner:
        return False, None, None
    if isinstance(llm_config, LLMJudgeConfig):
        return True, llm_config, query_opener
    try:
        llm_config = LLMJudgeConfig.from_workspace(state.context)
    except LLMConfigError:
        return False, None, None
    return True, llm_config, query_opener


def _digest_plan_update(
    state: _State,
    pack,
    task: dict,
    *,
    options: dict | None,
    histogram: dict | None,
    use_llm_planner: bool,
    llm_config,
    opener,
) -> dict:
    default = {
        "digested_queries": [],
        "planner_mode": "rule_only",
        "intent_summary": None,
        "llm_fallback_reason": None,
    }
    if not use_llm_planner or llm_config is None:
        return default
    goal = task.get("goal") if isinstance(task, dict) else None
    if not isinstance(goal, str) or not goal.strip():
        return default
    try:
        max_queries = int(
            (options or {}).get("max_queries") or query_planner.DEFAULT_MAX_QUERIES
        )
    except (TypeError, ValueError):
        max_queries = query_planner.DEFAULT_MAX_QUERIES
    try:
        result = query_planner.digest_goal_with_llm(
            pack,
            task,
            llm_config=llm_config,
            max_queries=max_queries,
            histogram=histogram,
            opener=opener,
            timeout_s=12.0,
        )
    except Exception:
        result = {
            "mode": "rule_fallback",
            "queries": [],
            "intent_summary": None,
            "fallback_reason": "digest_error",
        }
    if not isinstance(result, dict):
        result = {
            "mode": "rule_fallback",
            "queries": [],
            "intent_summary": None,
            "fallback_reason": "digest_error",
        }
    queries = result.get("queries")
    if not isinstance(queries, list):
        queries = []
    return {
        "digested_queries": [
            item for item in queries if isinstance(item, str) and item.strip()
        ],
        "planner_mode": (
            result.get("mode")
            if result.get("mode") in ("llm_digested", "rule_fallback", "rule_only")
            else "rule_fallback"
        ),
        "intent_summary": (
            result.get("intent_summary")
            if isinstance(result.get("intent_summary"), str)
            else None
        ),
        "llm_fallback_reason": (
            result.get("fallback_reason")
            if isinstance(result.get("fallback_reason"), str)
            else None
        ),
    }


def query_plan_payload(state: _State, fields: dict) -> dict:
    allowed = {"pack", "version", "task_id", "goal", "city", "max_queries"}
    ignored = {"workspace", "workspace_id", "client", "client_id"}
    unknown = sorted(
        key for key in fields if key not in allowed and key not in ignored
    )
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    pack_name = _text_field(fields.get("pack"), "pack", limit=64)
    if not pack_name or not PACK_SEGMENT.match(pack_name):
        raise ApiError(400, "pack_required")
    version = _text_field(fields.get("version"), "version", limit=64)
    task_id = _text_field(fields.get("task_id"), "task_id", limit=80)
    goal = _text_field(fields.get("goal"), "goal", limit=500)
    city = _text_field(fields.get("city"), "city", limit=64)
    raw_max = fields.get("max_queries")
    options = None
    if raw_max not in (None, ""):
        if not str(raw_max).isdigit():
            raise ApiError(400, "invalid_max_queries")
        max_queries = int(raw_max)
        if not (1 <= max_queries <= 10):
            raise ApiError(400, "invalid_max_queries")
        options = {"max_queries": max_queries}
    pack = _load_pack(state, pack_name, version)
    task = None
    if task_id is not None:
        with state.db_lock:
            store = Store.open(state.context)
            try:
                snapshot = _task_snapshot(store, task_id)
                frozen_doc, frozen_packs = _frozen_task_binding_store(
                    store, state.context.workspace, task_id
                )
            finally:
                store.close()
        if snapshot is None and isinstance(frozen_doc, dict):
            snapshot = frozen_doc
        if snapshot is None:
            raise ApiError(404, "task_not_found", task_id)
        task = snapshot
        snap_pack = task.get("pack") if isinstance(task, dict) else None
        snap_name = None
        snap_version = None
        if isinstance(snap_pack, dict):
            snap_name = snap_pack.get("name")
            snap_version = snap_pack.get("version")
        elif isinstance(snap_pack, str) and "@" in snap_pack:
            snap_name, _, snap_version = snap_pack.partition("@")
        if isinstance(snap_name, str) and snap_name.strip():
            if (
                snap_name.strip() != pack.name
                or (
                    isinstance(snap_version, str)
                    and snap_version.strip()
                    and snap_version.strip() != pack.version
                )
            ):
                raise ApiError(
                    400,
                    "task_pack_mismatch",
                    "%s@%s != %s@%s"
                    % (snap_name.strip(), snap_version, pack.name, pack.version),
                )
        elif frozen_packs:
            _check_task_pack_match((pack.name, pack.version), frozen_packs)
    else:
        task = {
            "goal": goal,
            "city": city,
            "task_id": None,
            "state_task_id": "query-plan-preview",
        }
    with state.db_lock:
        store = Store.open(state.context)
        try:
            histogram = query_planner.reject_histogram(
                store,
                pack,
                task_id=task.get("task_id") if isinstance(task, dict) else None,
            )
        finally:
            store.close()
    use_llm_planner, llm_config, query_opener = _query_planner_llm_context(state)
    plan_extra = _digest_plan_update(
        state,
        pack,
        task,
        options=options,
        histogram=histogram,
        use_llm_planner=use_llm_planner,
        llm_config=llm_config,
        opener=query_opener,
    )
    with state.db_lock:
        store = Store.open(state.context)
        try:
            body = query_planner.plan_payload(
                state.context,
                pack,
                task,
                store=store,
                options=options,
                histogram=histogram,
                digested_queries=plan_extra["digested_queries"],
                planner_mode=plan_extra["planner_mode"],
                intent_summary=plan_extra["intent_summary"],
                llm_fallback_reason=plan_extra["llm_fallback_reason"],
            )
        finally:
            store.close()
    return body


def verify_lead_payload(state: _State, raw_ref: str, payload: dict) -> dict:
    unknown = sorted(key for key in payload if key not in VERIFY_PAYLOAD_FIELDS)
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    policy = {"time_window_days": None}
    with state.db_lock:
        store = Store.open(state.context)
        try:
            lead = _resolve_lead_reference(store, raw_ref, None)
            task_id = lead.get("task_id")
            if isinstance(task_id, str) and task_id:
                snapshot_task = _task_snapshot(store, task_id)
                if isinstance(snapshot_task, dict):
                    twd = snapshot_task.get("time_window_days")
                    if (
                        isinstance(twd, int)
                        and not isinstance(twd, bool)
                        and twd > 0
                    ):
                        policy["time_window_days"] = twd
                    else:
                        name, version = _pack_reference(snapshot_task, {})
                        pack = _try_load_pack(state, name, version)
                        if pack is not None:
                            policy["time_window_days"] = int(pack.time_window_days)
        finally:
            store.close()
    verification = source_runs.verify_lead(state, lead, policy=policy)
    return {
        "ok": True,
        "lead_code": lead.get("code"),
        "task_id": lead.get("task_id"),
        "allowed": bool(verification.get("ok")),
        "verification": verification,
        "notice": "原帖验活仅通过只读免费线复核；删除、过期、变化或无法确认一律不放行，不回退付费源。",
    }


def _run_detail(state: _State, store, workspace: str, run_id: str) -> dict:
    document = runs_module.get_run(store, run_id, workspace)
    if document is None:
        raise ApiError(404, "run_not_found", run_id)
    document["funnel"] = stats.funnel(store, task_id=document["task_id"])
    document["lead_count"] = stats.batch_lead_count(store, document.get("batch_id"))
    document["reject_reasons"] = stats.batch_reject_reasons(store, document.get("batch_id"))
    return document


def _recover_runs_on_startup(context: WorkspaceContext) -> None:
    """One-time crash recovery at startup while the instance lock is held.

    Read endpoints never mutate run state: an in-flight start request that has
    not yet registered its thread is an active task owned by this process.
    """
    try:
        drivers_module.reconcile_source_state(context)
    except Exception:
        pass
    if not context.db_path.exists():
        return
    store = Store.open(context)
    try:
        runs_module.recover_stale_runs(store, context.workspace, ())
    finally:
        store.close()


def list_runs_payload(state: _State) -> dict:
    workspace = state.context.workspace
    with state.db_lock:
        store = Store.open(state.context)
        try:
            items = runs_module.list_runs(
                store, workspace, client=state.context.client
            )
            for item in items:
                batch_id = item.get("batch_id")
                item["lead_count"] = stats.batch_lead_count(store, batch_id)
                item["reject_reasons"] = stats.batch_reject_reasons(store, batch_id)
        finally:
            store.close()
    return {"ok": True, "runs": items, "notice": runs_module.RUN_NOTICE}


def run_detail_payload(state: _State, run_id: str) -> dict:
    if not RUN_ID_PATTERN.match(run_id):
        raise ApiError(404, "run_not_found", run_id)
    with state.db_lock:
        store = Store.open(state.context)
        try:
            document = _run_detail(state, store, state.context.workspace, run_id)
        finally:
            store.close()
    return {"ok": True, "run": document}


def _parse_run_pack(payload: dict) -> tuple:
    raw = payload.get("pack")
    name = None
    version = payload.get("pack_version")
    if isinstance(raw, str) and raw.strip():
        name = raw.strip()
    elif isinstance(raw, dict):
        extra = set(raw) - {"name", "version"}
        if extra:
            raise ApiError(400, "invalid_pack")
        name = raw.get("name")
        if raw.get("version") is not None:
            version = raw.get("version")
    elif raw is not None:
        raise ApiError(400, "invalid_pack")
    if name is None and isinstance(payload.get("pack_name"), str):
        name = payload.get("pack_name")
    if not isinstance(name, str) or not name.strip():
        raise ApiError(400, "pack_required")
    if name != name.strip():
        raise ApiError(400, "invalid_pack_name")
    if version is not None and (not isinstance(version, str) or not version.strip()):
        raise ApiError(400, "invalid_pack_version")
    return name, version


def _run_task_id(payload: dict, pack: IndustryPack) -> str:
    raw = _text_field(payload.get("task_id"), "task_id", limit=80)
    if raw is None:
        raw = "task-%s-%s" % (pack.name, secrets.token_hex(4))
    try:
        return validate_identifier(raw, "task_id")
    except ValueError as error:
        raise ApiError(400, "invalid_task_id", str(error)) from None


def _pause_or_stop(state: _State, event, delay: float) -> str | None:
    deadline = time.monotonic() + max(0.0, float(delay))
    while True:
        if event.is_set():
            return "stop"
        if state.shutdown_event.is_set():
            return "shutdown"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        event.wait(min(remaining, 0.05))


def _run_finished_update(state: _State, run_id: str, *, status: str, stage: str, error=None, counts=None) -> None:
    workspace = state.context.workspace
    with state.db_lock:
        store = Store.open(state.context)
        try:
            fields = {
                "status": status,
                "stage": stage,
                "error": error,
                "finished_at": runs_module.now_iso(),
            }
            if counts is not None:
                fields["counts"] = counts
            runs_module.update_run(store, run_id, workspace, **fields)
        finally:
            store.close()


def _safe_error(error) -> str:
    code = getattr(error, "code", None)
    message = str(error)
    if len(message) > 200:
        message = message[:200]
    return ("%s: %s" % (code, message)) if code else ("%s: %s" % (type(error).__name__, message))


def _run_worker(state: _State, run_id: str, event) -> None:
    context = state.context
    workspace = context.workspace
    with state.db_lock:
        store = Store.open(context)
        try:
            row = runs_module.get_run_row(store, run_id, workspace)
            source = row["source"] if row is not None else None
        finally:
            store.close()
    if source is not None and source != runs_module.SAMPLE_SOURCE:
        try:
            source_runs.run_real_worker(state, run_id, event)
        finally:
            state.release_run(run_id)
        return
    delay = float(state.settings.run_step_delay)
    counts = runs_module.initial_counts()

    def finish(status: str, stage: str, error=None) -> None:
        _run_finished_update(
            state, run_id, status=status, stage=stage, error=error, counts=counts
        )

    try:
        with state.db_lock:
            store = Store.open(context)
            try:
                row = runs_module.get_run_row(store, run_id, workspace)
                if row is None or row["status"] != "queued":
                    return
                task = json.loads(row["task_json"])
                batch = json.loads(row["batch_json"])
                pack_document = json.loads(row["pack_json"])
                replies = json.loads(row["replies_json"])
                pack = runs_module.pack_from_snapshot(pack_document)
                spec = extract_task_spec(task, pack, clock=datetime.now().astimezone())
                observations = _observations(batch)
                counts = runs_module.initial_counts(len(observations))
                if row["stop_requested"]:
                    runs_module.update_run(
                        store,
                        run_id,
                        workspace,
                        status="stopped",
                        stage="stopped",
                        counts=counts,
                        finished_at=runs_module.now_iso(),
                    )
                    return
                runs_module.update_run(
                    store,
                    run_id,
                    workspace,
                    status="running",
                    stage="preparing",
                    counts=counts,
                    started_at=runs_module.now_iso(),
                    error=None,
                )
            finally:
                store.close()
        action = _pause_or_stop(state, event, delay)
        if action is not None:
            if action == "stop":
                finish("stopped", "stopped")
            else:
                finish("interrupted", "interrupted", "service_stopped")
            return
        adapters = _platform_adapters(observations)
        drivers = _drivers(observations)
        signals = _signals(observations, adapters)
        meta = {key: value for key, value in batch.items() if key != "observations"}
        stop_action = None
        with state.db_lock:
            store = Store.open(context)
            try:
                row = runs_module.get_run_row(store, run_id, workspace)
                if row is None or row["status"] != "running":
                    return
                if row["stop_requested"] or event.is_set() or state.shutdown_event.is_set():
                    stop_action = "stop" if (row["stop_requested"] or event.is_set()) else "shutdown"
                else:
                    written = ingest_batch(store, task, meta, drivers, adapters)
                    counts["observations_ingested"] = len(observations)
                    counts["leads_total"] = len(
                        set((written.get("codes") or {}).values())
                    )
                    runs_module.update_run(
                        store,
                        run_id,
                        workspace,
                        stage="judging",
                        batch_id=written["batch_id"],
                        counts=counts,
                    )
            finally:
                store.close()
        if stop_action is not None:
            if stop_action == "stop":
                finish("stopped", "stopped")
            else:
                finish("interrupted", "interrupted", "service_stopped")
            return
        total_objects = len(signals)
        judged_objects = 0
        stopped_early = None
        for signal in signals:
            action = _pause_or_stop(state, event, delay)
            if action is not None:
                stopped_early = action
                break
            with state.db_lock:
                store = Store.open(context)
                try:
                    row = runs_module.get_run_row(store, run_id, workspace)
                    if row is None or row["status"] != "running":
                        return
                    if row["stop_requested"] or event.is_set():
                        stopped_early = "stop"
                        break
                    if state.shutdown_event.is_set():
                        stopped_early = "shutdown"
                        break
                    result = judge_batch(
                        store,
                        spec,
                        sample.ReplayJudge(replies),
                        signals=[signal],
                    )
                    dispositions = result.get("dispositions") or {}
                    judged_objects += len(result.get("objects") or {})
                    counts["judged_total"] = judged_objects
                    counts["pending_review"] = counts.get("pending_review", 0) + int(
                        dispositions.get("pending_review", 0)
                    )
                    counts["rejected"] = counts.get("rejected", 0) + int(
                        dispositions.get("rejected", 0)
                    )
                    counts["needs_rejudge"] = counts.get("needs_rejudge", 0) + int(
                        dispositions.get("needs_rejudge", 0)
                    )
                    counts["model_calls"] = counts.get("model_calls", 0) + int(
                        result.get("model_calls", 0)
                    )
                    counts["cache_hits"] = counts.get("cache_hits", 0) + int(
                        result.get("cache_hits", 0)
                    )
                    counts["prefilter_rejects"] = counts.get("prefilter_rejects", 0) + int(
                        result.get("prefilter_rejects", 0)
                    )
                    runs_module.update_run(store, run_id, workspace, counts=counts)
                finally:
                    store.close()
        if stopped_early == "stop":
            finish("stopped", "stopped")
        elif stopped_early == "shutdown":
            finish("interrupted", "interrupted", "service_stopped")
        else:
            finish("completed", "completed")
    except Exception as error:  # one run fails explicitly, never silently stuck
        finish("failed", "failed", _safe_error(error))
    finally:
        state.release_run(run_id)


def start_run(state: _State, payload: dict) -> dict:
    unknown = [
        key
        for key in payload
        if key not in RUN_PAYLOAD_FIELDS
    ]
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(sorted(unknown)[:6]))
    source = payload.get("source", "sample")
    if not isinstance(source, str):
        raise ApiError(400, "source_not_available", "invalid_source")
    if source != "sample":
        if source not in drivers_module.REAL_SOURCES:
            raise ApiError(400, "source_not_available", "unknown_source")
        return _start_real_run(state, payload, source)
    if payload.get("options") is not None:
        raise ApiError(400, "field_not_allowed", "options")
    pack_name, pack_version = _parse_run_pack(payload)
    marker = _text_field(payload.get("marker"), "marker", limit=120)
    goal = _text_field(payload.get("goal"), "goal", limit=500)
    city = _text_field(payload.get("city"), "city", limit=64)
    now = datetime.now().astimezone()
    guard = RiskGuard(state.context)
    risk = guard.status(now)
    if not risk.get("can_start_round"):
        reason = risk.get("blocked_reason") or "risk_blocked"
        detail = reason
        if reason == "wall":
            wall_reason = risk.get("wall_reason")
            if wall_reason:
                detail = "wall: %s" % str(wall_reason)[:200]
        raise ApiError(409, "risk_blocked", detail)
    pack = _load_pack(state, pack_name, pack_version)
    task_id = _run_task_id(payload, pack)
    frozen_task, frozen_packs = _frozen_task_binding(state, task_id)
    requested_pack = {(pack.name, pack.version)}
    if frozen_packs and frozen_packs != requested_pack and _task_has_real_run(state, task_id):
        _check_task_pack_match((pack.name, pack.version), frozen_packs)
    # Synthetic sample keeps its 2A behavior of running a second pack under the
    # same task id for original-batch rejudge tests; real source runs are frozen.
    task = runs_module.sample_task_document(
        pack, task_id=task_id, client=state.context.client, goal=goal, city=city
    )
    built = runs_module.build_sample(pack, task, now=now, marker=marker)
    batch = built["batch"]
    observations = batch["observations"]
    run_id = runs_module.new_run_id()
    event = threading.Event()
    workspace = state.context.workspace
    with state.db_lock:
        store = Store.open(state.context)
        try:
            existing = runs_module.active_run_id(store, workspace)
            if existing is not None:
                raise ApiError(409, "run_in_progress", existing)
            store.bind_task(task_id, task["workspace_id"])
            document = runs_module.create_run(
                store,
                run_id=run_id,
                workspace=workspace,
                client=state.context.client,
                task=task,
                batch=batch,
                pack_document=runs_module.pack_snapshot(pack),
                replies=built["replies"],
                recovery_replies=built["recovery_replies"],
                marker=marker,
            )
        finally:
            store.close()
    started = False
    try:
        guard.record_round(now)
    except Exception:
        state.release_run(run_id)
        try:
            _run_finished_update(
                state,
                run_id,
                status="failed",
                stage="failed",
                error="risk_record_failed",
                counts=runs_module.initial_counts(len(observations)),
            )
        except Exception:
            pass
        raise ApiError(500, "risk_record_failed") from None
    try:
        thread = threading.Thread(
            target=_run_worker,
            args=(state, run_id, event),
            name="deepsale-run-%s" % run_id,
            daemon=True,
        )
        state.register_run(run_id, event, thread)
        thread.start()
        started = True
    except Exception as error:
        if not started:
            state.release_run(run_id)
            try:
                _run_finished_update(
                    state,
                    run_id,
                    status="failed",
                    stage="failed",
                    error="run_start_failed",
                    counts=runs_module.initial_counts(len(observations)),
                )
            except Exception:
                pass
        raise ApiError(500, "run_start_failed") from None
    return {
        "ok": True,
        "run_id": run_id,
        "run": document,
        "synthetic": True,
        "source": "sample",
        "notice": runs_module.RUN_NOTICE,
    }


def _start_real_run(state: _State, payload: dict, source: str) -> dict:
    try:
        options = source_runs.parse_options(payload.get("options"), source)
    except source_runs.OptionsError as error:
        raise ApiError(400, "invalid_options", str(error)) from None
    now = datetime.now().astimezone()
    guard = RiskGuard(state.context)
    risk = guard.status(now)
    if not risk.get("can_start_round"):
        blocked = risk.get("blocked_reason") or "risk_blocked"
        detail = blocked
        if blocked == "wall":
            wall_reason = risk.get("wall_reason")
            if wall_reason:
                detail = "wall: %s" % str(wall_reason)[:200]
        raise ApiError(409, "risk_blocked", detail)
    ready, reason = drivers_module.source_ready(source, state.context)
    if not ready:
        raise ApiError(400, "source_not_available", reason or "source_not_ready")
    if source == "tikhub" and isinstance(options, dict) and options.get("small_trial") is True:
        try:
            source_runs.validate_small_trial_cost(state.context, options)
        except source_runs.OptionsError as error:
            raise ApiError(400, "invalid_options", str(error)) from None
    try:
        llm_cfg = LLMJudgeConfig.from_workspace(state.context)
    except LLMConfigError as error:
        raise ApiError(409, "judge_not_configured", error.reason) from None
    pack_name, pack_version = _parse_run_pack(payload)
    goal = _text_field(payload.get("goal"), "goal", limit=500)
    city = _text_field(payload.get("city"), "city", limit=64)
    pack = _load_pack(state, pack_name, pack_version)
    task_id = _run_task_id(payload, pack)
    frozen_task, frozen_packs = _frozen_task_binding(state, task_id)
    _check_task_pack_match((pack.name, pack.version), frozen_packs)
    if isinstance(frozen_task, dict):
        for field, provided in (("goal", goal), ("city", city)):
            if provided is not None and provided != frozen_task.get(field):
                raise ApiError(400, "task_context_mismatch", field)
        task = _task_from_frozen(
            frozen_task,
            pack,
            state.context,
            source_platform=drivers_module.source_platform(source),
        )
        task["task_id"] = task_id
    else:
        try:
            task = source_runs.build_real_task(
                pack,
                task_id=task_id,
                client=state.context.client,
                source=source,
                goal=goal,
                city=city,
            )
        except drivers_module.DriverBuildError as error:
            raise ApiError(400, "source_not_available", error.reason) from None
    try:
        install_pack(state.context, runs_module.pack_snapshot(pack))
    except Exception as error:
        raise ApiError(
            400, "pack_install_failed", getattr(error, "code", type(error).__name__)
        ) from None
    workspace = state.context.workspace
    plan_hist = None
    plan_extra = None
    if source == "bsk":
        use_llm_planner, llm_config, query_opener = _query_planner_llm_context(
            state, llm_config=llm_cfg
        )
        task_goal = task.get("goal") if isinstance(task, dict) else None
        if (
            use_llm_planner
            and isinstance(task_goal, str)
            and task_goal.strip()
        ):
            with state.db_lock:
                store = Store.open(state.context)
                try:
                    existing = runs_module.active_run_id(store, workspace)
                    if existing is not None:
                        raise ApiError(409, "run_in_progress", existing)
                    plan_hist = query_planner.reject_histogram(
                        store,
                        pack,
                        task_id=(
                            task.get("task_id") if isinstance(task, dict) else None
                        ),
                    )
                finally:
                    store.close()
            plan_extra = _digest_plan_update(
                state,
                pack,
                task,
                options=options,
                histogram=plan_hist,
                use_llm_planner=use_llm_planner,
                llm_config=llm_config,
                opener=query_opener,
            )
    run_id = runs_module.new_run_id()
    event = threading.Event()
    counts = runs_module.initial_counts()
    with state.db_lock:
        store = Store.open(state.context)
        try:
            existing = runs_module.active_run_id(store, workspace)
            if existing is not None:
                raise ApiError(409, "run_in_progress", existing)
            store.bind_task(task_id, task["workspace_id"])
            plan_kwargs = {
                "store": store,
                "options": options,
                "rotate_untried": (source == "bsk"),
            }
            if plan_hist is not None:
                plan_kwargs["histogram"] = plan_hist
            if plan_extra is not None:
                plan_kwargs.update(
                    digested_queries=plan_extra["digested_queries"],
                    planner_mode=plan_extra["planner_mode"],
                    intent_summary=plan_extra["intent_summary"],
                    llm_fallback_reason=plan_extra["llm_fallback_reason"],
                )
            plan = query_planner.build_plan(
                state.context,
                pack,
                task,
                **plan_kwargs,
            )
            counts["queries_planned"] = len(plan.get("queries") or [])
            document = runs_module.create_run(
                store,
                run_id=run_id,
                workspace=workspace,
                client=state.context.client,
                task=task,
                batch={},
                pack_document=runs_module.pack_snapshot(pack),
                replies={},
                recovery_replies={},
                marker=None,
                source=source,
                config={"options": options, "plan": plan},
                counts=counts,
            )
        finally:
            store.close()
    try:
        guard.record_round(now)
    except Exception:
        state.release_run(run_id)
        try:
            _run_finished_update(
                state,
                run_id,
                status="failed",
                stage="failed",
                error="risk_record_failed",
                counts=counts,
            )
        except Exception:
            pass
        raise ApiError(500, "risk_record_failed") from None
    started = False
    try:
        thread = threading.Thread(
            target=_run_worker,
            args=(state, run_id, event),
            name="deepsale-run-%s" % run_id,
            daemon=True,
        )
        state.register_run(run_id, event, thread)
        thread.start()
        started = True
    except Exception:
        if not started:
            state.release_run(run_id)
            try:
                _run_finished_update(
                    state,
                    run_id,
                    status="failed",
                    stage="failed",
                    error="run_start_failed",
                    counts=counts,
                )
            except Exception:
                pass
        raise ApiError(500, "run_start_failed") from None
    return {
        "ok": True,
        "run_id": run_id,
        "run": document,
        "synthetic": False,
        "source": source,
        "notice": runs_module.run_notice(source),
    }


def stop_run(state: _State, run_id: str, payload: dict) -> dict:
    del payload
    if not RUN_ID_PATTERN.match(run_id):
        raise ApiError(404, "run_not_found", run_id)
    workspace = state.context.workspace
    with state.db_lock:
        store = Store.open(state.context)
        try:
            document = runs_module.request_stop(store, run_id, workspace)
            if document is None:
                raise ApiError(404, "run_not_found", run_id)
        finally:
            store.close()
    state.stop_run_event(run_id)
    return {
        "ok": True,
        "run_id": run_id,
        "stop_requested": bool(document.get("stop_requested")),
        "run": document,
        "notice": "停止请求已记录；后台任务会在当前步骤结束后停止。",
    }


def _task_snapshot_candidates(store, lead_id: int, task_id: str) -> list:
    rows = store._connection.execute(
        "SELECT b.snapshot_json FROM batches b WHERE b.task_id = ? AND EXISTS "
        "(SELECT 1 FROM observations o WHERE o.batch_id = b.batch_id AND o.source_id = "
        "(SELECT source_id FROM leads WHERE lead_id = ?)) ORDER BY b.rowid DESC",
        (task_id, lead_id),
    ).fetchall()
    snapshots = []
    for row in rows:
        try:
            snapshot = json.loads(row["snapshot_json"])
        except (TypeError, ValueError):
            continue
        if isinstance(snapshot, dict):
            snapshots.append(snapshot)
    if not snapshots:
        task = _task_snapshot(store, task_id)
        if isinstance(task, dict):
            snapshots.append({"task": task})
    return snapshots


def _pack_reference(task: dict, snapshot: dict) -> tuple:
    pack = task.get("pack") if isinstance(task, dict) else None
    if isinstance(pack, dict):
        name = pack.get("name")
        version = pack.get("version")
        if isinstance(name, str) and isinstance(version, str):
            return name, version
    if isinstance(pack, str) and "@" in pack:
        name, _, version = pack.partition("@")
        return name.strip(), version.strip()
    declared = snapshot.get("task_snapshot") if isinstance(snapshot, dict) else None
    if isinstance(declared, dict):
        text = declared.get("pack")
        if isinstance(text, str) and "@" in text:
            name, _, version = text.partition("@")
            return name.strip(), version.strip()
    return None, None


def _rejudge_queue_items(store, state: _State) -> list:
    items = rejudge_module.queue(store)
    enriched = []
    for item in items:
        lead_row = store._connection.execute(
            "SELECT l.code, l.task_id, l.client FROM leads l WHERE l.lead_id = ?",
            (item["lead_id"],),
        ).fetchone()
        lead = store.lead_context(item["lead_id"]) or {}
        pack_name = None
        pack_version = None
        for snapshot in _task_snapshot_candidates(store, item["lead_id"], lead.get("task_id") or ""):
            task = snapshot.get("task") if isinstance(snapshot, dict) else None
            name, version = _pack_reference(task if isinstance(task, dict) else {}, snapshot)
            if name and version:
                pack_name, pack_version = name, version
                break
        is_comment = lead.get("object_type") == "comment"
        enriched.append(
            {
                "judgment_id": int(item["judgment_id"]),
                "lead_id": int(item["lead_id"]),
                "lead_code": lead_row["code"] if lead_row is not None else None,
                "task_id": lead_row["task_id"] if lead_row is not None else None,
                "content_revision": lead.get("content_revision"),
                "object_key": lead.get("object_key"),
                "platform": lead.get("platform"),
                "object_type": lead.get("object_type"),
                "source_url": "" if is_comment else lead.get("canonical_url"),
                "parent_source_url": lead.get("canonical_url") if is_comment else "",
                "comment_locator": lead.get("comment_locator"),
                "text": lead.get("text"),
                "error_code": item.get("error_code"),
                "attempts": item.get("attempts"),
                "failure_reason": item.get("failure_reason"),
                "rules_fingerprint": item.get("rules_fingerprint"),
                "judge_version": item.get("judge_version"),
                "failure_count": int(item.get("failure_count") or 0),
                "last_failure_at": item.get("last_failure_at"),
                "next_retry_at": item.get("next_retry_at"),
                "auto_rejudge_exhausted": bool(
                    item.get("auto_rejudge_exhausted")
                )
                or int(item.get("failure_count") or 0)
                >= rejudge_module.MAX_AUTO_REJUDGE_ATTEMPTS,
                "rejudge_exhausted": bool(
                    item.get("auto_rejudge_exhausted")
                )
                or int(item.get("failure_count") or 0)
                >= rejudge_module.MAX_AUTO_REJUDGE_ATTEMPTS,
                "pack": (
                    {"name": pack_name, "version": pack_version}
                    if pack_name and pack_version
                    else None
                ),
            }
        )
    return enriched


def rejudge_queue_payload(state: _State) -> dict:
    with state.db_lock:
        store = Store.open(state.context)
        try:
            items = _rejudge_queue_items(store, state)
        finally:
            store.close()
    return {
        "ok": True,
        "queue": items,
        "count": len(items),
        "notice": REJUDGE_NOTICE,
    }


def _resolve_rejudge_spec(state: _State, store, item: dict, now: datetime) -> tuple:
    """Return (spec, clean_task) for the original task/version; None when stale."""
    lead_row = store._connection.execute(
        "SELECT task_id FROM leads WHERE lead_id = ?", (item["lead_id"],)
    ).fetchone()
    task_id = lead_row["task_id"] if lead_row is not None else None
    clean_task = None
    fallback_spec = None
    fallback_task = None
    if task_id:
        for snapshot in _task_snapshot_candidates(store, item["lead_id"], task_id):
            task = snapshot.get("task")
            if not isinstance(task, dict):
                continue
            name, version = _pack_reference(task, snapshot)
            if not name or not version:
                continue
            pack = _try_load_pack(state, name, version)
            if pack is None:
                continue
            try:
                spec = extract_task_spec(task, pack, clock=now)
            except Exception:
                continue
            if fallback_spec is None:
                fallback_spec = spec
                fallback_task = task
            if spec.rules_fingerprint == item.get("rules_fingerprint"):
                return spec, task
    return fallback_spec, fallback_task


def _rejudge_apply_claimed(store, item: dict, spec, judge_client, *, now=None) -> dict:
    judgment_id = int(item["judgment_id"])
    claim_id = "rejudge-%s" % secrets.token_hex(8)
    explicit_now = now if isinstance(now, datetime) else None
    moment = explicit_now if explicit_now is not None else datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.now().astimezone().tzinfo)
    claimed = store.claim_rejudge_item(
        judgment_id,
        claim_id,
        moment.isoformat(timespec="seconds"),
        (moment - timedelta(minutes=5)).isoformat(timespec="seconds"),
    )
    if not claimed:
        return {
            "judgment_id": judgment_id,
            "status": "skipped",
            "model_calls": 0,
            "reason": "rejudge_in_progress",
        }
    try:
        if explicit_now is not None:
            return rejudge_module.apply(
                store, item, spec, judge_client, claim_id=claim_id, now=moment
            )
        return rejudge_module.apply(
            store, item, spec, judge_client, claim_id=claim_id
        )
    finally:
        try:
            store.release_rejudge_claim(judgment_id, claim_id)
        except Exception:
            pass


def rejudge_run_payload(state: _State, payload: dict) -> dict:
    extra = [key for key in payload if key not in REJUDGE_PAYLOAD_FIELDS and key != "task_id"]
    if extra:
        raise ApiError(400, "field_not_allowed", ",".join(sorted(extra)[:6]))
    requested_task = None
    if "task_id" in payload:
        raw_task = payload.get("task_id")
        if not isinstance(raw_task, str) or not raw_task.strip():
            raise ApiError(400, "invalid_task_id")
        try:
            requested_task = validate_identifier(raw_task.strip(), "task_id")
        except ValueError as error:
            raise ApiError(400, "invalid_task_id", str(error)) from None
    override = payload.get("replies")
    if override is not None and not isinstance(override, dict):
        raise ApiError(400, "replies_must_be_an_object")
    workspace = state.context.workspace
    now = datetime.now().astimezone()
    started = time.monotonic()
    results = []
    total_calls = 0
    with state.db_lock:
        store = Store.open(state.context)
        try:
            if requested_task is not None:
                exists = store._connection.execute(
                    "SELECT 1 FROM tasks WHERE task_id = ? AND client = ?",
                    (requested_task, state.context.client),
                ).fetchone()
                if exists is None:
                    raise ApiError(404, "task_not_found", requested_task)
            queue_items = rejudge_module.queue(store)
            if requested_task is not None:
                allowed_lead_ids = {
                    int(row["lead_id"])
                    for row in store._connection.execute(
                        "SELECT lead_id FROM leads WHERE task_id = ?",
                        (requested_task,),
                    ).fetchall()
                }
                items = [
                    item
                    for item in queue_items
                    if int(item["lead_id"]) in allowed_lead_ids
                ]
            else:
                items = queue_items
            real_items = [
                item
                for item in items
                if isinstance(item.get("judge_version"), str)
                and item.get("judge_version", "").startswith("llm:")
            ]
            if override is not None and real_items:
                raise ApiError(400, "replies_not_allowed_for_real_judge")
            real_client = None
            if real_items:
                try:
                    real_client = build_judge_client_from_workspace(
                        state.context,
                        opener=getattr(state.settings, "llm_opener", None),
                    )
                    real_client = source_runs._ReleasingJudgeClient(
                        real_client, state.db_lock
                    )
                except LLMConfigError:
                    real_client = None
            for item in items:
                if results and time.monotonic() - started >= REJUDGE_SYNC_BUDGET_S:
                    # Keep one synchronous rejudge request bounded well below
                    # the sidebar proxy timeout; the rest stay queued for the
                    # next explicit human request.
                    break
                lead_row = store._connection.execute(
                    "SELECT code, task_id FROM leads WHERE lead_id = ?",
                    (item["lead_id"],),
                ).fetchone()
                spec, task = _resolve_rejudge_spec(state, store, item, now)
                if spec is None:
                    outcome = {
                        "judgment_id": int(item["judgment_id"]),
                        "status": "skipped",
                        "model_calls": 0,
                        "reason": "pack_version_unavailable",
                    }
                elif isinstance(item.get("judge_version"), str) and item.get(
                    "judge_version", ""
                ).startswith("llm:"):
                    if real_client is None:
                        outcome = {
                            "judgment_id": int(item["judgment_id"]),
                            "status": "skipped",
                            "model_calls": 0,
                            "reason": "judge_not_configured",
                        }
                    else:
                        outcome = _rejudge_apply_claimed(
                            store, item, spec, real_client
                        )
                else:
                    if override is not None:
                        replies = override
                    else:
                        original_batch = store.matching_batch_for_lead(
                            int(item["lead_id"]), int(item["content_id"])
                        )
                        if original_batch is not None:
                            recovery = runs_module.recovery_replies_for_batch(
                                store, original_batch, workspace
                            )
                        else:
                            recovery = runs_module.recovery_replies_for_task(
                                store,
                                lead_row["task_id"] if lead_row is not None else "",
                                workspace,
                            )
                        if recovery is not None:
                            replies = recovery
                        elif state.settings.replies is not None:
                            replies = state.settings.replies
                        else:
                            replies = sample.sample_replies()
                    judge_client = sample.ReplayJudge(replies)
                    outcome = _rejudge_apply_claimed(
                        store, item, spec, judge_client
                    )
                total_calls += int(outcome.get("model_calls", 0) or 0)
                enriched = dict(outcome)
                enriched["lead_code"] = lead_row["code"] if lead_row is not None else None
                enriched["task_id"] = lead_row["task_id"] if lead_row is not None else None
                results.append(enriched)
            remaining = len(rejudge_module.queue(store))
        finally:
            store.close()
    return {
        "ok": True,
        "processed": len(results),
        "results": results,
        "model_calls": total_calls,
        "remaining": remaining,
        "notice": REJUDGE_NOTICE,
    }


SCHEDULE_TERMINAL_STATUSES = ("completed", "stopped", "failed", "interrupted")
SCHEDULED_QUERY_COOLDOWN_S = 7200


def scheduled_rejudge_tick(
    state: _State,
    *,
    now=None,
    limit: int | None = None,
    stop_event=None,
) -> dict:
    """Bounded automatic digestion of due ``needs_rejudge`` rows.

    Only rows that are due, below the automatic attempt ceiling and not
    protected by a human decision or delivery are touched. A walled workspace
    or an unconfigured LLM causes zero model calls.
    """
    moment = now if isinstance(now, datetime) else datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.now().astimezone().tzinfo)
    try:
        bound = (
            int(limit)
            if limit is not None
            else int(getattr(state.settings, "max_rejudge_per_tick", rejudge_module.DEFAULT_MAX_REJUDGE_PER_TICK))
        )
    except (TypeError, ValueError):
        bound = rejudge_module.DEFAULT_MAX_REJUDGE_PER_TICK
    bound = max(0, min(20, bound))
    context = state.context
    try:
        risk = RiskGuard(context).status(moment)
    except Exception:
        risk = {"walled": True, "abnormal": True}
    if risk.get("walled") or risk.get("abnormal"):
        return {
            "ok": True,
            "status": "skipped_risk_wall",
            "processed": 0,
            "results": [],
            "model_calls": 0,
            "remaining": None,
            "exhausted": 0,
            "limit": bound,
            "now": moment.isoformat(timespec="seconds"),
        }
    if bound <= 0 or not context.db_path.exists():
        remaining = 0
        exhausted = 0
        if context.db_path.exists():
            try:
                with state.db_lock:
                    store = Store.open(context)
                    try:
                        queue_now = rejudge_module.queue(store)
                        remaining = len(queue_now)
                        exhausted = sum(
                            1
                            for item in queue_now
                            if bool(item.get("auto_rejudge_exhausted"))
                            or int(item.get("failure_count") or 0)
                            >= rejudge_module.MAX_AUTO_REJUDGE_ATTEMPTS
                        )
                    finally:
                        store.close()
            except Exception:
                pass
        return {
            "ok": True,
            "status": "bounded_zero" if bound <= 0 else "skipped_no_queue",
            "processed": 0,
            "results": [],
            "model_calls": 0,
            "remaining": remaining,
            "exhausted": exhausted,
            "limit": bound,
            "now": moment.isoformat(timespec="seconds"),
        }
    results = []
    total_calls = 0
    remaining = 0
    exhausted = 0
    with state.db_lock:
        store = Store.open(context)
        try:
            items = rejudge_module.due_items(
                store,
                now=moment,
                max_attempts=rejudge_module.MAX_AUTO_REJUDGE_ATTEMPTS,
                limit=bound,
            )
            real_items = [
                item
                for item in items
                if isinstance(item.get("judge_version"), str)
                and item.get("judge_version", "").startswith("llm:")
            ]
            real_client = None
            real_error = None
            if real_items:
                try:
                    real_client = build_judge_client_from_workspace(
                        context,
                        opener=getattr(state.settings, "llm_opener", None),
                        should_stop=(
                            stop_event.is_set
                            if stop_event is not None
                            else None
                        ),
                    )
                    real_client = source_runs._ReleasingJudgeClient(
                        real_client, state.db_lock
                    )
                except LLMConfigError as error:
                    real_client = None
                    real_error = error.reason
            for item in items:
                if stop_event is not None and stop_event.is_set():
                    break
                try:
                    current_risk = RiskGuard(context).status(moment)
                except Exception:
                    current_risk = {"walled": True, "abnormal": True}
                if current_risk.get("walled") or current_risk.get("abnormal"):
                    break
                lead_row = store._connection.execute(
                    "SELECT code, task_id FROM leads WHERE lead_id = ?",
                    (item["lead_id"],),
                ).fetchone()
                spec, task = _resolve_rejudge_spec(state, store, item, moment)
                if spec is None:
                    outcome = {
                        "judgment_id": int(item["judgment_id"]),
                        "status": "skipped",
                        "model_calls": 0,
                        "reason": "pack_version_unavailable",
                    }
                elif isinstance(item.get("judge_version"), str) and item.get(
                    "judge_version", ""
                ).startswith("llm:"):
                    if real_client is None:
                        outcome = {
                            "judgment_id": int(item["judgment_id"]),
                            "status": "skipped",
                            "model_calls": 0,
                            "reason": "judge_not_configured",
                            "detail": real_error,
                        }
                    else:
                        outcome = _rejudge_apply_claimed(
                            store, item, spec, real_client, now=moment
                        )
                else:
                    original_batch = store.matching_batch_for_lead(
                        int(item["lead_id"]), int(item["content_id"])
                    )
                    if original_batch is not None:
                        recovery = runs_module.recovery_replies_for_batch(
                            store, original_batch, context.workspace
                        )
                    else:
                        recovery = runs_module.recovery_replies_for_task(
                            store,
                            lead_row["task_id"] if lead_row is not None else "",
                            context.workspace,
                        )
                    if recovery is not None:
                        replies = recovery
                    elif state.settings.replies is not None:
                        replies = state.settings.replies
                    else:
                        replies = sample.sample_replies()
                    judge_client = sample.ReplayJudge(replies)
                    outcome = _rejudge_apply_claimed(
                        store, item, spec, judge_client, now=moment
                    )
                total_calls += int(outcome.get("model_calls", 0) or 0)
                enriched = dict(outcome)
                enriched["lead_code"] = (
                    lead_row["code"] if lead_row is not None else None
                )
                enriched["task_id"] = (
                    lead_row["task_id"] if lead_row is not None else None
                )
                results.append(enriched)
            queue_now = rejudge_module.queue(store)
            remaining = len(queue_now)
            exhausted = sum(
                1
                for item in queue_now
                if bool(item.get("auto_rejudge_exhausted"))
                or int(item.get("failure_count") or 0)
                >= rejudge_module.MAX_AUTO_REJUDGE_ATTEMPTS
            )
        finally:
            store.close()
    return {
        "ok": True,
        "status": "completed",
        "processed": len(results),
        "results": results,
        "model_calls": total_calls,
        "remaining": remaining,
        "exhausted": exhausted,
        "limit": bound,
        "now": moment.isoformat(timespec="seconds"),
    }


def _scheduler_stop_active_runs(state: _State, run_id=None) -> None:
    """Stop only the scheduled run owned by one scheduler tick.

    Manual runs are not touched here: normal engine shutdown marks them
    ``interrupted`` through ``state.shutdown_runs()`` exactly as before.
    """
    if not isinstance(run_id, str) or not run_id:
        return
    try:
        stop_run(state, run_id, {})
    except Exception:
        state.stop_run_event(run_id)


def _service_scheduler_runner(
    state: _State, rule: dict, stop_event=None, active_holder=None
) -> dict:
    if stop_event is not None and stop_event.is_set():
        return {"status": "stopped"}
    source = rule.get("source") or "bsk"
    pack = rule.get("pack") or {}
    options = dict(rule.get("options") or {})
    if source == "bsk":
        try:
            configured_cooldown = int(options.get("query_cooldown_s") or 0)
        except (TypeError, ValueError):
            configured_cooldown = 0
        options["query_cooldown_s"] = max(
            configured_cooldown, SCHEDULED_QUERY_COOLDOWN_S
        )
    if source == "sample":
        options = {}
    payload = {
        "pack": {"name": pack.get("name"), "version": pack.get("version")},
        "source": source,
    }
    if source != "sample":
        payload["options"] = options
    if rule.get("goal") is not None:
        payload["goal"] = rule.get("goal")
    if rule.get("city") is not None:
        payload["city"] = rule.get("city")
    try:
        started = start_run(state, payload)
    except ApiError as error:
        if error.code == "run_in_progress":
            return {"status": "skipped_busy", "existing_run_id": error.detail}
        if error.code == "risk_blocked":
            return {"status": "skipped_risk_wall", "error": error.detail}
        return {
            "status": "failed",
            "error": "%s:%s" % (error.code, error.detail),
        }
    except Exception as error:
        return {
            "status": "failed",
            "error": "%s: %s" % (type(error).__name__, str(error)[:200]),
        }
    run_id = started.get("run_id")
    if not isinstance(run_id, str):
        return {"status": "failed", "error": "run_start_missing"}
    if isinstance(active_holder, dict):
        active_holder["run_id"] = run_id
    try:
        stop_sent = False
        stop_deadline = None
        terminal = None
        counts = {}
        while True:
            want_stop = (
                (stop_event is not None and stop_event.is_set())
                or state.shutdown_event.is_set()
            )
            if want_stop and not stop_sent:
                stop_sent = True
                stop_deadline = time.monotonic() + 10.0
                try:
                    stop_run(state, run_id, {})
                except Exception:
                    state.stop_run_event(run_id)
            with state.db_lock:
                store = Store.open(state.context)
                try:
                    row = runs_module.get_run_row(
                        store, run_id, state.context.workspace
                    )
                    status = row["status"] if row is not None else "failed"
                    counts = {}
                    if row is not None:
                        try:
                            counts = json.loads(row["counts_json"] or "{}")
                        except (TypeError, ValueError):
                            counts = {}
                finally:
                    store.close()
            if status in SCHEDULE_TERMINAL_STATUSES:
                terminal = status
                break
            if (
                stop_sent
                and stop_deadline is not None
                and time.monotonic() >= stop_deadline
            ):
                terminal = "stopped"
                break
            wait_event = stop_event or state.shutdown_event
            if wait_event is not None:
                wait_event.wait(0.05)
            else:
                time.sleep(0.05)
        return {
            "status": terminal or "completed",
            "run_id": run_id,
            "counts": counts,
        }
    finally:
        if (
            isinstance(active_holder, dict)
            and active_holder.get("run_id") == run_id
        ):
            active_holder["run_id"] = None


def _service_scheduler_rejudge_runner(state: _State, now, limit, stop_event=None) -> dict:
    return scheduled_rejudge_tick(
        state, now=now, limit=limit, stop_event=stop_event
    )


def _build_workspace_scheduler(state: _State):
    settings = state.settings
    active_holder = {"run_id": None}
    if settings.scheduler_runner is not None:
        runner = settings.scheduler_runner
    else:
        runner = lambda rule, stop_event=None: _service_scheduler_runner(
            state, rule, stop_event, active_holder
        )
    rejudge_runner = settings.scheduler_rejudge_runner or (
        lambda now, limit, stop_event=None: _service_scheduler_rejudge_runner(
            state, now, limit, stop_event
        )
    )

    def active_run_check():
        try:
            active_ids = state.active_run_ids()
        except Exception:
            active_ids = []
        if active_ids:
            return active_ids[0]
        if not state.context.db_path.exists():
            return None
        with state.db_lock:
            store = Store.open(state.context)
            try:
                return runs_module.active_run_id(
                    store, state.context.workspace
                )
            finally:
                store.close()

    def stop_run_callback(run_id=None):
        target = run_id or active_holder.get("run_id")
        _scheduler_stop_active_runs(state, target)

    return scheduler_module.WorkspaceScheduler(
        state.context,
        clock=settings.scheduler_clock,
        runner=runner,
        rejudge_runner=rejudge_runner,
        poll_interval=settings.scheduler_poll_interval,
        rejudge_interval_s=settings.scheduler_rejudge_interval_s,
        max_rejudge_per_tick=settings.max_rejudge_per_tick,
        active_run_check=active_run_check,
        stop_run=stop_run_callback,
        recover=True,
    )


def _scheduler_for_state(state: _State):
    scheduler = getattr(state, "scheduler", None)
    if scheduler is None:
        scheduler = _build_workspace_scheduler(state)
        state.scheduler = scheduler
    return scheduler


def _schedule_call(fn) -> dict:
    try:
        return fn()
    except scheduler_module.ScheduleValidationError as error:
        raise ApiError(400, "invalid_schedule", error.reason) from None
    except scheduler_module.ScheduleNotFound as error:
        raise ApiError(404, "schedule_not_found", error.reason) from None
    except scheduler_module.ScheduleBlocked as error:
        raise ApiError(409, error.reason, error.reason) from None
    except scheduler_module.ScheduleStateError as error:
        raise ApiError(409, "schedules_state_abnormal", error.reason) from None


def _validate_schedule_pack(state: _State, payload: dict) -> None:
    if not any(key in payload for key in ("pack", "pack_name", "pack_version")):
        return
    try:
        binding = scheduler_module._pack_binding(payload)
    except scheduler_module.ScheduleValidationError:
        return
    _load_pack(state, binding["name"], binding["version"])


def schedules_payload(state: _State) -> dict:
    scheduler = _scheduler_for_state(state)

    def collect():
        rules = scheduler.list_rules()
        status = scheduler.status()
        return {
            "ok": True,
            "schedules": rules,
            "rules": rules,
            "count": len(rules),
            "scheduler_running": bool(status.get("running")),
            "scheduler": status,
            "notice": "定时任务仅在本工作区引擎进程内运行并持久化于 schedules/；定时触发只读采集/补判，绝不自动授权或推送卡片。",
        }

    return _schedule_call(collect)


def create_schedule_payload(state: _State, payload: dict) -> dict:
    unknown = sorted(set(payload) - SCHEDULE_PAYLOAD_FIELDS)
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    _validate_schedule_pack(state, payload)
    scheduler = _scheduler_for_state(state)
    rule = _schedule_call(lambda: scheduler.create_rule(payload))
    return {
        "ok": True,
        "schedule": rule,
        "rule": rule,
        "notice": "规则已保存至本工作区 schedules/；默认不自动授权或外发。",
    }


def update_schedule_payload(
    state: _State, schedule_id: str, payload: dict
) -> dict:
    unknown = sorted(set(payload) - SCHEDULE_PAYLOAD_FIELDS)
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    _validate_schedule_pack(state, payload)
    scheduler = _scheduler_for_state(state)
    rule = _schedule_call(lambda: scheduler.update_rule(schedule_id, payload))
    return {
        "ok": True,
        "schedule": rule,
        "rule": rule,
        "notice": "规则已更新；真实安全验证墙未解除时拒绝重新启用。",
    }


def delete_schedule_payload(state: _State, schedule_id: str) -> dict:
    scheduler = _scheduler_for_state(state)
    rule = _schedule_call(lambda: scheduler.delete_rule(schedule_id))
    return {
        "ok": True,
        "deleted": True,
        "schedule": rule,
        "rule": rule,
        "notice": "规则已删除；已产生的运行记录保持不变。",
    }


def trigger_schedule_payload(
    state: _State, schedule_id: str, payload: dict | None = None
) -> dict:
    payload = payload or {}
    unknown = sorted(
        set(payload) - (SCHEDULE_PAYLOAD_FIELDS | {"confirm", "reason"})
    )
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    scheduler = _scheduler_for_state(state)
    result = _schedule_call(lambda: scheduler.trigger_rule(schedule_id))
    return {
        "ok": True,
        "triggered": bool(result.get("triggered")),
        "status": result.get("status"),
        "run_id": result.get("run_id"),
        "schedule": result.get("rule"),
        "rule": result.get("rule"),
        "detail": result.get("detail") or {},
        "existing_run_id": result.get("existing_run_id"),
        "notice": "立即试跑一次：同样走工作区互斥锁、熔断与冷却约束，0 自动推卡。",
    }


def _lead_copy_card(state: _State, store, lead: dict, *, regenerate: bool = False) -> dict:
    pack, document, info = card_copy.resolve_lead_pack(
        store,
        lead,
        context=state.context,
        builtin_packs_dir=_builtin_packs_dir(state),
    )
    return card_copy.generate_card_copy(
        store,
        lead,
        pack=pack,
        pack_document=document,
        pack_info=info,
        context=state.context,
        builtin_packs_dir=_builtin_packs_dir(state),
        regenerate=regenerate,
        allow_llm=True,
        llm_opener=getattr(state.settings, "llm_opener", None),
    )


def lead_copy_payload(state: _State, raw_ref: str, payload: dict, *, regenerate: bool = False) -> dict:
    unknown = sorted(key for key in payload if key not in LEAD_COPY_FIELDS)
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    if "actor" in payload and payload.get("actor") != "human":
        raise ApiError(403, "unauthorized_actor")
    requested_regenerate = payload.get("regenerate")
    if isinstance(requested_regenerate, str):
        flag = requested_regenerate.strip().casefold()
        if flag in ("1", "true", "yes"):
            requested_regenerate = True
        elif flag in ("", "0", "false", "no"):
            requested_regenerate = False
        else:
            raise ApiError(400, "invalid_regenerate")
    if requested_regenerate is not None and not isinstance(requested_regenerate, bool):
        raise ApiError(400, "invalid_regenerate")
    chosen_regenerate = bool(regenerate or requested_regenerate is True)
    task_id = _text_field(payload.get("task_id"), "task_id", limit=80)
    with state.db_lock:
        store = Store.open(state.context)
        try:
            lead = _resolve_lead_reference(store, raw_ref, task_id)
            if lead.get("client_id") != state.context.client:
                raise ApiError(403, "client_mismatch")
            card = _lead_copy_card(state, store, lead, regenerate=chosen_regenerate)
        finally:
            store.close()
    from_cache = bool(card.get("from_cache"))
    body = dict(card)
    body.update(
        {
            "ok": True,
            "copy": card,
            "card": card,
            "from_cache": from_cache,
            "regenerated": chosen_regenerate and not from_cache,
            "notice": "情报卡仅基于本工作区原帖、判官结论、行业包与本工作区历史成单案例生成。",
        }
    )
    return body


def settings_sinks_payload(state: _State) -> dict:
    try:
        summary = sinks_config.sinks_summary(state.context)
    except sinks_config.SinkConfigError:
        raise ApiError(409, "sinks_config_abnormal") from None
    return {
        "ok": True,
        "feishu": summary["config"]["feishu"],
        "wecom": summary["config"]["wecom"],
        "credentials": summary["credentials"],
        "config": summary["config"],
        "notice": "凭据仅存于本工作区 secrets.env（chmod 600），接口只返回脱敏前缀，绝不回显完整凭据。",
    }


_CREDENTIAL_ALIASES = {
    "feishu_app_id": sinks_config.FEISHU_APP_ID_KEY,
    "app_id": sinks_config.FEISHU_APP_ID_KEY,
    "feishu_app_secret": sinks_config.FEISHU_APP_SECRET_NAME,
    "app_secret": sinks_config.FEISHU_APP_SECRET_NAME,
    "wecom_webhook": sinks_config.WECOM_WEBHOOK_KEY,
    "webhook": sinks_config.WECOM_WEBHOOK_KEY,
    "wecom_secret": sinks_config.WECOM_SECRET_NAME,
    "secret": sinks_config.WECOM_SECRET_NAME,
}


def update_sinks_payload(state: _State, payload: dict) -> dict:
    unknown = sorted(key for key in payload if key not in SETTINGS_SINKS_FIELDS)
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    if payload.get("actor") != "human":
        raise ApiError(403, "unauthorized_actor")
    if "confirm" in payload and payload.get("confirm") is not True:
        raise ApiError(403, "confirmation_required")
    credential_updates: dict[str, str] = {}

    def add_credential(key, value) -> None:
        if isinstance(value, (dict, list, bool)) or value is None:
            raise ApiError(400, "invalid_credential_value", key)
        text = str(value)
        if any(ord(character) < 32 for character in text):
            raise ApiError(400, "invalid_credential_value", key)
        credential_updates[key] = text.strip()

    raw_credentials = payload.get("credentials")
    if raw_credentials is not None:
        if not isinstance(raw_credentials, dict):
            raise ApiError(400, "invalid_credentials")
        for key, value in raw_credentials.items():
            name = _CREDENTIAL_ALIASES.get(str(key).casefold(), str(key))
            if name not in sinks_config.CREDENTIAL_KEYS:
                raise ApiError(400, "field_not_allowed", str(key))
            add_credential(name, value)
    for key in sinks_config.CREDENTIAL_KEYS:
        if key in payload:
            add_credential(key, payload.get(key))

    try:
        existing = sinks_config.read_sinks_config(state.context)
    except sinks_config.SinkConfigError:
        raise ApiError(409, "sinks_config_abnormal") from None
    next_config = {
        "feishu": dict(existing.get("feishu") or {}),
        "wecom": dict(existing.get("wecom") or {}),
    }
    config_changed = False
    raw_feishu = payload.get("feishu")
    if raw_feishu is not None:
        if not isinstance(raw_feishu, dict):
            raise ApiError(400, "invalid_feishu_config")
        allowed_feishu = set(sinks_config.FEISHU_FIELDS) | {
            "app_id",
            "app_secret",
        }
        bad = sorted(key for key in raw_feishu if key not in allowed_feishu)
        if bad:
            raise ApiError(400, "field_not_allowed", ",".join(bad[:6]))
        for key in ("app_id", "app_secret"):
            if key in raw_feishu:
                add_credential(_CREDENTIAL_ALIASES[key], raw_feishu.get(key))
        for key in sinks_config.FEISHU_FIELDS:
            if key in raw_feishu:
                next_config["feishu"][key] = raw_feishu[key]
        config_changed = True
    raw_wecom = payload.get("wecom")
    if raw_wecom is not None:
        if not isinstance(raw_wecom, dict):
            raise ApiError(400, "invalid_wecom_config")
        allowed_wecom = set(sinks_config.WECOM_FIELDS) | {"webhook", "secret"}
        bad = sorted(key for key in raw_wecom if key not in allowed_wecom)
        if bad:
            raise ApiError(400, "field_not_allowed", ",".join(bad[:6]))
        for key in ("webhook", "secret"):
            if key in raw_wecom:
                add_credential(_CREDENTIAL_ALIASES[key], raw_wecom.get(key))
        for key in sinks_config.WECOM_FIELDS:
            if key in raw_wecom:
                next_config["wecom"][key] = raw_wecom[key]
        config_changed = True
    if config_changed:
        try:
            sinks_config.write_sinks_config(state.context, next_config)
        except sinks_config.SinkConfigError as error:
            raise ApiError(400, "invalid_sinks_config", str(error)) from None
        except (WorkspaceError, OSError):
            raise ApiError(409, "sinks_config_write_failed") from None
    if credential_updates:
        try:
            sinks_config.update_credentials(state.context, credential_updates)
        except ValueError as error:
            raise ApiError(400, str(error)) from None
        except (WorkspaceError, OSError):
            raise ApiError(409, "secrets_write_failed") from None
    return settings_sinks_payload(state)


def _feishu_credentials(state: _State) -> tuple[str, str]:
    app_id = sinks_config.read_credential(state.context, sinks_config.FEISHU_APP_ID_KEY)
    secret = sinks_config.read_credential(state.context, sinks_config.FEISHU_APP_SECRET_NAME)
    if not app_id or not secret:
        raise ApiError(409, "feishu_not_configured", "请先在本工作区配置飞书应用凭据")
    return app_id, secret


def feishu_chats_payload(state: _State) -> dict:
    app_id, secret = _feishu_credentials(state)
    result = list_bot_chats(
        app_id,
        secret,
        opener=getattr(state.settings, "feishu_opener", None),
    )
    return {
        "ok": bool(result.get("ok")),
        "chats": result.get("chats") or [],
        "has_more": bool(result.get("has_more")),
        "error": result.get("error"),
        "notice": "群列表仅从本工作区应用凭据读取；不返回任何凭据内容。",
    }


def feishu_ws_payload(state: _State, payload: dict) -> dict:
    unknown = sorted(key for key in payload if key not in SINKS_WS_FIELDS)
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    if "actor" in payload and payload.get("actor") != "human":
        raise ApiError(403, "unauthorized_actor")
    action = payload.get("action")
    if action not in ("start", "stop", "status"):
        raise ApiError(400, "invalid_ws_action")
    workspace_id = state.context.workspace
    if action == "status":
        manager = state.ws_manager
        if manager is None:
            scope_workspace = workspace_id
            return {
                "ok": True,
                "running": False,
                "status": "stopped",
                "workspaces": {
                    scope_workspace: {
                        "workspace_id": scope_workspace,
                        "client_id": state.context.client,
                        "status": "stopped",
                        "running": False,
                    }
                },
                "loop_thread_alive": False,
                "notice": "长连接管理器尚未启动。",
            }
        result = manager.status(workspace_id)
        result["notice"] = "长连接状态仅显示本工作区实例与脱敏应用前缀。"
        return result
    manager = state.feishu_ws_manager()
    if action == "start":
        _feishu_credentials(state)
        try:
            result = manager.start_workspace(
                state.context,
                opener=getattr(state.settings, "feishu_opener", None),
            )
        except FeishuWSConfigError as error:
            raise ApiError(400, str(error)) from None
        return {
            "ok": result.get("status") != "failed",
            **result,
            "workspaces": {workspace_id: result},
            "loop_thread_alive": bool(manager.status().get("loop_thread_alive")),
            "notice": "飞书长连接已按本工作区应用凭据启动，零域名、零公网回调。",
        }
    result = manager.stop_workspace(workspace_id)
    overall = manager.status()
    return {
        **result,
        "ok": True,
        "workspaces": {workspace_id: dict(result)},
        "loop_thread_alive": bool(overall.get("loop_thread_alive")),
        "notice": "已停止本工作区飞书长连接。",
    }


def _sink_test_target(payload: dict, config: dict) -> str:
    raw = payload.get("sink") or payload.get("target") or "feishu"
    if not isinstance(raw, str):
        raise ApiError(400, "invalid_sink")
    key = raw.strip().casefold()
    mapping = {
        "feishu": "feishu_im",
        "feishu_im": "feishu_im",
        "wecom": "wecom_app"
        if str((config.get("wecom") or {}).get("mode") or "") == "app"
        else "wecom_webhook",
        "wecom_webhook": "wecom_webhook",
        "wecom_app": "wecom_app",
    }
    target = mapping.get(key)
    if target is None:
        raise ApiError(400, "invalid_sink")
    return target


def sink_test_payload(state: _State, payload: dict) -> dict:
    unknown = sorted(key for key in payload if key not in SINKS_TEST_FIELDS)
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(unknown[:6]))
    if "actor" in payload and payload.get("actor") != "human":
        raise ApiError(403, "unauthorized_actor")
    try:
        config = sinks_config.read_sinks_config(state.context)
    except sinks_config.SinkConfigError:
        raise ApiError(409, "sinks_config_abnormal") from None
    target = _sink_test_target(payload, config)
    if target == "feishu_im":
        app_id, secret = _feishu_credentials(state)
        chat_id = str((config.get("feishu") or {}).get("chat_id") or "")
        if not chat_id:
            raise ApiError(409, "feishu_chat_not_bound", "请先给机器人发一句「你好」或在设置中选择群聊")
        result = send_test_card(
            app_id,
            secret,
            chat_id,
            opener=getattr(state.settings, "feishu_opener", None),
        )
        return {
            "ok": bool(result.get("ok")),
            "target": target,
            "status": result.get("status"),
            "detail": result.get("detail") or "",
            "external_id": result.get("external_id"),
            "test_card": True,
            "business_leads": 0,
            "card": result.get("card"),
            "notice": "仅发送纯连通测试卡片，不包含任何业务线索或客户数据。",
        }
    mode = "app" if target == "wecom_app" else "webhook"
    result = send_wecom_test_message(
        context=state.context,
        opener=getattr(state.settings, "wecom_opener", None),
        mode=mode,
    )
    return {
        "ok": bool(result.get("ok")),
        "target": target,
        "status": result.get("status"),
        "detail": result.get("detail") or "",
        "test_message": True,
        "business_leads": 0,
        "notice": "仅发送纯连通测试消息，不包含任何业务线索或客户数据。",
    }


def _real_sink_ready(state: _State, target: str) -> tuple[bool, str]:
    try:
        config = sinks_config.read_sinks_config(state.context)
    except sinks_config.SinkConfigError:
        return False, "sinks_config_abnormal"
    if target == "feishu_im":
        feishu = config.get("feishu") or {}
        app_id = sinks_config.read_credential(state.context, sinks_config.FEISHU_APP_ID_KEY)
        secret = sinks_config.read_credential(
            state.context, sinks_config.FEISHU_APP_SECRET_NAME
        )
        if not feishu.get("enabled"):
            return False, "feishu_sink_disabled"
        if not app_id or not secret:
            return False, "feishu_credentials_missing"
        if not str(feishu.get("chat_id") or "").strip():
            return False, "feishu_chat_id_missing"
        return True, ""
    if target == "wecom_webhook":
        wecom = config.get("wecom") or {}
        if not wecom.get("enabled"):
            return False, "wecom_sink_disabled"
        if not sinks_config.read_credential(
            state.context, sinks_config.WECOM_WEBHOOK_KEY
        ):
            return False, "wecom_webhook_missing"
        return True, ""
    if target == "wecom_app":
        wecom = config.get("wecom") or {}
        if not wecom.get("enabled"):
            return False, "wecom_sink_disabled"
        if (
            not str(wecom.get("corp_id") or "").strip()
            or not str(wecom.get("agent_id") or "").strip()
            or not sinks_config.read_credential(
                state.context, sinks_config.WECOM_SECRET_NAME
            )
        ):
            return False, "wecom_app_credentials_missing"
        return True, ""
    return False, "target_not_real"


def _build_real_sink(state: _State, target: str):
    ready, reason = _real_sink_ready(state, target)
    if not ready:
        raise ApiError(409, "sink_not_configured", reason)
    try:
        config = sinks_config.read_sinks_config(state.context)
    except sinks_config.SinkConfigError:
        raise ApiError(409, "sinks_config_abnormal") from None
    if target == "feishu_im":
        app_id, secret = _feishu_credentials(state)
        chat_id = str((config.get("feishu") or {}).get("chat_id") or "")
        return FeishuCardSink(
            app_id,
            secret,
            chat_id,
            opener=getattr(state.settings, "feishu_opener", None),
        )
    if target == "wecom_webhook":
        return WeComWebhookSink(
            sinks_config.read_credential(
                state.context, sinks_config.WECOM_WEBHOOK_KEY
            ),
            opener=getattr(state.settings, "wecom_opener", None),
        )
    if target == "wecom_app":
        wecom = config.get("wecom") or {}
        return WeComAppSink(
            str(wecom.get("corp_id") or ""),
            wecom.get("agent_id") or "",
            sinks_config.read_credential(
                state.context, sinks_config.WECOM_SECRET_NAME
            ),
            touser=str(wecom.get("touser") or "@all"),
            opener=getattr(state.settings, "wecom_opener", None),
        )
    raise ApiError(400, "target_not_available")


def _delivery_verification(state: _State, store, lead: dict, payload: dict) -> dict:
    policy = {"time_window_days": None}
    task_id = lead.get("task_id")
    if isinstance(task_id, str) and task_id:
        snapshot_task = _task_snapshot(store, task_id)
        if isinstance(snapshot_task, dict):
            twd = snapshot_task.get("time_window_days")
            if isinstance(twd, int) and not isinstance(twd, bool) and twd > 0:
                policy["time_window_days"] = twd
            else:
                name, version = _pack_reference(snapshot_task, {})
                pack = _try_load_pack(state, name, version)
                if pack is not None:
                    policy["time_window_days"] = int(pack.time_window_days)
    try:
        verification = source_runs.verify_lead(state, lead, policy=policy)
    except Exception:
        verification = {
            "ok": False,
            "status": "unconfirmed",
            "reason": "verification_unavailable",
        }
    if not isinstance(verification, dict):
        verification = {
            "ok": False,
            "status": "unconfirmed",
            "reason": "verification_unavailable",
        }
    if verification.get("ok") is True:
        return {
            "ok": True,
            "verification": verification,
            "verify_confirmed": False,
        }
    status = str(verification.get("status") or "").strip().casefold()
    if status in ("deleted", "expired", "changed", "removed", "unavailable"):
        raise ApiError(
            409,
            "source_unavailable",
            str(verification.get("reason") or status),
        )
    if payload.get("confirm_unverified") is not True:
        raise ApiError(
            409,
            "verification_required",
            "原帖暂时无法完成验活（冷却、离线或平台不支持）；需人工显式 confirm_unverified=true，绝不暗开付费源或突破冷却。",
        )
    return {
        "ok": False,
        "verification": verification,
        "verify_confirmed": True,
    }


def _require_human(payload: dict) -> None:
    if payload.get("actor") != "human":
        raise ApiError(403, "unauthorized_actor")


def _target_id(payload: dict, *, required: bool) -> str | None:
    raw = payload.get("target")
    if raw in (None, ""):
        if required:
            raise ApiError(400, "target_required")
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError(400, "target_required")
    chosen = raw.strip()
    if chosen == "simulated_im_card":
        chosen = "simulated_local"
    if chosen not in ALL_TARGET_IDS:
        raise ApiError(400, "target_not_available", "仅支持已注册的模拟或真实出口目标")
    return chosen


def _delivery_preview(
    lead: dict,
    *,
    target: str | None,
    batch_id: str | None,
    card_material_hash: str | None = None,
) -> dict:
    real = target in REAL_TARGET_IDS if target is not None else False
    return {
        "lead_code": lead["code"],
        "lead_id": int(lead["lead_id"]),
        "task_id": lead["task_id"],
        "object_key": lead["object_key"],
        "platform": lead["platform"],
        "object_type": lead["object_type"],
        "stable_source_id": lead.get("stable_source_id"),
        "parent_stable_source_id": lead.get("parent_stable_source_id"),
        "author_display": lead.get("author_display"),
        "text": lead["text"],
        "quote": lead["quote"],
        "source_url": lead["source_url"],
        "parent_source_url": lead.get("parent_source_url") or "",
        "comment_locator": lead.get("comment_locator"),
        "content_revision": lead["content_revision"],
        "content_hash": lead["content_hash"],
        "batch_id": batch_id,
        "target": target,
        "card_material_hash": card_material_hash,
        "simulated": not real,
        "real_outbound": real,
        "notice": REAL_OUTBOUND_NOTICE if real else SIMULATED_NOTICE,
    }


def _feedback_record(store, delivery: dict) -> dict | None:
    reference = delivery.get("delivery_ref") or (
        "delivery-%d" % int(delivery["delivery_id"])
    )
    row = store._connection.execute(
        "SELECT reply, state, recorded_at, updated_at, operator_id, source FROM feedback_events "
        "WHERE delivery_ref = ? ORDER BY event_id DESC LIMIT 1",
        (reference,),
    ).fetchone()
    if row is None:
        return None
    return {
        "reply": row["reply"],
        "state": row["state"],
        "recorded_at": row["recorded_at"],
        "updated_at": row["updated_at"],
        "operator_id": row["operator_id"] if "operator_id" in row.keys() else None,
        "source": row["source"] if "source" in row.keys() else None,
    }


def _delivery_records(store) -> list:
    rows = store._connection.execute(
        "SELECT d.*, l.code AS lead_code, l.task_id AS task_id FROM deliveries d "
        "JOIN leads l ON l.lead_id = d.lead_id ORDER BY d.delivery_id"
    ).fetchall()
    records = []
    for row in rows:
        record = dict(row)
        feedback = _feedback_record(store, record)
        real_outbound = row["target"] in REAL_TARGET_IDS
        records.append(
            {
                "delivery_id": int(row["delivery_id"]),
                "delivery_ref": row["delivery_ref"]
                or ("delivery-%d" % int(row["delivery_id"])),
                "lead_code": row["lead_code"],
                "lead_id": int(row["lead_id"]),
                "task_id": row["task_id"],
                "target": row["target"],
                "channel": row["channel"],
                "delivered_at": row["delivered_at"],
                "content_revision": row["content_revision"],
                "batch_id": row["batch_id"],
                "message_id": row["message_id"],
                "payload_hash": row["payload_hash"],
                "authorization_id": row["authorization_id"],
                "external_id": row["external_id"]
                if "external_id" in row.keys()
                else None,
                "chat_id": row["chat_id"] if "chat_id" in row.keys() else None,
                "card_material_hash": row["card_material_hash"]
                if "card_material_hash" in row.keys()
                else None,
                "simulated": not real_outbound,
                "real_outbound": real_outbound,
                "feedback": feedback,
            }
        )
    return records


def _delivery_summary_from_evidence(evidence: dict, extended: dict) -> str:
    """Single-line display summary built from evidence only (never raw post text)."""
    if isinstance(evidence, dict):
        for key in ("reason", "evidence_quote"):
            value = evidence.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        claims = evidence.get("claims")
        if isinstance(claims, list):
            for claim in claims:
                if not isinstance(claim, dict):
                    continue
                for key in ("quote", "value"):
                    value = claim.get(key)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
    if isinstance(extended, dict):
        for key in ("summary", "desc", "description"):
            value = extended.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _delivery_display(judgment: dict | None, lead: dict) -> dict:
    extended = lead.get("extended") if isinstance(lead.get("extended"), dict) else {}
    evidence = {}
    if judgment is not None and judgment.get("evidence_json"):
        try:
            parsed = json.loads(judgment["evidence_json"])
        except (TypeError, ValueError):
            parsed = {}
        if isinstance(parsed, dict):
            evidence = parsed
    raw_title = extended.get("title")
    title = raw_title.strip() if isinstance(raw_title, str) else ""
    claims = evidence.get("claims") or []
    analysis = {
        "classification": evidence.get("classification"),
        "intent_tier": evidence.get("intent_tier"),
        "task_match": evidence.get("task_match"),
        "worth_following": evidence.get("worth_following"),
        "confidence": evidence.get("confidence"),
        "reason": evidence.get("reason"),
        "evidence_quote": evidence.get("evidence_quote"),
        "missing_fields": evidence.get("missing_fields") or [],
        "window": evidence.get("window"),
        "side": evidence.get("side"),
    }
    return {
        "title": title,
        "summary": _delivery_summary_from_evidence(evidence, extended),
        "analysis": analysis,
        "extended": extended,
        "claims": {
            "claims": claims if isinstance(claims, list) else [],
            "unknowns": evidence.get("unknowns") or [],
            "region_basis": evidence.get("region_basis"),
        },
    }


def _delivery_items(store, *, ran_only: bool = False) -> list:
    withdrawn = {
        (int(row["lead_id"]), int(row["content_id"]))
        for row in store._connection.execute(
            "SELECT lead_id, content_id FROM delivery_withdrawals"
        ).fetchall()
    }
    query = (
        "SELECT l.lead_id, l.content_id, l.created_at AS lead_created_at, "
        "d.batch_id AS decision_batch_id, "
        "d.scope AS decision_scope, d.reason_code, d.reason_text "
        "FROM leads l JOIN decisions d ON d.lead_id = l.lead_id "
        "AND d.content_id = l.content_id "
        "WHERE d.decision = 'pass' AND d.actor = 'human'"
    )
    if ran_only:
        query += (
            " AND l.first_batch_id IN (SELECT batch_id FROM runs "
            "WHERE batch_id IS NOT NULL AND batch_id <> '')"
        )
    query += " ORDER BY l.lead_id"
    rows = store._connection.execute(query).fetchall()
    pairs = [(int(row["lead_id"]), int(row["content_id"])) for row in rows]
    judgments = stats._latest_judgments(store, pairs)
    pack_map = stats._batch_pack_map(store)
    items = []
    for row in rows:
        lead_id = int(row["lead_id"])
        content_id = int(row["content_id"])
        if (lead_id, content_id) in withdrawn:
            continue
        lead = store.lead_context(lead_id)
        if lead is None:
            continue
        task_row = store._connection.execute(
            "SELECT * FROM delivery_tasks WHERE lead_id = ? AND content_id = ? "
            "ORDER BY delivery_task_id DESC LIMIT 1",
            (lead_id, content_id),
        ).fetchone()
        task = dict(task_row) if task_row is not None else None
        delivery_rows = store.delivery_rows(lead_id, content_id)
        chosen_delivery = None
        if task is not None:
            for candidate in reversed(delivery_rows):
                if candidate["target"] == task["target"]:
                    chosen_delivery = candidate
                    break
        if chosen_delivery is None and delivery_rows:
            chosen_delivery = delivery_rows[-1]
        feedback = (
            _feedback_record(store, chosen_delivery)
            if chosen_delivery is not None
            else None
        )
        if chosen_delivery is not None:
            status = "delivered"
        elif task is not None:
            status = {
                "pending": "pending_execute",
                "sending": "sending",
                "failed": "failed",
                "needs_reconcile": "needs_reconcile",
                "revoked": "revoked",
                "blocked": "blocked",
                "sent": "needs_reconcile",
            }.get(task["status"], task["status"])
        else:
            status = "awaiting_authorize"
        task_ref = "task-%d" % int(task["delivery_task_id"]) if task is not None else None
        target = task["target"] if task is not None else None
        simulated_target = target in SIMULATED_TARGET_IDS if target else False
        real_target = target in REAL_TARGET_IDS if target else False
        batch_id = _resolved_delivery_batch(
            store,
            lead_id,
            content_id,
            {"batch_id": row["decision_batch_id"]},
        )
        display = _delivery_display(judgments.get((lead_id, content_id)), lead)
        pack_entry = pack_map.get(batch_id) if batch_id else None
        pack = (
            {"name": pack_entry[0], "version": pack_entry[1]}
            if pack_entry is not None
            else None
        )
        item = {
            "id": task_ref or lead["code"],
            "lead_code": lead["code"],
            "lead_id": lead_id,
            "task_id": lead["task_id"],
            "object_key": lead["object_key"],
            "platform": lead["platform"],
            "object_type": lead["object_type"],
            "stable_source_id": lead.get("stable_source_id"),
            "parent_stable_source_id": lead.get("parent_stable_source_id"),
            "author_display": lead.get("author_display"),
            "source_url": lead["source_url"],
            "parent_source_url": lead.get("parent_source_url") or "",
            "comment_locator": lead.get("comment_locator"),
            "text": lead["text"],
            "quote": lead["quote"],
            "title": display["title"],
            "summary": display["summary"],
            "analysis": display["analysis"],
            "extended": display["extended"],
            "claims": display["claims"],
            "created_at": row["lead_created_at"] or lead.get("observed_at") or "",
            "content_revision": lead["content_revision"],
            "content_hash": lead["content_hash"],
            "batch_id": batch_id,
            "pack": pack,
            "pack_name": pack["name"] if pack is not None else None,
            "pack_version": pack["version"] if pack is not None else None,
            "task_ref": task_ref,
            "authorization_id": task["authorization_id"] if task is not None else None,
            "delivery_ref": (
                chosen_delivery["delivery_ref"]
                or ("delivery-%d" % int(chosen_delivery["delivery_id"]))
            )
            if chosen_delivery is not None
            else None,
            "target": target,
            "target_label": next(
                (
                    entry["label"]
                    for entry in (*SIMULATED_TARGETS, *REAL_TARGETS)
                    if entry["id"] == target
                ),
                None,
            ),
            "status": status,
            "task_status": task["status"] if task is not None else None,
            "last_error": task["last_error"] if task is not None else None,
            "attempts": int(task["attempts"] or 0) if task is not None else 0,
            "decision_scope": row["decision_scope"],
            "reason_code": row["reason_code"],
            "reason_text": row["reason_text"],
            "review_only": row["decision_scope"] == REVIEW_ONLY,
            "simulated": not real_target,
            "real_outbound": real_target,
            "simulated_target": simulated_target,
            "notice": REAL_OUTBOUND_NOTICE if real_target else SIMULATED_NOTICE,
            "feedback": feedback,
            "can_authorize": status == "awaiting_authorize",
            "can_execute": status in ("pending_execute", "failed")
            and target in ALL_TARGET_IDS,
            "can_cancel": status in (
                "awaiting_authorize",
                "pending_execute",
                "failed",
                "needs_reconcile",
            ),
            "can_feedback": status == "delivered" and (
                chosen_delivery is not None
                and chosen_delivery["target"] in ALL_TARGET_IDS
            ),
            "preview": _delivery_preview(lead, target=target, batch_id=batch_id),
        }
        items.append(item)
    return items


def deliveries_payload(state: _State, *, ran_only: bool = False) -> dict:
    with state.db_lock:
        store = Store.open(state.context)
        try:
            items = _delivery_items(store, ran_only=ran_only)
            records = _delivery_records(store)
            if ran_only:
                allowed_leads = {int(item["lead_id"]) for item in items}
                records = [
                    record
                    for record in records
                    if int(record["lead_id"]) in allowed_leads
                ]
            funnel = stats.funnel(store, ran_only=ran_only)
        finally:
            store.close()
    counts: dict = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "ok": True,
        "scope": "ran" if ran_only else "all",
        "simulated_only": True,
        "real_outbound": False,
        "notice": SIMULATED_NOTICE,
        "targets": [dict(entry) for entry in SIMULATED_TARGETS],
        "real_targets": [dict(entry) for entry in REAL_TARGETS],
        "scopes": [IM_CARD],
        "items": items,
        "deliveries": items,
        "delivery_records": records,
        "counts": counts,
        "funnel": funnel,
    }


def _resolve_lead_for_delivery(store, payload: dict) -> dict:
    lead = None
    lead_code = _text_field(payload.get("lead_code"), "lead_code", limit=64)
    if lead_code is None:
        lead_code = _text_field(payload.get("code"), "code", limit=64)
    if lead_code is not None:
        lead = store.lead_by_code(lead_code)
    elif payload.get("lead_id") is not None:
        raw = payload.get("lead_id")
        if isinstance(raw, bool):
            raise ApiError(400, "invalid_lead_id")
        if isinstance(raw, int) or (isinstance(raw, str) and raw.strip().isdigit()):
            lead = store.lead_context(int(raw))
        else:
            raise ApiError(400, "invalid_lead_id")
    else:
        raise ApiError(400, "lead_required")
    if lead is None:
        raise ApiError(404, "lead_missing")
    if lead.get("client_id") != store.context.client:
        raise ApiError(403, "client_mismatch")
    return lead


def _delivery_preview_for_lead(store, lead_id: int) -> dict | None:
    lead = store.lead_context(lead_id)
    if lead is None:
        return None
    decision = store.decision_row(lead_id, lead["content_id"])
    batch_id = _resolved_delivery_batch(
        store, lead_id, int(lead["content_id"]), decision
    )
    return _delivery_preview(lead, target=None, batch_id=batch_id)


def _resolved_delivery_batch(store, lead_id: int, content_id: int, decision=None) -> str | None:
    """Reuse the decision's persisted batch only when it matches current content."""
    candidate = (
        decision.get("batch_id") if isinstance(decision, dict) else None
    )
    if candidate and store.batch_belongs_to_lead(candidate, lead_id, content_id):
        return candidate
    return store.matching_batch_for_lead(lead_id, content_id)


def _delivery_record_for(store, *, lead_id: int, content_id: int, target: str) -> dict | None:
    row = store._connection.execute(
        "SELECT * FROM deliveries WHERE lead_id = ? AND content_id = ? AND target = ? "
        "ORDER BY delivery_id DESC LIMIT 1",
        (lead_id, content_id, target),
    ).fetchone()
    return dict(row) if row is not None else None


def _delivery_response_after_execute(store, result: dict, *, lead_id: int, content_id: int, target: str) -> dict:
    delivered_row = _delivery_record_for(
        store, lead_id=lead_id, content_id=content_id, target=target
    )
    feedback = _feedback_record(store, delivered_row) if delivered_row is not None else None
    preview = _delivery_preview_for_lead(store, lead_id) or {}
    real_outbound = target in REAL_TARGET_IDS
    payload = {
        "status": result.get("status"),
        "dispatches": int(result.get("dispatches", 0) or 0),
        "reason": result.get("reason"),
        "delivery_id": result.get("delivery_id"),
        "retryable": bool(result.get("retryable")),
        "target": target,
        "simulated": not real_outbound,
        "real_outbound": real_outbound,
        "simulated_only": not real_outbound,
        "notice": REAL_OUTBOUND_NOTICE if real_outbound else SIMULATED_NOTICE,
        "card_sync": result.get("card_sync"),
        "feedback": feedback,
        "preview": preview,
    }
    if delivered_row is not None:
        payload["delivery"] = {
            "delivery_id": int(delivered_row["delivery_id"]),
            "delivery_ref": delivered_row["delivery_ref"]
            or ("delivery-%d" % int(delivered_row["delivery_id"])),
            "lead_id": lead_id,
            "target": delivered_row["target"],
            "delivered_at": delivered_row["delivered_at"],
            "channel": delivered_row["channel"],
            "content_revision": delivered_row["content_revision"],
            "batch_id": delivered_row["batch_id"],
            "message_id": delivered_row["message_id"],
            "payload_hash": delivered_row["payload_hash"],
            "external_id": delivered_row["external_id"]
            if "external_id" in delivered_row.keys()
            else None,
            "chat_id": delivered_row["chat_id"]
            if "chat_id" in delivered_row.keys()
            else None,
            "card_material_hash": delivered_row["card_material_hash"]
            if "card_material_hash" in delivered_row.keys()
            else None,
            "simulated": not real_outbound,
            "real_outbound": real_outbound,
            "feedback": feedback,
        }
        payload["delivery_ref"] = payload["delivery"]["delivery_ref"]
    return payload


def authorize_delivery_payload(state: _State, payload: dict) -> dict:
    unknown = [key for key in payload if key not in DELIVERY_AUTHORIZE_FIELDS]
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(sorted(unknown)[:6]))
    _require_human(payload)
    confirm = payload.get("confirm")
    if not isinstance(confirm, bool):
        raise ApiError(400, "invalid_confirm", "confirm 必须是布尔值")
    if confirm is not True:
        raise ApiError(409, "human_approval_required", "需要二次确认 confirm=true 才可授权")
    target = _target_id(payload, required=True)
    scope = payload.get("scope") or IM_CARD
    if scope != IM_CARD:
        raise ApiError(400, "scope_not_available", "2A 仅支持 im_card 模拟出口")
    execute = payload.get("execute", True)
    if not isinstance(execute, bool):
        raise ApiError(400, "invalid_execute")
    content_revision = _text_field(payload.get("content_revision"), "content_revision", limit=32)
    payload_hash = _text_field(payload.get("payload_hash"), "payload_hash", limit=128)
    card_material_hash = _text_field(
        payload.get("card_material_hash"), "card_material_hash", limit=128
    )
    task_id = _text_field(payload.get("task_id"), "task_id", limit=80)
    workspace = state.context.workspace
    real_outbound = target in REAL_TARGET_IDS
    with state.db_lock:
        store = Store.open(state.context)
        try:
            lead = _resolve_lead_for_delivery(store, payload)
            if task_id is not None and lead["task_id"] != task_id:
                raise ApiError(409, "task_mismatch", task_id)
            lead_id = int(lead["lead_id"])
            content_id = int(lead["content_id"])
            if lead["client_id"] != state.context.client:
                raise ApiError(403, "client_mismatch")
            decision = store.decision_row(lead_id, content_id)
            if not decision or decision.get("decision") != "pass" or decision.get("actor") != "human":
                raise ApiError(409, "human_approval_required", "需先人工审核通过（普通通过仅进入待推送）")
            if store.delivery_withdrawn(lead_id, content_id):
                raise ApiError(
                    409,
                    "delivery_withdrawn",
                    "该待推送已由人工撤出；如需再次推送请重新人工审核通过",
                )
            verification = None
            verify_confirmed = None
            card = None
            computed_card_hash = card_material_hash
            if real_outbound:
                ready, reason = _real_sink_ready(state, target)
                if not ready:
                    raise ApiError(409, "sink_not_configured", reason)
                gate = _delivery_verification(state, store, lead, payload)
                verification = gate["verification"]
                verify_confirmed = bool(gate["verify_confirmed"])
                try:
                    card = _lead_copy_card(state, store, lead, regenerate=False)
                except Exception:
                    raise ApiError(409, "card_copy_unavailable") from None
                computed_card_hash = card.get("material_hash")
                if not card_material_hash:
                    raise ApiError(
                        409,
                        "card_material_hash_required",
                        "真实外发须先确认情报卡并提交 card_material_hash",
                    )
                if card_material_hash != computed_card_hash:
                    raise ApiError(
                        409,
                        "card_material_changed",
                        "确认的情报卡与当前待发情报卡不一致，请重新预览确认",
                    )
            elif card_material_hash is not None:
                try:
                    card = _lead_copy_card(state, store, lead, regenerate=False)
                except Exception:
                    raise ApiError(409, "card_copy_unavailable") from None
                computed_card_hash = card.get("material_hash")
                if card_material_hash != computed_card_hash:
                    raise ApiError(409, "card_material_changed")
            try:
                effective_batch = _resolved_delivery_batch(
                    store, lead_id, content_id, decision
                )
                authorization = authorize_delivery(
                    store,
                    actor="human",
                    approved=True,
                    explicit=True,
                    scope=scope,
                    target=target,
                    lead_id=lead_id,
                    content_id=content_id,
                    content_revision=content_revision,
                    payload_hash=payload_hash,
                    batch_id=effective_batch,
                    card_material_hash=computed_card_hash,
                    verification=verification,
                    verify_confirmed=verify_confirmed,
                )
            except DeliveryRefused as error:
                if "already_delivered" in str(error):
                    existing = _delivery_record_for(
                        store, lead_id=lead_id, content_id=content_id, target=target
                    )
                    duplicate_batch = _resolved_delivery_batch(
                        store, lead_id, content_id, decision
                    )
                    preview = _delivery_preview(
                        lead, target=target, batch_id=duplicate_batch
                    )
                    existing_ref = (
                        existing["delivery_ref"]
                        or ("delivery-%d" % int(existing["delivery_id"]))
                    ) if existing is not None else None
                    existing_record = next(
                        (
                            record
                            for record in _delivery_records(store)
                            if record["delivery_ref"] == existing_ref
                        ),
                        None,
                    )
                    return {
                        "ok": True,
                        "duplicate": True,
                        "status": "already_delivered",
                        "dispatches": 0,
                        "delivery_ref": existing_ref,
                        "delivery": existing_record,
                        "preview": preview,
                        "simulated": not real_outbound,
                        "real_outbound": real_outbound,
                        "simulated_only": not real_outbound,
                        "notice": REAL_OUTBOUND_NOTICE if real_outbound else SIMULATED_NOTICE,
                    }
                raise
            preview = _delivery_preview(
                lead,
                target=target,
                batch_id=_resolved_delivery_batch(
                    store, lead_id, content_id, decision
                ),
                card_material_hash=computed_card_hash,
            )
            if not execute:
                return {
                    "ok": True,
                    "status": "authorized",
                    "duplicate": False,
                    "authorization": authorization,
                    "task_ref": authorization["task_ref"],
                    "authorization_id": authorization["authorization_id"],
                    "preview": preview,
                    "card_material_hash": computed_card_hash,
                    "simulated": not real_outbound,
                    "real_outbound": real_outbound,
                    "simulated_only": not real_outbound,
                    "notice": REAL_OUTBOUND_NOTICE if real_outbound else SIMULATED_NOTICE,
                }
            if real_outbound:
                sink = _build_real_sink(state, target)
                if card is None:
                    try:
                        card = _lead_copy_card(state, store, lead, regenerate=False)
                    except Exception:
                        raise ApiError(409, "card_copy_unavailable") from None

                def card_builder(_store, _lead_doc, _card=card):
                    return _card

                result = execute_delivery(
                    store,
                    authorization["task_ref"],
                    sink,
                    sender_id="real-service",
                    card_copy_fn=card_builder,
                    expected_card_material_hash=computed_card_hash,
                )
            else:
                def simulated_builder(
                    _store, _lead_doc, _card=card, _state=state
                ):
                    if isinstance(_card, dict):
                        return _card
                    return card_copy.card_for_delivery(
                        _store,
                        _lead_doc,
                        context=_store.context,
                        builtin_packs_dir=_builtin_packs_dir(_state),
                        allow_llm=False,
                        llm_opener=getattr(_state.settings, "llm_opener", None),
                    )

                result = execute_delivery(
                    store,
                    authorization["task_ref"],
                    SimulatedIMCardSink(),
                    sender_id="simulated-service",
                    card_copy_fn=simulated_builder,
                    expected_card_material_hash=computed_card_hash
                    if computed_card_hash
                    else None,
                )
            if result.get("status") in ("refused", "blocked"):
                raise ApiError(
                    409,
                    "delivery_blocked",
                    str(result.get("reason") or result.get("status")),
                )
            response = _delivery_response_after_execute(
                store, result, lead_id=lead_id, content_id=content_id, target=target
            )
            response.update(
                {
                    "ok": result.get("status") in ("delivered", "suppressed"),
                    "duplicate": result.get("status") == "suppressed"
                    and result.get("reason") in ("already_delivered", "sent"),
                    "authorization": authorization,
                    "task_ref": authorization["task_ref"],
                    "authorization_id": authorization["authorization_id"],
                    "card_material_hash": computed_card_hash,
                }
            )
            return response
        finally:
            store.close()


def _normalize_declared_revision(raw) -> str | None:
    text = _text_field(raw, "content_revision", limit=32)
    if text is None:
        return None
    try:
        return revision_label(text)
    except AuthorizationInvalid:
        raise ApiError(400, "content_revision_invalid") from None


def _declared_claims(payload: dict) -> tuple:
    revision = _normalize_declared_revision(payload.get("content_revision"))
    target = _target_id(payload, required=False)
    payload_hash = _text_field(payload.get("payload_hash"), "payload_hash", limit=128)
    return target, revision, payload_hash


def _validate_declared_claims(
    record,
    *,
    target: str | None,
    revision: str | None,
    payload_hash: str | None,
) -> None:
    """Validate every caller-declared claim before any state change."""
    if target is not None and target != record["target"]:
        raise ApiError(409, "target_changed")
    if revision is not None:
        current = record["content_revision"]
        if current is None:
            raise ApiError(409, "content_revision_stale")
        try:
            current_label = revision_label(current)
        except AuthorizationInvalid:
            current_label = current
        if revision != current_label:
            raise ApiError(409, "content_revision_stale")
    if payload_hash is not None and payload_hash != record["payload_hash"]:
        raise ApiError(409, "payload_hash_changed")


def _resolve_feedback_delivery(store, raw: str) -> dict:
    """Feedback resolves delivery identifiers only (delivery-N or numeric id)."""
    if not isinstance(raw, str) or not DELIVERY_ID_PATTERN.match(raw):
        raise ApiError(400, "invalid_delivery_id")
    if raw.startswith("delivery-"):
        delivery = store._connection.execute(
            "SELECT * FROM deliveries WHERE delivery_ref = ?", (raw,)
        ).fetchone()
    elif raw.isdigit():
        delivery = store._connection.execute(
            "SELECT * FROM deliveries WHERE delivery_id = ?", (int(raw),)
        ).fetchone()
    else:
        raise ApiError(
            400,
            "invalid_delivery_id",
            "回执仅接受交付标识（delivery-N 或数字 delivery_id）",
        )
    if delivery is None:
        raise ApiError(404, "delivery_not_found", raw)
    return dict(delivery)


def _resolve_delivery_action(store, raw: str) -> dict:
    """Execute/cancel resolve explicit task- or auth- identifiers only."""
    if not isinstance(raw, str) or not DELIVERY_ID_PATTERN.match(raw):
        raise ApiError(400, "invalid_delivery_id")
    if raw.startswith("task-"):
        if not re.fullmatch(r"task-[1-9][0-9]*", raw):
            raise ApiError(400, "invalid_delivery_id")
        task = store.delivery_task_row(raw)
        if task is None:
            raise ApiError(404, "delivery_not_found", raw)
        authorization = store.authorization_row(task["authorization_id"])
        return {"kind": "task", "task": task, "authorization": authorization}
    if raw.startswith("auth-"):
        authorization = store.authorization_row(raw)
        if authorization is None:
            raise ApiError(404, "delivery_not_found", raw)
        task_row = store._connection.execute(
            "SELECT * FROM delivery_tasks WHERE authorization_id = ? "
            "ORDER BY delivery_task_id DESC LIMIT 1",
            (raw,),
        ).fetchone()
        return {
            "kind": "authorization",
            "authorization": authorization,
            "task": dict(task_row) if task_row is not None else None,
        }
    raise ApiError(
        400,
        "invalid_delivery_id",
        "执行/撤销仅接受 task-N 或 auth- 标识",
    )


def execute_delivery_payload(state: _State, raw_id: str, payload: dict) -> dict:
    unknown = [key for key in payload if key not in DELIVERY_ACTION_FIELDS]
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(sorted(unknown)[:6]))
    _require_human(payload)
    if "confirm" not in payload:
        raise ApiError(400, "confirm_required", "需要显式 confirm=true 二次确认")
    confirm = payload.get("confirm")
    if not isinstance(confirm, bool):
        raise ApiError(400, "invalid_confirm", "confirm 必须是布尔值")
    if confirm is not True:
        raise ApiError(409, "human_approval_required", "需要显式确认 confirm=true 才可执行")
    target_override, normalized_revision, payload_hash_override = _declared_claims(payload)
    card_hash_override = _text_field(
        payload.get("card_material_hash"), "card_material_hash", limit=128
    )
    with state.db_lock:
        store = Store.open(state.context)
        try:
            resolved = _resolve_delivery_action(store, raw_id)
            task = resolved.get("task")
            if task is None:
                raise ApiError(404, "delivery_not_found", raw_id)
            authorization = resolved.get("authorization")
            claim_record = authorization if authorization is not None else task
            _validate_declared_claims(
                claim_record,
                target=target_override,
                revision=normalized_revision,
                payload_hash=payload_hash_override,
            )
            if task["target"] not in ALL_TARGET_IDS:
                raise ApiError(400, "target_not_available", "仅支持已注册的模拟或真实出口目标")
            stored_card_hash = (
                task.get("card_material_hash")
                or (
                    authorization.get("card_material_hash")
                    if isinstance(authorization, dict)
                    else None
                )
            )
            if (
                card_hash_override is not None
                and stored_card_hash
                and card_hash_override != stored_card_hash
            ):
                raise ApiError(409, "card_material_changed")
            expected_card_hash = card_hash_override or stored_card_hash
            if task["status"] == "sent" or _delivery_record_for(
                store,
                lead_id=int(task["lead_id"]),
                content_id=int(task["content_id"]),
                target=task["target"],
            ):
                response = {
                    "ok": True,
                    "status": "suppressed",
                    "reason": "already_delivered",
                    "dispatches": 0,
                    "target": task["target"],
                }
                response.update(
                    _delivery_response_after_execute(
                        store, response, lead_id=int(task["lead_id"]),
                        content_id=int(task["content_id"]), target=task["target"],
                    )
                )
                return response
            real_outbound = task["target"] in REAL_TARGET_IDS
            if real_outbound:
                lead = store.lead_context(int(task["lead_id"]))
                if lead is None:
                    raise ApiError(409, "source_unavailable", "lead_missing")
                stored_confirmed = bool(
                    isinstance(authorization, dict)
                    and authorization.get("verify_confirmed")
                )
                verify_payload = dict(payload)
                if stored_confirmed:
                    verify_payload["confirm_unverified"] = True
                gate = _delivery_verification(state, store, lead, verify_payload)
                verification_json = json.dumps(
                    gate["verification"], ensure_ascii=False, sort_keys=True
                )
                confirmed = 1 if (gate["verify_confirmed"] or stored_confirmed) else 0
                with store._transaction() as connection:
                    connection.execute(
                        "UPDATE authorizations SET verification_json = ?, "
                        "verify_confirmed = ? WHERE authorization_id = ?",
                        (
                            verification_json,
                            confirmed,
                            task["authorization_id"],
                        ),
                    )
                    connection.execute(
                        "UPDATE delivery_tasks SET verification_json = ?, "
                        "verify_confirmed = ? WHERE delivery_task_id = ?",
                        (verification_json, confirmed, task["delivery_task_id"]),
                    )
                sink = _build_real_sink(state, task["target"])
            else:
                sink = SimulatedIMCardSink()
            task_ref = "task-%d" % int(task["delivery_task_id"])
            result = execute_delivery(
                store,
                task_ref,
                sink,
                sender_id="real-service" if real_outbound else "simulated-service",
                expected_card_material_hash=expected_card_hash,
            )
            if result.get("status") in ("refused", "blocked"):
                raise ApiError(
                    409,
                    "delivery_blocked",
                    str(result.get("reason") or result.get("status")),
                )
            response = _delivery_response_after_execute(
                store,
                result,
                lead_id=int(task["lead_id"]),
                content_id=int(task["content_id"]),
                target=task["target"],
            )
            response["ok"] = result.get("status") == "suppressed" or result.get("status") == "delivered"
            if result.get("status") == "suppressed":
                response["duplicate"] = result.get("reason") in ("already_delivered", "sent")
            response["card_material_hash"] = expected_card_hash
            return response
        finally:
            store.close()


def cancel_delivery_payload(state: _State, raw_id: str, payload: dict) -> dict:
    unknown = [key for key in payload if key not in DELIVERY_ACTION_FIELDS]
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(sorted(unknown)[:6]))
    _require_human(payload)
    reason = _text_field(payload.get("reason"), "reason", limit=200)
    target_override, normalized_revision, payload_hash_override = _declared_claims(payload)
    with state.db_lock:
        store = Store.open(state.context)
        try:
            if (
                isinstance(raw_id, str)
                and not raw_id.startswith(("task-", "auth-"))
            ):
                lead = store.lead_by_code(raw_id)
                if lead is not None:
                    if lead.get("client_id") != state.context.client:
                        raise ApiError(403, "client_mismatch")
                    lead_id = int(lead["lead_id"])
                    content_id = int(lead["content_id"])
                    decision = store.decision_row(lead_id, content_id)
                    if (
                        not decision
                        or decision.get("decision") != "pass"
                        or decision.get("actor") != "human"
                    ):
                        raise ApiError(
                            409,
                            "delivery_not_awaiting_authorize",
                            "只有人工通过且尚未授权的待推送可撤出",
                        )
                    authorization_count = int(
                        store._connection.execute(
                            "SELECT COUNT(*) FROM authorizations "
                            "WHERE lead_id = ? AND content_id = ?",
                            (lead_id, content_id),
                        ).fetchone()[0]
                    )
                    task_count = int(
                        store._connection.execute(
                            "SELECT COUNT(*) FROM delivery_tasks "
                            "WHERE lead_id = ? AND content_id = ?",
                            (lead_id, content_id),
                        ).fetchone()[0]
                    )
                    delivery_rows = store.delivery_rows(lead_id, content_id)
                    if authorization_count or task_count or delivery_rows:
                        raise ApiError(
                            409,
                            "delivery_not_awaiting_authorize",
                            "已授权、已建任务或已交付的条目不可按待推送撤出",
                        )
                    if store.delivery_withdrawn(lead_id, content_id):
                        existing = store._connection.execute(
                            "SELECT withdrawn_at FROM delivery_withdrawals "
                            "WHERE lead_id = ? AND content_id = ?",
                            (lead_id, content_id),
                        ).fetchone()
                        return {
                            "ok": True,
                            "cancelled": False,
                            "already_withdrawn": True,
                            "status": "withdrawn",
                            "lead_code": lead["code"],
                            "authorization_id": None,
                            "task_ref": None,
                            "withdrawn_at": (
                                existing["withdrawn_at"] if existing else None
                            ),
                            "feedback_changed": False,
                            "deliveries_kept": True,
                            "simulated": True,
                            "real_outbound": False,
                            "simulated_only": True,
                            "notice": SIMULATED_NOTICE,
                        }
                    withdrawn_at = datetime.now().astimezone().isoformat(
                        timespec="seconds"
                    )
                    with store._transaction() as connection:
                        connection.execute(
                            "INSERT INTO delivery_withdrawals("
                            "workspace_id, client_id, lead_id, content_id, "
                            "lead_code, actor, reason, withdrawn_at) "
                            "VALUES (?, ?, ?, ?, ?, 'human', ?, ?)",
                            (
                                state.context.workspace,
                                state.context.client,
                                lead_id,
                                content_id,
                                lead["code"],
                                reason,
                                withdrawn_at,
                            ),
                        )
                    return {
                        "ok": True,
                        "cancelled": True,
                        "already_withdrawn": False,
                        "status": "withdrawn",
                        "lead_code": lead["code"],
                        "authorization_id": None,
                        "task_ref": None,
                        "withdrawn_at": withdrawn_at,
                        "feedback_changed": False,
                        "deliveries_kept": True,
                        "simulated": True,
                        "real_outbound": False,
                        "simulated_only": True,
                        "notice": SIMULATED_NOTICE,
                    }
            resolved = _resolve_delivery_action(store, raw_id)
            task = resolved.get("task")
            authorization = resolved.get("authorization")
            if task is not None:
                if task["status"] == "sent" or _delivery_record_for(
                    store,
                    lead_id=int(task["lead_id"]),
                    content_id=int(task["content_id"]),
                    target=task["target"],
                ):
                    raise ApiError(409, "already_delivered", "已模拟交付不可撤销")
                authorization = store.authorization_row(task["authorization_id"])
                task_ref = "task-%d" % int(task["delivery_task_id"])
            else:
                task_ref = None
            if authorization is None:
                raise ApiError(404, "delivery_not_found", raw_id)
            _validate_declared_claims(
                authorization,
                target=target_override,
                revision=normalized_revision,
                payload_hash=payload_hash_override,
            )
            if _delivery_record_for(
                store,
                lead_id=int(authorization["lead_id"]),
                content_id=int(authorization["content_id"]),
                target=authorization["target"],
            ):
                raise ApiError(409, "already_delivered", "已模拟交付不可撤销")
            result = revoke_authorization(
                store,
                authorization["authorization_id"],
                actor="human",
                reason=reason,
            )
            real_outbound = authorization["target"] in REAL_TARGET_IDS
            return {
                "ok": True,
                "cancelled": result.get("status") == "revoked",
                "already_revoked": result.get("status") == "already_revoked",
                "status": result.get("status"),
                "authorization_id": authorization["authorization_id"],
                "task_ref": task_ref,
                "revoked_at": result.get("revoked_at"),
                "feedback_changed": False,
                "deliveries_kept": True,
                "simulated": not real_outbound,
                "real_outbound": real_outbound,
                "simulated_only": not real_outbound,
                "notice": REAL_OUTBOUND_NOTICE if real_outbound else SIMULATED_NOTICE,
            }
        finally:
            store.close()


def delivery_feedback_payload(state: _State, raw_id: str, payload: dict) -> dict:
    unknown = [key for key in payload if key not in DELIVERY_ACTION_FIELDS]
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(sorted(unknown)[:6]))
    if "actor" in payload and payload.get("actor") != "human":
        raise ApiError(403, "unauthorized_actor")
    reply = payload.get("reply")
    if reply is None:
        raise ApiError(400, "reply_missing")
    operator_id = _text_field(payload.get("operator_id"), "operator_id", limit=128)
    event_id = _text_field(payload.get("event_id"), "event_id", limit=128)
    source = _text_field(payload.get("source"), "source", limit=64) or "sidebar"
    target_override, normalized_revision, payload_hash_override = _declared_claims(payload)
    card_sync = None
    with state.db_lock:
        store = Store.open(state.context)
        try:
            delivery = _resolve_feedback_delivery(store, raw_id)
            _validate_declared_claims(
                delivery,
                target=target_override,
                revision=normalized_revision,
                payload_hash=payload_hash_override,
            )
            if delivery["target"] not in ALL_TARGET_IDS:
                raise ApiError(
                    409,
                    "feedback_requires_registered_target",
                    "仅已注册交付出口可登记回执",
                )
            reference = delivery.get("delivery_ref") or (
                "delivery-%d" % int(delivery["delivery_id"])
            )
            result = record_feedback(
                store,
                delivery_id=int(delivery["delivery_id"]),
                reply=reply,
                workspace_id=state.context.workspace,
                client_id=state.context.client,
                operator_id=operator_id,
                event_id=event_id,
                source=source,
            )
            if delivery["target"] == "feishu_im":
                card_sync = _sync_feishu_card_after_feedback(
                    state,
                    store,
                    delivery,
                    result,
                    operator_id=operator_id,
                )
            funnel = stats.funnel(store)
            record = next(
                (
                    entry
                    for entry in _delivery_records(store)
                    if entry["delivery_ref"] == reference
                ),
                None,
            )
        finally:
            store.close()
    return {
        "ok": True,
        "feedback": result,
        "delivery": record,
        "funnel": funnel,
        "card_sync": card_sync,
        "notice": "回执已登记到本工作区（A 已联系不计为成交，仅 D 计为成交）。",
    }


def _sync_feishu_card_after_feedback(
    state: _State,
    store,
    delivery: dict,
    result: dict,
    *,
    operator_id: str | None,
) -> dict:
    """Best-effort cross-surface refresh after a sidebar feedback update."""
    try:
        copy = None
        raw = delivery.get("card_snapshot_json")
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                copy = (
                    parsed.get("card_copy")
                    if isinstance(parsed.get("card_copy"), dict)
                    else parsed
                )
        if not isinstance(copy, dict):
            lead = store.lead_context(int(delivery["lead_id"]))
            if lead is not None:
                try:
                    copy = _lead_copy_card(state, store, lead, regenerate=False)
                except Exception:
                    copy = None
        if not isinstance(copy, dict):
            return {
                "synced": False,
                "degraded": True,
                "reason": "card_snapshot_missing",
            }
        updated_at = datetime.now().astimezone().isoformat(timespec="seconds")
        card = build_feishu_card(
            copy,
            workspace_id=state.context.workspace,
            client_id=state.context.client,
            delivery_id=delivery.get("delivery_ref")
            or ("delivery-%d" % int(delivery["delivery_id"])),
            lead_code=copy.get("lead_code") or delivery.get("lead_code"),
            content_revision=delivery.get("content_revision"),
            message_id=delivery.get("message_id"),
            batch_id=delivery.get("batch_id"),
            state=result.get("state"),
            reply=result.get("reply"),
            operator_id=operator_id,
            updated_at=updated_at,
        )
        app_id = sinks_config.read_credential(
            state.context, sinks_config.FEISHU_APP_ID_KEY
        )
        secret = sinks_config.read_credential(
            state.context, sinks_config.FEISHU_APP_SECRET_NAME
        )
        if not app_id or not secret:
            return {
                "synced": False,
                "degraded": True,
                "reason": "feishu_credentials_missing",
            }
        return patch_card_message(
            app_id,
            secret,
            delivery.get("external_id") or delivery.get("message_id") or "",
            card,
            opener=getattr(state.settings, "feishu_opener", None),
            delivered_at=delivery.get("delivered_at"),
        )
    except Exception:
        return {
            "synced": False,
            "degraded": True,
            "reason": "feishu_patch_failed",
        }


def _preference_fields() -> list:
    return [
        {
            "key": "work_mode",
            "label": "1. 协作方式底线",
            "type": "select",
            "optional": True,
            "options": [
                {"value": "any", "label": "不限（默认）"},
                {
                    "value": "remote_only",
                    "label": "仅接远程（仅明写坐班/驻场/本地线下时排除；未写明不拒单）",
                },
            ],
        },
        {
            "key": "contract_entity",
            "label": "2. 签约与开票主体",
            "type": "select",
            "optional": True,
            "options": [
                {"value": "any", "label": "不限（默认）"},
                {
                    "value": "individual_only",
                    "label": "仅个人接单（仅明写公对公/只和公司合作时排除）",
                },
                {
                    "value": "company_only",
                    "label": "仅公司主体对接（仅明写只要个人不找公司时排除）",
                },
            ],
        },
        {
            "key": "excluded_subtypes",
            "label": "3. 明确不接的细分品类或服务形态",
            "type": "list",
            "optional": True,
            "placeholder": "每行一项；留空表示不限制",
        },
        {
            "key": "min_budget_note",
            "label": "4. 最低客单价红线",
            "type": "text",
            "optional": True,
            "placeholder": "例如：预算明确低于3000元；留空表示不限制",
        },
        {
            "key": "extra_exclusions",
            "label": "5. 其他明确地域或硬性资质红线",
            "type": "list",
            "optional": True,
            "placeholder": "每行一项；留空表示不限制",
        },
    ]


def _validate_selected_suggestion_ids(profile: dict, selection: list) -> None:
    suggestions = profile.get("pending_suggestions") or ()
    valid_ids = {
        str(item.get("suggestion_id")).strip().casefold()
        for item in suggestions
        if isinstance(item, dict) and isinstance(item.get("suggestion_id"), str)
    }
    for token in selection:
        if not isinstance(token, str) or token.strip().casefold() not in valid_ids:
            raise ApiError(
                400,
                "unknown_selected_suggestion",
                "仅接受当前服务端有效建议 ID",
            )


def _preferences_document(state: _State, pack: IndustryPack, store) -> dict:
    context = state.context
    profile = build_feedback_profile(store, pack, min_exclude_count=2, min_hint_count=2)
    override = load_feedback_override(context, pack.name)
    existing_hints = list(override.get("feedback_hints") or ())
    pending = []
    for suggestion in profile.get("pending_suggestions", ()):
        label = str(suggestion.get("label") or "")
        hint_text = str(suggestion.get("hint_text") or "")
        already = any(
            hint == hint_text or ("「%s」" % label) in hint for hint in existing_hints
        )
        if not already:
            pending.append(dict(suggestion))
    preferences = dict(override.get("client_preferences") or {})
    active = bool(
        preferences.get("work_mode", "any") != "any"
        or preferences.get("contract_entity", "any") != "any"
        or preferences.get("excluded_subtypes")
        or preferences.get("min_budget_note")
        or preferences.get("extra_exclusions")
    )
    return {
        "pack": {
            "name": pack.name,
            "version": pack.version,
            "display_name": pack.display_name or pack.name,
        },
        "workspace": context.workspace,
        "client": context.client,
        "preferences": preferences,
        "preferences_active": active,
        "overrides": {
            "feedback_exclude": list(override.get("feedback_exclude") or ()),
            "feedback_hints": existing_hints,
            "confirmed_by": override.get("confirmed_by"),
            "confirmed_at": override.get("confirmed_at"),
            "has_override": bool(
                existing_hints
                or (override.get("feedback_exclude") or ())
                or active
            ),
        },
        "fields": _preference_fields(),
        "suggestions": pending,
        "pending_suggestions": pending,
        "suggestion_count": len(pending),
        "min_hint_count": 2,
        "explicit_only": True,
        "notice": PREFERENCES_NOTICE,
        "profile_source": "server",
        "counts": profile.get("counts"),
        "reject_reason_histogram": profile.get("reject_reason_histogram"),
    }


def pack_preferences_payload(state: _State, pack_name: str, version=None) -> dict:
    pack = _load_pack(state, pack_name, version)
    with state.db_lock:
        store = Store.open(state.context)
        try:
            document = _preferences_document(state, pack, store)
        finally:
            store.close()
    return {"ok": True, **document}


def _preferences_input(payload: dict, *, clear: bool) -> dict:
    defaults = {
        "work_mode": "any",
        "contract_entity": "any",
        "excluded_subtypes": [],
        "min_budget_note": "",
        "extra_exclusions": [],
    }
    if clear:
        return defaults
    if "preferences" in payload:
        raw = payload.get("preferences")
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ApiError(400, "invalid_client_preferences")
        allowed = set(defaults)
        if set(raw) - allowed:
            raise ApiError(400, "invalid_client_preferences")
        return {**defaults, **raw}
    selected = {
        key: payload[key] for key in defaults if key in payload
    }
    return {**defaults, **selected}


def save_pack_preferences(state: _State, pack_name: str, payload: dict, version=None) -> dict:
    for key in FORBIDDEN_PREFERENCE_FIELDS:
        if key in payload:
            raise ApiError(400, "field_not_allowed", key)
    unknown = [key for key in payload if key not in PREFERENCE_FIELDS]
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(sorted(unknown)[:6]))
    _require_human(payload)
    if "confirm" not in payload:
        raise ApiError(400, "confirm_required")
    confirm = payload.get("confirm")
    if not isinstance(confirm, bool):
        raise ApiError(400, "invalid_confirm", "confirm 必须是布尔值")
    clear = payload.get("clear", False)
    if not isinstance(clear, bool):
        raise ApiError(400, "invalid_clear")
    has_selection = "selected_suggestions" in payload
    selection = payload.get("selected_suggestions")
    if has_selection:
        if not isinstance(selection, list) or not all(
            isinstance(item, str) and item.strip() for item in selection
        ):
            raise ApiError(400, "invalid_selected_suggestions")
        if len(selection) > 8:
            raise ApiError(400, "too_many_suggestions")
    prefs_keys = (
        "preferences",
        "work_mode",
        "contract_entity",
        "excluded_subtypes",
        "min_budget_note",
        "extra_exclusions",
        "clear",
    )
    prefs_provided = any(key in payload for key in prefs_keys)
    chosen_version = payload.get("version") if isinstance(payload.get("version"), str) else version
    pack = _load_pack(state, pack_name, chosen_version)
    normalized = None
    if prefs_provided:
        raw_prefs = _preferences_input(payload, clear=clear)
        try:
            built = build_onboarding_preferences(**raw_prefs)
        except FeedbackCalibrationError as error:
            raise ApiError(
                400, getattr(error, "reason", "invalid_client_preferences"), str(error)
            ) from None
        normalized = built["client_preferences"]
    if not prefs_provided and not has_selection:
        with state.db_lock:
            store = Store.open(state.context)
            try:
                document = _preferences_document(state, pack, store)
            finally:
                store.close()
        return {
            "ok": True,
            "applied": False,
            "preview": True,
            **document,
        }
    if confirm is not True:
        with state.db_lock:
            store = Store.open(state.context)
            try:
                document = _preferences_document(state, pack, store)
            finally:
                store.close()
        return {
            "ok": True,
            "applied": False,
            "preview": True,
            "confirmation_required": True,
            "preferences_preview": normalized,
            "selected_suggestions": list(selection) if has_selection else [],
            **document,
        }
    with state.db_lock:
        store = Store.open(state.context)
        try:
            profile = build_feedback_profile(
                store, pack, min_exclude_count=2, min_hint_count=2
            )
            if has_selection and selection:
                _validate_selected_suggestion_ids(profile, selection)
            try:
                if prefs_provided and has_selection and selection:
                    result = apply_feedback_calibration(
                        store,
                        pack.name,
                        actor="human",
                        confirm=True,
                        profile=profile,
                        selected_suggestions=selection,
                        client_preferences=normalized,
                        merge_existing=True,
                    )
                elif prefs_provided:
                    fields = dict(normalized)
                    result = apply_onboarding_preferences(
                        store,
                        pack.name,
                        actor="human",
                        confirm=True,
                        work_mode=fields["work_mode"],
                        contract_entity=fields["contract_entity"],
                        excluded_subtypes=fields["excluded_subtypes"],
                        min_budget_note=fields["min_budget_note"],
                        extra_exclusions=fields["extra_exclusions"],
                        clear=clear,
                        merge_existing=True,
                        profile=profile,
                    )
                elif selection:
                    result = apply_feedback_calibration(
                        store,
                        pack.name,
                        actor="human",
                        confirm=True,
                        profile=profile,
                        selected_suggestions=selection,
                        merge_existing=True,
                    )
                else:
                    result = {
                        "applied": False,
                        "no_selection": True,
                        "selected_suggestions": [],
                        "pack_name": pack.name,
                        "workspace": state.context.workspace,
                    }
            except FeedbackCalibrationDenied as error:
                raise ApiError(403, getattr(error, "code", "feedback_calibration_denied"), str(error)) from None
            except FeedbackCalibrationError as error:
                raise ApiError(
                    400, getattr(error, "reason", "feedback_calibration_error"), str(error)
                ) from None
            document = _preferences_document(state, pack, store)
        finally:
            store.close()
    response = {
        "ok": True,
        "applied": bool(result.get("applied")),
        "result": result,
        "selected_suggestions": list(selection) if has_selection else [],
        **document,
    }
    if has_selection:
        response["applied_suggestions"] = list(result.get("applied_suggestions") or [])
        response["unapplied_suggestions"] = list(result.get("unapplied_suggestions") or [])
        response["hint_limit"] = int(result.get("hint_limit") or 8)
    return response


def confirm_pack_suggestions_payload(
    state: _State, pack_name: str, payload: dict, version=None
) -> dict:
    for key in FORBIDDEN_PREFERENCE_FIELDS:
        if key in payload:
            raise ApiError(400, "field_not_allowed", key)
    allowed = {
        "actor",
        "confirm",
        "selected_suggestions",
        "profile",
        "version",
        "workspace",
        "workspace_id",
        "client",
        "client_id",
    }
    unknown = [key for key in payload if key not in allowed]
    if unknown:
        raise ApiError(400, "field_not_allowed", ",".join(sorted(unknown)[:6]))
    _require_human(payload)
    if "confirm" not in payload:
        raise ApiError(400, "confirm_required")
    confirm = payload.get("confirm")
    if not isinstance(confirm, bool):
        raise ApiError(400, "invalid_confirm", "confirm 必须是布尔值")
    if "selected_suggestions" not in payload:
        raise ApiError(400, "selected_suggestions_required", "请显式勾选建议 ID；遗漏不会退化为全量应用")
    selection = payload.get("selected_suggestions")
    if not isinstance(selection, list) or not all(
        isinstance(item, str) and item.strip() for item in selection
    ):
        raise ApiError(400, "invalid_selected_suggestions")
    if len(selection) > 8:
        raise ApiError(400, "too_many_suggestions")
    chosen_version = payload.get("version") if isinstance(payload.get("version"), str) else version
    pack = _load_pack(state, pack_name, chosen_version)
    if confirm is not True:
        with state.db_lock:
            store = Store.open(state.context)
            try:
                document = _preferences_document(state, pack, store)
            finally:
                store.close()
        return {
            "ok": True,
            "applied": False,
            "preview": True,
            "confirmation_required": True,
            "selected_suggestions": list(selection),
            **document,
        }
    if not selection:
        with state.db_lock:
            store = Store.open(state.context)
            try:
                document = _preferences_document(state, pack, store)
            finally:
                store.close()
        return {
            "ok": True,
            "applied": False,
            "no_selection": True,
            "selected_suggestions": [],
            **document,
        }
    with state.db_lock:
        store = Store.open(state.context)
        try:
            profile = build_feedback_profile(
                store, pack, min_exclude_count=2, min_hint_count=2
            )
            _validate_selected_suggestion_ids(profile, selection)
            try:
                result = apply_feedback_calibration(
                    store,
                    pack.name,
                    actor="human",
                    confirm=True,
                    profile=profile,
                    selected_suggestions=selection,
                    merge_existing=True,
                )
            except FeedbackCalibrationDenied as error:
                raise ApiError(403, getattr(error, "code", "feedback_calibration_denied"), str(error)) from None
            except FeedbackCalibrationError as error:
                raise ApiError(
                    400, getattr(error, "reason", "feedback_calibration_error"), str(error)
                ) from None
            document = _preferences_document(state, pack, store)
        finally:
            store.close()
    response = {
        "ok": True,
        "applied": bool(result.get("applied")),
        "result": result,
        "selected_suggestions": list(selection),
        **document,
    }
    response["applied_suggestions"] = list(result.get("applied_suggestions") or [])
    response["unapplied_suggestions"] = list(result.get("unapplied_suggestions") or [])
    response["hint_limit"] = int(result.get("hint_limit") or 8)
    return response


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
            scope_value = _text_field(fields.get("scope"), "scope", limit=16)
            if scope_value not in (None, "", "all", "ran"):
                raise ApiError(400, "invalid_scope")
            ran_only = scope_value == "ran"
            matched_run = API_RUN_DETAIL_ROUTE.match(path)
            matched_copy = API_LEAD_COPY_ROUTE.match(path)
            matched_preferences = API_PREFERENCES_ROUTE.match(path)
            matched_suggestions = API_SUGGESTIONS_ROUTE.match(path)
            if path == "/api/v1/packs":
                body = packs_payload(self._state)
            elif path == "/api/v1/workspace":
                body = workspace_payload(self._state)
            elif path == "/api/v1/readiness":
                body = readiness_payload(self._state)
            elif path == API_SETTINGS_SINKS_ROUTE:
                body = settings_sinks_payload(self._state)
            elif path == API_SINKS_FEISHU_CHATS_ROUTE:
                body = feishu_chats_payload(self._state)
            elif path == "/api/v1/query-plan":
                body = query_plan_payload(self._state, fields)
            elif path == "/api/v1/runs":
                body = list_runs_payload(self._state)
            elif path == API_SCHEDULES_ROUTE:
                body = schedules_payload(self._state)
            elif path == "/api/v1/rejudge/queue":
                body = rejudge_queue_payload(self._state)
            elif path == "/api/v1/deliveries":
                body = deliveries_payload(self._state, ran_only=ran_only)
            elif matched_copy is not None:
                body = lead_copy_payload(
                    self._state,
                    unquote(matched_copy.group(1)),
                    fields,
                    regenerate=False,
                )
            elif matched_run is not None:
                body = run_detail_payload(self._state, unquote(matched_run.group(1)))
            elif matched_preferences is not None or matched_suggestions is not None:
                matched = matched_preferences or matched_suggestions
                version = _text_field(fields.get("version"), "version", limit=64)
                body = pack_preferences_payload(
                    self._state, unquote(matched.group(1)), version
                )
            elif path not in ("/api/v1/status", "/api/v1/funnel", "/api/v1/batches", "/api/v1/leads"):
                raise ApiError(404, "unknown_path")
            else:
                limit = MAX_LIMIT
                state = None
                pack_filter = None
                library_mode = False
                library_offset = 0
                include_pending = True
                include_rejected = True
                if path == "/api/v1/leads":
                    limit_text = fields.get("limit")
                    if limit_text not in (None, ""):
                        if not str(limit_text).isdigit():
                            raise ApiError(400, "invalid_limit")
                        limit = max(1, min(MAX_LIMIT, int(limit_text)))
                    state = _text_field(fields.get("state"), "state", limit=32)
                    pack_filter = _text_field(fields.get("pack"), "pack", limit=128)
                    if pack_filter is not None and not re.match(
                        r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}(?:@[A-Za-z0-9][A-Za-z0-9._-]{0,63})?$",
                        pack_filter,
                    ):
                        raise ApiError(400, "invalid_pack_filter")
                    library_mode = str(fields.get("library") or "").strip().lower() in (
                        "1",
                        "true",
                        "yes",
                    )
                    if library_mode:
                        offset_text = fields.get("offset")
                        if offset_text not in (None, ""):
                            if not str(offset_text).isdigit():
                                raise ApiError(400, "invalid_offset")
                            library_offset = int(offset_text)
                        for flag_key in ("include_pending", "include_rejected"):
                            raw_flag = fields.get(flag_key)
                            if raw_flag in (None, ""):
                                continue
                            flag_text = str(raw_flag).strip().lower()
                            if flag_text not in ("0", "1", "false", "true"):
                                raise ApiError(400, "invalid_" + flag_key)
                            flag_value = flag_text in ("1", "true")
                            if flag_key == "include_pending":
                                include_pending = flag_value
                            else:
                                include_rejected = flag_value
                with self._state.db_lock:
                    store = Store.open(self._state.context)
                    try:
                        if path == "/api/v1/status":
                            body = {
                                "ok": True,
                                "scope": "ran" if ran_only else "all",
                                "status": stats.workspace_status(
                                    store,
                                    task_id=task_id,
                                    batch_id=batch_id,
                                    ran_only=ran_only,
                                    include_dashboard=True,
                                ),
                            }
                        elif path == "/api/v1/funnel":
                            body = {
                                "ok": True,
                                "scope": "ran" if ran_only else "all",
                                "task_id": task_id,
                                "batch_id": batch_id,
                                "funnel": stats.funnel(
                                    store,
                                    task_id=task_id,
                                    batch_id=batch_id,
                                    ran_only=ran_only,
                                ),
                                "dashboard": stats.dashboard_extras(
                                    store,
                                    task_id=task_id,
                                    batch_id=batch_id,
                                    ran_only=ran_only,
                                ),
                            }
                        elif path == "/api/v1/batches":
                            body = {
                                "ok": True,
                                "task_id": task_id,
                                "batches": stats.batches_summary(store, task_id=task_id),
                            }
                        elif library_mode:
                            library = stats.lead_library(
                                store,
                                task_id=task_id,
                                batch_id=batch_id,
                                pack=pack_filter,
                                include_pending=include_pending,
                                include_rejected=include_rejected,
                                limit=limit,
                                offset=library_offset,
                                ran_only=ran_only,
                                pack_names=[
                                    entry["name"] for entry in _discover_state_packs(self._state)
                                ],
                            )
                            body = {
                                "ok": True,
                                "scope": "ran" if ran_only else "all",
                                "task_id": task_id,
                                "batch_id": batch_id,
                                "state": state,
                                "pack": pack_filter,
                                "leads": library["leads"],
                                "library": {
                                    key: library[key]
                                    for key in (
                                        "total",
                                        "library_total",
                                        "offset",
                                        "limit",
                                        "has_more",
                                        "counts",
                                        "pack_counts",
                                    )
                                },
                            }
                        else:
                            body = {
                                "ok": True,
                                "scope": "ran" if ran_only else "all",
                                "task_id": task_id,
                                "batch_id": batch_id,
                                "state": state,
                                "pack": pack_filter,
                                "leads": stats.lead_list(
                                    store,
                                    task_id=task_id,
                                    batch_id=batch_id,
                                    state=state,
                                    pack=pack_filter,
                                    limit=limit,
                                    ran_only=ran_only,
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
            elif path == API_RUN_START_ROUTE:
                body = start_run(self._state, payload)
            elif path == API_SCHEDULES_ROUTE:
                body = create_schedule_payload(self._state, payload)
            elif path == "/api/v1/query-plan":
                body = query_plan_payload(self._state, payload)
            elif path == API_REJUDGE_RUN_ROUTE:
                body = rejudge_run_payload(self._state, payload)
            elif path == API_DELIVERY_AUTHORIZE_ROUTE:
                body = authorize_delivery_payload(self._state, payload)
            elif path == API_RISK_RESUME_ROUTE:
                body = risk_resume_payload(self._state, payload)
            elif path == API_SETTINGS_TEST_LLM_ROUTE:
                body = test_llm_payload(self._state, payload)
            elif path == API_SETTINGS_SOURCES_ROUTE:
                body = configure_source_payload(self._state, payload)
            elif path == API_SETTINGS_SINKS_ROUTE:
                body = update_sinks_payload(self._state, payload)
            elif path == API_SINKS_TEST_ROUTE:
                body = sink_test_payload(self._state, payload)
            elif path == API_SINKS_FEISHU_WS_ROUTE:
                body = feishu_ws_payload(self._state, payload)
            else:
                matched = API_SCHEDULE_TRIGGER_ROUTE.match(path)
                if matched is not None:
                    body = trigger_schedule_payload(
                        self._state, unquote(matched.group(1)), payload
                    )
                    self._api_send(200, body)
                    return
                matched = API_SCHEDULE_DETAIL_ROUTE.match(path)
                if matched is not None:
                    body = update_schedule_payload(
                        self._state, unquote(matched.group(1)), payload
                    )
                    self._api_send(200, body)
                    return
                matched = API_REVIEW_ROUTE.match(path)
                if matched is not None:
                    body = review_lead(self._state, unquote(matched.group(1)), payload)
                    self._api_send(200, body)
                    return
                matched = API_LEAD_COPY_ROUTE.match(path)
                if matched is not None:
                    body = lead_copy_payload(
                        self._state,
                        unquote(matched.group(1)),
                        payload,
                        regenerate=False,
                    )
                    self._api_send(200, body)
                    return
                matched = API_VERIFY_ROUTE.match(path)
                if matched is not None:
                    body = verify_lead_payload(
                        self._state, unquote(matched.group(1)), payload
                    )
                    self._api_send(200, body)
                    return
                matched = API_RUN_STOP_ROUTE.match(path)
                if matched is not None:
                    body = stop_run(self._state, unquote(matched.group(1)), payload)
                else:
                    matched = API_DELIVERY_ACTION_ROUTE.match(path)
                    if matched is not None:
                        raw_id = unquote(matched.group(1))
                        action = matched.group(2)
                        if action == "execute":
                            body = execute_delivery_payload(self._state, raw_id, payload)
                        elif action == "cancel":
                            body = cancel_delivery_payload(self._state, raw_id, payload)
                        else:
                            body = delivery_feedback_payload(self._state, raw_id, payload)
                    else:
                        matched = API_PREFERENCES_ROUTE.match(path)
                        if matched is not None:
                            fields = query_fields(query)
                            version = _text_field(
                                fields.get("version"), "version", limit=64
                            )
                            body = save_pack_preferences(
                                self._state,
                                unquote(matched.group(1)),
                                payload,
                                version,
                            )
                        else:
                            matched = API_SUGGESTIONS_CONFIRM_ROUTE.match(path)
                            if matched is None:
                                raise ApiError(404, "unknown_path")
                            fields = query_fields(query)
                            version = _text_field(
                                fields.get("version"), "version", limit=64
                            )
                            body = confirm_pack_suggestions_payload(
                                self._state,
                                unquote(matched.group(1)),
                                payload,
                                version,
                            )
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
        if (
            path in API_READ_ROUTES
            or API_LEAD_COPY_ROUTE.match(path)
            or API_RUN_DETAIL_ROUTE.match(path)
            or API_PREFERENCES_ROUTE.match(path)
            or API_SUGGESTIONS_ROUTE.match(path)
        ):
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
        if path.startswith(API_PREFIX + "/"):
            self._api_post(path, parsed.query, payload)
            return
        self._send(404, {"error": "unknown_path"})

    def _schedule_write(self, method: str) -> None:
        self._count()
        parsed = urlsplit(self.path)
        path = parsed.path
        payload, body_error = self._read_json_body()
        if body_error is not None:
            status, code = body_error
            self._send(status, {"error": code})
            return
        if not self._authorized():
            self._send(401, {"error": "unauthorized"})
            return
        try:
            identity_guard(
                self._state,
                payload,
                headers=self.headers,
                query=parse_qs(parsed.query or "", keep_blank_values=True),
            )
            matched = API_SCHEDULE_DETAIL_ROUTE.match(path)
            if matched is None:
                raise ApiError(404, "unknown_path")
            schedule_id = unquote(matched.group(1))
            if method in ("PATCH", "PUT"):
                body = update_schedule_payload(self._state, schedule_id, payload)
            else:
                body = delete_schedule_payload(self._state, schedule_id)
        except Exception as error:
            self._answer_error(error)
            return
        self._api_send(200, body)

    def do_PATCH(self) -> None:
        self._schedule_write("PATCH")

    def do_PUT(self) -> None:
        self._schedule_write("PUT")

    def do_DELETE(self) -> None:
        self._schedule_write("DELETE")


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
    _recover_runs_on_startup(context)
    state = _State(credential, identity, context=context, settings=settings)
    try:
        state.scheduler = _build_workspace_scheduler(state)
    except Exception:
        state.scheduler = None
    if state.scheduler is not None and getattr(
        state.settings, "scheduler_enabled", True
    ):
        state.scheduler.start()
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
        state.shutdown_scheduler()
        state.shutdown_runs()
        state.shutdown_sinks()
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through the launcher
    from .launcher import serve_main

    sys.exit(serve_main())
