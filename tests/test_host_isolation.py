"""1E host isolation: the plugin contract against real engines.

Two halves, one truth:

* The engine and the plugin's connection discipline are exercised here over real
  loopback sockets, with the same four host scenarios the plan names. The client
  half of the contract (challenge → identity proof → credential on the same
  connection) is mirrored in Python because the controlled verification harness
  only allows Python and git child processes; a spawn of ``node`` is refused by
  that harness before it starts.
* The real Node build is exercised by ``plugin/scripts/e2e-host.mjs``, which is
  driven outside that harness and records the same four scenarios plus the
  command handler, the client bundle registration and the lookalike double. This
  file checks that the built artifacts are present, in sync and free of a
  private address, and runs the Node runner when the harness is not active.

Nothing here uses a real platform, a network peer, a model or a private
installation.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import socketserver
import subprocess
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from deepsale.launcher import start_service, token_path
from deepsale.service import HOST
from deepsale.store import Store

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugin"
LIB = PLUGIN / "lib"
NODE_RUNNER = PLUGIN / "scripts" / "e2e-host.mjs"
GUARDED = bool(os.environ.get("OSS_TEST_ROOT"))


class PluginMirror:
    """The plugin's resolve/prove/send contract, mirrored for the engine tests."""

    def __init__(self, workspace_dir: Path | None, *, env: dict | None = None) -> None:
        self.workspace_dir = workspace_dir
        self.env = dict(env or {})

    # -- configuration -----------------------------------------------------
    def resolve(self) -> dict:
        if self.workspace_dir is None:
            return {"ok": False, "status": 503, "code": "workspace_unconfigured"}
        service = Path(self.workspace_dir) / "run" / "service.json"
        token = Path(self.workspace_dir) / "run" / "instance.token"
        if not service.exists() or not token.exists():
            return {"ok": False, "status": 503, "code": "workspace_unconfigured"}
        record = json.loads(service.read_text(encoding="utf-8"))
        host = str(record.get("host") or HOST)
        port = int(record.get("port") or 0)
        if host != HOST or not 1 <= port <= 65535:
            return {"ok": False, "status": 503, "code": "forbidden_port"}
        if port == 8520:
            return {"ok": False, "status": 503, "code": "forbidden_port"}
        expected_workspace = self.env.get("DEEPSALE_EXPECTED_WORKSPACE")
        if expected_workspace and record.get("workspace") != expected_workspace:
            return {"ok": False, "status": 502, "code": "identity_mismatch"}
        expected_client = self.env.get("DEEPSALE_EXPECTED_CLIENT")
        if expected_client and record.get("client") != expected_client:
            return {"ok": False, "status": 502, "code": "identity_mismatch"}
        credential = token.read_text(encoding="utf-8").strip()
        if len(credential) < 16:
            return {"ok": False, "status": 503, "code": "workspace_unconfigured"}
        return {
            "ok": True,
            "host": host,
            "port": port,
            "credential": credential,
            "record": record,
        }

    # -- one verified connection ------------------------------------------
    def call(self, method: str, path: str, payload=None) -> dict:
        target = self.resolve()
        if not target["ok"]:
            return target
        record = target["record"]
        connection = http.client.HTTPConnection(HOST, target["port"], timeout=10)
        try:
            connection.connect()
            connection.auto_open = 0
            nonce = os.urandom(16).hex()
            answer = self._post(connection, "/challenge", {"challenge": nonce})
            for field in ("instance_id", "workspace", "start_nonce", "pid", "port"):
                if field not in answer:
                    return {"ok": False, "status": 502, "code": "identity_mismatch"}
            if (
                answer["instance_id"] != record["instance_id"]
                or answer["workspace"] != record["workspace"]
                or str(answer["start_nonce"]) != str(record["start_nonce"])
                or int(answer["port"]) != target["port"]
            ):
                return {"ok": False, "status": 502, "code": "identity_mismatch"}
            if answer.get("challenge") != nonce:
                return {"ok": False, "status": 502, "code": "proof_invalid"}
            expected = _proof_for(target["credential"], record, nonce)
            if answer.get("proof") != expected:
                return {"ok": False, "status": 502, "code": "proof_invalid"}
            status, body = self._request(
                connection, method, path, payload, target["credential"]
            )
        except (OSError, http.client.HTTPException, ValueError, KeyError):
            return {"ok": False, "status": 503, "code": "engine_unreachable"}
        finally:
            connection.close()
        if not isinstance(body, dict):
            return {"ok": False, "status": 502, "code": "identity_mismatch"}
        if body.get("instance_id") != record["instance_id"]:
            return {"ok": False, "status": 502, "code": "identity_mismatch"}
        if body.get("workspace") != record["workspace"]:
            return {"ok": False, "status": 502, "code": "identity_mismatch"}
        if status != 200:
            return {
                "ok": False,
                "status": status,
                "code": str(body.get("error") or "engine_error"),
                "detail": str(body.get("detail") or ""),
                "body": body,
            }
        return {"ok": True, "status": status, "body": body}

    def _post(self, connection, path, payload) -> dict:
        status, body = self._request(connection, "POST", path, payload, None)
        if status != 200 or not isinstance(body, dict):
            raise ValueError("challenge_refused")
        return body

    def _request(self, connection, method, path, payload, credential):
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if credential is not None:
            headers["X-Instance-Token"] = credential
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        data = response.read(262144)
        try:
            document = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            document = None
        return response.status, document

    # -- the surface the sidebar and the command share --------------------
    def status(self, query: str = "") -> dict:
        return self.call("GET", "/api/v1/status" + query)

    def funnel(self, query: str = "") -> dict:
        return self.call("GET", "/api/v1/funnel" + query)

    def leads(self, query: str = "") -> dict:
        return self.call("GET", "/api/v1/leads" + query)

    def batches(self, query: str = "") -> dict:
        return self.call("GET", "/api/v1/batches" + query)

    def run_batch(self, payload: dict) -> dict:
        return self.call("POST", "/api/v1/batches/run", payload)

    def review(self, lead_ref: str, payload: dict) -> dict:
        return self.call("POST", "/api/v1/leads/%s/review" % lead_ref, payload)

    def export(self, payload: dict) -> dict:
        return self.call("POST", "/api/v1/export", payload)


def _proof_for(credential: str, record: dict, challenge: str) -> str:
    import hashlib
    import hmac

    message = "|".join(
        (
            "deepsale-b1-proof-v1",
            str(record["instance_id"]),
            str(record["workspace"]),
            str(record["start_nonce"]),
            str(record["pid"]),
            str(record["port"]),
            str(challenge),
        )
    )
    return hmac.new(credential.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def _workspace(context) -> Path:
    return Path(context.base_dir)


def _open_store(context) -> Store:
    return Store.open(context)


@pytest.fixture
def single(tmp_path):
    handle = start_service(tmp_path / "instance", mode="self-hosted", client="default")
    try:
        yield handle
    finally:
        handle.stop()


def _run(mirror: PluginMirror, marker: str) -> dict:
    answer = mirror.run_batch({"marker": marker})
    assert answer["ok"], answer
    return answer["body"]


def test_scenario_one_empty_workspace_marked_batch(single) -> None:
    """Empty workspace → one marked batch → the sidebar and command agree."""
    mirror = PluginMirror(_workspace(single.context))
    empty = mirror.status()
    assert empty["ok"] and empty["body"]["status"]["funnel"]["total_leads"] == 0

    marker = "PYTEST-MARK-1"
    body = _run(mirror, marker)
    assert len(body["lead_codes"]) == 6
    assert body["dispositions"] == {"pending_review": 3, "rejected": 2, "needs_rejudge": 1}
    funnel = body["funnel"]
    assert funnel["pending_review"] == 3
    assert funnel["pending_push"] == 0
    assert funnel["pending_delivery_tasks"] == 0
    assert funnel["delivered_cards"] == 0
    marked = [lead for lead in body["leads"] if marker in lead["text"]]
    assert len(marked) == 1
    # What the command renders is this same document; both surfaces read it.
    status = mirror.status()
    assert status["body"]["status"]["funnel"] == funnel
    assert status["body"]["instance_id"] == body["instance_id"]
    leads = mirror.leads()
    assert leads["ok"] and len(leads["body"]["leads"]) == 6
    assert {lead["lead_code"] for lead in leads["body"]["leads"]} == set(body["lead_codes"])


def test_scenario_two_sidebar_only_pass_then_sqlite(single) -> None:
    mirror = PluginMirror(_workspace(single.context))
    body = _run(mirror, "PYTEST-MARK-2")
    target = next(lead for lead in body["leads"] if lead["state"] == "pending_review" and lead["object_type"] == "post")
    answer = mirror.review(target["lead_code"], {"actor": "human", "scope": "review_only", "decision": "pass"})
    assert answer["ok"], answer
    assert answer["body"]["decision"]["scope"] == "review_only"
    assert answer["body"]["decision"]["authorization_id"] is None

    after = mirror.status()
    funnel = after["body"]["status"]["funnel"]
    assert (funnel["pending_review"], funnel["pending_push"], funnel["pending_delivery_tasks"], funnel["delivered_cards"]) == (2, 1, 0, 0)

    store = _open_store(single.context)
    try:
        decisions = store._connection.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        tasks = store._connection.execute("SELECT COUNT(*) FROM delivery_tasks").fetchone()[0]
        deliveries = store._connection.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]
        row = store._connection.execute(
            "SELECT decision, actor, scope FROM decisions d JOIN leads l USING(lead_id) WHERE l.code = ?",
            (target["lead_code"],),
        ).fetchone()
    finally:
        store.close()
    assert (decisions, tasks, deliveries) == (1, 0, 0)
    assert tuple(row) == ("pass", "human", "review_only")
    # A repeated pass is idempotent and still creates nothing.
    again = mirror.review(target["lead_code"], {"actor": "human", "decision": "pass"})
    assert again["ok"] and again["body"]["decision"]["idempotent"] is True
    assert mirror.funnel()["body"]["funnel"]["pending_delivery_tasks"] == 0


class _Lookalike(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, handler) -> None:
        super().__init__(address, handler)
        self.requests = 0
        self.credential_requests = 0
        self.business_requests = 0
        self.lock = threading.Lock()


class _LookalikeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args) -> None:
        pass

    def _answer(self) -> None:
        data = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        with self.server.lock:
            self.server.requests += 1
            if self.headers.get("X-Instance-Token") is not None:
                self.server.credential_requests += 1
            if not self.path.startswith("/challenge"):
                self.server.business_requests += 1
        self._answer()

    def do_GET(self) -> None:
        with self.server.lock:
            self.server.requests += 1
            if self.headers.get("X-Instance-Token") is not None:
                self.server.credential_requests += 1
            self.server.business_requests += 1
        self._answer()


def _start_lookalike(port: int) -> _Lookalike:
    server = _Lookalike((HOST, port), _LookalikeHandler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    server.thread = thread
    return server


def _stop_lookalike(server: _Lookalike) -> None:
    server.shutdown()
    server.server_close()
    server.thread.join(5)


def test_scenario_three_restart_and_refused_lookalike(tmp_path, single) -> None:
    mirror = PluginMirror(_workspace(single.context))
    body = _run(mirror, "PYTEST-MARK-3")
    target = next(lead for lead in body["leads"] if lead["state"] == "pending_review")
    first = mirror.review(target["lead_code"], {"actor": "human", "decision": "pass"})
    assert first["ok"]

    # Copy the configuration of this start, then stop it: the copy still names a
    # start that no longer answers. This is the crashed-engine / hijacked-port
    # case without ever killing a process here.
    scratch = tmp_path / "stale-config" / "run"
    scratch.mkdir(parents=True)
    shutil.copy2(single.context.service_path, scratch / "service.json")
    shutil.copy2(token_path(single.context), scratch / "instance.token")
    record = json.loads((scratch / "service.json").read_text(encoding="utf-8"))
    port = int(record["port"])
    single.stop(timeout=20)
    assert not single.context.service_path.exists()

    restored = start_service(tmp_path / "instance", mode="self-hosted", client="default")
    try:
        again = PluginMirror(_workspace(restored.context))
        funnel = again.status()["body"]["status"]["funnel"]
        assert (funnel["pending_review"], funnel["pending_push"]) == (2, 1)
        assert again.review(target["lead_code"], {"actor": "human", "decision": "pass"})["ok"]
    finally:
        restored.stop(timeout=20)

    # The lookalike holds the configured port and answers exactly {"ok": true}.
    lookalike = _start_lookalike(port)
    try:
        stale = PluginMirror(scratch.parent)
        refused = stale.status()
        assert refused["ok"] is False
        assert refused["code"] == "identity_mismatch", refused
        refused_review = stale.review(target["lead_code"], {"actor": "human", "decision": "reject"})
        assert refused_review["ok"] is False
        assert lookalike.credential_requests == 0
        assert lookalike.business_requests == 0
    finally:
        _stop_lookalike(lookalike)

    # A stale credential left by a crashed start must not block the next start,
    # and the refused reject must not appear anywhere.
    final = start_service(tmp_path / "instance", mode="self-hosted", client="default")
    try:
        last = PluginMirror(_workspace(final.context))
        funnel = last.status()["body"]["status"]["funnel"]
        assert (funnel["pending_review"], funnel["pending_push"], funnel["delivered_cards"]) == (2, 1, 0)
        store = _open_store(final.context)
        try:
            rows = store._connection.execute(
                "SELECT decision FROM decisions d JOIN leads l USING(lead_id) WHERE l.code = ?",
                (target["lead_code"],),
            ).fetchall()
        finally:
            store.close()
        assert [row[0] for row in rows] == ["pass"]
    finally:
        final.stop(timeout=20)


def test_scenario_four_agency_two_workspaces_never_cross(tmp_path) -> None:
    root = tmp_path / "instance"
    alpha = start_service(root, mode="agency", clients=("client_alpha",), client="client_alpha", init=True)
    beta = start_service(root, mode="agency", clients=("client_beta",), client="client_beta", init=True)
    try:
        alpha_mirror = PluginMirror(_workspace(alpha.context), env={"DEEPSALE_EXPECTED_CLIENT": "client_alpha"})
        beta_mirror = PluginMirror(_workspace(beta.context), env={"DEEPSALE_EXPECTED_CLIENT": "client_beta"})
        alpha_run = _run(alpha_mirror, "ALPHA-PY-MARK")
        beta_run = _run(beta_mirror, "BETA-PY-MARK")
        assert alpha_run["lead_codes"][0] == beta_run["lead_codes"][0] == "DS-000001"
        alpha_leads = alpha_mirror.leads()["body"]["leads"]
        beta_leads = beta_mirror.leads()["body"]["leads"]
        assert alpha_leads[0]["lead_code"] == beta_leads[0]["lead_code"]
        assert alpha_leads[0]["text"] != beta_leads[0]["text"]
        assert alpha_run["batch_id"] != beta_run["batch_id"]

        alpha_target = next(lead for lead in alpha_leads if lead["state"] == "pending_review")
        beta_target = next(lead for lead in beta_leads if lead["state"] == "pending_review")
        assert alpha_mirror.review(alpha_target["lead_code"], {"actor": "human", "decision": "pass"})["ok"]
        assert beta_mirror.review(beta_target["lead_code"], {"actor": "human", "decision": "reject"})["ok"]

        # A beta session naming alpha's workspace or client is refused.
        cross_workspace = beta_mirror.call(
            "GET", "/api/v1/status?workspace=" + alpha.context.workspace.replace("/", "%2F")
        )
        assert cross_workspace["ok"] is False and cross_workspace["status"] == 403
        assert cross_workspace["code"] == "workspace_mismatch"
        cross_client = beta_mirror.call("GET", "/api/v1/leads?client=client_alpha")
        assert cross_client["ok"] is False and cross_client["status"] == 403
        assert cross_client["code"] == "client_mismatch"
        # A batch id from the other database simply does not exist here.
        assert beta_mirror.leads("?batch_id=" + alpha_run["batch_id"])["body"]["leads"] == []

        # Both databases still hold exactly their own decision.
        for handle, code, expected in (
            (alpha, alpha_target["lead_code"], "pass"),
            (beta, beta_target["lead_code"], "reject"),
        ):
            store = _open_store(handle.context)
            try:
                row = store._connection.execute(
                    "SELECT decision, actor, scope FROM decisions d JOIN leads l USING(lead_id) WHERE l.code = ?",
                    (code,),
                ).fetchone()
                tasks = store._connection.execute("SELECT COUNT(*) FROM delivery_tasks").fetchone()[0]
                cards = store._connection.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]
            finally:
                store.close()
            assert tuple(row) == (expected, "human", "review_only")
            assert (tasks, cards) == (0, 0)
        alpha_funnel = alpha_mirror.funnel()["body"]["funnel"]
        beta_funnel = beta_mirror.funnel()["body"]["funnel"]
        assert (alpha_funnel["approved"], alpha_funnel["rejected_human"]) == (1, 0)
        assert (beta_funnel["approved"], beta_funnel["rejected_human"]) == (0, 1)
        assert alpha_funnel["pending_push"] == 1 and beta_funnel["pending_push"] == 0
    finally:
        alpha.stop(timeout=20)
        beta.stop(timeout=20)


def test_plugin_contract_refuses_unconfigured_and_reserved(tmp_path) -> None:
    unconfigured = PluginMirror(None)
    assert unconfigured.resolve()["code"] == "workspace_unconfigured"

    scratch = tmp_path / "contract-probe"
    try:
        (scratch / "run").mkdir(parents=True, exist_ok=True)
        for port, host in ((8520, HOST), (5000, "0.0.0.0"), (5000, "192.0.2.10")):
            (scratch / "run" / "service.json").write_text(
                json.dumps(
                    {
                        "instance_id": "probe",
                        "workspace": "self-hosted/default",
                        "mode": "self-hosted",
                        "client": "default",
                        "start_nonce": "probe",
                        "pid": os.getpid(),
                        "port": port,
                        "host": host,
                    }
                ),
                encoding="utf-8",
            )
            (scratch / "run" / "instance.token").write_text("a" * 32, encoding="utf-8")
            answer = PluginMirror(scratch).resolve()
            assert answer["ok"] is False and answer["code"] == "forbidden_port", (port, host)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _manifest() -> dict:
    return json.loads((PLUGIN / "package.json").read_text(encoding="utf-8"))


def test_plugin_manifest_and_patch_are_the_host_contract() -> None:
    manifest = _manifest()
    assert manifest["name"] == "@deepsale/dsh-plugin"
    assert manifest["type"] == "module"
    assert manifest["main"] == "lib/index.js"
    assert manifest["exports"] == {
        ".": "./lib/index.js",
        "./client": "./lib/client.js",
        "./package.json": "./package.json",
    }
    assert manifest["dsh"]["bundle"] == {"patch": "./cordis.patch.yml"}
    assert manifest["dsh"]["client"] == {
        "platform": "web",
        "inject": ["@deepseek-ai/dsh-client-ui-slots"],
    }
    assert manifest["dsh"]["compatibility"] == {"dshReleases": {"0.2.2-rc.1+": "compatible"}}
    assert manifest["scripts"] == {"build": "node scripts/build.mjs && node scripts/build-client.mjs"}
    patch = (PLUGIN / "cordis.patch.yml").read_text(encoding="utf-8")
    assert patch.strip() == "- insert:\n    - id: deepsale\n      name: '@deepsale/dsh-plugin'"


def test_plugin_build_is_in_sync_and_free_of_private_addresses() -> None:
    for name in ("index.js", "agent.js", "ops.js"):
        source = (PLUGIN / "src" / "node" / name).read_bytes()
        built = (LIB / name).read_bytes()
        assert source == built, name
    client_source = (PLUGIN / "src" / "client" / "index.js").read_text(encoding="utf-8")
    client_built = (LIB / "client.js").read_text(encoding="utf-8")
    assert client_built.count("__ModuleLoader__.load(") == 1
    assert '@deepsale/dsh-plugin' in client_built
    assert "factory:require=>" in client_built
    assert "return module.exports" in client_built
    assert "#deepsale-oss-root" in client_built
    assert "sidebar.panellist" in client_built and "'main'" in client_built
    assert "order: 30" in client_built and "DeepSale OSS" in client_built
    assert "actor: 'human'" in client_built and "scope: 'review_only'" in client_built
    assert "/deepsale/api/v1" in client_built
    # No external host, no CDN, no second React, no direct engine port.
    for text in (client_built, client_source):
        for marker in ("http://", "https://", "//cdn", "unpkg", "jsdelivr", "esm.sh", "cdn."):
            assert marker not in text, marker
        assert "import React" not in text
    # No external host in the Node half: the only URL literal is the loopback
    # base used to parse a relative request path.
    import re

    for name in ("index.js", "agent.js", "ops.js"):
        text = (LIB / name).read_text(encoding="utf-8")
        for found in re.findall(r"https?://[^\s'\"]+", text):
            assert found.startswith("http://127.0.0.1"), (name, found)
    ops_text = (LIB / "ops.js").read_text(encoding="utf-8")
    assert "RESERVED_PORT = 8520" in ops_text
    assert "DEEPSALE_WORKSPACE_DIR" in ops_text
    assert "DEEPSALE_SERVICE_FILE" in ops_text and "DEEPSALE_TOKEN_FILE" in ops_text
    assert "x-instance-token" in ops_text.lower()
    assert "forbidden_port" in ops_text and "workspace_unconfigured" in ops_text
    assert "identity_mismatch" in ops_text and "proof_invalid" in ops_text


def test_plugin_node_half_registers_the_command_and_proxy() -> None:
    index = (LIB / "index.js").read_text(encoding="utf-8")
    agent = (LIB / "agent.js").read_text(encoding="utf-8")
    assert "export const name = 'deepsale'" in index
    assert "export const inject = ['webServer', 'commands']" in index
    assert "kind: 'prefix'" in index and "path: ROUTE_PREFIX" in index
    assert "'/deepsale'" in index
    assert "deepsale-status" in agent
    assert "ctx.commands.register" in agent
    assert "kind: 'error'" in agent and "kind: 'success'" in agent


def test_plugin_node_runner_is_present_and_runs_outside_the_harness(tmp_path) -> None:
    """The real Node build: run here when permitted, always assert the artifact.

    The controlled harness allows only python and git child processes, so it
    refuses a ``node`` spawn before it starts. Under that harness this test
    verifies the runner is the committed one; the dedicated host run executes
    ``plugin/scripts/e2e-host.mjs`` outside the harness and records every check
    in ``host_proof.json``.
    """
    assert NODE_RUNNER.exists()
    runner_text = NODE_RUNNER.read_text(encoding="utf-8")
    assert "scenarioSingle" in runner_text and "scenarioAgency" in runner_text
    assert "lookalike received zero credential requests" in runner_text
    if GUARDED:
        # The runner still has to be a complete, committed artifact.
        assert "lookalike took the configured port" in runner_text
        assert "agency: naming the other client is 403" in runner_text
        return
    node = shutil.which("node")
    assert node, "node is required to run the plugin build under plain pytest"
    command = [node, str(NODE_RUNNER), "--root", str(tmp_path / "e2e"), "--json", str(tmp_path / "e2e.json")]
    completed = subprocess.run(command, cwd=str(REPO), text=True, capture_output=True, timeout=180)
    assert completed.returncode == 0, completed.stdout[-4000:] + completed.stderr[-4000:]
    summary = json.loads((tmp_path / "e2e.json").read_text(encoding="utf-8"))
    assert summary["ok"] is True and summary["failures"] == 0
    assert summary["checks"] and all(entry["ok"] for entry in summary["checks"])
    names = {entry["name"] for entry in summary["checks"]}
    assert "single: lookalike received zero credential requests" in names
    assert "agency: naming the other workspace is 403" in names
    assert "client: registers sidebar.panellist and main" in names
    assert "node: command registers once" in names
