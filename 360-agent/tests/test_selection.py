import json

from agent360.intent import parse_editing_intent
from agent360.jobs import JobManifest, OutputTarget
from agent360.selection import select_highlights
from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, Provenance, SpatialGraph
from uep.ingest import SourceAsset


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


def _candidate(index, strength, source_range_ns=None, status="UNVERIFIED"):
    start_ns = index * 2_000_000_000 if source_range_ns is None else source_range_ns[0]
    end_ns = start_ns + 1_000_000_000 if source_range_ns is None else source_range_ns[1]
    return {
        "candidate_id": f"candidate_{index:04d}",
        "asset_id": "asset_001",
        "source_range_ns": [start_ns, end_ns],
        "event": {"type": "visual_change", "description": "Unverified visual signal"},
        "subjects": [],
        "signal_strength": strength,
        "evidence_refs": [f"candidate_{index:04d}.jpg"],
        "source_signals": ["visual_change"],
        "status": status,
    }


def _pool(candidates):
    return {
        "schema": "uep.candidate-pool/1",
        "asset_id": "asset_001",
        "candidates": candidates,
        "selected_highlights": [],
        "selection_status": "NOT_STARTED",
    }


def _graph_with_observations(media_times_ns):
    provenance = Provenance(source="fixture", analysis_recipe_version="analysis_v1")
    observation = Observation(
        observation_id="observation_0001",
        media_time_ns=0,
        direction_xyz=[0, 0, 1],
        observation_type="DETECTION",
        status="OBSERVED",
        provenance=provenance,
    )
    track = ObjectTrack(
        track_id="track_0001",
        observations=[
            observation.model_copy(
                update={
                    "observation_id": f"observation_{index:04d}",
                    "media_time_ns": media_time_ns,
                }
            )
            for index, media_time_ns in enumerate(media_times_ns, start=1)
        ],
    )
    return _graph().model_copy(
        update={"objects": [ObjectNode(object_id="subject_0001", tracks=[track])]}
    )


def _intent(max_shots=2, pace=None, target_duration_seconds=30):
    preferences = {"max_shots": str(max_shots)}
    if pace is not None:
        preferences["pace"] = pace
    return parse_editing_intent(
        "滑雪，突出跳跃",
        preferences,
        OutputTarget(target_duration_seconds=target_duration_seconds),
    )


def test_selection_is_bounded_inferred_and_preserves_unselected_candidates():
    pool = _pool([_candidate(index, index / 10) for index in range(5)])

    selected = select_highlights(pool, _intent(max_shots=2), _graph())

    assert [item["candidate_id"] for item in selected["selected_highlights"]] == [
        "candidate_0004",
        "candidate_0003",
    ]
    assert selected["selection_status"] == "INFERRED"
    assert selected["selection_algorithm_version"] == "highlight-selection-v1"
    assert selected["unfulfilled_capabilities"] == ["event_detection:jump"]
    for item in selected["selected_highlights"]:
        assert item["status"] == "SELECTED"
        assert item["selection_kind"] == "INFERRED"
        assert item["score"] == item["signal_strength"]
        assert "signal_strength" in item["reason"]
        assert item["evidence_refs"]
        assert item["source_signals"] == ["visual_change"]
        assert item["event"]["type"] == "visual_change"
        assert item["spatial_graph_id"] == "graph_001"
        assert item["graph_revision"] == 1
    unselected = [item for item in selected["candidates"] if item["status"] != "SELECTED"]
    assert len(unselected) == 3
    assert all(item["status"] in {"UNKNOWN", "UNVERIFIED"} for item in unselected)
    assert all("selection_kind" not in item for item in unselected)


def test_overlapping_candidates_are_deduplicated_by_signal_strength():
    candidates = [
        _candidate(1, 0.8, [0, 2_000_000_000]),
        _candidate(2, 0.9, [1_000_000_000, 3_000_000_000]),
        _candidate(3, 0.7, [4_000_000_000, 5_000_000_000]),
    ]

    selected = select_highlights(_pool(candidates), _intent(max_shots=3), _graph())

    assert [item["candidate_id"] for item in selected["selected_highlights"]] == [
        "candidate_0002",
        "candidate_0003",
    ]
    rejected = next(item for item in selected["candidates"] if item["candidate_id"] == "candidate_0001")
    assert rejected["status"] == "UNVERIFIED"
    assert "selection_kind" not in rejected


def test_pace_changes_duration_tie_break_with_an_explicit_reason():
    candidates = [
        _candidate(1, 0.8, [0, 2_000_000_000]),
        _candidate(2, 0.8, [3_000_000_000, 4_000_000_000]),
    ]

    fast = select_highlights(
        _pool(candidates), _intent(max_shots=1, pace="fast", target_duration_seconds=None), _graph()
    )
    slow = select_highlights(
        _pool(candidates), _intent(max_shots=1, pace="slow", target_duration_seconds=None), _graph()
    )

    assert fast["selected_highlights"][0]["candidate_id"] == "candidate_0002"
    assert slow["selected_highlights"][0]["candidate_id"] == "candidate_0001"
    assert "fast" in fast["selected_highlights"][0]["reason"]
    assert "shorter" in fast["selected_highlights"][0]["reason"]
    assert "slow" in slow["selected_highlights"][0]["reason"]
    assert "longer" in slow["selected_highlights"][0]["reason"]
    assert fast["selection_receipt"]["pace"]["duration_tie_break"] == "SHORTER_FIRST"
    assert slow["selection_receipt"]["pace"]["duration_tie_break"] == "LONGER_FIRST"


def test_target_duration_limits_unique_selected_source_duration():
    candidates = [
        _candidate(1, 0.9, [0, 1_000_000_000]),
        _candidate(2, 0.8, [2_000_000_000, 3_000_000_000]),
        _candidate(3, 0.7, [4_000_000_000, 5_000_000_000]),
    ]

    limited = select_highlights(
        _pool(candidates), _intent(max_shots=3, target_duration_seconds=1), _graph()
    )
    expanded = select_highlights(
        _pool(candidates), _intent(max_shots=3, target_duration_seconds=2), _graph()
    )

    assert [item["candidate_id"] for item in limited["selected_highlights"]] == ["candidate_0001"]
    assert [item["candidate_id"] for item in expanded["selected_highlights"]] == [
        "candidate_0001",
        "candidate_0002",
    ]
    assert limited["selection_receipt"]["duration"]["selected_source_duration_ns"] == 1_000_000_000
    assert expanded["selection_receipt"]["duration"]["selected_source_duration_ns"] == 2_000_000_000
    assert limited["selection_receipt"]["duration"]["status"] == "SATISFIED"
    assert limited["selection_receipt"]["duration"]["excluded_candidate_ids"] == [
        "candidate_0002",
        "candidate_0003",
    ]


def test_oversized_single_candidate_requires_downstream_trim():
    candidate = _candidate(1, 0.9, [0, 3_000_000_000])

    selected = select_highlights(
        _pool([candidate]), _intent(max_shots=1, target_duration_seconds=1), _graph()
    )

    highlight = selected["selected_highlights"][0]
    assert highlight["requires_downstream_trim"] is True
    assert highlight["downstream_trim_ns"] == 2_000_000_000
    duration = selected["selection_receipt"]["duration"]
    assert duration["status"] == "REQUIRES_DOWNSTREAM_TRIM"
    assert duration["selected_source_duration_ns"] == 3_000_000_000
    assert duration["target_duration_ns"] == 1_000_000_000


def test_graph_observation_count_breaks_otherwise_equal_candidate_ties():
    candidates = [
        _candidate(1, 0.8, [0, 1_000_000_000]),
        _candidate(2, 0.8, [2_000_000_000, 3_000_000_000]),
    ]
    graph = _graph_with_observations([100_000_000, 2_100_000_000, 2_200_000_000])

    selected = select_highlights(
        _pool(candidates), _intent(max_shots=1, target_duration_seconds=None), graph
    )

    highlight = selected["selected_highlights"][0]
    assert highlight["candidate_id"] == "candidate_0002"
    assert highlight["score_components"]["graph_observation_count"] == 2
    assert highlight["score_components"]["graph_observation_coverage_ratio"] == 2 / 3
    assert "observations" in highlight["reason"]


def test_selection_receipt_separates_candidate_planning_and_unchecked_intent():
    selected = select_highlights(
        _pool([_candidate(1, 0.8)]), _intent(max_shots=1, pace="fast"), _graph()
    )

    receipt = selected["selection_receipt"]
    assert receipt["candidate_intent_fields"] == ["max_shots", "target_duration_ns", "pace"]
    assert receipt["planning_intent_fields"] == ["camera_action", "style", "aspect_ratio"]
    assert receipt["unchecked_intent_fields"] == [
        "scene",
        "requested_events",
        "unverified_event_requests",
    ]


def test_edit_builds_graph_selects_before_spatial_render_and_persists_pool(monkeypatch, tmp_path):
    from agent360.job_executor import execute_edit_job
    from uep.synthetic import create_synthetic_video

    source = tmp_path / "source.osv"
    source.write_bytes(b"raw")
    workspace = tmp_path / "workspace"
    sphere = workspace / "assets" / "asset_001_001" / "sphere.mp4"
    sphere.parent.mkdir(parents=True)
    create_synthetic_video(sphere, width=128, height=64, frame_rate=5, duration_ns=1_000_000_000)
    pool = _pool([_candidate(index, index / 10) for index in range(5)])
    asset = SourceAsset(
        asset_id="asset_001",
        brand="dji",
        source_format="osv",
        source_uris=[source.as_uri()],
        size_bytes=source.stat().st_size,
    )
    rendered = []
    delivered = {}

    monkeypatch.setattr("agent360.job_executor.discover_media", lambda path: [asset])
    monkeypatch.setattr(
        "agent360.job_executor.process_raw_asset",
        lambda *args, **kwargs: {"sphere": str(sphere), "source_sha256": "a" * 64},
    )
    monkeypatch.setattr(
        "agent360.job_executor.analyze_spherical_asset",
        lambda *args, **kwargs: {
            "status": "DELIVERED",
            "pool": pool,
            "tracking": {"tracks": []},
        },
    )
    monkeypatch.setattr("agent360.job_executor._sensors_for_asset", lambda *args: object())
    monkeypatch.setattr("agent360.job_executor.motion_candidates", lambda sensors: [])
    monkeypatch.setattr("agent360.job_executor.merge_candidate_events", lambda candidates: candidates)

    def fake_render(project, output_directory, include_nle=False):
        plans = project.read_extension("org.ovolab.vidovo", "shot_plans")
        selected = [candidate["plan"] for candidate in plans["candidates"] if candidate["selected"]]
        rendered.extend(plan["shot_id"] for plan in selected)
        return {
            "status": "DELIVERED",
            "shots": [{"shot_id": plan["shot_id"]} for plan in selected],
            "receipt": "spatial-render.json",
        }

    monkeypatch.setattr("agent360.edit_pipeline.render_selected_project_shots", fake_render)

    def fake_finalize(job, output_directory, shots, candidates, artifacts, receipts, **kwargs):
        delivered["shots"] = shots
        delivered["candidates"] = candidates
        return {"status": "DELIVERED", "artifacts": artifacts, "receipt_refs": receipts}

    monkeypatch.setattr("agent360.job_executor.finalize_delivery", fake_finalize)
    job = JobManifest(
        job_id="job_001",
        source_directory=str(tmp_path),
        task="滑雪跳跃",
        preferences={"max_shots": "2"},
    )

    result = execute_edit_job(job, workspace, lambda: False, lambda *args: None)

    assert result["status"] == "DELIVERED"
    assert len(rendered) == 2
    assert len(delivered["shots"]) == 2
    assert len(delivered["candidates"]) == 2
    persisted = json.loads((workspace / "assets" / "asset_001_001" / "candidate_pool.json").read_text(encoding="utf-8"))
    assert len(persisted["selected_highlights"]) == 2
    assert len(persisted["candidates"]) == 5
    assert sum(item["status"] == "SELECTED" for item in persisted["candidates"]) == 2
    assert all(item["selection_kind"] == "INFERRED" for item in persisted["selected_highlights"])
    assert all(item["event"]["type"] == "visual_change" for item in persisted["candidates"])
