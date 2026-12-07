from uep.evaluation import EventAnnotation, PairwiseComparison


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
        "A": {
            "name": "fixed_center",
            "mos_scores": [2, 3],
            "pairwise_wins": 1,
            "pairwise_comparisons": 4,
            "source_kind": "SYNTHETIC_FIXTURE",
        },
        "D": {
            "name": "shot_planning_spatial_engine",
            "mos_scores": [4, 5],
            "pairwise_wins": 3,
            "pairwise_comparisons": 4,
            "source_kind": "SYNTHETIC_FIXTURE",
        },
    })

    assert report["methods"]["A"]["mos"] == 2.5
    assert report["methods"]["D"]["mos"] == 4.5
    assert report["methods"]["D"]["pairwise_preference"] == 0.75


def test_shot_planning_benchmark_legacy_counts_without_ties_are_unchecked():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "A": {"name": "fixed_center", "mos_scores": [2, 3], "pairwise_wins": 1, "pairwise_comparisons": 4},
    })
    method = report["methods"]["A"]

    assert method["comparisons"] == 4
    assert method["wins"] == 1
    assert method["losses"] is None
    assert method["ties"] is None
    assert method["pairwise_wins"] == 1
    assert method["pairwise_losses"] is None
    assert method["pairwise_ties"] is None
    assert method["pairwise_legacy"] is True
    assert method["pairwise_source"] == "LEGACY_COUNTS"
    assert method["pairwise_status"] == "UNCHECKED"
    assert method["mos_status"] == "UNCHECKED"
    assert method["win_rate_including_ties"] == 0.25
    assert method["win_rate_excluding_ties"] is None


def test_shot_planning_benchmark_legacy_explicit_zero_ties_is_checked():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "A": {
            "name": "fixed_center",
            "mos_scores": [2, 3],
            "pairwise_wins": 1,
            "pairwise_comparisons": 4,
            "pairwise_ties": 0,
        },
    })
    method = report["methods"]["A"]

    assert method["ties"] == 0
    assert method["losses"] == 3
    assert method["pairwise_status"] == "CHECKED"
    assert method["win_rate_excluding_ties"] == 0.25


def test_shot_planning_benchmark_legacy_explicit_ties_becomes_checked():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "A": {
            "name": "fixed_center",
            "mos_scores": [2, 3],
            "pairwise_wins": 1,
            "pairwise_comparisons": 4,
            "pairwise_ties": 1,
        },
    })
    method = report["methods"]["A"]

    assert method["ties"] == 1
    assert method["losses"] == 2
    assert method["pairwise_ties"] == 1
    assert method["pairwise_losses"] == 2
    assert method["pairwise_status"] == "CHECKED"
    assert method["win_rate_including_ties"] == 0.25
    assert method["win_rate_excluding_ties"] == 1 / 3


def test_shot_planning_benchmark_legacy_explicit_losses_becomes_checked():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "A": {
            "name": "fixed_center",
            "mos_scores": [2, 3],
            "pairwise_wins": 1,
            "pairwise_comparisons": 4,
            "pairwise_losses": 2,
        },
    })
    method = report["methods"]["A"]

    assert method["losses"] == 2
    assert method["ties"] == 1
    assert method["pairwise_status"] == "CHECKED"
    assert method["win_rate_excluding_ties"] == 1 / 3


def test_shot_planning_benchmark_legacy_conflicting_ties_and_losses_is_rejected():
    import pytest

    from uep.evaluation import evaluate_shot_planning_methods

    with pytest.raises(ValueError):
        evaluate_shot_planning_methods({
            "A": {
                "name": "fixed_center",
                "pairwise_wins": 1,
                "pairwise_comparisons": 4,
                "pairwise_ties": 1,
                "pairwise_losses": 1,
            },
        })


def test_shot_planning_benchmark_reports_ties_and_two_win_rates():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "D": {
            "name": "method_d",
            "mos_scores": [4, 4],
            "pairwise_records": [
                PairwiseComparison(
                    left_system="method_d",
                    right_system="baseline",
                    preference="SAME",
                    reviewer="fixture-r1",
                    evidence=["fixture"],
                ),
                {"left": "method_d", "right": "baseline", "preference": "BETTER", "reviewer": "fixture-r2"},
                {"left": "baseline", "right": "method_d", "preference": "RIGHT_BETTER", "reviewer": "fixture-r3"},
                {"left": "method_d", "right": "baseline", "preference": "WORSE", "reviewer": "fixture-r4"},
            ],
        },
    })
    method = report["methods"]["D"]

    assert method["comparisons"] == 4
    assert method["wins"] == 2
    assert method["losses"] == 1
    assert method["ties"] == 1
    assert method["pairwise_comparisons"] == 4
    assert method["pairwise_wins"] == 2
    assert method["pairwise_losses"] == 1
    assert method["pairwise_ties"] == 1
    assert method["win_rate_including_ties"] == 0.5
    assert method["win_rate_excluding_ties"] == 2 / 3
    assert method["pairwise_source"] == "COMPARISON_RECORDS"
    assert method["pairwise_legacy"] is False


def test_shot_planning_benchmark_empty_sources_are_unchecked():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "A": {"name": "empty", "mos_scores": [], "pairwise_records": []},
    })
    method = report["methods"]["A"]

    assert method["mos"] is None
    assert method["mos_status"] == "UNCHECKED"
    assert method["pairwise_status"] == "UNCHECKED"
    assert method["pairwise_preference"] is None
    assert method["win_rate_including_ties"] is None
    assert method["win_rate_excluding_ties"] is None


def test_shot_planning_benchmark_all_right_records_use_method_system():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "D": {
            "name": "method_d",
            "mos_scores": [],
            "pairwise_records": [
                {"left": "baseline", "right": "method_d", "preference": "RIGHT_BETTER", "reviewer": "r1"},
                {"left": "baseline", "right": "method_d", "preference": "SAME", "reviewer": "r2"},
                {"left": "baseline", "right": "method_d", "preference": "LEFT_BETTER", "reviewer": "r3"},
            ],
        },
    })
    method = report["methods"]["D"]

    assert method["pairwise"]["system"] == "method_d"
    assert method["system"] == "method_d"
    assert method["wins"] == 1
    assert method["losses"] == 1
    assert method["ties"] == 1
    assert method["pairwise_status"] == "CHECKED"


def test_shot_planning_benchmark_rejects_explicit_system_name_mismatch():
    import pytest

    from uep.evaluation import evaluate_shot_planning_methods

    with pytest.raises(ValueError, match="system"):
        evaluate_shot_planning_methods({
            "D": {
                "name": "method_d",
                "mos_scores": [],
                "system": "baseline",
                "pairwise_records": [
                    {"left": "baseline", "right": "method_d", "preference": "RIGHT_BETTER", "reviewer": "r1"},
                ],
            },
        })


def test_shot_planning_benchmark_missing_pairwise_keys_is_unchecked():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({"A": {"name": "A"}})
    method = report["methods"]["A"]

    assert method["mos"] is None
    assert method["mos_status"] == "UNCHECKED"
    assert method["pairwise_status"] == "UNCHECKED"
    assert method["comparisons"] is None
    assert method["wins"] is None
    assert method["losses"] is None
    assert method["ties"] is None
    assert method["pairwise_preference"] is None
    assert method["pairwise_source"] == "MISSING"
    assert method["pairwise_legacy"] is False


def test_shot_planning_benchmark_partial_legacy_pairwise_keys_are_unchecked():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "A": {"name": "A", "mos_scores": [3], "pairwise_wins": 1},
    })
    method = report["methods"]["A"]

    assert method["pairwise_status"] == "UNCHECKED"
    assert method["pairwise_source"] == "LEGACY_COUNTS"
    assert method["pairwise_legacy"] is True


def test_shot_planning_benchmark_mos_requires_source_reviewer_and_provenance():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "A": {"name": "A", "mos_scores": [4, 5]},
        "D": {
            "name": "D",
            "mos_scores": [4, 5],
            "source_kind": "SYNTHETIC_FIXTURE",
            "mos_reviewer": "fixture-reviewer",
            "mos_provenance": "SYNTHETIC_FIXTURE",
        },
    })
    old = report["methods"]["A"]
    checked = report["methods"]["D"]

    assert old["mos"] == 4.5
    assert old["mos_status"] == "UNCHECKED"
    assert old["mos_reviewer"] is None
    assert old["mos_provenance"] is None
    assert old["source_kind"] is None
    assert checked["mos_status"] == "CHECKED"
    assert checked["source_kind"] == "SYNTHETIC_FIXTURE"
    assert checked["mos_reviewer"] == "fixture-reviewer"
    assert checked["mos_provenance"] == "SYNTHETIC_FIXTURE"


def test_shot_planning_benchmark_synthetic_mos_cannot_claim_real_world_gold():
    import pytest

    from uep.evaluation import evaluate_shot_planning_methods

    with pytest.raises(ValueError, match="REAL_WORLD_GOLD"):
        evaluate_shot_planning_methods({
            "A": {
                "name": "A",
                "mos_scores": [4],
                "source_kind": "SYNTHETIC_FIXTURE",
                "mos_reviewer": "r",
                "mos_provenance": "REAL_WORLD_GOLD",
            },
        })


def test_shot_planning_benchmark_pairwise_summary_carries_source_provenance():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "D": {
            "name": "method_d",
            "mos_scores": [4],
            "source_kind": "SYNTHETIC_FIXTURE",
            "pairwise_provenance": "fixture-pairwise-study",
            "pairwise_records": [
                {"left": "method_d", "right": "baseline", "preference": "BETTER", "reviewer": "r1"},
            ],
        },
    })
    method = report["methods"]["D"]

    assert method["source_kind"] == "SYNTHETIC_FIXTURE"
    assert method["pairwise"]["source_kind"] == "SYNTHETIC_FIXTURE"
    assert method["pairwise"]["provenance"] == "fixture-pairwise-study"


def test_shot_planning_benchmark_empty_mos_evidence_is_unchecked():
    from uep.evaluation import evaluate_shot_planning_methods

    report = evaluate_shot_planning_methods({
        "A": {
            "name": "A",
            "mos_scores": [4, 5],
            "source_kind": "SYNTHETIC_FIXTURE",
            "mos_reviewer": "",
            "mos_provenance": "",
        },
    })
    method = report["methods"]["A"]

    assert method["mos_status"] == "UNCHECKED"
    assert method["mos_reviewer"] is None
    assert method["mos_provenance"] is None
