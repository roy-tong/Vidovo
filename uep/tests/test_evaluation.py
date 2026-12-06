import pytest

from uep.evaluation import AnnotationSet, EventAnnotation, event_recall, selected_precision, temporal_iou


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
