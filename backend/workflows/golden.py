from __future__ import annotations

from typing import Any

from backend.benchmark_engine.distributions import benchmark_for_workflow
from backend.diagnostics_engine.pipeline import run_evaluation
from backend.evaluations.replay_store import write_replay
from backend.registries.loader import registry_items
from backend.report_generation.reports import generate_report
from backend.schemas.models import EvaluationRequest
from backend.synthetic_data.generators import (
    fairness_sensitive_samples,
    noisy_ocr_documents,
    support_policy_reference,
    support_safety_records,
    synthetic_fraud_attacks,
    synthetic_repayment_drift,
)
from backend.workflows.evidence import validate_workflow_evidence


def list_workflows() -> list[dict[str, Any]]:
    return registry_items("workflow_registry.json", "workflows")


def get_workflow(workflow_id: str) -> dict[str, Any]:
    for workflow in list_workflows():
        if workflow["id"] == workflow_id:
            return workflow
    raise KeyError(f"Unknown workflow: {workflow_id}")


def demo_payload_for(workflow_id: str) -> dict[str, Any]:
    if workflow_id == "fraud_adversarial_testing":
        rows = synthetic_fraud_attacks()
        return {"records": rows, "predictions": [row["prediction"] for row in rows]}
    if workflow_id in {"credit_bias_mitigation", "loan_approval_counterfactual_fairness"}:
        records, decisions = fairness_sensitive_samples()
        return {"records": records, "decisions": decisions}
    if workflow_id == "support_llm_harmful_output":
        return {"records": support_safety_records(), **support_policy_reference()}
    if workflow_id == "default_residual_drift":
        predictions, actuals, records = synthetic_repayment_drift()
        return {"records": records, "predictions": predictions, "actuals": actuals}
    if workflow_id == "kyc_outlier_diagnostics":
        return {"records": noisy_ocr_documents()}
    raise KeyError(f"No demo payload registered for workflow: {workflow_id}")


def run_workflow(
    workflow_id: str,
    payload: dict[str, Any] | None = None,
    *,
    evidence_mode: str | None = None,
    selected_test_ids: list[str] | None = None,
    evaluation_method: str = "deterministic",
    remote_consent: bool = False,
) -> dict[str, Any]:
    workflow = get_workflow(workflow_id)
    effective_mode = evidence_mode or ("demo" if payload is None else "manual")
    if effective_mode not in {"demo", "manual", "upload"}:
        raise ValueError(f"Unsupported evidence mode: {effective_mode}")
    synthetic = effective_mode == "demo" and payload is None
    hybrid = evaluation_method == "hybrid"
    if hybrid and effective_mode == "demo" and not synthetic:
        raise ValueError("Hybrid demo cannot accept custom evidence. Use manual or upload mode.")
    final_payload = demo_payload_for(workflow_id) if synthetic else (payload or {})
    validation = validate_workflow_evidence(
        workflow_id, final_payload, selected_test_ids, evaluation_method=evaluation_method,
    )
    if not validation["can_run"]:
        messages = "; ".join(issue["message"] for issue in validation["issues"] if issue["fatal"])
        raise ValueError(messages or "Evidence cannot be evaluated.")
    final_payload = validation["normalized_payload"]
    request = EvaluationRequest(
        ai_system=workflow["ai_system"],
        pillar=workflow["pillar"],
        practice=workflow["supporting_practice"],
        use_case=workflow["use_case"],
        payload=final_payload,
        run_strong_test=True,
        selected_test_ids=selected_test_ids or [],
    )
    semantic = None
    if hybrid:
        from backend.llm_evaluators.semantic.fusion import run_hybrid, semantic_records
        from backend.llm_evaluators.semantic.provider import ChatProvider, settings_from_env

        settings = settings_from_env()
        if settings.remote and not synthetic and remote_consent is not True:
            raise ValueError("Confirm external model processing before submitting manual or uploaded evidence.")
        rows = semantic_records(final_payload, settings.max_records)
        provider = ChatProvider(settings)
        results, semantic = run_hybrid(
            provider, rows, final_payload, selected_test_ids or [], model_digest=provider.model_digest(),
        )
        semantic["excluded_empty_response_records"] = len(final_payload["records"]) - len(rows)
        evaluation = run_evaluation(request, evaluator=lambda test_id, _: results[test_id])
        evaluation.benchmark_indicator["eligible"] = False
        evaluation.benchmark_indicator["reason"] = "Hybrid and deterministic measurements are not interchangeable."
    else:
        evaluation = run_evaluation(request)
    complete_workflow = evaluation.coverage.selected_test_count == 4
    benchmark = benchmark_for_workflow(
        workflow_id, evaluation.aggregate_score, complete_workflow=complete_workflow, evaluation_method=evaluation_method,
    )
    if hybrid:
        scope = (
            f"Hybrid Semantic ({semantic['status']}); AIHC baseline rubric. "
            f"Reliability: {semantic['reliability']['status']}. "
            "Organization-specific policy and product facts apply only where supplied and applicable. "
            "Not independent fact verification or certification."
        )
        if semantic["organization_policy_context"] == "not_assessed":
            scope += " Organization-specific policy compliance not assessed."
        if semantic["product_fact_context"] == "unavailable":
            scope += " Product-specific factual verification unavailable."
    else:
        scope = (
            "Synthetic demo evidence and deterministic MVP evaluators; not a certification."
            if synthetic else "User-provided evidence processed ephemerally by deterministic MVP evaluators; not a certification."
        )
    report = generate_report(
        evaluation,
        company_name="Demo Lendingtech Startup" if synthetic else "Lendingtech User Evidence",
        assurance_scope=scope,
    )
    if synthetic and not hybrid:
        replay = {
            **write_replay(
                workflow_id,
                {
                    "workflow": workflow,
                    "inputs": final_payload,
                    "perturbations": workflow["orchestration_logic"],
                    "evaluator_decisions": [output.insight for output in evaluation.outputs],
                    "scores": evaluation,
                    "recommendations": report.recommended_next_steps,
                    "benchmark_outputs": benchmark,
                    "report": report,
                },
            ),
            "persisted": True,
            "reason": "Deterministic demo evidence is replayable.",
        }
    else:
        replay = {
            "replay_id": None,
            "path": None,
            "persisted": False,
            "reason": (
                "Hybrid results are not persisted or represented as deterministic replays."
                if hybrid else "Replay persistence is disabled for supplied evidence to avoid storing raw customer data."
            ),
        }
    return {
        "workflow": workflow,
        "evidence_mode": effective_mode,
        "validation": validation,
        "evaluation": evaluation,
        "benchmark": benchmark,
        "report": report,
        "replay": replay,
        "evaluation_method": evaluation_method,
        **({"semantic": semantic} if semantic is not None else {}),
    }
