from __future__ import annotations

from typing import List, Literal, Optional, Protocol

from pydantic import BaseModel, ConfigDict, Field


class ActiveModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActivePerceptionTask(ActiveModel):
    candidate_id: str
    asset_id: str
    evidence_refs: List[str]
    max_evidence_items: int = Field(default=8, gt=0)


class ActivePerceptionDecision(ActiveModel):
    action: Literal["stop", "request_more", "abstain"]
    confidence: float = Field(ge=0, le=1)
    judgment: Optional[str] = None
    rationale: Optional[str] = None
    viewport_request: Optional[dict] = None


class ActivePerceptionResult(ActiveModel):
    status: Literal["INFERRED", "UNKNOWN", "UNAVAILABLE"]
    action: Literal["stop", "request_more", "abstain"]
    iterations: int
    evidence_refs: List[str]
    confidence: Optional[float] = None
    judgment: Optional[str] = None
    rationale: Optional[str] = None


class ActiveProvider(Protocol):
    name: str

    def analyze(self, task: ActivePerceptionTask, evidence: List[str]) -> ActivePerceptionDecision:
        ...


def run_active_perception(
    provider: Optional[ActiveProvider],
    task: ActivePerceptionTask,
    viewport_builder,
    max_iterations: int = 3,
    min_improvement: float = 0.05,
) -> ActivePerceptionResult:
    if provider is None:
        return ActivePerceptionResult(
            status="UNAVAILABLE",
            action="abstain",
            iterations=0,
            evidence_refs=task.evidence_refs,
            rationale="No VLM provider is configured",
        )
    evidence = list(task.evidence_refs)
    previous_confidence = 0.0
    for iteration in range(1, max_iterations + 1):
        decision = provider.analyze(task, evidence)
        if decision.action == "stop":
            return ActivePerceptionResult(
                status="INFERRED",
                action="stop",
                iterations=iteration,
                evidence_refs=evidence,
                confidence=decision.confidence,
                judgment=decision.judgment,
                rationale=decision.rationale,
            )
        if decision.action == "abstain":
            return ActivePerceptionResult(
                status="UNKNOWN",
                action="abstain",
                iterations=iteration,
                evidence_refs=evidence,
                confidence=decision.confidence,
                rationale=decision.rationale,
            )
        if iteration > 1 and decision.confidence - previous_confidence < min_improvement:
            return ActivePerceptionResult(
                status="UNKNOWN",
                action="abstain",
                iterations=iteration,
                evidence_refs=evidence,
                confidence=decision.confidence,
                rationale="Additional views did not provide sufficient marginal improvement",
            )
        if iteration == max_iterations or len(evidence) >= task.max_evidence_items:
            return ActivePerceptionResult(
                status="UNKNOWN",
                action="abstain",
                iterations=iteration,
                evidence_refs=evidence,
                confidence=decision.confidence,
                rationale="Active perception budget exhausted",
            )
        new_evidence = list(viewport_builder(decision.viewport_request or {}))
        if not new_evidence:
            return ActivePerceptionResult(
                status="UNKNOWN",
                action="abstain",
                iterations=iteration,
                evidence_refs=evidence,
                confidence=decision.confidence,
                rationale="No additional evidence is available",
            )
        evidence.extend(new_evidence)
        previous_confidence = decision.confidence
    raise AssertionError("unreachable active perception state")
