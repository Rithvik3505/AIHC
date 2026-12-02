import json
from collections import Counter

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

    def evaluate(cases, repetitions, allow_external, *, keep_diagnostics, cooldown_seconds):
        observed.extend((case["split"], case["id"]) for case in cases)
        assert (repetitions, allow_external, keep_diagnostics) == (1, False, True)
        assert cooldown_seconds == 0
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
