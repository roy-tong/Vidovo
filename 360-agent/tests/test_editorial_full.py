"""Comprehensive tests covering the full V1.0 Vidovo editorial, cinematography, director, critic & benchmark spec."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent360.cli import app
from agent360.director import direct_shot_sequence, expand_event_sub_ranges
from agent360.editorial import (
    DIMENSIONS,
    EVENT_TAXONOMY,
    SCENE_WEIGHTS,
    EditorialInput,
    recommended_handles_ns,
    score_event,
)
from agent360.editorial_benchmark import (
    BenchmarkInput,
    build_pilot_benchmark_scaffold,
    evaluate_editorial_benchmark,
    render_benchmark_markdown_report,
)
from agent360.editorial_understand import _infer_event_type, discover_editorial_understanding
from agent360.intent import parse_editing_intent
from agent360.jobs import OutputTarget
from agent360.spatial.cinematography import (
    SHOT_SCALE_SPECS,
    analyze_multi_subject_framing,
    assess_spherical_hazards,
    compute_viewpoint_utility,
    recommended_hfov_for_scale,
)
from agent360.spatial.critic import evaluate_camera_motion, evaluate_post_render_shot_critic
from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, Provenance, SpatialGraph
from agent360.spatial.planning import ShotIntent, generate_viewpoint_candidates
from uep.project import sha256_file
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler
from uep.synthetic import create_synthetic_video


def _sample_graph(multi_subject: bool = False) -> SpatialGraph:
    prov = Provenance(source="unit", analysis_recipe_version="v1")
    obs_a = [
        Observation(
            observation_id=f"a_{i}",
            media_time_ns=i * 250_000_000,
            direction_xyz=(math.sin(0.08 * i), 0.0, math.cos(0.08 * i)),
            angular_radius_rad=0.12,
            observation_type="DETECTION",
            status="OBSERVED",
            provenance=prov,
        )
        for i in range(9)
    ]
    objects = [ObjectNode(object_id="subj_a", tracks=[ObjectTrack(track_id="t_a", observations=obs_a)])]
    if multi_subject:
        obs_b = [
            Observation(
                observation_id=f"b_{i}",
                media_time_ns=i * 250_000_000,
                direction_xyz=(math.sin(0.08 * i + 0.35), 0.02, math.cos(0.08 * i + 0.35)),
                angular_radius_rad=0.10,
                observation_type="DETECTION",
                status="OBSERVED",
                provenance=prov,
            )
            for i in range(9)
        ]
        objects.append(ObjectNode(object_id="subj_b", tracks=[ObjectTrack(track_id="t_b", observations=obs_b)]))
    return SpatialGraph(
        graph_id="g_unit",
        graph_revision=1,
        asset_id="sphere",
        source_asset_hash="a" * 64,
        time_map_version="t1",
        calibration_version="c1",
        analysis_recipe_version="v1",
        created_at="2026-12-10T00:00:00Z",
        objects=objects,
    )


def test_scene_weights_match_v1_spec_and_sum_to_100():
    expected = {
        "sports": (10, 30, 10, 20, 10, 10, 5, 5),
        "family": (15, 5, 30, 20, 10, 10, 5, 5),
        "travel": (15, 10, 10, 20, 15, 15, 5, 10),
        "pets": (10, 15, 25, 20, 15, 5, 5, 5),
        "social": (15, 10, 25, 20, 10, 10, 5, 5),
        "performance": (10, 30, 15, 15, 10, 10, 5, 5),
        "pov": (15, 25, 15, 15, 10, 10, 5, 5),
    }
    assert SCENE_WEIGHTS == expected
    assert all(sum(w) == 100 for w in SCENE_WEIGHTS.values())
    assert recommended_handles_ns("sports", "jump") == (1_500_000_000, 1_500_000_000)
    assert recommended_handles_ns("travel", "scenery_reveal") == (2_000_000_000, 3_000_000_000)


def test_seven_user_intents_change_ranking_score():
    payload = {
        "schema": "org.ovolab.vidovo.editorial-input/1",
        "source_kind": "HUMAN",
        "provenance": "unit",
        "assets": [{
            "asset_id": "sphere",
            "sphere_sha256": "a" * 64,
            "events": [{
                "event_id": "e1",
                "scene": "sports",
                "event_type": "jump",
                "source_range_ns": [0, 3_000_000_000],
                "phases": {"peak": [1_000_000_000, 2_000_000_000]},
                "dimensions": {
                    "goal_relevance": 4, "action_change": 5, "emotion_interaction": 2,
                    "visual_readability": 4, "uniqueness": 5, "narrative_completeness": 3,
                    "audio_evidence": 2, "source_quality": 4,
                },
                "confidence": 0.9,
                "renderability": "VIABLE",
                "evidence_refs": ["ref:1"],
            }],
        }],
    }
    event = EditorialInput.model_validate(payload).assets[0].events[0]
    sports_score = score_event(event, "sports", ["jump"], edit_goal="sports_reel")
    family_score = score_event(event, "sports", ["jump"], edit_goal="family_memory")
    assert sports_score["event_value"] > family_score["event_value"]

    intent_short = parse_editing_intent("做一段抖音短视频，突出跳跃和欢呼", {}, OutputTarget())
    assert intent_short.edit_goal == "social_short"
    assert intent_short.selection_goal == "curated"
    assert set(intent_short.requested_events) == {"jump", "celebration"}

    intent_pov = parse_editing_intent("第一视角体验，突出地形变化和障碍", {}, OutputTarget())
    assert intent_pov.edit_goal == "pov_immersion"
    assert set(intent_pov.requested_events) == {"terrain_change", "obstacle"}


def test_six_shot_scales_spherical_hazards_and_multi_subject():
    assert set(SHOT_SCALE_SPECS) == {"extreme_wide", "wide", "medium_wide", "medium", "close_up", "detail"}
    wide_fov = recommended_hfov_for_scale("wide", 0.12, "16:9", None)
    cu_fov = recommended_hfov_for_scale("close_up", 0.12, "16:9", None)
    assert wide_fov > cu_fov
    # On 8K source to 1080p, quality floor protects close-up by widening to >= 90 deg (1:1 sampling).
    guarded_cu = recommended_hfov_for_scale("close_up", 0.12, "16:9", (7680, 3840))
    assert math.degrees(guarded_cu) >= 89.9

    seam_hazard = assess_spherical_hazards((1.0, 0.0, 0.0), 0.1)
    assert "subject_near_stitch_seam" in seam_hazard["hazards"]
    pole_hazard = assess_spherical_hazards((0.0, 0.98, 0.19), 0.1)
    assert "subject_near_spherical_pole" in pole_hazard["hazards"]
    nadir_hazard = assess_spherical_hazards((0.0, -0.95, 0.31), 0.1)
    assert "nadir_selfie_stick_risk" in nadir_hazard["hazards"]
    safe = assess_spherical_hazards((0.0, 0.0, 1.0), 0.1)
    assert safe["spherical_safety_score"] > 0.9

    shared = analyze_multi_subject_framing([(0.0, 0.0, 1.0), (0.3, 0.0, 0.95)])
    assert shared["strategy"] == "TWO_SHOT_SHARED_FRAME"
    split = analyze_multi_subject_framing([(0.0, 0.0, 1.0), (0.0, 0.0, -1.0)])
    assert split["strategy"] == "SPLIT_PRIMARY_AND_REACTION"


def test_viewpoint_utility_and_editorial_planning_populate_all_fields():
    util = compute_viewpoint_utility(
        visibility=1.0, composition=0.9, action_readability=0.85,
        environment_context=0.8, quality=0.9, novelty=0.75,
    )
    assert abs(util["utility"] - (0.30 + 0.18 + 0.1275 + 0.12 + 0.09 + 0.075)) < 1e-4

    graph = _sample_graph(multi_subject=True)
    event = {
        "event_id": "e_sports", "scene": "sports", "event_type": "jump",
        "subject_ids": ["subj_a", "subj_b"], "phases": {"peak": (500_000_000, 1_500_000_000)},
        "evidence_refs": ["ref:1"], "confidence": 0.9,
    }
    candidates = generate_viewpoint_candidates(
        graph, "subj_a", source_range_ns=(0, 2_000_000_000),
        source_dimensions=(7680, 3840), editorial=event,
        intent=ShotIntent(target_subject="subj_a", camera_action="Follow"),
        edit_goal="sports_reel",
    )
    assert len(candidates) == 5
    top = candidates[0]
    assert top.plan.viewpoint_utility["utility"] > 0
    assert top.plan.composition_qa["schema"] == "org.ovolab.vidovo.composition-qa/1"
    assert top.plan.sampling_qa["local_min_sampling_ratio"] > 0
    viewpoints = {c.plan.editorial.viewpoint for c in candidates if c.plan.editorial}
    assert {"Follow", "Environment", "Side"} <= viewpoints


def test_motion_critic_measures_acceleration_jerk_overshoot_and_post_render_critic():
    kfs = [
        VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=quaternion_from_euler(0.0, 0.0, 0.0).tolist(), hfov_rad=1.4),
        VirtualCameraKeyframe(media_time_ns=200_000_000, quaternion_wxyz=quaternion_from_euler(0.4, 0.0, 0.0).tolist(), hfov_rad=1.2),
        VirtualCameraKeyframe(media_time_ns=400_000_000, quaternion_wxyz=quaternion_from_euler(0.1, 0.0, 0.0).tolist(), hfov_rad=1.45),
        VirtualCameraKeyframe(media_time_ns=600_000_000, quaternion_wxyz=quaternion_from_euler(0.35, 0.0, 0.0).tolist(), hfov_rad=1.25),
    ]
    cam = VirtualCamera(camera_id="v_osc", aspect_ratio=(16, 9), keyframes=kfs)
    motion = evaluate_camera_motion(cam, float("inf"))
    assert motion["max_angular_acceleration_rad_s2"] > 0
    assert motion["max_angular_jerk_rad_s3"] > 0
    assert motion["reversal_count"] >= 1
    assert motion["fov_oscillation_count"] >= 1

    graph = _sample_graph()
    cand = generate_viewpoint_candidates(graph, "subj_a", source_range_ns=(0, 2_000_000_000))[0]
    critic = evaluate_post_render_shot_critic(
        cand.plan,
        {"technical": {"status": "PASS", "av_duration_delta_ns": 5_000_000},
         "perceptual": {"motion": motion, "completeness": {"min_subject_completeness": 1.0}}},
        frame_rate_fps=30.0,
    )
    assert critic["schema"] == "org.ovolab.vidovo.shot-critic/1"
    assert critic["checks"]["fov_stable"] is False
    assert critic["rework_route"] == "SMOOTH_MOTION"
    assert critic["status"] == "FAIL"


def test_motion_only_sports_event_is_not_claimed_as_jump():
    assert _infer_event_type("sports", 2.0, has_interaction=False, has_cheer=False) == "other"


def test_multimodal_understand_and_director_multi_shot_pipeline():
    graph = _sample_graph(multi_subject=True)
    sg, eg, ed_in = discover_editorial_understanding(
        asset_id="sphere",
        sphere_sha256="a" * 64,
        source_duration_ns=2_000_000_000,
        graph=graph,
        visual_candidates=[{"candidate_id": "v1", "source_range_ns": [0, 2_000_000_000], "signal_strength": 2.0}],
        motion_candidates=[{"candidate_id": "m1", "source_range_ns": [400_000_000, 1_400_000_000], "signal_strength": 1.5}],
        audio_analysis={
            "status": "AVAILABLE",
            "beat_times_ns": [1_000_000_000],
            "cues": [{"cue_type": "cheer_or_applause", "source_range_ns": [800_000_000, 1_200_000_000], "rms": 0.4}],
            "cue_types": ["cheer_or_applause"],
        },
        intent_scene="social",
    )
    assert sg.schema_ == "org.ovolab.vidovo.scene-graph/1"
    assert len(sg.relations) == 1
    assert eg.schema_ == "org.ovolab.vidovo.event-graph/1"
    assert len(ed_in.assets[0].events) == 1
    assert "peak" in ed_in.assets[0].events[0].phases

    # Multi-shot expansion on S-grade long event.
    rich_candidate = {
        "candidate_id": "event_big",
        "source_range_ns": [0, 5_000_000_000],
        "editorial": {
            "grade": "S",
            "scene": "family",
            "phases": {
                "prelude": [0, 1_200_000_000],
                "peak": [1_500_000_000, 3_200_000_000],
                "reaction": [3_500_000_000, 5_000_000_000],
            },
        },
    }
    expanded = expand_event_sub_ranges(rich_candidate, remaining_budget_ns=6_000_000_000)
    assert len(expanded) == 3
    assert [s["director_role_override"] for s in expanded] == ["establishing", "action", "reaction"]

    cands = generate_viewpoint_candidates(graph, "subj_a", source_range_ns=(0, 2_000_000_000))
    group1 = [c.model_copy(update={"selected": i == 0}) for i, c in enumerate(cands)]
    ordered, seq = direct_shot_sequence([group1], edit_goal="social_short", scene="sports", beat_times_ns=[1_900_000_000])
    assert len(ordered) == 1
    assert seq.schema_ == "org.ovolab.vidovo.sequence-plan/1"
    assert seq.cuts[0].cut_rule == "opening_hook"


def test_auto_editorial_cli_and_pilot_scaffold_and_markdown_report(tmp_path, monkeypatch):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=160, height=80, frame_rate=5, duration_ns=2_000_000_000, cut_frame_index=2)
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(runtime))
    res = CliRunner().invoke(app, [
        "edit", str(source), "--task", "旅行记录", "--auto-editorial", "--mode", "discovery",
        "--target-duration-seconds", "2",
    ])
    assert res.exit_code == 0, res.output
    job = json.loads(res.stdout.split("\n", 1)[1])
    assert job["status"] == "DELIVERED"
    ext_dir = Path(job["stage_refs"]["project_path"]) / "extensions" / "org.ovolab.vidovo"
    assert (ext_dir / "sequence_plan.json").is_file()
    assert (ext_dir / "shot_critic.json").is_file()
    assert any(ext_dir.glob("scene_graph_*.json"))
    assert any(ext_dir.glob("event_graph_*.json"))

    exported = CliRunner().invoke(app, ["benchmark-run", job["job_id"], "--version-label", "auto-v1"])
    assert exported.exit_code == 0, exported.output
    run_doc = json.loads(exported.output)
    assert run_doc["shots"][0]["objective_metrics"]["min_sampling_ratio"] > 0

    pilot_path = tmp_path / "pilot.json"
    init_res = CliRunner().invoke(app, ["benchmark-init-pilot", str(pilot_path)])
    assert init_res.exit_code == 0, init_res.output
    scaffold = json.loads(pilot_path.read_text(encoding="utf-8"))
    assert len(scaffold["cases"]) == 56
    assert set(scaffold["shot_library_plan"]) == set(EVENT_TAXONOMY)

    # Validate defect attribution and Markdown rendering.
    manifest = {
        "schema": "org.ovolab.vidovo.editorial-benchmark/1",
        "dataset_version": "unit-md",
        "cases": [{
            "case_id": "c1", "session_id": "s1", "scene": "sports", "intent": "jump",
            "source_kind": "REAL_WORLD_GOLD", "source_sha256": sha256_file(source),
            "source_duration_ns": 2_000_000_000, "source_has_audio": False,
            "target_duration_ns": 2_000_000_000, "aspect_ratio": "16:9",
            "reference_reviewers": ["r1", "r2"], "adjudication_ref": "adj:1", "source_authorization_ref": "auth:1",
            "events": [{"event_id": "e1", "event_type": "jump", "grade": "S", "acceptable_ranges_ns": [[0, 2_000_000_000]]}],
            "runs": [{
                "method": "VIDOVO", "version": "v1", "artifact_ref": "out.mp4",
                "candidates": [{"candidate_id": "p1", "event_type": "jump", "range_ns": [0, 2_000_000_000]}],
                "selected": [{"candidate_id": "p1", "event_type": "jump", "range_ns": [0, 2_000_000_000]}],
                "shots": [{"shot_id": "sh1", "motion": "Follow", "peak_visible_ratio": 1.0, "evidence_ref": "ev:1"}],
                "technical": {
                    "evidence_ref": "tech:1",
                    "defects": [{
                        "defect_id": "D001", "description": "Subject clipped at pole",
                        "root_cause": "Composition", "severity": "S0", "recommendation": "Avoid pole region",
                    }],
                },
            }],
        }],
    }
    report = evaluate_editorial_benchmark(BenchmarkInput.model_validate(manifest))
    assert report["cases"][0]["runs"][0]["status"] == "FAIL"
    assert report["cases"][0]["runs"][0]["defects_by_root_cause"] == {"Composition": 1}
    md = render_benchmark_markdown_report(report)
    assert "# VIDOVO 全景剪辑质量评测报告" in md
    assert "D001" in md and "Composition" in md


def test_opposite_chinese_camera_instructions_produce_different_plans(tmp_path, monkeypatch):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(
        source,
        width=160,
        height=80,
        frame_rate=5,
        duration_ns=2_000_000_000,
        cut_frame_index=2,
    )
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(tmp_path / "runtime"))
    runner = CliRunner()

    def sequence_for(task: str) -> dict:
        result = runner.invoke(
            app,
            [
                "edit", str(source), "--task", task, "--auto-editorial",
                "--aspect-ratio", "9:16",
            ],
        )
        assert result.exit_code == 0, result.output
        job = json.loads(result.stdout.split("\n", 1)[1])
        extension = (
            Path(job["stage_refs"]["project_path"])
            / "extensions"
            / "org.ovolab.vidovo"
        )
        return json.loads((extension / "sequence_plan.json").read_text())

    follow = sequence_for("跟拍摩托车，做成竖屏运动集锦")
    static = sequence_for("固定机位，全程看路，不要跟拍摩托车")

    assert follow["cuts"] and static["cuts"]
    assert {cut["camera_action"] for cut in follow["cuts"]} == {"Follow"}
    assert {cut["camera_action"] for cut in static["cuts"]} == {"Static"}
    assert follow["cuts"][0]["source_range_ns"] == static["cuts"][0]["source_range_ns"]
