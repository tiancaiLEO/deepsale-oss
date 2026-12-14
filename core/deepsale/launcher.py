"""Start one workspace service and hand a caller its verified connection.

Two entry points share this file:

* :func:`serve_main` is the standalone process behind ``deepsale serve`` and
  ``python -m deepsale.service``. It takes this workspace's lock, writes the
  public identity into ``run/service.json``, writes the one-start credential into
  ``run/instance.token`` (owner-only, never logged), and serves until
  ``/shutdown``, the stop flag, SIGTERM or SIGINT.
* :func:`start_service` runs the same service on a background thread for a test
  or an embedder, with the same lock, the same files and the same credential.

The credential file exists because the sidebar, the read-only command and the
CLI must all reach this exact start without a pipe to the launcher; it lives
inside the workspace and only this workspace can read it.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import sys
import threading
import time
from pathlib import Path

from . import sample, service
from .errors import StoreError
from .runtime import (
    EXIT_BUSY,
    EXIT_FORBIDDEN,
    EXIT_IDENTITY_MISMATCH,
    EXIT_OK,
    InstanceBusy,
    InstanceLock,
    new_identity,
)
from .service import TOKEN_FILENAME, ServiceError, read_json, serve
from .store import Store
from .workspace import (
    AGENCY,
    CLIENTS_DIR,
    DEFAULT_CLIENT,
    MODES,
    SELF_HOSTED,
    WORKSPACES_DIR,
    UnknownClient,
    WorkspaceContext,
    WorkspaceError,
    require_private_entry,
    validate_client_name,
)


def token_path(context: WorkspaceContext) -> Path:
    """The credential file for this start, inside the workspace's ``run/``."""
    return context.service_path.with_name(TOKEN_FILENAME)


def _write_credential(path: Path, credential: str) -> Path:
    """Create the owner-only credential file; never overwrite a live one."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    require_private_entry(path)
    handle = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(handle, credential.encode("utf-8"))
    finally:
        os.close(handle)
    return path


def _remove_credential(path: Path) -> None:
    try:
        require_private_entry(path)
    except WorkspaceError:
        return
    try:
        Path(path).unlink()
    except (FileNotFoundError, OSError):
        pass


def _discard_stale_credential(context: WorkspaceContext) -> None:
    """Drop a credential left by a crashed start.

    The workspace lock is already held, so no other process owns this workspace;
    a token that is still on disk was written by a start that is gone. Without
    this the next start could never publish its own credential.
    """
    _remove_credential(token_path(context))


def registered_clients(root) -> tuple[str, ...]:
    """Only the client directories that already exist under this instance root."""
    clients_dir = Path(root) / WORKSPACES_DIR / CLIENTS_DIR
    if not clients_dir.is_dir():
        return ()
    names = set()
    for entry in clients_dir.iterdir():
        if entry.is_symlink() or not entry.is_dir():
            continue
        try:
            names.add(validate_client_name(entry.name))
        except WorkspaceError:
            continue
    return tuple(sorted(names))


def open_launch_context(root, *, mode: str, client: str | None, init: bool) -> WorkspaceContext:
    """Open the workspace this start owns; create nothing for an unknown client."""
    if mode not in MODES:
        raise WorkspaceError("unknown_mode")
    if mode == AGENCY:
        if not client:
            raise UnknownClient("client_required", "--client is required in agency mode")
        validate_client_name(client)
        existing = registered_clients(root)
        if client not in existing and not init:
            raise UnknownClient("client_not_registered", client)
        registry = tuple(sorted(set(existing) | {client})) if init else existing
        return WorkspaceContext.open(
            root,
            mode=AGENCY,
            clients=registry,
            client=client,
            create=init or client in existing,
        )
    if client not in (None, "", DEFAULT_CLIENT):
        raise UnknownClient("self_hosted_only_default", str(client))
    return WorkspaceContext.open(root, mode=SELF_HOSTED, client=DEFAULT_CLIENT)


def load_settings(replies_file=None, sample_file=None) -> service._Settings:
    """Read the optional offline reply and sample-input files."""
    settings = service._Settings()
    if replies_file:
        settings.replies = sample.load_replies(replies_file)
    if sample_file:
        payload = json.loads(Path(sample_file).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("sample_file_must_be_an_object")
        settings.sample_input = payload
        replies = payload.get("replies")
        if settings.replies is None and isinstance(replies, dict):
            settings.replies = dict(replies)
    return settings


class ServiceHandle:
    """One running service this start owns, with cooperative stop and cleanup."""

    def __init__(
        self,
        context: WorkspaceContext,
        identity,
        credential: str,
        port: int,
        thread: threading.Thread,
        stop_event: threading.Event,
        lock: InstanceLock,
    ) -> None:
        self.context = context
        self.identity = identity
        self.port = int(port)
        self.thread = thread
        self._credential = str(credential)
        self._stop_event = stop_event
        self._lock = lock
        self._stopped = False

    def __repr__(self) -> str:
        return "<ServiceHandle %s port=%d>" % (self.context.workspace, self.port)

    def expected_identity(self) -> dict:
        expected = self.identity.public()
        expected["port"] = self.port
        return expected

    def client(self) -> service.InstanceClient:
        return service.InstanceClient(
            service.HOST, self.port, self.expected_identity(), self._credential
        )

    def credential(self) -> str:
        return self._credential

    def alive(self) -> bool:
        return self.thread.is_alive() and not self._stopped

    def stop(self, timeout: float = 20.0) -> int:
        if self._stopped:
            return EXIT_OK
        self._stop_event.set()
        self.thread.join(timeout)
        if self.thread.is_alive():
            raise ServiceError("service_did_not_stop")
        self._stopped = True
        _remove_credential(token_path(self.context))
        from .runtime import _clear_owned_files

        try:
            _clear_owned_files(self.context, self.identity)
        finally:
            try:
                self._lock.release()
            except (ServiceError, WorkspaceError, StoreError, OSError):
                self._lock.close()
        return EXIT_OK


def _wait_for_service_file(context: WorkspaceContext, nonce: str, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = read_json(context.service_path)
        if isinstance(record, dict) and str(record.get("start_nonce")) == nonce:
            if int(record.get("port") or 0) > 0:
                return record
        time.sleep(0.01)
    raise ServiceError("service_did_not_start")


def start_service(
    root,
    *,
    mode: str = SELF_HOSTED,
    clients=(),
    client: str = DEFAULT_CLIENT,
    init: bool = True,
    settings: service._Settings | None = None,
    instance_id: str | None = None,
    timeout: float = 25.0,
) -> ServiceHandle:
    """Start the real service on a background thread for this workspace."""
    context = WorkspaceContext.open(
        root, mode=mode, clients=tuple(clients), client=client, create=init
    )
    identity = new_identity(
        mode=mode,
        client=client,
        instance_id=instance_id or ("deepsale-%s" % secrets.token_hex(6)),
        pid=os.getpid(),
    )
    for record in (context.lock_path, context.session_path, context.service_path, context.stop_path):
        require_private_entry(record)
    lock = InstanceLock.acquire(context.lock_path, identity)
    _discard_stale_credential(context)
    credential = secrets.token_urlsafe(32)
    token_file = token_path(context)
    record = identity.public()
    record["port"] = 0
    record["started_at"] = time.time()
    stop_event = threading.Event()
    failure: dict = {}

    def run() -> None:
        try:
            serve(context, record, credential, stop_requested=stop_event, settings=settings)
        except BaseException as error:  # surfaced to the starter, never swallowed
            failure["error"] = error

    _write_credential(token_file, credential)
    thread = threading.Thread(target=run, name="deepsale-service", daemon=True)
    thread.start()
    try:
        ready = _wait_for_service_file(context, identity.start_nonce, timeout)
        handle = ServiceHandle(
            context, identity, credential, int(ready["port"]), thread, stop_event, lock
        )
        # The same proof every other caller performs: this start answers.
        handle.client().handshake()
        return handle
    except BaseException:
        stop_event.set()
        thread.join(5.0)
        _remove_credential(token_file)
        from .runtime import _clear_owned_files

        try:
            _clear_owned_files(context, identity)
        finally:
            try:
                lock.release()
            except (ServiceError, WorkspaceError, StoreError, OSError):
                lock.close()
        if "error" in failure:
            raise ServiceError("service_start_failed: %s" % type(failure["error"]).__name__)
        raise


def _install_signals(stop_event: threading.Event) -> None:
    def handler(signum, frame) -> None:
        del signum, frame
        stop_event.set()

    for name in ("SIGINT", "SIGTERM"):
        chosen = getattr(signal, name, None)
        if chosen is None:
            continue
        try:
            signal.signal(chosen, handler)
        except (OSError, ValueError):
            continue


def _announce(context: WorkspaceContext, nonce: str) -> None:
    """Print the public address once, without ever printing the credential."""

    def run() -> None:
        try:
            record = _wait_for_service_file(context, nonce, 25.0)
        except ServiceError:
            return
        sys.stderr.write(
            "deepsale-service: workspace=%s instance=%s port=%d\n"
            % (context.workspace, record.get("instance_id"), int(record["port"]))
        )
        sys.stderr.flush()

    threading.Thread(target=run, name="deepsale-announce", daemon=True).start()


def serve_main(argv=None) -> int:
    """The standalone launcher: lock, publish, serve until asked to stop."""
    parser = argparse.ArgumentParser(
        prog="deepsale-service",
        description="Serve one DeepSale workspace on a dynamic loopback port",
    )
    parser.add_argument("--root", required=True, help="explicit instance root")
    parser.add_argument("--mode", choices=MODES, default=SELF_HOSTED)
    parser.add_argument("--client", default=None)
    parser.add_argument(
        "--init",
        action="store_true",
        help="create this client's workspace and database (agency only)",
    )
    parser.add_argument("--replies-file", default=None, help="offline judge material")
    parser.add_argument("--sample-file", default=None, help="synthetic sample input")
    parser.add_argument("--instance-id", default=None)
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.replies_file, args.sample_file)
        context = open_launch_context(
            args.root, mode=args.mode, client=args.client, init=args.init
        )
        if args.init:
            # Materialise the database once so a fresh client is complete before
            # the first request; without --init nothing is created at all.
            opened = Store.open(context)
            opened.close()
        identity = new_identity(
            mode=context.mode,
            client=context.client,
            instance_id=args.instance_id or ("deepsale-%s" % secrets.token_hex(6)),
            pid=os.getpid(),
        )
        lock = InstanceLock.acquire(context.lock_path, identity)
    except InstanceBusy as busy:
        print(
            json.dumps(
                {"ok": False, "error": "instance_busy", "detail": busy.holder.get("instance_id")}
            ),
            file=sys.stderr,
        )
        return EXIT_BUSY
    except (WorkspaceError, ServiceError, StoreError, ValueError) as error:
        print(
            json.dumps(
                {"ok": False, "error": getattr(error, "code", type(error).__name__), "detail": str(error)}
            ),
            file=sys.stderr,
        )
        return EXIT_IDENTITY_MISMATCH if isinstance(error, WorkspaceError) else EXIT_FORBIDDEN

    _discard_stale_credential(context)
    credential = secrets.token_urlsafe(32)
    token_file = token_path(context)
    record = identity.public()
    record["port"] = 0
    record["started_at"] = time.time()
    stop_event = threading.Event()
    _install_signals(stop_event)
    _announce(context, identity.start_nonce)
    try:
        _write_credential(token_file, credential)
        return serve(context, record, credential, stop_requested=stop_event, settings=settings)
    finally:
        _remove_credential(token_file)
        from .runtime import _clear_owned_files

        try:
            _clear_owned_files(context, identity)
        finally:
            try:
                lock.release()
            except (ServiceError, WorkspaceError, StoreError, OSError):
                lock.close()


__all__ = [
    "ServiceHandle",
    "open_launch_context",
    "registered_clients",
    "serve_main",
    "start_service",
    "token_path",
]
