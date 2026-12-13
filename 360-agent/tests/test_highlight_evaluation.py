from __future__ import annotations

import math

import pytest

from agent360.highlight.contracts import (
    EVENT_VALUE_DIMENSIONS,
    SHOT_QUALITY_DIMENSIONS,
)
from agent360.highlight.evaluation import (
    category_coverage,
    event_value_grade,
    quality_from_viewpoint_and_path,
    score_event,
    score_shot_quality,
    select_highlights,
    shot_quality_dimensions,
)
from highlight_test_support import make_event, make_highlight


def test_event_value_uses_seven_dimensions_and_normalized_weights():
    event = make_event()
    value = score_event(event, goal_categories=("action",), edit_goal="sports_reel", scene_profile="ski")
    assert set(value.dimensions) == set(EVENT_VALUE_DIMENSIONS)
    assert set(value.weights) == set(EVENT_VALUE_DIMENSIONS)
    assert math.isclose(sum(value.weights.values()), 1.0, abs_tol=1e-6)
    assert 0.0 <= value.score <= 100.0
    assert value.grade in ("S", "A", "B", "C")
    assert value.retention in ("strong", "normal", "general")
    assert "event_value=" in value.rationale


def test_goal_mismatch_lowers_goal_relevance_but_not_event_existence():
    event = make_event(category="action")
    matched = score_event(event, goal_categories=("action",))
    unmatched = score_event(event, goal_categories=("scenery",))
    assert matched.dimensions["goal_relevance"] > unmatched.dimensions["goal_relevance"]
    assert unmatched.score < matched.score
    assert event.event_id == "event_001"


def test_grade_boundaries_are_stable():
    assert event_value_grade(85.0) == ("S", "strong")
    assert event_value_grade(75.0) == ("A", "strong")
    assert event_value_grade(74.999) == ("B", "normal")
    assert event_value_grade(55.0) == ("B", "normal")
    assert event_value_grade(54.999) == ("C", "general")


def test_shot_quality_requires_all_eight_dimensions_and_grades():
    perfect = {dimension: 1.0 for dimension in SHOT_QUALITY_DIMENSIONS}
    quality = score_shot_quality(perfect)
    assert quality.score == 100.0
    assert quality.grade == "preferred"
    assert quality.issues == []

    acceptable = {dimension: 0.7 for dimension in SHOT_QUALITY_DIMENSIONS}
    assert score_shot_quality(acceptable).grade == "acceptable"

    weak = {dimension: 0.5 for dimension in SHOT_QUALITY_DIMENSIONS}
    assert score_shot_quality(weak).grade == "needs_alternative"

    with pytest.raises(ValueError, match="eight dimensions"):
        score_shot_quality({"subject_visibility": 1.0})


def test_shot_quality_clamps_out_of_range_values_and_reports_issues():
    dimensions = shot_quality_dimensions(
        subject_visibility=2.0,
        action_legibility=-1.0,
        composition=0.8,
        motion_naturalness=0.8,
        temporal_completeness=0.8,
        sampling_quality=0.5,
        occlusion_distortion=0.4,
        scene_style_match=0.9,
    )
    assert dimensions["subject_visibility"] == 1.0
    assert dimensions["action_legibility"] == 0.0
    quality = score_shot_quality(dimensions)
    assert quality.score < 80.0
    assert quality.issues


def test_motion_naturalness_penalizes_speed_and_overshoot():
    good = quality_from_viewpoint_and_path(
        subject_visibility=0.98,
        composition_score=0.9,
        action_readability=0.9,
        sampling_ratio=1.2,
        spherical_safety=0.9,
        motion={"status": "PASS", "max_angular_speed_deg_s": 5.0},
        temporal_completeness=1.0,
        scene_style_match=1.0,
    )
    bad = quality_from_viewpoint_and_path(
        subject_visibility=0.5,
        composition_score=0.3,
        action_readability=0.3,
        sampling_ratio=0.3,
        spherical_safety=0.2,
        motion={
            "status": "FAIL",
            "max_angular_speed_deg_s": 180.0,
            "overshoot_count": 3,
            "reversal_count": 2,
            "fov_oscillation_count": 2,
        },
        temporal_completeness=0.0,
        scene_style_match=0.0,
    )
    assert good.score > bad.score
    assert good.grade == "preferred"
    assert bad.grade == "needs_alternative"


def test_select_highlights_deduplicates_overlap_and_enforces_diversity():
    first = make_event(event_id="event_001", start_ns=0, end_ns=5_000_000_000, category="action")
    duplicate = make_event(
        event_id="event_002", start_ns=1_000_000_000, end_ns=5_000_000_000, category="action"
    )
    scenery = make_event(
        event_id="event_003", start_ns=20_000_000_000, end_ns=27_000_000_000, category="scenery"
    )
    highlights = select_highlights(
        [first, duplicate, scenery],
        goal_categories=("action", "scenery"),
        edit_goal="sports_reel",
        target_duration_ns=30_000_000_000,
    )
    selected = [highlight for highlight in highlights if highlight.selection == "selected"]
    assert [highlight.event_id for highlight in selected] == ["event_001", "event_003"]
    assert all(highlight.retention != "general" for highlight in selected)


def test_select_highlights_never_pads_with_low_grade_events():
    weak = make_event(
        event_id="event_weak",
        start_ns=0,
        end_ns=2_000_000_000,
        category="surprise",
        confidence=0.05,
    )
    weak.value_hints = {
        "goal_relevance": 0.5,
        "event_importance": 0.5,
        "action_emotion_intensity": 0.5,
        "narrative_completeness": 0.5,
        "rarity_novelty": 0.5,
        "subject_environment": 0.5,
        "evidence_confidence": 0.5,
    }
    highlights = select_highlights([weak], target_duration_ns=30_000_000_000)
    assert all(highlight.selection != "selected" for highlight in highlights)


def test_category_coverage_counts_each_category_once_per_highlight():
    event = make_event(categories=["action", "achievement"])
    highlight = make_highlight(event)
    counts = category_coverage([highlight])
    assert counts["action"] == 1
    assert counts["achievement"] == 1
    assert counts["scenery"] == 0
