from __future__ import annotations

import json
from pathlib import Path

from agent360.jobs import JobManifest


def stage_trace_for_job(job: JobManifest) -> dict:
    """Read the job's stage trace without inventing missing stages."""
    artifact = next(
        (
            item for item in job.artifacts
            if item.kind == "stage_trace" and item.status == "AVAILABLE" and item.uri
        ),
        None,
    )
    if artifact is None:
        return {
            "schema": "org.ovolab.vidovo.stage-trace-view/1",
            "job_id": job.job_id,
            "status": "UNAVAILABLE",
            "reason": "job has no stage_trace artifact",
            "entries": [],
        }
    path = Path(artifact.uri)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "schema": "org.ovolab.vidovo.stage-trace-view/1",
            "job_id": job.job_id,
            "status": "UNREADABLE",
            "reason": f"{type(exc).__name__}: {exc}"[:300],
            "entries": [],
        }
    return {
        "schema": "org.ovolab.vidovo.stage-trace-view/1",
        "job_id": job.job_id,
        "status": "AVAILABLE",
        "source": str(path),
        "entries": payload.get("entries", []),
        "total_elapsed_seconds": payload.get("total_elapsed_seconds"),
    }
