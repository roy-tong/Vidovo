"""Human corrections to a highlight plan: event bounds, viewpoint and selection.

Corrections are planning edits. They do not render, and a corrected shot is
marked ``REWORK_REQUIRED`` until the edit/render pipeline runs again.
"""

from __future__ import annotations

import math
from copy import deepcopy
from typing import Any

from agent360.highlight.contracts import HighlightDocument
from agent360.highlight.editing import plan_edit
from agent360.highlight.viewpoints import direction_from_yaw_pitch
from agent360.spatial.cinematography import (
    MAX_EDITORIAL_HFOV_DEG,
    MIN_EDITORIAL_HFOV_DEG,
)

CORRECTION_SCHEMA = "org.ovolab.vidovo.highlight-correction/1"


class CorrectionError(ValueError):
    """Raised when the correction payload itself is malformed."""


def _event_range(item: dict[str, Any], document: HighlightDocument) -> tuple[int, int]:
    try:
        start_ns = int(item["start_ns"])
        end_ns = int(item["end_ns"])
    except (KeyError, TypeError, ValueError) as error:
        raise CorrectionError("event_range requires integer start_ns and end_ns") from error
    if start_ns < 0 or end_ns <= start_ns:
        raise CorrectionError("event range must be non-empty and start at or after zero")
    if end_ns > document.source_duration_ns:
        raise CorrectionError("event range exceeds source duration")
    return start_ns, end_ns


def _viewpoint_update(item: dict[str, Any], shot) -> tuple[dict[str, Any], list[str]]:
    updates = {}
    for field in ("yaw_deg", "pitch_deg", "hfov_deg"):
        if field in item:
            try:
                updates[field] = float(item[field])
            except (TypeError, ValueError) as error:
                raise CorrectionError(f"{field} must be numeric") from error
    if not updates:
        raise CorrectionError("viewpoint correction requires yaw_deg, pitch_deg or hfov_deg")
    if "pitch_deg" in updates and not -90.0 <= updates["pitch_deg"] <= 90.0:
        raise CorrectionError("pitch_deg must be within [-90, 90]")
    if "hfov_deg" in updates and not (
        MIN_EDITORIAL_HFOV_DEG <= updates["hfov_deg"] <= MAX_EDITORIAL_HFOV_DEG
    ):
        raise CorrectionError(
            f"hfov_deg must be within [{MIN_EDITORIAL_HFOV_DEG}, {MAX_EDITORIAL_HFOV_DEG}]"
        )
    yaw = updates.get("yaw_deg", shot.viewpoint.yaw_deg)
    pitch = updates.get("pitch_deg", shot.viewpoint.pitch_deg)
    hfov = updates.get("hfov_deg", shot.viewpoint.hfov_deg)
    old_hfov = math.radians(shot.viewpoint.hfov_deg)
    old_vfov = math.radians(shot.viewpoint.vfov_deg)
    aspect = math.tan(old_hfov / 2.0) / max(1e-6, math.tan(old_vfov / 2.0))
    vfov = math.degrees(2.0 * math.atan(math.tan(math.radians(hfov) / 2.0) / aspect))
    direction = direction_from_yaw_pitch(yaw, pitch)
    updates.update(
        {
            "yaw_deg": yaw,
            "pitch_deg": pitch,
            "hfov_deg": hfov,
            "vfov_deg": vfov,
            "direction_xyz": direction,
        }
    )
    warnings = ["viewpoint changed; camera path and quality are stale until re-planned"]
    return updates, warnings


def apply_corrections(document: HighlightDocument, corrections: list[dict[str, Any]]) -> tuple[HighlightDocument, dict[str, Any]]:
    if not isinstance(corrections, list) or not corrections:
        raise CorrectionError("corrections must be a non-empty list")
    events = {event.event_id: event for event in document.events}
    shots = {shot.shot_id: shot for shot in document.shots}
    highlights_by_event: dict[str, list[Any]] = {}
    for highlight in document.highlights:
        highlights_by_event.setdefault(highlight.event_id, []).append(highlight)

    updated_events = list(document.events)
    updated_shots = list(document.shots)
    event_by_id = dict(events)
    shot_by_id = dict(shots)
    applied: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    warnings: list[str] = []

    for index, item in enumerate(corrections):
        if not isinstance(item, dict):
            rejected.append({"index": index, "code": "invalid_correction", "detail": "correction must be an object"})
            continue
        kind = str(item.get("kind") or "").strip()
        try:
            if kind == "event_range":
                event_id = str(item.get("event_id") or "")
                event = event_by_id.get(event_id)
                if event is None:
                    raise CorrectionError(f"unknown event: {event_id}")
                start_ns, end_ns = _event_range(item, document)
                peak = next((phase for phase in event.phases if phase.phase == "peak"), None)
                if peak is not None and not (start_ns <= peak.start_ns and peak.end_ns <= end_ns):
                    raise CorrectionError("new range would cut the event peak")
                updated = event.model_copy(update={"source_range_ns": (start_ns, end_ns)})
                event_by_id[event_id] = updated
                applied.append({"kind": kind, "event_id": event_id, "source_range_ns": [start_ns, end_ns]})
            elif kind == "viewpoint":
                shot_id = str(item.get("shot_id") or "")
                shot = shot_by_id.get(shot_id)
                if shot is None:
                    raise CorrectionError(f"unknown shot: {shot_id}")
                updates, notes = _viewpoint_update(item, shot)
                updated = shot.model_copy(
                    update={
                        "viewpoint": shot.viewpoint.model_copy(update=updates),
                        "camera_path": None,
                        "quality": None,
                        "status": "REWORK_REQUIRED",
                        "reason": str(item.get("reason") or "human viewpoint correction"),
                    }
                )
                shot_by_id[shot_id] = updated
                warnings.extend(notes)
                applied.append({"kind": kind, "shot_id": shot_id, "updates": {key: updates[key] for key in ("yaw_deg", "pitch_deg", "hfov_deg")}})
            elif kind in {"exclude_event", "select_event"}:
                event_id = str(item.get("event_id") or "")
                if event_id not in event_by_id:
                    raise CorrectionError(f"unknown event: {event_id}")
                for highlight in highlights_by_event.get(event_id, []):
                    target = "rejected" if kind == "exclude_event" else "selected"
                    highlights_by_event[event_id] = [
                        item_highlight.model_copy(
                            update={"selection": target}
                        )
                        if item_highlight.highlight_id == highlight.highlight_id
                        else item_highlight
                        for item_highlight in highlights_by_event[event_id]
                    ]
                applied.append({"kind": kind, "event_id": event_id, "reason": str(item.get("reason") or "")})
            else:
                raise CorrectionError(f"unknown correction kind: {kind}")
        except CorrectionError as error:
            rejected.append({"index": index, "code": "rejected", "detail": str(error)})

    if not applied:
        receipt = {
            "schema": CORRECTION_SCHEMA,
            "document_id": document.document_id,
            "asset_id": document.asset_id,
            "status": "REJECTED",
            "applied": [],
            "rejected": rejected,
            "warnings": warnings,
            "render_required": False,
        }
        return document, receipt

    updated_events = [event_by_id[event.event_id] for event in document.events]
    updated_shots = [shot_by_id[shot.shot_id] for shot in document.shots]
    updated_highlights = [
        highlight
        for event in updated_events
        for highlight in highlights_by_event.get(event.event_id, [])
    ]
    updated_highlights.extend(
        highlight
        for highlight in document.highlights
        if highlight.event_id not in {event.event_id for event in updated_events}
    )
    edit_goal = document.edit_goal
    edit_plan = plan_edit(
        updated_highlights,
        updated_shots,
        updated_events,
        target_duration_ns=document.target_duration_ns,
        edit_goal=edit_goal,
    )
    selected_ids = {cut.shot_id for cut in edit_plan.cuts}
    updated_shots = [
        shot.model_copy(
            update={
                "status": (
                    "REWORK_REQUIRED"
                    if shot.status == "REWORK_REQUIRED"
                    else "SELECTED"
                    if shot.shot_id in selected_ids
                    else "CANDIDATE"
                    if shot.status == "SELECTED"
                    else shot.status
                )
            }
        )
        for shot in updated_shots
    ]
    updated = document.model_copy(
        update={
            "events": updated_events,
            "highlights": updated_highlights,
            "shots": updated_shots,
            "edit_plan": edit_plan,
            "status": "PARTIAL" if any(shot.status == "REWORK_REQUIRED" for shot in updated_shots) else document.status,
        }
    )
    receipt = {
        "schema": CORRECTION_SCHEMA,
        "document_id": updated.document_id,
        "asset_id": updated.asset_id,
        "status": "APPLIED",
        "applied": applied,
        "rejected": rejected,
        "warnings": warnings,
        "edit_plan": {
            "shot_count": edit_plan.shot_count,
            "total_duration_ns": edit_plan.total_duration_ns,
        },
        "render_required": True,
        "note": "Planning correction only; run edit/render again and review the new output.",
    }
    return updated, receipt
