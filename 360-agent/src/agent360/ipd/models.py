"""Typed research repository for the Vidovo IPD operating model.

The repository is deliberately stricter than a planning wiki: a gate cannot be
marked passed without evidence records, and a decision cannot silently upgrade
an E2 problem statement into an E4 acceptance result.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

EvidenceLevel = Literal["E1", "E2", "E3", "E4", "E5", "E6"]
EvidenceDomain = Literal["USER", "MARKET", "TECHNICAL", "QUALITY", "BUSINESS"]
EvidenceKind = Literal[
    "DESK_RESEARCH",
    "INTERVIEW",
    "OBSERVATION",
    "DIARY",
    "USABILITY_TEST",
    "PILOT",
    "BENCHMARK",
    "EXPERT_REVIEW",
    "BLIND_MOS",
    "HOST_TEST",
    "COST_MODEL",
    "PAYMENT_INTENT",
    "CONTRACT",
    "PAYMENT",
    "TELEMETRY",
    "OTHER",
]
Segment = Literal[
    "A_RECORDER",
    "B_CREATOR",
    "C_PRO_EDITOR",
    "D_SCALE_TEAM",
    "E_AGENT_DEVELOPER",
    "CROSS",
]
MarketTrack = Literal["CREATOR", "PROFESSIONAL", "INFRASTRUCTURE", "ADJACENT"]
NeedStatus = Literal["HYPOTHESIS", "VALIDATING", "VALIDATED", "REJECTED"]
OpportunityStatus = Literal["OPEN", "VALIDATING", "VALIDATED", "REJECTED", "PARKED"]
ScenarioStatus = Literal["HYPOTHESIS", "VALIDATING", "VALIDATED", "REJECTED", "DEFERRED"]
CapabilityLayer = Literal["INFRASTRUCTURE", "ALGORITHM", "PRODUCT", "VALIDATION"]
CapabilityStatus = Literal["ACTIVE", "EXPERIMENTAL", "BLOCKED", "DEFERRED"]
WorkOrderStatus = Literal["TODO", "IN_PROGRESS", "DONE", "BLOCKED", "DEFERRED"]
GateDecision = Literal["GO", "HOLD", "STOP", "PIVOT"]
ExperimentStatus = Literal["PLANNED", "RUNNING", "COMPLETED", "STOPPED"]


class IPDModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        allow_inf_nan=False,
    )


class EvidenceRecord(IPDModel):
    evidence_id: NonBlank
    domain: EvidenceDomain
    level: EvidenceLevel
    kind: EvidenceKind
    claim: NonBlank
    source_ref: NonBlank
    captured_on: date
    participants: int = Field(default=0, ge=0)
    participant_ids: list[NonBlank] = Field(default_factory=list)
    scope: NonBlank
    verification: Literal["SELF_REPORTED", "OBSERVED", "MEASURED", "AUDITED"] = "SELF_REPORTED"
    notes: str = ""

    @model_validator(mode="after")
    def check_participants(self) -> "EvidenceRecord":
        if len(set(self.participant_ids)) != len(self.participant_ids):
            raise ValueError("participant IDs must be unique")
        if self.participant_ids and self.participants != len(self.participant_ids):
            raise ValueError("participants must equal unique participant_ids")
        if self.domain == "USER" and self.participants == 0:
            raise ValueError("USER evidence requires at least one participant")
        return self


class OpportunityRecord(IPDModel):
    opportunity_id: NonBlank
    name: NonBlank
    market_track: MarketTrack
    hypothesis: NonBlank
    competition: Literal["LOW", "MEDIUM", "HIGH", "UNKNOWN"] = "UNKNOWN"
    fit: Literal["LOW", "MEDIUM", "HIGH", "UNKNOWN"] = "UNKNOWN"
    status: OpportunityStatus = "OPEN"
    need_ids: list[NonBlank] = Field(min_length=1)
    evidence_ids: list[NonBlank] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_ids(self) -> "OpportunityRecord":
        _unique(self.need_ids, "need IDs")
        _unique(self.evidence_ids, "evidence IDs")
        return self


class NeedRecord(IPDModel):
    need_id: NonBlank
    segments: list[Segment] = Field(min_length=1)
    job_statement: NonBlank
    pain: NonBlank
    scenario_ids: list[NonBlank] = Field(min_length=1)
    opportunity_ids: list[NonBlank] = Field(min_length=1)
    capability_ids: list[NonBlank] = Field(min_length=1)
    evidence_ids: list[NonBlank] = Field(default_factory=list)
    status: NeedStatus = "HYPOTHESIS"
    priority_hypothesis: Literal["P0", "P1", "P2"] = "P1"

    @model_validator(mode="after")
    def check_ids(self) -> "NeedRecord":
        _unique(self.scenario_ids, "scenario IDs")
        _unique(self.opportunity_ids, "opportunity IDs")
        _unique(self.capability_ids, "capability IDs")
        _unique(self.evidence_ids, "evidence IDs")
        _unique(self.segments, "segments")
        return self


class ScenarioRecord(IPDModel):
    scenario_id: NonBlank
    name: NonBlank
    user_task: NonBlank
    value_to_verify: NonBlank
    need_ids: list[NonBlank] = Field(min_length=1)
    ctq_refs: list[NonBlank] = Field(default_factory=list)
    status: ScenarioStatus = "HYPOTHESIS"

    @model_validator(mode="after")
    def check_ids(self) -> "ScenarioRecord":
        _unique(self.need_ids, "need IDs")
        _unique(self.ctq_refs, "CTQ references")
        return self


class CapabilityRecord(IPDModel):
    capability_id: NonBlank
    name: NonBlank
    layer: CapabilityLayer
    description: NonBlank
    work_order_ids: list[NonBlank] = Field(min_length=1)
    scenario_ids: list[NonBlank] = Field(min_length=1)
    status: CapabilityStatus = "ACTIVE"

    @model_validator(mode="after")
    def check_ids(self) -> "CapabilityRecord":
        _unique(self.work_order_ids, "work order IDs")
        _unique(self.scenario_ids, "scenario IDs")
        return self


class WorkOrderRecord(IPDModel):
    work_order_id: NonBlank
    title: NonBlank
    capability_id: NonBlank
    gate_id: NonBlank
    status: WorkOrderStatus
    acceptance: NonBlank
    owner_role: NonBlank
    version: NonBlank = "UNASSIGNED"
    test_refs: list[NonBlank] = Field(default_factory=list)
    evidence_ids: list[NonBlank] = Field(default_factory=list)
    need_ids: list[NonBlank] = Field(default_factory=list)
    blocker: str | None = None

    @model_validator(mode="after")
    def check_status_evidence(self) -> "WorkOrderRecord":
        _unique(self.test_refs, "test references")
        _unique(self.evidence_ids, "evidence IDs")
        _unique(self.need_ids, "need IDs")
        if self.status == "DONE" and not (self.test_refs or self.evidence_ids):
            raise ValueError("DONE work orders require test_refs or evidence_ids")
        if self.status == "BLOCKED" and not (self.blocker and self.blocker.strip()):
            raise ValueError("BLOCKED work orders require a blocker")
        return self


class GateRequirement(IPDModel):
    requirement_id: NonBlank
    description: NonBlank
    domain: EvidenceDomain
    min_level: EvidenceLevel
    min_evidence: int = Field(default=1, ge=1)
    min_participants: int = Field(default=0, ge=0)
    evidence_kinds: list[EvidenceKind] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_kinds(self) -> "GateRequirement":
        _unique(self.evidence_kinds, "evidence kinds")
        return self


class GateRecord(IPDModel):
    gate_id: NonBlank
    name: NonBlank
    question: NonBlank
    entry_gate_ids: list[NonBlank] = Field(default_factory=list)
    requirements: list[GateRequirement] = Field(min_length=1)
    deliverable_refs: list[NonBlank] = Field(min_length=1)
    reviewer_roles: list[NonBlank] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_ids(self) -> "GateRecord":
        _unique(self.entry_gate_ids, "entry gate IDs")
        _unique([row.requirement_id for row in self.requirements], "requirement IDs")
        _unique(self.deliverable_refs, "deliverable references")
        _unique(self.reviewer_roles, "reviewer roles")
        return self


class DecisionRecord(IPDModel):
    decision_id: NonBlank
    gate_id: NonBlank
    decision: GateDecision
    rationale: NonBlank
    evidence_ids: list[NonBlank] = Field(default_factory=list)
    decided_on: date
    owner_role: NonBlank
    conditions: list[NonBlank] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_ids(self) -> "DecisionRecord":
        _unique(self.evidence_ids, "evidence IDs")
        _unique(self.conditions, "conditions")
        return self


class ExperimentRecord(IPDModel):
    experiment_id: NonBlank
    name: NonBlank
    hypothesis: NonBlank
    method: NonBlank
    success_criterion: NonBlank
    stop_criterion: NonBlank
    gate_id: NonBlank
    scenario_ids: list[NonBlank] = Field(default_factory=list)
    status: ExperimentStatus = "PLANNED"
    result: str | None = None
    evidence_ids: list[NonBlank] = Field(default_factory=list)
    owner_role: NonBlank

    @model_validator(mode="after")
    def check_result(self) -> "ExperimentRecord":
        _unique(self.scenario_ids, "scenario IDs")
        _unique(self.evidence_ids, "evidence IDs")
        if self.status == "COMPLETED" and not (
            self.result and self.result.strip() and self.evidence_ids
        ):
            raise ValueError("COMPLETED experiments require a result and evidence_ids")
        return self


class ResearchRepository(IPDModel):
    schema_: Literal["vidovo.ipd-repository/1"] = Field(
        default="vidovo.ipd-repository/1",
        alias="schema",
    )
    product: NonBlank = "OVO Lab · Vidovo"
    updated_on: date
    status_note: NonBlank
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    opportunities: list[OpportunityRecord] = Field(default_factory=list)
    needs: list[NeedRecord] = Field(default_factory=list)
    scenarios: list[ScenarioRecord] = Field(default_factory=list)
    capabilities: list[CapabilityRecord] = Field(default_factory=list)
    work_orders: list[WorkOrderRecord] = Field(default_factory=list)
    gates: list[GateRecord] = Field(default_factory=list)
    decisions: list[DecisionRecord] = Field(default_factory=list)
    experiments: list[ExperimentRecord] = Field(default_factory=list)


def _unique(values: list[str], name: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"{name} must be unique")


__all__ = [
    "CapabilityRecord",
    "DecisionRecord",
    "EvidenceKind",
    "EvidenceLevel",
    "EvidenceRecord",
    "ExperimentRecord",
    "GateRecord",
    "GateRequirement",
    "NeedRecord",
    "OpportunityRecord",
    "ResearchRepository",
    "ScenarioRecord",
    "WorkOrderRecord",
]
