import pytest

from agent360.spatial.graph import (
    ObjectNode,
    ObjectTrack,
    Observation,
    SpatialGraph,
    analysis_cache_key,
    merge_objects,
    revise_graph,
    split_object,
)


@pytest.fixture
def graph():
    observation = Observation(
        observation_id="obs_001",
        media_time_ns=0,
        direction_xyz=[0, 0, 1],
        observation_type="DETECTION",
        status="INFERRED",
        confidence=0.7,
        provenance={"source": "vlm", "model_version": "model_x", "analysis_recipe_version": "v1"},
    )
    return SpatialGraph(
        graph_id="graph_001",
        graph_revision=1,
        asset_id="asset_001",
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=[
            ObjectNode(object_id="person_001", tracks=[ObjectTrack(track_id="track_001", observations=[observation])]),
            ObjectNode(object_id="person_002", tracks=[ObjectTrack(track_id="track_002", observations=[observation])]),
        ],
    )


def test_graph_keeps_object_track_identity_and_inferred_provenance(graph):
    assert graph.objects[0].tracks[0].observations[0].status == "INFERRED"
    assert graph.objects[0].object_id == "person_001"
    assert graph.asset_id == "asset_001"


def test_revision_preserves_parent_and_analysis_changes_invalidate_cache(graph):
    revised = revise_graph(graph, {"analysis_recipe_version": "analysis_v2"})

    assert revised.graph_revision == 2
    assert revised.parent_revision == 1
    assert analysis_cache_key(revised) != analysis_cache_key(graph)


def test_shot_intent_does_not_invalidate_analysis_cache(graph):
    revised = revise_graph(graph, {"status": "HUMAN_VERIFIED"})

    assert analysis_cache_key(revised) == analysis_cache_key(graph)


def test_merge_and_split_preserve_track_evidence(graph):
    merged = merge_objects(graph, ["person_001", "person_002"], "person_merged")
    split = split_object(merged, "person_merged", ["track_002"], "person_reidentified")

    assert merged.graph_revision == 2
    assert len(merged.objects) == 1
    assert len(merged.objects[0].tracks) == 2
    assert split.graph_revision == 3
    assert split.parent_revision == 2
    assert {obj.object_id for obj in split.objects} == {"person_merged", "person_reidentified"}
    assert split.objects[1].tracks[0].observations[0].observation_id == "obs_001"


def test_zero_direction_is_rejected():
    with pytest.raises(ValueError, match="non-zero"):
        Observation(
            observation_id="obs_bad",
            media_time_ns=0,
            direction_xyz=[0, 0, 0],
            observation_type="DETECTION",
            status="UNKNOWN",
            provenance={"source": "test", "analysis_recipe_version": "v1"},
        )


def test_graph_extension_reuses_revision_without_rebuilding(tmp_path, graph):
    from agent360.spatial.persistence import load_or_build_graph
    from uep.project import UEPProject

    project = UEPProject.create(tmp_path / "graph.uep", "Graph")
    calls = []

    def builder():
        calls.append(1)
        return graph

    first = load_or_build_graph(project, graph, builder)
    second = load_or_build_graph(project, graph, builder)

    assert first.graph_id == second.graph_id == "graph_001"
    assert len(calls) == 1
    latest = project.read_extension("org.ovolab.vidovo", "spatial_graph_latest")
    historical = project.read_extension("org.ovolab.vidovo", "spatial_graph_r1")
    assert latest["graph_revision"] == 1
    assert historical["graph_id"] == "graph_001"
