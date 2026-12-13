from __future__ import annotations

import math

import pytest

from agent360.highlight.taxonomy import angle_class_for
from agent360.highlight.viewpoints import (
    angle_class_for as viewpoint_angle_class,
    composition_score,
    direction_from_yaw_pitch,
    plan_viewpoints,
    relative_observation_angle_deg,
    sampling_ratio,
    subject_visibility,
    yaw_pitch_deg,
)
from highlight_test_support import make_event, make_graph


def test_direction_yaw_pitch_round_trip():
    for yaw, pitch in [(0.0, 0.0), (45.0, 15.0), (-120.0, -30.0), (179.0, 40.0)]:
        direction = direction_from_yaw_pitch(yaw, pitch)
        recovered_yaw, recovered_pitch = yaw_pitch_deg(direction)
        assert math.isclose(((recovered_yaw - yaw + 180.0) % 360.0) - 180.0, 0.0, abs_tol=1e-6)
        assert math.isclose(recovered_pitch, pitch, abs_tol=1e-6)


def test_relative_observation_angle_distinguishes_front_side_and_rear():
    motion = (0.0, 0.0, 1.0)
    assert math.isclose(relative_observation_angle_deg((0.0, 0.0, -1.0), motion), 0.0, abs_tol=1e-6)
    assert math.isclose(relative_observation_angle_deg((1.0, 0.0, 0.0), motion), 90.0, abs_tol=1e-6)
    assert math.isclose(relative_observation_angle_deg((0.0, 0.0, 1.0), motion), 180.0, abs_tol=1e-6)


def test_angle_class_uses_camera_offset_not_camera_forward():
    motion = (0.0, 0.0, 1.0)
    assert viewpoint_angle_class((0.0, 0.0, -1.0), motion) == "front"
    assert viewpoint_angle_class((-1.0, 0.0, 0.0), motion) == "side"
    assert viewpoint_angle_class((0.0, 0.0, 1.0), motion) == "rear"
    assert angle_class_for(0.0) == "front"


def test_subject_visibility_centered_viewport_is_full_and_opposite_is_zero():
    visible = subject_visibility(
        camera_forward=(0.0, 0.0, 1.0),
        hfov_deg=90.0,
        vfov_deg=60.0,
        subject_direction=(0.0, 0.0, 1.0),
        subject_radius_rad=0.10,
    )
    assert visible == 1.0
    hidden = subject_visibility(
        camera_forward=(0.0, 0.0, 1.0),
        hfov_deg=90.0,
        vfov_deg=60.0,
        subject_direction=(0.0, 0.0, -1.0),
        subject_radius_rad=0.10,
    )
    assert hidden == 0.0


def test_composition_prefers_centered_subject_over_edge():
    centered, _ = composition_score(
        camera_forward=(0.0, 0.0, 1.0),
        hfov_deg=90.0,
        vfov_deg=60.0,
        subject_direction=(0.0, 0.0, 1.0),
        subject_radius_rad=0.10,
        angle_class="front",
    )
    edge, _ = composition_score(
        camera_forward=(0.0, 0.0, 1.0),
        hfov_deg=90.0,
        vfov_deg=60.0,
        subject_direction=(0.70, 0.0, 0.714),
        subject_radius_rad=0.10,
        angle_class="side",
    )
    assert centered > edge


def test_sampling_ratio_drops_as_fov_narrows():
    wide = sampling_ratio(
        hfov_deg=120.0,
        vfov_deg=70.0,
        source_dimensions=(5760, 2880),
        aspect_ratio="16:9",
    )
    narrow = sampling_ratio(
        hfov_deg=60.0,
        vfov_deg=35.0,
        source_dimensions=(5760, 2880),
        aspect_ratio="16:9",
    )
    assert wide > narrow
    assert 0.0 < narrow < 1.0


def test_plan_viewpoints_returns_diverse_schemes_and_quality_fields():
    graph = make_graph()
    event = make_event(category="action", scene="ski")
    viewpoints = plan_viewpoints(
        event,
        graph,
        source_dimensions=(5760, 2880),
        aspect_ratio="16:9",
        scene_profile="ski",
        edit_goal="sports_reel",
        top_k=6,
        goal_categories=("action",),
    )
    assert len(viewpoints) >= 3
    assert {viewpoint.scheme for viewpoint in viewpoints} >= {"best_moment", "natural", "cinematic"}
    assert len({viewpoint.viewpoint_id for viewpoint in viewpoints}) == len(viewpoints)
    assert all(25.0 <= viewpoint.hfov_deg <= 120.0 for viewpoint in viewpoints)
    assert all(0.0 <= viewpoint.subject_visibility <= 1.0 for viewpoint in viewpoints)
    assert all(0.0 <= viewpoint.utility <= 1.0 for viewpoint in viewpoints)
    assert all(viewpoint.reasons for viewpoint in viewpoints)
    assert all(viewpoint.direction_xyz for viewpoint in viewpoints)


def test_plan_viewpoints_honours_top_k_and_scene_anchor_without_subjects():
    graph = make_graph()
    event = make_event(category="scenery", scene="travel")
    event = event.model_copy(update={"subjects": []})
    viewpoints = plan_viewpoints(event, graph, top_k=3, scene_profile="travel")
    assert len(viewpoints) == 3
    assert all(viewpoint.subject_visibility == 0.0 for viewpoint in viewpoints)


def test_plan_viewpoints_rejects_invalid_top_k():
    with pytest.raises(ValueError, match="top_k"):
        plan_viewpoints(make_event(), make_graph(), top_k=0)


def test_plan_viewpoints_avoids_nadir_selfie_stick_hazard():
    graph = make_graph()
    event = make_event(category="action", scene="ski")
    viewpoints = plan_viewpoints(event, graph, source_dimensions=(5760, 2880), top_k=8)
    assert any("nadir_selfie_stick_risk" not in viewpoint.hazards for viewpoint in viewpoints)
