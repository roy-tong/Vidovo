from __future__ import annotations

import json
from pathlib import Path

from agent360.estimate import estimate_source
from agent360.jobs import ArtifactRef, JobManifest


def test_estimate_is_unknown_without_a_local_baseline(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "clip.bin").write_bytes(b"x" * 10)
    report = estimate_source(source, runtime_root=tmp_path / "runtime")
    assert report["status"] == "UNKNOWN"
    assert report["input_bytes"] == 10
    assert "PERF-001" in report["action"]


def test_estimate_uses_same_source_stage_trace_history(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "clip.bin").write_bytes(b"x" * 10)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    job_dir = runtime / "job_abc"
    job_dir.mkdir()
    trace = job_dir / "stage_trace.json"
    trace.write_text(json.dumps({"total_elapsed_seconds": 12.5}), encoding="utf-8")
    job = JobManifest(
        job_id="job_abc",
        source_directory=str(source),
        task="demo",
        status="DELIVERED",
        artifacts=[ArtifactRef(artifact_id="trace", kind="stage_trace", uri=str(trace), status="AVAILABLE")],
    )
    (job_dir / "job.json").write_text(job.model_dump_json(by_alias=True), encoding="utf-8")
    report = estimate_source(source, runtime_root=runtime)
    assert report["status"] == "HEURISTIC_FROM_LOCAL_HISTORY"
    assert report["sample_count"] == 1
    assert report["seconds_median"] == 12.5
