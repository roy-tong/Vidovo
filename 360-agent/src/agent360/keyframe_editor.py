"""Keyframe validation, safe-area guides and autosaved shot-plan edits.

The editor is the backend for the review UI: it validates keyframe geometry,
reports grid/safe-area guides and records each edit through an append-only
journal. It never renders and never claims editorial acceptance.
"""

from __future__ import annotations

import math
from copy import deepcopy
from pathlib import Path
from typing import Any, Optional

from agent360.edit_journal import ShotPlanJournal

EDITABLE_FIELDS = {"yaw_deg", "pitch_deg", "roll_deg", "hfov_deg"}


class KeyframeError(ValueError):
    """Raised when a keyframe edit would produce an invalid plan."""


def safe_area_guides(aspect_ratio: str = "16:9") -> dict[str, Any]:
    ratio = "9:16" if str(aspect_ratio) == "9:16" else "16:9"
    return {
        "schema": "org.ovolab.vidovo.safe-area-guides/1",
        "aspect_ratio": ratio,
        "grid": {"columns": 3, "rows": 3},
        "action_safe_pct": 90,
        "title_safe_pct": 80,
        "horizon_tolerance_deg": 1.0,
        "note": "Guides are compositional aids; they are not an automatic quality verdict.",
    }


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_plan(plan: dict[str, Any], *, aspect_ratio: str = "16:9") -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    keyframes = plan.get("keyframes") if isinstance(plan, dict) else None
    if not isinstance(keyframes, list):
        raise KeyframeError("plan must contain a keyframes list")
    if len(keyframes) < 2:
        issues.append({"code": "too_few_keyframes", "detail": "at least two keyframes are required"})
    previous_time: Optional[int] = None
    for index, keyframe in enumerate(keyframes):
        if not isinstance(keyframe, dict):
            issues.append({"code": "invalid_keyframe", "index": index, "detail": "keyframe must be an object"})
            continue
        time_ns = keyframe.get("media_time_ns")
        if not isinstance(time_ns, int) or isinstance(time_ns, bool) or time_ns < 0:
            issues.append({"code": "invalid_time", "index": index, "detail": "media_time_ns must be a non-negative integer"})
        elif previous_time is not None and time_ns <= previous_time:
            issues.append({"code": "non_monotonic_time", "index": index, "detail": "keyframe times must strictly increase"})
        else:
            previous_time = time_ns
        for field in ("yaw_deg", "pitch_deg", "roll_deg"):
            value = keyframe.get(field, 0.0)
            if not _finite(value):
                issues.append({"code": f"invalid_{field}", "index": index, "detail": f"{field} must be finite"})
        pitch = keyframe.get("pitch_deg", 0.0)
        if _finite(pitch) and not -90.0 <= float(pitch) <= 90.0:
            issues.append({"code": "pitch_out_of_range", "index": index, "detail": "pitch must be within [-90, 90]"})
        roll = keyframe.get("roll_deg", 0.0)
        if _finite(roll) and abs(float(roll)) > 180.0:
            issues.append({"code": "roll_out_of_range", "index": index, "detail": "roll must be within [-180, 180]"})
        hfov = keyframe.get("hfov_deg")
        if not _finite(hfov) or not 0.0 < float(hfov) < 180.0:
            issues.append({"code": "invalid_hfov", "index": index, "detail": "hfov_deg must be within (0, 180)"})
        quaternion = keyframe.get("quaternion_wxyz")
        if quaternion is not None:
            if (
                not isinstance(quaternion, (list, tuple))
                or len(quaternion) != 4
                or not all(_finite(component) for component in quaternion)
            ):
                issues.append({"code": "invalid_quaternion", "index": index, "detail": "quaternion must have four finite components"})
    start_ns = plan.get("start_ns") if isinstance(plan, dict) else None
    end_ns = plan.get("end_ns") if isinstance(plan, dict) else None
    if isinstance(start_ns, int) and keyframes and isinstance(keyframes[0], dict):
        first = keyframes[0].get("media_time_ns")
        if isinstance(first, int) and first < start_ns:
            issues.append({"code": "before_shot_start", "index": 0, "detail": "first keyframe precedes the shot start"})
    if isinstance(end_ns, int) and keyframes and isinstance(keyframes[-1], dict):
        last = keyframes[-1].get("media_time_ns")
        if isinstance(last, int) and last > end_ns:
            issues.append({"code": "after_shot_end", "index": len(keyframes) - 1, "detail": "last keyframe exceeds the shot end"})
    return {
        "schema": "org.ovolab.vidovo.keyframe-validation/1",
        "status": "PASS" if not issues else "FAIL",
        "issues": issues,
        "guides": safe_area_guides(aspect_ratio),
    }


def _validate_edits(updates: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(updates, dict) or not updates:
        raise KeyframeError("updates must be a non-empty object")
    unknown = sorted(set(updates) - EDITABLE_FIELDS)
    if unknown:
        raise KeyframeError("unsupported keyframe fields: " + ", ".join(unknown))
    return updates


class KeyframeEditor:
    """Autosaved keyframe editor with undo, redo and crash recovery."""

    def __init__(self, journal_path: Path) -> None:
        self.journal = ShotPlanJournal(Path(journal_path))
        self.redo_stack: list[dict[str, Any]] = []

    def recover(self) -> Optional[dict[str, Any]]:
        self.redo_stack.clear()
        return self.journal.latest()

    def record(self, plan: dict[str, Any], *, actor: str = "system", reason: str = "initial") -> dict[str, Any]:
        report = validate_plan(plan)
        if report["status"] != "PASS":
            raise KeyframeError("invalid keyframes: " + ", ".join(item["code"] for item in report["issues"]))
        self.redo_stack.clear()
        return self.journal.record(deepcopy(plan), actor=actor, reason=reason, operation="record")

    def apply(
        self,
        plan: dict[str, Any],
        index: int,
        updates: dict[str, Any],
        *,
        actor: str = "user",
        reason: str = "",
    ) -> dict[str, Any]:
        _validate_edits(updates)
        keyframes = plan.get("keyframes") if isinstance(plan, dict) else None
        if not isinstance(keyframes, list) or not 0 <= index < len(keyframes):
            raise KeyframeError("keyframe index is out of range")
        candidate = deepcopy(plan)
        candidate["keyframes"][index].update(updates)
        report = validate_plan(candidate)
        if report["status"] != "PASS":
            raise KeyframeError("invalid keyframes: " + ", ".join(item["code"] for item in report["issues"]))
        self.redo_stack.clear()
        self.journal.record(candidate, actor=actor, reason=reason or "keyframe edit", operation="keyframe_edit")
        return candidate

    def undo(self, *, actor: str = "user", reason: str = "undo") -> Optional[dict[str, Any]]:
        current = self.journal.latest()
        target = self.journal.previous()
        if target is None or current is None:
            return None
        self.journal.record(target, actor=actor, reason=reason, operation="undo")
        self.redo_stack.append(current)
        return target

    def redo(self, *, actor: str = "user", reason: str = "redo") -> Optional[dict[str, Any]]:
        if not self.redo_stack:
            return None
        target = self.redo_stack.pop()
        self.journal.record(target, actor=actor, reason=reason, operation="redo")
        return target
