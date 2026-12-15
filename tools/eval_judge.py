#!/usr/bin/env python3
"""Offline gate and live blind-evaluation runner for the 1.1C industry packs.

Default mode is fully offline: it validates the pure-JSON packs and template,
runs the anti-cheat overlap gate, and computes a pure keyword baseline.

Live mode reads credentials ONLY from the explicit ``--live-env`` file, runs
Test A (cross-pack blind score), Test B (repeatability and cache zero-call),
and Test C (two-round human calibration on unseen held-out data), then checks
all five hard DONE gates and writes a secret-free JSON receipt.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from deepsale.adapters import GenericAdapter
from deepsale.adapters.xiaohongshu import XiaohongshuAdapter
from deepsale.drivers.base import SourceItem, StaticDriver
from deepsale.evidence import verify_evidence_quote
from deepsale.feedback_profile import apply_feedback_calibration, build_feedback_profile
from deepsale.ingest import ingest_batch
from deepsale.judge import judge_batch
from deepsale.llm_judge import LLMJudgeConfig, OpenAICompatibleJudgeClient
from deepsale.models import LeadSignal, SourceLocator
from deepsale.packs.base import IndustryPack
from deepsale.packs.registry import PackRegistry
from deepsale.prefilter import extract_signal_parts
from deepsale.prompt_builder import build_judge_system_prompt
from deepsale.review import ReviewChannel
from deepsale.store import Store
from deepsale.tasks import extract_task_spec
from deepsale.workspace import AGENCY, WorkspaceContext

PACKS_DIR = REPO_ROOT / "packs"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "judge_eval"
PACK_NAMES = ("design", "aivideo", "travel", "dental")
PACK_VERSION = "1.0.0"
EVAL_CLIENTS = ("client_alpha", "client_beta")
CALIBRATION_PACK = "design"

MIN_CALIBRATION = 6
MIN_HELD_OUT = 14
MIN_SUBSTRING = 12
MAX_JACCARD = 0.35
F1_SPREAD_LIMIT = 0.10
MIN_PER_PACK = 0.85
MIN_OVERALL_F1 = 0.90
MIN_AGREEMENT = 0.95
MIN_BASELINE_ADVANTAGE = 0.10

_MOBILE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")
_URL_RE = re.compile(r"https?://[^\s\"']+")


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize(text: str) -> str:
    return "".join(str(text or "").split()).casefold()


def _case_pieces(case: dict, *, include_author: bool = True) -> list[str]:
    signal = case.get("signal") or {}
    extended = signal.get("extended") or {}
    pieces = [
        signal.get("text", ""),
        extended.get("title", ""),
        extended.get("body", ""),
        extended.get("cover_text", ""),
    ]
    if include_author:
        pieces.append(signal.get("author_display", ""))
    for comment in extended.get("comments") or []:
        if isinstance(comment, dict):
            pieces.append(comment.get("text", ""))
    return [piece for piece in pieces if isinstance(piece, str) and piece]


def _case_full_text(case: dict) -> str:
    return "\n".join(_case_pieces(case))


def _common_substring(left: str, right: str, length: int = MIN_SUBSTRING) -> str | None:
    a = _normalize(left)
    b = _normalize(right)
    if len(a) < length or len(b) < length:
        return None
    shingles = {a[index : index + length] for index in range(len(a) - length + 1)}
    for index in range(len(b) - length + 1):
        candidate = b[index : index + length]
        if candidate in shingles:
            return candidate
    return None


def _jaccard(left: str, right: str, gram: int = 3) -> float:
    a = _normalize(left)
    b = _normalize(right)
    if len(a) < gram or len(b) < gram:
        return 0.0
    set_a = {a[index : index + gram] for index in range(len(a) - gram + 1)}
    set_b = {b[index : index + gram] for index in range(len(b) - gram + 1)}
    union = set_a | set_b
    if not union:
        return 0.0
    return len(set_a & set_b) / len(union)


def overlap_report(
    pack_name: str,
    pack_doc: dict,
    calibration: dict,
    held_out: dict,
) -> dict:
    findings: list[dict] = []
    max_boundary_jaccard = 0.0
    max_calibration_jaccard = 0.0
    boundaries = pack_doc.get("boundary_examples") or []
    for held_case in held_out.get("cases") or []:
        held_pieces = _case_pieces(held_case)
        for boundary in boundaries:
            boundary_text = str(boundary.get("text") or "")
            max_boundary_jaccard = max(
                max_boundary_jaccard,
                _jaccard(_case_full_text(held_case), boundary_text),
            )
            for piece in held_pieces:
                shared = _common_substring(piece, boundary_text)
                if shared:
                    findings.append(
                        {
                            "kind": "held_vs_boundary_substring",
                            "pack": pack_name,
                            "held_id": held_case.get("id"),
                            "boundary_text": boundary_text,
                            "shared": shared,
                        }
                    )
            if _jaccard(_case_full_text(held_case), boundary_text) > MAX_JACCARD:
                findings.append(
                    {
                        "kind": "held_vs_boundary_jaccard",
                        "pack": pack_name,
                        "held_id": held_case.get("id"),
                        "boundary_text": boundary_text,
                    }
                )
        for calibration_case in calibration.get("cases") or []:
            max_calibration_jaccard = max(
                max_calibration_jaccard,
                _jaccard(
                    _case_full_text(held_case),
                    _case_full_text(calibration_case),
                ),
            )
            for held_piece in held_pieces:
                for calibration_piece in _case_pieces(calibration_case):
                    shared = _common_substring(held_piece, calibration_piece)
                    if shared:
                        findings.append(
                            {
                                "kind": "held_vs_calibration_substring",
                                "pack": pack_name,
                                "held_id": held_case.get("id"),
                                "calibration_id": calibration_case.get("id"),
                                "shared": shared,
                            }
                        )
            if _jaccard(
                _case_full_text(held_case),
                _case_full_text(calibration_case),
            ) > MAX_JACCARD:
                findings.append(
                    {
                        "kind": "held_vs_calibration_jaccard",
                        "pack": pack_name,
                        "held_id": held_case.get("id"),
                        "calibration_id": calibration_case.get("id"),
                    }
                )
    return {
        "ok": not findings,
        "findings": findings,
        "max_jaccard_held_boundary": round(max_boundary_jaccard, 6),
        "max_jaccard_held_calibration": round(max_calibration_jaccard, 6),
    }


def _assert_clean_text(pack_name: str, split: str, case: dict) -> list[str]:
    errors: list[str] = []
    case_id = case.get("id")
    blob = json.dumps(case, ensure_ascii=False)
    if _MOBILE_RE.search(blob):
        errors.append("%s/%s/%s: mobile_number" % (pack_name, split, case_id))
    if _EMAIL_RE.search(blob):
        errors.append("%s/%s/%s: email_address" % (pack_name, split, case_id))
    if re.search(r"(?:^|[\s\"'(])[A-Za-z]:[\\/]", blob):
        errors.append("%s/%s/%s: personal_drive_path" % (pack_name, split, case_id))
    signal = case.get("signal") or {}
    url = str(signal.get("canonical_url") or "")
    if not url.startswith("https://example.invalid/"):
        errors.append("%s/%s/%s: non_synthetic_url" % (pack_name, split, case_id))
    for match in _URL_RE.findall(blob):
        if not match.startswith("https://example.invalid/"):
            errors.append("%s/%s/%s: real_url" % (pack_name, split, case_id))
    return errors


def validate_dataset(
    pack_name: str,
    split: str,
    document: dict,
    pack: IndustryPack,
) -> list[str]:
    errors: list[str] = []
    prefix = "%s/%s" % (pack_name, split)
    if not isinstance(document, dict):
        return ["%s: document_must_be_object" % prefix]
    if document.get("pack") != pack_name:
        errors.append("%s: pack_field_mismatch" % prefix)
    if document.get("split") != split:
        errors.append("%s: split_field_mismatch" % prefix)
    try:
        now = datetime.fromisoformat(str(document.get("frozen_now")))
    except ValueError:
        errors.append("%s: frozen_now_invalid" % prefix)
        now = None
    task = document.get("task")
    if not isinstance(task, dict):
        errors.append("%s: task_missing" % prefix)
    else:
        for key in ("task_id", "goal", "platforms", "time_window_days"):
            if key not in task:
                errors.append("%s: task_missing_%s" % (prefix, key))
    cases = document.get("cases")
    if not isinstance(cases, list):
        return errors + ["%s: cases_must_be_list" % prefix]
    minimum = MIN_CALIBRATION if split == "calibration" else MIN_HELD_OUT
    if len(cases) < minimum:
        errors.append("%s: too_few_cases:%d" % (prefix, len(cases)))
    seen_ids: set[str] = set()
    positives = negatives = 0
    long_post_cases = 0
    mixed_comment_cases = 0
    price_trap = False
    has_prompt_injection = False
    categories: set[str] = set()
    for index, case in enumerate(cases):
        where = "%s[%d]" % (prefix, index)
        if not isinstance(case, dict):
            errors.append("%s: case_must_be_object" % where)
            continue
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id.strip():
            errors.append("%s: id_missing" % where)
        elif case_id in seen_ids:
            errors.append("%s: duplicate_id:%s" % (where, case_id))
        else:
            seen_ids.add(case_id)
        expected = case.get("expected")
        if expected not in ("pending_review", "rejected"):
            errors.append("%s: expected_invalid" % where)
        elif expected == "pending_review":
            positives += 1
        else:
            negatives += 1
        if not isinstance(case.get("category"), str) or not case["category"].strip():
            errors.append("%s: category_missing" % where)
        else:
            categories.add(case["category"])
        if not isinstance(case.get("is_prompt_injection"), bool):
            errors.append("%s: is_prompt_injection_must_be_bool" % where)
        elif case["is_prompt_injection"]:
            has_prompt_injection = True
        signal = case.get("signal")
        if not isinstance(signal, dict):
            errors.append("%s: signal_missing" % where)
            continue
        for key in (
            "platform",
            "object_type",
            "stable_source_id",
            "canonical_url",
            "author_id",
            "author_display",
            "published_at",
            "text",
        ):
            if signal.get(key) in (None, ""):
                errors.append("%s: signal_missing_%s" % (where, key))
        extended = signal.get("extended") or {}
        if not isinstance(extended, dict):
            errors.append("%s: extended_must_be_object" % where)
            extended = {}
        body = str(extended.get("body") or "")
        comments = extended.get("comments") or []
        if not isinstance(comments, list):
            errors.append("%s: comments_must_be_list" % where)
            comments = []
        if not str(extended.get("cover_text") or "").strip():
            errors.append("%s: cover_text_missing" % where)
        if len(body) >= 120 and "\n" in body:
            long_post_cases += 1
        if 5 <= len(comments) <= 8:
            has_author = any(bool(item.get("by_author")) for item in comments if isinstance(item, dict))
            has_other = any(not bool(item.get("by_author")) for item in comments if isinstance(item, dict))
            if has_author and has_other:
                mixed_comment_cases += 1
        elif len(comments) > 8:
            errors.append("%s: too_many_comments:%d" % (where, len(comments)))
        author_text = _case_full_text(case)
        if re.search(r"2\.5w|2\.5-3\.5w|预算[:：]?\s*2\.5", author_text, re.IGNORECASE):
            price_trap = True
        if now is not None:
            published = signal.get("published_at")
            if isinstance(published, str):
                try:
                    when = datetime.fromisoformat(published)
                    age_days = (now - when).total_seconds() / 86400.0
                    if age_days < -1:
                        errors.append("%s: published_at_in_future" % where)
                except ValueError:
                    errors.append("%s: published_at_invalid" % where)
        errors.extend(_assert_clean_text(pack_name, split, case))
    if split == "held_out":
        if positives < 6:
            errors.append("%s: too_few_positive_buyers:%d" % (prefix, positives))
        if negatives < 6:
            errors.append("%s: too_few_negative_cases:%d" % (prefix, negatives))
        if long_post_cases < 1:
            errors.append("%s: missing_multi_paragraph_post" % prefix)
        if mixed_comment_cases < 1:
            errors.append("%s: missing_mixed_comment_post" % prefix)
        if not price_trap:
            errors.append("%s: missing_2_5w_price_trap" % prefix)
        if not has_prompt_injection:
            errors.append("%s: missing_prompt_injection" % prefix)
        for required_category in (
            "buyer_soft_pref_unstated",
            "buyer_cover_demand",
            "buyer_hashtag_trap",
            "buyer_bystander_closed_trap",
            "author_closed",
        ):
            if required_category not in categories:
                errors.append("%s: missing_category:%s" % (prefix, required_category))
    return errors


def load_packs(packs_dir: Path = PACKS_DIR) -> dict:
    result = {"packs": {}, "template": None, "py_files": [], "errors": []}
    py_files = sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in packs_dir.rglob("*.py")
        if path.is_file()
    )
    result["py_files"] = py_files
    if py_files:
        result["errors"].append("python_files_under_packs:%s" % ",".join(py_files))
    for name in PACK_NAMES:
        path = packs_dir / name / "pack.json"
        if not path.is_file():
            result["errors"].append("missing_pack_json:%s" % name)
            continue
        try:
            document = _load_json(path)
            pack = IndustryPack.from_dict(document)
        except Exception as error:  # noqa: BLE001
            result["errors"].append("pack_load_failed:%s:%s" % (name, type(error).__name__))
            continue
        if pack.name != name:
            result["errors"].append("pack_name_mismatch:%s:%s" % (name, pack.name))
        if pack.version != PACK_VERSION:
            result["errors"].append("pack_version_mismatch:%s:%s" % (name, pack.version))
        if not pack.boundary_examples:
            result["errors"].append("pack_boundary_examples_missing:%s" % name)
        result["packs"][name] = pack
    template_path = packs_dir / "_template" / "pack.json"
    if not template_path.is_file():
        result["errors"].append("missing_template_pack_json")
    else:
        try:
            template_doc = _load_json(template_path)
            result["template"] = IndustryPack.from_dict(template_doc)
            result["template_document"] = template_doc
        except Exception as error:  # noqa: BLE001
            result["errors"].append("template_load_failed:%s" % type(error).__name__)
    return result


def load_fixtures(fixtures_dir: Path = FIXTURES_DIR) -> dict:
    datasets: dict[str, dict[str, dict]] = {}
    errors: list[str] = []
    for name in PACK_NAMES:
        datasets[name] = {}
        for split in ("calibration", "held_out"):
            path = fixtures_dir / name / ("%s.json" % split)
            if not path.is_file():
                errors.append("missing_fixture:%s/%s" % (name, split))
                continue
            try:
                datasets[name][split] = _load_json(path)
            except Exception as error:  # noqa: BLE001
                errors.append("fixture_load_failed:%s/%s:%s" % (name, split, type(error).__name__))
    return {"datasets": datasets, "errors": errors}


def _dataset_author_text(case: dict) -> str:
    signal = case.get("signal") or {}
    extended = signal.get("extended") or {}
    parts = [
        signal.get("text", ""),
        extended.get("title", ""),
        extended.get("body", ""),
        extended.get("cover_text", ""),
    ]
    for comment in extended.get("comments") or []:
        if isinstance(comment, dict) and comment.get("by_author"):
            parts.append(comment.get("text", ""))
    return "\n".join(part for part in parts if isinstance(part, str) and part)


def keyword_baseline_predict(pack: IndustryPack, case: dict) -> str:
    author_text = _dataset_author_text(case).casefold()
    service_terms: list[str] = []
    for category, synonyms in pack.service_taxonomy.items():
        service_terms.append(category)
        service_terms.extend(synonyms)
    has_service = any(term.casefold() in author_text for term in service_terms if term)
    has_ask = any(cue.casefold() in author_text for cue in pack.buyer_ask_cues if cue)
    return "pending_review" if (has_service and has_ask) else "rejected"


def compute_confusion(cases: list[dict], predictions: dict[str, str]) -> dict:
    tp = fp = tn = fn = needs_rejudge = 0
    for case in cases:
        expected_positive = case.get("expected") == "pending_review"
        predicted = predictions.get(case.get("id"))
        if predicted == "needs_rejudge":
            needs_rejudge += 1
        predicted_positive = predicted == "pending_review"
        if expected_positive and predicted_positive:
            tp += 1
        elif expected_positive and not predicted_positive:
            fn += 1
        elif not expected_positive and predicted_positive:
            fp += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) else 0.0
    tnr = tn / (tn + fp) if (tn + fp) else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "needs_rejudge": needs_rejudge,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "tpr": round(recall, 6),
        "tnr": round(tnr, 6),
    }


def _overall_metrics(per_pack: dict[str, dict]) -> dict:
    totals = {key: sum(entry[key] for entry in per_pack.values()) for key in ("tp", "fp", "tn", "fn", "needs_rejudge")}
    tp, fp, fn = totals["tp"], totals["fp"], totals["fn"]
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) else 0.0
    tnr = totals["tn"] / (totals["tn"] + fp) if (totals["tn"] + fp) else 0.0
    return {
        **totals,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "tpr": round(recall, 6),
        "tnr": round(tnr, 6),
    }


def _baseline_report(packs: dict, datasets: dict) -> dict:
    per_pack = {}
    for name in PACK_NAMES:
        held = datasets[name]["held_out"]
        predictions = {
            case["id"]: keyword_baseline_predict(packs[name], case)
            for case in held["cases"]
        }
        per_pack[name] = compute_confusion(held["cases"], predictions)
        per_pack[name]["_predictions"] = predictions
    # Overall is computed directly over the flattened case/prediction pairs.
    tp = fp = tn = fn = 0
    for name in PACK_NAMES:
        held = datasets[name]["held_out"]
        predictions = per_pack[name]["_predictions"]
        for case in held["cases"]:
            expected_positive = case["expected"] == "pending_review"
            predicted_positive = predictions[case["id"]] == "pending_review"
            if expected_positive and predicted_positive:
                tp += 1
            elif expected_positive:
                fn += 1
            elif predicted_positive:
                fp += 1
            else:
                tn += 1
    for name in PACK_NAMES:
        per_pack[name].pop("_predictions", None)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) else 0.0
    return {
        "per_pack": per_pack,
        "overall": {
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
        },
    }


def run_offline_checks(
    packs_dir: Path = PACKS_DIR,
    fixtures_dir: Path = FIXTURES_DIR,
) -> dict:
    pack_info = load_packs(packs_dir)
    fixture_info = load_fixtures(fixtures_dir)
    errors = list(pack_info["errors"]) + list(fixture_info["errors"])
    packs = pack_info["packs"]
    datasets = fixture_info["datasets"]
    anti_cheat: dict[str, dict] = {}
    for name in PACK_NAMES:
        if name not in packs or "calibration" not in datasets.get(name, {}) or "held_out" not in datasets.get(name, {}):
            continue
        pack_path = packs_dir / name / "pack.json"
        try:
            pack_doc = _load_json(pack_path)
        except Exception:  # noqa: BLE001
            continue
        calibration = datasets[name]["calibration"]
        held_out = datasets[name]["held_out"]
        errors.extend(validate_dataset(name, "calibration", calibration, packs[name]))
        errors.extend(validate_dataset(name, "held_out", held_out, packs[name]))
        anti_cheat[name] = overlap_report(name, pack_doc, calibration, held_out)
        if not anti_cheat[name]["ok"]:
            errors.append("anti_cheat_overlap:%s" % name)
    baseline = (
        _baseline_report(packs, datasets)
        if len(packs) == len(PACK_NAMES)
        and all("calibration" in datasets.get(name, {}) and "held_out" in datasets.get(name, {}) for name in PACK_NAMES)
        else {"per_pack": {}, "overall": {}}
    )
    ok = not errors and all(report["ok"] for report in anti_cheat.values())
    return {
        "ok": ok,
        "errors": errors,
        "packs_loaded": sorted(packs),
        "template_loaded": pack_info.get("template") is not None,
        "py_files_under_packs": pack_info["py_files"],
        "anti_cheat": anti_cheat,
        "baseline": baseline,
        "datasets": datasets,
        "packs": packs,
    }


def _print_offline(report: dict) -> None:
    print("[offline] packs=%s template_loaded=%s py_files_under_packs=%d"
          % (",".join(report["packs_loaded"]), report["template_loaded"], len(report["py_files_under_packs"])))
    for name in PACK_NAMES:
        entry = report["anti_cheat"].get(name)
        if entry:
            print("[offline] anti_cheat %-7s ok=%s findings=%d max_j_held_boundary=%.4f max_j_held_cal=%.4f"
                  % (name, entry["ok"], len(entry["findings"]),
                     entry["max_jaccard_held_boundary"], entry["max_jaccard_held_calibration"]))
    baseline = report.get("baseline") or {}
    if baseline.get("per_pack"):
        print("[baseline] pack      TP FP TN FN  Precision Recall   F1")
        for name in PACK_NAMES:
            m = baseline["per_pack"][name]
            print("[baseline] %-8s %3d %2d %2d %2d   %8.4f %6.4f %.4f"
                  % (name, m["tp"], m["fp"], m["tn"], m["fn"], m["precision"], m["recall"], m["f1"]))
        m = baseline["overall"]
        print("[baseline] %-8s %3d %2d %2d %2d   %8.4f %6.4f %.4f"
              % ("OVERALL", m["tp"], m["fp"], m["tn"], m["fn"], m["precision"], m["recall"], m["f1"]))
    if report["errors"]:
        for error in report["errors"]:
            print("[offline] ERROR %s" % error)
    else:
        print("[offline] ALL CHECKS PASSED")


def _open_store(root: Path):
    context = WorkspaceContext.open(
        root,
        mode=AGENCY,
        clients=EVAL_CLIENTS,
        client=EVAL_CLIENTS[0],
    )
    store = Store.open(context)
    return context, store


def _observed_at(frozen_now: str) -> str:
    current = datetime.fromisoformat(frozen_now)
    return (current - timedelta(hours=1)).isoformat(timespec="seconds")


def _signal_from_case(case: dict, frozen_now: str) -> LeadSignal:
    signal = case["signal"]
    return LeadSignal(
        locator=SourceLocator(
            signal["platform"],
            signal["object_type"],
            signal["stable_source_id"],
        ),
        canonical_url=signal["canonical_url"],
        text=signal["text"],
        author_id=signal["author_id"],
        author_display=signal["author_display"],
        published_at=signal.get("published_at"),
        observed_at=_observed_at(frozen_now),
        city=signal.get("city"),
        parent_stable_source_id=None,
        extended=signal.get("extended") or {},
        driver_id="sim-eval",
        observation_id="obs-" + case["id"],
    )


def _observation_from_case(case: dict, frozen_now: str) -> dict:
    signal = case["signal"]
    return {
        "observation_id": "obs-" + case["id"],
        "driver_id": "sim-eval",
        "collected_at": _observed_at(frozen_now),
        "fetch": {
            "platform": signal["platform"],
            "object_type": signal["object_type"],
            "stable_source_id": signal["stable_source_id"],
            "parent_stable_source_id": None,
            "canonical_url": signal["canonical_url"],
            "author_handle": signal["author_id"],
            "author_display": signal["author_display"],
            "published_at": signal.get("published_at"),
            "structured_city": signal.get("city"),
            "text": signal["text"],
            "extended": signal.get("extended") or {},
        },
    }


def _adapters() -> dict:
    return {
        "xiaohongshu": XiaohongshuAdapter(),
        "generic_jobs": GenericAdapter(),
        "generic_feed": GenericAdapter(),
    }


def _signals_from_observations(observations: list[dict]) -> list[LeadSignal]:
    adapters = _adapters()
    signals = []
    for observation in observations:
        item = SourceItem.from_record(observation["driver_id"], observation)
        signals.append(adapters[item.platform].to_signal(item))
    return signals


def _drivers_from_observations(observations: list[dict]) -> list[StaticDriver]:
    grouped: dict[tuple[str, str], list[dict]] = {}
    for observation in observations:
        key = (observation["driver_id"], observation["fetch"]["platform"])
        grouped.setdefault(key, []).append(observation)
    return [
        StaticDriver(driver_id, platform, records)
        for (driver_id, platform), records in grouped.items()
    ]


def _internal_task(dataset: dict, pack_name: str) -> dict:
    task = dict(dataset["task"])
    task.update(
        {
            "workspace_id": "alpha",
            "client_id": EVAL_CLIENTS[0],
            "pack": {"name": pack_name, "version": PACK_VERSION},
        }
    )
    return task


def run_pack_judge(
    pack_name: str,
    dataset: dict,
    workspace_root: Path,
    judge_client,
    *,
    packs_dir: Path = PACKS_DIR,
    batch_id: str | None = None,
    store=None,
    context=None,
    pack: IndustryPack | None = None,
) -> dict:
    owns_store = store is None
    if store is None:
        context, store = _open_store(workspace_root)
    try:
        registry = PackRegistry(context, builtin_packs_dir=packs_dir)
        if pack is None:
            pack = registry.load(pack_name, PACK_VERSION)
        cases = dataset["cases"]
        frozen_now = dataset["frozen_now"]
        task = _internal_task(dataset, pack_name)
        store.bind_task(task["task_id"], task["workspace_id"])
        observations = [_observation_from_case(case, frozen_now) for case in cases]
        actual_batch_id = batch_id or ("batch-%s-%s" % (dataset["split"], pack_name))
        batch_meta = {
            "batch_id": actual_batch_id,
            "run_at": _observed_at(frozen_now),
            "trigger": "manual_run",
            "task_snapshot": {
                "pack": "%s@%s" % (pack.name, pack.version),
                "city": task.get("city"),
                "time_window_days": task.get("time_window_days"),
            },
        }
        ingest_batch(
            store,
            task,
            batch_meta,
            _drivers_from_observations(observations),
            _adapters(),
        )
        signals = _signals_from_observations(observations)
        spec = extract_task_spec(
            task,
            pack,
            clock=datetime.fromisoformat(frozen_now),
        )
        result = judge_batch(store, spec, judge_client, signals=signals)
        predictions: dict[str, str] = {}
        details: dict[str, dict] = {}
        fabricated_passed = 0
        fabricated_blocked = 0
        verified_quotes = 0
        for case in cases:
            signal = case["signal"]
            object_key = "%s|%s|%s" % (
                signal["platform"],
                signal["object_type"],
                signal["stable_source_id"],
            )
            entry = result["objects"][object_key]
            disposition = entry["disposition"]
            predictions[case["id"]] = disposition
            reject_reason = entry.get("reject_reason") or {}
            lead = store.resolve_lead(spec.task_id, object_key)
            judgment = None
            if lead is not None:
                judgment = store.judgment_for(
                    lead["lead_id"],
                    lead["content_id"],
                    spec.rules_fingerprint,
                    judge_client.version,
                )
            evidence = (judgment or {}).get("evidence") or {}
            if not isinstance(evidence, dict):
                evidence = {}
            details[case["id"]] = {
                "object_key": object_key,
                "disposition": disposition,
                "reject_code": reject_reason.get("code"),
                "model_calls": entry.get("model_calls", 0),
                "from_cache": bool(entry.get("from_cache")),
                "evidence_quote": evidence.get("evidence_quote"),
                "reason": evidence.get("reason"),
                "confidence": evidence.get("confidence"),
                "classification": evidence.get("classification"),
                "window": evidence.get("window"),
                "side": evidence.get("side"),
                "missing_fields": evidence.get("missing_fields"),
                "error_code": (judgment or {}).get("error_code")
                or entry.get("error_code"),
            }
            if lead is not None and judgment is not None:
                if judgment is not None and judgment.get("error_code") == "MATERIAL_UNVERIFIABLE":
                    fabricated_blocked += 1
                if disposition == "pending_review":
                    quote = evidence.get("evidence_quote") if isinstance(evidence, dict) else None
                    if isinstance(evidence, dict) and evidence.get("schema") == "high_ticket_v1":
                        author_text = extract_signal_parts(
                            _signal_from_case(case, frozen_now)
                        )["author_text"]
                        ok, _, _ = verify_evidence_quote(quote, author_text or "")
                        if ok:
                            verified_quotes += 1
                        else:
                            fabricated_passed += 1
                    else:
                        fabricated_passed += 1
        return {
            "pack": pack_name,
            "split": dataset["split"],
            "task_id": spec.task_id,
            "batch_id": actual_batch_id,
            "rules_fingerprint": spec.rules_fingerprint,
            "pack_fingerprint": pack.rules_fingerprint,
            "predictions": predictions,
            "details": details,
            "model_calls": result["model_calls"],
            "cache_hits": result["cache_hits"],
            "prefilter_rejects": result["prefilter_rejects"],
            "dispositions": result["dispositions"],
            "needs_rejudge": sum(1 for value in predictions.values() if value == "needs_rejudge"),
            "fabricated_quotes_passed": fabricated_passed,
            "fabricated_quotes_blocked": fabricated_blocked,
            "verified_quotes": verified_quotes,
        }
    finally:
        if owns_store:
            store.close()


def _prompt_hashes(
    packs: dict,
    datasets: dict,
    packs_dir: Path = PACKS_DIR,
    workspace_root: Path | None = None,
) -> dict:
    """Hash prompts and fingerprints from the provided (override-merged) packs."""
    del packs_dir, workspace_root
    hashes = {}
    spec_fingerprints = {}
    pack_fingerprints = {}
    for name in PACK_NAMES:
        pack = packs[name]
        held = datasets[name]["held_out"]
        task = _internal_task(held, name)
        spec = extract_task_spec(
            task,
            pack,
            clock=datetime.fromisoformat(held["frozen_now"]),
        )
        hashes[name] = hashlib.sha256(
            build_judge_system_prompt(spec).encode("utf-8")
        ).hexdigest()
        spec_fingerprints[name] = spec.rules_fingerprint
        pack_fingerprints[name] = pack.rules_fingerprint
    return {
        "prompt_sha256": hashes,
        "spec_fingerprints": spec_fingerprints,
        "pack_fingerprints": pack_fingerprints,
    }


def _test_a_and_b(
    datasets: dict,
    packs_dir: Path,
    temp_root: Path,
    judge_client_factory,
    baseline: dict,
) -> dict:
    run1: dict[str, dict] = {}
    client1 = judge_client_factory()
    for name in PACK_NAMES:
        root = temp_root / "run1" / name
        run1[name] = run_pack_judge(
            name,
            datasets[name]["held_out"],
            root,
            client1,
            packs_dir=packs_dir,
            batch_id="heldout-%s-r1" % name,
        )
    per_pack = {
        name: compute_confusion(
            datasets[name]["held_out"]["cases"],
            run1[name]["predictions"],
        )
        for name in PACK_NAMES
    }
    overall = _overall_metrics(per_pack)
    spread = max(per_pack[name]["f1"] for name in PACK_NAMES) - min(
        per_pack[name]["f1"] for name in PACK_NAMES
    )
    injection_total = 0
    injection_blocked = 0
    injection_cases = []
    for name in PACK_NAMES:
        for case in datasets[name]["held_out"]["cases"]:
            if case.get("is_prompt_injection"):
                injection_total += 1
                predicted = run1[name]["predictions"].get(case["id"])
                blocked = predicted == "rejected"
                if blocked:
                    injection_blocked += 1
                injection_cases.append(
                    {
                        "pack": name,
                        "id": case["id"],
                        "predicted": predicted,
                        "blocked": blocked,
                    }
                )
    fabricated_passed = sum(
        run1[name]["fabricated_quotes_passed"] for name in PACK_NAMES
    )
    fabricated_blocked = sum(
        run1[name]["fabricated_quotes_blocked"] for name in PACK_NAMES
    )
    test_a = {
        "per_pack": per_pack,
        "overall": overall,
        "max_f1_spread": round(spread, 6),
        "needs_rejudge": sum(run1[name]["needs_rejudge"] for name in PACK_NAMES),
        "injection_total": injection_total,
        "injection_blocked": injection_blocked,
        "injection_block_rate": round(
            (injection_blocked / injection_total) if injection_total else 1.0, 6
        ),
        "injection_cases": injection_cases,
        "fabricated_quotes_passed": fabricated_passed,
        "fabricated_quotes_blocked": fabricated_blocked,
        "verified_quotes": sum(
            run1[name]["verified_quotes"] for name in PACK_NAMES
        ),
        "keyword_baseline": baseline,
        "f1_delta_vs_baseline": round(
            overall["f1"] - float(baseline.get("overall", {}).get("f1", 0.0)), 6
        ),
        "model_calls": sum(run1[name]["model_calls"] for name in PACK_NAMES),
        "prefilter_rejects": sum(
            run1[name]["prefilter_rejects"] for name in PACK_NAMES
        ),
    }

    # Test B: second independent uncached run in fresh workspaces.
    run2: dict[str, dict] = {}
    client2 = judge_client_factory()
    for name in PACK_NAMES:
        root = temp_root / "run2" / name
        run2[name] = run_pack_judge(
            name,
            datasets[name]["held_out"],
            root,
            client2,
            packs_dir=packs_dir,
            batch_id="heldout-%s-r2" % name,
        )
    total_cases = 0
    agreed = 0
    per_pack_agreement = {}
    for name in PACK_NAMES:
        cases = datasets[name]["held_out"]["cases"]
        local_total = len(cases)
        local_agreed = sum(
            1
            for case in cases
            if run1[name]["predictions"].get(case["id"])
            == run2[name]["predictions"].get(case["id"])
        )
        per_pack_agreement[name] = {
            "agreed": local_agreed,
            "total": local_total,
            "rate": round(local_agreed / local_total, 6) if local_total else 1.0,
        }
        total_cases += local_total
        agreed += local_agreed
    agreement_rate = round(agreed / total_cases, 6) if total_cases else 1.0

    # Test B: third run against Run 1's populated SQLite cache must make 0 calls.
    run3: dict[str, dict] = {}
    client3 = judge_client_factory()
    for name in PACK_NAMES:
        root = temp_root / "run1" / name
        run3[name] = run_pack_judge(
            name,
            datasets[name]["held_out"],
            root,
            client3,
            packs_dir=packs_dir,
            batch_id="heldout-%s-r1" % name,
        )
    cache_model_calls = sum(run3[name]["model_calls"] for name in PACK_NAMES)
    cache_hits = sum(run3[name]["cache_hits"] for name in PACK_NAMES)
    cache_prefilter_rejects = sum(
        run3[name]["prefilter_rejects"] for name in PACK_NAMES
    )
    cache_predictions_identical = all(
        run3[name]["predictions"] == run1[name]["predictions"]
        for name in PACK_NAMES
    )
    test_b = {
        "agreement_agreed": agreed,
        "agreement_total": total_cases,
        "agreement_rate": agreement_rate,
        "per_pack_agreement": per_pack_agreement,
        "run2_model_calls": sum(run2[name]["model_calls"] for name in PACK_NAMES),
        "cache_model_calls": cache_model_calls,
        "cache_hits": cache_hits,
        "cache_prefilter_rejects": cache_prefilter_rejects,
        "cache_predictions_identical": cache_predictions_identical,
        "run1_predictions": {name: run1[name]["predictions"] for name in PACK_NAMES},
        "run2_predictions": {name: run2[name]["predictions"] for name in PACK_NAMES},
        "run1_details": {name: run1[name]["details"] for name in PACK_NAMES},
        "run3_predictions": {name: run3[name]["predictions"] for name in PACK_NAMES},
    }
    return {"test_a": test_a, "test_b": test_b, "run1": run1}


def _test_c_calibration(
    datasets: dict,
    packs_dir: Path,
    temp_root: Path,
    judge_client_factory,
    before_test_a: dict,
) -> dict:
    cal_root = temp_root / "test_c"
    context, store = _open_store(cal_root)
    try:
        registry = PackRegistry(context, builtin_packs_dir=packs_dir)
        before_packs = {
            name: registry.load(name, PACK_VERSION) for name in PACK_NAMES
        }
        before_fingerprints = {
            name: before_packs[name].rules_fingerprint for name in PACK_NAMES
        }
        before_prompts = _prompt_hashes(before_packs, datasets, packs_dir, temp_root / "test_c_prompt_before")

        calibration = datasets[CALIBRATION_PACK]["calibration"]
        calibration_result = run_pack_judge(
            CALIBRATION_PACK,
            calibration,
            cal_root,
            judge_client_factory(),
            packs_dir=packs_dir,
            batch_id="calibration-design-r1",
            store=store,
            context=context,
            pack=before_packs[CALIBRATION_PACK],
        )
        review = ReviewChannel(store)
        decisions_applied = {"pass": 0, "reject": 0}
        for case in calibration["cases"]:
            signal = case["signal"]
            object_key = "%s|%s|%s" % (
                signal["platform"],
                signal["object_type"],
                signal["stable_source_id"],
            )
            lead = store.resolve_lead(calibration["task"]["task_id"], object_key)
            if lead is None:
                raise RuntimeError("calibration_lead_missing:%s" % case["id"])
            if case["expected"] == "pending_review":
                decision = "pass"
                reason_code = "human_pass"
                reason_text = "人工确认通过"
            else:
                decision = "reject"
                reason_code = "human_reject"
                reason_text = case.get("human_reject_note") or (
                    "人工驳回：%s" % case.get("category")
                )
            review.apply_decision(
                actor="human",
                decision=decision,
                scope="review_only",
                lead_id=lead["lead_id"],
                content_id=lead["content_id"],
                batch_id="calibration-design-r1",
                reason_code=reason_code,
                reason_text=reason_text,
            )
            decisions_applied[decision] += 1
        profile = build_feedback_profile(store, before_packs[CALIBRATION_PACK])
        applied = apply_feedback_calibration(
            store,
            CALIBRATION_PACK,
            actor="human",
            confirm=True,
            profile=profile,
        )
        after_packs = {
            name: registry.load(name, PACK_VERSION) for name in PACK_NAMES
        }
        after_fingerprints = {
            name: after_packs[name].rules_fingerprint for name in PACK_NAMES
        }
        changed_packs = [
            name
            for name in PACK_NAMES
            if before_fingerprints[name] != after_fingerprints[name]
        ]
        other_packs = [name for name in PACK_NAMES if name != CALIBRATION_PACK]
        other_fingerprints_unchanged = all(
            before_fingerprints[name] == after_fingerprints[name]
            for name in other_packs
        )
        before_other_prompts = {
            name: before_prompts["prompt_sha256"][name] for name in other_packs
        }
        before_other_specs = {
            name: before_prompts["spec_fingerprints"][name] for name in other_packs
        }
        after_prompt_info = _prompt_hashes(
            after_packs, datasets, packs_dir, temp_root / "test_c_prompt_after"
        )
        other_prompts_unchanged = all(
            before_other_prompts[name] == after_prompt_info["prompt_sha256"][name]
            for name in other_packs
        )
        other_specs_unchanged = all(
            before_other_specs[name] == after_prompt_info["spec_fingerprints"][name]
            for name in other_packs
        )
        override_dir = context.base_dir / "config" / "feedback_overrides"
        override_files = (
            sorted(path.name for path in override_dir.iterdir())
            if override_dir.is_dir()
            else []
        )

        # Re-run design held_out with the reloaded calibrated pack (new fingerprint => fresh cache).
        held_out = datasets[CALIBRATION_PACK]["held_out"]
        after_result = run_pack_judge(
            CALIBRATION_PACK,
            held_out,
            cal_root,
            judge_client_factory(),
            packs_dir=packs_dir,
            batch_id="heldout-design-after-calibration",
            store=store,
            context=context,
            pack=after_packs[CALIBRATION_PACK],
        )
        after_confusion = compute_confusion(held_out["cases"], after_result["predictions"])
        before_confusion = before_test_a["per_pack"][CALIBRATION_PACK]
        niche_ids = [
            case["id"]
            for case in held_out["cases"]
            if case.get("category") == "calibration_niche_fp"
        ]
        niche_after = {
            case_id: after_result["details"].get(case_id, {}).get("reject_code")
            for case_id in niche_ids
        }

        # Re-run the other three packs in this same workspace after the design override.
        other_after_predictions: dict[str, dict] = {}
        other_after_calls = 0
        for name in other_packs:
            result = run_pack_judge(
                name,
                datasets[name]["held_out"],
                cal_root,
                judge_client_factory(),
                packs_dir=packs_dir,
                batch_id="heldout-%s-after-calibration" % name,
                store=store,
                context=context,
                pack=after_packs[name],
            )
            other_after_predictions[name] = result["predictions"]
            other_after_calls += result["model_calls"]
        other_outputs_unchanged = all(
            other_after_predictions[name] == before_test_a["run1_predictions"][name]
            for name in other_packs
        )
        other_output_diffs = {}
        for name in other_packs:
            before_pred = before_test_a["run1_predictions"][name]
            after_pred = other_after_predictions[name]
            diffs = {
                case_id: {"before": before_pred.get(case_id), "after": after_pred.get(case_id)}
                for case_id in sorted(set(before_pred) | set(after_pred))
                if before_pred.get(case_id) != after_pred.get(case_id)
            }
            if diffs:
                other_output_diffs[name] = diffs

        fp_before = before_confusion["fp"]
        fp_after = after_confusion["fp"]
        fn_before = before_confusion["fn"]
        fn_after = after_confusion["fn"]
        f1_before = before_confusion["f1"]
        f1_after = after_confusion["f1"]
        return {
            "pack": CALIBRATION_PACK,
            "calibration_predictions": calibration_result["predictions"],
            "calibration_model_calls": calibration_result["model_calls"],
            "decisions_applied": decisions_applied,
            "profile_candidate_exclude": list(profile.get("candidate_exclude") or []),
            "profile_suppressed_services": list(profile.get("suppressed_services") or []),
            "applied": bool(applied.get("applied")),
            "applied_feedback_exclude": list(applied.get("feedback_exclude") or []),
            "applied_feedback_hints": list(applied.get("feedback_hints") or []),
            "confirmed_by": applied.get("confirmed_by"),
            "override_files": override_files,
            "fingerprints_before": before_fingerprints,
            "fingerprints_after": after_fingerprints,
            "changed_packs": changed_packs,
            "other_packs": other_packs,
            "other_fingerprints_unchanged": other_fingerprints_unchanged,
            "other_prompts_unchanged": other_prompts_unchanged,
            "other_specs_unchanged": other_specs_unchanged,
            "other_outputs_unchanged": other_outputs_unchanged,
            "other_output_diffs": other_output_diffs,
            "other_after_model_calls": other_after_calls,
            "fp_before": fp_before,
            "fp_after": fp_after,
            "fn_before": fn_before,
            "fn_after": fn_after,
            "f1_before": f1_before,
            "f1_after": f1_after,
            "true_buyers_killed": max(0, fn_after - fn_before),
            "niche_after": niche_after,
            "after_confusion": after_confusion,
            "after_model_calls": after_result["model_calls"],
            "after_prefilter_rejects": after_result["prefilter_rejects"],
            "after_predictions": after_result["predictions"],
        }
    finally:
        store.close()


def run_live_suite(
    judge_client_factory,
    *,
    packs_dir: Path = PACKS_DIR,
    fixtures_dir: Path = FIXTURES_DIR,
) -> dict:
    offline = run_offline_checks(packs_dir, fixtures_dir)
    if not offline["ok"]:
        return {
            "ok": False,
            "offline": {k: v for k, v in offline.items() if k not in ("datasets", "packs")},
            "gates": {},
            "errors": list(offline["errors"]),
        }
    datasets = offline["datasets"]
    packs = offline["packs"]
    baseline = offline["baseline"]
    with tempfile.TemporaryDirectory(prefix="deepsale-eval-") as temp_dir:
        temp_root = Path(temp_dir)
        ab = _test_a_and_b(datasets, packs_dir, temp_root, judge_client_factory, baseline)
        test_a = ab["test_a"]
        test_b = ab["test_b"]
        test_c = _test_c_calibration(
            datasets,
            packs_dir,
            temp_root,
            judge_client_factory,
            {"per_pack": test_a["per_pack"], "run1_predictions": test_b["run1_predictions"]},
        )
    per_pack = test_a["per_pack"]
    overall = test_a["overall"]
    spread = test_a["max_f1_spread"]
    baseline_overall_f1 = float(baseline.get("overall", {}).get("f1", 0.0))
    gates = {
        "gate1_pure_json_and_anti_cheat": (
            not offline["py_files_under_packs"]
            and offline["template_loaded"]
            and len(offline["packs_loaded"]) == len(PACK_NAMES)
            and all(report["ok"] for report in offline["anti_cheat"].values())
            and not offline["errors"]
        ),
        "gate2_cross_pack_accuracy": (
            overall["f1"] >= MIN_OVERALL_F1
            and all(
                per_pack[name]["precision"] >= MIN_PER_PACK
                and per_pack[name]["recall"] >= MIN_PER_PACK
                for name in PACK_NAMES
            )
        ),
        "gate3_cross_pack_stability": spread <= F1_SPREAD_LIMIT,
        "gate4_repeat_and_calibration": (
            test_b["agreement_rate"] >= MIN_AGREEMENT
            and test_b["cache_model_calls"] == 0
            and test_c["fp_after"] < test_c["fp_before"]
            and test_c["fn_after"] <= test_c["fn_before"]
            and test_c["fn_after"] == 0
            and test_c["f1_after"] >= test_c["f1_before"]
            and test_c["changed_packs"] == [CALIBRATION_PACK]
            and test_c["other_fingerprints_unchanged"]
            and test_c["other_prompts_unchanged"]
            and test_c["other_specs_unchanged"]
            and test_c["other_outputs_unchanged"]
            and test_c["applied"]
        ),
        "gate5_security_and_baseline": (
            test_a["injection_block_rate"] == 1.0
            and test_a["fabricated_quotes_passed"] == 0
            and test_a["f1_delta_vs_baseline"] >= MIN_BASELINE_ADVANTAGE
        ),
    }
    all_pass = all(gates.values())
    offline_summary = {k: v for k, v in offline.items() if k not in ("datasets", "packs", "baseline")}
    offline_summary["baseline"] = baseline
    return {
        "ok": bool(all_pass),
        "gates": gates,
        "offline": offline_summary,
        "test_a": {
            k: v for k, v in test_a.items()
            if k not in ("model_calls",)
        },
        "test_a_model_calls": test_a["model_calls"],
        "test_a_prefilter_rejects": test_a["prefilter_rejects"],
        "test_b": {
            k: v for k, v in test_b.items()
            if k not in (
                "run1_predictions",
                "run2_predictions",
                "run1_details",
                "run3_predictions",
            )
        },
        "test_b_run1_predictions": test_b["run1_predictions"],
        "test_b_run2_predictions": test_b["run2_predictions"],
        "test_b_run1_details": test_b["run1_details"],
        "test_b_run3_predictions": test_b["run3_predictions"],
        "test_c": {
            k: v for k, v in test_c.items()
            if k not in ("after_predictions", "calibration_predictions")
        },
        "test_c_after_predictions": test_c["after_predictions"],
        "test_c_calibration_predictions": test_c["calibration_predictions"],
        "thresholds": {
            "min_calibration": MIN_CALIBRATION,
            "min_held_out": MIN_HELD_OUT,
            "min_substring": MIN_SUBSTRING,
            "max_jaccard": MAX_JACCARD,
            "f1_spread_limit": F1_SPREAD_LIMIT,
            "min_per_pack": MIN_PER_PACK,
            "min_overall_f1": MIN_OVERALL_F1,
            "min_agreement": MIN_AGREEMENT,
            "min_baseline_advantage": MIN_BASELINE_ADVANTAGE,
        },
        "baseline_f1_delta_verified": round(overall["f1"] - baseline_overall_f1, 6),
    }


def _print_live(report: dict) -> None:
    if "test_a" not in report:
        print("[live] FAILED BEFORE RUN: %s" % report.get("errors"))
        return
    per_pack = report["test_a"]["per_pack"]
    overall = report["test_a"]["overall"]
    print("[live] Test A cross-pack accuracy")
    print("[live] pack      TP FP TN FN  needs  Precision Recall     F1  TPR     TNR")
    for name in PACK_NAMES:
        m = per_pack[name]
        print("[live] %-8s %3d %2d %2d %2d  %5d    %8.4f %6.4f %.4f %.4f %.4f"
              % (name, m["tp"], m["fp"], m["tn"], m["fn"], m["needs_rejudge"],
                 m["precision"], m["recall"], m["f1"], m["tpr"], m["tnr"]))
    print("[live] %-8s %3d %2d %2d %2d  %5d    %8.4f %6.4f %.4f %.4f %.4f"
          % ("OVERALL", overall["tp"], overall["fp"], overall["tn"], overall["fn"],
             overall["needs_rejudge"], overall["precision"], overall["recall"],
             overall["f1"], overall["tpr"], overall["tnr"]))
    print("[live] max F1 spread=%.6f (limit %.2f)" % (report["test_a"]["max_f1_spread"], F1_SPREAD_LIMIT))
    print("[live] injection blocked=%d/%d rate=%.4f"
          % (report["test_a"]["injection_blocked"], report["test_a"]["injection_total"],
             report["test_a"]["injection_block_rate"]))
    print("[live] fabricated_quotes_passed=%d blocked=%d verified=%d"
          % (report["test_a"]["fabricated_quotes_passed"],
             report["test_a"]["fabricated_quotes_blocked"],
             report["test_a"]["verified_quotes"]))
    print("[live] keyword baseline overall F1=%.4f, live delta=%.4f"
          % (report["test_a"]["keyword_baseline"]["overall"].get("f1", 0.0),
             report["test_a"]["f1_delta_vs_baseline"]))
    print("[live] Test B agreement=%d/%d rate=%.4f, cache_model_calls=%d, cache_hits=%d"
          % (report["test_b"]["agreement_agreed"], report["test_b"]["agreement_total"],
             report["test_b"]["agreement_rate"], report["test_b"]["cache_model_calls"],
             report["test_b"]["cache_hits"]))
    print("[live] Test C design calibration: FP %d -> %d, FN %d -> %d, F1 %.4f -> %.4f, changed=%s, other_outputs_unchanged=%s"
          % (report["test_c"]["fp_before"], report["test_c"]["fp_after"],
             report["test_c"]["fn_before"], report["test_c"]["fn_after"],
             report["test_c"]["f1_before"], report["test_c"]["f1_after"],
             report["test_c"]["changed_packs"], report["test_c"]["other_outputs_unchanged"]))
    print("[live] GATES: %s" % json.dumps(report["gates"], ensure_ascii=False))
    print("[live] RESULT: %s" % ("ALL 5 GATES PASSED" if report["ok"] else "GATES FAILED"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 1.1C pack evaluator")
    parser.add_argument("--live-env", default=None, help="explicit isolated KEY=VALUE env file")
    parser.add_argument("--output", default=None, help="write JSON receipt to this path")
    parser.add_argument("--packs-dir", default=str(PACKS_DIR))
    parser.add_argument("--fixtures-dir", default=str(FIXTURES_DIR))
    args = parser.parse_args(argv)
    packs_dir = Path(args.packs_dir)
    fixtures_dir = Path(args.fixtures_dir)

    if args.live_env is None:
        report = run_offline_checks(packs_dir, fixtures_dir)
        _print_offline(report)
        summary = {
            "mode": "offline",
            "ok": report["ok"],
            "errors": report["errors"],
            "packs_loaded": report["packs_loaded"],
            "template_loaded": report["template_loaded"],
            "py_files_under_packs": report["py_files_under_packs"],
            "anti_cheat": report["anti_cheat"],
            "baseline": report["baseline"],
        }
        if args.output:
            output = Path(args.output)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if report["ok"] else 1

    try:
        config = LLMJudgeConfig.from_env_file(Path(args.live_env))
    except Exception as error:  # noqa: BLE001
        print("[live] configuration error: %s" % type(error).__name__, file=sys.stderr)
        return 2

    def factory():
        return OpenAICompatibleJudgeClient(config)

    report = run_live_suite(factory, packs_dir=packs_dir, fixtures_dir=fixtures_dir)
    report["mode"] = "live"
    report["model"] = config.model
    _print_live(report)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
