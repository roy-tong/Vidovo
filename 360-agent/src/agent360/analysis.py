from __future__ import annotations

import json
from pathlib import Path

from agent360.segmentation import plan_segments, run_segmented_job
from uep.discovery import (
    _write_contact_sheet,
    build_candidate_pool,
    scan_spherical_observations,
)
from uep.media import EquirectangularSphericalStream
from uep.tracking import (
    WHITE_TARGET,
    detect_spherical_subject_range,
    track_spherical_detections,
)

SAMPLE_INTERVAL_NS = 200_000_000


def _coverage(source_duration_ns: int, artifacts: list[dict], status: str) -> dict:
    return {
        "source_duration_ns": source_duration_ns,
        "planned_temporal_coverage": 1.0,
        "analyzed_ranges_ns": [
            [artifact["start_ns"], artifact["end_ns"]] for artifact in artifacts
        ],
        "completed_segments": len(artifacts),
        "status": status,
    }


def analyze_spherical_asset(
    source,
    asset_id,
    source_sha256,
    workspace,
    segment_duration_ns=30_000_000_000,
    cancelled=None,
) -> dict:
    """Analyze a spherical MP4; source_sha256 must be its content hash, not the RAW hash."""
    source = Path(source)
    workspace = Path(workspace)
    cancelled = cancelled or (lambda: False)
    with EquirectangularSphericalStream(source) as stream:
        source_duration_ns = stream.duration_ns
        source_dimensions = (stream.width, stream.height)
    segments = plan_segments(source_duration_ns, segment_duration_ns)
    checkpoint_path = workspace / "analysis-checkpoint.json"
    analysis_recipe = (
        "spherical-analysis-v2:"
        f"segment_ns={segment_duration_ns}:sample_ns={SAMPLE_INTERVAL_NS}:"
        f"target={WHITE_TARGET.name}"
    )

    def worker(segment):
        with EquirectangularSphericalStream(source) as stream:
            observation_report = scan_spherical_observations(
                stream,
                asset_id,
                SAMPLE_INTERVAL_NS,
                start_ns=segment.start_ns,
                end_ns=segment.end_ns,
                cancelled=cancelled,
            )
            detections = detect_spherical_subject_range(
                stream,
                WHITE_TARGET,
                SAMPLE_INTERVAL_NS,
                start_ns=segment.start_ns,
                end_ns=segment.end_ns,
                cancelled=cancelled,
            )
        return {
            "segment_index": segment.index,
            "start_ns": segment.start_ns,
            "end_ns": segment.end_ns,
            "observations": observation_report["observations"],
            "detections": detections,
        }

    segmented = run_segmented_job(
        segments,
        checkpoint_path,
        worker,
        source_sha256=source_sha256,
        analysis_recipe_version=analysis_recipe,
        cancelled=cancelled,
    )
    artifacts = segmented["artifacts"]
    coverage = _coverage(source_duration_ns, artifacts, segmented["status"])
    result = {
        "schema": "agent360.spherical-analysis/1",
        "sphere_sha256": source_sha256,
        "source_dimensions": source_dimensions,
        **coverage,
        "coverage": coverage,
        "checkpoint": str(checkpoint_path),
        "pool": None,
        "tracking": None,
    }
    if segmented["status"] != "DELIVERED":
        return result

    observations = [
        observation
        for artifact in artifacts
        for observation in artifact["observations"]
    ]
    detections = [
        detection for artifact in artifacts for detection in artifact["detections"]
    ]
    pool = build_candidate_pool(
        asset_id, source_duration_ns, SAMPLE_INTERVAL_NS, observations
    )
    tracking = track_spherical_detections(
        detections, WHITE_TARGET.name, SAMPLE_INTERVAL_NS
    )
    workspace.mkdir(parents=True, exist_ok=True)
    with EquirectangularSphericalStream(source) as stream:
        for candidate in pool["candidates"]:
            preview = workspace / f"{candidate['candidate_id']}.jpg"
            _write_contact_sheet(stream, candidate, preview)
            candidate["evidence_refs"] = [preview.name]
    (workspace / "candidate_pool.json").write_text(
        json.dumps(pool, indent=2) + "\n", encoding="utf-8"
    )
    (workspace / "subject_tracking.json").write_text(
        json.dumps(tracking, indent=2) + "\n", encoding="utf-8"
    )
    result["pool"] = pool
    result["tracking"] = tracking
    return result
