"""Per-segment checkpoints for long-media resume and failure compensation.

The checkpoint is append-only. A resumed run skips segments with a completed,
verified receipt and retries only missing or failed segments.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = "org.ovolab.vidovo.segment-checkpoint/1"


class SegmentCheckpoint:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def rows(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        rows = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and row.get("schema") == SCHEMA:
                rows.append(row)
        return rows

    def latest_by_segment(self) -> dict[int, dict[str, Any]]:
        latest: dict[int, dict[str, Any]] = {}
        for row in self.rows():
            index = row.get("index")
            if isinstance(index, int):
                latest[index] = row
        return latest

    def record(
        self,
        index: int,
        status: str,
        *,
        attempt_id: str,
        output_sha256: Optional[str] = None,
        detail: str = "",
    ) -> dict[str, Any]:
        if status not in {"COMPLETED", "FAILED"}:
            raise ValueError("status must be COMPLETED or FAILED")
        if not isinstance(index, int) or index < 0:
            raise ValueError("index must be a non-negative integer")
        row = {
            "schema": SCHEMA,
            "index": index,
            "status": status,
            "attempt_id": attempt_id,
            "output_sha256": output_sha256,
            "detail": detail,
            "at": datetime.now(timezone.utc).isoformat(),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return row

    def resume_plan(self, segments: list[dict[str, Any]]) -> dict[str, Any]:
        latest = self.latest_by_segment()
        remaining = []
        completed = []
        failed = []
        for segment in segments:
            index = segment.get("index")
            row = latest.get(index) if isinstance(index, int) else None
            if row and row.get("status") == "COMPLETED" and row.get("output_sha256"):
                completed.append(index)
            else:
                remaining.append(segment)
                if row and row.get("status") == "FAILED":
                    failed.append(index)
        return {
            "schema": "org.ovolab.vidovo.segment-resume/1",
            "completed": completed,
            "failed": failed,
            "remaining": remaining,
            "remaining_count": len(remaining),
            "completed_count": len(completed),
            "note": "Only completed segments with an output hash are reused.",
        }
