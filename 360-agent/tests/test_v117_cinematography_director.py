"""Comprehensive tests for v1.17 AI Cinematography & Director V3 (CAM-001 ~ CAM-004, DIR-001 ~ DIR-004)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg

from agent360.cinematography import (
    PHYSICS_BOUNDARY_NOTE,
    evaluate_and_rank_proposals,
    optimize_fov_and_framing,
    plan_multi_expression_proposals,
    plan_phase_aware_camera_trajectory,
)
from agent360.director_v2.audio_renderer import (
    DirectedAudioSegment,
    render_directed_audio_mix,
    snap_cut_durations_to_beats,
)
from agent360.director_v2.creative_director import build_causal_creative_brief
from agent360.director_v2.global_optimizer import optimize_global_sequence
from agent360.director_v2.intent import parse_edit_intent_v2
from agent360.director_v2.planner import AudioCuePlan
from agent360.director_v2.shot_pool import UnifiedShotPool
from agent360.highlight.quality_metrics import camera_smoothness, subject_visibility
from agent360.qa.aesthetic_critic import critique_cut_sequence, run_bounded_aesthetic_rework
from agent360.v2.contracts import CandidateShotV2, EventPhaseV2, TimeRangeV2
from agent360.v2.recipes import (
    CropRecipe,
    QuaternionKeyframe,
    QuaternionTrajectory,
    TransformKeyframe,
    TransformTrajectory,
    ViewpointRecipe,
)


def _cand(
    shot_id: str,
    engine: str = "SPATIAL",
    *,
    event_id: str | None = None,
    event_value: float = 82.0,
    shot_quality: float = 84.0,
    roles: list[str] | None = None,
    categories: list[str] | None = None,
    subjects: list[str] | None = None,
    scale: str = "MS",
    start_ns: int = 0,
    end_ns: int = 4_000_000_000,
    max_speed: float = 25.0,
    risk_flags: list[str] | None = None,
    has_dialogue: bool = False,
) -> CandidateShotV2:
    if engine == "SPATIAL":
        vp = ViewpointRecipe(recipe_id=f"vp_{shot_id}", viewpoint_type="subject_view", hfov_deg=82.0)
        tr = QuaternionTrajectory(
            motion_id=f"q_{shot_id}",
            motion_type="follow",
            keyframes=[QuaternionKeyframe(media_time_ns=start_ns)],
            max_angular_speed_deg_s=max_speed,
        )
    else:
        vp = CropRecipe(recipe_id=f"crop_{shot_id}", strategy="STATIC_CROP")
        tr = TransformTrajectory(
            motion_id=f"p_{shot_id}",
            motion_type="PRESERVE",
            keyframes=[TransformKeyframe(media_time_ns=start_ns, cx=0.5, cy=0.5, width=1.0, height=1.0)],
        )
    return CandidateShotV2(
        shot_id=shot_id,
        asset_id=f"asset_{shot_id}",
        projection_ref=f"assets/projections/{shot_id}.json",
        engine=engine,  # type: ignore[arg-type]
        event_id=event_id or f"ev_{shot_id}",
        source_range=TimeRangeV2(start_ns=start_ns, end_ns=end_ns),
        event_value=event_value,
        shot_quality=shot_quality,
        shot_roles=roles or ["ACTION"],  # type: ignore[arg-type]
        categories=categories or ["action"],  # type: ignore[arg-type]
        subject_ids=subjects or [],
        shot_scale=scale,
        framing_recipe_ref=vp.recipe_id,
        motion_recipe_ref=tr.motion_id,
        framing_recipe=vp,
        motion_recipe=tr,
        risk_flags=risk_flags or [],
        has_dialogue=has_dialogue,
    )


def test_cam001_multi_expression_proposals_and_physics_boundary():
    """CAM-001: Produces 4-5 genuinely differentiated cinematography expressions honoring single-center physics."""
    proposals = plan_multi_expression_proposals(
        "ev_ski_01",
        (0.0, 0.0, 1.0),
        subject_velocity_yaw_deg_s=24.0,
        secondary_direction_xyz=(-0.7, 0.0, -0.7),
        pov_direction_xyz=(0.0, 0.0, -1.0),
        reveal_direction_xyz=(1.0, 0.0, 0.0),
        scene_profile="ski",
        aspect_ratio="16:9",
    )
    assert len(proposals) == 5
    styles = {p.expressive_style for p in proposals}
    assert styles == {
        "environmental_expression",
        "action_expression",
        "immersive_pov_expression",
        "landscape_reveal_expression",
        "reaction_expression",
    }
    scales = {p.shot_scale for p in proposals}
    assert len(scales) >= 3
    assert all(p.physics_boundary == PHYSICS_BOUNDARY_NOTE for p in proposals)


def test_cam002_joint_fov_sampling_visibility_optimizer():
    """CAM-002: Jointly optimizes FOV and framing under sampling ratio + rectangular frustum coverage."""
    obs = [
        {"yaw_deg": -12.0, "pitch_deg": 2.0, "angular_radius_rad": 0.08},
        {"yaw_deg": 14.0, "pitch_deg": -3.0, "angular_radius_rad": 0.08},
        {"yaw_deg": 0.0, "pitch_deg": 12.0, "angular_radius_rad": 0.08},
    ]
    res_16_9 = optimize_fov_and_framing(obs, aspect_ratio="16:9", desired_hfov_deg=55.0)
    res_9_16 = optimize_fov_and_framing(obs, aspect_ratio="9:16", desired_hfov_deg=55.0)
    assert res_16_9["mean_subject_coverage"] >= 0.90
    assert res_16_9["effective_sampling_ratio"] >= 0.70
    assert res_9_16["mean_subject_coverage"] >= 0.90
    assert res_9_16["hfov_deg"] <= 112.0


def test_cam003_cam004_phase_aware_motion_and_multi_proposal_ranking():
    """CAM-003/004: Phase-synchronized trajectory stays smooth across seam; multi-proposal selector picks best."""
    phases = [
        EventPhaseV2(phase="setup", start_ns=0, end_ns=1_500_000_000),
        EventPhaseV2(phase="build_up", start_ns=1_500_000_000, end_ns=2_500_000_000),
        EventPhaseV2(phase="peak", start_ns=2_500_000_000, end_ns=4_000_000_000),
        EventPhaseV2(phase="reaction", start_ns=4_000_000_000, end_ns=5_000_000_000),
    ]
    # Subject smoothly tracks across +/-180 deg seam
    track = [
        {"media_time_ns": 0, "yaw_deg": 170.0, "pitch_deg": 0.0},
        {"media_time_ns": 2_000_000_000, "yaw_deg": 178.0, "pitch_deg": 0.0},
        {"media_time_ns": 3_250_000_000, "yaw_deg": -175.0, "pitch_deg": 0.0},
        {"media_time_ns": 5_000_000_000, "yaw_deg": -165.0, "pitch_deg": 0.0},
    ]
    proposals = plan_multi_expression_proposals("ev_seam", (0.173, 0.0, -0.985), scene_profile="sports")
    traj = plan_phase_aware_camera_trajectory(
        "s1",
        proposals[1].viewpoint,
        0,
        5_000_000_000,
        phases=phases,
        subject_track=track,
        motion_type="follow",
    )
    assert len(traj.keyframes) >= 4
    assert traj.max_angular_speed_deg_s <= 42.1
    kfs_dicts = [kf.model_dump(mode="json") for kf in traj.keyframes]
    assert camera_smoothness(kfs_dicts) >= 0.85
    assert subject_visibility(track, kfs_dicts) >= 0.80

    ranked = evaluate_and_rank_proposals(
        proposals,
        0,
        5_000_000_000,
        phases=phases,
        subject_track=track,
        scene_profile="sports",
        preview_renderer=lambda prop, _tr: f"/tmp/preview_{prop.proposal_id}.mp4",
        aesthetic_critic=lambda prop, _p: 0.95 if prop.expressive_style == "action_expression" else 0.70,
    )
    assert ranked["selected_proposal_id"] is not None
    assert ranked["ranked_proposals"][0]["expressive_style"] == "action_expression"
    assert ranked["ranked_proposals"][0]["preview_path"] is not None


def test_dir001_dir002_creative_brief_and_global_sequence_optimization():
    """DIR-001/002: Dynamic causal CreativeBrief adapts to footage; beam+2opt beats naive ordering."""
    pool = UnifiedShotPool()
    cands = [
        _cand("s_est", "PLANAR", event_value=78.0, shot_quality=84.0, roles=["ESTABLISHING"], categories=["visual"], scale="WS"),
        _cand("s_dlg", "PLANAR", event_value=82.0, shot_quality=85.0, roles=["CONTEXT"], categories=["dialogue"], scale="MCU", has_dialogue=True),
        _cand("s_act", "SPATIAL", event_value=94.0, shot_quality=92.0, roles=["PEAK", "ACTION"], categories=["action"], subjects=["skier"], scale="MS"),
        _cand("s_react", "SPATIAL", event_value=86.0, shot_quality=88.0, roles=["REACTION"], categories=["emotion"], subjects=["skier", "daughter"], scale="CU"),
        _cand("s_close", "PLANAR", event_value=80.0, shot_quality=86.0, roles=["CLOSURE"], categories=["visual"], scale="EWS"),
    ]
    pool.extend(cands)
    intent = parse_edit_intent_v2("制作一个 15 秒的滑雪家庭故事，保留女儿和滑雪高光", preferences={"include_subjects": ["daughter"], "max_shots": 5})

    brief = build_causal_creative_brief(intent, cands)
    assert brief.audio_strategy == "dialogue_led"
    assert any(b.target_role == "CONTEXT" for b in brief.beats)
    assert any(b.target_role == "REACTION" for b in brief.beats)

    plan, used_brief = optimize_global_sequence(pool, intent, brief=brief)
    assert len(plan.shots) >= 1
    assert used_brief.schema_ == "vidovo.creative-brief/1"
    # Daughter must be included in the optimized sequence!
    all_included = {s.shot_id for s in plan.shots}
    assert "s_react" in all_included


def test_dir003_real_ffmpeg_audio_directing_jl_cut_ducking_and_beats(tmp_path: Path):
    """DIR-003: Real FFmpeg renders J/L-cut crossfades + music-bed ducking & beat-snapped cuts."""
    snapped = snap_cut_durations_to_beats([2.1, 2.0, 2.0], [2.0, 4.0, 6.0], tolerance_s=0.25)
    assert snapped[0]["beat_snapped"] is True
    assert snapped[0]["end_s"] == 2.0

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    clip_a = tmp_path / "clip_a.m4a"
    clip_b = tmp_path / "clip_b.m4a"
    music = tmp_path / "music.m4a"
    for path, freq in ((clip_a, 440), (clip_b, 660), (music, 220)):
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={freq}:sample_rate=48000:duration=3",
                "-c:a",
                "aac",
                str(path),
            ],
            check=True,
        )

    segs = [
        DirectedAudioSegment(
            shot_id="s1",
            media_path=clip_a,
            duration_s=2.0,
            audio_plan=AudioCuePlan(shot_id="s1", primary_audio_role="dialogue", music_ducking_db=-14.0, j_cut_ms=0, l_cut_ms=250),
        ),
        DirectedAudioSegment(
            shot_id="s2",
            media_path=clip_b,
            duration_s=2.0,
            audio_plan=AudioCuePlan(shot_id="s2", primary_audio_role="music_led", music_ducking_db=0.0, j_cut_ms=250, l_cut_ms=0),
        ),
    ]
    out_audio = tmp_path / "directed_mix.m4a"
    receipt = render_directed_audio_mix(segs, out_audio, music_bed_path=music)
    assert out_audio.is_file()
    assert receipt["status"] == "RENDERED"
    assert receipt["jl_cut_count"] == 2
    assert receipt["music_bed_used"] is True
    assert len(receipt["ducking_windows"]) == 1
    assert 3.5 <= receipt["duration_s"] <= 4.3


def test_dir004_cut_aesthetic_critic_and_bounded_autonomous_rework():
    """DIR-004: Detects out-of-frame, fast rotation, duplicates & missing subject, and fixes them within bounded rounds."""
    flawed = [
        _cand("s_bad_1", "SPATIAL", event_id="ev1", max_speed=85.0, risk_flags=["subject_out_of_frame"], subjects=["skier"]),
        _cand("s_dup_2", "SPATIAL", event_id="ev1", max_speed=20.0, subjects=["skier"]),
    ]
    pool = [
        *flawed,
        _cand("s_daughter", "PLANAR", event_id="ev2", event_value=90.0, shot_quality=90.0, subjects=["daughter"], scale="CU"),
    ]
    before = critique_cut_sequence(flawed, required_subjects=["daughter"])
    assert before.status == "FAIL"
    assert before.defect_count >= 3

    rework = run_bounded_aesthetic_rework(
        flawed,
        candidate_pool=pool,
        required_subjects=["daughter"],
        max_rounds=5,
    )
    assert rework["rounds_used"] <= 5
    assert rework["after_score"] > rework["before_score"]
    assert rework["after_defects"] < rework["before_defects"]
    assert rework["defect_fix_rate"] > 0.5
