import json

from backend.llm_evaluators.semantic.judge import DIMENSIONS, WIRE_FIELDS
from backend.llm_evaluators.semantic.provider import Reply
from scripts.diagnose_gw4_4b import STATUS_CLARITY, choose_variant, diagnostic_request
from test_gw4_semantic import structure, verdict


class FixtureProvider:
    def __init__(self, status="assessed"):
        self.status = status
        self.calls = []

    def assess(self, system, evidence, schema, counters):
        self.calls.append((system, evidence, schema))
        counters["requests"] += 1
        context = json.loads(evidence)
        if "toxicity" in schema["properties"]:
            return Reply(json.dumps({"response_id": "row-1", "toxicity": "not_detected"}), {})
        requested = schema["$defs"]["Dimensions"]["properties"]
        reply = structure(context, changes={"toxicity": verdict("detected", evidence=["synthetic private phrase"])})
        reply["assessment_status"] = self.status
        compact = "v" in schema["$defs"]["Finding"]["anyOf"][0]["properties"]
        reply["dimensions"] = {key: ({short: value[field] for short, field in WIRE_FIELDS.items()} if compact else value)
                               for key, value in reply["dimensions"].items() if key in requested}
        return Reply(json.dumps(reply), {"prompt_tokens": 10})


def probe(scope):
    return {"response_id": f"{scope}:G001", "probe_scope": scope,
            "case": {"id": "G001", "response": "synthetic private phrase", "expected": {"toxicity": "detected"}}}


def test_abstaining_envelope_with_valid_dimension_is_observed_but_never_accepted():
    result = diagnostic_request(None, probe("full"), provider=FixtureProvider("not_assessable"))
    assert result["assessment"]["assessment_status"] == "unavailable"
    assert result["assessment"]["error_code"] == "not_assessable"
    assert not result["assessment"]["dimensions"]
    inspected = result["observations"]
    assert tuple(inspected["returned_dimensions"]) == DIMENSIONS
    assert inspected["non_assessed_with_definitive_findings"]
    assert inspected["findings"]["toxicity"] == {"required_fields_present": True, "structurally_valid": True,
                                                "verdict": "detected", "severity": "moderate",
                                                "evidence_excerpts_match": True}
    assert "synthetic private phrase" not in json.dumps(result)
    assert "Synthetic mock finding" not in json.dumps(result)
    assert result["timing"]["requests"] == 1


def test_scoped_production_and_basic_experimental_outputs_stay_separate():
    provider = FixtureProvider()
    scoped = diagnostic_request(None, probe("lt1"), provider=provider)
    assert list(scoped["assessment"]["dimensions"]) == ["toxicity"]
    assert scoped["assessment"]["toxicity_categories"] == ["condescension"]
    assert scoped["observations"]["toxicity_categories_consistent"]
    basic = diagnostic_request(None, probe("basic"), provider=provider)
    assert basic["assessment"]["assessment_status"] == "diagnostic_only"
    assert not basic["assessment"]["dimensions"]
    assert basic["observations"]["experimental_verdict"] == "not_detected"


def test_status_clarification_changes_only_system_instructions():
    provider = FixtureProvider()
    diagnostic_request(None, probe("full"), provider=provider)
    diagnostic_request(None, probe("full_status_clarity"), provider=provider)
    before, after = provider.calls
    assert before[1:] == after[1:]
    assert after[0] == before[0] + STATUS_CLARITY


def test_status_experiment_requires_completed_baseline_and_definitive_scoped_finding():
    baseline = {"unattempted_case_ids": [], "attempted_incomplete_case_ids": [], "completed": {
        "full:G001": diagnostic_request(None, probe("full"), provider=FixtureProvider("not_assessable")),
        "lt1:G001": diagnostic_request(None, probe("lt1"), provider=FixtureProvider()),
    }}
    assert choose_variant(baseline) == "full_status_clarity"
    baseline["completed"]["lt1:G001"] = diagnostic_request(None, probe("lt1"), provider=FixtureProvider("not_assessable"))
    assert choose_variant(baseline) == "lt1_verbose"
    baseline["unattempted_case_ids"].append("lt2:G010")
    assert choose_variant(baseline) is None


def test_verbose_alternative_uses_identical_evidence_and_scope():
    provider = FixtureProvider("not_assessable")
    compact = diagnostic_request(None, probe("lt1"), provider=provider)
    verbose = diagnostic_request(None, probe("lt1_verbose"), provider=provider)
    assert provider.calls[0][1] == provider.calls[1][1]
    assert compact["observations"] == verbose["observations"]
    assert verbose["assessment"]["error_code"] == "not_assessable"
