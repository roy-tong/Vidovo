def test_discovery_metrics_measure_time_saved_not_shot_count():
    from agent360.discovery_metrics import evaluate_discovery_efficiency

    report = evaluate_discovery_efficiency(
        baseline_manual_seconds=1800,
        assisted_seconds=300,
        candidate_count=20,
        selected_count=4,
        returned_to_source_for_more=False,
        trust_score=4,
    )

    assert report["time_saved_seconds"] == 1500
    assert report["time_saved_ratio"] == 1500 / 1800
    assert report["candidate_retention_rate"] == 0.2
    assert report["returned_to_source_for_more"] is False
    assert report["trust_score"] == 4


def test_discovery_metrics_reports_optional_l0_task_metrics():
    from agent360.discovery_metrics import evaluate_discovery_efficiency

    report = evaluate_discovery_efficiency(
        baseline_manual_seconds=1800,
        assisted_seconds=300,
        candidate_count=20,
        selected_count=4,
        returned_to_source_for_more=False,
        trust_score=4,
        total_task_seconds=600.0,
        first_preview_seconds=45.0,
        edit_count=3,
        reuse_count=1,
        share_count=2,
    )

    assert report["schema"] == "agent360.discovery-efficiency/1"
    assert report["total_task_seconds"] == 600.0
    assert report["first_preview_seconds"] == 45.0
    assert report["edit_count"] == 3
    assert report["reuse_count"] == 1
    assert report["share_count"] == 2


def test_discovery_metrics_optional_l0_metrics_are_none_when_missing():
    from agent360.discovery_metrics import evaluate_discovery_efficiency

    report = evaluate_discovery_efficiency(
        baseline_manual_seconds=1800,
        assisted_seconds=300,
        candidate_count=20,
        selected_count=4,
        returned_to_source_for_more=False,
        trust_score=4,
    )

    assert report["total_task_seconds"] is None
    assert report["first_preview_seconds"] is None
    assert report["edit_count"] is None
    assert report["reuse_count"] is None
    assert report["share_count"] is None


def test_discovery_metrics_reject_negative_optional_l0_metrics():
    import pytest

    from agent360.discovery_metrics import evaluate_discovery_efficiency

    with pytest.raises(ValueError):
        evaluate_discovery_efficiency(
            baseline_manual_seconds=1800,
            assisted_seconds=300,
            candidate_count=20,
            selected_count=4,
            returned_to_source_for_more=False,
            trust_score=4,
            total_task_seconds=-1.0,
        )
    with pytest.raises(ValueError):
        evaluate_discovery_efficiency(
            baseline_manual_seconds=1800,
            assisted_seconds=300,
            candidate_count=20,
            selected_count=4,
            returned_to_source_for_more=False,
            trust_score=4,
            edit_count=-1,
        )
