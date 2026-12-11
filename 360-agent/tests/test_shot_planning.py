import math

import numpy as np
import pytest

from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, SpatialGraph
from agent360.spatial.planning import ShotIntent, build_shot_plan, compile_camera_trajectory


def _graph(times_ns=None, directions=None, angular_radii=None):
    times_ns = times_ns or [0, 200_000_000, 400_000_000]
    directions = directions or [[0, 0, 1] if index == 0 else [1, 0, 0] for index in range(3)]
    angular_radii = angular_radii or [0.0] * len(times_ns)
    observations = [
        Observation(
            observation_id=f"obs_{index}",
            media_time_ns=times_ns[index],
            direction_xyz=directions[index],
            angular_radius_rad=angular_radii[index],
            observation_type="DETECTION",
            status="OBSERVED",
            provenance={"source": "fixture", "analysis_recipe_version": "v1"},
        )
        for index in range(len(times_ns))
    ]
    return SpatialGraph(
        graph_id="graph_001",
        graph_revision=3,
        asset_id="asset_001",
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=[ObjectNode(object_id="person_001", tracks=[ObjectTrack(track_id="track_001", observations=observations)])],
    )


def test_same_graph_supports_follow_and_reveal_with_configurable_handles():
    graph = _graph()
    follow = build_shot_plan(graph, ShotIntent(target_subject="person_001", camera_action="Follow", aspect_ratio="9:16"))
    reveal = build_shot_plan(graph, ShotIntent(target_subject="person_001", camera_action="Reveal", aspect_ratio="16:9"))

    assert follow.graph_id == reveal.graph_id == "graph_001"
    assert follow.graph_revision == reveal.graph_revision == 3
    assert follow.handle_before_ns == 0
    assert follow.handle_after_ns == 2_000_000_000
    assert reveal.camera_action == "Reveal"
    assert reveal.status == "INFERRED"


def test_spatial_engine_compiles_deterministic_trajectories():
    graph = _graph()
    follow = build_shot_plan(graph, ShotIntent(target_subject="person_001", camera_action="Follow"))
    reveal = build_shot_plan(graph, ShotIntent(target_subject="person_001", camera_action="Reveal"))

    follow_camera = compile_camera_trajectory(follow, graph)
    reveal_camera = compile_camera_trajectory(reveal, graph)

    assert len(follow_camera.keyframes) == 3
    assert follow_camera.keyframes[0].hfov_rad == follow_camera.keyframes[-1].hfov_rad
    assert reveal_camera.keyframes[-1].hfov_rad > reveal_camera.keyframes[0].hfov_rad
    assert compile_camera_trajectory(follow, graph).model_dump() == follow_camera.model_dump()


def test_lead_is_not_in_current_contract():
    with pytest.raises(ValueError):
        ShotIntent(target_subject="person_001", camera_action="Lead")


def test_each_event_offers_three_unselected_viewpoint_plans():
    from agent360.spatial.planning import generate_viewpoint_candidates

    candidates = generate_viewpoint_candidates(_graph(), "person_001", aspect_ratio="9:16")

    assert len(candidates) == 3
    assert {candidate.plan.camera_action for candidate in candidates} == {"Static", "Follow", "Reveal"}
    assert all(candidate.plan.graph_revision == 3 for candidate in candidates)
    assert all(candidate.selected is False for candidate in candidates)
    assert all(candidate.recommendation_reason for candidate in candidates)


def _intent(action="Follow", max_speed=None, min_completeness=0.0, direction_space="center"):
    from agent360.spatial.planning import FramingConstraints, QualityConstraints

    return ShotIntent(
        target_subject="person_001",
        camera_action=action,
        framing_constraints=FramingConstraints(
            motion_direction_space=direction_space,
            horizon="stable",
        ),
        quality_constraints=QualityConstraints(
            max_angular_speed_rad_s=max_speed,
            min_subject_completeness=min_completeness,
        ),
    )


def test_feasible_angular_speed_uses_source_observations_and_slerp():
    from agent360.spatial.critic import evaluate_camera_motion

    plan = build_shot_plan(
        _graph(times_ns=[0, 6_000_000_000], directions=[[0, 0, 1], [1, 0, 0]]),
        _intent(max_speed=0.5),
    )

    camera = compile_camera_trajectory(plan, _graph(times_ns=[0, 6_000_000_000], directions=[[0, 0, 1], [1, 0, 0]]))
    motion = evaluate_camera_motion(camera, 0.5)

    assert plan.constraint_status == "SATISFIED"
    assert motion["status"] == "PASS"
    assert motion["max_angular_speed_rad_s"] <= 0.5 + 1e-9
    assert len(camera.keyframes) > 2
    assert all(np.isclose(np.linalg.norm(keyframe.quaternion_wxyz), 1.0) for keyframe in camera.keyframes)


def test_fixed_short_source_range_is_unsatisfied_not_hidden_by_interpolation():
    from agent360.spatial.critic import evaluate_camera_motion

    graph = _graph(times_ns=[0, 200_000_000], directions=[[0, 0, 1], [1, 0, 0]])
    plan = build_shot_plan(graph, _intent(max_speed=0.5))

    camera = compile_camera_trajectory(plan, graph)
    motion = evaluate_camera_motion(camera, 0.5)

    assert plan.constraint_status == "UNSATISFIED"
    assert plan.constraint_issues
    assert motion["status"] == "FAIL"
    assert motion["max_angular_speed_rad_s"] > 0.5


def test_preserve_lead_room_offsets_gaze_toward_observed_motion():
    from uep.spatial import rotate_vector

    graph = _graph(times_ns=[0, 1_000_000_000], directions=[[0, 0, 1], [1, 0, 0]])
    plan = build_shot_plan(graph, _intent(direction_space="preserve"))

    camera = compile_camera_trajectory(plan, graph)
    view = rotate_vector(camera.keyframes[0].quaternion_wxyz, [0, 0, 1])

    assert view[0] > 0.1
    assert view[2] > 0.9
    assert plan.completeness_qa["keyframes"][0]["lead_room_rad"] > 0


def test_stable_horizon_has_zero_roll_for_pitched_view():
    from uep.spatial import rotate_vector

    direction = np.asarray([0.2, 0.4, 0.8], dtype=float)
    direction /= np.linalg.norm(direction)
    graph = _graph(times_ns=[0], directions=[direction.tolist()])
    plan = build_shot_plan(graph, _intent())

    camera = compile_camera_trajectory(plan, graph)
    quaternion = camera.keyframes[0].quaternion_wxyz
    view = rotate_vector(quaternion, [0, 0, 1])
    right = rotate_vector(quaternion, [1, 0, 0])

    assert view == pytest.approx(direction, abs=1e-9)
    assert right[1] == pytest.approx(0.0, abs=1e-9)


def test_quaternion_slerp_across_yaw_seam_is_short_but_not_speed_certified():
    from uep.spatial import rotate_vector

    angle = math.radians(179)
    graph = _graph(
        times_ns=[0, 1_000_000_000],
        directions=[[math.sin(angle), 0, math.cos(angle)], [-math.sin(angle), 0, math.cos(angle)]],
    )
    plan = build_shot_plan(graph, _intent(max_speed=0.5))

    camera = compile_camera_trajectory(plan, graph)
    middle_view = rotate_vector(camera.at(250_000_000).quaternion_wxyz, [0, 0, 1])

    assert middle_view[0] > 0
    assert middle_view[2] < -0.9
    assert plan.motion_qa["status"] == "FAIL"
    assert not plan.motion_qa["continuous_speed_certified"]
    assert plan.motion_qa["sampled_max_angular_speed_rad_s"] < 0.1
    assert plan.constraint_status == "UNSATISFIED"


def test_large_subject_radius_expands_fov_and_reports_per_keyframe_completeness():
    graph = _graph(times_ns=[0, 1_000_000_000], directions=[[0, 0, 1], [0, 0, 1]], angular_radii=[0.8, 0.8])
    plan = build_shot_plan(graph, _intent(min_completeness=0.9))

    camera = compile_camera_trajectory(plan, graph)
    report = plan.completeness_qa

    assert plan.constraint_status == "SATISFIED"
    assert camera.keyframes[0].hfov_rad > math.radians(90)
    assert report["min_subject_completeness"] >= 0.9
    assert len(report["keyframes"]) == len(camera.keyframes)
    assert {"horizontal_fov_rad", "vertical_fov_rad", "sight_offset_rad", "angular_radius_rad", "visible_fraction"} <= set(report["keyframes"][0])


def test_unachievable_subject_completeness_is_explicitly_unsatisfied():
    from agent360.spatial.planning import evaluate_subject_completeness

    graph = _graph(times_ns=[0], directions=[[0, 0, 1]], angular_radii=[math.pi - 0.01])
    plan = build_shot_plan(graph, _intent(min_completeness=0.9))

    camera = compile_camera_trajectory(plan, graph)
    report = evaluate_subject_completeness(camera, plan, graph)

    assert plan.constraint_status == "UNSATISFIED"
    assert report["status"] == "FAIL"
    assert report["constraint_status"] == "UNSATISFIED"
    assert report["min_subject_completeness"] < 0.9


def test_ranking_exposes_scores_and_explicit_camera_action_priority():
    from agent360.spatial.planning import generate_viewpoint_candidates, rank_viewpoint_candidates

    graph = _graph(times_ns=[0, 4_000_000_000], directions=[[0, 0, 1], [0.2, 0, 1]])
    candidates = generate_viewpoint_candidates(graph, "person_001")

    ranked = rank_viewpoint_candidates(candidates, graph, intent=_intent(action="Follow"))

    assert len(ranked) == 3
    assert ranked[0].plan.camera_action == "Follow"
    assert ranked[0].intent_match == 1.0
    assert all(candidate.score == pytest.approx(candidate.score) for candidate in ranked)
    assert all(candidate.constraint_status == "SATISFIED" for candidate in ranked)
    assert all(candidate.recommendation_reason for candidate in ranked)
    assert [candidate.score for candidate in ranked] == sorted((candidate.score for candidate in ranked), reverse=True)
    assert ranked[-1].score != ranked[0].score


def test_ranking_excludes_physically_infeasible_explicit_action():
    from agent360.spatial.planning import generate_viewpoint_candidates, rank_viewpoint_candidates

    graph = _graph(times_ns=[0, 200_000_000], directions=[[0, 0, 1], [1, 0, 0]])
    candidates = generate_viewpoint_candidates(graph, "person_001")

    ranked = rank_viewpoint_candidates(candidates, graph, intent=_intent(action="Follow", max_speed=0.5))
    follow = next(candidate for candidate in ranked if candidate.plan.camera_action == "Follow")

    assert follow.constraint_status == "UNSATISFIED"
    assert follow.budget_status == "EXCLUDED"
    assert not follow.selected
    assert all(
        candidate.constraint_status == "UNSATISFIED"
        for candidate in ranked
        if candidate.plan.camera_action != "Static"
    )
    static = next(candidate for candidate in ranked if candidate.plan.camera_action == "Static")
    assert static.constraint_status == "SATISFIED"
    assert follow.score < static.score


def test_render_recipe_hash_changes_with_compiled_camera(tmp_path):
    from fractions import Fraction

    from agent360.spatial.render import build_render_recipe_for_plan

    graph = _graph(times_ns=[0, 4_000_000_000], directions=[[0, 0, 1], [1, 0, 0]])
    plan = build_shot_plan(graph, _intent(max_speed=0.5))
    camera = compile_camera_trajectory(plan, graph)
    source = tmp_path / "source.mp4"
    source.write_bytes(b"fixture")
    first = build_render_recipe_for_plan(plan, camera, source, "a" * 64, 5_000_000_000, Fraction(25))
    changed = camera.model_copy(deep=True)
    changed.keyframes[0].hfov_rad += 0.01
    second = build_render_recipe_for_plan(plan, changed, source, "a" * 64, 5_000_000_000, Fraction(25))

    assert first.virtual_camera_sha256 != second.virtual_camera_sha256
    assert first.content_sha256() != second.content_sha256()


@pytest.mark.parametrize("direction_space", ["preserve", "center", "ignore"])
def test_static_keeps_first_observed_direction_in_every_direction_space(direction_space):
    from uep.spatial import rotate_vector

    graph = _graph(times_ns=[0, 1_000_000_000], directions=[[0, 0, 1], [1, 0, 0]])
    plan = build_shot_plan(graph, _intent(action="Static", direction_space=direction_space))

    camera = compile_camera_trajectory(plan, graph)
    views = [rotate_vector(keyframe.quaternion_wxyz, [0, 0, 1]) for keyframe in camera.keyframes]

    assert len(views) == 2
    for view in views:
        assert view == pytest.approx([0, 0, 1], abs=1e-9)


def test_graph_rejects_angular_radius_larger_than_half_great_circle():
    with pytest.raises(ValueError):
        _graph(times_ns=[0], directions=[[0, 0, 1]], angular_radii=[math.pi + 0.01])


def test_compile_uses_same_conservative_continuous_speed_critic_near_pole():
    graph = _graph(
        times_ns=[0, 100_000_000_000],
        directions=[
            [0.0001, math.sqrt(1 - 0.0001**2), 0.0],
            [0.01 * math.cos(2), math.sqrt(1 - 0.01**2), -0.01 * math.sin(2)],
        ],
    )
    plan = build_shot_plan(graph, _intent(max_speed=1.0))

    compile_camera_trajectory(plan, graph)

    assert plan.motion_qa["status"] == "FAIL"
    assert not plan.motion_qa["continuous_speed_certified"]
    assert plan.constraint_status == "UNSATISFIED"
    assert any("cannot certify continuous angular speed near pole" in issue for issue in plan.constraint_issues)


def test_pan_changes_attitude_while_zoom_changes_fov():
    graph = _graph(directions=[[0, 0, 1], [0.1, 0, 1], [0.2, 0, 1]])
    for action in ("Pan", "Zoom"):
        plan = build_shot_plan(graph, ShotIntent(target_subject="person_001", camera_action=action))
        camera = compile_camera_trajectory(plan, graph)
        first, last = camera.keyframes[0], camera.keyframes[-1]
        assert (first.quaternion_wxyz == last.quaternion_wxyz) == (action == "Zoom")
        assert (first.hfov_rad > last.hfov_rad) == (action == "Zoom")
        assert camera.keyframes[1].quaternion_wxyz == first.quaternion_wxyz
        assert camera.keyframes[-2].quaternion_wxyz == last.quaternion_wxyz
