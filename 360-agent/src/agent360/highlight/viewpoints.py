"""Spherical viewpoint planning: angle classes, FOV/IFOV, composition and hazards."""

from __future__ import annotations

import math
from typing import Optional, Sequence

import numpy as np

from agent360.highlight.contracts import EventCandidate, ViewpointSpec
from agent360.highlight.taxonomy import (
    ANGLE_BANDS,
    CATEGORY_SPECS,
    FOV_PRESETS,
    AngleClass,
    HighlightCategory,
    SceneProfile,
    ShotScale,
    canonical_scene,
    preferred_angles_for,
)
from agent360.highlight.understanding import interpolate_direction, subject_kinematics
from agent360.spatial.cinematography import (
    MAX_EDITORIAL_HFOV_DEG,
    MIN_EDITORIAL_HFOV_DEG,
    analyze_multi_subject_framing,
    assess_spherical_hazards,
    output_dimensions,
    recommended_hfov_for_scale,
    sampling_hfov_floor,
    vertical_fov,
)
from agent360.spatial.graph import Observation, SpatialGraph

VIEWPOINT_UTILITY_WEIGHTS = {
    "visibility": 0.30,
    "composition": 0.20,
    "action_readability": 0.15,
    "environment_context": 0.15,
    "quality": 0.10,
    "novelty": 0.10,
}
GOAL_UTILITY_MODIFIERS = {
    "balanced": {},
    "coverage": {"visibility": 1.15},
    "curated": {"composition": 1.20, "quality": 1.20},
    "travel_log": {"environment_context": 1.50, "composition": 1.15},
    "sports_reel": {"action_readability": 1.45, "visibility": 1.15},
    "family_memory": {"composition": 1.25, "visibility": 1.20},
    "social_short": {"novelty": 1.35, "action_readability": 1.25},
    "pov_immersion": {"action_readability": 1.30, "environment_context": 1.20},
}
VISIBILITY_SAMPLES = 512
ANGLE_PREFERENCE = {
    "front": 0.92,
    "front_side": 1.0,
    "side": 0.95,
    "rear_side": 0.82,
    "rear": 0.76,
    "top": 0.82,
    "bottom": 0.55,
}
CATEGORY_ANGLE_PREFERENCE = {
    "action": {"front_side": 1.0, "side": 0.96, "rear_side": 0.86},
    "scenery": {"front": 0.95, "side": 0.96, "top": 0.92, "front_side": 0.90},
    "emotion": {"front": 1.0, "front_side": 0.94},
    "interaction": {"front": 0.95, "front_side": 0.98, "side": 0.92},
    "discovery": {"front": 0.94, "side": 0.95, "top": 0.90},
    "surprise": {"front": 0.98, "front_side": 0.95, "side": 0.90},
    "achievement": {"front": 0.96, "front_side": 0.98, "side": 0.92},
}
SCENE_STYLE_MATCH = {
    "ski": 0.95,
    "cycling": 0.95,
    "surfing": 0.92,
    "diving": 0.90,
    "travel": 1.0,
    "family": 0.96,
    "group": 0.94,
    "animal": 0.90,
    "event": 0.92,
}


def _normalize(vector: Sequence[float]) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float64)
    magnitude = float(np.linalg.norm(array))
    if not math.isfinite(magnitude) or magnitude < 1e-12:
        raise ValueError("direction must be a finite non-zero vector")
    return array / magnitude


def direction_from_yaw_pitch(yaw_deg: float, pitch_deg: float) -> tuple[float, float, float]:
    yaw = math.radians(yaw_deg)
    pitch = math.radians(max(-89.5, min(89.5, pitch_deg)))
    return (
        math.cos(pitch) * math.sin(yaw),
        math.sin(pitch),
        math.cos(pitch) * math.cos(yaw),
    )


def yaw_pitch_deg(direction: Sequence[float]) -> tuple[float, float]:
    vector = _normalize(direction)
    return (
        math.degrees(math.atan2(float(vector[0]), float(vector[2]))),
        math.degrees(math.asin(max(-1.0, min(1.0, float(vector[1]))))),
    )


def _angle_deg(left: Sequence[float], right: Sequence[float]) -> float:
    return math.degrees(
        math.acos(max(-1.0, min(1.0, float(np.dot(_normalize(left), _normalize(right))))))
    )


def relative_observation_angle_deg(
    camera_forward: Sequence[float],
    subject_motion_direction: Sequence[float],
) -> float:
    """Angle between the subject-to-camera offset and the subject motion direction.

    A camera in front of the subject looks opposite to the subject's motion, so
    its offset is aligned with the motion direction (0°). This convention keeps
    front/front-side/side/rear-side/rear stable across a 360° seam.
    """
    offset = -_normalize(camera_forward)
    motion = _normalize(subject_motion_direction)
    return _angle_deg(offset, motion)


def angle_class_for(
    camera_forward: Sequence[float],
    subject_motion_direction: Sequence[float],
) -> AngleClass:
    offset = -_normalize(camera_forward)
    _, pitch_deg = yaw_pitch_deg(offset)
    relative = relative_observation_angle_deg(camera_forward, subject_motion_direction)
    if pitch_deg >= 45.0:
        return "top"
    if pitch_deg <= -45.0:
        return "bottom"
    for low, high, name in ANGLE_BANDS:
        if low <= relative <= high:
            return name
    return "rear"


def _cap_samples(direction: Sequence[float], radius_rad: float, count: int = VISIBILITY_SAMPLES) -> np.ndarray:
    vector = _normalize(direction)
    if radius_rad <= 0.0:
        return vector.reshape(1, 3)
    helper = np.array([0.0, 1.0, 0.0])
    if abs(float(np.dot(vector, helper))) > 0.9:
        helper = np.array([1.0, 0.0, 0.0])
    right = _normalize(np.cross(vector, helper))
    up = np.cross(right, vector)
    indices = np.arange(count, dtype=np.float64)
    cosine = 1.0 - (1.0 - math.cos(radius_rad)) * (indices + 0.5) / count
    sine = np.sqrt(np.maximum(0.0, 1.0 - cosine * cosine))
    azimuth = indices * math.pi * (3.0 - math.sqrt(5.0))
    ring = np.cos(azimuth)[:, None] * right + np.sin(azimuth)[:, None] * up
    return cosine[:, None] * vector + sine[:, None] * ring


def _camera_basis(camera_forward: Sequence[float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    forward = _normalize(camera_forward)
    up = np.array([0.0, 1.0, 0.0])
    if abs(float(np.dot(forward, up))) > 0.999:
        up = np.array([0.0, 0.0, 1.0])
    right = _normalize(np.cross(forward, up))
    true_up = _normalize(np.cross(right, forward))
    return forward, right, true_up


def subject_visibility(
    *,
    camera_forward: Sequence[float],
    hfov_deg: float,
    vfov_deg: float,
    subject_direction: Sequence[float],
    subject_radius_rad: float,
) -> float:
    forward, right, up = _camera_basis(camera_forward)
    samples = _cap_samples(subject_direction, subject_radius_rad)
    depth = samples @ forward
    visible = depth > 0
    tan_h = math.tan(math.radians(hfov_deg) / 2.0)
    tan_v = math.tan(math.radians(vfov_deg) / 2.0)
    visible &= np.abs(samples @ right) <= depth * tan_h + 1e-12
    visible &= np.abs(samples @ up) <= depth * tan_v + 1e-12
    return float(np.mean(visible))


def _project_subject(
    camera_forward: Sequence[float],
    hfov_deg: float,
    vfov_deg: float,
    subject_direction: Sequence[float],
    subject_radius_rad: float,
) -> dict:
    forward, right, up = _camera_basis(camera_forward)
    direction = _normalize(subject_direction)
    depth = float(np.dot(direction, forward))
    tan_h = math.tan(math.radians(hfov_deg) / 2.0)
    tan_v = math.tan(math.radians(vfov_deg) / 2.0)
    if depth <= 1e-6:
        return {
            "visible": False,
            "u": 0.0,
            "v": 0.0,
            "occupancy": 0.0,
            "headroom": 0.0,
            "min_edge_margin": -1.0,
        }
    u = float(np.dot(direction, right) / (depth * tan_h))
    v = float(np.dot(direction, up) / (depth * tan_v))
    half_h_v = math.tan(subject_radius_rad) / max(1e-9, tan_v)
    half_h_u = math.tan(subject_radius_rad) / max(1e-9, tan_h)
    top_edge = v + half_h_v
    bottom_edge = v - half_h_v
    left_edge = u - half_h_u
    right_edge = u + half_h_u
    headroom = max(0.0, 1.0 - top_edge)
    min_margin = min(
        1.0 - top_edge,
        bottom_edge + 1.0,
        1.0 - right_edge,
        left_edge + 1.0,
    )
    return {
        "visible": True,
        "u": u,
        "v": v,
        "occupancy": max(0.0, min(1.0, half_h_v * 2.0)),
        "headroom": max(0.0, min(1.0, headroom)),
        "min_edge_margin": max(-1.0, min(1.0, min_margin)),
    }


def composition_score(
    *,
    camera_forward: Sequence[float],
    hfov_deg: float,
    vfov_deg: float,
    subject_direction: Sequence[float],
    subject_radius_rad: float,
    angle_class: AngleClass,
) -> tuple[float, dict]:
    projection = _project_subject(
        camera_forward, hfov_deg, vfov_deg, subject_direction, subject_radius_rad
    )
    if not projection["visible"]:
        return 0.0, {**projection, "anchor_error": 1.0, "edge_score": 0.0, "headroom_score": 0.0}
    u = projection["u"]
    v = projection["v"]
    center_preferred = angle_class in ("front", "front_side", "top", "bottom")
    target_u = 0.0 if center_preferred else (0.20 if u > 0 else -0.20 if u < 0 else 0.0)
    target_v = 0.0 if center_preferred else 0.06
    anchor_error = min(1.0, math.hypot(u - target_u, v - target_v) / math.sqrt(2.0))
    edge_margin = projection["min_edge_margin"]
    edge_score = 1.0 if edge_margin >= 0.04 else max(0.0, (edge_margin + 0.10) / 0.14)
    headroom = projection["headroom"]
    headroom_score = 1.0 if 0.03 <= headroom <= 0.18 else max(
        0.0, 1.0 - min(abs(headroom - 0.03), abs(headroom - 0.18)) * 4.0
    )
    score = (
        0.42 * (1.0 - anchor_error)
        + 0.28 * edge_score
        + 0.18 * headroom_score
        + 0.12 * (1.0 - min(1.0, abs(u) * 0.7 + abs(v) * 0.3))
    )
    return max(0.0, min(1.0, score)), {
        **projection,
        "anchor_error": anchor_error,
        "edge_score": edge_score,
        "headroom_score": headroom_score,
    }


def sampling_ratio(
    *,
    hfov_deg: float,
    vfov_deg: float,
    source_dimensions: tuple[int, int],
    aspect_ratio: str,
) -> float:
    output_width, output_height = output_dimensions(aspect_ratio)
    horizontal = source_dimensions[0] * hfov_deg / (360.0 * output_width)
    vertical = source_dimensions[1] * vfov_deg / (180.0 * output_height)
    return max(0.0, min(horizontal, vertical))


def _fov_for_category(
    category: HighlightCategory,
    *,
    subject_radius_rad: float,
    aspect_ratio: str,
    source_dimensions: Optional[tuple[int, int]],
    scene: SceneProfile,
) -> tuple[float, float, ShotScale]:
    scale = CATEGORY_SPECS[category].default_scale
    hfov_rad = recommended_hfov_for_scale(
        scale,
        subject_radius_rad,
        aspect_ratio,
        source_dimensions,
    )
    low, high = CATEGORY_SPECS[category].fov_range_deg
    hfov_deg = math.degrees(hfov_rad)
    hfov_deg = max(low, min(high, hfov_deg))
    if source_dimensions is not None:
        floor_deg = math.degrees(sampling_hfov_floor(source_dimensions, aspect_ratio))
        hfov_deg = max(hfov_deg, floor_deg)
    hfov_deg = max(MIN_EDITORIAL_HFOV_DEG, min(MAX_EDITORIAL_HFOV_DEG, hfov_deg))
    if scene == "travel" and category in ("scenery", "discovery"):
        preset = FOV_PRESETS["environment"]
        hfov_deg = max(hfov_deg, 0.5 * sum(preset.hfov_range_deg))
    output_width, output_height = output_dimensions(aspect_ratio)
    vfov_deg = math.degrees(vertical_fov(math.radians(hfov_deg), output_width, output_height))
    return hfov_deg, vfov_deg, scale


def _utility(
    *,
    visibility: float,
    composition: float,
    action_readability: float,
    environment_context: float,
    quality: float,
    novelty: float,
    edit_goal: str,
) -> float:
    components = {
        "visibility": visibility,
        "composition": composition,
        "action_readability": action_readability,
        "environment_context": environment_context,
        "quality": quality,
        "novelty": novelty,
    }
    modifiers = GOAL_UTILITY_MODIFIERS.get(edit_goal, {})
    weights = {
        name: base * modifiers.get(name, 1.0)
        for name, base in VIEWPOINT_UTILITY_WEIGHTS.items()
    }
    total = sum(weights.values())
    return max(
        0.0,
        min(
            1.0,
            sum(components[name] * weights[name] / total for name in components),
        ),
    )


def _subject_track(
    graph: SpatialGraph,
    event: EventCandidate,
) -> tuple[Optional[str], list[Observation], float]:
    primary = next(
        (subject for subject in event.subjects if subject.role == "primary"),
        event.subjects[0] if event.subjects else None,
    )
    if primary is None:
        return None, [], 0.0
    obj = next((item for item in graph.objects if item.object_id == primary.subject_id), None)
    if obj is None:
        return primary.subject_id, [], 0.0
    observations = sorted(
        (
            observation
            for track in obj.tracks
            for observation in track.observations
            if event.source_range_ns[0] <= observation.media_time_ns <= event.source_range_ns[1]
        ),
        key=lambda item: item.media_time_ns,
    )
    if not observations:
        return primary.subject_id, [], 0.0
    radius = float(np.mean([observation.angular_radius_rad for observation in observations]))
    return primary.subject_id, observations, radius


def plan_viewpoints(
    event: EventCandidate,
    graph: SpatialGraph,
    *,
    source_dimensions: Optional[tuple[int, int]] = None,
    aspect_ratio: str = "16:9",
    scene_profile: Optional[SceneProfile] = None,
    edit_goal: str = "balanced",
    top_k: int = 6,
    goal_categories: Sequence[HighlightCategory] = (),
) -> list[ViewpointSpec]:
    """Search the sphere coarse-to-fine and return diverse top-K shot candidates."""
    if top_k <= 0:
        raise ValueError("top_k must be positive")
    scene = canonical_scene(scene_profile or event.scene_profile)
    category = event.categories[0]
    subject_id, observations, radius = _subject_track(graph, event)
    peak_phase = next((phase for phase in event.phases if phase.phase == "peak"), event.phases[0])
    peak_time_ns = (peak_phase.start_ns + peak_phase.end_ns) // 2

    if observations:
        subject_direction = interpolate_direction(observations, peak_time_ns)
        before = interpolate_direction(observations, max(observations[0].media_time_ns, peak_time_ns - 200_000_000))
        after = interpolate_direction(observations, min(observations[-1].media_time_ns, peak_time_ns + 200_000_000))
        delta = after - before
        motion = _normalize(delta) if float(np.linalg.norm(delta)) >= 1e-6 else _normalize(subject_direction)
    else:
        subject_direction = np.array([0.0, 0.0, 1.0])
        motion = np.array([0.0, 0.0, 1.0])

    hfov_deg, vfov_deg, scale = _fov_for_category(
        category,
        subject_radius_rad=radius,
        aspect_ratio=aspect_ratio,
        source_dimensions=source_dimensions,
        scene=scene,
    )
    output_width, output_height = output_dimensions(aspect_ratio)
    yaw_base, _ = yaw_pitch_deg(motion)
    preferred = set(preferred_angles_for(category, scene))
    coarse_candidates: list[ViewpointSpec] = []
    for yaw_offset in range(0, 360, 30):
        for pitch_offset in (-25.0, 0.0, 25.0):
            offset = _normalize(
                direction_from_yaw_pitch(yaw_base + yaw_offset, pitch_offset)
            )
            camera_forward = -offset
            angle_class = angle_class_for(camera_forward, motion)
            visibility = (
                subject_visibility(
                    camera_forward=camera_forward,
                    hfov_deg=hfov_deg,
                    vfov_deg=vfov_deg,
                    subject_direction=subject_direction,
                    subject_radius_rad=radius,
                )
                if observations
                else 0.0
            )
            composition, _ = composition_score(
                camera_forward=camera_forward,
                hfov_deg=hfov_deg,
                vfov_deg=vfov_deg,
                subject_direction=subject_direction,
                subject_radius_rad=radius,
                angle_class=angle_class,
            )
            relative_angle = relative_observation_angle_deg(camera_forward, motion)
            angle_pref = CATEGORY_ANGLE_PREFERENCE.get(category, {}).get(
                angle_class, ANGLE_PREFERENCE[angle_class]
            )
            action_readability = max(
                0.0,
                min(1.0, 0.55 * visibility + 0.30 * angle_pref + 0.15 * composition),
            )
            environment_context = max(
                0.0,
                min(
                    1.0,
                    0.35
                    + 0.45 * (1.0 if hfov_deg >= 90.0 else 0.7 if hfov_deg >= 70.0 else 0.35)
                    + (0.20 if category in ("scenery", "discovery") else 0.0),
                ),
            )
            sampling = (
                sampling_ratio(
                    hfov_deg=hfov_deg,
                    vfov_deg=vfov_deg,
                    source_dimensions=source_dimensions,
                    aspect_ratio=aspect_ratio,
                )
                if source_dimensions
                else 1.0
            )
            hazard = assess_spherical_hazards(
                camera_forward, radius, math.radians(hfov_deg)
            )
            safety = float(hazard["spherical_safety_score"])
            novelty = max(
                0.0,
                min(1.0, 0.45 + 0.35 * (1.0 - abs(relative_angle - 60.0) / 180.0) + (0.15 if angle_class in preferred else 0.0)),
            )
            utility = _utility(
                visibility=visibility,
                composition=composition,
                action_readability=action_readability,
                environment_context=environment_context,
                quality=max(0.0, min(1.0, sampling)) * safety,
                novelty=novelty,
                edit_goal=edit_goal,
            )
            coarse_candidates.append(
                ViewpointSpec(
                    viewpoint_id=f"viewpoint_{event.event_id}_{len(coarse_candidates):03d}",
                    event_id=event.event_id,
                    scheme="best_moment",
                    direction_xyz=tuple(float(value) for value in camera_forward),  # type: ignore[arg-type]
                    yaw_deg=round(math.degrees(math.atan2(float(camera_forward[0]), float(camera_forward[2]))), 4),
                    pitch_deg=round(math.degrees(math.asin(max(-1.0, min(1.0, float(camera_forward[1]))))), 4),
                    roll_deg=0.0,
                    hfov_deg=round(hfov_deg, 4),
                    vfov_deg=round(vfov_deg, 4),
                    angle_class=angle_class,
                    shot_scale=scale,
                    subject_visibility=round(visibility, 6),
                    composition_score=round(composition, 6),
                    action_readability=round(action_readability, 6),
                    environment_context=round(environment_context, 6),
                    sampling_ratio=round(sampling, 6),
                    spherical_safety=round(safety, 6),
                    utility=round(utility, 6),
                    hazards=list(hazard["hazards"]),
                    reasons=[
                        f"angle_class={angle_class}",
                        f"relative_angle={relative_angle:.2f}deg",
                        f"hfov={hfov_deg:.2f}deg",
                        f"visibility={visibility:.3f}",
                        f"sampling={sampling:.3f}",
                    ],
                )
            )

    coarse_candidates.sort(key=lambda item: item.utility, reverse=True)
    selected: list[ViewpointSpec] = []
    seen_classes: set[str] = set()
    for candidate in coarse_candidates:
        if len(selected) >= top_k:
            break
        if candidate.angle_class in seen_classes and len(selected) < min(3, top_k):
            continue
        selected.append(candidate)
        seen_classes.add(candidate.angle_class)

    if not selected and coarse_candidates:
        selected = coarse_candidates[:top_k]

    # Refine the best candidate with a small local yaw/pitch search.
    if selected:
        best = selected[0]
        for delta_yaw in (-12.0, 12.0):
            for delta_pitch in (-8.0, 8.0):
                refined_direction = _normalize(
                    direction_from_yaw_pitch(
                        best.yaw_deg + delta_yaw,
                        best.pitch_deg + delta_pitch,
                    )
                )
                visibility = (
                    subject_visibility(
                        camera_forward=refined_direction,
                        hfov_deg=best.hfov_deg,
                        vfov_deg=best.vfov_deg,
                        subject_direction=subject_direction,
                        subject_radius_rad=radius,
                    )
                    if observations
                    else 0.0
                )
                composition, _ = composition_score(
                    camera_forward=refined_direction,
                    hfov_deg=best.hfov_deg,
                    vfov_deg=best.vfov_deg,
                    subject_direction=subject_direction,
                    subject_radius_rad=radius,
                    angle_class=best.angle_class,
                )
                utility = _utility(
                    visibility=visibility,
                    composition=composition,
                    action_readability=best.action_readability,
                    environment_context=best.environment_context,
                    quality=best.sampling_ratio * best.spherical_safety,
                    novelty=0.5,
                    edit_goal=edit_goal,
                )
                if utility > best.utility:
                    best = best.model_copy(
                        update={
                            "viewpoint_id": f"viewpoint_{event.event_id}_refined",
                            "direction_xyz": tuple(float(value) for value in refined_direction),
                            "yaw_deg": round(best.yaw_deg + delta_yaw, 4),
                            "pitch_deg": round(best.pitch_deg + delta_pitch, 4),
                            "subject_visibility": round(visibility, 6),
                            "composition_score": round(composition, 6),
                            "utility": round(utility, 6),
                        }
                    )
        selected[0] = best

    # Assign three production schemes with distinct intents.
    if selected:
        selected[0] = selected[0].model_copy(update={"scheme": "best_moment"})
    if len(selected) >= 2:
        natural = max(
            selected[1:],
            key=lambda item: (
                item.composition_score + item.subject_visibility - 0.004 * abs(item.hfov_deg - 65.0)
            ),
        )
        selected = [
            item.model_copy(update={"scheme": "natural"}) if item.viewpoint_id == natural.viewpoint_id else item
            for item in selected
        ]
    if len(selected) >= 3:
        cinematic = max(
            selected[2:],
            key=lambda item: item.environment_context + item.utility,
        )
        selected = [
            item.model_copy(update={"scheme": "cinematic"}) if item.viewpoint_id == cinematic.viewpoint_id else item
            for item in selected
        ]
    if len(event.subjects) >= 2:
        directions: list[list[float]] = []
        radii: list[float] = []
        for subject in event.subjects:
            obj = next((item for item in graph.objects if item.object_id == subject.subject_id), None)
            if obj is None:
                continue
            observations = sorted(
                (
                    observation
                    for track in obj.tracks
                    for observation in track.observations
                    if event.source_range_ns[0] <= observation.media_time_ns <= event.source_range_ns[1]
                ),
                key=lambda item: item.media_time_ns,
            )
            if not observations:
                continue
            directions.append(interpolate_direction(observations, peak_time_ns).tolist())
            radii.append(float(np.mean([observation.angular_radius_rad for observation in observations])))
        if len(directions) >= 2:
            multi = analyze_multi_subject_framing(directions, radii)
            if multi.get("strategy") == "SPLIT_PRIMARY_AND_REACTION":
                selected = [
                    item.model_copy(
                        update={
                            "reasons": [
                                *item.reasons,
                                "multi_subject_spread_exceeds_75deg: split primary and reaction shot",
                            ]
                        }
                    )
                    for item in selected
                ]
    return selected


def scene_style_match(scene_profile: SceneProfile) -> float:
    return SCENE_STYLE_MATCH.get(canonical_scene(scene_profile), 0.9)


def viewpoint_scheme_summary(viewpoints: Sequence[ViewpointSpec]) -> dict[str, str]:
    return {viewpoint.scheme: viewpoint.viewpoint_id for viewpoint in viewpoints}
