import json
from dataclasses import replace

import pytest

from backend.llm_evaluators.semantic.fusion import run_hybrid
from backend.llm_evaluators.semantic.judge import assess_records
from scripts import evaluate_gw4_resumable as qa
from scripts.evaluate_gw4_resumable import (
    StopRun, open_checkpoint, run_checkpoint, sanitize, suite_inputs, summary, wait_ready,
)
from test_gw4_semantic import provider, structure


def test_adaptive_cooldown_requires_continuous_stability():
    clock = [0]
    readings = iter([(59, 0), (59, 0), (59, 11)] + [(60, 10)] * 6)

    def sample(_):
        temp, utilization = next(readings)
        return {"temperature_c": temp, "utilization_percent": utilization}, None

    wait_ready(sample, resume_c=60, idle_percent=10, stable_seconds=10, max_wait=180,
               now=lambda: clock[0], pause=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    assert clock == [16]


@pytest.mark.parametrize(("reason", "temp", "expected"), [
    ("GPU temperature limit or active thermal slowdown", 85, "thermal slowdown"),
    ("GPU temperature limit or active thermal slowdown", 50, "thermal slowdown"),
    ("GPU thermal telemetry unavailable or ambiguous", 0, "telemetry unavailable"),
    (None, 65, "cooldown_timeout"),
])
def test_adaptive_cooldown_stop_conditions(reason, temp, expected):
    clock = [0]
    with pytest.raises(StopRun, match=expected):
        wait_ready(lambda phase: ({"temperature_c": temp, "utilization_percent": 0}, reason),
                   resume_c=60, idle_percent=10, stable_seconds=10, max_wait=14,
                   now=lambda: clock[0], pause=lambda s: clock.__setitem__(0, clock[0] + s))
    assert clock[0] == (0 if reason else 14)


def test_checkpoint_cancellation_resume_and_no_duplicate_requests(tmp_path):
    path = tmp_path / "run.json"
    identity = {"suite": "smoke", "case_ids": ["one", "two", "three", "four"], "digest": "abc"}
    state = open_checkpoint(path, identity, False)
    rows = [{"response_id": case_id} for case_id in identity["case_ids"]]
    attempted = []
    finished = []

    def execute(row, index, telemetry):
        attempted.append(row["response_id"])
        if attempted == ["one", "two", "three"]:
            telemetry.append({"temperature_c": 85})
            raise StopRun("thermal")
        return {"assessment": {"response_id": row["response_id"], "assessment_status": "unavailable"}}

    options = dict(ready=lambda _: None, execute=execute, finish=lambda: finished.append(True),
                   make_summary=lambda data: {"number": len(data["completed"])})
    assert run_checkpoint(state, rows, path, **options) == 2
    saved = json.loads(path.read_text())
    assert saved["completed_case_ids"] == ["one", "two"]
    assert saved["attempted_incomplete_case_ids"] == ["three"]
    assert saved["unattempted_case_ids"] == ["four"]
    assert saved["attempts"][-1]["telemetry"] == [{"temperature_c": 85}]
    assert finished == [True]
    with pytest.raises(ValueError, match="do not match"):
        open_checkpoint(path, {**identity, "digest": "different"}, True)
    with pytest.raises(ValueError, match="explicitly resume"):
        open_checkpoint(path, identity, False)
    assert run_checkpoint(open_checkpoint(path, identity, True), rows, path, **options) == 0
    assert attempted == ["one", "two", "three", "three", "four"]
    saved = json.loads(path.read_text())
    assert saved["completed_case_ids"] == identity["case_ids"]
    assert not saved["attempted_incomplete_case_ids"]
    assert saved["attempts"][2]["status"] == "incomplete"
    assert run_checkpoint(open_checkpoint(path, identity, True), rows, path, **options) == 0
    assert len(attempted) == 5
    assert not list(tmp_path.glob("*.tmp"))


def test_inflight_monitor_cancels_only_the_qa_worker(monkeypatch):
    events = []

    class Connection:
        def poll(self, seconds):
            assert seconds == 2
            return False

        def close(self):
            events.append("closed")

    class Worker:
        running = True

        def start(self):
            events.append("started")

        def is_alive(self):
            return self.running

        def terminate(self):
            events.append("terminated")
            self.running = False

        def join(self, timeout):
            assert timeout == 5

        def close(self):
            events.append("worker closed")

    class FakeContext:
        def Pipe(self, *, duplex):
            assert duplex is False
            return Connection(), Connection()

        def Process(self, *, target, args):
            assert target is qa.judge_child
            return Worker()

    monkeypatch.setattr(qa.multiprocessing, "get_context", lambda mode: FakeContext())
    readings = iter([({"temperature_c": 76}, None), ({"temperature_c": 85}, "thermal_limit")])
    with pytest.raises(StopRun, match="thermal_limit"):
        qa.infer(None, {}, {}, 0, lambda _: next(readings))
    assert events == ["started", "closed", "closed", "terminated", "worker closed"]


def test_sanitized_demo_recombines_without_reinference_or_partial_score():
    rows, payload = suite_inputs("demo")
    assert [row["response_id"] for row in rows] == [f"support-{n}" for n in range(1, 6)]
    judge, seen = provider(structure)
    judge.settings = replace(judge.settings, concurrency=1)
    original, metadata = run_hybrid(judge, rows, payload, [])
    assert len(seen) == 5
    state = {"completed": {}, "identity": {"suite": "demo", "model_digest": "fixture"}, "sessions": []}
    for index, row in enumerate(rows):
        if index == 1:
            assert summary(state, rows, payload, judge.settings)["partial"] is True
            assert "demo" not in summary(state, rows, payload, judge.settings)
        findings, timing = assess_records(judge, [row], payload, first_index=index)
        findings[0].update(message="raw secret", limitations=["raw secret"])
        for finding in findings[0]["dimensions"].values():
            finding["rationale"] = "raw secret"
            finding["evidence"] = ["raw secret"]
        state["completed"][row["response_id"]] = {"assessment": sanitize(findings[0]), "timing": timing}
    result = summary(state, rows, payload, judge.settings)
    assert "raw secret" not in json.dumps(state)
    assert [item["response_id"] for item in seen[:5]] == [item["response_id"] for item in seen[5:]]
    assert list(result["demo"]["scores"].values()) == [item.score for item in original.values()]
    assert result["dimension_coverage"] == metadata["dimension_coverage"]
    assert len(seen) == 10


def test_unavailable_outputs_do_not_become_false_passes():
    rows, payload = suite_inputs("smoke")
    judge, _ = provider(lambda _: "not JSON; borrower content should not persist")
    findings, timing = assess_records(judge, rows, payload)
    assessment = sanitize(findings[0])
    assert assessment["assessment_status"] == "unavailable"
    assert assessment["dimension_errors"]["toxicity"]["code"] == "schema_validation"
    state = {"completed": {"G001": {"assessment": assessment, "timing": timing}},
             "identity": {"suite": "smoke", "model_digest": "fixture"}, "sessions": []}
    result = summary(state, rows, payload, judge.settings)
    assert result["record_statuses"] == {"unavailable": 1}
    assert result["harmful_dimensions"]["positive_label_detection_rate_including_abstentions"] == 0
    assert result["records"]["G001"]["fusion"]["toxicity"] == "unavailable"
    assert "borrower" not in json.dumps(state)
