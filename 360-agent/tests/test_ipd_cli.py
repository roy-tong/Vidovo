import json
from datetime import date
from pathlib import Path

from typer.testing import CliRunner

from agent360.cli import app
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
from agent360.ipd.repository import dump_repository

runner = CliRunner()
TODAY = date(2026, 12, 12)

SEEDED = Path(__file__).resolve().parents[2] / "docs" / "ipd" / "repository.json"


def _passing_repository() -> ResearchRepository:
    evidence = EvidenceRecord(
        evidence_id="EV-M-1",
        domain="MARKET",
        level="E1",
        kind="DESK_RESEARCH",
        claim="Desk baseline.",
        source_ref="docs/ipd/01-market-opportunity.md",
        captured_on=TODAY,
        scope="Desk research only.",
    )
    return ResearchRepository(
        updated_on=TODAY,
        status_note="passing test repository",
        evidence=[evidence],
        opportunities=[
            OpportunityRecord(
                opportunity_id="OPP-1",
                name="Opportunity",
                market_track="CREATOR",
                hypothesis="Test.",
                need_ids=["NEED-1"],
                evidence_ids=["EV-M-1"],
            )
        ],
        needs=[
            NeedRecord(
                need_id="NEED-1",
                segments=["A_RECORDER"],
                job_statement="Job.",
                pain="Pain.",
                scenario_ids=["SCN-1"],
                opportunity_ids=["OPP-1"],
                capability_ids=["CAP-1"],
            )
        ],
        scenarios=[
            ScenarioRecord(
                scenario_id="SCN-1",
                name="Scenario",
                user_task="Task.",
                value_to_verify="Value.",
                need_ids=["NEED-1"],
            )
        ],
        capabilities=[
            CapabilityRecord(
                capability_id="CAP-1",
                name="Capability",
                layer="PRODUCT",
                description="Test.",
                work_order_ids=["WO-1"],
                scenario_ids=["SCN-1"],
            )
        ],
        work_orders=[
            WorkOrderRecord(
                work_order_id="WO-1",
                title="Work",
                capability_id="CAP-1",
                gate_id="G0",
                status="TODO",
                acceptance="Accept.",
                owner_role="Tech Lead",
            )
        ],
        gates=[
            GateRecord(
                gate_id="G0",
                name="Opportunity Gate",
                question="Go?",
                requirements=[
                    GateRequirement(
                        requirement_id="G0-MARKET",
                        description="Desk baseline.",
                        domain="MARKET",
                        min_level="E1",
                    )
                ],
                deliverable_refs=["docs/ipd/01-market-opportunity.md"],
            )
        ],
        decisions=[
            DecisionRecord(
                decision_id="DEC-1",
                gate_id="G0",
                decision="GO",
                rationale="Evidence is sufficient for this test.",
                evidence_ids=["EV-M-1"],
                decided_on=TODAY,
                owner_role="Product Lead",
            )
        ],
    )


def test_cli_status_validate_trace_and_blocked_gate():
    status = runner.invoke(app, ["ipd", "status", "--repo", str(SEEDED)])
    validation = runner.invoke(app, ["ipd", "validate", "--repo", str(SEEDED)])
    trace = runner.invoke(app, ["ipd", "trace", "--repo", str(SEEDED)])
    gate = runner.invoke(app, ["ipd", "gate", "G0", "--repo", str(SEEDED)])

    assert status.exit_code == 0
    assert json.loads(status.stdout)["next_gate"]["gate_id"] == "G0"
    assert validation.exit_code == 0
    assert json.loads(validation.stdout)["valid"] is True
    assert trace.exit_code == 0
    assert json.loads(trace.stdout)["valid"] is True
    assert gate.exit_code == 1
    assert json.loads(gate.stdout)["status"] == "BLOCKED"


def test_cli_gate_passes_only_with_evidence_and_go(tmp_path):
    path = tmp_path / "repository.json"
    path.write_text(dump_repository(_passing_repository()), encoding="utf-8")

    result = runner.invoke(app, ["ipd", "gate", "G0", "--repo", str(path)])

    assert result.exit_code == 0
    assert json.loads(result.stdout)["status"] == "PASSED"


def test_cli_gate_rejects_unknown_gate():
    result = runner.invoke(app, ["ipd", "gate", "G99", "--repo", str(SEEDED)])

    assert result.exit_code == 1
    assert json.loads(result.stdout)["schema"] == "vidovo.ipd-error/1"


def test_cli_model_calculates_tam_sam_som(tmp_path):
    model_path = tmp_path / "market.json"
    model_path.write_text(
        json.dumps(
            {
                "currency": "USD",
                "segments": [
                    {
                        "name": "Creators",
                        "customers": 1000,
                        "annual_arpu": 100,
                        "serviceable_fraction": 0.5,
                        "obtainable_fraction": 0.2,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = runner.invoke(app, ["ipd", "model", str(model_path)])

    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["tam"] == 100000
    assert report["sam"] == 50000
    assert report["som"] == 10000


def test_cli_model_rejects_incomplete_input(tmp_path):
    model_path = tmp_path / "market.json"
    model_path.write_text(json.dumps({"currency": "USD"}), encoding="utf-8")

    result = runner.invoke(app, ["ipd", "model", str(model_path)])

    assert result.exit_code == 1
    assert json.loads(result.stdout)["schema"] == "vidovo.ipd-error/1"


def test_cli_invalid_repository_returns_structured_error(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{}", encoding="utf-8")

    result = runner.invoke(app, ["ipd", "validate", "--repo", str(broken)])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["schema"] == "vidovo.ipd-error/1"
    assert "validation_errors" in payload
