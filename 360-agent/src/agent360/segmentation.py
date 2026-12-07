from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field


class MediaSegment(BaseModel):
    index: int
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)

    def model_post_init(self, __context) -> None:
        if self.end_ns <= self.start_ns:
            raise ValueError("segment range must be non-empty")


def plan_segments(duration_ns: int, segment_ns: int) -> list[MediaSegment]:
    if duration_ns <= 0 or segment_ns <= 0:
        raise ValueError("duration and segment duration must be positive")
    return [
        MediaSegment(index=index, start_ns=start, end_ns=min(start + segment_ns, duration_ns))
        for index, start in enumerate(range(0, duration_ns, segment_ns))
    ]


def _read_checkpoint(path: Path, source_sha256: str, analysis_recipe_version: str) -> dict:
    if not path.exists():
        return {"artifacts": {}}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("source_sha256") != source_sha256 or payload.get("analysis_recipe_version") != analysis_recipe_version:
        return {"artifacts": {}}
    return payload


def run_segmented_job(
    segments: list[MediaSegment],
    checkpoint_path: Path,
    worker,
    source_sha256: str,
    analysis_recipe_version: str,
    workers: int = 1,
    cancelled=None,
) -> dict:
    if workers <= 0:
        raise ValueError("workers must be positive")
    cancelled = cancelled or (lambda: False)
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = _read_checkpoint(checkpoint_path, source_sha256, analysis_recipe_version)
    completed = dict(checkpoint["artifacts"])
    pending = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for segment in segments:
            if cancelled():
                return _segment_result("CANCELLED", completed)
            if str(segment.index) in completed:
                continue
            pending.append((segment, pool.submit(worker, segment)))
            if len(pending) < workers:
                continue
            completed = _finish_pending(pending.pop(0), checkpoint_path, source_sha256, analysis_recipe_version, completed)
            if cancelled():
                return _segment_result("CANCELLED", completed)
        while pending:
            completed = _finish_pending(pending.pop(0), checkpoint_path, source_sha256, analysis_recipe_version, completed)
            if cancelled():
                return _segment_result("CANCELLED", completed)
    expected = {str(segment.index) for segment in segments}
    status = "DELIVERED" if expected <= set(completed) else "PARTIAL"
    return _segment_result(status, completed)


def _finish_pending(pending, checkpoint_path, source_sha256, analysis_recipe_version, completed):
    segment, future = pending
    completed[str(segment.index)] = future.result()
    payload = {
        "schema": "agent360.segment-checkpoint/1",
        "source_sha256": source_sha256,
        "analysis_recipe_version": analysis_recipe_version,
        "artifacts": completed,
    }
    checkpoint_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return completed


def _segment_result(status: str, completed: dict) -> dict:
    return {
        "status": status,
        "artifacts": [completed[key] for key in sorted(completed, key=int)],
        "completed_segments": len(completed),
    }
