"""Full-stack R0-R7 tests for Vidovo Dual-Engine Editing Architecture & Highlight System V2.0."""

from __future__ import annotations

import ast
import json
import subprocess
from fractions import Fraction
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest
from typer.testing import CliRunner

from agent360.cli import app
from agent360.director_v2 import (
    ScoreCalibrator,
    UnifiedShotPool,
    build_cross_asset_event_graph,
    parse_edit_intent_v2,
    plan_director_sequence,
)
from agent360.eval_v2 import (
    AcceptableTimeInterval,
    ProjectionEvalSample,
    build_default_benchmark_manifests,
    compute_highlight_retrieval_metrics,
    compute_subject_visibility_rate,
    compute_weighted_final_mos,
    evaluate_projection_corpus,
    evaluate_release_readiness,
    sample_from_descriptor,
)
from agent360.highlight.spatial_v2 import (
    SpatialHighlightEngineV2,
    evaluate_spatial_critic_v2,
    fuse_sensor_and_visual_signals,
    plan_spatial_camera_trajectory,
    score_spatial_opportunity,
    search_six_viewpoint_pool,
    solve_dynamic_fov_and_sampling,
    track_spherical_subjects_seam_aware,
)
from agent360.pipeline_router import route_assets
from agent360.planar import (
    PlanarHighlightEngine,
    PlanarRawShot,
    PlanarSubjectTrack,
    TrackedObservation,
    analyze_planar_motion,
    assess_native_composition,
    evaluate_planar_shot_critic,
    optimize_planar_crop_path,
    plan_planar_framing_candidates,
    render_planar_plan,
    score_planar_event_value,
)
from agent360.qa import (
    IncrementalRenderDAG,
    TargetedRepairController,
    assemble_dual_engine_proof,
    evaluate_g0_import_gate,
    evaluate_g1_highlight_gate,
    evaluate_g2_shot_gate,
    evaluate_g3_delivery_gate,
)
from agent360.v2 import (
    CandidateShotV2,
    CropBox,
    CropRecipe,
    EventDescriptorV2,
    LayeredInferenceCache,
    PlanarRenderPlanV2,
    QuaternionKeyframe,
    QuaternionTrajectory,
    TimeRangeV2,
    TransformKeyframe,
    TransformTrajectory,
    ViewpointRecipe,
)
from agent360.v2.perception import SampledFrame, UtteranceSegment
from uep.projection import apply_projection_override, detect_projection
from uep.synthetic import create_synthetic_video

runner = CliRunner()


def _make_flat_mp4(path: Path, width: int = 640, height: int = 360, duration_s: int = 3, fps: int = 25) -> Path:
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
            f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_s}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={duration_s}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )
    return path


# --- ARCH-108: Static Architecture Guard ---


def test_architecture_guards_uep_independent_and_engines_isolated():
    repo_root = Path(__file__).resolve().parents[2]
    uep_root = repo_root / "uep" / "src" / "uep"
    planar_root = repo_root / "360-agent" / "src" / "agent360" / "planar"

    for py_file in uep_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("agent360"), f"UEP must never import agent360: {py_file}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("agent360"), f"UEP must never import agent360: {py_file}"

    for py_file in planar_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("agent360.highlight"), f"Planar engine must stay isolated from Spatial highlight: {py_file}"
                assert not node.module.startswith("agent360.spatial"), f"Planar engine must stay isolated from Spatial graph: {py_file}"


# --- R0 Router Policies ---


def test_projection_router_enforces_strict_best_effort_and_interactive_policies(tmp_path):
    flat = _make_flat_mp4(tmp_path / "flat.mp4", width=640, height=360, duration_s=2)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"corrupt")

    strict = route_assets([flat, broken], policy="strict")
    assert strict.pipeline == "blocked"
    assert len(strict.blocked_assets) == 1

    best = route_assets([flat, broken], policy="best_effort")
    assert best.pipeline == "planar"
    assert len(best.planar_assets) == 1
    assert len(best.skipped_assets) == 1

    interactive = route_assets([flat, broken], policy="interactive")
    assert interactive.pipeline == "needs_confirmation"
    assert len(interactive.confirmation_required) == 1


# --- R1 Typed Recipes & C0-C6 Layered Cache ---


def test_candidate_shot_v2_forbids_cross_engine_recipe_mixing():
    crop = CropRecipe(recipe_id="c1")
    qtraj = QuaternionTrajectory(motion_id="q1", keyframes=[QuaternionKeyframe(media_time_ns=0)])
    with pytest.raises(ValueError, match="SPATIAL candidate shot must use ViewpointRecipe"):
        CandidateShotV2(
            shot_id="bad_spatial",
            asset_id="a1",
            projection_ref="p1",
            engine="SPATIAL",
            event_id="e1",
            source_range=TimeRangeV2(start_ns=0, end_ns=1_000_000_000),
            event_value=80.0,
            shot_quality=80.0,
            framing_recipe_ref="c1",
            motion_recipe_ref="q1",
            framing_recipe=crop,
            motion_recipe=qtraj,
        )


def test_layered_inference_cache_c0_to_c6_invalidation(tmp_path):
    cache = LayeredInferenceCache(tmp_path / "cache")
    cache.put("C0", "asset_1", {"proj": "RECTILINEAR"}, content_fingerprint="fp1", model_version="2.0")
    cache.put("C2", "asset_1", {"tracks": 2}, content_fingerprint="fp1", model_version="2.0")
    cache.put("C4", "asset_1", {"shots": 3}, content_fingerprint="fp1", model_version="2.0")
    cache.put("C5", "asset_1", {"mp4": "ok"}, content_fingerprint="fp1", model_version="2.0")

    assert cache.get("C4", "asset_1", content_fingerprint="fp1", model_version="2.0") == {"shots": 3}
    assert cache.get("C4", "asset_1", content_fingerprint="fp1", model_version="2.1") is None

    # Invalidate from C4: C0 and C2 survive; C4 and C5 are cleared
    cache.invalidate_from("C4")
    assert cache.get("C0", "asset_1", content_fingerprint="fp1", model_version="2.0") is not None
    assert cache.get("C2", "asset_1", content_fingerprint="fp1", model_version="2.0") is not None
    assert cache.get("C4", "asset_1", content_fingerprint="fp1", model_version="2.0") is None
    assert cache.get("C5", "asset_1", content_fingerprint="fp1", model_version="2.0") is None


# --- R2 & R3 Planar Engine ---


def test_planar_eight_dim_scoring_differs_by_scene():
    dims = {
        "goal_relevance": 85,
        "action_event_change": 95,
        "emotion_interaction": 40,
        "visual_scene_value": 50,
        "uniqueness": 75,
        "event_completeness": 90,
        "audio_value": 60,
        "info_value": 20,
    }
    sports = score_planar_event_value(dims, scene_profile="sports")
    interview = score_planar_event_value(dims, scene_profile="interview")
    assert sports.score > interview.score + 12.0
    assert sports.grade in ("S", "A")


def test_planar_motion_separation_distinguishes_static_and_jitter():
    base = np.zeros((36, 64, 3), dtype=np.float32)
    base[10:26, 24:40, :] = 200.0
    static_frames = [
        SampledFrame(frame_index=i, media_time_ns=i * 250_000_000, rgb=base.copy(), source_width=640, source_height=360)
        for i in range(4)
    ]
    samples = analyze_planar_motion(static_frames)
    assert all(s.motion_class == "STATIC" for s in samples)

    # Alternating left/right jumps simulate accidental camera shake
    jitter_frames = []
    for i, shift in enumerate((0, 6, -6, 6, -6)):
        img = np.roll(base, shift=shift, axis=1)
        jitter_frames.append(
            SampledFrame(frame_index=i, media_time_ns=i * 100_000_000, rgb=img, source_width=640, source_height=360)
        )
    jitter_samples = analyze_planar_motion(jitter_frames)
    assert any(s.motion_class == "ACCIDENTAL_CAMERA_MOTION" for s in jitter_samples)


def test_planar_multi_subject_vertical_prefers_letterbox_or_split_over_chopping_person():
    left_person = PlanarSubjectTrack(
        subject_id="p_left",
        label="person",
        observations=[TrackedObservation(media_time_ns=0, x=0.05, y=0.2, w=0.18, h=0.6, confidence=0.9)],
    )
    right_person = PlanarSubjectTrack(
        subject_id="p_right",
        label="person",
        observations=[TrackedObservation(media_time_ns=0, x=0.77, y=0.2, w=0.18, h=0.6, confidence=0.9)],
    )
    recipes = plan_planar_framing_candidates(
        "ev_multi",
        [left_person, right_person],
        0,
        3_000_000_000,
        source_width=1920,
        source_height=1080,
        output_width=1080,
        output_height=1920,
        target_aspect_ratio="9:16",
        allow_split_layout=True,
    )
    strategies = [r.strategy for r in recipes]
    assert "LETTERBOX_FIT" in strategies
    assert "SPLIT_LAYOUT" in strategies


def test_planar_crop_optimizer_and_critic_and_render_backend(tmp_path):
    flat = _make_flat_mp4(tmp_path / "flat_action.mp4", width=640, height=360, duration_s=3, fps=25)
    desc = detect_projection(flat)
    engine = PlanarHighlightEngine()
    doc = engine.run_document(
        flat,
        desc,
        scene_profile="sports",
        aspect_ratio="9:16",
        user_goal="找最酷的运动动作",
        utterances=[UtteranceSegment(utterance_id="u1", start_ns=200_000_000, end_ns=1_800_000_000, text="Nice jump!")],
    )
    assert doc.status == "PLANNED"
    assert len(doc.events) >= 1
    assert len(doc.candidate_shots) >= 1
    assert all(s.engine == "PLANAR" for s in doc.candidate_shots)

    # Render one planned planar shot through PlanarRenderPlanV2 backend
    cand = doc.candidate_shots[0]
    assert isinstance(cand.framing_recipe, CropRecipe)
    assert isinstance(cand.motion_recipe, TransformTrajectory)
    plan = PlanarRenderPlanV2(
        shot_id=cand.shot_id,
        asset_id=cand.asset_id,
        source_range_ns=(0, 1_000_000_000),
        output_width=360,
        output_height=640,
        framing=cand.framing_recipe,
        motion=cand.motion_recipe,
    )
    out = tmp_path / "rendered_planar.mp4"
    res = render_planar_plan(
        flat,
        plan,
        out,
        source_width=640,
        source_height=360,
        frame_rate=Fraction(25, 1),
        has_audio=True,
    )
    assert out.is_file()
    assert res["technical"]["status"] == "PASS"

    # Silent scenic clip should NOT be penalized for missing audio/dialogue
    silent_critic = evaluate_planar_shot_critic(cand.model_copy(update={"has_dialogue": False}), has_audio=False)
    assert "audio_quality" not in silent_critic.quality.applicable_dimensions
    assert "av_sync" not in silent_critic.quality.applicable_dimensions


# --- R4 Spatial V2 Enhancements ---


def test_spatial_v2_seam_aware_tracking_opportunity_viewpoints_and_engine(tmp_path):
    # Subject crossing ±180° ERP seam (u=0.98 -> u=0.02) stays on ONE track!
    dets = [
        {"media_time_ns": 0, "u": 0.98, "v": 0.5, "label": "skier"},
        {"media_time_ns": 250_000_000, "u": 0.01, "v": 0.5, "label": "skier"},
        {"media_time_ns": 500_000_000, "u": 0.04, "v": 0.5, "label": "skier"},
    ]
    tracks = track_spherical_subjects_seam_aware(dets)
    assert len(tracks) == 1
    assert len(tracks[0]["observations"]) == 3

    # Sensor fallback recorded explicitly when IMU/GPS absent
    no_sensor = fuse_sensor_and_visual_signals([{"kind": "motion_peak", "source_range_ns": [0, 2_000_000_000]}])
    assert no_sensor["sensor_mode"] == "visual_audio_fallback"
    with_imu = fuse_sensor_and_visual_signals(
        [], imu_samples=[{"media_time_ns": 1_000_000_000, "accel_norm": 1.2, "gyro_norm": 0.5}]
    )
    assert with_imu["sensor_mode"] == "sensor_fused"

    opp = score_spatial_opportunity((0, 1_000_000_000), tracks, has_reaction_evidence=True)
    assert 0.0 <= opp.score <= 100.0
    assert "attention_switch" in opp.opportunities

    vps = search_six_viewpoint_pool(
        "ev1",
        (0.0, 0.0, 1.0),
        scene_profile="ski",
        aspect_ratio="9:16",
        has_reaction_evidence=True,
    )
    assert 2 <= len(vps) <= 5
    fov_9_16 = solve_dynamic_fov_and_sampling(
        scene_profile="ski", aspect_ratio="9:16", source_width=5760, source_height=2880, output_width=1080, output_height=1920
    )
    fov_16_9 = solve_dynamic_fov_and_sampling(
        scene_profile="ski", aspect_ratio="16:9", source_width=5760, source_height=2880, output_width=1920, output_height=1080
    )
    assert fov_9_16["hfov_deg"] != fov_16_9["hfov_deg"]
    assert fov_9_16["effective_sampling_ratio"] > 0

    # Little planet is opt-in only
    traj_default = plan_spatial_camera_trajectory("s1", vps[0], 0, 3_000_000_000, requested_move="little_planet_transition")
    assert traj_default.motion_type != "little_planet_transition"
    traj_opt_in = plan_spatial_camera_trajectory(
        "s1", vps[0], 0, 3_000_000_000, requested_move="little_planet_transition", allow_special_projection=True
    )
    assert traj_opt_in.motion_type == "little_planet_transition"

    # End-to-end SpatialHighlightEngineV2 on synthetic ERP MP4
    sphere = tmp_path / "sphere.mp4"
    create_synthetic_video(sphere, width=320, height=160, frame_rate=10, duration_ns=2_000_000_000)
    desc = detect_projection(sphere)
    sp_engine = SpatialHighlightEngineV2()
    events, highlights, cands = sp_engine.produce_candidates(sphere, desc, scene_profile="ski")
    assert len(cands) >= 1
    assert all(c.engine == "SPATIAL" for c in cands)


# --- R5 Unified Director V2 ---


def test_unified_director_sequences_by_narrative_not_engine_and_deduplicates():
    intent = parse_edit_intent_v2("剪一个30秒的滑雪视频", aspect_ratio="9:16")
    assert intent.scene_profile == "sports"
    assert intent.target_duration_ns == 30_000_000_000
    assert intent.aspect_ratio == "9:16"

    calibrator = ScoreCalibrator()
    curve = calibrator.fit_from_gold_pairs("PLANAR", [(60.0, 62.0), (80.0, 82.0), (95.0, 94.0)])
    assert curve.calibration_status == "EMPIRICAL"

    pool = UnifiedShotPool(calibrator=calibrator)
    # High-impact SPATIAL POV Hook should win slot 0 (HOOK) even though planar shots exist!
    sp_hook = CandidateShotV2(
        shot_id="sp_hook",
        asset_id="cam_360",
        projection_ref="p_360",
        engine="SPATIAL",
        event_id="ev_hook",
        source_range=TimeRangeV2(start_ns=0, end_ns=3_000_000_000),
        event_value=95.0,
        shot_quality=92.0,
        shot_roles=["HOOK", "ACTION"],
        categories=["action", "spatial"],
        subject_ids=["skier_1"],
        framing_recipe_ref="vp1",
        motion_recipe_ref="qt1",
        framing_recipe=ViewpointRecipe(recipe_id="vp1", viewpoint_type="pov_view"),
        motion_recipe=QuaternionTrajectory(motion_id="qt1", keyframes=[QuaternionKeyframe(media_time_ns=0)]),
    )
    pl_est = CandidateShotV2(
        shot_id="pl_est",
        asset_id="cam_drone",
        projection_ref="p_drone",
        engine="PLANAR",
        event_id="ev_est",
        source_range=TimeRangeV2(start_ns=0, end_ns=4_000_000_000),
        event_value=86.0,
        shot_quality=90.0,
        shot_roles=["ESTABLISHING", "CLOSURE"],
        categories=["visual"],
        shot_scale="WS",
        framing_recipe_ref="cr1",
        motion_recipe_ref="tt1",
        framing_recipe=CropRecipe(recipe_id="cr1", strategy="ORIGINAL_FRAMING"),
        motion_recipe=TransformTrajectory(
            motion_id="tt1", keyframes=[TransformKeyframe(media_time_ns=0, cx=0.5, cy=0.5, width=1.0, height=1.0)]
        ),
    )
    pl_dup_hook = sp_hook.model_copy(
        update={
            "shot_id": "pl_dup_hook",
            "asset_id": "cam_phone",
            "engine": "PLANAR",
            "event_id": "ev_hook_phone",
            "event_value": 75.0,
            "framing_recipe": CropRecipe(recipe_id="cr_dup"),
            "motion_recipe": TransformTrajectory(
                motion_id="tt_dup", keyframes=[TransformKeyframe(media_time_ns=0, cx=0.5, cy=0.5, width=1.0, height=1.0)]
            ),
        }
    )
    pool.extend([sp_hook, pl_est, pl_dup_hook])

    # Build Cross-Asset Event Graph linking ev_hook and ev_hook_phone via synchronized capture timestamps
    ev_a = EventDescriptorV2(
        event_id="ev_hook",
        asset_id="cam_360",
        engine="SPATIAL",
        categories=["action"],
        source_range=TimeRangeV2(start_ns=0, end_ns=3_000_000_000),
        capture_timestamp_ns=1_000_000_000_000,
    )
    ev_b = EventDescriptorV2(
        event_id="ev_hook_phone",
        asset_id="cam_phone",
        engine="PLANAR",
        categories=["action"],
        source_range=TimeRangeV2(start_ns=0, end_ns=3_000_000_000),
        capture_timestamp_ns=1_000_000_000_000,
    )
    graph = build_cross_asset_event_graph([ev_a, ev_b], audio_fingerprints={"cam_360": "fp_abc", "cam_phone": "fp_abc"})
    assert any(e.relation == "SAME_EVENT_MULTI_ANGLE" and e.multi_angle_action_cut_safe for e in graph.edges)

    plan = plan_director_sequence(pool, intent, event_graph=graph)
    # SPATIAL POV opens as HOOK (NOT forced planar->spatial->planar!) and duplicate phone angle is deduped!
    assert plan.shots[0].shot_id == "sp_hook"
    assert plan.shots[0].engine == "SPATIAL"
    assert "ev_hook_phone" in plan.deduplicated_event_ids


# --- R6 Quality Gates, Bounded Repair & Incremental Render DAG ---


def test_qa_gates_repair_loop_and_incremental_render_dag(tmp_path):
    # Build a planar shot with clipped subject & fast pan to trigger bounded repair
    bad_shot = CandidateShotV2(
        shot_id="pl_bad",
        asset_id="a1",
        projection_ref="p1",
        engine="PLANAR",
        event_id="e1",
        source_range=TimeRangeV2(start_ns=0, end_ns=3_000_000_000),
        event_value=85.0,
        shot_quality=45.0,
        subject_ids=["person_1"],
        framing_recipe_ref="c1",
        motion_recipe_ref="t1",
        framing_recipe=CropRecipe(
            recipe_id="c1",
            strategy="SUBJECT_FOLLOW_CROP",
            crop=CropBox(cx=0.5, cy=0.5, width=0.5, height=0.8),
            subject_safety_margin=0.50,
            effective_resolution_ratio=0.80,
        ),
        motion_recipe=TransformTrajectory(
            motion_id="t1",
            motion_type="CROP_FOLLOW",
            keyframes=[TransformKeyframe(media_time_ns=0, cx=0.5, cy=0.5, width=0.5, height=0.8)],
            max_pan_speed_norm_s=0.80,
        ),
    )
    ctrl = TargetedRepairController(max_rounds=2)
    result = ctrl.repair_if_needed(bad_shot)
    assert result.rounds_used <= 2
    assert result.outcome == "REPAIRED"
    assert result.shot.shot_quality > bad_shot.shot_quality

    # Local user feedback modifies only single shot without rerunning understanding
    edited, scope = ctrl.apply_user_feedback(result.shot, "boundary_truncated")
    assert scope == "single_shot_boundary"
    assert edited.shot_id == result.shot.shot_id

    # Incremental Render DAG marks only modified shot dirty
    dag = IncrementalRenderDAG()
    first_output = tmp_path / "pl_bad.mp4"
    first_output.write_bytes(b"rendered pl_bad")
    dag.mark_rendered(result.shot, str(first_output))
    second_shot = result.shot.model_copy(update={"shot_id": "pl_good"})
    second_output = tmp_path / "pl_good.mp4"
    second_output.write_bytes(b"rendered pl_good")
    dag.mark_rendered(second_shot, str(second_output))
    diff = dag.diff([edited, second_shot])
    assert diff.reused_shot_ids == ["pl_good"]
    assert diff.dirty_shot_ids == ["pl_bad"]
    assert diff.timeline_dirty is True

    # Proof Bundle separates DELIVERED vs TECHNICALLY_VALIDATED vs ACCEPTED
    proof = assemble_dual_engine_proof(
        "job_qa_1",
        g0=evaluate_g0_import_gate(actionable_count=2),
        g1=evaluate_g1_highlight_gate(2, 2),
        g2=evaluate_g2_shot_gate([], 2),
        g3=evaluate_g3_delivery_gate(rendered_files_exist=True, technical_qa_passed=True, uep_integrity_passed=True),
        rendered_artifact_exists=True,
        user_accepted=False,
    )
    assert proof.delivery_state == "TECHNICALLY_VALIDATED"
    assert proof.user_accepted is False


# --- R7 Evaluation V2 & CLI/MCP Smoke ---


def test_eval_v2_projection_corpus_benchmarks_and_cli_smoke(tmp_path):
    flat_2_1 = _make_flat_mp4(tmp_path / "cinema_2_1.mp4", width=640, height=320, duration_s=2, fps=10)
    sphere = tmp_path / "sphere.mp4"
    create_synthetic_video(sphere, width=320, height=160, frame_rate=10, duration_ns=2_000_000_000)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"corrupt")

    samples = [
        sample_from_descriptor("s_flat_2_1", "RECTILINEAR", detect_projection(flat_2_1), is_adversarial=True),
        sample_from_descriptor("s_erp", "EQUIRECTANGULAR", detect_projection(sphere)),
        sample_from_descriptor("s_unk", "UNDETERMINED", detect_projection(broken), is_adversarial=True),
        sample_from_descriptor(
            "s_override",
            "EQUIRECTANGULAR",
            apply_projection_override(detect_projection(flat_2_1), "EQUIRECTANGULAR", operator="tester", reason="test"),
        ),
    ]
    proj_rep = evaluate_projection_corpus(samples)
    assert proj_rep.supported_macro_f1 == 1.0
    assert proj_rep.adversarial_severe_misroutes == 0
    assert proj_rep.override_accuracy == 1.0
    assert proj_rep.sample_size_sufficient_for_0_5pct is False  # Honest statistical sample-size check (< 600)!

    manifests = build_default_benchmark_manifests()
    assert manifests["SPATIAL"].target_task_count == 100
    assert manifests["PLANAR"].target_task_count == 100
    assert manifests["MIXED"].target_task_count == 50

    readiness = evaluate_release_readiness(manifests, projection_gate_passed=True)
    assert readiness.overall_release_gate == "BLOCKED_EXTERNAL_GATES"
    assert "spatial_gold_100" in readiness.pending_external_gates
    assert "planar_gold_100" in readiness.pending_external_gates

    ret = compute_highlight_retrieval_metrics(
        [(1_000_000_000, 4_000_000_000)],
        [[AcceptableTimeInterval(start_ns=1_000_000_000, end_ns=4_000_000_000)]],
        k=1,
    )
    assert ret["recall_at_k"] == 1.0
    assert ret["precision_at_k"] == 1.0
    assert ret["mean_tiou"] == 1.0

    # Scenic frames excluded from constrained Subject Visibility Rate
    vis = compute_subject_visibility_rate(
        [
            {"has_constrained_subject": True, "subject_visible": True},
            {"has_constrained_subject": False, "subject_visible": False},
        ]
    )
    assert vis == 1.0
    assert compute_weighted_final_mos({"highlight_accuracy": 5.0, "narrative_coherence": 4.0}) >= 3.5

    # CLI smoke checks
    cli_proj = runner.invoke(app, ["detect-projection", str(flat_2_1)])
    assert cli_proj.exit_code == 0, cli_proj.output
    assert json.loads(cli_proj.stdout)["projection"]["type"] == "RECTILINEAR"

    cli_hl = runner.invoke(app, ["planar-highlight", str(flat_2_1), "--scene", "sports"])
    assert cli_hl.exit_code == 0, cli_hl.output
    assert json.loads(cli_hl.stdout)["schema"] == "org.ovolab.vidovo.planar-highlight-document/1"

    cli_ready = runner.invoke(app, ["benchmark-readiness"])
    assert cli_ready.exit_code == 0, cli_ready.output
    assert json.loads(cli_ready.stdout)["overall_release_gate"] == "BLOCKED_EXTERNAL_GATES"
