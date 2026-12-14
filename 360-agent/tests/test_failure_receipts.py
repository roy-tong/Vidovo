from __future__ import annotations

import json

from agent360.failure_receipts import append_failure_receipt


def test_failure_receipt_appends_visible_reason(tmp_path):
    path = tmp_path / "failure_receipts.jsonl"
    first = append_failure_receipt(
        path, stage="HIGHLIGHT_PLAN", code="PLAN_FAILED", message="boom", refs=["job:1"]
    )
    second = append_failure_receipt(
        path, stage="REVIEW", code="DOCUMENT_UNREADABLE", message="bad json"
    )
    assert first["schema"] == "org.ovolab.vidovo.failure-receipt/1"
    assert second["stage"] == "REVIEW"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[0]["refs"] == ["job:1"]
