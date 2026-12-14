"""Read an existing edit job's pool and spatial graph into the highlight engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from agent360.highlight.contracts import HighlightDocument
from agent360.highlight.engine import build_highlight_document
from agent360.highlight.taxonomy import HIGHLIGHT_CATEGORIES, category_for_event_type
from agent360.spatial.graph import SpatialGraph


def _artifact_uri(job, kind: str) -> Optional[Path]:
    for artifact in getattr(job, "artifacts", []):
        if artifact.kind == kind and artifact.status == "AVAILABLE":
            return Path(artifact.uri)
    return None


def signals_from_pool(pool: dict) -> list[dict]:
    signals: list[dict] = []
    for index, candidate in enumerate(pool.get("candidates", [])):
        source_range = candidate.get("source_range_ns")
        if not source_range or len(source_range) != 2:
            continue
        event = candidate.get("event") or {}
        status = candidate.get("status")
        if status not in ("OBSERVED", "INFERRED", "UNKNOWN", "CONFLICTED", "HUMAN_VERIFIED"):
            status = "INFERRED"
        signals.append(
            {
                "candidate_id": candidate.get("candidate_id") or f"pool_{index:04d}",
                "kind": "visual_change",
                "event_type": event.get("type") if isinstance(event, dict) else None,
                "source_range_ns": [int(source_range[0]), int(source_range[1])],
                "signal_strength": float(candidate.get("signal_strength") or 0.0),
                "status": status,
                "description": candidate.get("reason") or "",
            }
        )
    return signals


def document_from_job(job) -> HighlightDocument:
    """Build a highlight document from a completed Vidovo edit job's artifacts.

    A job produced by the integrated edit pipeline carries a ``highlight_plan``
    artifact; prefer it so review decisions and the exact planning document are
    preserved. Older jobs without that artifact fall back to candidate_pool +
    spatial_graph.
    """
    plan_path = _artifact_uri(job, "highlight_plan")
    if plan_path is not None:
        try:
            return HighlightDocument.model_validate_json(plan_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    pool_path = _artifact_uri(job, "candidate_pool")
    graph_path = _artifact_uri(job, "spatial_graph")
    if pool_path is None or graph_path is None:
        raise ValueError(
            "job has no candidate_pool/spatial_graph artifacts; run vidovo edit with --uep first"
        )
    try:
        pool = json.loads(pool_path.read_text(encoding="utf-8"))
        graph = SpatialGraph.model_validate_json(graph_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read job artifacts: {error}") from error
    preferences = getattr(job, "preferences", {}) or {}
    scene = preferences.get("scene")
    edit_goal = preferences.get("edit_goal", "balanced")
    requested_events = preferences.get("requested_events") or []
    goal_categories = [
        category_for_event_type(event_type)
        for event_type in requested_events
        if category_for_event_type(event_type) in HIGHLIGHT_CATEGORIES
    ]
    target_duration_ns = None
    output = getattr(job, "output", None)
    if output is not None and getattr(output, "target_duration_seconds", None):
        target_duration_ns = int(output.target_duration_seconds) * 1_000_000_000
    dimensions = pool.get("source_dimensions")
    aspect_ratio = getattr(output, "aspect_ratio", "16:9") or "16:9"
    if aspect_ratio not in ("16:9", "9:16"):
        aspect_ratio = "16:9"
    return build_highlight_document(
        graph,
        signals_from_pool(pool),
        source_duration_ns=pool.get("source_duration_ns"),
        source_dimensions=tuple(dimensions) if dimensions else None,
        aspect_ratio=aspect_ratio,
        scene_profile=scene,
        goal_categories=tuple(goal_categories),
        edit_goal=edit_goal,
        target_duration_ns=target_duration_ns,
    )
