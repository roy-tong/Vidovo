"""P6 Planar Quality Critic: 12-dimension evaluation with applicability renormalization & targeted repairs."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from agent360.planar.understanding import PlanarRawShot
from agent360.v2.contracts import CandidateShotV2, ShotQualityScore, grade_from_score
from agent360.v2.recipes import CropRecipe, TransformTrajectory

PlanarRepairAction = Literal[
    "REFRAME",
    "WIDEN_CROP",
    "SMOOTH_CROP_PATH",
    "STABILIZE",
    "EXTEND_BOUNDARY",
    "RESTORE_UTTERANCE",
    "REPLACE_SHOT",
    "DEDUPLICATE",
    "COLOR_CORRECT",
    "PRESERVE_ASPECT",
]

# Section 8.11 baseline 12-dimension weights (sum to 1.0)
PLANAR_CRITIC_BASE_WEIGHTS: dict[str, float] = {
    "subject_integrity": 0.15,
    "composition_quality": 0.15,
    "event_expression": 0.10,
    "sharpness": 0.10,
    "stability": 0.08,
    "motion_naturalness": 0.08,
    "crop_safety": 0.08,
    "effective_resolution": 0.06,
    "exposure_color": 0.05,
    "temporal_completeness": 0.05,
    "audio_quality": 0.05,
    "av_sync": 0.05,
}


class PlanarCriticIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: str
    severity: Literal["S0", "S1", "S2"]
    message: str
    repair_action: PlanarRepairAction
    fixable: bool = True


class PlanarCriticReport(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["org.ovolab.vidovo.planar-critic/1"] = Field(
        default="org.ovolab.vidovo.planar-critic/1", alias="schema"
    )
    shot_id: str
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"]
    quality: ShotQualityScore
    issues: list[PlanarCriticIssue] = Field(default_factory=list)
    recommended_actions: list[PlanarRepairAction] = Field(default_factory=list)
    unfixable_flags: list[str] = Field(default_factory=list)


def evaluate_planar_shot_critic(
    shot: CandidateShotV2,
    *,
    raw_shot: Optional[PlanarRawShot] = None,
    has_audio: bool = False,
    utterance_truncated: bool = False,
    action_truncated: bool = False,
    av_sync_delta_ms: Optional[float] = None,
) -> PlanarCriticReport:
    """Evaluate a planar candidate shot across 12 metrics with applicability-aware renormalization."""
    framing = shot.framing_recipe
    motion = shot.motion_recipe
    if not isinstance(framing, CropRecipe) or not isinstance(motion, TransformTrajectory):
        raise ValueError("Planar critic requires CropRecipe and TransformTrajectory")

    issues: list[PlanarCriticIssue] = []
    unfixable: list[str] = []
    scores: dict[str, float] = {}
    applicable: dict[str, float] = {}

    def record(dim: str, value: float, is_applicable: bool = True) -> None:
        if is_applicable:
            scores[dim] = round(max(0.0, min(100.0, value)), 2)
            applicable[dim] = PLANAR_CRITIC_BASE_WEIGHTS[dim]

    # 1. Subject integrity (only applicable if shot has tracked subjects)
    has_subjects = bool(shot.subject_ids)
    subj_score = framing.subject_safety_margin * 100.0
    record("subject_integrity", subj_score, is_applicable=has_subjects)
    if has_subjects and framing.subject_safety_margin < 0.85:
        issues.append(
            PlanarCriticIssue(
                dimension="subject_integrity",
                severity="S0" if framing.subject_safety_margin < 0.60 else "S1",
                message=f"Subject clipped by crop (safety={framing.subject_safety_margin:.2f})",
                repair_action="PRESERVE_ASPECT" if framing.subject_safety_margin < 0.60 else "REFRAME",
            )
        )

    # 2. Composition quality
    comp_score = 88.0 if framing.preserve_original_framing else (
        84.0 if framing.composition_type in ("rule_of_thirds", "motion_lead_room", "relationship") else 78.0
    )
    record("composition_quality", comp_score)

    # 3. Event expression
    expr_score = min(100.0, 50.0 + shot.event_value * 0.5)
    record("event_expression", expr_score)

    # 4. Sharpness (never fake sharpness via post-sharpening; mark out-of-focus as unfixable -> REPLACE_SHOT)
    raw_sharp = raw_shot.mean_sharpness if raw_shot else 120.0
    sharp_score = min(100.0, 35.0 + min(65.0, raw_sharp * 0.5))
    record("sharpness", sharp_score)
    if raw_shot is not None and raw_sharp < 12.0:
        unfixable.append("SOURCE_OUT_OF_FOCUS")
        issues.append(
            PlanarCriticIssue(
                dimension="sharpness",
                severity="S0",
                message=f"Source shot appears out of focus / severely blurred (sharpness={raw_sharp:.1f})",
                repair_action="REPLACE_SHOT",
                fixable=False,
            )
        )

    # 5. Stability
    shaky = raw_shot.shaky_ratio if raw_shot else 0.0
    effective_shaky = max(0.0, shaky - motion.stabilization_strength)
    stab_score = max(15.0, (1.0 - effective_shaky) * 100.0)
    record("stability", stab_score)
    if effective_shaky >= 0.35:
        issues.append(
            PlanarCriticIssue(
                dimension="stability",
                severity="S1",
                message=f"Unintended camera shake remains (shaky_ratio={effective_shaky:.2f})",
                repair_action="STABILIZE",
            )
        )

    # 6. Motion naturalness
    pan_speed = motion.max_pan_speed_norm_s
    mot_score = 92.0 if pan_speed <= 0.35 else max(30.0, 92.0 - (pan_speed - 0.35) * 120.0)
    record("motion_naturalness", mot_score)
    if pan_speed > 0.55:
        issues.append(
            PlanarCriticIssue(
                dimension="motion_naturalness",
                severity="S1",
                message=f"Digital crop pan speed too abrupt ({pan_speed:.2f}/s)",
                repair_action="SMOOTH_CROP_PATH",
            )
        )

    # 7. Crop safety (out of bounds check)
    all_in_bounds = all(
        (kf.cx - kf.width / 2.0 >= -1e-6)
        and (kf.cx + kf.width / 2.0 <= 1.0 + 1e-6)
        and (kf.cy - kf.height / 2.0 >= -1e-6)
        and (kf.cy + kf.height / 2.0 <= 1.0 + 1e-6)
        for kf in motion.keyframes
    )
    crop_safe_score = 100.0 if (all_in_bounds or framing.strategy == "LETTERBOX_FIT") else 10.0
    record("crop_safety", crop_safe_score)
    if not all_in_bounds and framing.strategy != "LETTERBOX_FIT":
        issues.append(
            PlanarCriticIssue(
                dimension="crop_safety",
                severity="S0",
                message="Crop window exceeds source frame boundaries",
                repair_action="WIDEN_CROP",
            )
        )

    # 8. Effective resolution
    eff_res = framing.effective_resolution_ratio
    res_score = min(100.0, eff_res * 100.0)
    record("effective_resolution", res_score)
    if eff_res < 0.55:
        issues.append(
            PlanarCriticIssue(
                dimension="effective_resolution",
                severity="S1" if eff_res >= 0.40 else "S0",
                message=f"Over-cropped digital magnification (effective_resolution_ratio={eff_res:.2f})",
                repair_action="WIDEN_CROP" if eff_res >= 0.40 else "PRESERVE_ASPECT",
            )
        )

    # 9. Exposure & color
    exp_val = raw_shot.exposure_score if raw_shot else 0.8
    exp_score = exp_val * 100.0
    record("exposure_color", exp_score)
    if exp_val < 0.35:
        issues.append(
            PlanarCriticIssue(
                dimension="exposure_color",
                severity="S2",
                message=f"Suboptimal exposure/color balance (score={exp_val:.2f})",
                repair_action="COLOR_CORRECT",
            )
        )

    # 10. Temporal completeness
    temp_score = 100.0
    if utterance_truncated:
        temp_score = 35.0
        issues.append(
            PlanarCriticIssue(
                dimension="temporal_completeness",
                severity="S0",
                message="Spoken utterance is truncated mid-sentence",
                repair_action="RESTORE_UTTERANCE",
            )
        )
    elif action_truncated or shot.source_range.duration_ns < 800_000_000:
        temp_score = 55.0
        issues.append(
            PlanarCriticIssue(
                dimension="temporal_completeness",
                severity="S1",
                message="Action boundary appears truncated",
                repair_action="EXTEND_BOUNDARY",
            )
        )
    record("temporal_completeness", temp_score)

    # 11 & 12. Audio quality & AV sync (only applicable if shot has audio or dialogue!)
    audio_applicable = has_audio or shot.has_dialogue
    if audio_applicable:
        record("audio_quality", 85.0, is_applicable=True)
        sync_score = 95.0 if (av_sync_delta_ms is None or abs(av_sync_delta_ms) <= 45.0) else 45.0
        record("av_sync", sync_score, is_applicable=True)

    # Renormalize weights over applicable dimensions
    weight_sum = sum(applicable.values()) or 1.0
    total_score = round(sum(scores[dim] * (w / weight_sum) for dim, w in applicable.items()), 2)

    has_s0 = any(issue.severity == "S0" for issue in issues)
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"] = (
        "FAIL" if (has_s0 or total_score < 55.0) else ("PASS_WITH_GAP" if issues else "PASS")
    )
    actions: list[PlanarRepairAction] = list(dict.fromkeys(issue.repair_action for issue in issues))

    return PlanarCriticReport(
        shot_id=shot.shot_id,
        status=status,
        quality=ShotQualityScore(
            score=total_score,
            grade=grade_from_score(total_score),
            dimensions=scores,
            applicable_dimensions=list(applicable.keys()),
            rationale=f"Planar 12-dim critic ({len(applicable)} applicable dims): {total_score:.1f}",
        ),
        issues=issues,
        recommended_actions=actions,
        unfixable_flags=unfixable,
    )
