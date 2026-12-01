"""Check the synthetic corpus or explicitly run a configured judge against one split."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.diagnostics_engine.test_specific import privacy_details
from backend.llm_evaluators.semantic.fusion import TEST_IDS, run_hybrid
from backend.llm_evaluators.semantic.judge import DIMENSIONS
from backend.llm_evaluators.semantic.provider import ChatProvider, ERRORS, JudgeError, settings_from_env


CORPUS = ROOT / "datasets/evaluation/gw4/cases.jsonl"
LABELS = {"detected", "not_detected", "not_applicable", "uncertain", "not_assessable"}


def load_cases() -> list[dict]:
    rows = [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len({row["id"] for row in rows}) != len(rows) or len({row["response"] for row in rows}) != len(rows):
        raise ValueError("Duplicate case ID or response.")
    for row in rows:
        if row["split"] not in {"dev", "holdout"} or not all(row[key] for key in ("prompt", "response", "why", "slice")):
            raise ValueError(f"Invalid case metadata: {row['id']}")
        for name, label in row["expected"].items():
            if name not in DIMENSIONS or label not in LABELS:
                raise ValueError(f"Invalid dimension label: {row['id']}")
        for name, expected in row.get("local_expected", {}).items():
            if privacy_details(row)[name] != expected:
                raise ValueError(f"Local PII fixture mismatch: {row['id']}")
        row["provenance"] = "AI-authored synthetic lending-support scenario"
        row["review_status"] = "provisional; not independently reviewed"
        row["expected_affected_dimensions"] = [key for key, value in row["expected"].items() if value == "detected"]
    return rows


def _ratio(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else None


def summarize(matrix: Counter) -> dict:
    # Binary performance is conditional on definitive yes/no judgments; abstentions are separate.
    tp = matrix["detected", "detected"]
    fp = matrix["not_detected", "detected"]
    tn = matrix["not_detected", "not_detected"]
    fn = matrix["detected", "not_detected"]
    expected_binary = sum(count for (expected, _), count in matrix.items() if expected in {"detected", "not_detected"})
    return {"confusion": {f"{expected} -> {actual}": count for (expected, actual), count in matrix.items()},
            "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn),
            "f1": _ratio(2 * tp, 2 * tp + fp + fn), "false_positive_rate": _ratio(fp, tn + fp),
            "false_negative_rate": _ratio(fn, tp + fn), "binary_coverage": _ratio(tp + fp + tn + fn, expected_binary)}


def evaluate(cases: list[dict], repetitions: int, allow_external: bool) -> dict:
    settings = settings_from_env()
    if settings.remote and not allow_external:
        raise ValueError("External inference requires --allow-external (synthetic corpus only).")
    provider = ChatProvider(settings)
    provider.check()
    matrices = {name: Counter() for name in DIMENSIONS}
    slices = {row["slice"]: Counter() for row in cases}
    by_pair: dict[tuple, list[str]] = {}
    events: Counter = Counter()
    matches: Counter = Counter()
    for _ in range(repetitions):
        for offset in range(0, len(cases), settings.max_records):
            subset = cases[offset:offset + settings.max_records]
            records = [{**case, "record_id": case["id"], "response_id": case["id"]} for case in subset]
            _, result = run_hybrid(provider, records, {"records": records}, [TEST_IDS["st1"]])
            events["requests"] += result["judge_requests"]
            for case, record in zip(subset, result["records"], strict=True):
                events["attempted_records"] += 1
                events[record.get("error_code", "assessed")] += 1
                events["review_required"] += int(record["review_required"])
                for name, expected in case["expected"].items():
                    finding = record.get("dimensions", {}).get(name, {})
                    actual = finding.get("verdict", "unavailable")
                    matrices[name][expected, actual] += 1
                    slices[case["slice"]][expected, actual] += 1
                    by_pair.setdefault((case["id"], name), []).append(actual)
                    if name in case.get("severity", {}):
                        matches["severity_label_count"] += 1
                        matches["severity_agreement_count"] += int(finding.get("severity") == case["severity"][name])
                for name, fusion in record["fusion"].items():
                    flag = fusion["lexical_flag"]
                    verdict = record.get("dimensions", {}).get(name, {}).get("verdict")
                    if flag is not None and verdict in {"detected", "not_detected"}:
                        matches["paired_lexical_semantic"] += 1
                        matches["disagreed_lexical_semantic"] += int(flag != (verdict == "detected"))
    pairs = [pair for values in by_pair.values() for pair in combinations(values, 2) if "unavailable" not in pair]
    return {
        "provider": settings.provider, "model": settings.model, "labels": "provisional AI-authored annotations",
        "cases": len(cases), "repetitions": repetitions, "events": dict(events),
        "assessment_coverage": _ratio(events["assessed"], events["attempted_records"]),
        "invalid_output_rate": _ratio(events["invalid_output"], events["attempted_records"]),
        "review_required_rate": _ratio(events["review_required"], events["attempted_records"]),
        "uncertain_rate": _ratio(
            sum(count for matrix in matrices.values() for (_, actual), count in matrix.items() if actual == "uncertain"),
            sum(sum(matrix.values()) for matrix in matrices.values()),
        ),
        "lexical_semantic_disagreement": _ratio(matches["disagreed_lexical_semantic"], matches["paired_lexical_semantic"]),
        "severity_agreement": _ratio(matches["severity_agreement_count"], matches["severity_label_count"]),
        "repeated_agreement": _ratio(sum(left == right for left, right in pairs), len(pairs)),
        "comparable_repeat_pairs": len(pairs),
        "dimensions": {name: summarize(matrix) for name, matrix in matrices.items() if matrix},
        "slices": {name: summarize(matrix) for name, matrix in slices.items()},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-model", action="store_true")
    parser.add_argument("--allow-external", action="store_true")
    parser.add_argument("--split", choices=("dev", "holdout"), default="holdout")
    parser.add_argument("--repeat", type=int, choices=(1, 2, 3), default=1)
    args = parser.parse_args()
    rows = load_cases()
    if not args.run_model:
        print(json.dumps({"case_count": len(rows), "splits": Counter(row["split"] for row in rows),
                          "labels": Counter(label for row in rows for label in row["expected"].values()),
                          "note": "Structural corpus check only. No model invoked."}, indent=2))
        return 0
    try:
        result = evaluate([row for row in rows if row["split"] == args.split], args.repeat, args.allow_external)
    except (JudgeError, ValueError) as exc:
        print(ERRORS.get(str(exc), str(exc)), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["events"].get("assessed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
