"""Dependency-aware incremental cache for long-media pipeline stages.

Each stage stores a content-addressed JSON payload. Invalidating a stage also
removes every downstream stage, so a changed decode or graph cannot silently
reuse an older shot plan.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = "org.ovolab.vidovo.stage-cache/1"
STAGES = (
    "media_parse",
    "decode_lowres",
    "features",
    "vision",
    "spatial_graph",
    "shot_plan",
    "render",
)
DOWNSTREAM = {
    stage: STAGES[index + 1 :] for index, stage in enumerate(STAGES)
}


class StageCacheError(ValueError):
    pass


def _hash(inputs: dict[str, Any], params: dict[str, Any]) -> str:
    payload = json.dumps(
        {"inputs": inputs, "params": params},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class StageCache:
    def __init__(self, root: Path) -> None:
        self.root = Path(root) / "stage-cache"

    def _path(self, stage: str, key: str) -> Path:
        return self.root / f"{stage}.{key[:20]}.json"

    def key(self, stage: str, inputs: dict[str, Any], params: Optional[dict[str, Any]] = None) -> str:
        if stage not in STAGES:
            raise StageCacheError(f"unknown stage: {stage}")
        if not isinstance(inputs, dict) or not inputs:
            raise StageCacheError("inputs must be a non-empty object")
        return _hash(inputs, params or {})

    def get(self, stage: str, key: str) -> Optional[dict[str, Any]]:
        if stage not in STAGES:
            raise StageCacheError(f"unknown stage: {stage}")
        path = self._path(stage, key)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
            return None
        if payload.get("key") != key or payload.get("stage") != stage:
            return None
        return payload.get("payload")

    def put(self, stage: str, key: str, payload: Any) -> Path:
        if stage not in STAGES:
            raise StageCacheError(f"unknown stage: {stage}")
        path = self._path(stage, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "schema": SCHEMA,
            "stage": stage,
            "key": key,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temp, path)
        return path

    def invalidate(self, stage: str) -> list[str]:
        """Delete a stage and every downstream stage; return removed file names."""
        if stage not in STAGES:
            raise StageCacheError(f"unknown stage: {stage}")
        removed = []
        for target in (stage, *DOWNSTREAM[stage]):
            for path in sorted(self.root.glob(f"{target}.*.json")):
                path.unlink(missing_ok=True)
                removed.append(path.name)
        return removed

    def stats(self) -> dict[str, Any]:
        counts = {stage: 0 for stage in STAGES}
        if self.root.is_dir():
            for path in self.root.glob("*.json"):
                stage = path.name.split(".", 1)[0]
                if stage in counts:
                    counts[stage] += 1
        return {
            "schema": "org.ovolab.vidovo.stage-cache-stats/1",
            "root": str(self.root),
            "counts": counts,
            "total": sum(counts.values()),
            "stages": list(STAGES),
            "note": "Cache presence is not evidence of correctness; keys must cover inputs and parameters.",
        }
