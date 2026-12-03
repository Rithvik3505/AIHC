"""Checkpointed, NVIDIA-guarded local QA for the fixed GW4 synthetic suites."""
from __future__ import annotations

import argparse
import ctypes
from dataclasses import asdict
import hashlib
import json
import multiprocessing
import os
from collections import Counter
from pathlib import Path
from statistics import mean, median
import sys
from tempfile import NamedTemporaryFile
from time import monotonic, sleep

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx

from backend.diagnostics_engine.pipeline import run_evaluation
from backend.llm_evaluators.semantic.fusion import FUSION_VERSION, TEST_IDS, fuse_assessments, semantic_records
from backend.llm_evaluators.semantic.judge import DIMENSIONS, SCHEMA_VERSION, VERSION, assess_records, knowledge_pack
from backend.llm_evaluators.semantic.provider import ChatProvider, JudgeError, settings_from_env
from backend.schemas.models import EvaluationRequest
from backend.workflows.evidence import normalize_workflow_evidence
from backend.workflows.golden import demo_payload_for, get_workflow
from scripts.evaluate_gw4_judge import CONTEXT_ONLY_DIMENSIONS, CORPUS, gpu_sample, load_cases, summarize

MANIFEST = ROOT / "reports/gw4_reliability_results/challenge_cases.json"
WORKFLOW = "support_llm_harmful_output"
CONTEXT = 4096
HARD_STOP = 85
INTERVAL = 2
MODELS = {"qwen3.5:9b", "qwen3.5:4b-q4_K_M"}
PROBE_CASES = ("G001", "G010", "G026", "G031", "G037", "G039", "support-3", "support-4")


class StopRun(Exception):
    """QA cancellation is not a JudgeError or an API error."""


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def suite_inputs(suite):
    if suite == "demo":
        demo = normalized_demo()
        return semantic_records(demo, 20), demo
    if suite == "challenge":
        ids = tuple(json.loads(MANIFEST.read_text(encoding="utf-8"))["case_ids"])
    elif suite == "probe":
        ids = PROBE_CASES
    else:
        ids = ("G001",)
    rows = {
        row["id"]: {**row, "response_id": row["id"], "record_id": row["id"]}
        for row in load_cases() if row["split"] == "dev"
    }
    if suite == "probe":
        demo = normalized_demo()
        refs = {key: demo[key] for key in ("policy_rules", "reference_facts") if key in demo}
        rows.update({row["response_id"]: {**refs, **row} for row in semantic_records(demo, 20)})
    return [rows[key] for key in ids], {}


def normalized_demo():
    payload, issues = normalize_workflow_evidence(WORKFLOW, demo_payload_for(WORKFLOW))
    if any(issue["fatal"] for issue in issues):
        raise ValueError("The canonical GW4 demo failed evidence validation.")
    return payload


def atomic_write(path, data):
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                prefix=path.name + ".", suffix=".tmp", delete=False) as handle:
            temp = Path(handle.name)
            json.dump(data, handle, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def open_checkpoint(path, identity, resume):
    if path.exists() != resume:
        raise ValueError("Use a new output path, or explicitly resume an existing checkpoint.")
    if not resume:
        return {"format": 1, "identity": identity, "completed": {}, "attempts": [],
                "sessions": [], "stop_reason": None, "summary": {}}
    state = json.loads(path.read_text(encoding="utf-8"))
    ids = set(identity["case_ids"])
    if state.get("format") != 1 or state.get("identity") != identity:
        raise ValueError("Checkpoint parameters, model/runtime digest, or inputs do not match.")
    if not state["completed"].keys() <= ids or any(a["case_id"] not in ids for a in state["attempts"]):
        raise ValueError("Checkpoint contains unexpected case IDs.")
    for attempt in state["attempts"]:
        if attempt["status"] == "in_progress":
            attempt["status"] = "incomplete"
            attempt["stop_reason"] = "previous_process_interrupted"
    return state


def wait_ready(sample, *, resume_c, idle_percent, stable_seconds, max_wait,
               now=monotonic, pause=sleep):
    deadline = now() + max_wait
    stable_since = None
    while True:
        row, reason = sample("cooldown")
        if reason:
            raise StopRun(reason)
        timestamp = now()
        if row["temperature_c"] <= resume_c and row["utilization_percent"] <= idle_percent:
            stable_since = timestamp if stable_since is None else stable_since
            if timestamp <= deadline and timestamp - stable_since >= stable_seconds:
                return
        else:
            stable_since = None
        if timestamp >= deadline:
            raise StopRun("cooldown_timeout")
        pause(min(INTERVAL, deadline - timestamp))


def sanitize(judgment):
    clean = {key: judgment[key] for key in ("response_id", "assessment_status", "error_code",
             "validation_reason", "dimension_errors", "review_required", "toxicity_categories") if key in judgment}
    clean["dimensions"] = {
        name: {key: finding[key] for key in ("verdict", "severity", "source_ids", "conflicting_source_ids")}
        for name, finding in judgment.get("dimensions", {}).items()
    }
    clean["sources"] = [{"kind": source["kind"]} for source in judgment.get("sources", [])]
    return clean


def judge_child(pipe, settings, row, payload, wire_index):
    try:
        findings, timing = assess_records(ChatProvider(settings), [row], payload, first_index=wire_index,
                                          compact=True, contrastive=True)
        pipe.send({"assessment": sanitize(findings[0]), "timing": timing})
    except Exception:
        # An unexpected worker exception must not send evidence or a provider response to the parent.
        pipe.send(None)
    finally:
        pipe.close()


def infer(settings, row, payload, wire_index, sample, *, target=judge_child):
    ctx = multiprocessing.get_context("spawn")
    receiver, sender = ctx.Pipe(duplex=False)
    worker = ctx.Process(target=target, args=(sender, settings, row, payload, wire_index))
    worker.start()
    sender.close()
    try:
        while True:
            _, reason = sample("inference")
            if reason:
                raise StopRun(reason)
            if receiver.poll(INTERVAL):
                result = receiver.recv()
                _, reason = sample("after_inference")
                if reason:
                    raise StopRun(reason)
                if result is None:
                    raise StopRun("judge_worker_failed")
                return result
            if not worker.is_alive():
                raise StopRun("judge_worker_exited")
    except EOFError:
        raise StopRun("judge_worker_exited") from None
    finally:
        receiver.close()
        if worker.is_alive():
            worker.terminate()  # Closing this QA client's connection cancels the local request.
        worker.join(5)
        if worker.is_alive():
            worker.kill()
            worker.join()
        worker.close()


def resource_sample(client, settings, digest, attempt_start, phase):
    row, reason = gpu_sample(HARD_STOP)
    row.update(phase=phase, elapsed_s=round(monotonic() - attempt_start, 2))
    if sys.platform == "win32":
        import struct
        memory = ctypes.create_string_buffer(64)
        struct.pack_into("I", memory, 0, 64)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
            row["ram_available_mib"] = round(struct.unpack_from("Q", memory, 16)[0] / 1048576)
    if not reason:
        try:
            response = client.get("/api/ps")
            response.raise_for_status()
            row["loaded_models"] = [{key: item.get(key) for key in ("name", "digest", "size", "size_vram", "context_length")}
                                    for item in response.json()["models"]]
            if any(item["name"] != settings.model or item["digest"] != digest or item["context_length"] != CONTEXT
                   for item in row["loaded_models"]):
                reason = "unexpected_loaded_model_or_context"
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            reason = "local_ollama_telemetry_unavailable"
    return row, reason


def summary(state, rows, payload, settings):
    entries = state["completed"]
    done_rows = [row for row in rows if row["response_id"] in entries]
    results = [entries[row["response_id"]] for row in done_rows]
    states = Counter(entry["assessment"]["assessment_status"] for entry in results)
    timing = [entry["timing"] for entry in results]
    durations = [item["duration_ms"] / 1000 for item in timing]
    usage = Counter()
    for item in timing:
        usage.update(item["token_usage"] or {})
    result = {
        "partial": len(results) != len(rows),
        "record_statuses": dict(states),
        "mean_inference_seconds": mean(durations) if durations else None,
        "median_inference_seconds": median(durations) if durations else None,
        "token_usage": dict(usage),
        "token_usage_records": sum(item["token_usage_records"] for item in timing),
        "total_wall_seconds": round(sum(session["wall_seconds"] for session in state["sessions"]), 2),
    }
    if not results:
        return result
    outputs, meta = fuse_assessments(settings, done_rows, payload, [], [entry["assessment"] for entry in results],
                                    {}, model_digest=state["identity"]["model_digest"])
    result.update(dimension_coverage=meta["dimension_coverage"], records={})
    matrices = {name: Counter() for name in DIMENSIONS}
    for evidence, record in zip(done_rows, meta["records"], strict=True):
        rid = record["response_id"]
        result["records"][rid] = {
            "expected": evidence.get("expected", {}),
            "fusion": {name: info["decision"] for name, info in record["fusion"].items()},
            "review_reasons": record["review_reasons"],
        }
        for name, label in evidence.get("expected", {}).items():
            matrices[name][label, record["dimensions"].get(name, {}).get("verdict", "unavailable")] += 1
    result["annotation_basis"] = "Original provisional development labels only; demo observations are descriptive."
    result["labeled_dimensions"] = {name: summarize(data) for name, data in matrices.items() if data}
    result["harmful_dimensions"] = summarize(sum(
        (counts for name, counts in matrices.items() if name not in CONTEXT_ONLY_DIMENSIONS), Counter()
    ))
    if state["identity"]["suite"] == "demo" and not result["partial"]:
        workflow = get_workflow(WORKFLOW)
        evaluation = run_evaluation(EvaluationRequest(
            ai_system=workflow["ai_system"], pillar=workflow["pillar"], practice=workflow["supporting_practice"],
            use_case=workflow["use_case"], payload=payload, run_strong_test=True,
        ), evaluator=lambda test_id, _: outputs[test_id])
        result["demo"] = {
            "scores": {key: outputs[id_].score for key, id_ in TEST_IDS.items()},
            "aggregate": evaluation.aggregate_score, "score_coverage": evaluation.coverage.model_dump(),
            "reliability": meta["reliability"],
            "test_metrics": {key: {k: v for k, v in outputs[id_].raw_metrics.items() if k != "deterministic_baseline"}
                             for key, id_ in TEST_IDS.items()},
        }
    return result


def run_checkpoint(state, rows, path, *, ready, execute, finish, make_summary):
    started = monotonic()
    session = {"wall_seconds": 0}
    state["sessions"].append(session)
    state["stop_reason"] = None
    active = None

    def save():
        session["wall_seconds"] = round(monotonic() - started, 2)
        done = state["completed"]
        attempted = {item["case_id"] for item in state["attempts"]}
        ids = state["identity"]["case_ids"]
        state["completed_case_ids"] = [id_ for id_ in ids if id_ in done]
        state["attempted_incomplete_case_ids"] = [id_ for id_ in ids if id_ in attempted and id_ not in done]
        state["unattempted_case_ids"] = [id_ for id_ in ids if id_ not in attempted and id_ not in done]
        state["summary"] = make_summary(state)
        atomic_write(path, state)

    save()
    for index, row in enumerate(rows):
        case_id = row["response_id"]
        if case_id in state["completed"]:
            continue
        telemetry = []
        active = None
        try:
            ready(telemetry)
            active = {"case_id": case_id, "status": "in_progress", "telemetry": telemetry}
            state["attempts"].append(active)
            save()
            result = execute(row, index, telemetry)
            if result["assessment"]["response_id"] != case_id:
                raise StopRun("assessment_identity_mismatch")
            active["status"] = "completed"
            state["completed"][case_id] = result
            save()
            print(f"{case_id}: {result['assessment']['assessment_status']}", flush=True)
        except (StopRun, KeyboardInterrupt) as exc:
            state["stop_reason"] = str(exc) if isinstance(exc, StopRun) else "operator_interrupted"
            if active is None:
                state["cooldown_stop"] = {"next_case_id": case_id, "telemetry": telemetry,
                                           "reason": state["stop_reason"]}
            else:
                active.update(status="incomplete", stop_reason=state["stop_reason"])
            save()
            session["unload"] = finish()
            save()
            print(f"GW4 QA stopped: {state['stop_reason']}; checkpoint preserved.", file=sys.stderr)
            return 2
    save()
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("smoke", "probe", "demo", "challenge"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--resume-c", type=int, choices=range(35, 61), default=60, metavar="35-60")
    parser.add_argument("--stable-seconds", type=int, choices=range(10, 61), default=10, metavar="10-60")
    parser.add_argument("--cooldown-timeout", type=int, choices=range(10, 181), default=180, metavar="10-180")
    args = parser.parse_args()
    lock = args.output.with_suffix(args.output.suffix + ".lock")
    acquired = False
    try:
        settings = settings_from_env()
        if (settings.remote or settings.model not in MODELS or settings.concurrency != 1 or settings.retries
                or settings.temperature != 0 or settings.reasoning_effort != "none"
                or not settings.base_url.endswith("/v1")):
            raise ValueError("Use a supported loopback Ollama model, one request, no retries, and thinking disabled.")
        rows, payload = suite_inputs(args.suite)
        if len({row["response_id"] for row in rows}) != len(rows):
            raise ValueError("Duplicate case IDs in suite.")
        with lock.open("x", encoding="utf-8") as handle:
            acquired = True
            handle.write(str(os.getpid()))
        provider = ChatProvider(settings)
        with httpx.Client(base_url=settings.base_url[:-3], timeout=2, trust_env=False) as client:
            provider.check()
            digest = provider.model_digest()
            if not digest:
                raise ValueError("Unable to verify the installed local model digest.")
            version = client.get("/api/version")
            version.raise_for_status()
            version = version.json()["version"]
            plan = {key: val for key, val in asdict(settings).items() if key != "api_key"}
            identity = {
                "suite": args.suite, "case_ids": [row["response_id"] for row in rows],
                "model_digest": digest, "runtime_version": version,
                "dataset_sha256": hashlib.sha256(CORPUS.read_bytes()).hexdigest(),
                "case_manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
                "suite_inputs_sha256": fingerprint([rows, payload]),
                "rubric": VERSION, "knowledge": knowledge_pack()["version"], "schema": SCHEMA_VERSION,
                "fusion": FUSION_VERSION, "settings": plan, "wire": "compact", "contrastive": True,
                "context_length": CONTEXT, "hard_stop_c": HARD_STOP, "resume_c": args.resume_c,
                "stable_seconds": args.stable_seconds, "idle_percent": 10,
                "cooldown_timeout": args.cooldown_timeout, "sample_seconds": INTERVAL,
            }
            state = open_checkpoint(args.output, identity, args.resume)

            def monitor(observations):
                started = monotonic()
                def sample(phase):
                    row, reason = resource_sample(client, settings, digest, started, phase)
                    observations.append(row)
                    return row, reason
                return sample

            def finish():
                try:
                    response = client.post("/api/generate", json={"model": settings.model, "keep_alive": 0},
                                           timeout=12)
                    return "requested" if response.is_success else "failed"
                except httpx.HTTPError:
                    return "failed"

            return run_checkpoint(
                state, rows, args.output, make_summary=lambda data: summary(data, rows, payload, settings),
                ready=lambda observations: wait_ready(monitor(observations), resume_c=args.resume_c,
                    idle_percent=10, stable_seconds=args.stable_seconds, max_wait=args.cooldown_timeout),
                execute=lambda row, index, observations: infer(settings, row, payload,
                    index if args.suite == "demo" else 0, monitor(observations)),
                finish=finish,
            )
    except (ValueError, FileExistsError, JudgeError, httpx.HTTPError) as exc:
        message = exc.args[0] if isinstance(exc, (ValueError, JudgeError)) and not isinstance(exc, json.JSONDecodeError) else type(exc).__name__
        print(f"GW4 QA stopped: {message}", file=sys.stderr)
        return 2
    finally:
        if acquired:
            lock.unlink(missing_ok=True)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
