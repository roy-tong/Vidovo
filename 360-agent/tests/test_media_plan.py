from __future__ import annotations

from agent360.media_plan import plan_segments


def test_plan_segments_covers_duration_with_overlap():
    plan = plan_segments(10_000, 4_000, 1_000)
    assert plan["segment_count"] == 3
    assert plan["segments"][0] == {"index": 0, "start_ns": 0, "end_ns": 4_000, "duration_ns": 4_000}
    assert plan["segments"][1]["start_ns"] == 3_000
    assert plan["segments"][-1]["end_ns"] == 10_000


def test_plan_segments_rejects_invalid_overlap():
    try:
        plan_segments(10_000, 4_000, 4_000)
    except ValueError as exc:
        assert "overlap_ns" in str(exc)
    else:
        raise AssertionError("expected ValueError")
