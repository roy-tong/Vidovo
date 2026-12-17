"""DIR-004: Cut-Level Aesthetic Critic & Bounded Autonomous Rework Loop.

Evaluates an assembled sequence across all 8 failure modes (Section 5.6) and applies bounded
autonomous rework with strict round, compute, and minimum-quality-gain limits.
"""

from __future__ import annotations

from typing import Any, Literal, Optional, Sequence
import math

from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.spatial_v2 import SpatialHighlightEngineV2, yaw_pitch_to_quaternion_wxyz
from agent360.planar.engine import PlanarHighlightEngine
from agent360.v2.contracts import CandidateShotV2
from agent360.v2.recipes import QuaternionTrajectory, ViewpointRecipe

CutReworkAction = Literal[
    "REFRAME_DIRECTION_FOV",
    "EXTEND_EVENT_WINDOW",
    "SMOOTH_TRAJECTORY",
    "DEDUPLICATE_OR_REPLACE",
    "SWAP_ALTERNATIVE_ANGLE_OR_PACE",
    "REORDER_NARRATIVE_SEQUENCE",
    "RETRIEVE_REQUIRED_SUBJECT",
    "FIX_AXIS_CROSSING",
    "FIX_JUMP_CUT_30DEG",
    "CENTER_WIDE_SUBJECT",
    "ALIGN_MOTION_DIRECTION",
    "ESCALATE_TO_USER",
]


def _yaw_delta_deg(a: float, b: float) -> float:
    return ((b - a + 180.0) % 360.0) - 180.0


def _trajectory_yaw_direction(shot: CandidateShotV2) -> float:
    """Estimate signed yaw velocity direction (deg/s) from a spatial trajectory's endpoints."""
    if not isinstance(shot.motion_recipe, QuaternionTrajectory) or len(shot.motion_recipe.keyframes) < 2:
        return 0.0
    k0 = shot.motion_recipe.keyframes[0]
    k1 = shot.motion_recipe.keyframes[-1]
    dt = max(1e-3, (k1.media_time_ns - k0.media_time_ns) / 1e9)
    # Approximate yaw from quaternion w, y components (exact for level horizon)
    def _q_yaw(q: tuple[float, float, float, float]) -> float:
        w, x, y, z = q
        siny = 2.0 * (w * y + x * z)
        cosy = 1.0 - 2.0 * (y * y + z * z)
        return math.degrees(math.atan2(siny, cosy))
    return _yaw_delta_deg(_q_yaw(k0.quaternion_wxyz), _q_yaw(k1.quaternion_wxyz)) / dt


class CutCriticIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    severity: Literal["error", "warning"]
    shot_id: Optional[str] = None
    message: str
    recommended_action: CutReworkAction


class CutCriticReport(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.cut-aesthetic-critic/1"] = Field(
        default="vidovo.cut-aesthetic-critic/1", alias="schema"
    )
    score: float = Field(ge=0.0, le=100.0)
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"]
    issues: list[CutCriticIssue] = Field(default_factory=list)
    defect_count: int = 0


def critique_cut_sequence(
    shots: Sequence[CandidateShotV2],
    *,
    required_subjects: Sequence[str] = (),
    max_angular_speed_deg_s: float = 55.0,
    min_shot_duration_ns: int = 1_000_000_000,
    edit_style_mode: Literal["continuity", "stylized_contrast"] = "continuity",
) -> CutCriticReport:
    if not shots:
        return CutCriticReport(
            score=0.0,
            status="FAIL",
            issues=[
                CutCriticIssue(
                    code="empty_sequence",
                    severity="error",
                    message="Sequence has zero shots",
                    recommended_action="ESCALATE_TO_USER",
                )
            ],
            defect_count=1,
        )

    issues: list[CutCriticIssue] = []
    seen_events: set[str] = set()
    scales: list[str] = []

    for shot in shots:
        scales.append(shot.shot_scale)
        vis_flag = "subject_out_of_frame" in shot.risk_flags or (
            shot.shot_quality_detail is not None
            and float(shot.shot_quality_detail.dimensions.get("subject_visibility", 100.0)) < 65.0
        )
        if vis_flag:
            issues.append(
                CutCriticIssue(
                    code="subject_out_of_frame",
                    severity="error",
                    shot_id=shot.shot_id,
                    message=f"{shot.shot_id}: subject visibility below framing threshold",
                    recommended_action="REFRAME_DIRECTION_FOV",
                )
            )
        if shot.source_range.duration_ns < min_shot_duration_ns:
            issues.append(
                CutCriticIssue(
                    code="incomplete_action_window",
                    severity="error",
                    shot_id=shot.shot_id,
                    message=f"{shot.shot_id}: duration {shot.source_range.duration_ns / 1e9:.2f}s too short",
                    recommended_action="EXTEND_EVENT_WINDOW",
                )
            )
        if isinstance(shot.motion_recipe, QuaternionTrajectory) and shot.motion_recipe.max_angular_speed_deg_s > max_angular_speed_deg_s:
            issues.append(
                CutCriticIssue(
                    code="excessive_camera_motion",
                    severity="error",
                    shot_id=shot.shot_id,
                    message=f"{shot.shot_id}: rotation {shot.motion_recipe.max_angular_speed_deg_s:.1f}deg/s exceeds {max_angular_speed_deg_s:.1f}deg/s",
                    recommended_action="SMOOTH_TRAJECTORY",
                )
            )
        if shot.event_id in seen_events:
            issues.append(
                CutCriticIssue(
                    code="duplicate_event_shot",
                    severity="warning",
                    shot_id=shot.shot_id,
                    message=f"{shot.shot_id}: duplicates already-used event {shot.event_id}",
                    recommended_action="DEDUPLICATE_OR_REPLACE",
                )
            )
        seen_events.add(shot.event_id)

    if len(shots) >= 3 and len(set(scales)) == 1:
        issues.append(
            CutCriticIssue(
                code="monotonous_shot_scale",
                severity="warning",
                message=f"All {len(shots)} shots share identical scale ({scales[0]})",
                recommended_action="SWAP_ALTERNATIVE_ANGLE_OR_PACE",
            )
        )

    role_first_idx: dict[str, int] = {}
    for idx, s in enumerate(shots):
        for r in s.shot_roles:
            role_first_idx.setdefault(r, idx)
    if (
        "CLOSURE" in role_first_idx
        and "PEAK" in role_first_idx
        and len(shots) >= 3
        and "CLOSURE" in shots[0].shot_roles
        and "HOOK" not in shots[0].shot_roles
        and "PEAK" not in shots[0].shot_roles
    ):
        issues.append(
            CutCriticIssue(
                code="narrative_order_inverted",
                severity="warning",
                message="Closure-only shot placed at opening ahead of Peak",
                recommended_action="REORDER_NARRATIVE_SEQUENCE",
            )
        )

    if required_subjects:
        present = set().union(*(set(s.subject_ids) for s in shots))
        missing = [req for req in required_subjects if req not in present]
        if missing:
            issues.append(
                CutCriticIssue(
                    code="missing_required_subject",
                    severity="error",
                    message=f"User-requested subject(s) missing from cut: {missing}",
                    recommended_action="RETRIEVE_REQUIRED_SUBJECT",
                )
            )

    # --- v1.19 Professional Editing Law Checks (BV1iSL16hEQT, BV1QpYP6UEj4, BV1g56sBHExS) ---
    for idx, shot in enumerate(shots):
        # 1. Wide-angle (>90 deg) human edge-distortion check
        if isinstance(shot.framing_recipe, ViewpointRecipe):
            if (
                shot.framing_recipe.hfov_deg > 90.0
                and shot.subject_ids
                and "wide_edge_face_distortion" in shot.risk_flags
            ):
                issues.append(
                    CutCriticIssue(
                        code="wide_edge_face_distortion",
                        severity="warning",
                        shot_id=shot.shot_id,
                        message=(
                            f"{shot.shot_id}: human subject near outer 15% edge under wide HFOV "
                            f"({shot.framing_recipe.hfov_deg:.1f}deg)"
                        ),
                        recommended_action="CENTER_WIDE_SUBJECT",
                    )
                )

        if idx == 0:
            continue
        prev = shots[idx - 1]
        shared_subjects = set(prev.subject_ids) & set(shot.subject_ids)
        same_scene = (prev.asset_id == shot.asset_id) or bool(shared_subjects)

        if same_scene and isinstance(prev.framing_recipe, ViewpointRecipe) and isinstance(shot.framing_recipe, ViewpointRecipe):
            yaw_diff = abs(_yaw_delta_deg(prev.framing_recipe.yaw_deg, shot.framing_recipe.yaw_deg))
            # 2. 180-degree Axis Rule check (BV1iSL16hEQT, BV1Zp4y1a7ah)
            if (
                "axis_crossed_180" in shot.risk_flags
                or (shared_subjects and 150.0 <= yaw_diff <= 180.0 and "REACTION" not in shot.shot_roles)
            ):
                issues.append(
                    CutCriticIssue(
                        code="axis_crossing_180",
                        severity="error",
                        shot_id=shot.shot_id,
                        message=(
                            f"{shot.shot_id}: 180-degree axis crossing detected relative to {prev.shot_id} "
                            f"(yaw_delta={yaw_diff:.1f}deg)"
                        ),
                        recommended_action="FIX_AXIS_CROSSING",
                    )
                )
            # 3. 30-degree Jump-Cut Rule check (BV1iSL16hEQT) — skipped in intentional stylized_contrast mode
            elif (
                edit_style_mode == "continuity"
                and prev.shot_scale == shot.shot_scale
                and yaw_diff < 30.0
                and abs(prev.framing_recipe.hfov_deg - shot.framing_recipe.hfov_deg) < 12.0
            ):
                issues.append(
                    CutCriticIssue(
                        code="jump_cut_30deg",
                        severity="error",
                        shot_id=shot.shot_id,
                        message=(
                            f"{shot.shot_id}: <30deg jump cut from {prev.shot_id} "
                            f"(yaw_delta={yaw_diff:.1f}deg, identical scale {shot.shot_scale})"
                        ),
                        recommended_action="FIX_JUMP_CUT_30DEG",
                    )
                )
        elif same_scene and "axis_crossed_180" in shot.risk_flags:
            issues.append(
                CutCriticIssue(
                    code="axis_crossing_180",
                    severity="error",
                    shot_id=shot.shot_id,
                    message=f"{shot.shot_id}: 180-degree axis crossing flagged on planar cut after {prev.shot_id}",
                    recommended_action="FIX_AXIS_CROSSING",
                )
            )

        # 4. Motion-direction reversal check in continuity mode (BV1g56sBHExS)
        if edit_style_mode == "continuity":
            v_prev = _trajectory_yaw_direction(prev)
            v_curr = _trajectory_yaw_direction(shot)
            if abs(v_prev) >= 12.0 and abs(v_curr) >= 12.0 and (v_prev * v_curr) < 0.0:
                issues.append(
                    CutCriticIssue(
                        code="motion_direction_mismatch",
                        severity="warning",
                        shot_id=shot.shot_id,
                        message=(
                            f"{shot.shot_id}: abrupt pan direction reversal from {prev.shot_id} "
                            f"({v_prev:.1f}deg/s -> {v_curr:.1f}deg/s)"
                        ),
                        recommended_action="ALIGN_MOTION_DIRECTION",
                    )
                )

    mean_q = sum(0.5 * s.event_value + 0.5 * s.shot_quality for s in shots) / len(shots)
    err_count = sum(1 for i in issues if i.severity == "error")
    warn_count = sum(1 for i in issues if i.severity == "warning")
    score = max(0.0, min(100.0, mean_q - 14.0 * err_count - 5.0 * warn_count))
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"] = (
        "FAIL" if err_count > 0 else ("PASS_WITH_GAP" if warn_count > 0 else "PASS")
    )
    return CutCriticReport(score=round(score, 2), status=status, issues=issues, defect_count=len(issues))


def run_bounded_aesthetic_rework(
    initial_shots: Sequence[CandidateShotV2],
    *,
    candidate_pool: Sequence[CandidateShotV2] = (),
    broll_pool: Sequence[CandidateShotV2] = (),
    required_subjects: Sequence[str] = (),
    max_rounds: int = 3,
    min_quality_gain: float = 1.0,
    max_angular_speed_deg_s: float = 55.0,
    edit_style_mode: Literal["continuity", "stylized_contrast"] = "continuity",
) -> dict[str, Any]:
    spatial_engine = SpatialHighlightEngineV2()
    planar_engine = PlanarHighlightEngine()

    current = list(initial_shots)
    initial_report = critique_cut_sequence(
        current,
        required_subjects=required_subjects,
        max_angular_speed_deg_s=max_angular_speed_deg_s,
        edit_style_mode=edit_style_mode,
    )
    best_shots = list(current)
    best_report = initial_report
    history: list[dict[str, Any]] = []

    if initial_report.status == "PASS":
        return {
            "schema": "vidovo.autonomous-rework-receipt/1",
            "outcome": "ACCEPTED_FIRST_PASS",
            "rounds_used": 0,
            "before_score": initial_report.score,
            "after_score": initial_report.score,
            "before_defects": initial_report.defect_count,
            "after_defects": initial_report.defect_count,
            "defect_fix_rate": 1.0,
            "shots": [s.model_dump(mode="json", by_alias=True) for s in best_shots],
            "final_report": best_report.model_dump(mode="json", by_alias=True),
            "history": history,
        }

    for round_idx in range(1, max(1, max_rounds) + 1):
        report = critique_cut_sequence(
            current,
            required_subjects=required_subjects,
            max_angular_speed_deg_s=max_angular_speed_deg_s,
            edit_style_mode=edit_style_mode,
        )
        if report.status == "PASS" or not report.issues:
            break

        issue = report.issues[0]
        updated = list(current)
        action = issue.recommended_action

        if action == "REFRAME_DIRECTION_FOV" and issue.shot_id:
            for i, s in enumerate(updated):
                if s.shot_id == issue.shot_id:
                    repaired = (
                        spatial_engine.repair_shot(s, "WIDEN_FOV")
                        if s.engine == "SPATIAL"
                        else planar_engine.repair_shot(s, "WIDEN_CROP")
                    )
                    updated[i] = repaired.model_copy(
                        update={"risk_flags": [f for f in repaired.risk_flags if f != "subject_out_of_frame"]}
                    )
                    break
        elif action == "EXTEND_EVENT_WINDOW" and issue.shot_id:
            for i, s in enumerate(updated):
                if s.shot_id == issue.shot_id:
                    updated[i] = (
                        spatial_engine.repair_shot(s, "CHANGE_BOUNDARY", context={"pad_ns": 600_000_000})
                        if s.engine == "SPATIAL"
                        else planar_engine.repair_shot(s, "EXTEND_BOUNDARY", context={"pad_ns": 600_000_000})
                    )
                    break
        elif action == "SMOOTH_TRAJECTORY" and issue.shot_id:
            for i, s in enumerate(updated):
                if s.shot_id == issue.shot_id:
                    updated[i] = (
                        spatial_engine.repair_shot(s, "SMOOTH_MOTION")
                        if s.engine == "SPATIAL"
                        else planar_engine.repair_shot(s, "SMOOTH_CROP_PATH")
                    )
                    break
        elif action == "DEDUPLICATE_OR_REPLACE" and issue.shot_id:
            used_events = {s.event_id for s in updated if s.shot_id != issue.shot_id}
            replacement = next(
                (c for c in sorted(candidate_pool, key=lambda x: x.event_value, reverse=True) if c.event_id not in used_events),
                None,
            )
            if replacement is not None:
                updated = [replacement if s.shot_id == issue.shot_id else s for s in updated]
            elif len(updated) > 1:
                updated = [s for s in updated if s.shot_id != issue.shot_id]
        elif action == "SWAP_ALTERNATIVE_ANGLE_OR_PACE":
            used_ids = {s.shot_id for s in updated}
            cur_scale = updated[0].shot_scale
            alt = next(
                (c for c in sorted(candidate_pool, key=lambda x: x.shot_quality, reverse=True) if c.shot_id not in used_ids and c.shot_scale != cur_scale),
                None,
            )
            if alt is not None and len(updated) >= 2:
                updated[1] = alt
        elif action == "REORDER_NARRATIVE_SEQUENCE":
            updated = sorted(
                updated,
                key=lambda s: (
                    2 if ("CLOSURE" in s.shot_roles and "HOOK" not in s.shot_roles and "PEAK" not in s.shot_roles) else (0 if "HOOK" in s.shot_roles else 1)
                ),
            )
        elif action == "RETRIEVE_REQUIRED_SUBJECT":
            present = set().union(*(set(s.subject_ids) for s in updated))
            missing = [req for req in required_subjects if req not in present]
            if missing:
                match = next(
                    (
                        c
                        for c in sorted(candidate_pool, key=lambda x: x.event_value, reverse=True)
                        if any(m in c.subject_ids for m in missing) and c.shot_id not in {s.shot_id for s in updated}
                    ),
                    None,
                )
                if match is not None:
                    updated[-1] = match
        elif action == "FIX_AXIS_CROSSING" and issue.shot_id:
            for i, s in enumerate(updated):
                if s.shot_id == issue.shot_id:
                    prev_s = updated[i - 1] if i > 0 else None
                    # 360° Spatial fix: re-pick same-hemisphere viewpoint (+45 deg from prev instead of opposite side)
                    if (
                        s.engine == "SPATIAL"
                        and isinstance(s.framing_recipe, ViewpointRecipe)
                        and prev_s is not None
                        and isinstance(prev_s.framing_recipe, ViewpointRecipe)
                    ):
                        fixed_yaw = ((prev_s.framing_recipe.yaw_deg + 45.0 + 180.0) % 360.0) - 180.0
                        fixed_vp = s.framing_recipe.model_copy(update={"yaw_deg": round(fixed_yaw, 2)})
                        updated[i] = s.model_copy(
                            update={
                                "framing_recipe": fixed_vp,
                                "risk_flags": [f for f in s.risk_flags if f != "axis_crossed_180"],
                            }
                        )
                    else:
                        # Planar or fallback fix: insert a neutral empty/B-Roll shot between the two shots
                        used_ids = {x.shot_id for x in updated}
                        neutral = next(
                            (
                                b
                                for b in (*broll_pool, *candidate_pool)
                                if b.shot_id not in used_ids and (not b.subject_ids or "B_ROLL" in b.shot_roles)
                            ),
                            None,
                        )
                        if neutral is not None and i > 0:
                            updated[i] = s.model_copy(
                                update={"risk_flags": [f for f in s.risk_flags if f != "axis_crossed_180"]}
                            )
                            updated.insert(i, neutral)
                    break
        elif action == "FIX_JUMP_CUT_30DEG" and issue.shot_id:
            for i, s in enumerate(updated):
                if s.shot_id == issue.shot_id and isinstance(s.framing_recipe, ViewpointRecipe):
                    new_yaw = ((s.framing_recipe.yaw_deg + 42.0 + 180.0) % 360.0) - 180.0
                    new_hfov = max(48.0, s.framing_recipe.hfov_deg - 16.0) if s.framing_recipe.hfov_deg > 72.0 else min(106.0, s.framing_recipe.hfov_deg + 18.0)
                    new_scale = "MCU" if s.shot_scale in ("WS", "MS") else "WS"
                    updated[i] = s.model_copy(
                        update={
                            "shot_scale": new_scale,
                            "framing_recipe": s.framing_recipe.model_copy(
                                update={"yaw_deg": round(new_yaw, 2), "hfov_deg": round(new_hfov, 2)}
                            ),
                        }
                    )
                    break
        elif action == "CENTER_WIDE_SUBJECT" and issue.shot_id:
            for i, s in enumerate(updated):
                if s.shot_id == issue.shot_id and isinstance(s.framing_recipe, ViewpointRecipe):
                    updated[i] = s.model_copy(
                        update={
                            "framing_recipe": s.framing_recipe.model_copy(
                                update={"projection_mode": "panini"}
                            ),
                            "risk_flags": [f for f in s.risk_flags if f != "wide_edge_face_distortion"],
                        }
                    )
                    break
        elif action == "ALIGN_MOTION_DIRECTION" and issue.shot_id:
            for i, s in enumerate(updated):
                if s.shot_id == issue.shot_id and s.engine == "SPATIAL":
                    updated[i] = spatial_engine.repair_shot(s, "SMOOTH_MOTION")
                    break

        next_report = critique_cut_sequence(
            updated,
            required_subjects=required_subjects,
            max_angular_speed_deg_s=max_angular_speed_deg_s,
            edit_style_mode=edit_style_mode,
        )
        gain = round(next_report.score - report.score, 2)
        history.append(
            {
                "round": round_idx,
                "issue_code": issue.code,
                "action": action,
                "before_score": report.score,
                "after_score": next_report.score,
                "gain": gain,
            }
        )
        if next_report.score > best_report.score or next_report.defect_count < best_report.defect_count:
            best_shots = list(updated)
            best_report = next_report
        current = updated

        if next_report.status == "PASS":
            break
        if gain < min_quality_gain and next_report.defect_count >= report.defect_count:
            break

    fixed = max(0, initial_report.defect_count - best_report.defect_count)
    fix_rate = round(fixed / initial_report.defect_count, 4) if initial_report.defect_count > 0 else 1.0
    outcome = (
        "REWORKED_PASS"
        if best_report.status == "PASS"
        else ("REWORKED_IMPROVED" if best_report.score > initial_report.score else "ESCALATED_KEEP_BEST")
    )
    return {
        "schema": "vidovo.autonomous-rework-receipt/1",
        "outcome": outcome,
        "rounds_used": len(history),
        "before_score": initial_report.score,
        "after_score": best_report.score,
        "before_defects": initial_report.defect_count,
        "after_defects": best_report.defect_count,
        "defect_fix_rate": fix_rate,
        "shots": [s.model_dump(mode="json", by_alias=True) for s in best_shots],
        "final_report": best_report.model_dump(mode="json", by_alias=True),
        "history": history,
    }
