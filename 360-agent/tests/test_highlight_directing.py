from __future__ import annotations

import math

import pytest

from agent360.highlight.directing import (
    compile_camera_path,
    phase_moves,
    temporal_completeness,
)
from agent360.highlight.viewpoints import plan_viewpoints
from highlight_test_support import make_event, make_graph


def _path_for(category="action", scene="ski", scheme="best_moment"):
    graph = make_graph()
    event = make_event(category=category, scene=scene)
    viewpoint = next(
        item
        for item in plan_viewpoints(
            event,
            graph,
            source_dimensions=(5760, 2880),
            scene_profile=scene,
            top_k=6,
        )
        if item.scheme == scheme
    )
    return event, compile_camera_path(event, viewpoint, graph, scene_profile=scene)


def test_phase_moves_are_purposeful_and_scene_aware():
    action = make_event(category="action", scene="ski")
    moves = phase_moves(action)
    assert moves["prelude"] == "lead"
    assert moves["build_up"] == "follow_tracking"
    assert moves["peak"] == "static_lock"
    assert moves["resolution"] == "zoom"

    scenery = make_event(category="scenery", scene="travel")
    scenery_moves = phase_moves(scenery)
    assert scenery_moves["resolution"] == "reveal"
    assert scenery_moves["peak"] == "static_lock"


def test_all_five_camera_moves_are_reachable_across_scenes():
    reached = set(phase_moves(make_event(category="action", scene="ski")).values())
    reached |= set(phase_moves(make_event(category="scenery", scene="travel")).values())
    assert reached == {"static_lock", "follow_tracking", "reveal", "lead", "zoom"}


def test_compiled_path_has_strictly_increasing_keyframes_and_phase_labels():
    event, path = _path_for()
    assert len(path.keyframes) >= 2
    times = [keyframe.media_time_ns for keyframe in path.keyframes]
    assert times == sorted(times)
    assert len(set(times)) == len(times)
    assert all(keyframe.hfov_deg > 0 for keyframe in path.keyframes)
    assert all(math.isfinite(keyframe.yaw_deg) for keyframe in path.keyframes)
    assert all(
        math.isclose(math.hypot(*keyframe.quaternion_wxyz), 1.0, abs_tol=1e-9)
        for keyframe in path.keyframes
    )
    assert path.event_id == event.event_id
    assert path.viewpoint_id
    assert "peak" in path.phase_moves


def test_keyframe_quaternion_matches_yaw_pitch_forward_direction():
    from uep.spatial import rotate_vector

    _, path = _path_for()
    for keyframe in path.keyframes:
        forward = rotate_vector(keyframe.quaternion_wxyz, [0, 0, 1])
        expected = [
            math.cos(math.radians(keyframe.pitch_deg)) * math.sin(math.radians(keyframe.yaw_deg)),
            math.sin(math.radians(keyframe.pitch_deg)),
            math.cos(math.radians(keyframe.pitch_deg)) * math.cos(math.radians(keyframe.yaw_deg)),
        ]
        assert forward == pytest.approx(expected, abs=1e-6)


def test_path_metrics_are_non_negative_and_status_is_explicit():
    _, path = _path_for()
    assert path.max_angular_speed_deg_s >= 0.0
    assert path.max_angular_acceleration_deg_s2 >= 0.0
    assert path.max_angular_jerk_deg_s3 >= 0.0
    assert path.max_fov_speed_deg_s >= 0.0
    assert path.horizon_error_deg >= 0.0
    assert path.peak_stability_deg_s >= 0.0
    assert path.status in ("PASS", "PASS_WITH_GAP", "FAIL")
    assert isinstance(path.issues, list)


def test_temporal_completeness_covers_every_event_phase():
    event, path = _path_for()
    assert temporal_completeness(event, path) == 1.0


def test_reveal_path_widens_fov_toward_environment():
    event, path = _path_for(category="scenery", scene="travel", scheme="cinematic")
    reveal_keyframes = [
        keyframe for keyframe in path.keyframes if keyframe.phase == "resolution"
    ]
    if len(reveal_keyframes) >= 2:
        assert reveal_keyframes[-1].hfov_deg >= reveal_keyframes[0].hfov_deg - 1e-6


def test_static_peak_remains_more_stable_than_following_build_up():
    _, path = _path_for(category="action", scene="ski")
    peak_speeds = []
    build_speeds = []
    for start, end in zip(path.keyframes, path.keyframes[1:]):
        dt = (end.media_time_ns - start.media_time_ns) / 1_000_000_000
        if dt <= 1e-9:
            continue
        speed = abs(end.yaw_deg - start.yaw_deg) / dt
        if start.phase == "peak":
            peak_speeds.append(speed)
        if start.phase == "build_up":
            build_speeds.append(speed)
    if peak_speeds and build_speeds:
        assert max(peak_speeds) <= max(build_speeds) + 5.0
