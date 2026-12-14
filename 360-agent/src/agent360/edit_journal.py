from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


def _plan_hash(plan: dict) -> str:
    payload = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ShotPlanJournal:
    """Append-only, atomic-enough journal for shot-plan revisions.

    This is the backend primitive for keyframe undo/autosave. It stores the full
    plan per revision so an editor can restore a previous plan without replaying
    every edit operation.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def record(
        self,
        plan: dict,
        *,
        actor: str = "system",
        reason: str = "",
        operation: str = "edit",
    ) -> dict:
        revisions = self.revisions()
        record = {
            "schema": "org.ovolab.vidovo.shot-plan-journal/1",
            "revision": len(revisions) + 1,
            "at": datetime.now(timezone.utc).isoformat(),
            "actor": str(actor),
            "reason": str(reason),
            "operation": str(operation),
            "sha256": _plan_hash(plan),
            "plan": plan,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return {key: record[key] for key in ("revision", "at", "actor", "reason", "operation", "sha256")}

    def revisions(self) -> list[dict]:
        if not self.path.is_file():
            return []
        rows = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows

    def latest(self) -> Optional[dict]:
        rows = self.revisions()
        return rows[-1]["plan"] if rows else None

    def previous(self) -> Optional[dict]:
        rows = self.revisions()
        return rows[-2]["plan"] if len(rows) >= 2 else None

    def undo(self, *, actor: str = "system", reason: str = "undo") -> Optional[dict]:
        target = self.previous()
        if target is None:
            return None
        self.record(target, actor=actor, reason=reason, operation="undo")
        return target
