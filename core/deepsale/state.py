"""Small atomic JSON state store, owned by one workspace and safe across writers.

Every mutation is a read-modify-write under an exclusive lock file followed by an
atomic ``os.replace``, so two writers (threads or processes) can never clobber
each other's counters. All state lives under ``context.base_dir``; nothing here
touches a shared or global directory.

Two details matter on Windows. A read is also a lock-protected operation: the
replacement of the file fails with ``PermissionError`` while another handle has
it open, so an unlocked ``read_text`` racing an ``os.replace`` used to surface as
``WinError 5``. And the in-process lock is keyed on the *normalised* path, not on
the instance: two :class:`StateStore` objects built for the same file (a restart,
a second gate, a different spelling) share one re-entrant lock, so no thread can
sneak between another instance's read and write.
"""

from __future__ import annotations

import json
import hashlib
import os
import secrets
import stat
import threading
import time
from pathlib import Path

# How long to keep retrying a replacement the platform refused, and how long a
# lock file may stay claimed before the wait gives up.
_REPLACE_RETRIES = 60
_REPLACE_BACKOFF_S = 0.005
_REPLACE_BACKOFF_MAX_S = 0.1
_ACQUIRE_ATTEMPTS = 400
_ACQUIRE_INTERVAL_S = 0.01
_SCRATCH_ATTEMPTS = 10
_MAX_PATH_LEN = 259

_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}


class StateError(RuntimeError):
    code = "state_error"


def _lock_key(path: Path) -> str:
    """One stable key per physical file, whatever spelling reached us."""
    try:
        absolute = os.path.abspath(os.fspath(path))
    except (OSError, TypeError):  # pragma: no cover - defensive for odd inputs
        absolute = str(path)
    return os.path.normcase(absolute)


def _shared_lock(path: Path) -> threading.RLock:
    key = _lock_key(path)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


def _scratch_name(path=None) -> str:
    """A short same-directory scratch name independent of the target name.

    The fixed 20-character name fits a normal path, but near the Windows
    259-character limit it would push the scratch file over the boundary while
    the target itself is still legal. Shorten the random part to the remaining
    budget (keeping enough entropy for an exclusive create) instead of failing
    only after a write has already been paid for.
    """
    if path is None:
        return "%s.tmp" % secrets.token_hex(8)
    parent = Path(path).parent
    budget = _MAX_PATH_LEN - len(str(parent)) - 1
    if budget >= 20:
        return "%s.tmp" % secrets.token_hex(8)
    if budget < 6:
        raise StateError("scratch_path_too_long: %s" % Path(path).name)
    hex_len = budget - 4
    raw = secrets.token_hex((hex_len + 1) // 2)[:hex_len]
    return "%s.tmp" % raw


def _lock_path_for(path: Path) -> Path:
    """A deterministic lock sibling that stays within the path-length limit."""
    path = Path(path)
    legacy = path.with_name(path.name + ".lock")
    budget = _MAX_PATH_LEN - len(str(path.parent)) - 1
    if len(legacy.name) <= budget:
        return legacy
    digest = hashlib.sha256(_lock_key(path).encode("utf-8")).hexdigest()
    if budget >= 1 + 8 + 2:
        return path.with_name("~%s.l" % digest[: min(16, budget - 3)])
    if budget >= 6:
        return path.with_name("~" + digest[: budget - 1])
    raise StateError("lock_path_too_long: %s" % path.name)


def workspace_guard(context):
    """Guard both a workspace state target and its deterministic lock sibling."""

    def guard(path) -> None:
        context.require_owned(path)
        context.require_owned(_lock_path_for(Path(path)))

    return guard


def owned_state_store(context, path) -> "StateStore":
    """A StateStore bound to one workspace's physical ownership rules."""
    return StateStore(path, guard=workspace_guard(context))


class StateStore:
    def __init__(self, path: Path, *, guard=None) -> None:
        self.path = Path(path)
        self._lock = _shared_lock(self.path)
        self._lock_path = _lock_path_for(self.path)
        self._guard = guard

    def _check_guard(self) -> None:
        if callable(self._guard):
            self._guard(self.path)

    def _acquire(self) -> None:
        # The lock file is a sibling of the state file, so its directory has to
        # exist before the very first reservation of a fresh workspace.
        self._check_guard()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._check_guard()
        for _ in range(_ACQUIRE_ATTEMPTS):
            try:
                handle = os.open(str(self._lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(handle)
                return
            except FileExistsError:
                time.sleep(_ACQUIRE_INTERVAL_S)
        raise StateError("lock_timeout: %s" % self.path.name)

    def _release(self) -> None:
        try:
            self._lock_path.unlink()
        except OSError:
            pass

    def _read_unlocked(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError, OSError):
            return {}
        return data if isinstance(data, dict) else {}

    def read(self) -> dict:
        """Read the state under the shared lock, never mid-replacement."""
        with self._lock:
            self._check_guard()
            return self._read_unlocked()

    def inspect(self) -> dict:
        """Read state together with its health, without ever modifying it.

        A missing file is healthy and empty. An unreadable, malformed or
        non-object file is reported as invalid so safety gates can fail closed
        instead of silently treating it as an empty state.
        """
        with self._lock:
            self._check_guard()
            if not self.path.exists():
                return {"exists": False, "valid": True, "data": {}}
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                return {"exists": True, "valid": False, "data": {}}
            if not isinstance(data, dict):
                return {"exists": True, "valid": False, "data": {}}
            return {"exists": True, "valid": True, "data": data}

    def _write(self, payload: dict) -> None:
        self._check_guard()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._check_guard()
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        scratch = None
        handle = None
        for _ in range(_SCRATCH_ATTEMPTS):
            candidate = self.path.with_name(_scratch_name(self.path))
            try:
                self._check_guard()
                handle = os.open(
                    str(candidate),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                )
            except FileExistsError:
                continue
            scratch = candidate
            break
        if handle is None or scratch is None:
            raise StateError("scratch_name_exhausted: %s" % self.path.name)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                handle = None
                stream.write(text)
            delay = _REPLACE_BACKOFF_S
            for attempt in range(_REPLACE_RETRIES):
                try:
                    self._check_guard()
                    os.replace(scratch, self.path)
                    return
                except PermissionError as error:
                    # A short-lived handle elsewhere (an antivirus scan, a second
                    # process finishing its own replace) refuses the swap. Back off
                    # and retry instead of failing the whole reservation.
                    if attempt == _REPLACE_RETRIES - 1:
                        raise StateError("write_failed: %s" % self.path.name) from error
                    time.sleep(delay)
                    delay = min(delay * 2, _REPLACE_BACKOFF_MAX_S)
        except BaseException:
            if handle is not None:
                try:
                    os.close(handle)
                except OSError:
                    pass
            if scratch is not None:
                try:
                    scratch.unlink()
                except OSError:
                    pass
            raise

    def preflight(self) -> None:
        """Verify the target, lock and same-directory scratch/replace can work.

        Callers that spend money before writing state (the paid cache) use this
        before the first outbound request. It creates only short-lived owned
        probe entries, never touches an existing target file, and always cleans
        up the lock, scratch and probe before returning or raising.
        """
        with self._lock:
            self._check_guard()
            if len(str(self.path)) > _MAX_PATH_LEN:
                raise StateError("path_too_long: %s" % self.path.name)
            if len(str(self._lock_path)) > _MAX_PATH_LEN:
                raise StateError("lock_path_too_long: %s" % self.path.name)
            parent = self.path.parent
            try:
                parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                raise StateError("parent_not_writable: %s" % self.path.name) from None
            self._check_guard()
            self._acquire()
            scratch = None
            probe = None
            try:
                self._check_guard()
                scratch_candidate = self.path.with_name(_scratch_name(self.path))
                if len(str(scratch_candidate)) > _MAX_PATH_LEN:
                    raise StateError("path_too_long: %s" % self.path.name)
                handle = os.open(
                    str(scratch_candidate),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                )
                # Only an exclusively created scratch is ours to clean up.
                scratch = scratch_candidate
                try:
                    os.write(handle, b"{}")
                finally:
                    os.close(handle)
                if self.path.exists():
                    try:
                        info = os.lstat(self.path)
                        if not stat.S_ISREG(info.st_mode):
                            raise StateError(
                                "target_not_regular: %s" % self.path.name
                            )
                        if getattr(info, "st_file_attributes", 0) & getattr(
                            stat, "FILE_ATTRIBUTE_READONLY", 0x1
                        ):
                            raise StateError(
                                "target_read_only: %s" % self.path.name
                            )
                        fd = os.open(str(self.path), os.O_RDWR)
                        os.close(fd)
                    except StateError:
                        raise
                    except OSError:
                        raise StateError(
                            "target_not_writable: %s" % self.path.name
                        ) from None
                for _ in range(_SCRATCH_ATTEMPTS):
                    probe_candidate = self.path.with_name(_scratch_name(self.path))
                    if len(str(probe_candidate)) > _MAX_PATH_LEN:
                        raise StateError("path_too_long: %s" % self.path.name)
                    try:
                        probe_handle = os.open(
                            str(probe_candidate),
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                            0o600,
                        )
                    except FileExistsError:
                        continue
                    probe = probe_candidate
                    os.close(probe_handle)
                    os.replace(scratch, probe)
                    scratch = None
                    break
                if probe is None:
                    raise StateError("scratch_name_exhausted: %s" % self.path.name)
                self._check_guard()
            finally:
                if scratch is not None:
                    try:
                        scratch.unlink()
                    except OSError:
                        pass
                if probe is not None:
                    try:
                        probe.unlink()
                    except OSError:
                        pass
                self._release()

    def update(self, fn, *, strict: bool = False) -> dict:
        """Atomically apply ``fn`` to the current state and return the new state.

        ``fn`` may mutate the dict in place or return a replacement dict. If it
        raises, the stored state is left untouched. With ``strict=True`` a
        malformed existing file is refused inside the lock instead of being
        treated as an empty state.
        """
        with self._lock:
            self._check_guard()
            self._acquire()
            try:
                if strict and self.path.exists():
                    try:
                        loaded = json.loads(self.path.read_text(encoding="utf-8"))
                    except (OSError, ValueError, UnicodeDecodeError):
                        raise StateError("state_abnormal: %s" % self.path.name) from None
                    if not isinstance(loaded, dict):
                        raise StateError("state_abnormal: %s" % self.path.name)
                    data = loaded
                else:
                    data = self._read_unlocked()
                result = fn(data)
                if result is not None:
                    data = result
                self._write(data)
                return data
            finally:
                self._release()
