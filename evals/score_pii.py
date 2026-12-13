"""Measures PII detection: precision and recall per type on evals/pii_cases.yaml.

Run by a developer:  uv run python -m evals.score_pii
Prints a table and writes evals/results/pii.json. Uses the same PiiMasker as the gateway
(gateway.pii.masking), so the numbers describe exactly what the gateway does.

A found value counts as correct only if its type and its exact text match a labelled
value. Finding too little ("0091 64554 40385" when "6455440385" was labelled) counts as
one miss and one wrong find. Targets (docs/BUILD_PLAN.md): recall >= 0.95 and
precision >= 0.90 for every type.
"""

import json
import statistics
import time
from importlib.metadata import version
from pathlib import Path

import yaml

from gateway.pii.masking import PiiMasker
from gateway.pii.recognizers import AADHAAR, EMAIL, MOBILE, PAN

CASES_FILE = Path(__file__).parent / "pii_cases.yaml"
RESULTS_FILE = Path(__file__).parent / "results" / "pii.json"

# Labels used in pii_cases.yaml -> Presidio entity names used by the recognizers.
TYPES = {"aadhaar": AADHAAR, "pan": PAN, "mobile": MOBILE, "email": EMAIL}
LABEL_OF = {entity: label for label, entity in TYPES.items()}
SPLITS = ["dev", "test", "all"]
TARGET_RECALL = 0.95
TARGET_PRECISION = 0.90


def load_cases(path: Path = CASES_FILE) -> list[dict]:
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    for case in cases:
        for item in case["pii"]:
            if item["type"] not in TYPES or item["value"] not in case["text"]:
                raise ValueError(f"case {case['id']}: bad label {item}")
    return cases


def check_case(masker: PiiMasker, case: dict) -> dict:
    """What was expected and what was found, as sets of (type, text)."""
    expected = {(item["type"], item["value"]) for item in case["pii"]}
    started = time.perf_counter()
    hits = masker.find(case["text"])
    masker.mask_text(case["text"])  # timed too: finding + masking is the real cost
    elapsed_ms = (time.perf_counter() - started) * 1000
    found = {(LABEL_OF[hit.entity_type], case["text"][hit.start : hit.end]) for hit in hits}
    return {"case": case, "expected": expected, "found": found, "ms": elapsed_ms}


def ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def score(checked: list[dict], label: str) -> dict:
    tp = fp = fn = 0
    for check in checked:
        expected = {item for item in check["expected"] if item[0] == label}
        found = {item for item in check["found"] if item[0] == label}
        tp += len(expected & found)
        fp += len(found - expected)
        fn += len(expected - found)
    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    f1 = None
    if precision and recall:
        f1 = round(2 * precision * recall / (precision + recall), 3)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1}


def meets_targets(result: dict) -> bool:
    return (result["recall"] or 0) >= TARGET_RECALL and (result["precision"] or 0) >= (
        TARGET_PRECISION
    )


def mistakes(checked: list[dict]) -> list[dict]:
    listed = []
    for check in checked:
        missed = sorted(check["expected"] - check["found"])
        wrong = sorted(check["found"] - check["expected"])
        if missed or wrong:
            case = check["case"]
            listed.append(
                {
                    "id": case["id"],
                    "split": case["split"],
                    "text": case["text"],
                    "missed": [list(item) for item in missed],
                    "wrongly_found": [list(item) for item in wrong],
                }
            )
    return listed


def run() -> dict:
    masker = PiiMasker()
    cases = load_cases()
    masker.mask_text("warm up")  # the first call loads Presidio's caches; don't time it
    checked = [check_case(masker, case) for case in cases]

    by_split = {}
    for split in SPLITS:
        subset = [c for c in checked if split == "all" or c["case"]["split"] == split]
        by_split[split] = {
            "cases": len(subset),
            "types": {label: score(subset, label) for label in TYPES},
        }
    times = sorted(check["ms"] for check in checked)
    return {
        "presidio_analyzer_version": version("presidio-analyzer"),
        "cases": len(cases),
        "targets": {"recall": TARGET_RECALL, "precision": TARGET_PRECISION},
        "results": by_split,
        "ms_per_case": {
            "mean": round(statistics.mean(times), 2),
            "p95": round(times[int(0.95 * (len(times) - 1))], 2),
            "max": round(times[-1], 2),
        },
        "mistakes": mistakes(checked),
    }


def show(value: float | None) -> str:
    return "  n/a" if value is None else f"{value:5.3f}"


def print_report(report: dict) -> None:
    for split in SPLITS:
        block = report["results"][split]
        print(f"\n{split} ({block['cases']} cases)")
        print(f"  {'type':8} {'tp':>3} {'fp':>3} {'fn':>3}  precision  recall    f1   target")
        for label, r in block["types"].items():
            met = "met" if meets_targets(r) else "MISSED"
            print(
                f"  {label:8} {r['tp']:3} {r['fp']:3} {r['fn']:3}      {show(r['precision'])}"
                f"   {show(r['recall'])} {show(r['f1'])}   {met}"
            )
    timing = report["ms_per_case"]
    print(f"\nTime per case (find + mask): mean {timing['mean']} ms, p95 {timing['p95']} ms")
    print(f"{len(report['mistakes'])} cases with mistakes (listed in {RESULTS_FILE.name})")


def main() -> None:
    report = run()
    print_report(report)
    RESULTS_FILE.parent.mkdir(exist_ok=True)
    RESULTS_FILE.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(f"Wrote {RESULTS_FILE}")


if __name__ == "__main__":
    main()
