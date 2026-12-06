import math

import pytest

from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, SpatialGraph
from agent360.spatial.planning import ShotIntent, build_shot_plan, compile_camera_trajectory


def _graph():
    observations = [
        Observation(
            observation_id=f"obs_{index}",
            media_time_ns=index * 200_000_000,
            direction_xyz=[0, 0, 1] if index == 0 else [1, 0, 0],
            observation_type="DETECTION",
            status="OBSERVED",
            provenance={"source": "fixture", "analysis_recipe_version": "v1"},
        )
        for index in range(3)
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
