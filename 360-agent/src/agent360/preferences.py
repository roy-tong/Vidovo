"""Durable user preference and confirmation records for business-level operations.

Long-term preferences and per-task overrides are stored separately: a single
task may override a default without mutating the long-term record. External
delivery actions need an explicit, recorded confirmation before they run.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from agent360.runtime import default_runtime_root

SCHEMA = "org.ovolab.vidovo.preferences/1"
CONFIRMATION_SCHEMA = "org.ovolab.vidovo.confirmation/1"

LONG_TERM_KEYS = {
    "edit_goal",
    "scene_profile",
    "preferred_camera_moves",
    "shot_duration_seconds",
    "aspect_ratio",
    "target_duration_seconds",
    "motion_sensitivity",
}
EXTERNAL_ACTIONS = {"publish", "upload", "deliver_external", "overwrite_project"}


class PreferenceError(ValueError):
    """Raised when a preference or confirmation payload is invalid."""


def preferences_path(root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else default_runtime_root()
    return base.expanduser().resolve() / "preferences.json"


def _empty() -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "revision": 0,
        "updated_at": "",
        "long_term": {},
        "task_overrides": {},
        "confirmations": [],
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _validate_value(key: str, value: Any) -> None:
    if key not in LONG_TERM_KEYS:
        raise PreferenceError(f"unknown preference key: {key}")
    if value is None:
        return
    if key in {"edit_goal", "scene_profile", "aspect_ratio"}:
        if not isinstance(value, str) or not value.strip():
            raise PreferenceError(f"{key} must be a non-empty string")
    elif key in {"shot_duration_seconds", "target_duration_seconds"}:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise PreferenceError(f"{key} must be a positive integer")
    elif key == "motion_sensitivity":
        if not isinstance(value, str) or value not in {"low", "balanced", "high"}:
            raise PreferenceError("motion_sensitivity must be low, balanced or high")
    elif key == "preferred_camera_moves":
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise PreferenceError("preferred_camera_moves must be a list of strings")


def load_preferences(root: Optional[Path] = None) -> dict[str, Any]:
    path = preferences_path(root)
    if not path.is_file():
        return _empty()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return _empty()
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        return _empty()
    merged = _empty()
    merged.update(payload)
    merged["long_term"] = dict(payload.get("long_term") or {})
    merged["task_overrides"] = dict(payload.get("task_overrides") or {})
    merged["confirmations"] = list(payload.get("confirmations") or [])
    return merged


def update_long_term(
    changes: dict[str, Any],
    *,
    owner: str,
    root: Optional[Path] = None,
) -> dict[str, Any]:
    """Update long-term preferences without touching task overrides."""
    if not isinstance(changes, dict) or not changes:
        raise PreferenceError("changes must be a non-empty object")
    for key, value in changes.items():
        _validate_value(key, value)
    payload = load_preferences(root)
    payload["long_term"].update(changes)
    payload["revision"] = int(payload.get("revision") or 0) + 1
    payload["updated_at"] = _now()
    payload["last_owner"] = owner.strip() or "unknown"
    _write(preferences_path(root), payload)
    return payload


def set_task_overrides(
    task_id: str,
    overrides: dict[str, Any],
    *,
    owner: str,
    root: Optional[Path] = None,
) -> dict[str, Any]:
    """Store a single task override; long-term preferences are left unchanged."""
    if not task_id.strip():
        raise PreferenceError("task_id must be non-empty")
    if not isinstance(overrides, dict) or not overrides:
        raise PreferenceError("overrides must be a non-empty object")
    for key, value in overrides.items():
        _validate_value(key, value)
    payload = load_preferences(root)
    payload["task_overrides"][task_id.strip()] = {
        "overrides": dict(overrides),
        "owner": owner.strip() or "unknown",
        "updated_at": _now(),
    }
    payload["revision"] = int(payload.get("revision") or 0) + 1
    payload["updated_at"] = _now()
    _write(preferences_path(root), payload)
    return payload


def task_preferences(task_id: str, root: Optional[Path] = None) -> dict[str, Any]:
    payload = load_preferences(root)
    entry = payload["task_overrides"].get(task_id.strip()) or {}
    overrides = entry.get("overrides") or {}
    return dict(overrides)


def effective_preferences(task_id: str, root: Optional[Path] = None) -> dict[str, Any]:
    """Merge long-term defaults with one task's overrides for execution only."""
    merged = dict(load_preferences(root)["long_term"])
    merged.update(task_preferences(task_id, root))
    return merged


def record_confirmation(
    task_id: str,
    action: str,
    *,
    approved: bool,
    owner: str,
    note: str = "",
    root: Optional[Path] = None,
) -> dict[str, Any]:
    if not task_id.strip():
        raise PreferenceError("task_id must be non-empty")
    if not action.strip():
        raise PreferenceError("action must be non-empty")
    payload = load_preferences(root)
    receipt = {
        "schema": CONFIRMATION_SCHEMA,
        "confirmation_id": f"confirm_{len(payload['confirmations']) + 1:04d}",
        "task_id": task_id.strip(),
        "action": action.strip(),
        "approved": bool(approved),
        "owner": owner.strip() or "unknown",
        "note": note,
        "confirmed_at": _now(),
    }
    payload["confirmations"].append(receipt)
    payload["revision"] = int(payload.get("revision") or 0) + 1
    payload["updated_at"] = receipt["confirmed_at"]
    _write(preferences_path(root), payload)
    return receipt


def latest_confirmation(
    task_id: str,
    action: str,
    *,
    root: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    for receipt in reversed(load_preferences(root)["confirmations"]):
        if receipt.get("task_id") == task_id.strip() and receipt.get("action") == action.strip():
            return receipt
    return None


def require_confirmation(
    task_id: str,
    action: str,
    *,
    root: Optional[Path] = None,
) -> dict[str, Any]:
    """Return the blocking decision for an action; external actions need approval."""
    receipt = latest_confirmation(task_id, action, root=root)
    if action.strip() not in EXTERNAL_ACTIONS:
        return {
            "allowed": True,
            "required": False,
            "action": action,
            "task_id": task_id,
            "confirmation": None,
        }
    return {
        "allowed": bool(receipt and receipt.get("approved")),
        "required": True,
        "action": action,
        "task_id": task_id,
        "confirmation": receipt,
    }
