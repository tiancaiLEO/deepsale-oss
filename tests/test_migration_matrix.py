"""Checks that the 1A migration matrix stays complete and traceable.

The package of every row is compared against the appendix in PHASE1_TASKS.md
instead of a hand-copied count, so the two documents cannot drift apart. Rows
are allowed to stay planned or become measured; what is checked is that every
selected source appears once, with a package the appendix agrees on.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MATRIX_PATH = REPO_ROOT / "tests" / "MIGRATION_MATRIX.md"
APPENDIX_PATH = REPO_ROOT / "PHASE1_TASKS.md"

SYMBOL = re.compile(r"^[a-z0-9_]+(?:\.[a-z0-9_]+)*:[A-Za-z_][A-Za-z0-9_]*$")
APPENDIX_GROUP = re.compile(r"^(1B|1C|1D|1E|P2|P3|不迁)\s*·")
EVIDENCE_MARKERS = ("[静态]", "[结构]", "[文档]", "[待核实]")
SELECTED_PACKAGES = ("1B", "1C", "1D", "1E")

# The 34 sources selected by appendix 1B-1E, as confirmed by the coordinator.
# Only the symbols are asserted here; their meaning lives in the table.
EXPECTED_SYMBOLS = {
    "config:sheet_for",
    "credentials:get_credential",
    "runtime:SingleInstance",
    "run_lock:single_writer",
    "contracts:SourceLocator",
    "providers.base:SourceItem",
    "adapters.xiaohongshu:XiaohongshuAdapter",
    "db:_stable_identity_keys",
    "m4_ingest:card_to_row",
    "codes:issue",
    "bsk_xhs_chain:prefilter_list_item",
    "recall_filter:filter_items",
    "borderline:worth_promoting",
    "admission:content_hash",
    "rejudge:queue",
    "claims:enforce_voice_in_source",
    "evidence_packet:build_evidence_packet",
    "timeval:compute",
    "discovery:extract_task_spec",
    "packs.base:IndustryPack",
    "packs.rule_registry:active_rules",
    "egress_gate:check",
    "risk_guard:can_start_round",
    "run_guard:on_failure",
    "note_ledger:should_skip",
    "review_apply:_queue_action",
    "push_confirm:claim",
    "execution:start",
    "tencent_outbox:enqueue",
    "stage_b_feedback:parse_feedback",
    "export:_safe_cell",
    "cli:cmd_review",
    "serve:do_POST",
    "api_v1:funnel",
}


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _rows() -> list[dict[str, str]]:
    text = MATRIX_PATH.read_text(encoding="utf-8")
    rows: list[dict[str, str]] = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = _cells(line)
        if len(cells) != 6:
            continue
        symbol = cells[0].strip("`").strip()
        if not SYMBOL.match(symbol):
            continue
        rows.append(
            {
                "symbol": symbol,
                "meaning": cells[1],
                "package": cells[2],
                "implementation": cells[3],
                "case": cells[4],
                "result": cells[5],
            }
        )
    return rows


def _appendix_groups() -> dict[str, list[str]]:
    """Module names per destination, read from the appendix itself."""
    groups: dict[str, list[str]] = {}
    text = APPENDIX_PATH.read_text(encoding="utf-8")
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = _cells(line)
        if len(cells) < 2:
            continue
        match = APPENDIX_GROUP.match(cells[0])
        if not match:
            continue
        groups.setdefault(match.group(1), []).extend(re.findall(r"`([^`]+)`", cells[1]))
    return groups


def test_matrix_covers_all_selected_sources_exactly_once() -> None:
    rows = _rows()
    assert len(rows) == 34, len(rows)
    symbols = [row["symbol"] for row in rows]
    assert len(symbols) == len(set(symbols)), "duplicate row"
    assert set(symbols) == EXPECTED_SYMBOLS


def test_matrix_package_matches_the_appendix() -> None:
    groups = _appendix_groups()
    expected: dict[str, str] = {}
    for package in SELECTED_PACKAGES:
        for module in groups.get(package, []):
            expected[module] = package
    actual = {row["symbol"].split(":")[0]: row["package"] for row in _rows()}
    assert set(actual) == set(expected)
    assert actual == expected


def test_appendix_destinations_add_up_to_the_stated_inventory() -> None:
    groups = _appendix_groups()
    selected = [module for package in SELECTED_PACKAGES for module in groups.get(package, [])]
    deferred_p2 = groups.get("P2", [])
    deferred_p3 = groups.get("P3", [])
    dropped = groups.get("不迁", [])
    assert len(selected) == len(set(selected)) == len(_rows()) == 34

    text = APPENDIX_PATH.read_text(encoding="utf-8")
    stated = re.search(r"(\d+)\s*个来源文件", text)
    assert stated, "the appendix no longer states its source total"
    total = len(selected) + len(deferred_p2) + len(deferred_p3) + len(dropped)
    assert total == int(stated.group(1))

    # A source selected for this phase must not also be deferred or dropped.
    later = set(deferred_p2) | set(deferred_p3) | set(dropped)
    assert not (set(selected) & later)


def test_matrix_rows_state_their_evidence_basis() -> None:
    for row in _rows():
        assert any(marker in row["meaning"] for marker in EVIDENCE_MARKERS), row["symbol"]


def test_matrix_columns_are_filled() -> None:
    for row in _rows():
        for column in ("meaning", "package", "implementation", "case", "result"):
            assert row[column].strip(), (row["symbol"], column)
        assert row["package"] in SELECTED_PACKAGES, row["symbol"]
