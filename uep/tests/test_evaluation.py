import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from uep.evaluation import (
    AnnotationSet,
    EventAnnotation,
    PairwiseComparison,
    PairwisePreference,
    ProductGateLayer,
    ProductGateMetric,
    ProductGateReport,
    ReferenceOutcome,
    TemporalAcceptableRange,
    event_recall,
    selected_precision,
    summarize_pairwise,
    temporal_iou,
)


def _event(event_id, start, end, level="highlight"):
    return EventAnnotation(
        event_id=event_id,
        event_type="jump",
        start_ns=start,
        end_ns=end,
        visibility="front",
        highlight_level=level,
        annotation_confidence=0.9,
        reviewer="reviewer-a",
    )


def test_annotation_set_requires_two_reviewers():
    with pytest.raises(ValueError):
        AnnotationSet(asset_id="asset_001", events=[], independent_reviewers=["only-one"])


def test_temporal_coverage_is_not_frame_recall():
    assert temporal_iou((0, 10), (5, 15)) == 5 / 15
    assert temporal_iou((0, 10), (10, 20)) == 0


def test_event_recall_and_selected_precision_are_independent():
    annotations = [_event("a", 0, 10), _event("b", 20, 30), _event("c", 40, 50)]

    assert event_recall(annotations, [(5, 12), (45, 48)]) == 2 / 3
    assert selected_precision(annotations) == 1
    assert selected_precision([_event("a", 0, 10), _event("b", 20, 30, "reject")]) == 0.5


def test_benchmark_manifest_separates_fixture_and_real_gold():
    from uep.evaluation import BenchmarkManifest

    manifest = BenchmarkManifest(
        asset_id="dji_sample_001",
        source_kind="REAL_WORLD_GOLD",
        events=[],
        subjects=[{"subject_id": "person_001", "reviewer": "reviewer-a", "observations": []}],
        views=[],
        shots=[{"shot_id": "shot_001", "intent": "Follow", "mos": 4, "reviewer": "reviewer-b"}],
        independent_reviewers=["reviewer-a", "reviewer-b"],
        adjudication_status="RESOLVED",
    )

    assert manifest.source_kind == "REAL_WORLD_GOLD"
    assert manifest.shots[0].intent == "Follow"


def test_temporal_acceptable_range_rejects_empty_ranges():
    with pytest.raises(ValueError):
        TemporalAcceptableRange(start_ns=10, end_ns=10)
    with pytest.raises(ValueError):
        TemporalAcceptableRange(start_ns=20, end_ns=10)


def test_reference_outcome_keeps_multiple_ranges_and_explicit_errors():
    reference = ReferenceOutcome(
        acceptable_ranges=[
            {"start_ns": 0, "end_ns": 1_000_000_000},
            {"start_ns": 2_000_000_000, "end_ns": 2_500_000_000},
        ],
        excellent_shot_ids=["expert_a", "expert_b"],
        unacceptable_errors=["subject_cut", "horizon_break"],
        adjudication_status="RESOLVED",
    )

    assert [item.end_ns for item in reference.acceptable_ranges] == [1_000_000_000, 2_500_000_000]
    assert reference.excellent_shot_ids == ["expert_a", "expert_b"]
    assert reference.unacceptable_errors == ["subject_cut", "horizon_break"]
    assert reference.adjudication_status == "RESOLVED"
    assert reference.source_kind == "SYNTHETIC_FIXTURE"


def test_reference_outcome_rejects_empty_range_set():
    with pytest.raises(ValueError):
        ReferenceOutcome(acceptable_ranges=[], adjudication_status="UNREVIEWED")


def test_reference_outcome_is_not_a_single_gold_video_model():
    assert "gold_video" not in ReferenceOutcome.model_fields
    with pytest.raises(ValueError):
        ReferenceOutcome(
            acceptable_ranges=[{"start_ns": 0, "end_ns": 1}],
            gold_video="expert_cut.mp4",
        )


def test_pairwise_comparison_records_tie_and_denominator():
    report = summarize_pairwise([
        {"left": "agent", "right": "competitor", "preference": "SAME", "reviewer": "r1"},
        {"left": "agent", "right": "competitor", "preference": "BETTER", "reviewer": "r2"},
    ])

    assert report["comparisons"] == 2
    assert report["ties"] == 1
    assert report["wins"] == 1
    assert report["losses"] == 0
    assert report["win_rate_including_ties"] == 0.5
    assert report["win_rate_excluding_ties"] == 1.0
    assert report["status"] == "CHECKED"


def test_pairwise_comparison_keeps_reviewer_evidence_and_explicit_systems():
    comparison = PairwiseComparison(
        left_system="agent",
        right_system="competitor",
        preference=PairwisePreference.BETTER,
        reviewer="reviewer-a",
        evidence=["clip_a.mp4#L0"],
    )

    assert comparison.left_system == "agent"
    assert comparison.right_system == "competitor"
    assert comparison.preference is PairwisePreference.BETTER
    assert comparison.reviewer == "reviewer-a"
    assert comparison.evidence == ["clip_a.mp4#L0"]


def test_pairwise_right_better_is_a_loss_from_left_perspective():
    report = summarize_pairwise([
        {"left": "agent", "right": "competitor", "preference": "RIGHT_BETTER", "reviewer": "r1"},
    ])

    assert (report["wins"], report["losses"], report["ties"]) == (0, 1, 0)
    assert report["win_rate_including_ties"] == 0.0
    assert report["win_rate_excluding_ties"] == 0.0


def test_pairwise_worse_is_a_loss_from_left_perspective():
    report = summarize_pairwise([
        {"left": "agent", "right": "competitor", "preference": "WORSE", "reviewer": "r1"},
    ])

    assert report["wins"] == 0
    assert report["losses"] == 1


def test_pairwise_flipped_order_is_normalized_for_named_system():
    report = summarize_pairwise(
        [
            {"left": "agent", "right": "competitor", "preference": "BETTER", "reviewer": "r1"},
            {"left": "competitor", "right": "agent", "preference": "WORSE", "reviewer": "r2"},
            {"left": "competitor", "right": "agent", "preference": "RIGHT_BETTER", "reviewer": "r3"},
        ],
        system="agent",
    )

    assert report["system"] == "agent"
    assert report["wins"] == 3
    assert report["losses"] == 0
    assert report["ties"] == 0


def test_pairwise_mixed_order_without_named_system_is_rejected():
    with pytest.raises(ValueError, match="system"):
        summarize_pairwise([
            {"left": "agent", "right": "competitor", "preference": "BETTER", "reviewer": "r1"},
            {"left": "competitor", "right": "agent", "preference": "BETTER", "reviewer": "r2"},
        ])


def test_pairwise_empty_input_is_unchecked_not_zero_pass():
    report = summarize_pairwise([])

    assert report["comparisons"] == 0
    assert (report["wins"], report["losses"], report["ties"]) == (0, 0, 0)
    assert report["win_rate_including_ties"] is None
    assert report["win_rate_excluding_ties"] is None
    assert report["status"] == "UNCHECKED"


def _synthetic_metric(name, value=0.75, status="PASS", sample_size=3):
    return ProductGateMetric(
        name=name,
        value=value,
        status=status,
        sample_size=sample_size,
        provenance="SYNTHETIC_FIXTURE",
        source_kind="SYNTHETIC_FIXTURE",
        reviewer="synthetic-fixture-reviewer",
        evidence=["unit-test-fixture"],
    )


def _real_metric(name, value=0.75, status="PASS", sample_size=3):
    return ProductGateMetric(
        name=name,
        value=value,
        status=status,
        sample_size=sample_size,
        provenance="study-2026-12",
        source_kind="REAL_WORLD_GOLD",
        reviewer="real-world-reviewer",
        evidence=["study-2026-12"],
    )


def _gate_layers(**overrides):
    layers = {name: ProductGateLayer() for name in ("L0", "L1", "L2", "L3")}
    layers.update(overrides)
    return layers


def test_product_gate_empty_layers_are_unchecked_not_zero_or_pass():
    report = ProductGateReport(source_kind="SYNTHETIC_FIXTURE")
    summary = report.summary()

    assert summary["overall_status"] == "UNCHECKED"
    for layer in ("L0", "L1", "L2", "L3"):
        assert summary["layers"][layer]["status"] == "UNCHECKED"
        assert summary["layers"][layer]["metric_count"] == 0
        assert summary["layers"][layer]["checked_metric_count"] == 0


def test_product_gate_unchecked_metric_does_not_require_reviewer_or_sample():
    metric = ProductGateMetric(name="task_completion")

    assert metric.value is None
    assert metric.status == "UNCHECKED"
    assert metric.sample_size is None
    assert metric.reviewer is None
    report = ProductGateReport(layers=_gate_layers(L0=ProductGateLayer(metrics=[metric])))
    assert report.summary()["layers"]["L0"]["status"] == "UNCHECKED"


def test_product_gate_checked_metric_requires_value_sample_provenance_and_reviewer():
    with pytest.raises(ValueError):
        ProductGateMetric(
            name="task_completion",
            value=None,
            status="PASS",
            sample_size=1,
            provenance="SYNTHETIC_FIXTURE",
            reviewer="r",
        )
    with pytest.raises(ValueError):
        ProductGateMetric(
            name="task_completion",
            value=1.0,
            status="PASS",
            sample_size=0,
            provenance="SYNTHETIC_FIXTURE",
            reviewer="r",
        )
    with pytest.raises(ValueError):
        ProductGateMetric(
            name="task_completion",
            value=1.0,
            status="PASS",
            sample_size=1,
            reviewer="r",
        )
    with pytest.raises(ValueError):
        ProductGateMetric(
            name="task_completion",
            value=1.0,
            status="PASS",
            sample_size=1,
            provenance="SYNTHETIC_FIXTURE",
        )


def test_product_gate_synthetic_fixture_cannot_claim_real_world_gold():
    with pytest.raises(ValueError, match="REAL_WORLD_GOLD"):
        ProductGateMetric(
            name="highlight_mos",
            value=4.0,
            status="PASS",
            sample_size=3,
            provenance="REAL_WORLD_GOLD",
            source_kind="SYNTHETIC_FIXTURE",
            reviewer="r",
        )
    with pytest.raises(ValueError, match="REAL_WORLD_GOLD"):
        ProductGateReport(
            source_kind="SYNTHETIC_FIXTURE",
            layers=_gate_layers(
                L1=ProductGateLayer(
                    metrics=[
                        ProductGateMetric(
                            name="highlight_mos",
                            value=4.0,
                            status="PASS",
                            sample_size=3,
                            provenance="REAL_WORLD_GOLD",
                            reviewer="r",
                        )
                    ]
                )
            ),
        )


def test_product_gate_status_aggregation_keeps_empty_layers_unchecked():
    report = ProductGateReport(
        layers=_gate_layers(
            L0=ProductGateLayer(
                metrics=[
                    _synthetic_metric("task_completion"),
                    _synthetic_metric("clip_retention"),
                    _synthetic_metric("edit_count", value=2.0),
                    _synthetic_metric("processing_time_seconds", value=300.0),
                    _synthetic_metric("reuse_count", value=1.0),
                    _synthetic_metric("share_count", value=2.0),
                ]
            )
        )
    )
    summary = report.summary()

    assert summary["layers"]["L0"]["status"] == "PASS"
    assert summary["layers"]["L1"]["status"] == "UNCHECKED"
    assert summary["overall_status"] == "UNCHECKED"


def test_product_gate_fail_and_warning_propagate():
    report = ProductGateReport(
        layers={
            "L0": ProductGateLayer(metrics=[_synthetic_metric("task_completion", status="FAIL", value=0.0)]),
            "L1": ProductGateLayer(metrics=[_synthetic_metric("highlight_mos", status="WARNING", value=3.0)]),
            "L2": ProductGateLayer(metrics=[_synthetic_metric("material_understanding")]),
            "L3": ProductGateLayer(metrics=[_synthetic_metric("intent_accuracy")]),
        }
    )
    summary = report.summary()

    assert summary["layers"]["L0"]["status"] == "FAIL"
    assert summary["layers"]["L1"]["status"] == "WARNING"
    assert summary["overall_status"] == "FAIL"


def _product_gates_schema():
    path = Path(__file__).parents[1] / "specs" / "evaluation" / "product-gates.schema.json"
    schema = json.loads(path.read_text())
    Draft202012Validator.check_schema(schema)
    return schema


def _complete_product_gate_document():
    return ProductGateReport(
        source_kind="SYNTHETIC_FIXTURE",
        layers={
            "L0": ProductGateLayer(
                metrics=[
                    _synthetic_metric("task_completion"),
                    _synthetic_metric("clip_retention"),
                    _synthetic_metric("edit_count", value=2.0),
                    _synthetic_metric("processing_time_seconds", value=300.0),
                    _synthetic_metric("reuse_count", value=1.0),
                    ProductGateMetric(name="share_count"),
                ]
            ),
            "L1": ProductGateLayer(
                metrics=[
                    _synthetic_metric("highlight_mos", value=4.0),
                    _synthetic_metric("logic_mos", value=3.0),
                    ProductGateMetric(name="effect_mos"),
                    ProductGateMetric(name="blind_test_preference"),
                ]
            ),
            "L2": ProductGateLayer(
                metrics=[
                    _synthetic_metric("material_understanding"),
                    _synthetic_metric("highlight_detection"),
                    _synthetic_metric("editing"),
                    ProductGateMetric(name="camera_motion"),
                    ProductGateMetric(name="rendering"),
                    ProductGateMetric(name="engineering"),
                ]
            ),
            "L3": ProductGateLayer(
                metrics=[
                    _synthetic_metric("intent_accuracy"),
                    _synthetic_metric("preference_alignment"),
                    ProductGateMetric(name="multi_turn_improvement"),
                    ProductGateMetric(name="calibration"),
                    ProductGateMetric(name="abstention"),
                ]
            ),
        },
    ).model_dump(by_alias=True, mode="json")


def test_product_gates_schema_accepts_complete_l0_l3_document():
    Draft202012Validator(_product_gates_schema()).validate(_complete_product_gate_document())


def test_product_gates_schema_accepts_minimal_empty_document():
    document = ProductGateReport().model_dump(by_alias=True, mode="json")
    Draft202012Validator(_product_gates_schema()).validate(document)


def test_product_gates_schema_rejects_checked_metric_without_provenance():
    document = _complete_product_gate_document()
    document["layers"]["L0"]["metrics"][0].pop("provenance")
    errors = list(Draft202012Validator(_product_gates_schema()).iter_errors(document))
    assert errors


def test_product_gates_schema_rejects_synthetic_real_world_gold_claim():
    document = {
        "schema": "uep.product-gates/1",
        "source_kind": "SYNTHETIC_FIXTURE",
        "layers": {
            "L0": {"metrics": []},
            "L1": {
                "metrics": [
                    {
                        "name": "highlight_mos",
                        "value": 4.0,
                        "status": "PASS",
                        "sample_size": 3,
                        "provenance": "REAL_WORLD_GOLD",
                        "reviewer": "fixture-reviewer",
                        "evidence": [],
                    }
                ]
            },
            "L2": {"metrics": []},
            "L3": {"metrics": []},
        },
    }
    errors = list(Draft202012Validator(_product_gates_schema()).iter_errors(document))
    assert errors


def test_real_world_reference_outcome_requires_provenance():
    with pytest.raises(ValueError, match="provenance"):
        ReferenceOutcome(
            acceptable_ranges=[{"start_ns": 0, "end_ns": 1_000_000_000}],
            source_kind="REAL_WORLD_GOLD",
        )


def test_real_world_reference_outcome_requires_resolved_adjudication_and_reviewer():
    ranges = [{"start_ns": 0, "end_ns": 1_000_000_000}]
    with pytest.raises(ValueError, match="reviewer"):
        ReferenceOutcome(
            acceptable_ranges=ranges,
            source_kind="REAL_WORLD_GOLD",
            provenance="study-2026-12",
            adjudication_status="RESOLVED",
        )
    with pytest.raises(ValueError, match="RESOLVED"):
        ReferenceOutcome(
            acceptable_ranges=ranges,
            source_kind="REAL_WORLD_GOLD",
            provenance="study-2026-12",
            reviewer="real-world-reviewer",
            adjudication_status="UNREVIEWED",
        )
    reference = ReferenceOutcome(
        acceptable_ranges=ranges,
        source_kind="REAL_WORLD_GOLD",
        provenance="study-2026-12",
        reviewer="real-world-reviewer",
        adjudication_status="RESOLVED",
    )
    assert reference.adjudication_status == "RESOLVED"


def test_reference_outcome_rejects_empty_reviewer_and_provenance():
    ranges = [{"start_ns": 0, "end_ns": 1_000_000_000}]
    with pytest.raises(ValueError):
        ReferenceOutcome(acceptable_ranges=ranges, reviewer="")
    with pytest.raises(ValueError):
        ReferenceOutcome(acceptable_ranges=ranges, provenance="")


def test_product_gate_missing_layer_is_rejected_by_model_and_schema():
    with pytest.raises(ValueError, match="layers"):
        ProductGateReport(layers={"L0": ProductGateLayer()})
    document = _complete_product_gate_document()
    document["layers"].pop("L2")
    assert list(Draft202012Validator(_product_gates_schema()).iter_errors(document))


def test_product_gate_real_report_requires_report_level_provenance_and_reviewer():
    layers = _gate_layers(L0=ProductGateLayer(metrics=[_real_metric("task_completion")]))
    with pytest.raises(ValueError, match="provenance"):
        ProductGateReport(
            source_kind="REAL_WORLD_GOLD",
            reviewer="real-world-reviewer",
            layers=layers,
        )
    with pytest.raises(ValueError, match="reviewer"):
        ProductGateReport(
            source_kind="REAL_WORLD_GOLD",
            provenance="study-2026-12",
            layers=layers,
        )
    report = ProductGateReport(
        source_kind="REAL_WORLD_GOLD",
        provenance="study-2026-12",
        reviewer="real-world-reviewer",
        layers=layers,
    )
    assert report.source_kind == "REAL_WORLD_GOLD"


def test_product_gate_real_report_rejects_synthetic_checked_metric():
    with pytest.raises(ValueError, match="REAL_WORLD_GOLD"):
        ProductGateReport(
            source_kind="REAL_WORLD_GOLD",
            provenance="study-2026-12",
            reviewer="real-world-reviewer",
            layers=_gate_layers(L0=ProductGateLayer(metrics=[_synthetic_metric("task_completion")])),
        )


def test_product_gate_real_report_rejects_checked_metric_without_real_source_kind():
    metric = ProductGateMetric(
        name="task_completion",
        value=0.9,
        status="PASS",
        sample_size=3,
        provenance="study-2026-12",
        reviewer="real-world-reviewer",
    )
    with pytest.raises(ValueError, match="REAL_WORLD_GOLD"):
        ProductGateReport(
            source_kind="REAL_WORLD_GOLD",
            provenance="study-2026-12",
            reviewer="real-world-reviewer",
            layers=_gate_layers(L0=ProductGateLayer(metrics=[metric])),
        )


def test_product_gate_real_report_rejects_synthetic_unchecked_metric():
    metric = ProductGateMetric(name="share_count", source_kind="SYNTHETIC_FIXTURE")
    with pytest.raises(ValueError, match="SYNTHETIC_FIXTURE"):
        ProductGateReport(
            source_kind="REAL_WORLD_GOLD",
            provenance="study-2026-12",
            reviewer="real-world-reviewer",
            layers=_gate_layers(L3=ProductGateLayer(metrics=[metric])),
        )


def test_product_gate_real_report_allows_unchecked_metric_without_source_kind():
    report = ProductGateReport(
        source_kind="REAL_WORLD_GOLD",
        provenance="study-2026-12",
        reviewer="real-world-reviewer",
        layers=_gate_layers(L3=ProductGateLayer(metrics=[ProductGateMetric(name="share_count")])),
    )
    assert report.summary()["layers"]["L3"]["status"] == "UNCHECKED"


def test_product_gate_empty_provenance_and_reviewer_are_rejected():
    with pytest.raises(ValueError):
        ProductGateMetric(name="share_count", provenance="")
    with pytest.raises(ValueError):
        ProductGateMetric(name="share_count", reviewer="")
    with pytest.raises(ValueError):
        ProductGateReport(source_kind="SYNTHETIC_FIXTURE", provenance="")
    with pytest.raises(ValueError):
        ProductGateReport(source_kind="SYNTHETIC_FIXTURE", reviewer="")


def test_source_kind_values_are_case_sensitive():
    with pytest.raises(ValueError):
        ProductGateReport(source_kind="synthetic_fixture")
    with pytest.raises(ValueError):
        ReferenceOutcome(
            acceptable_ranges=[{"start_ns": 0, "end_ns": 1_000_000_000}],
            source_kind="real_world_gold",
        )
    document = ProductGateReport().model_dump(by_alias=True, mode="json")
    document["source_kind"] = "synthetic_fixture"
    assert list(Draft202012Validator(_product_gates_schema()).iter_errors(document))


def _real_product_gate_document():
    return ProductGateReport(
        source_kind="REAL_WORLD_GOLD",
        provenance="study-2026-12",
        reviewer="real-world-reviewer",
        layers=_gate_layers(
            L0=ProductGateLayer(metrics=[_real_metric("task_completion")]),
            L1=ProductGateLayer(metrics=[_real_metric("highlight_mos", value=4.0)]),
        ),
    ).model_dump(by_alias=True, mode="json")


def test_product_gates_schema_accepts_real_report_with_full_provenance():
    Draft202012Validator(_product_gates_schema()).validate(_real_product_gate_document())


def test_product_gates_schema_rejects_real_report_without_report_provenance_and_reviewer():
    document = _real_product_gate_document()
    document.pop("provenance")
    assert list(Draft202012Validator(_product_gates_schema()).iter_errors(document))
    document = _real_product_gate_document()
    document.pop("reviewer")
    assert list(Draft202012Validator(_product_gates_schema()).iter_errors(document))


def test_product_gates_schema_rejects_real_report_with_synthetic_checked_metric():
    document = _real_product_gate_document()
    document["layers"]["L0"]["metrics"][0] = _synthetic_metric("task_completion").model_dump(
        by_alias=True, mode="json"
    )
    assert list(Draft202012Validator(_product_gates_schema()).iter_errors(document))
    document = _real_product_gate_document()
    document["layers"]["L0"]["metrics"][0].pop("source_kind")
    assert list(Draft202012Validator(_product_gates_schema()).iter_errors(document))


def test_product_gates_schema_rejects_real_report_with_synthetic_unchecked_metric():
    document = _real_product_gate_document()
    document["layers"]["L3"]["metrics"] = [
        {"name": "share_count", "status": "UNCHECKED", "source_kind": "SYNTHETIC_FIXTURE"}
    ]
    assert list(Draft202012Validator(_product_gates_schema()).iter_errors(document))


def test_product_gates_schema_rejects_real_report_with_synthetic_provenance():
    document = _real_product_gate_document()
    document["provenance"] = "SYNTHETIC_FIXTURE"
    assert list(Draft202012Validator(_product_gates_schema()).iter_errors(document))


def test_product_gates_schema_rejects_duplicate_metrics():
    document = ProductGateReport().model_dump(by_alias=True, mode="json")
    duplicate = ProductGateMetric(name="task_completion").model_dump(by_alias=True, mode="json")
    document["layers"]["L0"]["metrics"] = [duplicate, duplicate]
    assert list(Draft202012Validator(_product_gates_schema()).iter_errors(document))
