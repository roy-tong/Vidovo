from agent360.jobs import JobManifest
from agent360.spatial.graph import SpatialGraph


def _graph():
    return SpatialGraph(
        graph_id="graph_001",
        graph_revision=1,
        asset_id="asset_001",
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
    )


def test_job_manifest_defaults_to_edit_and_supports_discovery():
    job = JobManifest(job_id="job_001", source_directory="/tmp/source", task="test", mode="discovery")

    assert job.mode == "discovery"
    assert JobManifest(job_id="job_002", source_directory="/tmp/source", task="test").mode == "edit"


def test_discovery_candidates_are_not_selected_by_default():
    from agent360.job_executor import build_discovery_pool

    report = build_discovery_pool(
        [{"candidate_id": "visual_001", "source_range_ns": [0, 200_000_000], "event": {"type": "visual_change"}}],
        [],
        _graph(),
    )

    assert report["selected_highlights"] == []
    assert report["candidates"][0]["status"] == "UNKNOWN"
    assert report["candidates"][0]["source_signals"] == ["visual_change"]
    assert report["candidates"][0]["spatial_graph_id"] == "graph_001"
    assert report["candidates"][0]["graph_revision"] == 1


def test_tracking_builds_graph_without_promoting_predictions():
    from agent360.spatial.graph import build_spatial_graph_from_tracking

    graph = build_spatial_graph_from_tracking(
        asset_id="asset_001",
        source_asset_hash="a" * 64,
        tracking_report={
            "tracks": [{
                "subject_id": "subject_01",
                "subject_hint": "unverified_subject",
                "observations": [{
                    "media_time_ns": 0,
                    "direction_wxyz": [0, 0, 1],
                    "angular_radius_rad": 0.1,
                    "observation_type": "PREDICTION",
                    "status": "UNVERIFIED",
                }],
            }],
        },
        graph_id="graph_001",
    )

    assert graph.objects[0].tracks[0].observations[0].observation_type == "PREDICTION"
    assert graph.status == "UNKNOWN"
    assert graph.objects[0].tracks[0].observations[0].status == "UNKNOWN"
