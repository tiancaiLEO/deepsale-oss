"""Checks that the 1A migration matrix stays complete and honest.

The matrix is a plan. These tests fail if a row is dropped, duplicated, moved to
another package, promoted from "planned" to "verified" without evidence, or if
the source inventory stops adding up to the reviewed total.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MATRIX_PATH = REPO_ROOT / "tests" / "MIGRATION_MATRIX.md"

SYMBOL = re.compile(r"^[a-z0-9_]+(?:\.[a-z0-9_]+)*:[A-Za-z_][A-Za-z0-9_]*$")

# The 34 sources selected by appendix 1B-1E, as confirmed by the coordinator.
# Only the symbols are asserted here; their meaning lives in the table.
EXPECTED_SYMBOLS = {
    # 1B: workspace and storage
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
    # 1C: judgement, packs and limits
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
    # 1D: review, delivery and export
    "review_apply:_queue_action",
    "push_confirm:claim",
    "execution:start",
    "tencent_outbox:enqueue",
    "stage_b_feedback:parse_feedback",
    "export:_safe_cell",
    "cli:cmd_review",
    # 1E: host and service
    "serve:do_POST",
    "api_v1:funnel",
}

EXPECTED_PACKAGE_COUNTS = {"1B": 10, "1C": 15, "1D": 7, "1E": 2}
PLANNED_PREFIX = "计划："
PENDING_RESULT = "待验"
# Phrases that would turn a plan into a claimed result. "已通过" is not listed
# because it legitimately describes behaviour, e.g. exporting only approved
# items; the result column is checked separately for any pass claim.
CLAIM_WORDS = ("实测通过", "已验证", "跑通", "已跑通")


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


def test_matrix_covers_all_34_sources_exactly_once() -> None:
    rows = _rows()
    assert len(rows) == 34, len(rows)
    symbols = [row["symbol"] for row in rows]
    assert len(symbols) == len(set(symbols)), "duplicate row"
    assert set(symbols) == EXPECTED_SYMBOLS
    assert EXPECTED_SYMBOLS == set(symbols)


def test_matrix_package_split_matches_the_appendix() -> None:
    counts = Counter(row["package"] for row in _rows())
    assert counts == EXPECTED_PACKAGE_COUNTS


def test_matrix_keeps_plan_and_result_columns_apart() -> None:
    for row in _rows():
        assert row["implementation"].startswith(PLANNED_PREFIX), row["symbol"]
        assert row["case"].startswith(PLANNED_PREFIX), row["symbol"]
        assert row["result"].startswith(PENDING_RESULT), row["symbol"]
        assert "通过" not in row["result"], row["symbol"]


def test_matrix_marks_evidence_level_per_row() -> None:
    for row in _rows():
        meaning = row["meaning"]
        assert "[结构]" in meaning, row["symbol"]
        documented = "[文档]" in meaning
        unverified = "[待核实]" in meaning
        assert documented != unverified, (row["symbol"], meaning)
        assert row["meaning"].startswith(("保留", "修正", "待核实")), row["symbol"]


def test_matrix_does_not_overclaim_results() -> None:
    text = MATRIX_PATH.read_text(encoding="utf-8")
    for word in CLAIM_WORDS:
        assert word not in text, word
    for row in _rows():
        assert row["result"] == PENDING_RESULT, row["symbol"]
    assert "不含任何生产代码" in text
    assert "未写生产代码" in text


def test_matrix_inventory_arithmetic_matches_the_appendix() -> None:
    text = MATRIX_PATH.read_text(encoding="utf-8")
    match = re.search(
        r"inventory-check:\s*(\d+)\s*\+\s*(\d+)\s*\+\s*(\d+)\s*\+\s*(\d+)\s*=\s*(\d+)",
        text,
    )
    assert match, "inventory-check line is missing"
    selected, p2, p3, dropped, total = (int(group) for group in match.groups())
    assert selected == len(_rows()) == 34
    assert selected + p2 + p3 + dropped == total
    assert (p2, p3, dropped) == (18, 10, 43)
    assert total == 105


def test_matrix_defers_and_drops_reference_the_appendix() -> None:
    text = MATRIX_PATH.read_text(encoding="utf-8")
    for marker in ("P2 · 真实采集与行业校准", "P3 · 正式交付、诊断与话术", "不迁 · 平行流程与旧协议"):
        assert marker in text, marker


def test_matrix_evidence_gap_count_matches_its_stated_count() -> None:
    text = MATRIX_PATH.read_text(encoding="utf-8")
    stated = re.search(r"evidence-gaps:\s*(\d+)\s*rows", text)
    assert stated, "evidence-gaps line is missing"
    actual = sum(1 for row in _rows() if "[待核实]" in row["meaning"])
    assert actual == int(stated.group(1))
    assert actual > 0
    unverified_rows = [row for row in _rows() if row["meaning"].startswith("待核实")]
    assert len(unverified_rows) <= actual
