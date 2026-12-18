"""VID-180: a local, descriptive record of how this editor's reworks turned out.

Every finished revision appends one row: what was asked for, what the rework
did, and what the critic said before and after. The summary only counts; it
does not tune the director, promote a preference or claim that a pattern will
repeat. Nothing leaves the workspace.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA = "vidovo.editing-experience/1"
FILE_NAME = "editing-experience.jsonl"


def experience_path(workspace: str | Path) -> Path:
    return Path(workspace) / FILE_NAME


def record_editing_experience(workspace: str | Path, revision_result: Dict[str, Any], *,
                              instruction: str = "") -> Dict[str, Any]:
    """Append one revision outcome; rows are immutable and keyed by version id."""
    path = experience_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "schema": SCHEMA,
        "version_id": str(revision_result.get("version_id") or ""),
        "parent_version_id": str(revision_result.get("parent_version_id") or ""),
        "instruction": instruction[:200],
        "revision_kinds": sorted({
            str(step.get("kind") or step.get("operation") or "")
            for step in ((revision_result.get("revision_plan") or {}).get("steps") or [])
            if isinstance(step, dict) and str(step.get("kind") or step.get("operation") or "")
        }),
        "rework_outcome": str((revision_result.get("rework_outcome") or {}).get("outcome")
                              if isinstance(revision_result.get("rework_outcome"), dict) else revision_result.get("rework_outcome") or ""),
        "film_critic_verdict": str(revision_result.get("film_critic_verdict") or ""),
        "film_critic_mos9": revision_result.get("film_critic_mos9"),
        "dirty_shot_ids": list(revision_result.get("dirty_shot_ids") or []),
    }
    existing = read_editing_experience(workspace)
    for r in existing:
        if row["version_id"] and r.get("version_id") == row["version_id"]:
            return r  # immutable: the first record of a version is the record
    fd, tmp = tempfile.mkstemp(prefix=".exp-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        with open(path, "ab") as dst, open(tmp, "rb") as src:
            dst.write(src.read())
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return row


def read_editing_experience(workspace: str | Path) -> List[Dict[str, Any]]:
    path = experience_path(workspace)
    rows: List[Dict[str, Any]] = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def experience_summary(workspace: str | Path) -> Dict[str, Any]:
    """Count rework outcomes and verdict transitions; descriptive only."""
    rows = read_editing_experience(workspace)
    by_outcome: Dict[str, int] = {}
    by_verdict: Dict[str, int] = {}
    by_kind: Dict[str, int] = {}
    for row in rows:
        outcome = str(row.get("rework_outcome") or "unknown")
        by_outcome[outcome] = by_outcome.get(outcome, 0) + 1
        verdict = str(row.get("film_critic_verdict") or "unknown")
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
        for kind in row.get("revision_kinds") or []:
            by_kind[kind] = by_kind.get(kind, 0) + 1
    return {
        "schema": SCHEMA,
        "status": "recorded" if rows else "empty",
        "revision_count": len(rows),
        "by_rework_outcome": by_outcome,
        "by_film_critic_verdict": by_verdict,
        "by_revision_kind": by_kind,
        "boundary": (
            "counts of this workspace's past reworks; they do not predict whether the next rework will be accepted "
            "and are never applied to the director automatically"
        ),
    }


__all__ = ["SCHEMA", "experience_path", "record_editing_experience", "read_editing_experience", "experience_summary"]
