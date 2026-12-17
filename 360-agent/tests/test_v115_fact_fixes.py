"""Regression tests for v1.15 Fact Fixes & Trustworthy Quality (FIX-001 ~ FIX-007, EVAL-001)."""

from __future__ import annotations

from agent360.director_v2.intent import parse_edit_intent_v2
from agent360.director_v2.planner import compute_phase_aware_trim_window, plan_director_sequence
from agent360.director_v2.shot_pool import UnifiedShotPool
from agent360.eval_v2.gold_set import compute_inter_rater_agreement
from agent360.eval_v2.pilot_eval import (
    ComparativeArmResult,
    PilotTaskOutcome,
    build_pilot_evaluation_report,
    compute_north_star_metrics,
    run_causal_attribution_e1_to_e4,
    validate_comparative_conditions,
)
from agent360.highlight.quality_metrics import (
    dynamic_intensity_score,
    evaluate_panoramic_quality,
    framing_score,
    project_direction_to_viewport,
    six_dimension_highlight_value,
    subject_visibility,
)
from agent360.v2.contracts import CandidateShotV2, EventPhaseV2, TimeRangeV2
from agent360.v2.recipes import (
    CropRecipe,
    QuaternionKeyframe,
    QuaternionTrajectory,
    TransformKeyframe,
    TransformTrajectory,
    ViewpointRecipe,
)


def _make_shot(
    shot_id: str,
    engine: str,
    event_value: float,
    shot_quality: float,
    start_ns: int = 0,
    end_ns: int = 8_000_000_000,
    phases: list[EventPhaseV2] | None = None,
    peak_time_ns: int | None = None,
    roles: list[str] | None = None,
    asset_id: str | None = None,
) -> CandidateShotV2:
    if engine == "SPATIAL":
        framing = ViewpointRecipe(recipe_id=f"vp_{shot_id}", viewpoint_type="subject_view")
        motion = QuaternionTrajectory(
            motion_id=f"q_{shot_id}",
            motion_type="follow",
            keyframes=[QuaternionKeyframe(media_time_ns=start_ns)],
        )
    else:
        framing = CropRecipe(recipe_id=f"crop_{shot_id}", strategy="STATIC_CROP")
        motion = TransformTrajectory(
            motion_id=f"p_{shot_id}",
            motion_type="PRESERVE",
            keyframes=[TransformKeyframe(media_time_ns=start_ns, cx=0.5, cy=0.5, width=1.0, height=1.0)],
        )
    return CandidateShotV2(
        shot_id=shot_id,
        asset_id=asset_id or f"asset_{shot_id}",
        projection_ref=f"assets/projections/{shot_id}.json",
        engine=engine,  # type: ignore[arg-type]
        event_id=f"ev_{shot_id}",
        source_range=TimeRangeV2(start_ns=start_ns, end_ns=end_ns),
        event_phases=phases or [],
        peak_time_ns=peak_time_ns,
        event_value=event_value,
        shot_quality=shot_quality,
        score_provenance=f"test_evidence:{shot_id}",
        shot_roles=roles or ["ACTION"],  # type: ignore[arg-type]
        categories=["action"],
        framing_recipe_ref=framing.recipe_id,
        motion_recipe_ref=motion.motion_id,
        framing_recipe=framing,
        motion_recipe=motion,
    )


def test_fix001_fix002_fix003_global_quality_decides_mixed_duration_no_tail_append():
    """FIX-001/002/003: Global candidate quality decides duration; no fixed 1/3 split; no unselected tail."""
    pool = UnifiedShotPool()
    # Two stellar planar shots (95/94) and two weak spatial shots (40/45)
    pool.add(_make_shot("pl_great_1", "PLANAR", 95.0, 94.0, roles=["HOOK", "PEAK"]))
    pool.add(_make_shot("pl_great_2", "PLANAR", 93.0, 92.0, roles=["ACTION", "CLOSURE"]))
    pool.add(_make_shot("sp_weak_1", "SPATIAL", 40.0, 45.0, roles=["ACTION"]))
    pool.add(_make_shot("sp_weak_2", "SPATIAL", 38.0, 42.0, roles=["B_ROLL"]))

    intent = parse_edit_intent_v2("制作一个 6 秒精彩视频", preferences={"max_shots": 2})
    plan = plan_director_sequence(pool, intent)
    # Only 2 shots selected — weak spatial shots must NOT be force-included or appended!
    assert len(plan.shots) == 2
    assert all(s.engine == "PLANAR" for s in plan.shots)
    assert plan.spatial_shot_count == 0
    assert plan.planar_shot_count == 2


def test_fix004_missing_subject_evidence_stays_unchecked_not_085():
    """FIX-004: Missing subject position evidence must stay UNCHECKED and never inflate composition to 0.85."""
    kfs = [
        {"time_s": 0.0, "yaw_deg": 0.0, "pitch_deg": 0.0, "roll_deg": 0.0, "hfov_deg": 85.0},
        {"time_s": 1.0, "yaw_deg": 10.0, "pitch_deg": 0.0, "roll_deg": 0.0, "hfov_deg": 85.0},
    ]
    segs = [{"segment_id": "s1", "start_s": 0.0, "end_s": 2.0, "motion_energy": 0.8, "saliency_delta": 0.8}]

    # No subject_offset_xy and no tracks -> UNCHECKED!
    report = evaluate_panoramic_quality(segs, kfs, tracks=[], reference_segments=segs)
    assert report["diagnostics"]["framing"]["composition_score"] is None
    assert report["diagnostics"]["framing"]["composition_status"] == "UNCHECKED"
    assert report["diagnostics"]["framing"]["subject_evidence_present"] is False
    assert report["check_verdict"] == "UNCHECKED"
    assert report["verdict"] == "UNPROVEN"
    assert any(f["code"] == "subject_position_evidence_missing" for f in report["findings"])
    # Framing score without subject evidence is strictly capped below inflated 0.85+
    assert framing_score(kfs) < 0.80


def test_fix005_true_rectangular_frustum_vertical_edge_roll_and_slerp():
    """FIX-005: True rectangular pinhole frustum handles 16:9 vs 9:16, edge clipping, roll, seam & SLERP."""
    # Subject at yaw=0, pitch=+30 deg with hfov=60 deg:
    # - In 16:9: vfov ~ 36 deg (half = 18 deg) -> OUT OF FRUSTUM!
    # - In 9:16: vfov ~ 91.5 deg (half = 45.7 deg) -> IN FRUSTUM!
    d_up = (0.0, 0.5, 0.8660254)  # pitch = +30 deg
    proj_16_9 = project_direction_to_viewport(d_up, yaw_deg=0.0, pitch_deg=0.0, hfov_deg=60.0, aspect_ratio="16:9")
    proj_9_16 = project_direction_to_viewport(d_up, yaw_deg=0.0, pitch_deg=0.0, hfov_deg=60.0, aspect_ratio="9:16")
    assert proj_16_9["in_frustum"] is False
    assert proj_9_16["in_frustum"] is True

    # Subject at horizontal edge with angular_radius -> partial coverage & edge_clipped=True
    d_edge = (0.5, 0.0, 0.8660254)  # yaw = +30 deg, exact boundary of hfov=60 deg
    proj_edge = project_direction_to_viewport(
        d_edge, yaw_deg=0.0, pitch_deg=0.0, hfov_deg=60.0, aspect_ratio="16:9", angular_radius_rad=0.10
    )
    assert proj_edge["edge_clipped"] is True
    assert 0.35 <= proj_edge["coverage_ratio"] <= 0.65

    # Behind camera -> rejected
    proj_back = project_direction_to_viewport((0.0, 0.0, -1.0), yaw_deg=0.0, pitch_deg=0.0, hfov_deg=90.0)
    assert proj_back["in_front"] is False
    assert proj_back["in_frustum"] is False

    # Sparse keyframes SLERP catches intermediate subject dropout accurately
    sparse_kfs = [
        {"time_s": 0.0, "yaw_deg": 0.0, "pitch_deg": 0.0, "hfov_deg": 60.0},
        {"time_s": 2.0, "yaw_deg": 90.0, "pitch_deg": 0.0, "hfov_deg": 60.0},
    ]
    # At t=1.0, SLERP camera is at yaw=45 deg; subject at yaw=45 deg is visible, at yaw=-45 deg is lost
    vis_on = subject_visibility([{"time_s": 1.0, "yaw_deg": 45.0, "pitch_deg": 0.0}], sparse_kfs)
    vis_off = subject_visibility([{"time_s": 1.0, "yaw_deg": -45.0, "pitch_deg": 0.0}], sparse_kfs)
    assert vis_on >= 0.95
    assert vis_off == 0.0


def test_fix006_static_high_value_not_undervalued_by_low_dynamic_intensity():
    """FIX-006: Quiet sunset / child smiling / key quote retain high highlight_value despite low motion."""
    sunset_seg = {
        "segment_id": "sunset_01",
        "start_s": 0.0,
        "end_s": 5.0,
        "motion_energy": 0.05,
        "saliency_delta": 0.10,
        "categories": ["visual", "scenery"],
        "six_dim_value": {
            "event_value": 0.55,
            "visual_value": 0.96,
            "action_value": 0.05,
            "emotion_value": 0.78,
            "information_value": 0.10,
            "personal_value": 0.60,
        },
    }
    dyn = dynamic_intensity_score([sunset_seg])
    val = six_dimension_highlight_value(sunset_seg, scene_profile="travel")
    assert dyn < 0.30
    assert val["highlight_value"] >= 0.72
    assert val["dominant_dimension"] == "visual_value"

    kfs = [{"time_s": 2.5, "yaw_deg": 0.0, "pitch_deg": 0.0, "hfov_deg": 90.0}]
    tracks = [{"time_s": 2.5, "yaw_deg": 0.0, "pitch_deg": 0.0}]
    report = evaluate_panoramic_quality([sunset_seg], kfs, tracks, reference_segments=[sunset_seg], scene_profile="travel")
    assert report["verdict"] == "PASS"
    assert report["scores"]["dynamic_intensity"] < 0.30
    assert report["scores"]["highlight_value"] >= 0.72


def test_fix007_phase_aware_trim_preserves_late_peak_not_midpoint():
    """FIX-007: Trimming an event whose peak occurs near the end preserves the peak instead of midpoint."""
    phases = [
        EventPhaseV2(phase="setup", start_ns=0, end_ns=5_000_000_000),
        EventPhaseV2(phase="build_up", start_ns=5_000_000_000, end_ns=7_500_000_000),
        EventPhaseV2(phase="peak", start_ns=7_500_000_000, end_ns=9_000_000_000),
        EventPhaseV2(phase="reaction", start_ns=9_000_000_000, end_ns=10_000_000_000),
    ]
    shot = _make_shot(
        "late_peak",
        "SPATIAL",
        90.0,
        88.0,
        start_ns=0,
        end_ns=10_000_000_000,
        phases=phases,
        peak_time_ns=8_250_000_000,
    )
    p_start, p_end = compute_phase_aware_trim_window(shot, desired_dur=3_000_000_000)
    # Midpoint trim would have produced [3.5s, 6.5s], completely dropping the [7.5s, 9.0s] peak!
    assert p_start <= 7_500_000_000
    assert p_end >= 9_000_000_000
    assert p_end - p_start == 3_000_000_000


def test_eval001_gold_set_omissions_boundary_disagreement_and_pilot_harness(tmp_path):
    """EVAL-001: Agreement reports omissions + boundary deltas; pilot harness validates comparatives & KPIs."""
    ra = {
        "rater_id": "human_a",
        "segments": [
            {"segment_id": "a1", "start_ns": 0, "end_ns": 4_000_000_000, "decision": "keep", "camera_or_crop_quality": 4.5, "excitement_rating": 4.2},
            {"segment_id": "a2", "start_ns": 10_000_000_000, "end_ns": 14_000_000_000, "decision": "keep", "camera_or_crop_quality": 4.0, "excitement_rating": 4.0},
        ],
    }
    rb = {
        "rater_id": "human_b",
        "segments": [
            {"segment_id": "b1", "start_ns": 400_000_000, "end_ns": 4_200_000_000, "decision": "keep", "camera_or_crop_quality": 4.4, "excitement_rating": 4.1},
        ],
    }
    agr = compute_inter_rater_agreement(ra, rb, iou_threshold=0.5)
    assert agr["unmatched_a_count"] == 1
    assert agr["omission_rate_b"] == 0.5
    assert agr["boundary_disagreement"]["mean_start_delta_ms"] == 400.0
    assert agr["boundary_disagreement"]["mean_end_delta_ms"] == 200.0
    assert "matched_only_kappa" in agr

    # Comparative condition guard rejects mismatched aspect ratios
    arm_v = ComparativeArmResult(group="E_vidovo_baseline", asset_id="clip1", input_fingerprint="sha:abc", aspect_ratio="16:9", target_duration_s=15.0)
    arm_c = ComparativeArmResult(group="B_insta360_auto", asset_id="clip1", input_fingerprint="sha:abc", aspect_ratio="9:16", target_duration_s=15.0)
    comp = validate_comparative_conditions(arm_v, arm_c)
    assert comp["comparable"] is False
    assert "aspect_ratio_mismatch" in comp["mismatches"]

    # Pilot report & North-Star KPIs keep unmeasured human fields UNCHECKED
    outcomes = [
        PilotTaskOutcome(task_id="t1", asset_id="clip1", engine="SPATIAL", s_a_recall=0.92, selected_precision=0.85, key_action_subject_visibility=0.96, critical_tech_failures=0),
    ]
    attr = run_causal_attribution_e1_to_e4(
        gold_segments=[{"segment_id": "g1", "start_s": 0.0, "end_s": 3.0}],
        predicted_segments=[{"segment_id": "p1", "start_s": 0.0, "end_s": 3.0, "motion_energy": 0.8, "saliency_delta": 0.8}],
        keyframes=[{"time_s": 1.5, "yaw_deg": 0.0, "pitch_deg": 0.0, "hfov_deg": 85.0}],
        tracks=[{"time_s": 1.5, "yaw_deg": 0.0, "pitch_deg": 0.0}],
    )
    out_file = tmp_path / "pilot_report.json"
    report = build_pilot_evaluation_report(
        pilot_name="v115_pilot",
        outcomes=outcomes,
        attribution_results=attr,
        output_path=out_file,
    )
    assert out_file.is_file()
    assert report["kpis"]["north_star"]["status"] == "UNCHECKED"
    assert report["kpis"]["auxiliary"]["s_a_highlight_recall"]["value"] == 0.92
    assert len(report["causal_attribution"]) == 2
