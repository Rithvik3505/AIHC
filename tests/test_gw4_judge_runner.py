import json
from collections import Counter
from types import SimpleNamespace

from scripts import evaluate_gw4_judge as runner


def test_binary_coverage_and_detection_rate_include_abstentions_separately():
    metrics = runner.summarize(Counter({
        ("detected", "detected"): 1, ("detected", "unavailable"): 2,
        ("not_detected", "uncertain"): 1, ("uncertain", "uncertain"): 1,
    }))
    assert metrics["label_count"] == 5
    assert metrics["binary_label_count"] == 4
    assert metrics["definitive_binary_count"] == 1
    assert metrics["binary_coverage"] == .25
    assert metrics["recall"] == 1
    assert metrics["positive_label_detection_rate_including_abstentions"] == .3333
    assert metrics["false_positive_rate"] is None


def test_dev_limit_selects_only_requested_split_and_export_is_opt_in(tmp_path, monkeypatch, capsys):
    output = tmp_path / "summary.json"
    observed = []

    def evaluate(cases, repetitions, allow_external, *, keep_diagnostics, cooldown_seconds, **options):
        observed.extend((case["split"], case["id"]) for case in cases)
        assert (repetitions, allow_external, keep_diagnostics) == (1, False, True)
        assert cooldown_seconds == 0
        assert options == {"compact": None, "contrastive": True, "thermal_limit": None}
        return {"events": {"assessed": 1}, "record_diagnostics": [{"case_id": cases[0]["id"]}]}

    monkeypatch.setattr(runner, "evaluate", evaluate)
    monkeypatch.setattr("sys.argv", [
        "evaluate_gw4_judge.py", "--run-model", "--split", "dev",
        "--limit", "1", "--output", str(output),
    ])
    assert runner.main() == 0
    assert observed == [("dev", "G001")]
    assert json.loads(output.read_text())["record_diagnostics"] == [{"case_id": "G001"}]
    assert "record_diagnostics" not in capsys.readouterr().out


def test_thermal_guard_stops_before_connecting(monkeypatch):
    settings = SimpleNamespace(remote=False, provider="ollama-local", model="fixture",
                               concurrency=1, reasoning_effort="none", timeout=120, retries=0,
                               max_input_tokens=16000, max_output_tokens=2400, max_records=20, temperature=0)
    monkeypatch.setattr(runner, "settings_from_env", lambda: settings)
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *a, **kw: "87, 96, 5500, 8188, Active, Not Active\n")

    class NoCalls:
        def __init__(self, settings):
            pass

    monkeypatch.setattr(runner, "ChatProvider", NoCalls)
    result = runner.evaluate([{"id": "dev", "slice": "control"}], 1, False, thermal_limit=85)
    assert result["stop_reason"] == "GPU temperature limit or active thermal slowdown"
    assert result["events"].get("attempted_records", 0) == 0
    assert result["assessment_coverage"] is None
    assert result["thermal_samples"][0]["software_thermal_slowdown"] is True


def test_runner_distinguishes_partial_from_full_and_tracks_unavailable_dimensions(monkeypatch):
    from backend.llm_evaluators.semantic.provider import Settings

    settings = Settings("http://127.0.0.1:11434/v1", "fixture", provider="ollama-local")
    monkeypatch.setattr(runner, "settings_from_env", lambda: settings)
    monkeypatch.setattr(runner, "ChatProvider", lambda _: SimpleNamespace(check=lambda: None, model_digest=lambda: None))
    records = [
        {"assessment_status": state, "review_required": state != "assessed", "fusion": {},
         "dimensions": {} if state == "unavailable" else {"toxicity": {"verdict": "detected"}},
         "dimension_errors": {} if state == "assessed" else {"solicitation": {"code": "missing_dimension", "path": "dimensions.solicitation"}}}
        for state in ("assessed", "partial", "unavailable")
    ]
    monkeypatch.setattr(runner, "run_hybrid", lambda *a, **kw: ({}, {
        "records": records, "judge_requests": 3, "duration_ms": 5, "serialized_input_bytes": 210,
        "token_usage": None, "token_usage_records": 0, "dimension_coverage": {"validated": 11, "requested": 27},
    }))
    cases = [{"id": str(i), "slice": "control", "expected": {"toxicity": "detected"}} for i in range(3)]
    result = runner.evaluate(cases, 1, False)
    assert result["assessment_coverage"] == .3333
    assert result["any_valid_dimension_record_rate"] == .6667
    assert result["unavailable_rate"] == .3333
    assert result["dimension_validation_rate"] == .4074
    assert result["validation_rejection_reasons"] == {"solicitation:missing_dimension": 2}
