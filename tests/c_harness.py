"""1C test support: pack fixtures, sample wiring and a recording judge client.

Kept out of ``conftest.py`` so the 1B fixtures stay untouched. Everything writes
only under ``tmp_path``.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INBOX_PATH = REPO_ROOT / "tests" / "fixtures" / "inbox.json"
REPLIES_PATH = REPO_ROOT / "tests" / "fixtures" / "model_replies.json"

CLIENTS = ("client_alpha", "client_beta")
FROZEN_NOW = datetime.fromisoformat("2026-12-13T09:00:00+08:00")

# The design pack that reproduces the §5.2 sample: it is data plus an exclusion
# token -> reject-code mapping. Nothing here is platform-specific.
DESIGN_PACK = {
    "name": "design",
    "version": "0.1.0",
    "direct_demand": ["packaging design", "design team"],
    "indirect_intent": ["brand", "store"],
    "exclude": ["hiring", "full-time", "taking new orders"],
    "exclude_codes": {
        "hiring": "fulltime_onsite_position",
        "full-time": "fulltime_onsite_position",
        "taking new orders": "advertising",
    },
    "exclude_signals": ["seller_self_promotion", "full_time_onsite_employment"],
    "city_terms": ["SAMPLE-CITY-A"],
    "time_window_days": 30,
    "timezone": "+08:00",
    "urgency_hours": 96,
}


def inbox() -> dict:
    return json.loads(INBOX_PATH.read_text(encoding="utf-8"))


def replies_doc() -> dict:
    return json.loads(REPLIES_PATH.read_text(encoding="utf-8"))


def replies_by_key() -> dict:
    return {reply["target_object_key"]: reply for reply in replies_doc()["replies"]}


def write_pack(context, pack: dict) -> Path:
    name = pack["name"]
    version = pack["version"]
    directory = context.base_dir / "packs" / name
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ("%s.json" % version)
    path.write_text(json.dumps(pack, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    return path


def open_workspace(root: Path, client: str = "client_alpha"):
    from deepsale.workspace import AGENCY, WorkspaceContext

    return WorkspaceContext.open(root, mode=AGENCY, clients=CLIENTS, client=client)


def open_store(root: Path, client: str = "client_alpha"):
    from deepsale.store import Store

    return Store.open(open_workspace(root, client))


def registry_for(context):
    from deepsale.packs.registry import PackRegistry

    return PackRegistry(context)


def load_spec(task: dict, pack, *, clock=None):
    from deepsale.tasks import extract_task_spec

    return extract_task_spec(task, pack, clock=clock or FROZEN_NOW)


def build_adapters() -> dict:
    from deepsale.adapters import GenericAdapter
    from deepsale.adapters.xiaohongshu import XiaohongshuAdapter

    return {"xiaohongshu": XiaohongshuAdapter(), "generic_jobs": GenericAdapter()}


def signals_from_batch(batch: dict) -> list:
    from deepsale.drivers.base import SourceItem

    adapters = build_adapters()
    signals = []
    for observation in batch["observations"]:
        item = SourceItem.from_record(observation["driver_id"], observation)
        signals.append(adapters[item.platform].to_signal(item))
    return signals


def drivers_for(batch: dict) -> list:
    from deepsale.drivers.base import StaticDriver

    grouped: dict[str, list] = {}
    platforms: dict[str, str] = {}
    for observation in batch["observations"]:
        driver_id = observation["driver_id"]
        grouped.setdefault(driver_id, []).append(observation)
        platforms[driver_id] = observation["fetch"]["platform"]
    return [StaticDriver(driver_id, platforms[driver_id], records) for driver_id, records in grouped.items()]


def ingest(store, task: dict, batch: dict):
    from deepsale.ingest import ingest_batch

    meta = {key: value for key, value in batch.items() if key != "observations"}
    return ingest_batch(store, task, meta, drivers_for(batch), build_adapters())


class RecordingJudgeClient:
    """Replays the offline judge material and counts every call."""

    def __init__(self, replies: dict, *, version: str = "sim-1") -> None:
        self.version = version
        self._replies = replies
        self.calls: list[str] = []

    def judge(self, signal, spec) -> dict:
        self.calls.append(signal.object_key)
        reply = self._replies.get(signal.object_key)
        if reply is None:
            return {
                "transport": {"outcome": "error", "attempts": 1, "error_code": "NO_REPLY"},
                "material": None,
            }
        return reply
