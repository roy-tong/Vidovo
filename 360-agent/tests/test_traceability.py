from __future__ import annotations

from agent360.traceability import validate_traceability


def test_traceability_accepts_complete_matrix():
    matrix = {
        "requirements": [
            {
                "id": "R1",
                "evidence_context": "ctx",
                "chains": ["PR01"],
                "tickets": ["UX-602"],
                "tests": ["test_web_app.py"],
            }
        ]
    }
    report = validate_traceability(matrix, {"UX-602"})
    assert report["status"] == "PASS"
    assert report["mapped_ticket_count"] == 1


def test_traceability_reports_unknown_and_unmapped_tickets():
    matrix = {
        "requirements": [
            {
                "id": "R1",
                "evidence_context": "ctx",
                "chains": ["PR01"],
                "tickets": ["UX-602", "UX-999"],
                "tests": ["test_web_app.py"],
            }
        ]
    }
    report = validate_traceability(matrix, {"UX-602", "HL-107"})
    assert report["status"] == "FAIL"
    assert any("unknown ticket UX-999" in item for item in report["errors"])
    assert any("HL-107" in item for item in report["warnings"])
