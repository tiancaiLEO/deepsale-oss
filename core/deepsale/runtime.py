"""One-start instance identity, the single-writer lock and the lifecycle entry.

The service process owns the workspace lock for its whole lifetime. The launcher
only starts it and talks to it: if the launcher dies, the child sees its input
close, stops and releases the lock, so no second instance can start and no
orphan keeps serving. The one-start credential travels over the child's private
input pipe, never through the environment or the command line, and the child runs
with a minimal environment and with user site-packages, ``PYTHONPATH`` and the
current directory left out of ``sys.path``.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

from .service import HOST, InstanceClient, ServiceError, read_json, write_json
from .workspace import (
    MODES,
    SELF_HOSTED,
    SharedStorage,
    UnsafePath,
    WorkspaceContext,
    WorkspaceError,
    require_private_entry,
)

_CORE_DIR = Path(__file__).resolve().parent.parent
_INSTANCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
# The byte range that is actually locked sits past the identity record, so a
# contender can still read who holds the workspace (Windows byte-range locks
# deny access to the locked bytes only).
_LOCK_OFFSET = 4096
EXIT_OK = 0
EXIT_IDENTITY_MISMATCH = 3
EXIT_FORBIDDEN = 4
EXIT_BUSY = 6
_CHILD_FLAGS = ("-B", "-s", "-P")
_ALLOWED_ENVIRONMENT = (
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "PATHEXT",
    "COMSPEC",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
    "TEMP",
    "TMP",
)
_BOOT = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[2])\n"
    "from deepsale.runtime import run_child\n"
    "sys.exit(run_child(json.loads(sys.argv[1])))\n"
)


class InstanceError(RuntimeError):
    code = "instance_error"


class InstanceBusy(InstanceError):
    code = "instance_busy"

    def __init__(self, holder: dict | None) -> None:
        self.holder = dict(holder or {})
        self.exit_code = None
        self.pid = None
        super().__init__("workspace already owned by %r" % (self.holder.get("instance_id"),))


class StartupFailed(InstanceError):
    code = "startup_failed"

    def __init__(self, exit_code, detail: str = "") -> None:
        self.exit_code = exit_code
        self.detail = detail
        self.aborted_exit_code = None
        super().__init__("service did not start (exit %r): %s" % (exit_code, detail))


class LockLost(InstanceError):
    code = "lock_lost"


@dataclass(frozen=True)
class InstanceIdentity:
    instance_id: str
    workspace: str
    mode: str
    client: str
    start_nonce: str
    pid: int | None = None

    def public(self) -> dict:
        return {
            "instance_id": self.instance_id,
            "workspace": self.workspace,
            "mode": self.mode,
            "client": self.client,
            "start_nonce": self.start_nonce,
            "pid": self.pid,
        }


def new_identity(
    *,
    mode: str,
    client: str,
    instance_id: str,
    nonce: str | None = None,
    pid: int | None = None,
) -> InstanceIdentity:
    if mode not in MODES:
        raise InstanceError("unknown mode")
    if not isinstance(instance_id, str) or not _INSTANCE_ID.match(instance_id):
        raise InstanceError("instance id must be non-empty and portable")
    start_nonce = nonce or secrets.token_hex(8)
    if not isinstance(start_nonce, str) or not start_nonce:
        raise InstanceError("a start nonce is required")
    return InstanceIdentity(
        instance_id=instance_id,
        workspace="%s/%s" % (mode, client),
        mode=mode,
        client=client,
        start_nonce=start_nonce,
        pid=pid,
    )


def _lock_region(handle: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(handle, _LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_region(handle: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(handle, _LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_UN)


def child_environment(context: WorkspaceContext) -> dict:
    """A minimal, workspace-owned environment for the service process."""
    environment = {
        name: os.environ[name] for name in _ALLOWED_ENVIRONMENT if name in os.environ
    }
    private = str(context.process_dir)
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        environment[name] = private
    return environment


def child_command(executable: str | None, payload: dict) -> list:
    return [
        executable or sys.executable,
        *_CHILD_FLAGS,
        "-c",
        _BOOT,
        json.dumps(payload, sort_keys=True),
        str(_CORE_DIR),
    ]


class InstanceLock:
    """Exclusive owner of one workspace; crash-reclaimable by the OS."""

    def __init__(self, path: Path, handle: int, identity: InstanceIdentity) -> None:
        self.path = Path(path)
        self._handle = handle
        self.identity = identity

    @classmethod
    def acquire(cls, path, identity: InstanceIdentity) -> "InstanceLock":
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = None
        for _ in range(2):
            try:
                handle = os.open(str(path), os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
                break
            except FileExistsError:
                require_private_entry(path)
                try:
                    handle = os.open(str(path), os.O_RDWR)
                    break
                except FileNotFoundError:
                    continue
        if handle is None:
            raise UnsafePath("lock_not_creatable", path.name)
        try:
            info = os.fstat(handle)
            entry = os.lstat(path)
            if (info.st_dev, info.st_ino) != (entry.st_dev, entry.st_ino):
                raise UnsafePath("lock_replaced", path.name)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise SharedStorage("lock_is_shared", path.name)
            _lock_region(handle)
        except OSError:
            holder = read_json(path)
            os.close(handle)
            raise InstanceBusy(holder if isinstance(holder, dict) else {}) from None
        except BaseException:
            os.close(handle)
            raise
        try:
            os.lseek(handle, 0, os.SEEK_SET)
            os.ftruncate(handle, 0)
            os.write(handle, json.dumps(identity.public(), sort_keys=True).encode("utf-8"))
        except BaseException:
            _unlock_region(handle)
            os.close(handle)
            raise
        return cls(path, handle, identity)

    def owner(self) -> dict:
        holder = read_json(self.path)
        return holder if isinstance(holder, dict) else {}

    def owned_by(self, identity: InstanceIdentity) -> bool:
        holder = self.owner()
        return (holder.get("instance_id"), holder.get("start_nonce")) == (
            identity.instance_id,
            identity.start_nonce,
        )

    def release(self) -> None:
        if self._handle is None:
            return
        owned = self.owned_by(self.identity)
        _unlock_region(self._handle)
        os.close(self._handle)
        self._handle = None
        if not owned:
            raise LockLost("the lock record no longer names this instance")

    def close(self) -> None:
        if self._handle is None:
            return
        try:
            _unlock_region(self._handle)
        except OSError:
            pass
        os.close(self._handle)
        self._handle = None

    def __enter__(self) -> "InstanceLock":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


def _clear_owned_files(context: WorkspaceContext, identity: InstanceIdentity) -> None:
    """Remove only records that name this start. Call while holding the lock."""
    for path in (context.session_path, context.service_path):
        try:
            record = read_json(path)
        except WorkspaceError:
            continue
        if not isinstance(record, dict):
            continue
        if record.get("instance_id") != identity.instance_id:
            continue
        if str(record.get("start_nonce")) != identity.start_nonce:
            continue
        try:
            path.unlink()
        except (FileNotFoundError, OSError):
            pass
    try:
        flag = read_json(context.stop_path)
    except WorkspaceError:
        flag = None
    if isinstance(flag, dict) and str(flag.get("start_nonce")) == identity.start_nonce:
        try:
            context.stop_path.unlink()
        except (FileNotFoundError, OSError):
            pass


def _watch_input(stop_event: threading.Event) -> None:
    try:
        for line in sys.stdin:
            if line.strip() == "stop":
                break
    except (OSError, ValueError):
        pass
    stop_event.set()


def run_child(payload: dict) -> int:
    """Service-process entry: take the lock, publish this start, serve, clean up."""
    credential = sys.stdin.readline().strip()
    if not credential:
        return EXIT_IDENTITY_MISMATCH
    try:
        context = WorkspaceContext.open(
            payload["root"],
            mode=payload["mode"],
            clients=tuple(payload.get("clients") or ()),
            client=payload["client"],
            create=False,
        )
    except WorkspaceError:
        return EXIT_IDENTITY_MISMATCH
    identity = new_identity(
        mode=payload["mode"],
        client=payload["client"],
        instance_id=str(payload["instance_id"]),
        nonce=str(payload["start_nonce"]),
        pid=os.getpid(),
    )
    try:
        lock = InstanceLock.acquire(context.lock_path, identity)
    except InstanceBusy:
        return EXIT_BUSY
    try:
        write_json(
            context.session_path,
            {
                "instance_id": identity.instance_id,
                "workspace": context.workspace,
                "mode": context.mode,
                "client": context.client,
                "start_nonce": identity.start_nonce,
                "pid": identity.pid,
                "token": credential,
                "created_at": time.time(),
            },
        )
        stop_event = threading.Event()
        threading.Thread(target=_watch_input, args=(stop_event,), daemon=True).start()
        record = identity.public()
        record["port"] = 0
        record["started_at"] = time.time()
        from . import service

        return service.serve(context, record, credential, stop_requested=stop_event)
    finally:
        _clear_owned_files(context, identity)
        lock.release()


class LocalInstance:
    """A running service process owned by this start, with a cooperative stop."""

    def __init__(
        self,
        context: WorkspaceContext,
        identity: InstanceIdentity,
        credential: str,
        process: subprocess.Popen,
        port: int,
    ) -> None:
        self.context = context
        self.identity = identity
        self.port = int(port)
        self._credential = str(credential)
        self._process = process
        self._output: tuple[str, str] = ("", "")
        self._stopped = False

    def __repr__(self) -> str:
        return "<LocalInstance %s port=%d>" % (self.identity.instance_id, self.port)

    @property
    def process(self) -> subprocess.Popen:
        return self._process

    @property
    def exit_code(self):
        return self._process.poll()

    def alive(self) -> bool:
        return self._process.poll() is None

    def expected_identity(self) -> dict:
        expected = self.identity.public()
        expected["port"] = self.port
        return expected

    def client(self) -> InstanceClient:
        return InstanceClient(HOST, self.port, self.expected_identity(), self._credential)

    def output(self) -> tuple[str, str]:
        return self._output

    def _close_input(self) -> None:
        try:
            if self._process.stdin is not None:
                self._process.stdin.close()
        except OSError:
            pass

    def _write_stop_flag(self) -> None:
        write_json(
            self.context.stop_path,
            {
                "reason": "stop",
                "instance_id": self.identity.instance_id,
                "start_nonce": self.identity.start_nonce,
            },
        )

    def stop(self, timeout: float = 20.0) -> int:
        if self._stopped:
            return self._process.returncode
        if self.alive():
            try:
                self.client().stop()
            except (ServiceError, OSError):
                pass
            self._close_input()
        try:
            self._process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._write_stop_flag()
            try:
                self._process.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                raise InstanceError("service did not exit after shutdown; it was not killed") from None
        out, err = self._process.communicate()
        self._output = (out or "", err or "")
        self._stopped = True
        if self.context.session_path.exists() or self.context.service_path.exists():
            raise InstanceError("service exited without removing its own records")
        return self._process.returncode


def _abort(process, context: WorkspaceContext, identity: InstanceIdentity):
    """Stop a failed start cooperatively; never kill anything, never keep a lock."""
    exit_code = None
    if process is not None:
        try:
            if process.stdin is not None:
                process.stdin.close()
        except OSError:
            pass
        if process.poll() is None:
            try:
                exit_code = process.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                try:
                    write_json(
                        context.stop_path,
                        {
                            "reason": "startup_failed",
                            "instance_id": identity.instance_id,
                            "start_nonce": identity.start_nonce,
                        },
                    )
                except (WorkspaceError, OSError):
                    pass
                try:
                    exit_code = process.wait(timeout=10.0)
                except subprocess.TimeoutExpired:
                    exit_code = None
        else:
            exit_code = process.returncode
        if process.poll() is not None:
            process.communicate()
    return exit_code


def _await_ready(
    context: WorkspaceContext,
    process: subprocess.Popen,
    identity: InstanceIdentity,
    timeout: float,
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            out, err = process.communicate()
            if code == EXIT_BUSY:
                holder = read_json(context.lock_path)
                busy = InstanceBusy(holder if isinstance(holder, dict) else {})
                busy.exit_code = code
                busy.pid = process.pid
                raise busy
            tail = (err or out or "").strip().splitlines()
            raise StartupFailed(code, (tail[-1] if tail else "")[-300:])
        record = read_json(context.service_path)
        if isinstance(record, dict) and str(record.get("start_nonce")) == identity.start_nonce:
            if record.get("instance_id") != identity.instance_id:
                raise StartupFailed(None, "service file names another instance")
            if int(record.get("pid", -1)) != process.pid:
                raise StartupFailed(None, "service file names another process")
            if int(record.get("port", 0)) <= 0:
                raise StartupFailed(None, "service file carries no port")
            return record
        time.sleep(0.02)
    raise StartupFailed(None, "timed out waiting for the service identity file")


def start_instance(
    *,
    root,
    mode: str = SELF_HOSTED,
    clients=(),
    client: str = "default",
    instance_id: str,
    executable: str | None = None,
    timeout: float = 25.0,
) -> LocalInstance:
    """Start one workspace service in its own Python process and verify it."""
    context = WorkspaceContext.open(root, mode=mode, clients=clients, client=client)
    identity = new_identity(mode=mode, client=client, instance_id=instance_id)
    for record in (context.lock_path, context.session_path, context.service_path, context.stop_path):
        require_private_entry(record)
    credential = secrets.token_urlsafe(24)
    payload = {
        "root": str(context.root),
        "mode": context.mode,
        "clients": list(context.clients),
        "client": context.client,
        "workspace": context.workspace,
        "instance_id": identity.instance_id,
        "start_nonce": identity.start_nonce,
        "port": 0,
    }
    process = subprocess.Popen(
        child_command(executable, payload),
        cwd=str(context.process_dir),
        env=child_environment(context),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    try:
        try:
            process.stdin.write(credential + "\n")
            process.stdin.flush()
        except OSError:
            pass
        record = _await_ready(context, process, identity, timeout)
        bound = replace(identity, pid=process.pid)
        instance = LocalInstance(context, bound, credential, process, int(record["port"]))
        instance.client().identity()
        instance.client().handshake()
        return instance
    except BaseException as error:
        aborted = _abort(process, context, identity)
        if isinstance(error, StartupFailed):
            error.aborted_exit_code = aborted
        raise


def stop_instance(instance: LocalInstance, timeout: float = 20.0) -> int:
    """Reusable close entry: stop only the process and files this start owns."""
    return instance.stop(timeout=timeout)
