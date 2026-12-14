from __future__ import annotations

import json

import pytest

from agent360.highlight.engine import (
    PanoramicHighlightEngine,
    build_highlight_document,
    synthetic_demo_document,
)
from highlight_test_support import make_graph


def _signals():
    return [
        {
            "candidate_id": "motion",
            "kind": "motion_peak",
            "event_type": "jump",
            "source_range_ns": [1_000_000_000, 5_000_000_000],
            "signal_strength": 0.95,
        },
        {
            "candidate_id": "scene",
            "kind": "scene_change",
            "event_type": "scenery_reveal",
            "source_range_ns": [7_000_000_000, 10_000_000_000],
            "signal_strength": 0.75,
        },
    ]


def test_engine_runs_all_six_layers_end_to_end():
    document = build_highlight_document(
        make_graph(),
        _signals(),
        source_duration_ns=12_000_000_000,
        source_dimensions=(5760, 2880),
        aspect_ratio="16:9",
        scene_profile="ski",
        goal_categories=("action", "achievement"),
        edit_goal="sports_reel",
        target_duration_ns=30_000_000_000,
        max_shots=6,
    )
    assert document.schema_ == "org.ovolab.vidovo.panoramic-highlight/1"
    assert document.status in ("PLANNED", "PARTIAL", "UNCHECKED")
    assert document.events
    assert document.highlights
    assert document.shots
    assert document.edit_plan.status in ("SATISFIED", "SHORTER_THAN_TARGET", "TRIMMED", "EMPTY")
    assert document.critic.status in ("PASS", "PASS_WITH_GAP", "FAIL")
    assert document.limitations
    assert any("Gold Set" in limitation for limitation in document.limitations)
    event_ids = {event.event_id for event in document.events}
    assert all(highlight.event_id in event_ids for highlight in document.highlights)
    assert all(shot.event_id in event_ids for shot in document.shots)
    cut_ids = {cut.shot_id for cut in document.edit_plan.cuts}
    assert cut_ids <= {shot.shot_id for shot in document.shots}
    assert len({shot.shot_id for shot in document.shots}) == len(document.shots)


def test_document_round_trips_through_json_schema():
    document = synthetic_demo_document()
    payload = document.model_dump(mode="json", by_alias=True)
    restored = type(document).model_validate_json(json.dumps(payload))
    assert restored.document_id == document.document_id
    assert restored.schema_ == document.schema_
    assert len(restored.shots) == len(document.shots)


def test_empty_signal_pool_yields_unchecked_document_not_a_fake_highlight():
    document = build_highlight_document(
        make_graph(),
        [],
        source_duration_ns=12_000_000_000,
    )
    assert document.status == "UNCHECKED"
    assert document.events == []
    assert document.highlights == []
    assert document.edit_plan.status == "EMPTY"
    assert document.critic.status in ("PASS", "PASS_WITH_GAP", "FAIL")


def test_engine_rejects_invalid_configuration():
    with pytest.raises(ValueError, match="aspect ratio"):
        PanoramicHighlightEngine(make_graph(), aspect_ratio="4:3")
    with pytest.raises(ValueError, match="target duration"):
        PanoramicHighlightEngine(make_graph(), target_duration_ns=0)
    with pytest.raises(ValueError, match="max_shots"):
        PanoramicHighlightEngine(make_graph(), max_shots=0)


def test_engine_infers_source_duration_from_graph_when_omitted():
    engine = PanoramicHighlightEngine(make_graph(), scene_profile="ski")
    document = engine.run(_signals())
    assert document.source_duration_ns > 12_000_000_000
    assert document.events


def test_engine_requires_duration_for_empty_graph():
    from agent360.spatial.graph import SpatialGraph

    empty = SpatialGraph(
        graph_id="empty",
        graph_revision=1,
        asset_id="empty",
        source_asset_hash="b" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="v1",
        created_at="2026-12-13T00:00:00Z",
        objects=[],
    )
    engine = PanoramicHighlightEngine(empty)
    with pytest.raises(ValueError, match="source duration"):
        engine.run([])


def test_synthetic_demo_is_deterministic():
    first = synthetic_demo_document()
    second = synthetic_demo_document()
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.status == "PLANNED"
