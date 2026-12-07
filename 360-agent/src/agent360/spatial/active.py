from __future__ import annotations

from typing import List, Literal, Optional, Protocol, Sequence

from pydantic import BaseModel, ConfigDict, Field

from uep.vlm import CloudConsent, ModelCallBudget


class ActiveModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActivePerceptionTask(ActiveModel):
    candidate_id: str
    asset_id: str
    evidence_refs: List[str]
    evidence_kind: Literal["frames", "audio", "original_video", "metadata"] = "frames"
    requires_cloud: bool = False
    max_evidence_items: int = Field(default=8, gt=0)


class ActivePerceptionDecision(ActiveModel):
    action: Literal["stop", "request_more", "abstain"]
    confidence: float = Field(ge=0, le=1)
    judgment: Optional[str] = None
    rationale: Optional[str] = None
    viewport_request: Optional[dict] = None


class ActivePerceptionResult(ActiveModel):
    status: Literal["INFERRED", "UNKNOWN", "UNAVAILABLE", "BLOCKED"]
    action: Literal["stop", "request_more", "abstain"]
    iterations: int
    evidence_refs: List[str]
    confidence: Optional[float] = None
    judgment: Optional[str] = None
    rationale: Optional[str] = None


class ActiveProvider(Protocol):
    name: str
    execution_location: Literal["local", "cloud"]

    def analyze(self, task: ActivePerceptionTask, evidence: Sequence[str]) -> ActivePerceptionDecision:
        ...


def run_active_perception(
    provider: Optional[ActiveProvider],
    task: ActivePerceptionTask,
    viewport_builder,
    max_iterations: int = 3,
    min_improvement: float = 0.05,
    model_call_budget: Optional[ModelCallBudget] = None,
    cloud_authorized: bool = False,
    cloud_consent: Optional[CloudConsent] = None,
) -> ActivePerceptionResult:
    evidence = list(dict.fromkeys(task.evidence_refs))[: task.max_evidence_items]
    if provider is None:
        return ActivePerceptionResult(
            status="UNAVAILABLE",
            action="abstain",
            iterations=0,
            evidence_refs=evidence,
            rationale="No VLM provider is configured",
        )
    execution_location = getattr(provider, "execution_location", "cloud")
    if execution_location not in ("local", "cloud"):
        execution_location = "cloud"
    cloud_denied = execution_location == "cloud" and (
        not cloud_authorized
        or (cloud_consent is not None and not cloud_consent.allows(task))
    )
    if cloud_denied:
        return ActivePerceptionResult(
            status="BLOCKED",
            action="abstain",
            iterations=0,
            evidence_refs=evidence,
            rationale="Cloud VLM was not authorized for this task and evidence type",
        )
    previous_confidence = 0.0
    for iteration in range(1, max_iterations + 1):
        if model_call_budget is not None and not model_call_budget.try_acquire():
            return ActivePerceptionResult(
                status="BLOCKED",
                action="abstain",
                iterations=iteration - 1,
                evidence_refs=evidence,
                rationale=f"Model call budget exhausted: {model_call_budget.max_calls}",
            )
        provider_task = task.model_copy(update={"evidence_refs": list(evidence)})
        decision = provider.analyze(provider_task, tuple(evidence))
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
        new_evidence = viewport_builder(decision.viewport_request or {})
        known_refs = set(evidence)
        additional_evidence = []
        for evidence_ref in new_evidence:
            if evidence_ref in known_refs:
                continue
            known_refs.add(evidence_ref)
            additional_evidence.append(evidence_ref)
            if len(evidence) + len(additional_evidence) == task.max_evidence_items:
                break
        if not additional_evidence:
            return ActivePerceptionResult(
                status="UNKNOWN",
                action="abstain",
                iterations=iteration,
                evidence_refs=evidence,
                confidence=decision.confidence,
                rationale="No additional evidence is available",
            )
        evidence.extend(additional_evidence)
        previous_confidence = decision.confidence
    raise AssertionError("unreachable active perception state")
