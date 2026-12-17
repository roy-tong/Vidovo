"""Comprehensive tests for Vidovo v1.19-v1.21 optimizations (P0 + P1 + P2 from 18 Bilibili creator guides)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest
from typer.testing import CliRunner

from agent360.cinematography.dialogue_multicam import (
    SpeakerPosition,
    SpeakerTurn,
    plan_360_dialogue_multicam,
)
from agent360.cinematography.fov_optimizer import optimize_fov_and_framing
from agent360.cinematography.learn_edit import (
    apply_rhythm_profile_to_brief,
    deconstruct_reference_shots,
    deconstruct_reference_video,
    list_edit_profiles,
    load_edit_profile,
    save_edit_profile,
)
from agent360.cinematography.motion_presets import build_motion_preset, override_preset_direction
from agent360.cinematography.phase_camera import plan_phase_aware_camera_trajectory
from agent360.cli import app as cli_app
from agent360.director_v2.audio_renderer import render_silence_before_drop_mix
from agent360.director_v2.creative_director import build_causal_creative_brief
from agent360.director_v2.global_optimizer import MURCH_NARRATIVE_WEIGHTS, score_global_sequence
from agent360.director_v2.intent import EditIntentContractV2
from agent360.director_v2.planner import compute_phase_aware_trim_window
from agent360.discovery_v2 import build_discovery_v2_report
from agent360.highlight.spatial_v2 import yaw_pitch_to_quaternion_wxyz
from agent360.qa.aesthetic_critic import critique_cut_sequence, run_bounded_aesthetic_rework
from agent360.understanding.shot_selection import (
    analyze_frame_quality_gate,
    classify_broll_pool,
    split_mixed_camera_moves,
    trim_dead_pauses_and_hesitation,
)
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
from agent360.v2.recipes import (
    CropBox,
    CropRecipe,
    QuaternionKeyframe,
    QuaternionTrajectory,
    TransformKeyframe,
    TransformTrajectory,
    ViewpointRecipe,
)


def _make_spatial_shot(
    shot_id: str,
    *,
    asset_id: str = "asset_360",
    event_id: str = "ev_1",
    start_ns: int = 0,
    end_ns: int = 3_000_000_000,
    yaw_deg: float = 0.0,
    hfov_deg: float = 82.0,
    scale: str = "MS",
    roles: list[str] | None = None,
    subjects: list[str] | None = None,
    risk_flags: list[str] | None = None,
    yaw_end_deg: float | None = None,
    categories: list[str] | None = None,
) -> CandidateShotV2:
    q0 = yaw_pitch_to_quaternion_wxyz(yaw_deg, 0.0, 0.0)
    q1 = yaw_pitch_to_quaternion_wxyz(yaw_deg if yaw_end_deg is None else yaw_end_deg, 0.0, 0.0)
    vp = ViewpointRecipe(
        recipe_id=f"vp_{shot_id}",
        yaw_deg=yaw_deg,
        pitch_deg=0.0,
        hfov_deg=hfov_deg,
        vfov_deg=55.0,
    )
    traj = QuaternionTrajectory(
        motion_id=f"qtraj_{shot_id}",
        motion_type="pan_tilt" if yaw_end_deg is not None else "static",
        keyframes=[
            QuaternionKeyframe(media_time_ns=start_ns, quaternion_wxyz=q0, hfov_deg=hfov_deg),
            QuaternionKeyframe(media_time_ns=end_ns, quaternion_wxyz=q1, hfov_deg=hfov_deg),
        ],
    )
    return CandidateShotV2(
        shot_id=shot_id,
        asset_id=asset_id,
        event_id=event_id,
        engine="SPATIAL",
        projection_ref=f"proj_{asset_id}",
        framing_recipe_ref=vp.recipe_id,
        motion_recipe_ref=traj.motion_id,
        source_range=TimeRangeV2(start_ns=start_ns, end_ns=end_ns),
        shot_roles=roles or ["ACTION"],  # type: ignore[arg-type]
        shot_scale=scale,  # type: ignore[arg-type]
        subject_ids=subjects if subjects is not None else ["person_a"],
        categories=categories or ["action"],
        event_value=82.0,
        shot_quality=84.0,
        framing_recipe=vp,
        motion_recipe=traj,
        risk_flags=risk_flags or [],
    )


def _make_planar_shot(
    shot_id: str,
    *,
    asset_id: str = "asset_flat",
    event_id: str = "ev_flat",
    roles: list[str] | None = None,
    subjects: list[str] | None = None,
    risk_flags: list[str] | None = None,
) -> CandidateShotV2:
    cr = CropRecipe(recipe_id=f"cr_{shot_id}", crop=CropBox())
    tr = TransformTrajectory(
        motion_id=f"tr_{shot_id}",
        keyframes=[
            TransformKeyframe(media_time_ns=0, cx=0.5, cy=0.5, width=1.0, height=1.0),
            TransformKeyframe(media_time_ns=3_000_000_000, cx=0.5, cy=0.5, width=1.0, height=1.0),
        ],
    )
    return CandidateShotV2(
        shot_id=shot_id,
        asset_id=asset_id,
        event_id=event_id,
        engine="PLANAR",
        projection_ref=f"proj_{asset_id}",
        framing_recipe_ref=cr.recipe_id,
        motion_recipe_ref=tr.motion_id,
        source_range=TimeRangeV2(start_ns=0, end_ns=3_000_000_000),
        shot_roles=roles or ["ACTION"],  # type: ignore[arg-type]
        shot_scale="MS",
        subject_ids=subjects if subjects is not None else ["person_a"],
        categories=["action"],
        event_value=80.0,
        shot_quality=82.0,
        framing_recipe=cr,
        motion_recipe=tr,
        risk_flags=risk_flags or [],
    )


def test_p0_phase_camera_easing_hold_direction_lock_and_wide_face_guard() -> None:
    vp = ViewpointRecipe(recipe_id="vp_1", yaw_deg=15.0, pitch_deg=0.0, hfov_deg=86.0, vfov_deg=55.0)
    traj = plan_phase_aware_camera_trajectory(
        "s1",
        vp,
        0,
        4_000_000_000,
        motion_type="reveal",
        reference_frame="direction_lock",
        hold_start_ns=400_000_000,
        hold_end_ns=400_000_000,
    )
    assert traj.reference_frame == "direction_lock"
    assert traj.horizon_locked is True
    assert traj.keyframes[0].easing == "hold"
    assert any(kf.easing == "ease_in_out" for kf in traj.keyframes)
    assert traj.keyframes[-2].easing == "hold"

    # Composition-offset-preserving follow keeps chosen anchor offset instead of forcing center
    follow_traj = plan_phase_aware_camera_trajectory(
        "s2",
        vp,
        0,
        2_000_000_000,
        subject_track=[
            {"media_time_ns": 0, "yaw_deg": 0.0, "pitch_deg": 0.0},
            {"media_time_ns": 2_000_000_000, "yaw_deg": 20.0, "pitch_deg": 0.0},
        ],
        motion_type="follow",
        anchor_offset_yaw_deg=12.0,
    )
    assert len(follow_traj.keyframes) >= 2

    # Wide-angle (>90 deg) human face guard clamps large lead_room & recommends Panini
    opt = optimize_fov_and_framing(
        [{"yaw_deg": 0.0, "pitch_deg": 0.0, "angular_radius_rad": 0.08}],
        desired_hfov_deg=104.0,
        lead_room_deg=14.0,
        subject_is_human=True,
    )
    assert opt["wide_face_centered"] is True
    assert abs(opt["yaw_deg"]) <= 4.1
    assert opt["recommended_projection"] == "panini"


def test_p0_frame_quality_gate_dead_pause_trim_mixed_move_split_and_broll_pool() -> None:
    # Overexposed white frame must be rejected
    white_frame = np.full((64, 64, 3), 255, dtype=np.uint8)
    bad = analyze_frame_quality_gate([white_frame, white_frame])
    assert bad.verdict == "QUALITY_REJECTED"
    assert "overexposed_clipped" in bad.defects

    # Sharp textured well-exposed frame passes
    rng = np.random.default_rng(42)
    good_frame = rng.integers(70, 190, size=(64, 64, 3), dtype=np.uint8)
    good = analyze_frame_quality_gate([good_frame, good_frame])
    assert good.verdict == "PASS"

    # Dead-pause trimming removes pre/post-action stillness
    samples = [
        (0, 0.02),
        (500_000_000, 0.03),
        (1_200_000_000, 0.65),
        (2_200_000_000, 0.72),
        (3_000_000_000, 0.02),
        (4_000_000_000, 0.01),
    ]
    trim = trim_dead_pauses_and_hesitation(samples, 0, 4_000_000_000)
    assert trim["trimmed"] is True
    assert trim["trimmed_start_ns"] >= 900_000_000
    assert trim["trimmed_end_ns"] <= 2_600_000_000

    # Wired into compute_phase_aware_trim_window
    shot = _make_spatial_shot("s_trim", start_ns=0, end_ns=4_000_000_000)
    w_start, w_end = compute_phase_aware_trim_window(shot, 2_000_000_000, motion_samples=samples)
    assert w_start >= 900_000_000 and w_end <= 2_600_000_000

    # Mixed push-pull / pan-then-zoom camera move splits cleanly
    vels = [
        (0, 15.0, 0.0),
        (500_000_000, 16.0, 0.0),
        (1_200_000_000, 0.0, 14.0),
        (2_400_000_000, 0.0, 12.0),
    ]
    segs = split_mixed_camera_moves(vels, 0, 2_500_000_000)
    assert len(segs) == 2
    assert segs[0]["dominant_move"] == "pan" and segs[1]["dominant_move"] == "zoom"

    # B-Roll empty shot pool classification & discovery_v2 integration
    events = [
        {"event_id": "e_act", "start_ns": 0, "end_ns": 3_000_000_000, "subjects": ["alice"], "categories": ["action"]},
        {
            "event_id": "e_sunset",
            "start_ns": 4_000_000_000,
            "end_ns": 7_000_000_000,
            "subjects": [],
            "categories": ["visual", "scenery"],
            "description": "Golden sunset mountain ridge aerial view",
            "motion_energy": 0.15,
        },
    ]
    pool = classify_broll_pool(events)
    assert pool["count"] == 1
    assert "e_sunset" in pool["by_function"]["neutral_axis_fix"]
    disc = build_discovery_v2_report(events)
    assert disc["broll_empty_shot_pool"]["count"] == 1


def test_p0_director_rhythm_formulas_multi_act_murch_and_silence_before_drop(tmp_path: Path) -> None:
    shots = [
        _make_spatial_shot("s1", event_id="e1", scale="CU", roles=["HOOK", "ACTION"], categories=["action"]),
        _make_spatial_shot("s2", event_id="e2", scale="MCU", roles=["BUILD_UP"], categories=["action", "emotion"]),
        _make_spatial_shot("s3", event_id="e3", scale="WS", roles=["PEAK"], categories=["action", "visual"]),
        _make_spatial_shot("s4", event_id="e4", scale="EWS", roles=["CLOSURE"], categories=["visual"]),
    ]
    intent = EditIntentContractV2(
        task_prompt="Cut a 2-minute travel highlight with emotional pacing",
        scene_profile="travel",
        target_duration_ns=120_000_000_000,
        pace="medium",
        max_shots=6,
    )
    brief = build_causal_creative_brief(intent, shots, rhythm_formula="two_short_one_long")
    assert brief.multi_act_structure is True
    assert brief.rhythm_formula == "two_short_one_long"
    assert any(b.preferred_duration_bucket == "short" for b in brief.beats)
    assert any(b.preferred_duration_bucket == "long" for b in brief.beats)
    assert any(b.visual_expansion_shots >= 3 for b in brief.beats)

    # Murch narrative weights prioritize emotion/story over rigid continuity
    assert MURCH_NARRATIVE_WEIGHTS.w_e > MURCH_NARRATIVE_WEIGHTS.w_c * 4
    total_score, _ = score_global_sequence(
        shots[: len(brief.beats)],
        brief.beats,
        intent,
        weights=MURCH_NARRATIVE_WEIGHTS,
        edit_style_mode="stylized_contrast",
    )
    assert total_score > 0.0

    # Real FFmpeg Silence-Before-Drop audio rendering test
    src_wav = tmp_path / "music.wav"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4.0",
            str(src_wav),
        ],
        check=True,
    )
    out_m4a = tmp_path / "drop_mix.m4a"
    receipt = render_silence_before_drop_mix(
        src_wav,
        out_m4a,
        total_duration_s=4.0,
        silence_start_s=1.2,
        silence_end_s=2.4,
        include_bass_drop_sfx=True,
    )
    assert out_m4a.is_file()
    assert receipt["status"] == "RENDERED"
    assert receipt["burst_rms"] > receipt["silence_tail_rms"] * 3.0


def test_p0_aesthetic_critic_axis_180_jump_cut_30deg_and_rework() -> None:
    # 1. 180-degree axis crossing on 360 spatial shots -> auto-reworked to same hemisphere
    s1 = _make_spatial_shot("s1", event_id="e1", yaw_deg=0.0, scale="WS")
    s2_cross = _make_spatial_shot("s2", event_id="e2", yaw_deg=175.0, scale="MCU")
    rep = critique_cut_sequence([s1, s2_cross])
    assert any(i.code == "axis_crossing_180" for i in rep.issues)
    rework = run_bounded_aesthetic_rework([s1, s2_cross], max_rounds=3)
    assert rework["outcome"] in ("REWORKED_PASS", "REWORKED_IMPROVED")
    assert rework["after_defects"] < rework["before_defects"]

    # 2. Planar 180-degree axis crossing -> auto-reworked by inserting neutral B-Roll shot
    p1 = _make_planar_shot("p1", event_id="ep1")
    p2 = _make_planar_shot("p2", event_id="ep2", risk_flags=["axis_crossed_180"])
    broll = _make_planar_shot("broll_1", event_id="eb1", roles=["B_ROLL"], subjects=[])
    p_rework = run_bounded_aesthetic_rework([p1, p2], broll_pool=[broll], max_rounds=3)
    assert len(p_rework["shots"]) == 3
    assert p_rework["shots"][1]["shot_id"] == "broll_1"

    # 3. <30deg identical-scale jump cut flagged in continuity mode, allowed in stylized_contrast
    j1 = _make_spatial_shot("j1", event_id="ej1", yaw_deg=10.0, hfov_deg=80.0, scale="MS")
    j2 = _make_spatial_shot("j2", event_id="ej2", yaw_deg=18.0, hfov_deg=82.0, scale="MS")
    jc_rep = critique_cut_sequence([j1, j2], edit_style_mode="continuity")
    assert any(i.code == "jump_cut_30deg" for i in jc_rep.issues)
    sty_rep = critique_cut_sequence([j1, j2], edit_style_mode="stylized_contrast")
    assert not any(i.code == "jump_cut_30deg" for i in sty_rep.issues)
    jc_rework = run_bounded_aesthetic_rework([j1, j2], max_rounds=3)
    assert jc_rework["after_defects"] < jc_rework["before_defects"]

    # 4. Wide-angle edge face distortion -> switched to Panini projection
    w1 = _make_spatial_shot("w1", event_id="ew1", hfov_deg=104.0, risk_flags=["wide_edge_face_distortion"])
    w_rework = run_bounded_aesthetic_rework([w1], max_rounds=2)
    assert w_rework["shots"][0]["framing_recipe"]["projection_mode"] == "panini"


def test_p1_motion_presets_and_360_dialogue_multicam() -> None:
    preset = build_motion_preset("shot_1", "tilt_down_reveal", 0, 3_000_000_000, base_yaw_deg=10.0)
    assert preset.direction_modified is False
    assert len(preset.trajectory.keyframes) >= 4
    overridden = override_preset_direction(preset, new_yaw_deg=-75.0, new_pitch_deg=-5.0)
    assert overridden.direction_modified is True
    assert overridden.target_yaw_deg == -75.0
    assert "updated" in overridden.update_prompt.lower()

    # 360° Single-Audio Multi-Speaker Shot-Reverse-Shot with Listener Reaction
    plan = plan_360_dialogue_multicam(
        "asset_360_chat",
        speakers=[
            SpeakerPosition(speaker_id="alice", yaw_deg=-30.0, pitch_deg=0.0),
            SpeakerPosition(speaker_id="bob", yaw_deg=35.0, pitch_deg=0.0),
        ],
        turns=[
            SpeakerTurn(speaker_id="alice", start_ns=0, end_ns=7_000_000_000, text="Long story about the trip..."),
            SpeakerTurn(speaker_id="bob", start_ns=7_000_000_000, end_ns=10_000_000_000, text="Totally agree!"),
        ],
    )
    assert plan["audio_track_policy"] == "continuous_locked_master"
    assert plan["reaction_cut_count"] >= 1
    assert plan["cut_count"] >= 4
    assert plan["axis_safe"] is True


def test_p2_learn_edit_deconstruction_profile_and_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Pattern classification from shot durations
    p_2s1l = deconstruct_reference_shots([0.8, 0.9, 3.2, 0.7, 0.8, 3.5], profile_name="vlog_2s1l")
    assert p_2s1l.detected_pattern == "two_short_one_long"
    p_ramp = deconstruct_reference_shots([0.4, 0.55, 0.75, 2.5], profile_name="ramp_release")
    assert p_ramp.detected_pattern == "ramp_out_release"

    # 2. Save/Load/List & Apply to CreativeBrief
    store = tmp_path / "edit_profiles"
    save_edit_profile(p_2s1l, store)
    assert list_edit_profiles(store) == ["vlog_2s1l"]
    loaded = load_edit_profile("vlog_2s1l", store)
    assert loaded.shot_count == 6

    shots = [
        _make_spatial_shot("s1", event_id="e1"),
        _make_spatial_shot("s2", event_id="e2"),
        _make_spatial_shot("s3", event_id="e3"),
    ]
    intent = EditIntentContractV2(task_prompt="Travel reel", target_duration_ns=15_000_000_000)
    brief = build_causal_creative_brief(intent, shots)
    adapted = apply_rhythm_profile_to_brief(loaded, brief)
    assert "vlog_2s1l" in adapted.rationale

    # 3. Real reference video deconstruction via PyAV + CLI `vidovo learn-edit`
    ref_mp4 = tmp_path / "ref_cuts.mp4"
    # Build a 2-second video that switches from dark blue to bright orange at t=1.0s (clear hard cut!)
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x102080:s=160x90:r=10:d=1.0",
            "-f",
            "lavfi",
            "-i",
            "color=c=0xf0a010:s=160x90:r=10:d=1.0",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(ref_mp4),
        ],
        check=True,
    )
    decon = deconstruct_reference_video(ref_mp4, profile_name="real_ref_2cuts", sample_fps=5.0)
    assert decon.shot_count == 2

    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(tmp_path / "runtime"))
    runner = CliRunner()
    res = runner.invoke(cli_app, ["learn-edit", str(ref_mp4), "--save", "my_ref"])
    assert res.exit_code == 0, res.output
    res_list = runner.invoke(cli_app, ["edit-profiles"])
    assert res_list.exit_code == 0 and "my_ref" in res_list.output
    res_show = runner.invoke(cli_app, ["edit-profile", "my_ref"])
    assert res_show.exit_code == 0 and "real_ref_2cuts" not in res_show.output and "my_ref" in res_show.output
