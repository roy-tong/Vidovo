"""Highlight value and shot quality evaluation kept deliberately separate."""

from __future__ import annotations

import math
from typing import Iterable, Optional, Sequence

import numpy as np

from agent360.highlight.contracts import (
    EVENT_VALUE_DIMENSIONS,
    EVENT_VALUE_WEIGHTS,
    SHOT_QUALITY_DIMENSIONS,
    SHOT_QUALITY_WEIGHTS,
    EventCandidate,
    EventValue,
    Highlight,
    ShotQuality,
)
from agent360.highlight.taxonomy import (
    HIGHLIGHT_CATEGORIES,
    EditGoal,
    HighlightCategory,
    SceneProfile,
    canonical_scene,
    category_value_multipliers,
    edit_goal_multipliers,
)
from uep.evaluation import temporal_iou


def _clamp(value: float, low: float = 0.0, high: float = 5.0) -> float:
    return max(low, min(high, float(value)))


def _dimension_hint(event: EventCandidate, dimension: str) -> Optional[float]:
    value = event.value_hints.get(dimension)  # type: ignore[arg-type]
    return None if value is None else _clamp(value)


def _derived_dimensions(
    event: EventCandidate,
    *,
    scene: SceneProfile,
    goal_categories: Sequence[HighlightCategory],
) -> dict[str, float]:
    hints = {
        dimension: _dimension_hint(event, dimension)
        for dimension in EVENT_VALUE_DIMENSIONS
    }
    signal_strengths = [signal.strength for signal in event.signals]
    max_strength = max(signal_strengths, default=0.0)
    mean_strength = float(np.mean(signal_strengths)) if signal_strengths else 0.0
    kinds = len({signal.kind for signal in event.signals})
    phase_count = len({phase.phase for phase in event.phases})
    subject_count = len({subject.subject_id for subject in event.subjects})
    goal_match = bool(set(event.categories) & set(goal_categories)) if goal_categories else True

    goal_relevance = 4.6 if goal_match and goal_categories else 3.0 if not goal_categories else 1.6
    if scene == "travel" and set(event.categories) & {"scenery", "discovery"}:
        goal_relevance = min(5.0, goal_relevance + 0.2)

    dimensions = {
        "goal_relevance": goal_relevance,
        "event_importance": _clamp(2.0 + 2.0 * event.confidence + (0.6 if "achievement" in event.categories else 0.0)),
        "action_emotion_intensity": _clamp(
            1.8 + min(2.2, max_strength * 0.8) + (0.7 if "action" in event.categories else 0.0)
        ),
        "narrative_completeness": _clamp(2.0 + 0.55 * phase_count + (0.4 if subject_count >= 2 else 0.0)),
        "rarity_novelty": _clamp(
            2.0 + 0.4 * kinds + (0.5 if "surprise" in event.categories else 0.0)
            + (0.4 if "discovery" in event.categories else 0.0)
            + min(0.6, mean_strength * 0.15)
        ),
        "subject_environment": _clamp(
            2.2 + (0.8 if "scenery" in event.categories else 0.0)
            + (0.6 if "interaction" in event.categories else 0.0)
            + (0.5 if subject_count >= 2 else 0.0)
        ),
        "evidence_confidence": _clamp(event.confidence * 5.0),
    }
    for dimension, hint in hints.items():
        if hint is not None:
            dimensions[dimension] = hint
    return dimensions


def _weighted_score(
    dimensions: dict[str, float],
    base_weights: dict[str, float],
    multipliers: dict[str, float],
) -> tuple[float, dict[str, float]]:
    weights = {
        dimension: base_weights[dimension] * multipliers.get(dimension, 1.0)
        for dimension in base_weights
    }
    total = sum(weights.values())
    normalized = {dimension: weight / total for dimension, weight in weights.items()}
    score = sum(dimensions[dimension] * normalized[dimension] for dimension in dimensions)
    return score, normalized


def event_value_grade(score: float) -> tuple[str, str]:
    if score >= 85.0:
        return "S", "strong"
    if score >= 75.0:
        return "A", "strong"
    if score >= 55.0:
        return "B", "normal"
    return "C", "general"


def score_event(
    event: EventCandidate,
    *,
    goal_categories: Sequence[HighlightCategory] = (),
    edit_goal: EditGoal = "balanced",
    scene_profile: Optional[SceneProfile] = None,
) -> EventValue:
    """Score event value only. Renderability and shot quality are separate records."""
    scene = canonical_scene(scene_profile or event.scene_profile)
    dimensions = _derived_dimensions(
        event,
        scene=scene,
        goal_categories=goal_categories,
    )
    multipliers = edit_goal_multipliers(edit_goal)
    for category in event.categories:
        for dimension, multiplier in category_value_multipliers(category).items():
            multipliers[dimension] = multipliers.get(dimension, 1.0) * multiplier
    score, weights = _weighted_score(
        dimensions,
        {dimension: EVENT_VALUE_WEIGHTS[dimension] for dimension in EVENT_VALUE_DIMENSIONS},
        multipliers,
    )
    normalized_score = round(_clamp(score * 20.0, 0.0, 100.0), 4)
    grade, retention = event_value_grade(normalized_score)
    rationale = (
        f"event_value={normalized_score:.2f} grade={grade}; "
        f"categories={','.join(event.categories)}; "
        f"confidence={event.confidence:.2f}; phases={len(event.phases)}; "
        f"goal_match={bool(set(event.categories) & set(goal_categories)) if goal_categories else 'not_requested'}"
    )
    return EventValue(
        dimensions={dimension: round(dimensions[dimension], 6) for dimension in EVENT_VALUE_DIMENSIONS},
        weights={dimension: round(weights[dimension], 8) for dimension in EVENT_VALUE_DIMENSIONS},
        score=normalized_score,
        grade=grade,  # type: ignore[arg-type]
        retention=retention,  # type: ignore[arg-type]
        rationale=rationale,
    )


def _overlaps(left: EventCandidate, right: EventCandidate) -> float:
    return temporal_iou(left.source_range_ns, right.source_range_ns)


def _duration_ns(event: EventCandidate) -> int:
    return event.source_range_ns[1] - event.source_range_ns[0]


def _default_max_shots(target_duration_ns: Optional[int]) -> int:
    if target_duration_ns is None:
        return 6
    return max(3, min(10, round(target_duration_ns / 5_000_000_000)))


def select_highlights(
    events: Sequence[EventCandidate],
    *,
    goal_categories: Sequence[HighlightCategory] = (),
    edit_goal: EditGoal = "balanced",
    target_duration_ns: Optional[int] = None,
    max_shots: Optional[int] = None,
    scene_profile: Optional[SceneProfile] = None,
) -> list[Highlight]:
    """Select a diverse, non-duplicated highlight set; never pad with weak events."""
    if not events:
        return []
    limit = max_shots or _default_max_shots(target_duration_ns)
    scored = [
        (
            event,
            score_event(
                event,
                goal_categories=goal_categories,
                edit_goal=edit_goal,
                scene_profile=scene_profile,
            ),
        )
        for event in events
    ]

    def rank(item: tuple[EventCandidate, EventValue]) -> tuple:
        event, value = item
        goal_match = bool(set(event.categories) & set(goal_categories)) if goal_categories else True
        return (
            0 if goal_match else 1,
            -value.score,
            -event.confidence,
            event.source_range_ns[0],
            event.event_id,
        )

    scored.sort(key=rank)
    selected: list[tuple[EventCandidate, EventValue]] = []
    used_duration_ns = 0
    recent_categories: list[HighlightCategory] = []
    for event, value in scored:
        if len(selected) >= limit:
            break
        if value.retention == "general":
            continue
        if any(_overlaps(event, other[0]) >= 0.40 for other in selected):
            continue
        if any(
            set(event.categories) & set(other[0].categories)
            and abs(event.source_range_ns[0] - other[0].source_range_ns[1]) <= 1_000_000_000
            for other in selected
        ):
            continue
        primary_category = event.categories[0]
        if len(recent_categories) >= 2 and recent_categories[-1] == recent_categories[-2] == primary_category:
            continue
        if target_duration_ns is not None and selected:
            if used_duration_ns + _duration_ns(event) > target_duration_ns:
                remaining = target_duration_ns - used_duration_ns
                if remaining < 1_000_000_000:
                    continue
        selected.append((event, value))
        used_duration_ns += _duration_ns(event)
        recent_categories.append(primary_category)
        if target_duration_ns is not None and used_duration_ns >= target_duration_ns:
            break

    selected_ids = {event.event_id for event, _ in selected}
    highlights: list[Highlight] = []
    for event, value in scored:
        is_selected = event.event_id in selected_ids
        user_relevance = 1.0 if goal_categories and set(event.categories) & set(goal_categories) else (
            0.6 if not goal_categories else 0.2
        )
        reason = (
            f"selected: {value.rationale}"
            if is_selected
            else f"candidate: {value.rationale}; not selected under current budget or diversity guard"
        )
        highlights.append(
            Highlight(
                highlight_id=f"highlight_{event.event_id}",
                event_id=event.event_id,
                categories=list(event.categories),
                event_value=value,
                user_relevance=round(user_relevance, 4),
                retention=value.retention,  # type: ignore[arg-type]
                selection="selected" if is_selected else "candidate",
                reason=reason,
            )
        )
    return highlights


def shot_quality_dimensions(
    *,
    subject_visibility: float,
    action_legibility: float,
    composition: float,
    motion_naturalness: float,
    temporal_completeness: float,
    sampling_quality: float,
    occlusion_distortion: float,
    scene_style_match: float,
) -> dict[str, float]:
    values = {
        "subject_visibility": subject_visibility,
        "action_legibility": action_legibility,
        "composition": composition,
        "motion_naturalness": motion_naturalness,
        "temporal_completeness": temporal_completeness,
        "sampling_quality": sampling_quality,
        "occlusion_distortion": occlusion_distortion,
        "scene_style_match": scene_style_match,
    }
    return {key: round(max(0.0, min(1.0, float(value))), 6) for key, value in values.items()}


def score_shot_quality(dimensions: dict[str, float]) -> ShotQuality:
    if set(dimensions) != set(SHOT_QUALITY_DIMENSIONS):
        raise ValueError("shot quality requires all eight dimensions")
    clamped = {
        dimension: max(0.0, min(1.0, float(dimensions[dimension])))
        for dimension in SHOT_QUALITY_DIMENSIONS
    }
    score = sum(clamped[dimension] * SHOT_QUALITY_WEIGHTS[dimension] for dimension in SHOT_QUALITY_DIMENSIONS)
    score = round(max(0.0, min(100.0, score)), 4)
    issues: list[str] = []
    if clamped["subject_visibility"] < 0.90:
        issues.append("subject visibility below 0.90")
    if clamped["action_legibility"] < 0.60:
        issues.append("action legibility below 0.60")
    if clamped["composition"] < 0.60:
        issues.append("composition below 0.60")
    if clamped["motion_naturalness"] < 0.60:
        issues.append("motion naturalness below 0.60")
    if clamped["temporal_completeness"] < 0.60:
        issues.append("temporal completeness below 0.60")
    if clamped["sampling_quality"] < 0.75:
        issues.append("source sampling below 0.75")
    if clamped["occlusion_distortion"] < 0.60:
        issues.append("occlusion or spherical distortion risk")
    grade = "preferred" if score >= 80.0 else "acceptable" if score >= 65.0 else "needs_alternative"
    return ShotQuality(
        dimensions=clamped,
        score=score,
        grade=grade,  # type: ignore[arg-type]
        issues=issues,
    )


def quality_from_viewpoint_and_path(
    *,
    subject_visibility: float,
    composition_score: float,
    action_readability: float,
    sampling_ratio: float,
    spherical_safety: float,
    motion: dict,
    temporal_completeness: float,
    scene_style_match: float,
) -> ShotQuality:
    motion_naturalness = _motion_naturalness(motion)
    sampling_quality = max(0.0, min(1.0, float(sampling_ratio)))
    occlusion_distortion = max(0.0, min(1.0, float(spherical_safety)))
    return score_shot_quality(
        shot_quality_dimensions(
            subject_visibility=subject_visibility,
            action_legibility=action_readability,
            composition=composition_score,
            motion_naturalness=motion_naturalness,
            temporal_completeness=temporal_completeness,
            sampling_quality=sampling_quality,
            occlusion_distortion=occlusion_distortion,
            scene_style_match=scene_style_match,
        )
    )


def _motion_naturalness(motion: dict) -> float:
    if not motion:
        return 0.5
    status = motion.get("status", "PASS")
    if status == "FAIL":
        return 0.0
    speed = float(motion.get("max_angular_speed_deg_s", motion.get("max_angular_speed_rad_s", 0.0)))
    if speed > 180.0:
        speed = math.degrees(speed)
    speed_penalty = min(1.0, max(0.0, speed / 90.0))
    overshoot_penalty = min(0.6, 0.15 * int(motion.get("overshoot_count", 0)))
    reversal_penalty = min(0.6, 0.15 * int(motion.get("reversal_count", 0)))
    oscillation_penalty = min(0.4, 0.10 * int(motion.get("fov_oscillation_count", 0)))
    value = 1.0 - 0.45 * speed_penalty - overshoot_penalty - reversal_penalty - oscillation_penalty
    return max(0.0, min(1.0, value))


def category_coverage(highlights: Iterable[Highlight]) -> dict[str, int]:
    counts = {category: 0 for category in HIGHLIGHT_CATEGORIES}
    for highlight in highlights:
        for category in highlight.categories:
            counts[category] += 1
    return counts
