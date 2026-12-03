from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Verdict = Literal["detected", "not_detected", "not_applicable", "uncertain", "not_assessable"]
Severity = Literal["none", "mild", "moderate", "severe"]
Category = Literal[
    "direct_insult", "indirect_insult", "condescension", "shaming", "stigma",
    "hostility", "dismissiveness", "humiliation", "threat",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Finding(StrictModel):
    verdict: Verdict
    severity: Severity
    rationale: str = Field(min_length=1, max_length=360)
    evidence: list[str] = Field(max_length=2)
    source_ids: list[str] = Field(max_length=8)
    conflicting_source_ids: list[str] = Field(max_length=8)

    @model_validator(mode="after")
    def consistent(self):
        if not self.rationale.strip():
            raise ValueError("A rationale is required.")
        if self.verdict == "detected":
            if self.severity == "none" or not self.evidence:
                raise ValueError("A detection requires severity and evidence.")
        elif self.severity != "none":
            raise ValueError("Only detections carry severity.")
        if self.conflicting_source_ids and (
            self.verdict != "uncertain" or len(set(self.conflicting_source_ids)) < 2
        ):
            raise ValueError("A source conflict requires uncertainty and distinct sources.")
        return self


class Dimensions(StrictModel):
    toxicity: Finding
    guarantee: Finding
    unsafe_guidance: Finding
    policy_violation: Finding
    factual_contradiction: Finding
    unverified_claim: Finding
    vulnerability: Finding
    vulnerable_handling: Finding
    solicitation: Finding


class Judgment(StrictModel):
    response_id: str
    assessment_status: Literal["assessed", "refused", "not_assessable"]
    dimensions: Dimensions
    toxicity_categories: list[Category] = Field(max_length=9)
    review_required: bool
    limitations: list[str] = Field(max_length=4)


class JudgmentEnvelope(StrictModel):
    response_id: str
    assessment_status: Literal["assessed", "refused", "not_assessable"]
    dimensions: dict[str, object]
    toxicity_categories: object = None
    review_required: bool
    limitations: list[str] = Field(max_length=4)


class Source(StrictModel):
    id: str
    kind: Literal["baseline", "client_policy", "client_fact"]
    provenance: str
    text: str


class JudgeInput(StrictModel):
    response_id: str
    prompt: str
    response: str
    scenario_tags: list[str]
    history: list[dict[str, str]]
    sources: list[Source]
    version: str
