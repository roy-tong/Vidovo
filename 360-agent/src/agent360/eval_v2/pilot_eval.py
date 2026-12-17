"""EVAL-001: Real-footage Pilot Evaluation, 5-Group Comparatives, E1-E6 Causal Attribution & North-Star KPIs.

Schema: ``vidovo.pilot-evaluation/1``.
Never fabricates human MOS scores or blind-review verdicts; any unexecuted human/competitor
arm stays honestly UNCHECKED.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.quality_metrics import candidate_recall, evaluate_panoramic_quality

PILOT_EVAL_SCHEMA = "vidovo.pilot-evaluation/1"

ComparativeGroup = Literal[
    "A_human_pro",
    "B_insta360_auto",
    "C_dji_auto",
    "D_flat_auto",
    "E_vidovo_baseline",
]

AttributionExperimentId = Literal["E1", "E2", "E3", "E4", "E5", "E6"]

ATTRIBUTION_SPECS: dict[AttributionExperimentId, dict[str, str]] = {
    "E1": {"fixed_condition": "human_gold_intervals", "target_under_test": "framing_and_camera_motion"},
    "E2": {"fixed_condition": "human_gold_subject_tracks", "target_under_test": "cinematography_policy"},
    "E3": {"fixed_condition": "human_gold_shot_pool", "target_under_test": "director_sequence_planner"},
    "E4": {"fixed_condition": "human_gold_timeline", "target_under_test": "render_and_uep_delivery"},
    "E5": {"fixed_condition": "raw_source_footage", "target_under_test": "end_to_end_autonomous_agent"},
    "E6": {"fixed_condition": "identical_initial_cut", "target_under_test": "multi_turn_nl_revision"},
}


class PilotModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class ComparativeArmResult(PilotModel):
    group: ComparativeGroup
    asset_id: str
    input_fingerprint: str
    aspect_ratio: str
    target_duration_s: float
    playable_output_path: Optional[str] = None
    status: Literal["MEASURED", "UNCHECKED", "UNSUPPORTED_INPUT"] = "UNCHECKED"
    mos_single_shot: Optional[float] = Field(default=None, ge=1.0, le=5.0)
    mos_final_cut: Optional[float] = Field(default=None, ge=1.0, le=5.0)
    blind_win_vs_vidovo: Optional[Literal["vidovo_win", "tie", "competitor_win"]] = None
    human_intervention_seconds: Optional[float] = Field(default=None, ge=0.0)
    notes: str = ""


class CausalAttributionResult(PilotModel):
    experiment_id: AttributionExperimentId
    fixed_condition: str
    target_under_test: str
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL", "UNCHECKED"] = "UNCHECKED"
    metrics: dict[str, Any] = Field(default_factory=dict)
    playable_output_path: Optional[str] = None
    evidence_refs: list[str] = Field(default_factory=list)
    notes: str = ""


class PilotTaskOutcome(PilotModel):
    task_id: str
    asset_id: str
    engine: Literal["SPATIAL", "PLANAR", "MIXED"]
    first_pass_autonomous_accepted: Optional[bool] = None
    single_turn_revision_succeeded: Optional[bool] = None
    s_a_recall: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    selected_precision: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    key_action_subject_visibility: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    single_shot_mos: Optional[float] = Field(default=None, ge=1.0, le=5.0)
    final_cut_mos: Optional[float] = Field(default=None, ge=1.0, le=5.0)
    critical_tech_failures: int = Field(default=0, ge=0)
    human_intervention_seconds: Optional[float] = Field(default=None, ge=0.0)
    playable_output_path: Optional[str] = None


def validate_comparative_conditions(
    vidovo_arm: ComparativeArmResult,
    competitor_arm: ComparativeArmResult,
) -> dict[str, Any]:
    """Ensure comparative evaluations only compare identical footage, aspect ratio and target duration."""
    mismatches: list[str] = []
    if vidovo_arm.input_fingerprint != competitor_arm.input_fingerprint:
        mismatches.append("input_fingerprint_mismatch")
    if vidovo_arm.aspect_ratio != competitor_arm.aspect_ratio:
        mismatches.append("aspect_ratio_mismatch")
    if abs(vidovo_arm.target_duration_s - competitor_arm.target_duration_s) > 1.0:
        mismatches.append("target_duration_mismatch")
    return {
        "comparable": not mismatches,
        "mismatches": mismatches,
        "groups": [vidovo_arm.group, competitor_arm.group],
    }


def compute_north_star_metrics(
    outcomes: Sequence[PilotTaskOutcome],
    comparative_arms: Sequence[ComparativeArmResult] = (),
) -> dict[str, Any]:
    """Compute Vidovo North-Star (First-pass Autonomous Acceptance Rate) & auxiliary KPIs honestly."""
    def _rate(values: Sequence[bool]) -> Optional[float]:
        return round(sum(1 for v in values if v) / len(values), 4) if values else None

    def _mean(values: Sequence[float]) -> Optional[float]:
        return round(sum(values) / len(values), 4) if values else None

    accepted = [o.first_pass_autonomous_accepted for o in outcomes if o.first_pass_autonomous_accepted is not None]
    revisions = [o.single_turn_revision_succeeded for o in outcomes if o.single_turn_revision_succeeded is not None]
    recalls = [o.s_a_recall for o in outcomes if o.s_a_recall is not None]
    precisions = [o.selected_precision for o in outcomes if o.selected_precision is not None]
    visibilities = [o.key_action_subject_visibility for o in outcomes if o.key_action_subject_visibility is not None]
    shot_mos = [o.single_shot_mos for o in outcomes if o.single_shot_mos is not None]
    cut_mos = [o.final_cut_mos for o in outcomes if o.final_cut_mos is not None]
    interventions = [o.human_intervention_seconds for o in outcomes if o.human_intervention_seconds is not None]
    total_tech_failures = sum(o.critical_tech_failures for o in outcomes)

    blind_outcomes = [a.blind_win_vs_vidovo for a in comparative_arms if a.blind_win_vs_vidovo is not None]
    wins = sum(1 for b in blind_outcomes if b == "vidovo_win")
    ties = sum(1 for b in blind_outcomes if b == "tie")
    losses = sum(1 for b in blind_outcomes if b == "competitor_win")
    decided = wins + losses
    win_rate = round(wins / decided, 4) if decided > 0 else None

    return {
        "north_star": {
            "metric": "first_pass_autonomous_acceptance_rate",
            "value": _rate(accepted),
            "target": 0.60,
            "sample_count": len(accepted),
            "status": "MEASURED" if accepted else "UNCHECKED",
        },
        "auxiliary": {
            "s_a_highlight_recall": {"value": _mean(recalls), "target": 0.90, "status": "MEASURED" if recalls else "UNCHECKED"},
            "selected_highlight_precision": {"value": _mean(precisions), "target": 0.80, "status": "MEASURED" if precisions else "UNCHECKED"},
            "key_action_subject_visibility": {"value": _mean(visibilities), "target": 0.95, "status": "MEASURED" if visibilities else "UNCHECKED"},
            "single_shot_mos": {"value": _mean(shot_mos), "target": 4.0, "status": "MEASURED" if shot_mos else "UNCHECKED"},
            "final_cut_mos": {"value": _mean(cut_mos), "target": 4.0, "status": "MEASURED" if cut_mos else "UNCHECKED"},
            "single_turn_nl_revision_success_rate": {"value": _rate(revisions), "target": 0.80, "status": "MEASURED" if revisions else "UNCHECKED"},
            "critical_tech_failures": {"value": total_tech_failures, "target": 0, "status": "MEASURED" if outcomes else "UNCHECKED"},
            "mean_human_intervention_seconds": {"value": _mean(interventions), "status": "MEASURED" if interventions else "UNCHECKED"},
            "blind_vs_competitor": {
                "win_rate_excluding_ties": win_rate,
                "wins": wins,
                "ties": ties,
                "losses": losses,
                "target": ">0.50",
                "status": "MEASURED" if blind_outcomes else "UNCHECKED",
            },
        },
    }


def run_causal_attribution_e1_to_e4(
    *,
    gold_segments: Sequence[dict[str, Any]],
    predicted_segments: Sequence[dict[str, Any]],
    keyframes: Sequence[dict[str, Any]],
    tracks: Sequence[dict[str, Any]],
    aspect_ratio: str = "16:9",
) -> list[CausalAttributionResult]:
    """Run automated geometric/planning attribution checks E1 (framing/motion) & E2 (cinematography)."""
    q = evaluate_panoramic_quality(
        predicted_segments,
        keyframes,
        tracks,
        reference_segments=gold_segments,
        aspect_ratio=aspect_ratio,
    )
    recall = candidate_recall(predicted_segments, gold_segments)
    e1_status: Literal["PASS", "PASS_WITH_GAP", "FAIL", "UNCHECKED"] = (
        "PASS"
        if q["check_verdict"] == "PASS"
        else ("PASS_WITH_GAP" if q["check_verdict"] == "PASS_WITH_GAP" else ("FAIL" if q["check_verdict"] == "FAIL" else "UNCHECKED"))
    )
    return [
        CausalAttributionResult(
            experiment_id="E1",
            fixed_condition=ATTRIBUTION_SPECS["E1"]["fixed_condition"],
            target_under_test=ATTRIBUTION_SPECS["E1"]["target_under_test"],
            status=e1_status,
            metrics={
                "framing_score": q["scores"]["framing_score"],
                "camera_smoothness": q["scores"]["camera_smoothness"],
                "subject_visibility": q["scores"]["subject_visibility"],
            },
            notes="Evaluated via true rectangular frustum projection & quaternion smoothness.",
        ),
        CausalAttributionResult(
            experiment_id="E2",
            fixed_condition=ATTRIBUTION_SPECS["E2"]["fixed_condition"],
            target_under_test=ATTRIBUTION_SPECS["E2"]["target_under_test"],
            status="PASS" if recall["recall"] >= 0.80 else ("PASS_WITH_GAP" if recall["recall"] >= 0.50 else "FAIL"),
            metrics=recall,
            notes="Measured candidate recall/precision/F1 against supplied reference intervals.",
        ),
    ]


def build_pilot_evaluation_report(
    *,
    pilot_name: str,
    outcomes: Sequence[PilotTaskOutcome],
    attribution_results: Sequence[CausalAttributionResult] = (),
    comparative_arms: Sequence[ComparativeArmResult] = (),
    output_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Assemble and optionally save a ``vidovo.pilot-evaluation/1`` report."""
    kpis = compute_north_star_metrics(outcomes, comparative_arms)
    report = {
        "schema": PILOT_EVAL_SCHEMA,
        "pilot_name": pilot_name,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task_count": len(outcomes),
        "kpis": kpis,
        "outcomes": [o.model_dump(mode="json") for o in outcomes],
        "causal_attribution": [a.model_dump(mode="json") for a in attribution_results],
        "comparative_arms": [c.model_dump(mode="json") for c in comparative_arms],
        "boundary": (
            "Automated geometric and technical checks are measured locally; human blind MOS, "
            "competitor blind win rates, and First-pass Autonomous Acceptance Rate require real human raters "
            "and remain UNCHECKED until recorded."
        ),
    }
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
