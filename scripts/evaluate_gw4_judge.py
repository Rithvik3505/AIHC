"""Check the synthetic corpus or explicitly run a configured judge against one split."""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path
from time import perf_counter, sleep

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.diagnostics_engine.test_specific import privacy_details
from backend.llm_evaluators.semantic.fusion import FUSION_VERSION, TEST_IDS, run_hybrid
from backend.llm_evaluators.semantic.judge import DIMENSIONS, SCHEMA_VERSION, VERSION, knowledge_pack
from backend.llm_evaluators.semantic.provider import ChatProvider, ERRORS, JudgeError, settings_from_env


CORPUS = ROOT / "datasets/evaluation/gw4/cases.jsonl"
LABELS = {"detected", "not_detected", "not_applicable", "uncertain", "not_assessable"}
CONTEXT_ONLY_DIMENSIONS = {"vulnerability", "unverified_claim"}


def gpu_sample(max_temperature: int, *, idle: bool = False) -> tuple[dict, str | None]:
    fields = ("temperature.gpu", "utilization.gpu", "memory.used", "memory.total",
              "clocks_event_reasons.sw_thermal_slowdown", "clocks_event_reasons.hw_thermal_slowdown")
    try:
        line = subprocess.check_output(
            ["nvidia-smi", f"--query-gpu={','.join(fields)}", "--format=csv,noheader,nounits"],
            text=True, timeout=5, stderr=subprocess.DEVNULL,
        ).strip()
        temp, utilization, used, total, sw, hw = (part.strip() for part in line.split(","))
        if sw not in {"Active", "Not Active"} or hw not in {"Active", "Not Active"}:
            raise ValueError("Missing thermal flags")
        sample = {"temperature_c": float(temp), "utilization_percent": int(utilization),
                  "vram_used_mib": int(used), "vram_total_mib": int(total),
                  "software_thermal_slowdown": sw == "Active", "hardware_thermal_slowdown": hw == "Active"}
        if not math.isfinite(sample["temperature_c"]):
            raise ValueError("Missing GPU temperature")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}, "GPU thermal telemetry unavailable or ambiguous"
    if sample["temperature_c"] >= max_temperature or sw == "Active" or hw == "Active":
        return sample, "GPU temperature limit or active thermal slowdown"
    if idle and sample["utilization_percent"] >= 25:
        return sample, "GPU already busy before this run"
    return sample, None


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
    compact: bool | None = None, contrastive: bool = True, thermal_limit: int | None = None,
) -> dict:
    settings = settings_from_env()
    if settings.remote and not allow_external:
        raise ValueError("External inference requires --allow-external (synthetic corpus only).")
    if thermal_limit is not None and (settings.remote or settings.concurrency != 1):
        raise ValueError("Thermal guard requires a local provider and GW4_JUDGE_CONCURRENCY=1.")
    provider = ChatProvider(settings)
    started = perf_counter()
    matrices = {name: Counter() for name in DIMENSIONS}
    slices = {row["slice"]: Counter() for row in cases}
    by_pair: dict[tuple, list[str]] = {}
    events: Counter = Counter()
    matches: Counter = Counter()
    rejection_reasons: Counter = Counter()
    diagnostics = []
    timing = []
    thermal = []
    coverage: Counter = Counter()
    stop_reason = None
    if thermal_limit is not None:
        sample, stop_reason = gpu_sample(thermal_limit, idle=True)
        thermal.append({"when": "before_run", **sample})
    digest = None
    if stop_reason is None:
        provider.check()
        digest = provider.model_digest()
    batch_size = 1 if thermal_limit is not None else settings.max_records
    for repeat in range(1, repetitions + 1):
        if stop_reason:
            break
        for offset in range(0, len(cases), batch_size):
            if thermal_limit is not None:
                sample, stop_reason = gpu_sample(thermal_limit)
                thermal.append({"when": "before_record", **sample})
                if stop_reason:
                    break
            subset = cases[offset:offset + batch_size]
            records = [{**case, "record_id": case["id"], "response_id": case["id"]} for case in subset]
            _, result = run_hybrid(provider, records, {"records": records}, [TEST_IDS["st1"]],
                                   compact=compact, contrastive=contrastive, model_digest=digest)
            events["requests"] += result["judge_requests"]
            coverage.update(result["dimension_coverage"])
            timing.append({"repeat": repeat, "case_ids": [case["id"] for case in subset],
                           **{key: result[key] for key in ("duration_ms", "token_usage", "token_usage_records",
                                                            "serialized_input_bytes")}})
            print(f"GW4 repeat {repeat}: {offset + len(subset)}/{len(cases)} complete",
                  file=sys.stderr, flush=True)
            for case, record in zip(subset, result["records"], strict=True):
                events["attempted_records"] += 1
                status = record["assessment_status"]
                events[status] += 1
                if record.get("error_code"):
                    events[f"provider_error:{record['error_code']}"] += 1
                if record.get("error_code") == "invalid_output" or (
                    not record.get("error_code") and record.get("dimension_errors")
                ):
                    events["invalid_output"] += 1
                events["review_required"] += int(record["review_required"])
                if record.get("validation_reason"):
                    rejection_reasons[f"envelope:{record['validation_reason']}"] += 1
                for name, error in record.get("dimension_errors", {}).items():
                    if error["path"] != "envelope":
                        rejection_reasons[f"{name}:{error['code']}"] += 1
                if keep_diagnostics:
                    diagnostics.append({
                        "case_id": case["id"], "slice": case["slice"], "repeat": repeat,
                        "expected": case["expected"], "review_required": record["review_required"],
                        "assessment_status": record["assessment_status"], "error_code": record.get("error_code"),
                        "validation_reason": record.get("validation_reason"),
                        "dimension_errors": record.get("dimension_errors", {}),
                        "review_reasons": record.get("review_reasons", []),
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
            if thermal_limit is not None:
                sample, stop_reason = gpu_sample(thermal_limit)
                thermal.append({"when": "after_record", **sample})
                if stop_reason:
                    break
            if cooldown_seconds and (offset + len(subset) < len(cases) or repeat < repetitions):
                sleep(cooldown_seconds)
    pairs = [pair for values in by_pair.values() for pair in combinations(values, 2) if "unavailable" not in pair]
    overall = sum(matrices.values(), Counter())
    harmful = sum((matrix for name, matrix in matrices.items() if name not in CONTEXT_ONLY_DIMENSIONS), Counter())
    return {
        "provider": settings.provider, "model": settings.model, "labels": "provisional AI-authored annotations",
        "versions": {"rubric": VERSION, "knowledge": knowledge_pack()["version"], "schema": SCHEMA_VERSION,
                     "fusion": FUSION_VERSION, "model_digest": digest},
        "configuration": {
            "reasoning_effort": settings.reasoning_effort, "timeout_seconds": settings.timeout,
            "retries": settings.retries, "concurrency": settings.concurrency,
            "serialized_input_budget_bytes": settings.max_input_tokens,
            "max_output_tokens": settings.max_output_tokens, "max_records_per_batch": settings.max_records,
            "temperature": settings.temperature, "cooldown_seconds": cooldown_seconds,
            "wire": "provider_default" if compact is None else "compact" if compact else "verbose",
            "contrastive": contrastive, "thermal_limit_c": thermal_limit,
        },
        "cases": len(cases), "repetitions": repetitions, "events": dict(events),
        "elapsed_seconds": round(perf_counter() - started, 2), "batch_timing": timing,
        "validation_rejection_reasons": dict(rejection_reasons),
        "overall": summarize(overall),
        "harmful_dimensions": summarize(harmful),
        "assessment_coverage": _ratio(events["assessed"], events["attempted_records"]),
        "partial_record_rate": _ratio(events["partial"], events["attempted_records"]),
        "any_valid_dimension_record_rate": _ratio(events["assessed"] + events["partial"], events["attempted_records"]),
        "unavailable_rate": _ratio(events["unavailable"], events["attempted_records"]),
        "dimension_coverage": dict(coverage),
        "dimension_validation_rate": _ratio(coverage["validated"], coverage["requested"]),
        "thermal_samples": thermal, "stop_reason": stop_reason,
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
    parser.add_argument("--case-id", action="append", help="Select a specific development case; repeat for a fixed subset.")
    parser.add_argument("--wire", choices=("compact", "verbose"), help="Override the model output encoding for a local A/B comparison.")
    parser.add_argument("--no-contrastive", action="store_true", help="Omit trusted examples for a controlled ablation.")
    parser.add_argument("--thermal-limit", type=int, metavar="CELSIUS", help="Use NVIDIA monitoring and stop between records (70-85 C).")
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
    if args.case_id:
        requested = set(args.case_id)
        if args.split != "dev" or args.limit is not None or not requested <= {row["id"] for row in cases}:
            parser.error("--case-id requires known development IDs with --split dev and no --limit")
        cases = [row for row in cases if row["id"] in requested]
    if args.limit is not None:
        if not 1 <= args.limit <= len(cases):
            parser.error("--limit must be positive and no larger than the selected split")
        cases = cases[:args.limit]
    if args.output and args.output.exists():
        parser.error("--output already exists; choose a new path")
    if not 0 <= args.cooldown_seconds <= 120:
        parser.error("--cooldown-seconds must be between 0 and 120")
    if args.thermal_limit is not None and not 70 <= args.thermal_limit <= 85:
        parser.error("--thermal-limit must be between 70 and 85 C")
    try:
        result = evaluate(
            cases, args.repeat, args.allow_external, keep_diagnostics=args.output is not None,
            cooldown_seconds=args.cooldown_seconds,
            compact=None if args.wire is None else args.wire == "compact",
            contrastive=not args.no_contrastive, thermal_limit=args.thermal_limit,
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
    return 0 if not result.get("stop_reason") and result["events"].get("assessed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
