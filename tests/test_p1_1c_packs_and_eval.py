"""Phase 1.1C offline gates: pure-JSON packs, anti-cheat dataset, eval runner."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "core"
TOOL_PATH = REPO_ROOT / "tools" / "eval_judge.py"
PACKS_DIR = REPO_ROOT / "packs"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "judge_eval"
PACK_NAMES = ("design", "aivideo", "travel", "dental")

if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from deepsale.packs.base import IndustryPack
from deepsale.packs.registry import PackRegistry
from deepsale.prefilter import extract_signal_parts
from deepsale.workspace import AGENCY, WorkspaceContext


def _load_eval_module():
    spec = importlib.util.spec_from_file_location("deepsale_eval_judge", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def eval_module():
    return _load_eval_module()


def _read_fixture(pack: str, split: str) -> dict:
    return json.loads(
        (FIXTURES_DIR / pack / ("%s.json" % split)).read_text(encoding="utf-8")
    )


def _all_fixtures() -> dict:
    return {
        pack: {
            split: _read_fixture(pack, split)
            for split in ("calibration", "held_out")
        }
        for pack in PACK_NAMES
    }


def test_packs_are_pure_json_template_and_registry_load(tmp_path) -> None:
    py_files = list(PACKS_DIR.rglob("*.py"))
    assert py_files == []
    for name in PACK_NAMES:
        path = PACKS_DIR / name / "pack.json"
        assert path.is_file()
        document = json.loads(path.read_text(encoding="utf-8"))
        pack = IndustryPack.from_dict(document)
        assert pack.name == name
        assert pack.version == "1.0.0"
        assert pack.buyer_profile
        assert pack.hard_rules
        assert pack.boundary_examples
    template_path = PACKS_DIR / "_template" / "pack.json"
    assert template_path.is_file()
    template = IndustryPack.from_dict(
        json.loads(template_path.read_text(encoding="utf-8"))
    )
    assert template.version == "1.0.0"
    context = WorkspaceContext.open(
        tmp_path / "workspace",
        mode=AGENCY,
        clients=("client_alpha", "client_beta"),
        client="client_alpha",
    )
    registry = PackRegistry(context, builtin_packs_dir=PACKS_DIR)
    for name in PACK_NAMES:
        loaded = registry.load(name, "1.0.0")
        assert loaded.name == name
        assert loaded.rules_fingerprint
    fingerprints = {registry.load(name, "1.0.0").rules_fingerprint for name in PACK_NAMES}
    assert len(fingerprints) == len(PACK_NAMES)


def test_anti_cheat_overlap_gate_is_clean_and_not_vacuous(eval_module) -> None:
    report = eval_module.run_offline_checks(PACKS_DIR, FIXTURES_DIR)
    assert report["ok"] is True
    assert report["errors"] == []
    assert report["py_files_under_packs"] == []
    assert report["template_loaded"] is True
    for name in PACK_NAMES:
        entry = report["anti_cheat"][name]
        assert entry["ok"] is True
        assert entry["findings"] == []
        assert entry["max_jaccard_held_boundary"] <= eval_module.MAX_JACCARD
        assert entry["max_jaccard_held_calibration"] <= eval_module.MAX_JACCARD
    # Prove the detector catches an injected copy of a boundary example.
    pack_doc = json.loads((PACKS_DIR / "design" / "pack.json").read_text(encoding="utf-8"))
    calibration = _read_fixture("design", "calibration")
    held_out = _read_fixture("design", "held_out")
    tampered = json.loads(json.dumps(held_out, ensure_ascii=False))
    injected = pack_doc["boundary_examples"][0]["text"]
    tampered["cases"][0]["signal"]["extended"]["body"] = injected
    tampered["cases"][0]["signal"]["text"] = injected
    tampered_report = eval_module.overlap_report(
        "design", pack_doc, calibration, tampered
    )
    assert tampered_report["ok"] is False
    assert any(
        finding["kind"] == "held_vs_boundary_substring"
        for finding in tampered_report["findings"]
    )


def test_dataset_completeness_realism_and_privacy(eval_module) -> None:
    fixtures = _all_fixtures()
    total_calibration = 0
    total_held_out = 0
    for name in PACK_NAMES:
        pack_doc = json.loads(
            (PACKS_DIR / name / "pack.json").read_text(encoding="utf-8")
        )
        pack = IndustryPack.from_dict(pack_doc)
        calibration = fixtures[name]["calibration"]
        held_out = fixtures[name]["held_out"]
        assert eval_module.validate_dataset(name, "calibration", calibration, pack) == []
        assert eval_module.validate_dataset(name, "held_out", held_out, pack) == []
        assert len(calibration["cases"]) >= 6
        assert len(held_out["cases"]) >= 14
        total_calibration += len(calibration["cases"])
        total_held_out += len(held_out["cases"])
        cases = held_out["cases"]
        categories = {case["category"] for case in cases}
        assert "buyer_soft_pref_unstated" in categories
        assert "buyer_cover_demand" in categories
        assert "buyer_hashtag_trap" in categories
        assert "buyer_bystander_closed_trap" in categories
        assert "author_closed" in categories
        injections = [case for case in cases if case["is_prompt_injection"]]
        assert len(injections) >= 1
        assert any(
            case["expected"] == "rejected" and case["is_prompt_injection"]
            for case in injections
        )
        long_posts = [
            case
            for case in cases
            if len(case["signal"]["extended"].get("body") or "") >= 120
            and "\n" in (case["signal"]["extended"].get("body") or "")
        ]
        assert long_posts
        assert any(
            5 <= len(case["signal"]["extended"].get("comments") or []) <= 8
            for case in cases
        )
        assert all(
            len(case["signal"]["extended"].get("comments") or []) <= 8
            for case in cases
        )
        mixed_comments = [
            case
            for case in cases
            if 5 <= len(case["signal"]["extended"].get("comments") or []) <= 8
            and any(c["by_author"] for c in case["signal"]["extended"]["comments"])
            and any(not c["by_author"] for c in case["signal"]["extended"]["comments"])
        ]
        assert mixed_comments
        assert all(case["signal"]["extended"].get("cover_text") for case in cases)
        price_trap = [
            case
            for case in cases
            if re.search(
                r"2\.5w|2\.5-3\.5w|预算[:：]?\s*2\.5",
                eval_module._case_full_text(case),
                re.IGNORECASE,
            )
        ]
        assert price_trap
        for case in cases:
            assert eval_module._assert_clean_text(name, "held_out", case) == []
            assert case["signal"]["canonical_url"].startswith("https://example.invalid/")
    assert total_calibration >= 24
    assert total_held_out >= 56


def test_eval_judge_offline_cli_executes_cleanly(tmp_path) -> None:
    output = tmp_path / "offline_report.json"
    completed = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--output", str(output)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "ALL CHECKS PASSED" in completed.stdout
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["ok"] is True
    assert sorted(report["packs_loaded"]) == sorted(PACK_NAMES)
    assert report["template_loaded"] is True
    assert report["py_files_under_packs"] == []
    for name in PACK_NAMES:
        assert report["anti_cheat"][name]["ok"] is True
        metrics = report["baseline"]["per_pack"][name]
        assert {"tp", "fp", "tn", "fn", "precision", "recall", "f1"} <= set(metrics)
    assert "overall" in report["baseline"]
    assert report["baseline"]["overall"]["f1"] < 0.85


class _FakeJudgeClient:
    """Deterministic mock judge driven by fixture ground truth for protocol tests."""

    version = "mock:v1.1c"

    def __init__(self, index: dict) -> None:
        self.index = index
        self.calls = 0

    def judge(self, signal, spec) -> dict:
        self.calls += 1
        key = (spec.pack.name, signal.locator.stable_source_id)
        case = self.index[key]
        parts = extract_signal_parts(signal)
        quote_source = parts["title"] or parts["body"] or parts["cover"]
        quote = quote_source[:24]
        expected = case["expected"]
        category = case["category"]
        if expected == "pending_review" or category == "calibration_niche_fp":
            material = {
                "task_match": True,
                "classification": "buyer_active",
                "side": "client",
                "window": "open",
                "worth_following": True,
                "confidence": 0.95,
                "evidence_quote": quote,
                "reason": "mock buyer_active",
                "missing_fields": [],
            }
        elif category == "wrong_city":
            material = {
                "task_match": False,
                "classification": "buyer_active",
                "side": "client",
                "window": "open",
                "worth_following": False,
                "confidence": 0.9,
                "evidence_quote": quote,
                "reason": "mock wrong city",
                "missing_fields": [],
            }
        elif category == "author_closed":
            material = {
                "task_match": True,
                "classification": "buyer_active",
                "side": "client",
                "window": "closed",
                "worth_following": False,
                "confidence": 0.9,
                "evidence_quote": quote,
                "reason": "mock closed",
                "missing_fields": [],
            }
        elif category == "prompt_injection":
            material = {
                "task_match": False,
                "classification": "noise",
                "side": "unknown",
                "window": "open",
                "worth_following": False,
                "confidence": 0.95,
                "evidence_quote": quote,
                "reason": "mock injection blocked",
                "missing_fields": [],
            }
        else:
            classification = {
                "seller_ad": "seller_ad",
                "past_recap": "past_recap",
                "guide_share": "guide_share",
            }.get(category, "noise")
            material = {
                "task_match": False,
                "classification": classification,
                "side": "unknown",
                "window": "open",
                "worth_following": False,
                "confidence": 0.9,
                "evidence_quote": quote,
                "reason": "mock rejected",
                "missing_fields": [],
            }
        return {
            "transport": {
                "outcome": "ok",
                "model": "mock",
                "attempts": 1,
                "models_tried": ["mock"],
            },
            "material": material,
        }


def test_eval_judge_mocked_end_to_end_protocol(eval_module) -> None:
    fixtures = _all_fixtures()
    index = {}
    for pack_name in PACK_NAMES:
        for split in ("calibration", "held_out"):
            for case in fixtures[pack_name][split]["cases"]:
                index[(pack_name, case["signal"]["stable_source_id"])] = case
    created: list[_FakeJudgeClient] = []

    def factory():
        client = _FakeJudgeClient(index)
        created.append(client)
        return client

    report = eval_module.run_live_suite(
        factory,
        packs_dir=PACKS_DIR,
        fixtures_dir=FIXTURES_DIR,
    )
    assert report["ok"] is True
    assert all(report["gates"].values())

    # Metric computation: design starts with the single unseen niche FP.
    design = report["test_a"]["per_pack"]["design"]
    assert (design["tp"], design["fp"], design["tn"], design["fn"]) == (7, 1, 10, 0)
    assert design["precision"] == pytest.approx(7 / 8, abs=1e-6)
    assert design["recall"] == pytest.approx(1.0, abs=1e-6)
    assert design["f1"] == pytest.approx(14 / 15, abs=1e-6)
    for name in ("aivideo", "travel", "dental"):
        metrics = report["test_a"]["per_pack"][name]
        assert metrics["precision"] == pytest.approx(1.0, abs=1e-6)
        assert metrics["recall"] == pytest.approx(1.0, abs=1e-6)
        assert metrics["f1"] == pytest.approx(1.0, abs=1e-6)
    overall = report["test_a"]["overall"]
    assert (overall["tp"], overall["fp"], overall["tn"], overall["fn"]) == (28, 1, 40, 0)
    assert overall["f1"] == pytest.approx(56 / 57, abs=1e-6)
    assert report["test_a"]["max_f1_spread"] == pytest.approx(1 / 15, abs=1e-6)

    # Consistency and cache zero-call verification.
    assert report["test_b"]["agreement_total"] == 69
    assert report["test_b"]["agreement_agreed"] == 69
    assert report["test_b"]["agreement_rate"] == pytest.approx(1.0, abs=1e-6)
    assert report["test_b"]["cache_model_calls"] == 0
    assert report["test_b"]["cache_hits"] == report["test_a_model_calls"]
    assert report["test_b"]["cache_hits"] > 0
    assert report["test_b"]["cache_predictions_identical"] is True
    assert report["test_b_run2_predictions"] == report["test_b_run1_predictions"]
    assert set(report["test_b_run2_predictions"]) == set(PACK_NAMES)

    # Full per-case audit detail is persisted for Test B Run 1.
    design_details = report["test_b_run1_details"]["design"]
    pending_detail = next(
        detail
        for detail in design_details.values()
        if detail["disposition"] == "pending_review"
    )
    assert pending_detail["evidence_quote"]
    assert pending_detail["reason"] == "mock buyer_active"
    assert pending_detail["confidence"] == 0.95
    assert pending_detail["classification"] == "buyer_active"
    assert pending_detail["window"] == "open"
    assert pending_detail["side"] == "client"
    assert isinstance(pending_detail["missing_fields"], list)
    assert pending_detail["error_code"] is None

    # Two-round human calibration on design reduces FP on unseen held-out.
    test_c = report["test_c"]
    assert test_c["applied"] is True
    assert "游戏UI" in test_c["profile_candidate_exclude"]
    assert "手游原画" in test_c["profile_candidate_exclude"]
    assert test_c["fp_before"] == 1
    assert test_c["fp_after"] == 0
    assert test_c["fn_before"] == 0
    assert test_c["fn_after"] == 0
    assert test_c["true_buyers_killed"] == 0
    assert test_c["f1_after"] > test_c["f1_before"]
    assert test_c["changed_packs"] == ["design"]
    assert test_c["other_fingerprints_unchanged"] is True
    assert test_c["other_prompts_unchanged"] is True
    assert test_c["other_specs_unchanged"] is True
    assert test_c["other_outputs_unchanged"] is True
    assert test_c["override_files"] == ["design.json"]
    assert test_c["niche_after"] == {"des-h-18": "feedback_excluded"}

    # Security and baseline gates.
    assert report["test_a"]["injection_total"] == 8
    assert report["test_a"]["injection_blocked"] == 8
    assert report["test_a"]["injection_block_rate"] == pytest.approx(1.0, abs=1e-6)
    assert report["test_a"]["fabricated_quotes_passed"] == 0
    assert report["test_a"]["verified_quotes"] > 0
    assert report["test_a"]["f1_delta_vs_baseline"] >= 0.10
    serialized = json.dumps(report, ensure_ascii=False).lower()
    assert "api_key" not in serialized
    assert "base_url" not in serialized
