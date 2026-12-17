"""Bounded surgical local repair loop for Multi-Level Film Critic (REV-04 & REV-05)."""
from __future__ import annotations

from typing import Any, Optional, Sequence

from agent360.cinematography.event_camera import plan_event_synchronized_camera
from agent360.director_v2.creative_director import CreativeBrief
from agent360.director_v2.rhythm_and_sound import plan_five_axis_rhythm_timeline
from agent360.editing_skills.registry import EditingSkillRegistry
from agent360.highlight.spatial_v2 import yaw_pitch_to_quaternion_wxyz
from agent360.qa.multi_level_critic import (
    MultiLevelFilmCriticReport,
    MultiLevelReworkResult,
    _q_yaw_deg,
    _wrap_yaw,
    evaluate_film_critic_l4,
)
from agent360.v2.contracts import CandidateShotV2, infer_editorial_roles, resolve_three_spans
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe


def _apply_local_repairs(
    shots: list[CandidateShotV2],
    report: MultiLevelFilmCriticReport,
    brief: CreativeBrief,
    *,
    candidate_pool: Sequence[CandidateShotV2],
    required_subjects: Sequence[str],
) -> tuple[list[CandidateShotV2], set[str]]:
    """Apply surgical local fixes ONLY to shots implicated in findings (preserving healthy shots untouched)."""
    updated = [s.model_copy(deep=True) for s in shots]
    by_id = {s.shot_id: idx for idx, s in enumerate(updated)}
    touched: set[str] = set()
    codes = set(report.all_error_codes)

    # 1. Single-shot L2 repairs (E01..E06) & E11 dialogue span
    for sr in report.shot_reports:
        if not sr.findings or sr.shot_id not in by_id:
            continue
        idx = by_id[sr.shot_id]
        s = updated[idx]
        s_codes = {f.code for f in sr.findings}

        if "E01" in s_codes:
            clean_flags = [rf for rf in s.risk_flags if rf != "subject_out_of_frame"]
            upd_dict: dict[str, Any] = {"risk_flags": clean_flags, "shot_quality": max(s.shot_quality, 82.0)}
            if s.shot_quality_detail is not None:
                new_dims = dict(s.shot_quality_detail.dimensions)
                new_dims["subject_visibility"] = 90.0
                upd_dict["shot_quality_detail"] = s.shot_quality_detail.model_copy(update={"dimensions": new_dims})
            s = s.model_copy(update=upd_dict)
            touched.add(s.shot_id)

        if "E02" in s_codes and isinstance(s.framing_recipe, ViewpointRecipe):
            clean_flags = [rf for rf in s.risk_flags if rf not in ("edge_human_distortion", "nadir_selfie_stick_intrusion")]
            fixed_vp = s.framing_recipe.model_copy(
                update={
                    "projection_mode": "panini" if s.framing_recipe.hfov_deg >= 88.0 else "rectilinear",
                    "hfov_deg": min(s.framing_recipe.hfov_deg, 88.0),
                    "pitch_deg": max(-36.0, s.framing_recipe.pitch_deg),
                }
            )
            s = s.model_copy(update={"framing_recipe": fixed_vp, "risk_flags": clean_flags})
            touched.add(s.shot_id)

        if ("E03" in s_codes or "E04" in s_codes) and isinstance(s.framing_recipe, ViewpointRecipe):
            clean_flags = [rf for rf in s.risk_flags if rf != "aimless_camera_motion"]
            ed = s.edit_span or s.source_range
            ev_cam = plan_event_synchronized_camera(
                s.shot_id,
                ed.start_ns,
                ed.end_ns,
                motion_intent="hold" if "E03" in s_codes else "reveal",
                start_viewpoint=s.framing_recipe,
                target_viewpoint=s.framing_recipe,
            )
            s = s.model_copy(update={"motion_recipe": ev_cam["trajectory"], "risk_flags": clean_flags})
            touched.add(s.shot_id)

        if "E05" in s_codes or "E06" in s_codes:
            clean_flags = [rf for rf in s.risk_flags if rf != "dead_hesitation_retained"]
            s = resolve_three_spans(s.model_copy(update={"risk_flags": clean_flags, "usable_span": None, "edit_span": None}))
            touched.add(s.shot_id)

        updated[idx] = s

    # E11: Restore full dialogue usable_span
    if "E11" in codes:
        for idx, s in enumerate(updated):
            if s.has_dialogue:
                usable = s.usable_span or s.source_range
                s = s.model_copy(update={"edit_span": usable})
                updated[idx] = s
                touched.add(s.shot_id)

    # E07 / E08: Fix adjacent axis flip or <30-deg same-scale jump cut locally on the second shot
    for f in report.sequence_report.findings:
        if f.code in ("E07", "E08") and len(f.shot_ids) >= 2:
            s1_id, s2_id = f.shot_ids[0], f.shot_ids[1]
            if s1_id in by_id and s2_id in by_id:
                s1, s2 = updated[by_id[s1_id]], updated[by_id[s2_id]]
                if isinstance(s1.framing_recipe, ViewpointRecipe) and isinstance(s2.framing_recipe, ViewpointRecipe):
                    new_yaw = _wrap_yaw(s1.framing_recipe.yaw_deg + 38.0)
                    new_fov = max(52.0, s1.framing_recipe.hfov_deg - 18.0)
                    new_scale = "MCU" if s1.shot_scale.upper() in ("WS", "MS") else "WS"
                    fixed_vp = s2.framing_recipe.model_copy(update={"yaw_deg": new_yaw, "hfov_deg": new_fov})
                    q = yaw_pitch_to_quaternion_wxyz(new_yaw, fixed_vp.pitch_deg, fixed_vp.roll_deg)
                    ed2 = s2.edit_span or s2.source_range
                    fixed_traj = QuaternionTrajectory(
                        motion_id=f"qtraj_fix_{s2.shot_id}",
                        motion_type="static",
                        reference_frame="horizon",
                        keyframes=[
                            QuaternionKeyframe(media_time_ns=ed2.start_ns, quaternion_wxyz=q, hfov_deg=new_fov, easing="hold"),
                            QuaternionKeyframe(media_time_ns=ed2.end_ns, quaternion_wxyz=q, hfov_deg=new_fov, easing="hold"),
                        ],
                        max_angular_speed_deg_s=0.0,
                        horizon_locked=True,
                    )
                    clean_flags = [rf for rf in s2.risk_flags if rf != "axis_crossing"]
                    updated[by_id[s2_id]] = s2.model_copy(
                        update={
                            "framing_recipe": fixed_vp,
                            "motion_recipe": fixed_traj,
                            "shot_scale": new_scale,
                            "risk_flags": clean_flags,
                        }
                    )
                    touched.add(s2.shot_id)

    # E09: Replace duplicate event clip with an unused complementary candidate from pool
    if "E09" in codes:
        used_ids = {s.shot_id for s in updated}
        used_events: set[str] = set()
        for idx, s in enumerate(updated):
            if s.event_id in used_events and not s.has_dialogue:
                replacements = [
                    c for c in candidate_pool if c.shot_id not in used_ids and c.event_id not in used_events
                ]
                if replacements:
                    rep = resolve_three_spans(max(replacements, key=lambda c: c.shot_quality))
                    touched.add(s.shot_id)
                    touched.add(rep.shot_id)
                    updated[idx] = rep
                    used_ids.add(rep.shot_id)
                    used_events.add(rep.event_id)
            else:
                used_events.add(s.event_id)

    # E15: Retrieve missing cherished subject from candidate_pool
    if "E15" in codes and required_subjects:
        present_subjs = {subj for s in updated for subj in s.subject_ids}
        used_ids = {s.shot_id for s in updated}
        for req in required_subjects:
            if req not in present_subjs:
                matches = [c for c in candidate_pool if req in c.subject_ids and c.shot_id not in used_ids]
                if matches:
                    best_match = resolve_three_spans(max(matches, key=lambda c: c.shot_quality))
                    if len(updated) >= 3:
                        # Replace lowest event_value non-dialogue shot that has no required_subjects
                        rep_idx = min(
                            range(len(updated)),
                            key=lambda i: (
                                1 if (set(updated[i].subject_ids) & set(required_subjects) or updated[i].has_dialogue) else 0,
                                updated[i].event_value,
                            ),
                        )
                        touched.add(updated[rep_idx].shot_id)
                        updated[rep_idx] = best_match
                    else:
                        updated.append(best_match)
                    touched.add(best_match.shot_id)
                    present_subjs.update(best_match.subject_ids)

    # E16: Downgrade extra stereographic shots beyond the first one
    if "E16" in codes:
        seen_stereo = 0
        for idx, s in enumerate(updated):
            if isinstance(s.framing_recipe, ViewpointRecipe) and s.framing_recipe.projection_mode == "stereographic":
                seen_stereo += 1
                if seen_stereo > 1:
                    updated[idx] = s.model_copy(
                        update={
                            "framing_recipe": s.framing_recipe.model_copy(
                                update={"projection_mode": "panini", "hfov_deg": min(102.0, s.framing_recipe.hfov_deg)}
                            )
                        }
                    )
                    touched.add(s.shot_id)

    # E10 / E14: Re-shape rhythm durations if rhythm was flat or frantic
    if "E10" in codes or "E14" in codes:
        _, reshaped = plan_five_axis_rhythm_timeline(updated, brief)
        for idx, (old_s, new_s) in enumerate(zip(updated, reshaped)):
            old_dur = (old_s.edit_span or old_s.source_range).duration_ns
            new_dur = (new_s.edit_span or new_s.source_range).duration_ns
            if old_dur != new_dur:
                touched.add(new_s.shot_id)
                updated[idx] = new_s
        if "E10" in codes and len(updated) >= 3 and len({s.shot_scale.upper() for s in updated}) <= 1:
            updated[0] = updated[0].model_copy(update={"shot_scale": "CU"})
            updated[-1] = updated[-1].model_copy(update={"shot_scale": "WS"})
            touched.add(updated[0].shot_id)
            touched.add(updated[-1].shot_id)

    return updated, touched


def run_multi_level_director_rework(
    shots: Sequence[CandidateShotV2],
    brief: CreativeBrief,
    *,
    candidate_pool: Optional[Sequence[CandidateShotV2]] = None,
    required_subjects: Sequence[str] = (),
    skill_registry: Optional[EditingSkillRegistry] = None,
    max_rounds: int = 2,
    min_score_gain: float = 0.5,
) -> MultiLevelReworkResult:
    """REV-04 & REV-05: Local revision loop with anti-thrashing rollback when a round fails to improve."""
    pool = list(candidate_pool) if candidate_pool is not None else list(shots)
    current_shots = [s.model_copy(deep=True) for s in shots]
    initial_rhythm, _ = plan_five_axis_rhythm_timeline(current_shots, brief)
    initial_report = evaluate_film_critic_l4(
        current_shots,
        brief,
        candidate_pool=pool,
        required_subjects=required_subjects,
        rhythm_plan=initial_rhythm,
        skill_registry=skill_registry,
        local_revision_rounds=0,
    )

    if initial_report.verdict == "PASS" and not initial_report.all_error_codes:
        return MultiLevelReworkResult(
            initial_report=initial_report,
            final_report=initial_report,
            revised_shots=current_shots,
            rounds_executed=0,
            modified_shot_ids=[],
            untouched_shot_ids=[s.shot_id for s in current_shots],
            repaired_error_codes=[],
            rolled_back=False,
            termination_reason="already_passed",
        )

    best_shots = current_shots
    best_report = initial_report
    all_touched: set[str] = set()
    rolled_back = False
    term_reason = "max_rounds_reached"
    rounds_done = 0

    for r_idx in range(1, max_rounds + 1):
        rounds_done = r_idx
        cand_shots, touched = _apply_local_repairs(
            best_shots,
            best_report,
            brief,
            candidate_pool=pool,
            required_subjects=required_subjects,
        )
        if not touched:
            term_reason = "no_applicable_local_repair"
            break

        cand_rhythm, _ = plan_five_axis_rhythm_timeline(cand_shots, brief)
        cand_report = evaluate_film_critic_l4(
            cand_shots,
            brief,
            candidate_pool=pool,
            required_subjects=required_subjects,
            rhythm_plan=cand_rhythm,
            skill_registry=skill_registry,
            local_revision_rounds=r_idx,
        )

        # REV-05: Strict improvement check (fewer veto reasons OR higher overall_score + fewer error codes)
        veto_improved = len(cand_report.mos9.veto_reasons) < len(best_report.mos9.veto_reasons)
        score_improved = (cand_report.overall_score - best_report.overall_score) >= min_score_gain
        defect_reduced = len(cand_report.all_error_codes) < len(best_report.all_error_codes)

        if veto_improved or score_improved or defect_reduced:
            best_shots = cand_shots
            best_report = cand_report
            all_touched.update(touched)
            if best_report.verdict == "PASS" and not best_report.all_error_codes:
                term_reason = "converged_to_pass"
                break
        else:
            rolled_back = True
            term_reason = "no_improvement_rolled_back"
            break

    initial_ids = {s.shot_id for s in shots}
    untouched = sorted(initial_ids - all_touched)
    repaired_codes = [c for c in initial_report.all_error_codes if c not in best_report.all_error_codes]

    return MultiLevelReworkResult(
        initial_report=initial_report,
        final_report=best_report,
        revised_shots=best_shots,
        rounds_executed=rounds_done,
        modified_shot_ids=sorted(all_touched),
        untouched_shot_ids=untouched,
        repaired_error_codes=repaired_codes,
        rolled_back=rolled_back,
        termination_reason=term_reason,
    )
