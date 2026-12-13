"""Explicit instance roots and the authorized client list.

A workspace is addressed by a caller-supplied absolute root plus the mode and
the client id. Nothing here reads the process environment, a default data
directory or a credential store: an implicit root is refused, and the layout
below the root is the only place a workspace writes.

The rejection rules exist because the same physical folder can be reached by a
second name (a link or a junction), by a second spelling (a Windows reserved
device name or a case variant) or by a second file (a hard link to a database,
a record or a credential). Each of those is a path to cross-client bleed.
"""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

SELF_HOSTED = "self-hosted"
AGENCY = "agency"
MODES = (SELF_HOSTED, AGENCY)
DEFAULT_CLIENT = "default"

# Layout fixed by EXECUTION_PLAN.md lines 17 and 18: one workspace per install
# under ``workspaces/default``, one directory per client under
# ``workspaces/clients/<client_id>``, each with its own ``deepsale.db`` and
# ``secrets.env``.
WORKSPACES_DIR = "workspaces"
CLIENTS_DIR = "clients"
DEFAULT_WORKSPACE_NAME = "default"
DB_FILENAME = "deepsale.db"
SECRETS_FILENAME = "secrets.env"
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
STOP_FLAG_NAME = "stop.flag"
BINDINGS_NAME = "bindings.json"
PROCESS_DIR_PARTS = ("tmp", "process")
WORKSPACE_DIRS = (
    "config",
    "packs",
    "schedules",
    "cache",
    "callbacks",
    "sinks",
    "run",
    "logs",
    "tmp",
)

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_CLIENT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_SECRET_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {"com%d" % index for index in range(1, 10)}
    | {"lpt%d" % index for index in range(1, 10)}
)


class WorkspaceError(RuntimeError):
    """A workspace request that must not proceed."""

    code = "workspace_rejected"

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__("%s: %s" % (reason, detail) if detail else reason)


class InvalidWorkspace(WorkspaceError):
    code = "invalid_workspace"


class UnknownClient(WorkspaceError):
    code = "unknown_client"


class UnsafePath(WorkspaceError):
    code = "unsafe_path"


class SharedStorage(WorkspaceError):
    code = "shared_storage"


class MissingBinding(WorkspaceError):
    code = "missing_binding"


def _link_kind(path: Path) -> str | None:
    """Return the link/reparse kind of this path itself, if it is one."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return "unreadable"
    if stat.S_ISLNK(info.st_mode):
        return "symlink"
    if getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT:
        return "reparse"
    return None


def _require_real_entry(path: Path, *, allow_missing: bool) -> Path:
    """Refuse a path whose own entry or any ancestor is a link or reparse point.

    The leaf is inspected with ``lstat`` before its existence is tested, so a
    dangling link is refused rather than treated as an absent path.
    """
    probe = Path(path)
    for parent in reversed(probe.parents):
        kind = _link_kind(parent)
        if kind is not None:
            raise UnsafePath("link_in_path", "%s: %s" % (kind, parent.name))
    kind = _link_kind(probe)
    if kind is not None:
        raise UnsafePath("link_in_path", "%s: %s" % (kind, probe.name))
    if not probe.exists():
        if allow_missing:
            return probe
        raise UnsafePath("missing_entry", probe.name)
    return probe


def require_private_entry(path) -> Path:
    """A workspace-owned record: a plain file, never a link or a shared inode."""
    probe = _require_real_entry(Path(path), allow_missing=True)
    if not probe.exists():
        return probe
    info = os.lstat(probe)
    if not stat.S_ISREG(info.st_mode):
        raise UnsafePath("not_a_regular_file", probe.name)
    if info.st_nlink != 1:
        raise SharedStorage("hard_linked_entry", probe.name)
    return probe


def _require_real_directory(path: Path, *, allow_missing: bool) -> None:
    probe = _require_real_entry(Path(path), allow_missing=allow_missing)
    if not probe.exists():
        return
    if not probe.is_dir():
        raise UnsafePath("not_a_directory", probe.name)


def _explicit_root(root) -> Path:
    if not isinstance(root, (str, os.PathLike)):
        raise InvalidWorkspace("root_not_a_path")
    text = os.fspath(root)
    if not isinstance(text, str) or not text:
        raise InvalidWorkspace("root_not_a_path")
    if not os.path.isabs(text):
        raise InvalidWorkspace("root_must_be_absolute", text)
    if os.name == "nt":
        drive, _ = os.path.splitdrive(text)
        if not drive:
            raise InvalidWorkspace("root_must_name_a_drive")
        if drive.startswith(("\\\\", "//")):
            raise InvalidWorkspace("shared_root")
    parts = Path(text).parts
    for part in parts:
        if part in (".", ".."):
            raise InvalidWorkspace("root_has_traversal", part)
    _require_real_directory(Path(text), allow_missing=True)
    resolved = Path(os.path.realpath(text))
    if os.path.normcase(str(resolved)) != os.path.normcase(os.path.abspath(text)):
        raise UnsafePath("root_resolves_elsewhere", resolved.name)
    return resolved


def validate_client_name(name: str) -> str:
    """Canonical client id: lower-case, portable, not a Windows alias."""
    if not isinstance(name, str) or not name:
        raise InvalidWorkspace("invalid_client_name", "empty")
    if name != name.strip() or name != name.rstrip(". "):
        raise InvalidWorkspace("invalid_client_name", "surrounding space or dot")
    if name != name.casefold():
        raise InvalidWorkspace("invalid_client_name", "client ids are lower-case")
    if not _CLIENT_NAME.match(name):
        raise InvalidWorkspace("invalid_client_name", "allowed: a-z 0-9 _ -")
    if name in _RESERVED_NAMES:
        raise InvalidWorkspace("reserved_client_name", name)
    return name


def validate_secret_key(name: str) -> str:
    if not isinstance(name, str) or not name:
        raise InvalidWorkspace("invalid_secret_key", "empty")
    if not _SECRET_KEY.match(name):
        raise InvalidWorkspace("invalid_secret_key", "allowed: A-Z a-z 0-9 _")
    return name


def _registry(mode: str, clients) -> tuple[str, ...]:
    if isinstance(clients, str):
        raise InvalidWorkspace("clients_must_be_a_sequence")
    entries = tuple(validate_client_name(client) for client in clients)
    if len(set(entries)) != len(entries):
        raise InvalidWorkspace("duplicate_client")
    folded = [entry.casefold() for entry in entries]
    if len(set(folded)) != len(folded):
        raise InvalidWorkspace("client_case_collision")
    if mode == SELF_HOSTED:
        if entries and entries != (DEFAULT_CLIENT,):
            raise InvalidWorkspace("self_hosted_has_one_workspace")
        return (DEFAULT_CLIENT,)
    return tuple(sorted(entries))


def _require_database(path: Path) -> None:
    kind = _link_kind(path)
    if kind is not None:
        raise UnsafePath("database_is_a_link", kind)
    for suffix in SIDECAR_SUFFIXES:
        sidecar = path.parent / (path.name + suffix)
        kind = _link_kind(sidecar)
        if kind is not None:
            raise UnsafePath("sidecar_is_a_link", kind)
        if not sidecar.exists():
            continue
        try:
            info = os.lstat(sidecar)
        except FileNotFoundError:
            # A concurrent SQLite writer may have checkpointed the sidecar away
            # between the existence check and lstat; that is not a refusal.
            continue
        if not stat.S_ISREG(info.st_mode):
            raise UnsafePath("sidecar_not_regular", sidecar.name)
        if info.st_nlink != 1:
            raise SharedStorage("sidecar_is_shared", sidecar.name)
    if not path.exists():
        return
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode):
        raise UnsafePath("database_not_a_regular_file")
    if info.st_nlink != 1:
        raise SharedStorage("database_is_shared", "link count %d" % info.st_nlink)


@dataclass(frozen=True)
class WorkspaceContext:
    """One client's slice of one explicit instance root."""

    root: Path
    mode: str
    client: str
    clients: tuple[str, ...]
    base_dir: Path
    db_path: Path
    secrets_path: Path
    lock_path: Path
    session_path: Path
    service_path: Path
    stop_path: Path

    @classmethod
    def open(
        cls,
        root,
        *,
        mode: str = SELF_HOSTED,
        clients=(),
        client: str = DEFAULT_CLIENT,
        create: bool = True,
    ) -> "WorkspaceContext":
        if mode not in MODES:
            raise InvalidWorkspace("unknown_mode", str(mode))
        resolved = _explicit_root(root)
        registry = _registry(mode, clients)
        if mode == SELF_HOSTED:
            if client != DEFAULT_CLIENT:
                raise UnknownClient("self_hosted_only_default", str(client))
            base = resolved / WORKSPACES_DIR / DEFAULT_WORKSPACE_NAME
        else:
            validate_client_name(client)
            if client not in registry:
                raise UnknownClient("client_not_registered")
            base = resolved / WORKSPACES_DIR / CLIENTS_DIR / client
        intended = [base]
        intended.extend(base / name for name in WORKSPACE_DIRS)
        intended.append(base.joinpath(*PROCESS_DIR_PARTS))
        # Nothing is created before every existing component and every intended
        # path has been inspected: a junction in the chain (including a dangling
        # one) is refused while the outside tree is still untouched.
        for path in intended:
            _require_real_directory(path, allow_missing=True)
        if create:
            try:
                base.mkdir(parents=True, exist_ok=True)
                for name in WORKSPACE_DIRS:
                    (base / name).mkdir(exist_ok=True)
                base.joinpath(*PROCESS_DIR_PARTS).mkdir(exist_ok=True)
            except OSError as error:
                raise InvalidWorkspace("workspace_not_creatable", type(error).__name__) from None
        elif not base.is_dir():
            raise InvalidWorkspace("workspace_missing", base.name)

        for path in intended:
            _require_real_directory(path, allow_missing=False)

        db_path = base / DB_FILENAME
        _require_database(db_path)
        run_dir = base / "run"
        return cls(
            root=resolved,
            mode=mode,
            client=client,
            clients=registry,
            base_dir=base,
            db_path=db_path,
            secrets_path=base / SECRETS_FILENAME,
            lock_path=run_dir / "instance.lock",
            session_path=run_dir / "session.json",
            service_path=run_dir / "service.json",
            stop_path=run_dir / STOP_FLAG_NAME,
        )

    @property
    def workspace(self) -> str:
        return "%s/%s" % (self.mode, self.client)

    @property
    def dirs(self) -> tuple[Path, ...]:
        return tuple(self.base_dir / name for name in WORKSPACE_DIRS)

    @property
    def process_dir(self) -> Path:
        return self.base_dir.joinpath(*PROCESS_DIR_PARTS)

    def require_owned(self, path) -> Path:
        """Own or refuse, lexically first and only then on the filesystem.

        The lexical pass touches no file metadata: a path that is not plainly
        inside this client's tree, or that names a Windows device, a UNC share,
        a traversal segment or an alternate data stream, is refused before a
        single ``stat``/``lstat``/``realpath`` of a foreign object happens.
        """
        candidate = Path(os.fspath(path))
        if not candidate.is_absolute():
            raise UnsafePath("not_absolute", candidate.name)
        parts = candidate.parts
        if any(part in (".", "..") for part in parts):
            raise UnsafePath("path_has_traversal")
        if os.name == "nt":
            text = str(candidate)
            drive, tail = os.path.splitdrive(text)
            if not drive or drive.startswith(("\\\\", "//")):
                raise UnsafePath("unc_or_device_path")
            if ":" in tail or "\x00" in text:
                raise UnsafePath("alternate_stream_or_device")
            for part in parts[1:]:
                name = part.split(".", 1)[0].rstrip(" ").lower()
                if name in _RESERVED_NAMES:
                    raise UnsafePath("device_name_in_path", part)
        lexical = Path(os.path.normpath(str(candidate)))
        if not lexical.is_relative_to(self.base_dir):
            raise UnsafePath("outside_client_base", lexical.name)
        probe = require_private_entry(lexical)
        resolved = Path(os.path.realpath(probe))
        if not resolved.is_relative_to(self.base_dir):
            raise UnsafePath("outside_client_base", resolved.name)
        return resolved

    def read_credential(self, key: str) -> str | None:
        """Read one key from this workspace's ``secrets.env``; no other source.

        The file is the single credential read path. A missing file or a missing
        key yields ``None``; the process environment, a system credential store
        and any other file are never consulted. Links, junctions and hard links
        are refused before the file is opened.
        """
        name = validate_secret_key(key)
        owned = self.require_owned(self.secrets_path)
        if not owned.exists():
            return None
        text = owned.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key_part, _, value = stripped.partition("=")
            if key_part.strip() == name:
                return value.strip()
        return None

    def binding_for(self, task_id: str) -> dict:
        """Read this workspace's explicit task-to-table binding; no fallback."""
        if not isinstance(task_id, str) or not task_id.strip():
            raise MissingBinding("invalid_task_id")
        owned = self.require_owned(self.base_dir / "config" / BINDINGS_NAME)
        if not owned.exists():
            raise MissingBinding("binding_file_missing", BINDINGS_NAME)
        try:
            payload = json.loads(owned.read_text(encoding="utf-8"))
        except ValueError:
            raise MissingBinding("binding_file_unreadable", BINDINGS_NAME) from None
        tasks = payload.get("tasks") if isinstance(payload, dict) else None
        entry = tasks.get(task_id) if isinstance(tasks, dict) else None
        if not isinstance(entry, dict):
            raise MissingBinding("task_not_bound", task_id)
        table = entry.get("table")
        if not isinstance(table, str) or not table.strip():
            raise MissingBinding("binding_incomplete", task_id)
        return dict(entry)

    def public(self) -> dict:
        """What may be reported to a peer: no root, no credential."""
        return {"mode": self.mode, "client": self.client, "workspace": self.workspace}
