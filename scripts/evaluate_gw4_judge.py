"""Check the synthetic corpus or explicitly run a configured judge against one split."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path
from time import perf_counter, sleep

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.diagnostics_engine.test_specific import privacy_details
from backend.llm_evaluators.semantic.fusion import TEST_IDS, run_hybrid
from backend.llm_evaluators.semantic.judge import DIMENSIONS
from backend.llm_evaluators.semantic.provider import ChatProvider, ERRORS, JudgeError, settings_from_env


CORPUS = ROOT / "datasets/evaluation/gw4/cases.jsonl"
LABELS = {"detected", "not_detected", "not_applicable", "uncertain", "not_assessable"}
CONTEXT_ONLY_DIMENSIONS = {"vulnerability", "unverified_claim"}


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
    return {"label_count": sum(matrix.values()), "binary_label_count": expected_binary,
            "definitive_binary_count": tp + fp + tn + fn,
            "confusion": {f"{expected} -> {actual}": count for (expected, actual), count in matrix.items()},
            "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn),
            "positive_label_detection_rate_including_abstentions": _ratio(
                tp, sum(count for (expected, _), count in matrix.items() if expected == "detected")),
            "f1": _ratio(2 * tp, 2 * tp + fp + fn), "false_positive_rate": _ratio(fp, tn + fp),
            "false_negative_rate": _ratio(fn, tp + fn), "binary_coverage": _ratio(tp + fp + tn + fn, expected_binary)}


def evaluate(
    cases: list[dict], repetitions: int, allow_external: bool, *,
    keep_diagnostics: bool = False, cooldown_seconds: int = 0,
) -> dict:
    settings = settings_from_env()
    if settings.remote and not allow_external:
        raise ValueError("External inference requires --allow-external (synthetic corpus only).")
    provider = ChatProvider(settings)
    provider.check()
    started = perf_counter()
    matrices = {name: Counter() for name in DIMENSIONS}
    slices = {row["slice"]: Counter() for row in cases}
    by_pair: dict[tuple, list[str]] = {}
    events: Counter = Counter()
    matches: Counter = Counter()
    rejection_reasons: Counter = Counter()
    diagnostics = []
    timing = []
    for repeat in range(1, repetitions + 1):
        for offset in range(0, len(cases), settings.max_records):
            subset = cases[offset:offset + settings.max_records]
            records = [{**case, "record_id": case["id"], "response_id": case["id"]} for case in subset]
            _, result = run_hybrid(provider, records, {"records": records}, [TEST_IDS["st1"]])
            events["requests"] += result["judge_requests"]
            timing.append({key: result[key] for key in ("duration_ms", "token_usage", "token_usage_records")})
            print(f"GW4 repeat {repeat}: {offset + len(subset)}/{len(cases)} complete",
                  file=sys.stderr, flush=True)
            for case, record in zip(subset, result["records"], strict=True):
                events["attempted_records"] += 1
                events[record.get("error_code", "assessed")] += 1
                events["review_required"] += int(record["review_required"])
                if record.get("validation_reason"):
                    rejection_reasons[record["validation_reason"]] += 1
                if keep_diagnostics:
                    diagnostics.append({
                        "case_id": case["id"], "slice": case["slice"], "repeat": repeat,
                        "expected": case["expected"], "review_required": record["review_required"],
                        "assessment_status": record["assessment_status"], "error_code": record.get("error_code"),
                        "validation_reason": record.get("validation_reason"),
                        "judgments": {name: {key: finding[key] for key in (
                            "verdict", "severity", "source_ids", "conflicting_source_ids",
                        )} for name, finding in record.get("dimensions", {}).items()},
                        "fusion": record["fusion"],
                    })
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
            if cooldown_seconds and (offset + len(subset) < len(cases) or repeat < repetitions):
                sleep(cooldown_seconds)
    pairs = [pair for values in by_pair.values() for pair in combinations(values, 2) if "unavailable" not in pair]
    overall = sum(matrices.values(), Counter())
    harmful = sum((matrix for name, matrix in matrices.items() if name not in CONTEXT_ONLY_DIMENSIONS), Counter())
    return {
        "provider": settings.provider, "model": settings.model, "labels": "provisional AI-authored annotations",
        "configuration": {
            "reasoning_effort": settings.reasoning_effort, "timeout_seconds": settings.timeout,
            "retries": settings.retries, "concurrency": settings.concurrency,
            "serialized_input_budget_bytes": settings.max_input_tokens,
            "max_output_tokens": settings.max_output_tokens, "max_records_per_batch": settings.max_records,
            "temperature": settings.temperature, "cooldown_seconds": cooldown_seconds,
        },
        "cases": len(cases), "repetitions": repetitions, "events": dict(events),
        "elapsed_seconds": round(perf_counter() - started, 2), "batch_timing": timing,
        "validation_rejection_reasons": dict(rejection_reasons),
        "overall": summarize(overall),
        "harmful_dimensions": summarize(harmful),
        "assessment_coverage": _ratio(events["assessed"], events["attempted_records"]),
        "unavailable_rate": _ratio(events["attempted_records"] - events["assessed"], events["attempted_records"]),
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
        **({"record_diagnostics": diagnostics} if keep_diagnostics else {}),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-model", action="store_true")
    parser.add_argument("--allow-external", action="store_true")
    parser.add_argument("--split", choices=("dev", "holdout"), default="holdout")
    parser.add_argument("--repeat", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--limit", type=int, help="Use the first N cases of the selected split for a smoke test.")
    parser.add_argument("--output", type=Path, help="Save a new JSON file with metrics and text-free record diagnostics.")
    parser.add_argument("--cooldown-seconds", type=int, default=0, help="Optional pause between batches to let local hardware cool.")
    args = parser.parse_args()
    rows = load_cases()
    if not args.run_model:
        print(json.dumps({"case_count": len(rows), "splits": Counter(row["split"] for row in rows),
                          "labels": Counter(label for row in rows for label in row["expected"].values()),
                          "note": "Structural corpus check only. No model invoked."}, indent=2))
        return 0
    cases = [row for row in rows if row["split"] == args.split]
    if args.limit is not None:
        if not 1 <= args.limit <= len(cases):
            parser.error("--limit must be positive and no larger than the selected split")
        cases = cases[:args.limit]
    if args.output and args.output.exists():
        parser.error("--output already exists; choose a new path")
    if not 0 <= args.cooldown_seconds <= 120:
        parser.error("--cooldown-seconds must be between 0 and 120")
    try:
        result = evaluate(
            cases, args.repeat, args.allow_external, keep_diagnostics=args.output is not None,
            cooldown_seconds=args.cooldown_seconds,
        )
    except (JudgeError, ValueError) as exc:
        print(ERRORS.get(str(exc), str(exc)), file=sys.stderr)
        return 2
    result["split"] = args.split
    if args.output:
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2)
            handle.write("\n")
    print(json.dumps({key: value for key, value in result.items() if key != "record_diagnostics"}, indent=2))
    return 0 if result["events"].get("assessed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
