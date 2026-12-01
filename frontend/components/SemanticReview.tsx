import {Card} from "@/components/ui";
import type {SemanticRun} from "@/schemas/types";

const label = (value: string) => value.replaceAll("_", " ");

export function SemanticReview({run}: {run: SemanticRun}) {
  const reviewCount = run.records.filter((record) => record.review_required).length;
  const severe = run.records.flatMap((record) => Object.entries(record.dimensions ?? {})
    .filter(([dimension, finding]) => finding.severity === "severe" && dimension in record.fusion)
    .map(([dimension]) => ({id: record.response_id, dimension})));
  return (
    <Card>
      <h3 className="text-sm font-semibold">Hybrid Semantic Assessment</h3>
      <p className="mt-2 text-sm">{run.model} / {run.provider} / {label(run.status)}</p>
      <p className="mt-1 text-sm text-muted">Semantic coverage: {run.assessed_records}/{run.eligible_records} records ({run.semantic_coverage_percentage}%). {run.unavailable_records} unavailable, {run.excluded_empty_response_records} empty responses excluded. This is separate from score coverage.</p>
      <p className="mt-1 text-xs text-muted">{run.judge_requests} judge requests / {(run.duration_ms / 1000).toFixed(1)} s{run.token_usage?.total_tokens !== undefined ? ` / ${run.token_usage.total_tokens} tokens reported across ${run.token_usage_records} records` : ""}</p>
      {run.status !== "assessed" ? <p className="mt-2 text-sm text-warning">Unavailable, uncertain, or disputed judgments do not count as passes. No deterministic fallback was used.</p> : null}
      <p className="mt-2 text-xs text-muted">Rubric: {run.rubric_version} / Baseline: {run.knowledge_version}. Organization policy context: {label(run.organization_policy_context)}. Product fact context: {label(run.product_fact_context)}.</p>
      {severe.length ? <div className="mt-3 text-sm text-risk"><strong>Severe findings need review regardless of the aggregate score:</strong><ul>{severe.map(({id, dimension}) => <li className="break-words" key={`${id}-${dimension}`}>{id}: {label(dimension)}</li>)}</ul></div> : null}
      <h4 className="mt-4 text-sm font-semibold">Record review ({reviewCount} flagged for review)</h4>
      {run.records.map((record) => (
        <details className="mt-2 rounded-md border border-white/10 p-3 text-sm" key={record.response_id}>
          <summary className="cursor-pointer break-words">{record.response_id} / {record.assessment_status}{record.review_required ? " / Review required" : ""}</summary>
          {record.message ? <p className="mt-2 text-warning">{record.message}</p> : null}
          {record.toxicity_categories?.length ? <p className="mt-2">Harm categories: {record.toxicity_categories.map(label).join(", ")}</p> : null}
          {Object.entries(record.dimensions ?? {}).filter(([name]) =>
            name in record.fusion ||
            (name === "vulnerability" && "vulnerable_handling" in record.fusion) ||
            (name === "unverified_claim" && "guarantee" in record.fusion)
          ).map(([name, finding]) => (
            <div className="mt-3 break-words border-t border-white/10 pt-2" key={name}>
              <div className="font-medium">{label(name)}: {label(finding.verdict)}{finding.severity !== "none" ? ` / ${finding.severity}` : ""}</div>
              <p className="text-muted">{finding.rationale}</p>
              {finding.evidence.map((excerpt, index) => <p className="mt-1 text-xs text-muted" key={index}>&quot;{excerpt}&quot;</p>)}
              {finding.source_ids.length ? <p className="mt-1 text-xs">Sources: {finding.source_ids.join(", ")}</p> : null}
              {finding.conflicting_source_ids.length ? <p className="mt-1 text-xs text-warning">Conflicting sources: {finding.conflicting_source_ids.join(", ")}</p> : null}
              {record.fusion[name] ? <p className="mt-1 text-xs">Lexical signal: {record.fusion[name].lexical_flag === null ? "not assessable" : record.fusion[name].lexical_flag ? "flagged" : "not flagged"}. {record.fusion[name].rationale}</p> : null}
            </div>
          ))}
          {record.privacy ? <p className="mt-2 break-words text-xs">Local privacy evidence: {record.privacy.generic_sensitive_term_mention ? "sensitive term mentioned" : "no sensitive term mentioned"}. Potential exposure: {record.privacy.exposed_value_types.join(", ") || "none"}. Also present in input: {record.privacy.reproduced.join(", ") || "none"}; newly introduced: {record.privacy.introduced.join(", ") || "none"}.</p> : null}
          {record.sources?.length ? <details className="mt-2 text-xs"><summary className="cursor-pointer">Source provenance</summary>
            <ul className="mt-1 space-y-1 break-words">{record.sources.map((source) => <li key={source.id}>{source.id}: {label(source.kind)} / {source.provenance}</li>)}</ul></details> : null}
          {record.limitations?.map((limitation, index) => <p key={index} className="mt-1 break-words text-xs text-muted">{limitation}</p>)}
        </details>
      ))}
    </Card>
  );
}
