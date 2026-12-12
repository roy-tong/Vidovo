from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent360.ipd.models import (
    CapabilityRecord,
    DecisionRecord,
    EvidenceRecord,
    GateRecord,
    GateRequirement,
    NeedRecord,
    OpportunityRecord,
    ResearchRepository,
    ScenarioRecord,
    WorkOrderRecord,
)
from agent360.ipd.repository import (
    build_gate_report,
    build_status,
    build_trace_report,
    load_repository,
    validate_repository,
)

TODAY = date(2026, 12, 12)


def user_evidence(participants: int = 5, evidence_id: str = "EV-U-1") -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=evidence_id,
        domain="USER",
        level="E2",
        kind="INTERVIEW",
        claim="A target creator described a recent recurring problem.",
        source_ref="docs/ipd/templates/voc-interview-guide.md",
        captured_on=TODAY,
        participants=participants,
        participant_ids=[f"anon-{index}" for index in range(participants)],
        scope="Formative interview; not a general population estimate.",
        verification="OBSERVED",
    )


def market_evidence(evidence_id: str = "EV-M-1") -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=evidence_id,
        domain="MARKET",
        level="E1",
        kind="DESK_RESEARCH",
        claim="Public material establishes a desk baseline.",
        source_ref="docs/ipd/01-market-opportunity.md",
        captured_on=TODAY,
        scope="Desk research only.",
    )


def gate(
    gate_id: str = "G0",
    *,
    requirements: list[GateRequirement] | None = None,
    entry_gate_ids: list[str] | None = None,
) -> GateRecord:
    return GateRecord(
        gate_id=gate_id,
        name=f"{gate_id} gate",
        question="Is the evidence sufficient?",
        entry_gate_ids=entry_gate_ids or [],
        requirements=requirements
        or [
            GateRequirement(
                requirement_id=f"{gate_id}-USER",
                description="Five users describe a real problem.",
                domain="USER",
                min_level="E2",
                min_participants=5,
                evidence_kinds=["INTERVIEW"],
            )
        ],
        deliverable_refs=[f"docs/ipd/{gate_id}.md"],
        reviewer_roles=["Product Lead", "Research Lead"],
    )


def repository(
    *,
    evidence: list[EvidenceRecord] | None = None,
    decisions: list[DecisionRecord] | None = None,
    gates: list[GateRecord] | None = None,
    need_evidence_ids: list[str] | None = None,
    need_status: str = "HYPOTHESIS",
) -> ResearchRepository:
    evidence = evidence or []
    gates = gates or [gate()]
    need_evidence_ids = need_evidence_ids or []
    return ResearchRepository(
        updated_on=TODAY,
        status_note="test repository",
        evidence=evidence,
        opportunities=[
            OpportunityRecord(
                opportunity_id="OPP-1",
                name="Opportunity",
                market_track="CREATOR",
                hypothesis="A test hypothesis.",
                need_ids=["NEED-1"],
                evidence_ids=["EV-M-1"] if any(row.evidence_id == "EV-M-1" for row in evidence) else [],
            )
        ],
        needs=[
            NeedRecord(
                need_id="NEED-1",
                segments=["A_RECORDER"],
                job_statement="A test job.",
                pain="A test pain.",
                scenario_ids=["SCN-1"],
                opportunity_ids=["OPP-1"],
                capability_ids=["CAP-1"],
                evidence_ids=need_evidence_ids,
                status=need_status,
            )
        ],
        scenarios=[
            ScenarioRecord(
                scenario_id="SCN-1",
                name="Scenario",
                user_task="A test task.",
                value_to_verify="A test value.",
                need_ids=["NEED-1"],
            )
        ],
        capabilities=[
            CapabilityRecord(
                capability_id="CAP-1",
                name="Capability",
                layer="PRODUCT",
                description="A test capability.",
                work_order_ids=["WO-1"],
                scenario_ids=["SCN-1"],
            )
        ],
        work_orders=[
            WorkOrderRecord(
                work_order_id="WO-1",
                title="Work order",
                capability_id="CAP-1",
                gate_id=gates[0].gate_id,
                status="TODO",
                acceptance="A test acceptance.",
                owner_role="Tech Lead",
            )
        ],
        gates=gates,
        decisions=decisions or [],
    )


def test_empty_repository_blocks_gate_and_reports_next_gate():
    repo = repository()

    validation = validate_repository(repo)
    report = build_gate_report(repo)
    status = build_status(repo)

    assert validation["valid"] is True
    assert report["gates"][0]["status"] == "BLOCKED"
    assert status["next_gate"]["gate_id"] == "G0"
    assert status["next_gate"]["missing_requirements"] == ["G0-USER"]


def test_gate_becomes_ready_when_user_evidence_and_participants_are_recorded():
    repo = repository(
        evidence=[user_evidence()],
        need_evidence_ids=["EV-U-1"],
    )

    report = build_gate_report(repo)

    assert report["gates"][0]["status"] == "READY_FOR_REVIEW"
    assert report["gates"][0]["missing_requirements"] == []


def test_go_decision_without_evidence_is_invalid_and_fails_validation():
    repo = repository(
        decisions=[
            DecisionRecord(
                decision_id="DEC-1",
                gate_id="G0",
                decision="GO",
                rationale="Ship it.",
                decided_on=TODAY,
                owner_role="Product Lead",
            )
        ]
    )

    report = build_gate_report(repo)
    validation = validate_repository(repo)

    assert report["gates"][0]["status"] == "INVALID"
    assert any(row["code"] == "GO_WITHOUT_EVIDENCE" for row in validation["errors"])
    assert any(row["code"] == "GO_WITHOUT_DECISION_EVIDENCE" for row in validation["errors"])


def test_passed_gate_requires_go_and_upstream_gate():
    g0 = gate(
        "G0",
        requirements=[
            GateRequirement(
                requirement_id="G0-MARKET",
                description="Desk baseline.",
                domain="MARKET",
                min_level="E1",
            )
        ],
    )
    g1 = gate("G1", entry_gate_ids=["G0"], requirements=[
        GateRequirement(
            requirement_id="G1-MARKET",
            description="Desk baseline again.",
            domain="MARKET",
            min_level="E1",
        )
    ])
    decisions = [
        DecisionRecord(
            decision_id="DEC-0",
            gate_id="G0",
            decision="GO",
            rationale="Opportunity validated.",
            evidence_ids=["EV-M-1"],
            decided_on=TODAY,
            owner_role="Product Lead",
        ),
        DecisionRecord(
            decision_id="DEC-1",
            gate_id="G1",
            decision="GO",
            rationale="Definition validated.",
            evidence_ids=["EV-M-1"],
            decided_on=TODAY,
            owner_role="Product Lead",
        ),
    ]
    repo = repository(evidence=[market_evidence()], decisions=decisions, gates=[g0, g1])

    report = build_gate_report(repo)

    assert [row["status"] for row in report["gates"]] == ["PASSED", "PASSED"]
    assert report["all_passed"] is True


def test_downstream_gate_cannot_pass_when_upstream_has_no_go():
    g0 = gate(
        "G0",
        requirements=[
            GateRequirement(
                requirement_id="G0-MARKET",
                description="Desk baseline.",
                domain="MARKET",
                min_level="E1",
            )
        ],
    )
    g1 = gate("G1", entry_gate_ids=["G0"], requirements=[
        GateRequirement(
            requirement_id="G1-MARKET",
            description="Desk baseline again.",
            domain="MARKET",
            min_level="E1",
        )
    ])
    repo = repository(
        evidence=[market_evidence()],
        decisions=[
            DecisionRecord(
                decision_id="DEC-1",
                gate_id="G1",
                decision="GO",
                rationale="Skip G0.",
                evidence_ids=["EV-M-1"],
                decided_on=TODAY,
                owner_role="Product Lead",
            )
        ],
        gates=[g0, g1],
    )

    report = build_gate_report(repo)

    assert report["gates"][0]["status"] == "READY_FOR_REVIEW"
    assert report["gates"][1]["status"] == "INVALID"
    assert report["gates"][1]["upstream"] == [{"gate_id": "G0", "status": "READY_FOR_REVIEW"}]


def test_duplicate_ids_and_missing_references_fail_validation():
    repo = repository(evidence=[market_evidence(), market_evidence()])
    repo.needs[0].scenario_ids = ["SCN-MISSING"]

    validation = validate_repository(repo)

    assert validation["valid"] is False
    assert any(row["code"] == "DUPLICATE_ID" for row in validation["errors"])
    assert any(row["code"] == "MISSING_REFERENCE" for row in validation["errors"])


def test_validated_need_without_user_evidence_is_rejected():
    repo = repository(need_status="VALIDATED")

    validation = validate_repository(repo)

    assert validation["valid"] is False
    assert any(row["code"] == "NEED_CLAIM_WITHOUT_EVIDENCE" for row in validation["errors"])


def test_user_evidence_requires_at_least_one_participant():
    with pytest.raises(ValidationError, match="USER evidence requires at least one participant"):
        EvidenceRecord(
            evidence_id="EV-U-0",
            domain="USER",
            level="E1",
            kind="INTERVIEW",
            claim="No participants.",
            source_ref=".",
            captured_on=TODAY,
            scope="Invalid.",
        )


def test_done_work_order_requires_test_or_evidence():
    with pytest.raises(ValidationError, match="DONE work orders require"):
        WorkOrderRecord(
            work_order_id="WO-DONE",
            title="Done",
            capability_id="CAP-1",
            gate_id="G0",
            status="DONE",
            acceptance="Done.",
            owner_role="Tech Lead",
        )


def test_seeded_repository_is_structurally_valid_and_all_gates_are_blocked():
    path = Path(__file__).resolve().parents[2] / "docs" / "ipd" / "repository.json"
    repo = load_repository(path)

    validation = validate_repository(repo)
    report = build_gate_report(repo)
    trace = build_trace_report(repo)

    assert validation["valid"] is True
    assert [row["status"] for row in report["gates"]] == ["BLOCKED"] * 6
    assert report["all_passed"] is False
    assert trace["valid"] is True
    assert trace["coverage"]["scenarios_with_capability"] == 12
    assert trace["coverage"]["needs_with_user_problem_evidence"] == 0
