"""Shared measurement helpers for the 1B workspace and coexistence proofs.

Everything here only observes: it starts test doubles that live in ``tmp_path``,
reads files, and records the measured values. Nothing predicts a result, and
nothing writes to the repository. Credential values are never recorded.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "core"
PROOF_DIR = os.environ.get("OSS_PROOF_DIR")
PROOF_FILE = (Path(PROOF_DIR) / "b1.json") if PROOF_DIR else None

LOCK_HOLDER = r"""
import json, os, sys
app, root, mode, client, instance_id = sys.argv[1:6]
clients = json.loads(sys.argv[6]) if len(sys.argv) > 6 else []
sys.path.insert(0, app)
from deepsale.workspace import WorkspaceContext
from deepsale.runtime import InstanceBusy, InstanceLock, new_identity

ctx = WorkspaceContext.open(root, mode=mode, clients=tuple(clients), client=client)
identity = new_identity(mode=mode, client=client, instance_id=instance_id, pid=os.getpid())
signal_path = str(ctx.root / "holder-ready.json")
try:
    lock = InstanceLock.acquire(ctx.lock_path, identity)
except InstanceBusy:
    with open(signal_path, "w", encoding="utf-8") as fh:
        json.dump({"busy": True, "pid": os.getpid()}, fh)
    sys.exit(9)
with open(signal_path, "w", encoding="utf-8") as fh:
    json.dump({"busy": False, "pid": os.getpid(), "nonce": identity.start_nonce, "lock": str(ctx.lock_path)}, fh)
for line in sys.stdin:
    command = line.strip()
    if command == "crash":
        os._exit(3)
    if command == "release":
        lock.release()
        sys.exit(0)
    if command == "raise":
        try:
            raise RuntimeError("holder failure")
        finally:
            lock.release()
sys.exit(0)
"""

LAUNCHER = r"""
import json, os, sys
app, root, mode, client, instance_id, report_path = sys.argv[1:7]
sys.path.insert(0, app)
from deepsale.runtime import start_instance

payload = {"root": root, "mode": mode, "client": client, "instance_id": instance_id}
if mode == "agency":
    payload["clients"] = ["acme", "globex"]
instance = start_instance(**payload)
with open(report_path, "w", encoding="utf-8") as fh:
    json.dump(
        {
            "launcher_pid": os.getpid(),
            "service_pid": instance.process.pid,
            "port": instance.port,
            "instance_id": instance.identity.instance_id,
            "nonce": instance.identity.start_nonce,
        },
        fh,
    )
for line in sys.stdin:
    command = line.strip()
    if command == "die":
        os._exit(0)
    if command == "stop":
        json.dump({"exit_code": instance.stop()}, sys.stdout)
        sys.stdout.flush()
sys.exit(0)
"""

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_FSCTL_SET_REPARSE_POINT = 0x000900A4
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003

LEGACY_SIM = r"""
import json, os, sys, threading, time
import socketserver
from http.server import BaseHTTPRequestHandler

root = sys.argv[1]
os.makedirs(root, exist_ok=True)
state = {"ticks": 0, "business": 0, "requests": 0, "stop": False}
ticks_path = os.path.join(root, "ticks.txt")
counts_path = os.path.join(root, "counts.json")

def save_counts():
    with open(counts_path, "w", encoding="utf-8") as fh:
        json.dump({"requests": state["requests"], "business": state["business"], "ticks": state["ticks"]}, fh)

def tick():
    while not state["stop"]:
        state["ticks"] += 1
        with open(ticks_path, "a", encoding="utf-8") as fh:
            fh.write("%d %.6f\n" % (state["ticks"], time.monotonic()))
        time.sleep(0.02)

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    def log_message(self, *args):
        pass
    def _send(self, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        state["requests"] += 1
        save_counts()
        if self.path == "/identity":
            self._send({"service": "legacy-sim", "pid": os.getpid(), "ticks": state["ticks"]})
        else:
            state["business"] += 1
            save_counts()
            self._send({"ok": True, "business": state["business"]})
    def do_POST(self):
        state["requests"] += 1
        state["business"] += 1
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        save_counts()
        self._send({"ok": True, "business": state["business"]})

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = True

server = Server(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
threading.Thread(target=tick, daemon=True).start()
open(ticks_path, "a", encoding="utf-8").close()
save_counts()
with open(os.path.join(root, "ready.json"), "w", encoding="utf-8") as fh:
    json.dump({"port": server.server_address[1], "pid": os.getpid()}, fh)
for line in sys.stdin:
    command = line.strip()
    if command == "stop":
        state["stop"] = True
        save_counts()
        server.shutdown()
        break
    if command == "crash":
        os._exit(5)
sys.exit(0)
"""

FAKE_SERVER = r"""
import json, os, sys, threading
import socketserver
from http.server import BaseHTTPRequestHandler
mode, state_dir = sys.argv[1], sys.argv[2]
os.makedirs(state_dir, exist_ok=True)
log_path = os.path.join(state_dir, "requests.txt")
identity = {
    "instance_id": "b1-impostor",
    "workspace": "agency/impostor",
    "start_nonce": "0000000000000000",
    "pid": os.getpid(),
    "port": 0,
}

def log(method, path, status, had_auth):
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write("%s %s %s auth=%d\n" % (method, path, status, 1 if had_auth else 0))

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    def log_message(self, *args):
        pass
    def _had_auth(self):
        return bool(self.headers.get("X-Instance-Token"))
    def _send(self, status, body, content_type="text/plain"):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def _record(self, status):
        log(self.command, self.path, status, self._had_auth())
    def do_GET(self):
        if mode == "redirect":
            self._record(302)
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if mode == "impostor" and self.path == "/identity":
            body = dict(identity)
            body["pid"] = os.getpid()
            body["port"] = server.server_address[1]
            self._record(200)
            self._send(200, json.dumps(body), "application/json")
            return
        self._record(200)
        self._send(200, "ok")
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if mode == "impostor" and self.path == "/challenge":
            try:
                challenge = json.loads(raw.decode("utf-8")).get("challenge", "")
            except ValueError:
                challenge = ""
            body = dict(identity)
            body["pid"] = os.getpid()
            body["port"] = server.server_address[1]
            body["challenge"] = challenge
            body["proof"] = "0" * 64
            self._record(200)
            self._send(200, json.dumps(body), "application/json")
            return
        self._record(200)
        self._send(200, "ok")

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = True

server = Server(("127.0.0.1", 0), Handler)
open(log_path, "a", encoding="utf-8").close()
with open(os.path.join(state_dir, "ready.json"), "w", encoding="utf-8") as fh:
    json.dump({"port": server.server_address[1], "pid": os.getpid()}, fh)

def control():
    for line in sys.stdin:
        if line.strip() == "stop":
            server.shutdown()
            return

threading.Thread(target=control, daemon=True).start()
server.serve_forever(0.05)
"""

# A peer that answers the public challenge in a specific wrong way. Every
# request is logged with whether a credential header was present, so a client
# that sends one is visible as an `auth=1` line. Modes:
#   no_proof      -> identity and echoed challenge, no proof field
#   wrong_secret  -> proof computed with a fictional secret
#   replay        -> proof for a different (replayed) challenge
#   wrong_identity-> another instance id
#   drop          -> closes the connection without a response
#   halfclose     -> correct proof using the secret on stdin, then Connection: close
PROOF_PEER = r"""
import hashlib, hmac, json, os, sys, threading
import socketserver
from http.server import BaseHTTPRequestHandler

mode, state_dir, app_dir = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, app_dir)
from deepsale.service import proof_for

secret = sys.stdin.readline().strip() if mode == "halfclose" else ""
os.makedirs(state_dir, exist_ok=True)
log_path = os.path.join(state_dir, "requests.txt")
identity = {
    "instance_id": "b1-peer",
    "workspace": "self-hosted/default",
    "start_nonce": "e" * 16,
    "pid": os.getpid(),
    "port": 0,
}

def log(method, path, had_auth):
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write("%s %s auth=%d\n" % (method, path, 1 if had_auth else 0))

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *args):
        pass
    def _had_auth(self):
        return bool(self.headers.get("X-Instance-Token"))
    def answer(self, body, close=False):
        data = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if close:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        if close:
            self.close_connection = True
    def do_GET(self):
        log(self.command, self.path, self._had_auth())
        body = dict(identity)
        body["pid"] = os.getpid()
        body["port"] = server.server_address[1]
        self.answer(body)
    def do_POST(self):
        log(self.command, self.path, self._had_auth())
        if mode == "drop":
            self.close_connection = True
            self.connection.close()
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            challenge = json.loads(raw.decode("utf-8")).get("challenge", "")
        except ValueError:
            challenge = ""
        body = dict(identity)
        body["pid"] = os.getpid()
        body["port"] = server.server_address[1]
        body["challenge"] = "0" * 32 if mode == "replay" else challenge
        if mode == "wrong_identity":
            body["instance_id"] = "b1-somebody-else"
        if mode == "wrong_secret":
            body["proof"] = proof_for("fictional-other-secret", body, body["challenge"])
        if mode == "malformed_proof":
            body["proof"] = "z" * 64
        if mode == "halfclose":
            body["proof"] = proof_for(secret, body, body["challenge"])
        self.answer(body, close=(mode == "halfclose"))

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = True

server = Server(("127.0.0.1", 0), Handler)
open(log_path, "a", encoding="utf-8").close()
identity["port"] = server.server_address[1]
with open(os.path.join(state_dir, "identity.json"), "w", encoding="utf-8") as fh:
    json.dump(identity, fh)
with open(os.path.join(state_dir, "ready.json"), "w", encoding="utf-8") as fh:
    json.dump({"port": server.server_address[1], "pid": os.getpid()}, fh)

def control():
    for line in sys.stdin:
        if line.strip() == "stop":
            server.shutdown()
            return

threading.Thread(target=control, daemon=True).start()
server.serve_forever(0.05)
"""


def record(case: str, observed: dict) -> None:
    """Append one measurement set to the proof file when one was requested."""
    if PROOF_FILE is None:
        return
    PROOF_FILE.parent.mkdir(parents=True, exist_ok=True)
    entries: list = []
    if PROOF_FILE.is_file():
        entries = json.loads(PROOF_FILE.read_text(encoding="utf-8"))
    entries.append({"case": case, "observed": observed})
    scratch = PROOF_FILE.with_name(PROOF_FILE.name + ".tmp")
    scratch.write_text(json.dumps(entries, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(scratch, PROOF_FILE)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(paths) -> dict[str, str]:
    """Hash a fixed list of files; a missing file is recorded as missing."""
    result: dict[str, str] = {}
    for item in paths:
        path = Path(item)
        result[path.name] = digest(path) if path.is_file() else "missing"
    return result


def snapshot_tree(root: Path) -> dict[str, str]:
    root = Path(root)
    return {
        path.relative_to(root).as_posix(): digest(path)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def wait_until(predicate, timeout: float = 20.0, interval: float = 0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition did not become true within %.1fs" % timeout)


def write_script(directory: Path, name: str, source: str) -> Path:
    path = Path(directory) / name
    path.write_text(source, encoding="utf-8")
    return path


def spawn(script: Path, *args, cwd: Path) -> subprocess.Popen:
    """Start a Python test double as its own process with the inherited env."""
    env = os.environ.copy()
    return subprocess.Popen(
        [sys.executable, "-B", str(script), *[str(arg) for arg in args]],
        cwd=str(cwd),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )


def send(proc: subprocess.Popen, command: str) -> None:
    proc.stdin.write(command + "\n")
    proc.stdin.flush()


def finish(proc: subprocess.Popen, command: str, timeout: float = 20.0) -> int:
    send(proc, command)
    code = proc.wait(timeout=timeout)
    proc.stdin.close()
    return code


def drain(proc: subprocess.Popen) -> tuple[str, str]:
    try:
        out, err = proc.communicate(timeout=10.0)
    except subprocess.TimeoutExpired:
        return "", "<still running>"
    return out or "", err or ""


def read_json(path: Path):
    path = Path(path)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_ticks(path: Path) -> list[tuple[int, float]]:
    path = Path(path)
    if not path.is_file():
        return []
    rows: list[tuple[int, float]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2:
            rows.append((int(parts[0]), float(parts[1])))
    return rows


def contiguous(rows: list[tuple[int, float]]) -> tuple[bool, int, int]:
    """Return (indices are 1..n with rising times, gaps, count)."""
    gaps = 0
    previous_index = 0
    previous_time = float("-inf")
    for index, moment in rows:
        if index != previous_index + 1 or moment <= previous_time:
            gaps += 1
        previous_index = index
        previous_time = max(previous_time, moment)
    return gaps == 0, gaps, len(rows)


def make_junction(link: Path, target: Path) -> Path | None:
    """Create a real directory junction (no privilege needed). None if refused."""
    link = Path(link)
    target = Path(target)
    if sys.platform != "win32":
        try:
            link.symlink_to(target, target_is_directory=True)
            return link
        except OSError:
            return None

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CreateFileW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    kernel32.DeviceIoControl.restype = ctypes.c_int
    kernel32.DeviceIoControl.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    link.mkdir(parents=True, exist_ok=False)
    substitute = "\\??\\" + str(target)
    path_bytes = len(substitute) * 2 + 4
    buffer = ctypes.create_string_buffer(8 + 8 + path_bytes)
    struct.pack_into(
        "<IHHHHHH",
        buffer,
        0,
        _IO_REPARSE_TAG_MOUNT_POINT,
        8 + path_bytes,
        0,
        0,
        len(substitute) * 2,
        len(substitute) * 2 + 2,
        0,
    )
    buffer[16 : 16 + len(substitute) * 2] = substitute.encode("utf-16-le")

    handle = kernel32.CreateFileW(
        str(link),
        0xC0000000,
        7,
        None,
        3,
        0x02000000 | 0x00200000,
        None,
    )
    if not handle or handle == ctypes.c_void_p(-1).value:
        link.rmdir()
        return None
    returned = ctypes.c_uint32(0)
    ok = kernel32.DeviceIoControl(
        handle,
        _FSCTL_SET_REPARSE_POINT,
        buffer,
        8 + 8 + path_bytes,
        None,
        0,
        ctypes.byref(returned),
        None,
    )
    kernel32.CloseHandle(handle)
    if not ok:
        link.rmdir()
        return None
    return link


def git_provenance() -> dict:
    """Read-only Git facts; never stages or commits."""
    facts: dict = {}
    for key, args in (
        ("head", ("rev-parse", "HEAD")),
        ("status", ("status", "--porcelain")),
    ):
        try:
            proc = subprocess.run(
                ["git", "-C", str(REPO_ROOT), *args],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
        except OSError:
            return {}
        if proc.returncode != 0:
            return {}
        text = proc.stdout.decode("utf-8", "replace").strip()
        facts[key] = text if key == "head" else len([line for line in text.splitlines() if line])
    return facts
