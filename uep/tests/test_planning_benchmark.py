from uep.evaluation import EventAnnotation


def _events():
    return [
        EventAnnotation(
            event_id="event_001",
            event_type="jump",
            start_ns=0,
            end_ns=100,
            visibility="cross_seam",
            highlight_level="highlight",
            annotation_confidence=0.9,
            reviewer="a",
        ),
        EventAnnotation(
            event_id="event_002",
            event_type="turn",
            start_ns=200,
            end_ns=300,
            visibility="front",
            highlight_level="highlight",
            annotation_confidence=0.9,
            reviewer="b",
        ),
    ]


def test_perception_benchmark_excludes_shot_planning_and_reports_cost():
    from uep.evaluation import evaluate_perception_methods

    results = {
        method: {
            "model_version": "model_x_v1",
            "candidates": [(0, 100), (200, 300)] if method == "E" else [(0, 100)],
            "selected": _events(),
            "spatial_errors_rad": [0.1, 0.2],
            "cost": {"vlm_calls": 2, "tokens": 100},
            "groups": {"cross_seam": {"event_recall": 1.0}},
        }
        for method in "ABCDE"
    }
    report = evaluate_perception_methods(_events(), results)

    assert report["methods"]["A"]["event_recall"] == 0.5
    assert report["methods"]["E"]["event_recall"] == 1.0
    assert report["methods"]["E"]["spatial_accuracy_mae_rad"] == 0.15000000000000002
    assert report["methods"]["E"]["cost"]["tokens"] == 100
    assert "Shot Planning" not in report["method_descriptions"]["E"]


def test_perception_benchmark_rejects_mixed_vlm_versions():
    from uep.evaluation import evaluate_perception_methods
    import pytest

    results = {
        method: {
            "model_version": "model_a" if method == "A" else "model_b",
            "candidates": [],
            "selected": _events(),
            "spatial_errors_rad": [],
            "cost": {},
            "groups": {},
        }
        for method in "ABCDE"
    }
    with pytest.raises(ValueError, match="same VLM model version"):
        evaluate_perception_methods(_events(), results)


def test_shot_planning_benchmark_is_separate_and_reports_mos_and_preferences():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "A": {"name": "fixed_center", "mos_scores": [2, 3], "pairwise_wins": 1, "pairwise_comparisons": 4},
        "D": {"name": "shot_planning_spatial_engine", "mos_scores": [4, 5], "pairwise_wins": 3, "pairwise_comparisons": 4},
    })

    assert report["methods"]["A"]["mos"] == 2.5
    assert report["methods"]["D"]["mos"] == 4.5
    assert report["methods"]["D"]["pairwise_preference"] == 0.75
