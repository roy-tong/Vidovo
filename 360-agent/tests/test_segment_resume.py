from __future__ import annotations

from agent360.segment_resume import SegmentCheckpoint

SEGMENTS = [
    {"index": 0, "start_ns": 0, "end_ns": 1_000},
    {"index": 1, "start_ns": 900, "end_ns": 2_000},
    {"index": 2, "start_ns": 1_900, "end_ns": 3_000},
]


def test_resume_skips_only_completed_segments_with_hashes(tmp_path):
    checkpoint = SegmentCheckpoint(tmp_path / "segments.jsonl")
    checkpoint.record(0, "COMPLETED", attempt_id="a1", output_sha256="a" * 64)
    checkpoint.record(1, "FAILED", attempt_id="a2", detail="decode error")
    plan = checkpoint.resume_plan(SEGMENTS)
    assert plan["completed"] == [0]
    assert plan["failed"] == [1]
    assert [item["index"] for item in plan["remaining"]] == [1, 2]
    assert plan["completed_count"] == 1


def test_latest_receipt_wins_after_retry(tmp_path):
    checkpoint = SegmentCheckpoint(tmp_path / "segments.jsonl")
    checkpoint.record(1, "FAILED", attempt_id="a1", detail="decode error")
    checkpoint.record(1, "COMPLETED", attempt_id="a2", output_sha256="b" * 64)
    plan = checkpoint.resume_plan(SEGMENTS)
    assert plan["completed"] == [1]
    assert plan["failed"] == []
    assert [item["index"] for item in plan["remaining"]] == [0, 2]


def test_invalid_status_and_index_are_rejected(tmp_path):
    checkpoint = SegmentCheckpoint(tmp_path / "segments.jsonl")
    for args in ((0, "UNKNOWN"), (-1, "COMPLETED")):
        try:
            checkpoint.record(args[0], args[1], attempt_id="a")
        except ValueError:
            pass
        else:
            raise AssertionError("invalid checkpoint was accepted")
