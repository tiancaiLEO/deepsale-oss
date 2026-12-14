"""Session fixtures shared by the 1B coexistence and regression tests."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

import b1_harness as H


class Legacy:
    """Observation handle for the simulated private installation."""

    def __init__(self, root: Path, proc, port: int, protected: list[Path]):
        self.root = root
        self.proc = proc
        self.port = port
        self.protected = protected

    def observe(self) -> dict:
        rows = H.read_ticks(self.root / "ticks.txt")
        contiguous, gaps, count = H.contiguous(rows)
        counts = H.read_json(self.root / "counts.json") or {}
        return {
            "pid": self.proc.pid,
            "alive": self.proc.poll() is None,
            "exit_code": self.proc.poll(),
            "ticks": count,
            "first_index": rows[0][0] if rows else 0,
            "last_index": rows[-1][0] if rows else 0,
            "first_monotonic": rows[0][1] if rows else 0.0,
            "last_monotonic": rows[-1][1] if rows else 0.0,
            "contiguous": contiguous,
            "gaps": gaps,
            "requests": int(counts.get("requests") or 0),
            "business": int(counts.get("business") or 0),
            "hashes": H.snapshot(self.protected),
            "files": sorted(
                path.relative_to(self.root).as_posix()
                for path in self.root.rglob("*")
                if path.is_file()
            ),
        }


@pytest.fixture(scope="session")
def scripts(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("scripts")


@pytest.fixture(scope="session")
def legacy(scripts: Path, tmp_path_factory) -> Legacy:
    root = tmp_path_factory.mktemp("legacy-instance")
    (root / "config").mkdir()
    (root / "data").mkdir()
    protected = []
    for name, payload in (
        (root / "config" / "protected.json", '{"mode": "legacy", "keep": true}'),
        (root / "config" / "schedule.json", '{"jobs": ["legacy-tick"], "version": 1}'),
        (root / "data" / "legacy.db", "legacy-database-placeholder"),
    ):
        name.write_text(payload, encoding="utf-8")
        protected.append(name)
    script = H.write_script(scripts, "legacy_sim.py", H.LEGACY_SIM)
    proc = H.spawn(script, root, cwd=root)
    ready = H.wait_until(lambda: H.read_json(root / "ready.json"), timeout=25.0)
    observed = Legacy(root, proc, int(ready["port"]), protected)
    started = time.monotonic()
    try:
        yield observed
    finally:
        final = observed.observe()
        if proc.poll() is None:
            final["exit_code"] = H.finish(proc, "stop")
        else:
            proc.stdin.close()
        final["alive_after_stop"] = proc.poll() is None
        final["observed_for_s"] = round(time.monotonic() - started, 3)
        final["written_outside_protected"] = [
            name for name in final["files"] if name not in {"config/protected.json", "config/schedule.json", "data/legacy.db"}
        ]
        H.record("legacy_final", final)


# --- B2 delivery fixture (separate section; the B1 fixtures above are unchanged) ---


@pytest.fixture(scope="session")
def delivered(tmp_path_factory):
    from b2_harness import build_delivered

    return build_delivered(tmp_path_factory)
