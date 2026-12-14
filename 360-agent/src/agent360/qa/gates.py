"""QA-601, QA-602, QA-605, QA-606: Four-Stage Quality Gates (G0-G3), Issue Taxonomy, Fault Isolation & Proof Bundle."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

GateName = Literal["G0_IMPORT", "G1_HIGHLIGHT", "G2_SHOT", "G3_DELIVERY"]
GateVerdict = Literal["PASS", "PASS_WITH_GAP", "FAIL", "BLOCKED", "UNCHECKED", "NOT_APPLICABLE"]

# Section 14: strictly separated delivery & acceptance states (never conflated!)
DeliveryState = Literal["NOT_DELIVERED", "DELIVERED", "TECHNICALLY_VALIDATED", "ACCEPTED"]


class QAModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class QualityIssue(QAModel):
    """QA-602: Structured quality issue with exact root-cause module attribution."""

    issue_id: str
    gate: GateName
    severity: Literal["S0", "S1", "S2"]
    category: str
    engine: Literal["SPATIAL", "PLANAR", "DIRECTOR", "UEP", "MEDIA"]
    module_owner: str
    target_id: str
    root_cause: str
    recommended_action: str
    fixable: bool = True


class GateReport(QAModel):
    gate: GateName
    verdict: GateVerdict
    checked_count: int = 0
    failed_count: int = 0
    issues: list[QualityIssue] = Field(default_factory=list)
    summary: str = ""


class DualEngineProofBundleV2(QAModel):
    """QA-606: Auditable proof bundle across G0-G3, repairs, skipped assets & NLE export losses."""

    schema_: Literal["org.ovolab.vidovo.dual-engine-proof/1"] = Field(
        default="org.ovolab.vidovo.dual-engine-proof/1", alias="schema"
    )
    job_id: str
    created_at: str
    delivery_state: DeliveryState
    gates: dict[GateName, GateReport]
    overall_technical_verdict: GateVerdict
    user_accepted: bool = False
    projection_summary: list[dict[str, Any]] = Field(default_factory=list)
    repair_receipts: list[dict[str, Any]] = Field(default_factory=list)
    skipped_or_degraded_assets: list[dict[str, Any]] = Field(default_factory=list)
    export_loss_receipts: list[dict[str, Any]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


def evaluate_g0_import_gate(
    *,
    actionable_count: int,
    blocked_assets: Sequence[dict[str, Any]] = (),
    skipped_assets: Sequence[dict[str, Any]] = (),
    policy: Literal["strict", "best_effort", "interactive"] = "best_effort",
) -> GateReport:
    """QA-601 & QA-605: G0 Import Gate with fault isolation under task policy."""
    issues: list[QualityIssue] = []
    for idx, item in enumerate(blocked_assets):
        issues.append(
            QualityIssue(
                issue_id=f"g0_blk_{idx + 1:03d}",
                gate="G0_IMPORT",
                severity="S0",
                category="projection_unresolved",
                engine="MEDIA",
                module_owner="uep.projection",
                target_id=str(item.get("asset_id") or item.get("path") or idx),
                root_cause=str(item.get("reason", "Unresolved or conflicted projection")),
                recommended_action="REQUIRE_OVERRIDE_OR_BLOCK",
                fixable=True,
            )
        )
    for idx, item in enumerate(skipped_assets):
        issues.append(
            QualityIssue(
                issue_id=f"g0_skip_{idx + 1:03d}",
                gate="G0_IMPORT",
                severity="S2",
                category="asset_skipped_best_effort",
                engine="MEDIA",
                module_owner="agent360.pipeline_router",
                target_id=str(item.get("asset_id") or item.get("path") or idx),
                root_cause=str(item.get("reason", "Skipped unresolved asset under best_effort")),
                recommended_action="SKIP_WITH_RECEIPT",
                fixable=True,
            )
        )

    if actionable_count == 0 or (policy == "strict" and blocked_assets):
        verdict: GateVerdict = "BLOCKED"
    elif blocked_assets:
        verdict = "FAIL"
    elif skipped_assets:
        verdict = "PASS_WITH_GAP"
    else:
        verdict = "PASS"

    return GateReport(
        gate="G0_IMPORT",
        verdict=verdict,
        checked_count=actionable_count + len(blocked_assets) + len(skipped_assets),
        failed_count=len(blocked_assets),
        issues=issues,
        summary=f"actionable={actionable_count}, blocked={len(blocked_assets)}, skipped={len(skipped_assets)}",
    )


def evaluate_g1_highlight_gate(
    event_count: int,
    highlight_count: int,
    *,
    min_required_highlights: int = 1,
) -> GateReport:
    issues: list[QualityIssue] = []
    if highlight_count < min_required_highlights:
        issues.append(
            QualityIssue(
                issue_id="g1_no_highlights",
                gate="G1_HIGHLIGHT",
                severity="S0",
                category="insufficient_highlights",
                engine="DIRECTOR",
                module_owner="agent360.director_v2",
                target_id="highlight_pool",
                root_cause=f"Found {highlight_count} highlights (< {min_required_highlights} required)",
                recommended_action="EXPAND_CANDIDATE_RECALL",
                fixable=True,
            )
        )
    verdict: GateVerdict = "FAIL" if issues else ("UNCHECKED" if event_count == 0 else "PASS")
    return GateReport(
        gate="G1_HIGHLIGHT",
        verdict=verdict,
        checked_count=event_count,
        failed_count=len(issues),
        issues=issues,
        summary=f"events={event_count}, highlights={highlight_count}",
    )


def evaluate_g2_shot_gate(issues: Sequence[QualityIssue], checked_shots: int) -> GateReport:
    s0 = [i for i in issues if i.severity == "S0"]
    s1 = [i for i in issues if i.severity == "S1"]
    if checked_shots == 0:
        verdict: GateVerdict = "UNCHECKED"
    elif s0:
        verdict = "FAIL"
    elif s1 or issues:
        verdict = "PASS_WITH_GAP"
    else:
        verdict = "PASS"
    return GateReport(
        gate="G2_SHOT",
        verdict=verdict,
        checked_count=checked_shots,
        failed_count=len(s0),
        issues=list(issues),
        summary=f"shots={checked_shots}, s0={len(s0)}, s1={len(s1)}",
    )


def evaluate_g3_delivery_gate(
    *,
    rendered_files_exist: bool,
    technical_qa_passed: bool,
    uep_integrity_passed: bool,
    issues: Sequence[QualityIssue] = (),
) -> GateReport:
    all_issues = list(issues)
    if not rendered_files_exist:
        all_issues.append(
            QualityIssue(
                issue_id="g3_missing_output",
                gate="G3_DELIVERY",
                severity="S0",
                category="delivery_missing",
                engine="UEP",
                module_owner="uep.delivery",
                target_id="output",
                root_cause="Expected output artifact was not produced",
                recommended_action="RERUN_RENDER",
                fixable=True,
            )
        )
    if not technical_qa_passed or not uep_integrity_passed:
        all_issues.append(
            QualityIssue(
                issue_id="g3_validation_failed",
                gate="G3_DELIVERY",
                severity="S0",
                category="technical_or_uep_failure",
                engine="UEP",
                module_owner="uep.validation",
                target_id="project.uep",
                root_cause="Technical QA or UEP project integrity failed",
                recommended_action="INSPECT_VALIDATION_PROOF",
                fixable=True,
            )
        )
    verdict: GateVerdict = "FAIL" if any(i.severity == "S0" for i in all_issues) else (
        "PASS_WITH_GAP" if all_issues else "PASS"
    )
    return GateReport(
        gate="G3_DELIVERY",
        verdict=verdict,
        checked_count=1,
        failed_count=sum(1 for i in all_issues if i.severity == "S0"),
        issues=all_issues,
        summary=f"rendered={rendered_files_exist}, tech_qa={technical_qa_passed}, uep={uep_integrity_passed}",
    )


def assemble_dual_engine_proof(
    job_id: str,
    *,
    g0: GateReport,
    g1: GateReport,
    g2: GateReport,
    g3: GateReport,
    rendered_artifact_exists: bool,
    user_accepted: bool = False,
    projection_summary: Sequence[dict[str, Any]] = (),
    repair_receipts: Sequence[dict[str, Any]] = (),
    skipped_or_degraded_assets: Sequence[dict[str, Any]] = (),
    export_loss_receipts: Sequence[dict[str, Any]] = (),
) -> DualEngineProofBundleV2:
    """Assemble G0-G3 Proof Bundle keeping DELIVERED / TECHNICALLY_VALIDATED / ACCEPTED strictly separate."""
    gates = {
        "G0_IMPORT": g0,
        "G1_HIGHLIGHT": g1,
        "G2_SHOT": g2,
        "G3_DELIVERY": g3,
    }
    verdicts = [g.verdict for g in gates.values()]
    if "BLOCKED" in verdicts:
        overall: GateVerdict = "BLOCKED"
    elif "FAIL" in verdicts:
        overall = "FAIL"
    elif "UNCHECKED" in verdicts:
        overall = "UNCHECKED"
    elif "PASS_WITH_GAP" in verdicts:
        overall = "PASS_WITH_GAP"
    else:
        overall = "PASS"

    # Strict Section 14 state separation
    if not rendered_artifact_exists:
        delivery_state: DeliveryState = "NOT_DELIVERED"
    elif user_accepted and overall in ("PASS", "PASS_WITH_GAP"):
        delivery_state = "ACCEPTED"
    elif overall in ("PASS", "PASS_WITH_GAP"):
        delivery_state = "TECHNICALLY_VALIDATED"
    else:
        delivery_state = "DELIVERED"

    return DualEngineProofBundleV2(
        job_id=job_id,
        created_at=datetime.now(timezone.utc).isoformat(),
        delivery_state=delivery_state,
        gates=gates,
        overall_technical_verdict=overall,
        user_accepted=user_accepted,
        projection_summary=list(projection_summary),
        repair_receipts=list(repair_receipts),
        skipped_or_degraded_assets=list(skipped_or_degraded_assets),
        export_loss_receipts=list(export_loss_receipts),
        limitations=[
            "DELIVERED, TECHNICALLY_VALIDATED and ACCEPTED are tracked independently.",
            "Technical validation does not imply human editorial MOS acceptance or NLE host verification.",
        ],
    )
