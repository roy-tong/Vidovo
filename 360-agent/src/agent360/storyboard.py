"""Read an ``ovo.storyboard-handoff/1`` object produced by Folovo.

The reader is intentionally narrow: it validates the contract, preserves the
source approval and returns the shots. It does not infer camera motion, copy
footage or claim editorial acceptance.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

SCHEMA = "ovo.storyboard-handoff/1"
REQUIRED = ("schema", "handoff_id", "source", "storyboard", "shots", "approval", "boundary")


def load_storyboard(path: str | Path) -> Dict[str, Any]:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_storyboard(document)


def validate_storyboard(document: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(document, dict):
        raise ValueError("storyboard handoff must be an object")
    if document.get("schema") != SCHEMA:
        raise ValueError("storyboard handoff schema must be %s" % SCHEMA)
    missing = [key for key in REQUIRED if key not in document]
    if missing:
        raise ValueError("storyboard handoff missing %s" % ", ".join(missing))
    shots: List[Dict[str, Any]] = document.get("shots") or []
    if not shots:
        raise ValueError("storyboard handoff requires at least one shot")
    for index, shot in enumerate(shots, 1):
        if not isinstance(shot, dict) or not shot.get("shot_id") or not shot.get("sources"):
            raise ValueError("shot %d needs shot_id and sources" % index)
    approval = document.get("approval") or {}
    if not approval.get("actor") or not approval.get("content_sha256"):
        raise ValueError("storyboard handoff requires a named approval and content hash")
    return document


def shot_payloads(document: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the fields Vidovo's planner can consume, without inventing any."""
    payloads = []
    for shot in document.get("shots") or []:
        payloads.append({
            "shot_id": shot["shot_id"],
            "index": shot.get("index"),
            "description": shot.get("description", ""),
            "camera": dict(shot.get("camera") or {}),
            "text_blocks": list(shot.get("text_blocks") or []),
            "media": list(shot.get("media") or []),
            "sources": list(shot.get("sources") or []),
        })
    return payloads
