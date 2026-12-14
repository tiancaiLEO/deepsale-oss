"""Small atomic JSON state store, owned by one workspace and safe across writers.

Every mutation is a read-modify-write under an exclusive lock file followed by an
atomic ``os.replace``, so two writers (threads or processes) can never clobber
each other's counters. All state lives under ``context.base_dir``; nothing here
touches a shared or global directory.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path


class StateError(RuntimeError):
    code = "state_error"


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._lock_path = self.path.with_name(self.path.name + ".lock")

    def _acquire(self) -> None:
        for _ in range(200):
            try:
                handle = os.open(str(self._lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(handle)
                return
            except FileExistsError:
                time.sleep(0.01)
        raise StateError("lock_timeout: %s" % self.path.name)

    def _release(self) -> None:
        try:
            self._lock_path.unlink()
        except OSError:
            pass

    def read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError, OSError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, payload: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        scratch = self.path.with_name("%s.tmp-%s" % (self.path.name, secrets.token_hex(8)))
        scratch.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8"
        )
        os.replace(scratch, self.path)

    def update(self, fn) -> dict:
        """Atomically apply ``fn`` to the current state and return the new state.

        ``fn`` may mutate the dict in place or return a replacement dict. If it
        raises, the stored state is left untouched.
        """
        with self._lock:
            self._acquire()
            try:
                data = self.read()
                result = fn(data)
                if result is not None:
                    data = result
                self._write(data)
                return data
            finally:
                self._release()
