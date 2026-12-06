from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, SpatialGraph
from agent360.spatial.planning import generate_viewpoint_candidates


def _candidates():
    observation = Observation(
        observation_id="obs_001",
        media_time_ns=0,
        direction_xyz=[0, 0, 1],
        observation_type="DETECTION",
        status="OBSERVED",
        provenance={"source": "fixture", "analysis_recipe_version": "v1"},
    )
    graph = SpatialGraph(
        graph_id="graph_001",
        graph_revision=1,
        asset_id="asset_001",
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=[ObjectNode(object_id="person_001", tracks=[ObjectTrack(track_id="track_001", observations=[observation])])],
    )
    return generate_viewpoint_candidates(graph, "person_001")


def test_selection_is_the_only_render_gate():
    from agent360.review import apply_shot_decisions, plans_to_render

    reviewed = apply_shot_decisions(_candidates(), {"shot_follow_person_001_graph_001_r1": "SELECTED"})

    assert len(plans_to_render(reviewed)) == 1
    assert plans_to_render(reviewed)[0].plan.camera_action == "Follow"


def test_targeted_modification_does_not_rebuild_graph_or_other_plans():
    from agent360.review import modify_shot_candidate

    candidates = _candidates()
    modified = modify_shot_candidate(candidates, "shot_follow_person_001_graph_001_r1", {"aspect_ratio": "9:16"})

    target = next(candidate for candidate in modified if candidate.plan.camera_action == "Follow")
    other = next(candidate for candidate in modified if candidate.plan.camera_action == "Static")
    assert target.plan.aspect_ratio == "9:16"
    assert target.plan.plan_revision == 2
    assert target.plan.graph_revision == 1
    assert other.plan.model_dump() == candidates[0].plan.model_dump()
