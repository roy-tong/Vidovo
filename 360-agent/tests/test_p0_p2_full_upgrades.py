"""Comprehensive tests for Vidovo P0, P1 (Track A), and P2 (Track B) upgrades."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from agent360.creative import CreativeLockError
from agent360.delivery_extras import (
    build_uep_subtitle_track,
    detect_speech_cleanup_candidates,
    extract_cover_candidates,
    write_srt_from_utterances,
)
from agent360.director_v2.audio_renderer import build_audio_cleaning_filter, clean_and_normalize_audio
from agent360.director_v2.creative_director import build_causal_creative_brief
from agent360.director_v2.intent import EditIntentContractV2
from agent360.dual_aspect import render_dual_aspect_cuts
from agent360.eval_v2.director_benchmarks import _make_benchmark_shot
from agent360.eval_v2.dirty_bench import _make_tilted_erp_frame, _write_synthetic_clip, run_dirty_to_cut_benchmark
from agent360.highlight.contracts import SHOT_QUALITY_DIMENSIONS, ShotDesign, ShotQuality, ViewpointSpec
from agent360.ingest_triage import triage_footage
from agent360.mcp_agent_native import apply_typed_shot_patch
from agent360.multi_angle_runtime import build_multi_angle_option_report
from agent360.planar.render_backend import build_planar_video_filter
from agent360.qa.multi_level_critic import evaluate_film_critic_l4
from agent360.skill_installer import install_all_skills, skill_text
from agent360.spatial_peek import peek_spatial_media
from agent360.task_versions import TaskVersionStore
from agent360.v2.recipes import CropRecipe, PlanarRenderPlanV2, TransformKeyframe, TransformTrajectory
from fractions import Fraction


def test_p0_multi_angle_no_road_self_attestation_and_no_redundant_reveal() -> None:
    natural = ShotDesign(
        shot_id="shot_nat",
        event_id="ev_01",
        scheme="natural",
        viewpoint=ViewpointSpec(
            viewpoint_id="vp_nat",
            event_id="ev_01",
            scheme="natural",
            direction_xyz=(0.64, -0.08, -0.76),
            yaw_deg=140.0,
            pitch_deg=-5.0,
            hfov_deg=90.0,
            vfov_deg=50.6,
            angle_class="front",
            shot_scale="wide",
            subject_visibility=0.8,
            composition_score=0.75,
            action_readability=0.8,
            environment_context=0.8,
            sampling_ratio=1.0,
            spherical_safety=0.9,
            utility=0.82,
        ),
        quality=ShotQuality(score=80.0, grade="preferred", dimensions={k: 0.8 for k in SHOT_QUALITY_DIMENSIONS}),
        status="SELECTED",
    )
    cinematic_same_yaw = ShotDesign(
        shot_id="shot_cin",
        event_id="ev_01",
        scheme="cinematic",
        viewpoint=ViewpointSpec(
            viewpoint_id="vp_cin",
            event_id="ev_01",
            scheme="cinematic",
            direction_xyz=(0.10, 0.0, 0.99),
            yaw_deg=6.0,
            pitch_deg=0.0,
            hfov_deg=68.0,
            vfov_deg=38.2,
            angle_class="front",
            shot_scale="medium",
            subject_visibility=0.8,
            composition_score=0.75,
            action_readability=0.8,
            environment_context=0.8,
            sampling_ratio=1.0,
            spherical_safety=0.9,
            utility=0.80,
        ),
        quality=ShotQuality(score=78.0, grade="acceptable", dimensions={k: 0.78 for k in SHOT_QUALITY_DIMENSIONS}),
        status="CANDIDATE",
    )
    report = build_multi_angle_option_report(
        event_id="ev_01",
        source_range_ns=(0, 3_000_000_000),
        base_yaw_deg=6.0,
        base_pitch_deg=0.0,
        existing_shots=[natural, cinematic_same_yaw],
        spatial_evidence={},
    )
    keys = [o["angle_key"] for o in report["options"]]
    # Must NOT self-attest road_pov as OBSERVED without explicit road evidence
    assert "road_pov" not in keys
    assert "alternate_view" in keys
    alt = next(o for o in report["options"] if o["angle_key"] == "alternate_view")
    assert alt["evidence_status"] == "INFERRED"
    # Must reject redundant dynamic_reveal colliding at yaw=6 deg with third_person_env
    assert "dynamic_reveal" not in keys
    assert any(r["reason"] == "redundant_with_environment_view" for r in report["rejected_options"])


def test_p0_severe_horizon_tilt_triggers_hard_veto_and_score_cap() -> None:
    shot = _make_benchmark_shot("s_tilted", "ev_tilt", risk_flags=("severe_horizon_tilt",))
    intent = EditIntentContractV2(task_prompt="骑行", scene_profile="sports", target_duration_ns=10_000_000_000, max_shots=1)
    brief = build_causal_creative_brief(intent, [shot])
    report = evaluate_film_critic_l4([shot], brief, candidate_pool=[shot])
    assert report.verdict == "FAIL"
    assert report.mos9.hard_fail_veto is True
    assert "E02_severe_horizon_tilt" in report.mos9.veto_reasons
    assert report.overall_score <= 59.0


def test_p1_typed_shot_patch_isolation_dry_run_and_lock(tmp_path: Path) -> None:
    s1 = _make_benchmark_shot("shot_1", "ev_1", yaw_deg=0.0)
    s2 = _make_benchmark_shot("shot_2", "ev_2", yaw_deg=15.0)
    s3 = _make_benchmark_shot("shot_3", "ev_3", yaw_deg=-40.0)
    vstore = TaskVersionStore(tmp_path)
    v1 = vstore.record_version(
        prompt="init",
        state={"shots": [s.model_dump(mode="json", by_alias=True) for s in (s1, s2, s3)]},
    )

    # Dry-run must not create a new version
    dry = apply_typed_shot_patch(
        tmp_path, "shot_2", base_version_id=v1["version_id"], yaw_deg=42.0, projection_mode="panini", dry_run=True
    )
    assert dry["status"] == "DRY_RUN"
    assert dry["untouched_shot_ids"] == ["shot_1", "shot_3"]
    assert vstore.current()["version_id"] == v1["version_id"]

    # Commit patches ONLY shot_2; shot_1 and shot_3 stay byte-identical
    applied = apply_typed_shot_patch(
        tmp_path, "shot_2", base_version_id=v1["version_id"], yaw_deg=42.0, projection_mode="panini", dry_run=False
    )
    assert applied["status"] == "APPLIED"
    cur_shots = vstore.current()["state"]["shots"]
    assert cur_shots[0] == s1.model_dump(mode="json", by_alias=True)
    assert cur_shots[2] == s3.model_dump(mode="json", by_alias=True)
    assert cur_shots[1]["framing_recipe"]["yaw_deg"] == 42.0
    assert cur_shots[1]["framing_recipe"]["projection_mode"] == "panini"

    # Lock shot_2 and verify subsequent mutation fails closed
    locked = apply_typed_shot_patch(tmp_path, "shot_2", lock=True, dry_run=False)
    assert locked["status"] == "LOCKED"
    with pytest.raises(CreativeLockError):
        apply_typed_shot_patch(tmp_path, "shot_2", yaw_deg=90.0, dry_run=False)


def test_p1_peek_triage_audio_clean_srt_covers_and_skills(tmp_path: Path) -> None:
    erp = _make_tilted_erp_frame(400, 200, tilt_deg=45.0)
    video = _write_synthetic_clip(tmp_path / "ride.mp4", erp, frames=10, with_audio=True)

    # Peek
    peek = peek_spatial_media(video, tmp_path / "peek", projection_override="EQUIRECTANGULAR")
    assert peek["schema"] == "vidovo.spatial-peek/1"
    assert Path(peek["contact_sheet_path"]).is_file()
    assert peek["view_count"] == 6
    assert peek["horizon_leveling"]["applied"] is True

    # Audio clean
    af = build_audio_cleaning_filter(target_lufs=-14.0)
    assert "afftdn" in af and "alimiter" in af and "loudnorm" in af
    clean_res = clean_and_normalize_audio(video, tmp_path / "cleaned.m4a")
    assert clean_res["status"] == "CLEANED"

    # Covers
    covers = extract_cover_candidates(video, tmp_path / "covers", top_k=2, aspect_ratios=("16:9", "9:16"))
    assert covers["schema"] == "vidovo.cover-candidates/1"
    assert covers["cover_count"] >= 1
    assert Path(covers["covers"][0]["files"]["16:9"]).is_file()
    assert Path(covers["covers"][0]["files"]["9:16"]).is_file()

    # Subtitles + speech cleanup
    utts = [
        {"start_ns": 0, "end_ns": 300_000_000, "text": "um"},
        {"start_ns": 1_400_000_000, "end_ns": 2_200_000_000, "text": "Hello world test"},
        {"start_ns": 2_400_000_000, "end_ns": 3_500_000_000, "text": "Hello world test again"},
    ]
    srt = write_srt_from_utterances(utts, tmp_path / "subs.srt")
    assert srt["status"] == "WRITTEN" and srt["cue_count"] == 3
    track = build_uep_subtitle_track(utts)
    assert track["kind"] == "subtitle" and len(track["cues"]) == 3
    cleanup = detect_speech_cleanup_candidates(utts)
    assert len(cleanup["filler_segments"]) == 1
    assert len(cleanup["pause_segments"]) == 1
    assert len(cleanup["false_starts"]) == 1

    # Modern skills install (includes editing-skills bundle)
    installed = install_all_skills(tmp_path / "skills")
    assert set(installed.keys()) == {"vidovo", "uep-interop", "editing-skills"}
    assert "peek_spatial_view" in skill_text("vidovo")
    assert "uep project convert" in skill_text("uep-interop")
    assert len(skill_text("editing-skills")) > 100


def test_p2_planar_deshake_dual_aspect_and_dirty_bench(tmp_path: Path) -> None:
    plan = PlanarRenderPlanV2(
        shot_id="p_stab",
        asset_id="a1",
        source_range_ns=(0, 2_000_000_000),
        output_width=1280,
        output_height=720,
        framing=CropRecipe(recipe_id="c1", strategy="STATIC_CROP"),
        motion=TransformTrajectory(
            motion_id="m1",
            motion_type="STABILIZATION",
            stabilization_strength=0.35,
            keyframes=[TransformKeyframe(media_time_ns=0, cx=0.5, cy=0.5, width=0.9, height=0.9)],
        ),
    )
    vf = build_planar_video_filter(plan, source_width=1920, source_height=1080, frame_rate=Fraction(30, 1))
    assert "deshake=" in vf

    # Full Dirty-to-Cut & Spatial-Bench deterministic 40% suite
    bench = run_dirty_to_cut_benchmark(tmp_path / "bench")
    assert bench["schema"] == "vidovo.dirty-to-cut-bench/1"
    assert bench["verdict"] == "PASS"
    assert bench["code_score_40"] == 40.0
    assert bench["llm_judge_30"] == "UNCHECKED"
    assert bench["human_blind_30"] == "UNCHECKED"
