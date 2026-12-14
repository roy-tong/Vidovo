from __future__ import annotations

import json
import math

from agent360 import business_api
from agent360.highlight.corrections import apply_corrections
from agent360.highlight.engine import synthetic_demo_document


def _document():
    return synthetic_demo_document()


def test_event_range_correction_preserves_peak_and_replans_cuts():
    document = _document()
    event = document.events[0]
    peak = next(phase for phase in event.phases if phase.phase == "peak")
    start = max(0, peak.start_ns - 100_000_000)
    end = min(document.source_duration_ns, peak.end_ns + 100_000_000)
    updated, receipt = apply_corrections(
        document,
        [{"kind": "event_range", "event_id": event.event_id, "start_ns": start, "end_ns": end}],
    )
    assert receipt["status"] == "APPLIED"
    changed = next(item for item in updated.events if item.event_id == event.event_id)
    assert changed.source_range_ns == (start, end)
    assert updated.edit_plan.shot_count >= 1


def test_event_range_that_cuts_the_peak_is_rejected():
    document = _document()
    event = document.events[0]
    peak = next(phase for phase in event.phases if phase.phase == "peak")
    updated, receipt = apply_corrections(
        document,
        [{
            "kind": "event_range",
            "event_id": event.event_id,
            "start_ns": peak.start_ns + 1,
            "end_ns": peak.end_ns + 10,
        }],
    )
    assert receipt["status"] == "REJECTED"
    assert updated == document
    assert receipt["rejected"]


def test_viewpoint_correction_marks_shot_for_rework_and_updates_geometry():
    document = _document()
    shot = document.shots[0]
    updated, receipt = apply_corrections(
        document,
        [{
            "kind": "viewpoint",
            "shot_id": shot.shot_id,
            "yaw_deg": 30.0,
            "pitch_deg": 5.0,
            "hfov_deg": 70.0,
        }],
    )
    assert receipt["status"] == "APPLIED"
    changed = next(item for item in updated.shots if item.shot_id == shot.shot_id)
    assert changed.status == "REWORK_REQUIRED"
    assert changed.viewpoint.yaw_deg == 30.0
    assert changed.viewpoint.hfov_deg == 70.0
    assert changed.camera_path is None
    assert changed.quality is None
    magnitude = math.hypot(*changed.viewpoint.direction_xyz)
    assert abs(magnitude - 1.0) < 1e-6


def test_exclude_event_rejects_all_highlights_for_that_event():
    document = _document()
    event_id = document.events[0].event_id
    updated, receipt = apply_corrections(
        document,
        [{"kind": "exclude_event", "event_id": event_id, "reason": "not the story"}],
    )
    assert receipt["status"] == "APPLIED"
    related = [item for item in updated.highlights if item.event_id == event_id]
    assert related
    assert all(item.selection == "rejected" for item in related)


def test_business_corrections_write_the_receipt_and_output(tmp_path):
    path = tmp_path / "demo.json"
    path.write_text(
        json.dumps(_document().model_dump(mode="json", by_alias=True)),
        encoding="utf-8",
    )
    shot = _document().shots[0]
    result = business_api.correct_highlights(
        path,
        [{"kind": "viewpoint", "shot_id": shot.shot_id, "hfov_deg": 65.0}],
        output=tmp_path / "corrected.json",
    )
    assert result["status"] == "OK"
    assert result["receipt"]["render_required"] is True
    assert (tmp_path / "corrected.json").is_file()
