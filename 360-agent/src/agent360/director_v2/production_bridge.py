"""P0-1, P0-3 & P2-8 (v1.23): Production Pipeline Bridge for AI Director, Post-Render Pixel Verifier & Color Match.

Connects the v1.19-v1.22 AI Director stack (CreativeBrief, ShotGroupSequencePlan, 5-Axis Rhythm &
6-Layer Sound, EditingSkillRegistry, Multi-Level Critic) and v1.23 Post-Render Pixel Verifier +
Cross-Shot Color Matcher directly into ``mixed_pipeline``, ``edit_pipeline``, and ``planar_pipeline``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional, Sequence

from agent360.director_v2.creative_director import CreativeBrief, build_causal_creative_brief
from agent360.creative import CreativeProjectStore
from agent360.director_v2.intent import EditIntentContractV2, parse_edit_intent_v2
from agent360.director_v2.rhythm_and_sound import FiveAxisRhythmAndSoundPlan, plan_five_axis_rhythm_timeline
from agent360.director_v2.sequence_groups import ShotGroupSequencePlan, plan_shot_groups
from agent360.editing_skills.registry import EditingSkillRegistry
from agent360.jobs import JobManifest
from agent360.qa.multi_level_critic import (
    MultiLevelFilmCriticReport,
    evaluate_film_critic_l4,
    run_multi_level_director_rework,
)
from agent360.qa.post_render_verifier import (
    SequencePixelVerificationReport,
    _sample_mp4_rgb_frames,
    inject_post_render_findings_into_candidates,
    verify_rendered_sequence_pixels,
)
from agent360.qa.rework_compare import write_rework_comparison
from agent360.understanding.shot_selection import measure_clip_complexity_and_motion_energy
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2, infer_editorial_roles
from agent360.v2.recipes import CropRecipe, TransformKeyframe, TransformTrajectory, ViewpointRecipe, QuaternionKeyframe, QuaternionTrajectory
from uep.color import compute_cross_shot_color_match


#: Where a value on a synthesized candidate came from. Only MEASURED counts as
#: evidence in the Film Critic; DEFAULTED/UNKNOWN raise E17 (VID-171).
PROVENANCE_MEASURED = "MEASURED"
PROVENANCE_DEFAULTED = "DEFAULTED"
PROVENANCE_UNKNOWN = "UNKNOWN"


def _with_provenance(
    cand: CandidateShotV2, values: dict[str, Any], provenance: dict[str, str],
) -> CandidateShotV2:
    merged = dict(cand.field_provenance)
    merged.update(provenance)
    values["field_provenance"] = merged
    return cand.model_copy(update=values)


def enrich_candidates_with_measured_dynamics(
    candidates: Sequence[CandidateShotV2],
) -> list[CandidateShotV2]:
    """P1-6: Populate real frame-decoded ``information_complexity`` and ``motion_energy`` on candidates."""
    enriched: list[CandidateShotV2] = []
    for cand in candidates:
        upd: dict[str, Any] = {"editorial_roles": infer_editorial_roles(cand)}
        provenance: dict[str, str] = {}
        if cand.source_path and Path(cand.source_path).is_file():
            dyn = measure_clip_complexity_and_motion_energy(
                Path(cand.source_path),
                cand.source_range.start_ns,
                cand.source_range.end_ns,
                max_samples=6,
            )
            upd["information_complexity"] = dyn["information_complexity"]
            upd["motion_energy"] = dyn["motion_energy"]
            provenance.update({
                "information_complexity": PROVENANCE_MEASURED,
                "motion_energy": PROVENANCE_MEASURED,
            })
        enriched.append(_with_provenance(cand, upd, provenance) if provenance else cand.model_copy(update=upd))
    return enriched


def _synthesize_candidate_from_rendered_shot(shot: dict[str, Any], idx: int) -> CandidateShotV2:
    """Adapt a legacy spatial or planar rendered shot dict into CandidateShotV2 for unified post-render audit."""
    sid = str(shot.get("shot_id") or f"shot_{idx + 1:03d}")
    engine = "PLANAR" if str(shot.get("engine", "")).upper() == "PLANAR" or (shot.get("recipe", {}).get("backend") == "ffmpeg-flat-trim") else "SPATIAL"
    rec = shot.get("recipe") or {}
    sr = rec.get("source_range_ns") or [0, max(800_000_000, int((shot.get("quality") or {}).get("video_duration_ns") or 2_000_000_000))]
    s0, s1 = int(sr[0]), max(int(sr[0]) + 1, int(sr[1]))
    out_p = str(shot.get("output") or "")
    measured = bool(out_p and Path(out_p).is_file())
    dyn = (
        measure_clip_complexity_and_motion_energy(out_p, 0, None, max_samples=5)
        if measured
        else {"information_complexity": 0.5, "motion_energy": 0.35}
    )
    inherited = shot.get("provenance") if isinstance(shot.get("provenance"), dict) else {}

    def _prov(field: str, *, present: bool, default: str = PROVENANCE_DEFAULTED) -> str:
        # Values carried by the rendered-shot record keep the planner's own
        # provenance when it declared one; otherwise their origin is unknown.
        if present:
            return str(inherited.get(field) or PROVENANCE_UNKNOWN)
        return default

    execution_recipe_provenance = PROVENANCE_MEASURED if shot.get("camera") or rec else PROVENANCE_DEFAULTED
    prov: dict[str, str] = {
        "event_value": _prov("event_value", present="event_value" in shot),
        "shot_quality": _prov("shot_quality", present="shot_quality" in shot),
        # Roles assigned by list position are a sequencing placeholder, not an
        # observed narrative structure.
        "shot_roles": PROVENANCE_DEFAULTED,
        "information_complexity": PROVENANCE_MEASURED if measured else PROVENANCE_DEFAULTED,
        "motion_energy": PROVENANCE_MEASURED if measured else PROVENANCE_DEFAULTED,
        # Recipes are decoded from the actual execution record when available.
        "framing_recipe": execution_recipe_provenance,
        "motion_recipe": execution_recipe_provenance,
    }

    if engine == "PLANAR":
        fr = CropRecipe(
            recipe_id=f"crop_{sid}",
            aspect_ratio="16:9",
            crop_box_xywh=(0.0, 0.0, 1.0, 1.0),
        )
        mr = TransformTrajectory(
            motion_id=f"ttraj_{sid}",
            motion_type="static",
            keyframes=[
                TransformKeyframe(media_time_ns=s0, cx=0.5, cy=0.5, width=1.0, height=1.0),
                TransformKeyframe(media_time_ns=s1, cx=0.5, cy=0.5, width=1.0, height=1.0),
            ],
        )
        return CandidateShotV2(
            shot_id=sid,
            asset_id=str(rec.get("asset_id") or "asset_0"),
            source_path=out_p or None,
            projection_ref="rectilinear",
            engine="PLANAR",
            event_id=str(shot.get("candidate_id") or f"ev_{idx}"),
            source_range=TimeRangeV2(start_ns=s0, end_ns=s1),
            edit_span=TimeRangeV2(start_ns=s0, end_ns=s1),
            event_value=float(shot.get("event_value", 75.0)),
            shot_quality=float(shot.get("shot_quality", 82.0)),
            shot_roles=["ESTABLISHING"] if idx == 0 else (["CLOSURE"] if idx >= 2 else ["ACTION"]),
            categories=["visual", "action"],
            framing_recipe_ref=fr.recipe_id,
            motion_recipe_ref=mr.motion_id,
            framing_recipe=fr,
            motion_recipe=mr,
            information_complexity=dyn["information_complexity"],
            motion_energy=dyn["motion_energy"],
            field_provenance=prov,
        )

    cam = shot.get("camera") or {}
    proj = str(cam.get("projection") or "rectilinear")
    if proj not in ("rectilinear", "panini", "fisheye", "stereographic"):
        proj = "rectilinear"
    kfs_raw = cam.get("keyframes") or []
    hfov_deg = 90.0
    if kfs_raw and "hfov_rad" in kfs_raw[0]:
        import math
        hfov_deg = round(math.degrees(float(kfs_raw[0]["hfov_rad"])), 2)
    vp = ViewpointRecipe(
        recipe_id=f"vp_{sid}",
        viewpoint_type="subject_view",
        direction_xyz=(0.0, 0.0, 1.0),
        yaw_deg=0.0,
        pitch_deg=0.0,
        hfov_deg=min(155.0, max(35.0, hfov_deg)),
        vfov_deg=round(min(130.0, max(20.0, hfov_deg * 9.0 / 16.0)), 2),
        ifov_rad_per_px=0.001,
        effective_sampling_ratio=1.0,
        aspect_ratio="16:9",
        projection_mode=proj,  # type: ignore[arg-type]
    )
    q_kfs = [
        QuaternionKeyframe(
            media_time_ns=int(k.get("media_time_ns", s0)),
            quaternion_wxyz=tuple(float(x) for x in (k.get("quaternion_wxyz") or [1.0, 0.0, 0.0, 0.0])),  # type: ignore[arg-type]
            hfov_deg=min(155.0, max(35.0, round(float(k.get("hfov_rad", 1.57)) * 57.29578, 2))),
            easing=str(k.get("easing", "linear")) if str(k.get("easing", "linear")) in ("linear", "ease_in_out", "cubic_bezier", "hold") else "linear",  # type: ignore[arg-type]
        )
        for k in kfs_raw
    ]
    if not q_kfs:
        q_kfs = [
            QuaternionKeyframe(media_time_ns=s0, quaternion_wxyz=(1.0, 0.0, 0.0, 0.0), hfov_deg=hfov_deg, easing="hold"),
            QuaternionKeyframe(media_time_ns=s1, quaternion_wxyz=(1.0, 0.0, 0.0, 0.0), hfov_deg=hfov_deg, easing="hold"),
        ]
    # Deduplicate timestamps
    dedup_q: dict[int, QuaternionKeyframe] = {k.media_time_ns: k for k in q_kfs}
    ordered_q = [dedup_q[t] for t in sorted(dedup_q)]
    ref_frame = str(cam.get("reference_frame") or "horizon")
    if ref_frame not in ("horizon", "stabilized_sphere", "camera_body", "direction_lock"):
        ref_frame = "horizon"
    qt = QuaternionTrajectory(
        motion_id=f"qt_{sid}",
        motion_type="static" if len(ordered_q) <= 1 else "follow",
        reference_frame=ref_frame,  # type: ignore[arg-type]
        keyframes=ordered_q,
        max_angular_speed_deg_s=12.0,
        horizon_locked=(ref_frame in ("horizon", "direction_lock")),
    )
    return CandidateShotV2(
        shot_id=sid,
        asset_id=str(rec.get("asset_id") or "asset_0"),
        source_path=out_p or None,
        projection_ref="equirectangular",
        engine="SPATIAL",
        event_id=str(shot.get("candidate_id") or f"ev_{idx}"),
        source_range=TimeRangeV2(start_ns=s0, end_ns=s1),
        edit_span=TimeRangeV2(start_ns=s0, end_ns=s1),
        event_value=float(shot.get("event_value", 78.0)),
        shot_quality=float(shot.get("shot_quality", 84.0)),
        shot_roles=["ESTABLISHING"] if idx == 0 else (["CLOSURE"] if idx >= 2 else ["PEAK"]),
        categories=["action", "spatial"],
        framing_recipe_ref=vp.recipe_id,
        motion_recipe_ref=qt.motion_id,
        framing_recipe=vp,
        motion_recipe=qt,
        information_complexity=dyn["information_complexity"],
        motion_energy=dyn["motion_energy"],
        field_provenance=prov,
    )


def audit_rendered_shots_with_director(
    rendered_shots: Sequence[dict[str, Any]],
    *,
    job: JobManifest,
    renders_dir: Path,
    selected_candidates: Optional[Sequence[CandidateShotV2]] = None,
    candidate_pool: Optional[Sequence[CandidateShotV2]] = None,
    brief: Optional[CreativeBrief] = None,
    group_plan: Optional[ShotGroupSequencePlan] = None,
    rhythm_plan: Optional[FiveAxisRhythmAndSoundPlan] = None,
) -> dict[str, Any]:
    """Execute post-render pixel verification, cross-shot color match, 5-axis rhythm/6-layer sound plan,
    and L1-L5 Multi-Level Film Critic across ANY production pipeline (spatial, planar, or mixed).
    """
    renders_dir = Path(renders_dir)
    renders_dir.mkdir(parents=True, exist_ok=True)
    rendered_shots = [
        shot
        for shot in rendered_shots
        if shot.get("render_status") == "RENDERED"
        and Path(str(shot.get("output") or "")).is_file()
    ]

    active_cands = (
        list(selected_candidates)
        if selected_candidates is not None
        else [_synthesize_candidate_from_rendered_shot(s, i) for i, s in enumerate(rendered_shots)]
    )
    pool_cands = list(candidate_pool) if candidate_pool is not None else active_cands
    cands_by_id = {c.shot_id: c for c in [*pool_cands, *active_cands]}

    intent_v2: EditIntentContractV2 = parse_edit_intent_v2(
        job.task,
        target_duration_seconds=job.output.target_duration_seconds,
        aspect_ratio=job.output.aspect_ratio if job.output.aspect_ratio in ("16:9", "9:16", "1:1") else "16:9",
        preferences=job.preferences,
    )
    eff_brief = brief or build_causal_creative_brief(intent_v2, pool_cands)
    eff_groups = group_plan or plan_shot_groups(eff_brief, pool_cands, intent=intent_v2)
    eff_rhythm = rhythm_plan or plan_five_axis_rhythm_timeline(active_cands, eff_brief)[0]

    # 1. Post-Render Real Pixel Verification
    pixel_report: SequencePixelVerificationReport = verify_rendered_sequence_pixels(
        rendered_shots,
        candidates_by_id=cands_by_id,
    )
    render_to_cand = {
        str(s.get("shot_id")): str(s.get("candidate_id") or s.get("shot_id"))
        for s in rendered_shots
    }
    pixel_enriched_cands = inject_post_render_findings_into_candidates(
        active_cands,
        pixel_report,
        render_id_to_candidate_id=render_to_cand,
    )

    # 2. Cross-Shot Exposure & White-Balance Matching Plan (P2-8)
    rgb_samples: dict[str, Any] = {}
    for s in rendered_shots:
        sid = str(s.get("shot_id") or "")
        out_p = Path(str(s.get("output") or ""))
        sampled = _sample_mp4_rgb_frames(out_p, max_samples=2)
        if sid and sampled:
            rgb_samples[sid] = sampled[len(sampled) // 2]
    color_match_plan = compute_cross_shot_color_match(rgb_samples)

    # 3. Full L1-L5 Multi-Level Film Critic with EditingSkillRegistry
    reg = EditingSkillRegistry.load_default()
    film_critic: MultiLevelFilmCriticReport = evaluate_film_critic_l4(
        pixel_enriched_cands,
        eff_brief,
        candidate_pool=pool_cands,
        required_subjects=intent_v2.include_subjects,
        group_plan=eff_groups,
        rhythm_plan=eff_rhythm,
        skill_registry=reg,
        has_technical_hard_error=pixel_report.has_technical_hard_error,
    )

    # VID-174: when a previous pixel report exists, record whether this rework
    # actually improved the rendered pixels before overwriting the report.
    rework_comparison = write_rework_comparison(renders_dir, pixel_report)

    # Persist structured director & post-render receipts
    (renders_dir / "creative_brief.json").write_text(
        eff_brief.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8"
    )
    (renders_dir / "shot_group_plan.json").write_text(
        eff_groups.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8"
    )
    (renders_dir / "rhythm_sound_plan.json").write_text(
        eff_rhythm.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8"
    )
    (renders_dir / "pixel_verification.json").write_text(
        pixel_report.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8"
    )
    (renders_dir / "film_critic_report.json").write_text(
        film_critic.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8"
    )
    (renders_dir / "color_match_plan.json").write_text(
        json.dumps(color_match_plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    creative_store = CreativeProjectStore(renders_dir.parent)
    for candidate in active_cands:
        creative_store.ensure_candidate(candidate)
    creative_project_path = renders_dir.parent / "creative_project.json"
    job.stage_refs["creative_project"] = str(creative_project_path)

    return {
        "creative_brief": eff_brief,
        "shot_group_plan": eff_groups,
        "rhythm_sound_plan": eff_rhythm,
        "pixel_verification": pixel_report,
        "film_critic": film_critic,
        "color_match_plan": color_match_plan,
        "pixel_enriched_candidates": pixel_enriched_cands,
        "rework_comparison": rework_comparison,
        "creative_project_revision": creative_store.load().revision,
    }
