from fractions import Fraction

from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, SpatialGraph
from agent360.spatial.planning import ShotIntent, build_shot_plan, compile_camera_trajectory


def test_render_recipe_tracks_graph_plan_trajectory_and_handle_ranges(tmp_path):
    from agent360.spatial.render import build_render_recipe_for_plan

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
    plan = build_shot_plan(graph, ShotIntent(target_subject="person_001", camera_action="Follow"))
    camera = compile_camera_trajectory(plan, graph)
    source = tmp_path / "sphere.mp4"
    source.write_bytes(b"fixture")

    recipe = build_render_recipe_for_plan(
        plan,
        camera,
        source_path=source,
        source_sha256="a" * 64,
        source_duration_ns=5_000_000_000,
        frame_rate=Fraction(25),
    )

    assert recipe.source_revisions["graph_revision"] == "1"
    assert recipe.source_revisions["shot_plan_version"] == "2.1"
    assert recipe.source_revisions["camera_trajectory_sha256"]
    assert recipe.handle_before_ns == 0
    assert recipe.handle_after_ns == 2_000_000_000
    assert recipe.rendered_range_ns == (0, 2_200_000_000)
    assert recipe.asset_sha256 == "a" * 64
