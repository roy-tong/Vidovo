import json

from uep.review import review_candidates


def test_review_selects_without_rendering_all_candidates(tmp_path):
    path = tmp_path / "candidate_pool.json"
    path.write_text(
        json.dumps(
            {
                "candidates": [
                    {"candidate_id": "a", "status": "UNVERIFIED"},
                    {"candidate_id": "b", "status": "UNVERIFIED"},
                ],
                "selected_highlights": [],
                "selection_status": "NOT_STARTED",
            }
        )
    )

    report = review_candidates(path, {"a": "SELECTED", "b": "REJECTED"})

    assert report["selection_status"] == "COMPLETE"
    assert [candidate["candidate_id"] for candidate in report["selected_highlights"]] == ["a"]
    assert report["candidates"][1]["status"] == "REJECTED"
    assert not list(tmp_path.glob("*.mp4"))
