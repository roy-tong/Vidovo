from __future__ import annotations

from agent360.highlight.contracts import (
    CameraKeyframe,
    CameraPath,
    EditCut,
    EditPlan,
    PhaseAllocation,
    ShotDesign,
)
from agent360.highlight.critic import apply_rework, critique_sequence, critique_shot
from agent360.highlight.directing import compile_camera_path
from agent360.highlight.evaluation import score_shot_quality, shot_quality_dimensions
from agent360.highlight.viewpoints import plan_viewpoints
from highlight_test_support import make_event, make_graph, make_viewpoint


def _quality(value=0.9):
    return score_shot_quality(
        shot_quality_dimensions(
            subject_visibility=value,
            action_legibility=value,
            composition=value,
            motion_naturalness=value,
            temporal_completeness=value,
            sampling_quality=value,
            occlusion_distortion=value,
            scene_style_match=value,
        )
    )


def _shot(event, *, shot_id="shot_good", viewpoint=None, path=None, quality=None, status="SELECTED"):
    return ShotDesign(
        shot_id=shot_id,
        event_id=event.event_id,
        scheme="best_moment",
        viewpoint=viewpoint or make_viewpoint(event=event),
        camera_path=path,
        quality=quality or _quality(),
        status=status,
    )


def _path(event, *, max_speed=5.0):
    graph = make_graph()
    viewpoint = make_viewpoint(event=event)
    path = compile_camera_path(event, viewpoint, graph, scene_profile=event.scene_profile)
    return path.model_copy(
        update={
            "max_angular_speed_deg_s": max_speed,
            "max_angular_acceleration_deg_s2": 10.0,
            "max_angular_jerk_deg_s3": 20.0,
            "max_fov_speed_deg_s": 2.0,
            "horizon_error_deg": 0.0,
            "peak_stability_deg_s": min(max_speed, 5.0),
            "status": "PASS" if max_speed <= 45.0 else "FAIL",
            "issues": [] if max_speed <= 45.0 else ["angular_speed too high"],
        }
    )


def test_good_shot_passes_objective_checks():
    event = make_event()
    shot = _shot(event, path=_path(event))
    report = critique_shot(shot, event=event)
    assert report.status in ("PASS", "PASS_WITH_GAP")
    assert report.rework_route in ("NONE", "WIDEN_FOV")
    assert report.checks


def test_missing_camera_path_routes_to_rebuild():
    event = make_event()
    shot = _shot(event, path=None)
    report = critique_shot(shot, event=event)
    assert report.status == "FAIL"
    assert report.rework_route == "REBUILD_SHOT"


def test_low_visibility_routes_to_adjust_viewpoint():
    event = make_event()
    viewpoint = make_viewpoint(event=event, visibility=0.2, composition=0.2, action=0.2)
    shot = _shot(event, viewpoint=viewpoint, path=_path(event))
    report = critique_shot(shot, event=event)
    assert report.status == "FAIL"
    assert report.rework_route == "ADJUST_VIEWPOINT"


def test_overspeed_routes_to_smooth_motion():
    event = make_event()
    shot = _shot(event, path=_path(event, max_speed=120.0))
    report = critique_shot(shot, event=event)
    assert report.status == "FAIL"
    assert report.rework_route == "SMOOTH_MOTION"


def test_sequence_critic_detects_duplicate_events_and_low_diversity():
    event = make_event()
    shot = _shot(event, path=_path(event))
    cut = EditCut(
        shot_id=shot.shot_id,
        event_id=event.event_id,
        start_ns=event.source_range_ns[0],
        end_ns=event.source_range_ns[1],
        duration_ns=event.source_range_ns[1] - event.source_range_ns[0],
        role="peak",
        phase_structure=[
            PhaseAllocation(
                phase="peak",
                start_ns=event.source_range_ns[0],
                end_ns=event.source_range_ns[1],
                ratio=1.0,
            )
        ],
    )
    plan = EditPlan(
        target_duration_ns=30_000_000_000,
        total_duration_ns=cut.duration_ns * 2,
        cuts=[cut, cut.model_copy(update={"shot_id": "second"})],
        shot_count=2,
        diversity_ratio=0.5,
        status="SATISFIED",
    )
    critic = critique_sequence([shot], plan, events=[event])
    assert critic.duplicate_events == [event.event_id]
    assert critic.status in ("PASS_WITH_GAP", "FAIL")


def test_apply_rework_swaps_failed_shot_for_acceptable_candidate():
    event = make_event()
    failed = _shot(event, shot_id="shot_failed", path=None, status="SELECTED")
    alternative = _shot(event, shot_id="shot_alt", path=_path(event), status="CANDIDATE")
    critic = critique_sequence([failed], EditPlan(
        total_duration_ns=0,
        cuts=[],
        shot_count=0,
        diversity_ratio=0.0,
        status="EMPTY",
    ), events=[event])
    updated, new_critic, receipts = apply_rework([failed, alternative], critic)
    assert receipts
    statuses = {shot.shot_id: shot.status for shot in updated}
    assert statuses["shot_failed"] == "REJECTED"
    assert statuses["shot_alt"] == "SELECTED"
    assert new_critic.rework_receipts
