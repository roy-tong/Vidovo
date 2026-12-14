from __future__ import annotations

import json

from agent360.jobs import ArtifactRef, JobManifest
from agent360.observability import stage_trace_for_job


def test_stage_trace_view_reports_unavailable_without_artifact(tmp_path):
    job = JobManifest(job_id="job_demo", source_directory=str(tmp_path), task="demo")
    report = stage_trace_for_job(job)
    assert report["status"] == "UNAVAILABLE"
    assert report["entries"] == []


def test_stage_trace_view_reads_artifact(tmp_path):
    trace = tmp_path / "stage_trace.json"
    trace.write_text(
        json.dumps({"entries": [{"stage": "ANALYZE"}], "total_elapsed_seconds": 1.5}),
        encoding="utf-8",
    )
    job = JobManifest(
        job_id="job_demo",
        source_directory=str(tmp_path),
        task="demo",
        artifacts=[ArtifactRef(artifact_id="trace", kind="stage_trace", uri=str(trace), status="AVAILABLE")],
    )
    report = stage_trace_for_job(job)
    assert report["status"] == "AVAILABLE"
    assert report["entries"][0]["stage"] == "ANALYZE"
    assert report["total_elapsed_seconds"] == 1.5
