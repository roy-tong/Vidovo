from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent360.highlight.integration import document_from_job, signals_from_pool
from highlight_test_support import make_graph


def _job(tmp_path, *, with_artifacts=True):
    graph_path = tmp_path / "graph.json"
    pool_path = tmp_path / "pool.json"
    graph_path.write_text(make_graph().model_dump_json(by_alias=True), encoding="utf-8")
    pool_path.write_text(
        json.dumps(
            {
                "source_duration_ns": 12_000_000_000,
                "source_dimensions": [5760, 2880],
                "candidates": [
                    {
                        "candidate_id": "pool_001",
                        "source_range_ns": [1_000_000_000, 5_000_000_000],
                        "signal_strength": 0.9,
                        "event": {"type": "jump"},
                        "status": "SELECTED",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    artifacts = [
        SimpleNamespace(kind="candidate_pool", status="AVAILABLE", uri=str(pool_path)),
        SimpleNamespace(kind="spatial_graph", status="AVAILABLE", uri=str(graph_path)),
    ] if with_artifacts else []
    return SimpleNamespace(
        artifacts=artifacts,
        preferences={"scene": "ski", "edit_goal": "sports_reel", "requested_events": ["jump"]},
        output=SimpleNamespace(aspect_ratio="16:9", target_duration_seconds=30),
    )


def test_signals_from_pool_maps_ranges_and_event_types():
    signals = signals_from_pool(
        {
            "candidates": [
                {
                    "candidate_id": "c1",
                    "source_range_ns": [1, 2],
                    "signal_strength": 0.5,
                    "event": {"type": "jump"},
                }
            ]
        }
    )
    assert signals == [
        {
            "candidate_id": "c1",
            "kind": "visual_change",
            "event_type": "jump",
            "source_range_ns": [1, 2],
            "signal_strength": 0.5,
            "status": "INFERRED",
            "description": "",
        }
    ]


def test_document_from_job_reads_pool_and_graph(tmp_path):
    document = document_from_job(_job(tmp_path))
    assert document.asset_id == "asset_fixture"
    assert document.events
    assert document.edit_goal == "sports_reel"
    assert document.target_duration_ns == 30_000_000_000


def test_document_from_job_prefers_highlight_plan_artifact(tmp_path):
    job = _job(tmp_path)
    document = document_from_job(job)
    artifact_document = document.model_copy(
        update={"limitations": document.limitations + ["loaded-from-artifact"]}
    )
    plan_path = tmp_path / "highlight_plan.json"
    plan_path.write_text(artifact_document.model_dump_json(by_alias=True), encoding="utf-8")
    job.artifacts.append(
        SimpleNamespace(kind="highlight_plan", status="AVAILABLE", uri=str(plan_path))
    )
    loaded = document_from_job(job)
    assert "loaded-from-artifact" in loaded.limitations


def test_document_from_job_requires_artifacts(tmp_path):
    with pytest.raises(ValueError, match="candidate_pool"):
        document_from_job(_job(tmp_path, with_artifacts=False))
