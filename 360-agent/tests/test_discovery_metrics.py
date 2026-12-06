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
