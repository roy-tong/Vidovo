from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Optional

from agent360.jobs import JobManifest
from agent360.runtime import default_runtime_root


def _input_bytes(source: Path) -> int:
    if source.is_file():
        return source.stat().st_size
    total = 0
    for path in source.rglob("*"):
        if path.is_file():
            try:
                total += path.stat().st_size
            except OSError:
                continue
    return total


def _stage_trace_total(job: JobManifest) -> Optional[float]:
    artifact = next(
        (
            item for item in job.artifacts
            if item.kind == "stage_trace" and item.status == "AVAILABLE" and item.uri
        ),
        None,
    )
    if artifact is None:
        return None
    try:
        payload = json.loads(Path(artifact.uri).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    value = payload.get("total_elapsed_seconds")
    try:
        total = float(value)
    except (TypeError, ValueError):
        return None
    return total if total > 0 else None


def estimate_source(
    source: Path,
    *,
    runtime_root: Optional[Path] = None,
) -> dict:
    """Estimate a job only from local stage traces for the same source.

    With no local baseline the status is UNKNOWN. The function never invents an
    ETA from input size alone.
    """
    source = Path(source).resolve()
    runtime_root = (runtime_root or default_runtime_root()).resolve()
    input_bytes = _input_bytes(source)
    samples: list[float] = []
    job_refs: list[str] = []
    if runtime_root.is_dir():
        for job_path in sorted(runtime_root.glob("job_*/job.json")):
            try:
                job = JobManifest.model_validate_json(job_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            try:
                job_source = Path(job.source_directory).resolve()
            except OSError:
                continue
            if job_source != source:
                continue
            total = _stage_trace_total(job)
            if total is not None and job.status in ("DELIVERED", "PARTIAL"):
                samples.append(total)
                job_refs.append(job.job_id)
    if not samples:
        return {
            "schema": "org.ovolab.vidovo.resource-estimate/1",
            "source": str(source),
            "status": "UNKNOWN",
            "input_bytes": input_bytes,
            "basis": "no local stage-trace baseline for this source",
            "action": "run a 10-minute PERF-001 baseline before promising an ETA",
        }
    low = min(samples)
    high = max(samples)
    return {
        "schema": "org.ovolab.vidovo.resource-estimate/1",
        "source": str(source),
        "status": "HEURISTIC_FROM_LOCAL_HISTORY",
        "input_bytes": input_bytes,
        "sample_count": len(samples),
        "seconds_low": round(low, 3),
        "seconds_high": round(high, 3),
        "seconds_median": round(statistics.median(samples), 3),
        "job_refs": job_refs[-10:],
        "basis": "same-source local stage traces only; not a hardware or content-general model",
    }
