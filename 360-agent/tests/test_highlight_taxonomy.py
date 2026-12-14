import math

import pytest

from agent360.highlight.taxonomy import (
    CAMERA_MOVES,
    CATEGORY_SPECS,
    HIGHLIGHT_CATEGORIES,
    PHASE_RATIOS,
    SCENE_PROFILE_SPECS,
    SCENE_PROFILES,
    angle_class_for,
    canonical_scene,
    category_for_event_type,
    duration_range_ns,
    fov_range_deg,
    phase_ratios,
    preferred_angles_for,
    preferred_moves_for,
    recommended_duration_ns,
)


def test_seven_categories_and_nine_scene_profiles_are_frozen():
    assert len(HIGHLIGHT_CATEGORIES) == 7
    assert set(HIGHLIGHT_CATEGORIES) == {
        "action",
        "scenery",
        "emotion",
        "interaction",
        "discovery",
        "surprise",
        "achievement",
    }
    assert len(SCENE_PROFILES) == 9
    assert len(CAMERA_MOVES) == 5
    assert set(CAMERA_MOVES) == {"static_lock", "follow_tracking", "reveal", "lead", "zoom"}
    assert all(spec.category in HIGHLIGHT_CATEGORIES for spec in CATEGORY_SPECS.values())
    assert all(spec.scene in SCENE_PROFILES for spec in SCENE_PROFILE_SPECS.values())


def test_angle_bands_cover_front_side_rear_and_vertical_extremes():
    assert angle_class_for(0.0) == "front"
    assert angle_class_for(30.0) == "front"
    assert angle_class_for(30.1) == "front_side"
    assert angle_class_for(60.0) == "front_side"
    assert angle_class_for(60.1) == "side"
    assert angle_class_for(110.0) == "side"
    assert angle_class_for(110.1) == "rear_side"
    assert angle_class_for(150.0) == "rear_side"
    assert angle_class_for(150.1) == "rear"
    assert angle_class_for(180.0) == "rear"
    assert angle_class_for(0.0, 50.0) == "top"
    assert angle_class_for(0.0, -50.0) == "bottom"


def test_scene_aliases_are_canonical_and_unknown_falls_back_to_travel():
    assert canonical_scene("sports") == "ski"
    assert canonical_scene("skiing") == "ski"
    assert canonical_scene("bike") == "cycling"
    assert canonical_scene("social") == "group"
    assert canonical_scene("unknown") == "travel"
    assert canonical_scene(None) == "travel"


def test_event_type_mapping_covers_all_categories():
    assert category_for_event_type("jump") == "action"
    assert category_for_event_type("scenery_reveal") == "scenery"
    assert category_for_event_type("embrace") == "emotion"
    assert category_for_event_type("group_reaction") == "interaction"
    assert category_for_event_type("exploration") == "discovery"
    assert category_for_event_type("unexpected_action") == "surprise"
    assert category_for_event_type("arrival") == "achievement"
    assert category_for_event_type("other") == "action"


def test_duration_ranges_are_scene_aware_and_recommendation_stays_inside():
    low, high = duration_range_ns("action", "ski")
    assert low == 4_000_000_000
    assert high == 7_000_000_000
    recommended = recommended_duration_ns("action", peak_duration_ns=600_000_000, scene="ski")
    assert low <= recommended <= high
    low_emotion, high_emotion = duration_range_ns("emotion", "family")
    assert low_emotion == 4_000_000_000
    assert high_emotion == 4_500_000_000


def test_fov_ranges_and_phase_ratios_are_normalized():
    assert fov_range_deg("action") == (70.0, 95.0)
    assert fov_range_deg("scenery", "travel") == (100.0, 120.0)
    for category in HIGHLIGHT_CATEGORIES:
        ratios = phase_ratios(category)
        assert set(ratios) == {"prelude", "build_up", "peak", "reaction", "resolution"}
        assert math.isclose(sum(ratios.values()), 1.0)
        assert all(0.0 < value < 1.0 for value in ratios.values())


def test_preferred_angles_and_moves_merge_scene_priorities():
    angles = preferred_angles_for("action", "ski")
    assert "front_side" in angles
    assert "side" in angles
    moves = preferred_moves_for("scenery", "travel")
    assert "reveal" in moves
    assert "static_lock" in moves


def test_invalid_scene_profile_is_rejected_by_lookup():
    with pytest.raises(KeyError):
        SCENE_PROFILE_SPECS["not_a_scene"]  # type: ignore[index]


def test_event_scene_profile_and_aliases():
    from agent360.highlight.taxonomy import (
        HIGHLIGHT_CATEGORIES,
        SCENE_PROFILES,
        canonical_scene,
        category_for_event_type,
    )

    assert "event" in SCENE_PROFILES
    assert canonical_scene("dance") == "event"
    assert canonical_scene("match") == "event"
    assert canonical_scene("family_gathering") == "event"
    for event_type in ("match", "competition", "performance", "ceremony", "wedding"):
        assert category_for_event_type(event_type) in HIGHLIGHT_CATEGORIES
