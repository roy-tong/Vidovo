"""AG-002: Multi-Turn Task Context & Revision Version Manager.

Persists per-job revision history (v1, v2, v3, ...) with conversation turn prompts,
structured RevisionPlans, active shot plans, output configs, and artifact references,
supporting continuous multi-turn edits, undo, redo, restore, and structured version diffs.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

VERSION_HISTORY_SCHEMA = "vidovo.task-version-history/1"


class TaskVersionStore:
    """Durable per-job version store enabling multi-turn revisions, undo, redo, and restore."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.history_path = self.workspace / "task_versions.json"

    def _empty(self) -> dict[str, Any]:
        return {
            "schema": VERSION_HISTORY_SCHEMA,
            "current_index": -1,
            "versions": [],
        }

    def load(self) -> dict[str, Any]:
        if not self.history_path.is_file():
            return self._empty()
        try:
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return self._empty()
        if not isinstance(data, dict) or data.get("schema") != VERSION_HISTORY_SCHEMA:
            return self._empty()
        return data

    def _save(self, payload: dict[str, Any]) -> None:
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.history_path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.history_path)

    def record_version(
        self,
        *,
        prompt: str,
        state: dict[str, Any],
        revision_plan: Optional[dict[str, Any]] = None,
        note: str = "",
    ) -> dict[str, Any]:
        data = self.load()
        versions: list[dict[str, Any]] = list(data["versions"])
        cur_idx = int(data["current_index"])
        version_num = max((int(v.get("version_number") or 0) for v in versions), default=0) + 1
        parent_version_id = versions[cur_idx]["version_id"] if 0 <= cur_idx < len(versions) else None
        entry = {
            "version_id": f"v{version_num}",
            "version_number": version_num,
            "parent_version_id": parent_version_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "prompt": prompt,
            "revision_plan": revision_plan,
            "state": state,
            "note": note,
        }
        versions.append(entry)
        data["versions"] = versions
        data["current_index"] = len(versions) - 1
        self._save(data)
        return entry

    def current(self) -> Optional[dict[str, Any]]:
        data = self.load()
        idx = int(data["current_index"])
        versions = data["versions"]
        if 0 <= idx < len(versions):
            return versions[idx]
        return None

    def list_versions(self) -> list[dict[str, Any]]:
        data = self.load()
        cur_idx = int(data["current_index"])
        return [
            {
                "version_id": v["version_id"],
                "version_number": v["version_number"],
                "parent_version_id": v.get("parent_version_id"),
                "created_at": v["created_at"],
                "prompt": v["prompt"],
                "note": v.get("note", ""),
                "is_current": (i == cur_idx),
                "shot_count": len((v.get("state") or {}).get("shots") or []),
            }
            for i, v in enumerate(data["versions"])
        ]

    def undo(self) -> dict[str, Any]:
        data = self.load()
        idx = int(data["current_index"])
        versions = data["versions"]
        if not 0 <= idx < len(versions):
            raise ValueError("cannot undo: no current version")
        parent_id = versions[idx].get("parent_version_id")
        target_idx = next(
            (i for i, version in enumerate(versions) if version.get("version_id") == parent_id),
            None,
        )
        if target_idx is None:
            raise ValueError("cannot undo: already at initial version")
        data["current_index"] = target_idx
        self._save(data)
        return versions[target_idx]

    def redo(self) -> dict[str, Any]:
        data = self.load()
        idx = int(data["current_index"])
        versions = data["versions"]
        if not 0 <= idx < len(versions):
            raise ValueError("cannot redo: no current version")
        current_id = versions[idx].get("version_id")
        children = [
            i for i, version in enumerate(versions)
            if version.get("parent_version_id") == current_id
        ]
        if not children:
            raise ValueError("cannot redo: already at latest version")
        if len(children) > 1:
            raise ValueError("cannot redo automatically: multiple child branches exist; restore an explicit version")
        data["current_index"] = children[0]
        self._save(data)
        return versions[children[0]]

    def restore(self, version_id: str) -> dict[str, Any]:
        data = self.load()
        target_idx = next(
            (i for i, v in enumerate(data["versions"]) if v["version_id"] == version_id),
            None,
        )
        if target_idx is None:
            raise ValueError(f"unknown version_id: {version_id!r}")
        data["current_index"] = target_idx
        self._save(data)
        return data["versions"][target_idx]

    def diff_versions(self, version_a: str, version_b: str) -> dict[str, Any]:
        data = self.load()
        by_id = {v["version_id"]: v for v in data["versions"]}
        if version_a not in by_id or version_b not in by_id:
            raise ValueError("both version_a and version_b must exist")
        sa = by_id[version_a].get("state") or {}
        sb = by_id[version_b].get("state") or {}
        ids_a = [s.get("shot_id") for s in (sa.get("shots") or [])]
        ids_b = [s.get("shot_id") for s in (sb.get("shots") or [])]
        return {
            "from_version": version_a,
            "to_version": version_b,
            "added_shot_ids": [sid for sid in ids_b if sid not in ids_a],
            "removed_shot_ids": [sid for sid in ids_a if sid not in ids_b],
            "kept_shot_ids": [sid for sid in ids_b if sid in ids_a],
            "order_changed": ids_a != ids_b,
            "aspect_ratio_before": (sa.get("output_config") or {}).get("aspect_ratio"),
            "aspect_ratio_after": (sb.get("output_config") or {}).get("aspect_ratio"),
            "target_duration_before_s": (sa.get("output_config") or {}).get("target_duration_seconds"),
            "target_duration_after_s": (sb.get("output_config") or {}).get("target_duration_seconds"),
        }
