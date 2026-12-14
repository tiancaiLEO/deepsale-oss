"""1C rework, part 3: pack identity, pack immutability and storage guarantees.

Covers the remaining blockers and hardening items:

* ``PackRegistry.load`` probed the filesystem before validating the pack name, so
  a traversal name was a cross-client existence oracle;
* ``IndustryPack.exclude_codes`` was a mutable dict, so an in-place edit silently
  drifted the rules fingerprint;
* ``record_judgment`` used ``INSERT OR REPLACE``, which replaced the row id, and
  had no protection against overwriting a decided or delivered record;
* ``signal_for_lead`` joined any content row by id, ignoring the lead's source.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from c_harness import (
    DESIGN_PACK,
    inbox,
    ingest,
    load_spec,
    open_store,
    open_workspace,
    registry_for,
    write_pack,
)
from deepsale.errors import JudgmentProtected
from deepsale.packs.base import InvalidPack, PackNotFound

POST1 = "xiaohongshu|post|SRC-POST-0001"
CMT2 = "xiaohongshu|comment|SRC-CMT-0002"


def _ingested(tmp_path):
    root = tmp_path / "ledger"
    context = open_workspace(root)
    write_pack(context, DESIGN_PACK)
    store = open_store(root)
    store.bind_task("task-alpha-design", "alpha")
    task = inbox()["task"]
    ingest(store, task, inbox()["batches"][0])
    pack = registry_for(context).load("design", "0.1.0")
    return root, context, store, load_spec(task, pack)


def _add_decision(path, lead_id: int, content_id: int, decision: str = "approved") -> None:
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            "INSERT INTO decisions(lead_id, content_id, decision, note, decided_at) VALUES (?, ?, ?, ?, ?)",
            (lead_id, content_id, decision, "prepared by test", "2026-12-13T09:30:00+08:00"),
        )
        connection.commit()
    finally:
        connection.close()


# --- blocker 7: a pack name is validated before anything is probed ----------


def test_pack_registry_rejects_an_out_of_bounds_name_before_any_probe(tmp_path, monkeypatch) -> None:
    root = tmp_path / "inst"
    alpha = open_workspace(root, "client_alpha")
    beta = open_workspace(root, "client_beta")
    # The sibling client really owns a pack named ``design``.
    write_pack(beta, DESIGN_PACK)
    registry = registry_for(alpha)

    probed: list[str] = []
    real_exists = Path.exists

    def guarded(self):
        probed.append(str(self))
        assert "client_beta" not in Path(self).parts, "cross-client existence probe: %s" % self
        return real_exists(self)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "exists", guarded)
        for bad_name in (
            "..",
            "../client_beta/packs/design",
            "..\\..\\client_beta",
            "design/../../client_beta",
            "design/0.1.0",
            "design\x00x",
            "design|0.1.0",
            " design",
            "design ",
            "",
            None,
        ):
            with pytest.raises(InvalidPack):
                registry.load(bad_name, "0.1.0")
        for bad_version in ("..", "../0.1.0", "0.1.0/..", "1.0|x", " 1.0", ""):
            with pytest.raises(InvalidPack):
                registry.load("design", bad_version)

    # Nothing in the sibling tree was ever looked at, and alpha cannot read it.
    assert not [entry for entry in probed if "client_beta" in entry]
    with pytest.raises(PackNotFound):
        registry.load("design", "0.1.0")


def test_a_valid_pack_still_loads_after_the_refusals(tmp_path) -> None:
    context = open_workspace(tmp_path / "valid", "client_alpha")
    write_pack(context, DESIGN_PACK)
    registry = registry_for(context)
    for bad_name in ("..", "../x", "a/b", "a\\b"):
        with pytest.raises(InvalidPack):
            registry.load(bad_name, "0.1.0")
    pack = registry.load("design", "0.1.0")
    assert (pack.name, pack.version) == ("design", "0.1.0")


# --- hardening: the pack exclusion map is immutable ------------------------


def test_pack_exclude_codes_cannot_be_mutated_in_place(tmp_path) -> None:
    context = open_workspace(tmp_path / "immutable", "client_alpha")
    write_pack(context, DESIGN_PACK)
    registry = registry_for(context)
    pack = registry.load("design", "0.1.0")
    fingerprint = pack.rules_fingerprint

    assert pack.exclude_codes["taking new orders"] == "advertising"
    with pytest.raises(TypeError):
        pack.exclude_codes["hiring"] = "hijacked"  # type: ignore[index]
    with pytest.raises((TypeError, AttributeError)):
        pack.exclude_codes.pop("hiring")  # type: ignore[attr-defined]
    with pytest.raises((TypeError, AttributeError)):
        pack.exclude_codes.update({"hiring": "hijacked"})  # type: ignore[attr-defined]

    # A copy is a plain dict again and cannot reach back into the pack.
    detached = dict(pack.exclude_codes)
    detached["hiring"] = "hijacked"
    assert pack.exclude_codes["hiring"] == "fulltime_onsite_position"
    assert pack.rules_fingerprint == fingerprint
    assert registry_for(context).load("design", "0.1.0").rules_fingerprint == fingerprint


# --- hardening: judgment identity and protection --------------------------


def test_record_judgment_keeps_the_judgment_id_on_update(tmp_path) -> None:
    root, context, store, spec = _ingested(tmp_path)
    lead = store.resolve_lead(spec.task_id, POST1)
    common = {
        "lead_id": lead["lead_id"],
        "content_id": lead["content_id"],
        "rules_fingerprint": spec.rules_fingerprint,
        "judge_version": "sim-1",
        "timeval_status": "valid",
    }
    store.record_judgment(disposition="rejected", reject_code="no_demand", reject_text="first", evidence=[], **common)
    first = store.judgment_for(lead["lead_id"], lead["content_id"], spec.rules_fingerprint, "sim-1")
    store.record_judgment(disposition="pending_review", evidence=[], **common)
    second = store.judgment_for(lead["lead_id"], lead["content_id"], spec.rules_fingerprint, "sim-1")

    assert second["judgment_id"] == first["judgment_id"]
    assert second["disposition"] == "pending_review"
    assert second["reject_code"] is None
    store.close()


def test_record_judgment_refuses_a_protected_overwrite(tmp_path) -> None:
    root, context, store, spec = _ingested(tmp_path)
    delivered = store.resolve_lead(spec.task_id, POST1)
    store.record_judgment(
        lead_id=delivered["lead_id"],
        content_id=delivered["content_id"],
        disposition="pending_review",
        rules_fingerprint=spec.rules_fingerprint,
        judge_version="sim-1",
        timeval_status="valid",
        evidence=[],
    )
    store.record_delivery(delivered["lead_id"], delivered["content_id"], "exec_group_alpha")
    with pytest.raises(JudgmentProtected):
        store.record_judgment(
            lead_id=delivered["lead_id"],
            content_id=delivered["content_id"],
            disposition="rejected",
            reject_code="no_demand",
            rules_fingerprint=spec.rules_fingerprint,
            judge_version="sim-1",
            timeval_status="valid",
            evidence=[],
        )
    after = store.judgment_for(
        delivered["lead_id"], delivered["content_id"], spec.rules_fingerprint, "sim-1"
    )
    assert after["disposition"] == "pending_review"

    # Re-recording the same state is an idempotent refresh, not a conflict.
    store.record_judgment(
        lead_id=delivered["lead_id"],
        content_id=delivered["content_id"],
        disposition="pending_review",
        rules_fingerprint=spec.rules_fingerprint,
        judge_version="sim-1",
        timeval_status="valid",
        evidence=[],
    )
    assert store.judgment_for(
        delivered["lead_id"], delivered["content_id"], spec.rules_fingerprint, "sim-1"
    )["judgment_id"] == after["judgment_id"]

    decided = store.resolve_lead(spec.task_id, CMT2)
    store.record_judgment(
        lead_id=decided["lead_id"],
        content_id=decided["content_id"],
        disposition="pending_review",
        rules_fingerprint=spec.rules_fingerprint,
        judge_version="sim-1",
        timeval_status="valid",
        evidence=[],
    )
    _add_decision(store.path, decided["lead_id"], decided["content_id"])
    with pytest.raises(JudgmentProtected):
        store.record_judgment(
            lead_id=decided["lead_id"],
            content_id=decided["content_id"],
            disposition="rejected",
            reject_code="no_demand",
            rules_fingerprint=spec.rules_fingerprint,
            judge_version="sim-1",
            timeval_status="valid",
            evidence=[],
        )
    assert store.judgment_for(
        decided["lead_id"], decided["content_id"], spec.rules_fingerprint, "sim-1"
    )["disposition"] == "pending_review"
    store.close()


# --- hardening: a signal is rebuilt from one source only ------------------


def test_signal_for_lead_refuses_a_content_row_from_another_source(tmp_path) -> None:
    root, context, store, spec = _ingested(tmp_path)
    first = store.resolve_lead(spec.task_id, POST1)
    second = store.resolve_lead(spec.task_id, CMT2)
    assert first["content_id"] != second["content_id"]

    assert store.signal_for_lead(first["lead_id"], second["content_id"]) is None
    assert store.signal_for_lead(second["lead_id"], first["content_id"]) is None

    signal = store.signal_for_lead(first["lead_id"], first["content_id"])
    assert signal is not None
    assert signal.locator.stable_source_id == "SRC-POST-0001"
    assert "cold-brew" in signal.text
    store.close()


# --- hardening: an older cache table is upgraded in place -----------------


def test_an_older_admission_cache_table_is_upgraded_on_open(tmp_path) -> None:
    root, context, store, spec = _ingested(tmp_path)
    store.close()

    connection = sqlite3.connect(str(context.db_path))
    try:
        connection.execute("ALTER TABLE admission_cache RENAME TO admission_cache_v1c")
        connection.execute(
            "CREATE TABLE admission_cache(workspace TEXT NOT NULL, content_hash TEXT NOT NULL, "
            "rules_fingerprint TEXT NOT NULL, judge_version TEXT NOT NULL, disposition TEXT NOT NULL, "
            "timeval_status TEXT NOT NULL, judged_at TEXT NOT NULL, evidence_json TEXT NOT NULL, "
            "PRIMARY KEY(workspace, content_hash, rules_fingerprint, judge_version))"
        )
        connection.commit()
    finally:
        connection.close()

    reopened = open_store(root)
    try:
        columns = {
            row[1] for row in reopened._connection.execute("PRAGMA table_info(admission_cache)").fetchall()
        }
        assert {"reject_code", "reject_text"} <= columns
        workspace = reopened.context.workspace
        reopened.cache_put(
            workspace,
            "legacy-digest",
            spec.rules_fingerprint,
            "sim-1",
            "rejected",
            "valid",
            {"claims": []},
            reject_code="no_demand",
            reject_text="No direct demand and not promotable.",
        )
        hit = reopened.cache_get(workspace, "legacy-digest", spec.rules_fingerprint, "sim-1")
        assert hit["disposition"] == "rejected"
        assert hit["reject_code"] == "no_demand"
        assert hit["reject_text"] == "No direct demand and not promotable."
    finally:
        reopened.close()
