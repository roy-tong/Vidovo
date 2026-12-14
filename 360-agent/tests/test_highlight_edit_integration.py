from __future__ import annotations

from agent360.edit_pipeline import (
    _highlight_metrics,
    _highlight_writeback_receipt,
    _select_from_highlight,
)
from agent360.highlight.engine import synthetic_demo_document


def _selected_document():
    document = synthetic_demo_document()
    highlights = [
        highlight.model_copy(update={"selection": "selected"})
        if index == 0
        else highlight.model_copy(update={"selection": "rejected"})
        for index, highlight in enumerate(document.highlights)
    ]
    return document.model_copy(update={"highlights": highlights})


def test_select_from_highlight_matches_candidate_by_time_iou():
    document = _selected_document()
    selected_highlight = document.highlights[0]
    event = next(item for item in document.events if item.event_id == selected_highlight.event_id)
    pool = {
        "candidates": [
            {
                "candidate_id": "candidate_001",
                "source_range_ns": list(event.source_range_ns),
            }
        ],
        "selected_highlights": [],
    }
    updated = _select_from_highlight(pool, document)
    assert [item["candidate_id"] for item in updated["selected_highlights"]] == ["candidate_001"]
    assert updated["selection_receipt"]["source"] == "highlight_plan"
    assert updated["selection_receipt"]["selected"] == 1


def test_highlight_metrics_are_honest_about_unchecked_gates():
    document = _selected_document()
    metrics = _highlight_metrics(document)
    assert metrics["schema"] == "org.ovolab.vidovo.highlight-metrics/1"
    assert metrics["event_count"] == len(document.events)
    assert metrics["selected_highlight_count"] >= 1
    assert metrics["evaluation"]["status"] == "UNVERIFIED"
    assert metrics["evaluation"]["mos"] is None
    assert metrics["real_gold_set"] == "UNCHECKED"
    assert metrics["editorial_acceptance"] == "UNCHECKED"


def test_select_from_highlight_reports_unmatched_when_iou_is_too_low():
    document = _selected_document()
    pool = {
        "candidates": [
            {
                "candidate_id": "candidate_far",
                "source_range_ns": [50_000_000_000, 51_000_000_000],
            }
        ],
        "selected_highlights": [],
    }
    updated = _select_from_highlight(pool, document)
    assert updated["selected_highlights"] == []
    assert updated["selection_receipt"]["unmatched_highlights"]


def test_highlight_writeback_receipt_lists_applied_and_rejected_decisions():
    document = _selected_document()
    selected_highlight = document.highlights[0]
    event = next(item for item in document.events if item.event_id == selected_highlight.event_id)
    pool = {
        "candidates": [
            {"candidate_id": "candidate_001", "source_range_ns": list(event.source_range_ns)}
        ],
        "selected_highlights": [],
    }
    updated = _select_from_highlight(pool, document)
    receipt = _highlight_writeback_receipt(document, updated)
    assert receipt["schema"] == "org.ovolab.vidovo.highlight-writeback/1"
    assert receipt["selected_highlights"] == [selected_highlight.highlight_id]
    assert receipt["rejected_highlights"]
    assert receipt["applied_candidate_count"] == 1
    assert receipt["render_required"] is True
