"""Frame size, perspective field of view, ERP sampling, composition and spherical rules."""

from __future__ import annotations

import math
from typing import Literal, Optional, Sequence, Tuple

import numpy as np

from uep.spatial import VirtualCamera, quaternion_conjugate, quaternion_to_matrix

ShotScale = Literal["extreme_wide", "wide", "medium_wide", "medium", "close_up", "detail"]
ViewpointType = Literal["POV", "Front", "Side", "Rear", "Follow", "Environment", "Reaction"]

# Initial horizontal field-of-view ranges in degrees for semantic camera moves.
FOV = {
    "Static": (75, 75),
    "Pan": (95, 95),
    "Zoom": (90, 75),
    "Follow": (85, 85),
    "Reveal": (85, 105),
}

# Section 1.3 & 3.2: 6 shot scales with HFOV ranges (deg, 16:9 baseline) and target subject height occupancy.
SHOT_SCALE_SPECS: dict[str, dict[str, Tuple[float, float]]] = {
    "extreme_wide": {"hfov_deg": (100.0, 120.0), "occupancy": (0.05, 0.15)},
    "wide": {"hfov_deg": (85.0, 105.0), "occupancy": (0.15, 0.35)},
    "medium_wide": {"hfov_deg": (70.0, 95.0), "occupancy": (0.30, 0.50)},
    "medium": {"hfov_deg": (55.0, 75.0), "occupancy": (0.40, 0.60)},
    "close_up": {"hfov_deg": (40.0, 60.0), "occupancy": (0.55, 0.80)},
    "detail": {"hfov_deg": (25.0, 45.0), "occupancy": (0.60, 0.90)},
}

# Section 2.3: angular speed bands (deg/s) for motion planning and critic checks.
MOTION_SPEED_BANDS_DEG_S: dict[str, Tuple[float, float]] = {
    "Static": (0.0, 3.0),
    "SlowPan": (5.0, 20.0),
    "Pan": (20.0, 45.0),
    "FastPan": (45.0, 90.0),
    "Zoom": (0.0, 10.0),
    "Reveal": (5.0, 35.0),
    "Follow": (0.0, 90.0),
}

# Section 6.3: Viewpoint Utility weights (S, C, A, E, Q, N).
VIEWPOINT_UTILITY_WEIGHTS: dict[str, float] = {
    "visibility": 0.30,
    "composition": 0.20,
    "action_readability": 0.15,
    "environment_context": 0.15,
    "quality": 0.10,
    "novelty": 0.10,
}

VIEWPOINT_GOAL_MODIFIERS: dict[str, dict[str, float]] = {
    "balanced": {},
    "coverage": {"visibility": 1.15},
    "curated": {"composition": 1.2, "quality": 1.2},
    "travel_log": {"environment_context": 1.6, "composition": 1.2},
    "sports_reel": {"action_readability": 1.5, "visibility": 1.15},
    "family_memory": {"composition": 1.25, "visibility": 1.2},
    "social_short": {"novelty": 1.4, "action_readability": 1.3},
    "pov_immersion": {"action_readability": 1.35, "environment_context": 1.25, "novelty": 1.2},
    "highlight_reel": {"action_readability": 1.3, "novelty": 1.25, "composition": 1.15},
    "event_record": {"visibility": 1.3, "environment_context": 1.2},
    "cinematic": {"composition": 1.4, "quality": 1.35, "environment_context": 1.2},
}

MAX_EDITORIAL_HFOV_DEG = 120.0
MIN_EDITORIAL_HFOV_DEG = 25.0
MIN_SAMPLING_RATIO = 1.0


def output_dimensions(aspect_ratio: str) -> tuple[int, int]:
    return (1080, 1920) if aspect_ratio == "9:16" else (1920, 1080)


def vertical_fov(horizontal_rad: float, width: int, height: int) -> float:
    return 2 * math.atan(math.tan(horizontal_rad / 2) * height / width)


def horizontal_fov_from_vertical(vertical_rad: float, width: int, height: int) -> float:
    clamped = min(math.pi - 1e-4, max(1e-4, vertical_rad))
    return 2 * math.atan(math.tan(clamped / 2) * width / height)


def _sampling_ratio(horizontal_rad: float, source: tuple[int, int], aspect_ratio: str):
    output_w, output_h = output_dimensions(aspect_ratio)
    vertical_rad = vertical_fov(horizontal_rad, output_w, output_h)
    horizontal_ratio = source[0] * math.degrees(horizontal_rad) / (360 * output_w)
    vertical_ratio = source[1] * math.degrees(vertical_rad) / (180 * output_h)
    return horizontal_ratio, vertical_ratio, vertical_rad


def sampling_hfov_floor(source: tuple[int, int], aspect_ratio: str) -> float:
    output_w, output_h = output_dimensions(aspect_ratio)
    horizontal_required = math.radians(360 * output_w / source[0])
    vertical_required = math.radians(180 * output_h / source[1])
    if vertical_required >= math.pi:
        return math.pi
    horizontal_from_vertical = 2 * math.atan(math.tan(vertical_required / 2) * output_w / output_h)
    return max(horizontal_required, horizontal_from_vertical)


def recommended_hfov_for_scale(
    scale: ShotScale,
    angular_radius_rad: float = 0.0,
    aspect_ratio: str = "16:9",
    source: tuple[int, int] | None = None,
) -> float:
    """Compute target HFOV (rad) from shot scale, subject angular size, aspect ratio and quality floor."""
    spec = SHOT_SCALE_SPECS[scale]
    low_deg, high_deg = spec["hfov_deg"]
    target_deg = 0.5 * (low_deg + high_deg)
    output_w, output_h = output_dimensions(aspect_ratio)

    if angular_radius_rad > 1e-4:
        occ_low, occ_high = spec["occupancy"]
        target_occ = 0.5 * (occ_low + occ_high)
        # Approximate vertical angular span of subject = 2 * angular_radius_rad.
        desired_vfov = min(math.radians(135.0), max(math.radians(15.0), (2.0 * angular_radius_rad) / target_occ))
        derived_deg = math.degrees(horizontal_fov_from_vertical(desired_vfov, output_w, output_h))
        # Complete-action-first: never shrink below scale minimum just for close-up aesthetics.
        target_deg = min(high_deg, max(low_deg, derived_deg))

    if source is not None:
        required_deg = math.degrees(sampling_hfov_floor(source, aspect_ratio))
        if required_deg > target_deg:
            target_deg = min(MAX_EDITORIAL_HFOV_DEG, max(target_deg, required_deg))

    return math.radians(min(MAX_EDITORIAL_HFOV_DEG, max(MIN_EDITORIAL_HFOV_DEG, target_deg)))


def fov_endpoints(
    action: str,
    source: tuple[int, int] | None,
    aspect_ratio: str,
    *,
    scale: Optional[ShotScale] = None,
    angular_radius_rad: float = 0.0,
) -> tuple[float, float]:
    if source is None and scale is None and action in ("Static", "Follow", "Reveal"):
        if action == "Reveal":
            endpoints = (70, 95) if aspect_ratio == "9:16" else (80, 110)
        else:
            endpoints = (75, 75) if aspect_ratio == "9:16" else (90, 90)
        return tuple(map(math.radians, endpoints))

    start, end = FOV[action]
    if scale is not None:
        center_deg = math.degrees(
            recommended_hfov_for_scale(scale, angular_radius_rad, aspect_ratio, source=None)
        )
        span = end - start
        start = min(MAX_EDITORIAL_HFOV_DEG, max(MIN_EDITORIAL_HFOV_DEG, center_deg - span / 2))
        end = min(MAX_EDITORIAL_HFOV_DEG, max(MIN_EDITORIAL_HFOV_DEG, center_deg + span / 2))

    if source is not None:
        # Widen both endpoints together where possible so the intended change survives.
        required = math.degrees(sampling_hfov_floor(source, aspect_ratio))
        delta = min(max(0.0, required - min(start, end)), MAX_EDITORIAL_HFOV_DEG - max(start, end))
        start += delta
        end += delta
    return math.radians(start), math.radians(end)


def _direction_to_yaw_pitch_deg(direction: Sequence[float]) -> tuple[float, float]:
    vec = np.asarray(direction, dtype=np.float64)
    norm = float(np.linalg.norm(vec))
    if norm < 1e-12:
        return 0.0, 0.0
    vec /= norm
    yaw_deg = math.degrees(math.atan2(float(vec[0]), float(vec[2])))
    pitch_deg = math.degrees(math.asin(max(-1.0, min(1.0, float(vec[1])))))
    return yaw_deg, pitch_deg


def _quaternion_roll_rad(quaternion_wxyz: Sequence[float]) -> float:
    rot = quaternion_to_matrix(quaternion_wxyz)
    # Camera right vector is rot[:, 0], up vector is rot[:, 1]; horizon roll is atan2(right.y, up.y).
    return math.atan2(float(rot[1, 0]), float(rot[1, 1]))


def assess_sampling(camera: VirtualCamera, source: tuple[int, int] | None, aspect_ratio: str) -> dict:
    if source is None:
        return {"status": "UNCHECKED", "reason": "source dimensions unavailable"}

    narrowest = min(keyframe.hfov_rad for keyframe in camera.keyframes)
    horizontal, vertical, vertical_rad = _sampling_ratio(narrowest, source, aspect_ratio)
    minimum = min(horizontal, vertical)

    # Local latitude-aware sampling estimate across keyframes (ERP horizontal density scales with 1/cos(pitch)
    # while rectilinear projection stretches corners; effective spherical pixel density drops near poles/edges).
    local_ratios = []
    max_abs_pitch_deg = 0.0
    for keyframe in camera.keyframes:
        h_r, v_r, v_fov = _sampling_ratio(keyframe.hfov_rad, source, aspect_ratio)
        rot = quaternion_to_matrix(keyframe.quaternion_wxyz)
        forward = rot[:, 2]
        _, pitch_deg = _direction_to_yaw_pitch_deg(forward)
        max_abs_pitch_deg = max(max_abs_pitch_deg, abs(pitch_deg))
        # Rectilinear edge magnification factor cos^2(hfov/2) * cos(pitch) bounds worst-case local sharpness.
        edge_cos = math.cos(min(math.radians(80.0), keyframe.hfov_rad / 2.0))
        lat_factor = max(0.25, math.cos(math.radians(abs(pitch_deg))))
        local_h = h_r * edge_cos * lat_factor
        local_v = v_r * math.cos(min(math.radians(80.0), v_fov / 2.0))
        local_ratios.append(min(local_h, local_v))

    local_min = min(local_ratios) if local_ratios else minimum
    upsampling = minimum + 1e-9 < MIN_SAMPLING_RATIO
    risk = "LOW" if minimum >= 1.0 else "MEDIUM" if minimum >= 0.75 else "HIGH"
    return {
        "status": "PASS" if not upsampling else "PASS_WITH_GAP",
        "method": "ERP_ANGULAR_EXTENT_AND_LATITUDE_ESTIMATE",
        "source_dimensions": list(source),
        "output_dimensions": list(output_dimensions(aspect_ratio)),
        "initial_viewport_hfov_deg": math.degrees(camera.keyframes[0].hfov_rad),
        "min_hfov_deg": math.degrees(narrowest),
        "min_vfov_deg": math.degrees(vertical_rad),
        "source_ifov_deg_per_pixel": [360 / source[0], 180 / source[1]],
        "min_horizontal_sampling_ratio": horizontal,
        "min_vertical_sampling_ratio": vertical,
        "min_sampling_ratio": minimum,
        "local_min_sampling_ratio": local_min,
        "max_abs_pitch_deg": max_abs_pitch_deg,
        "upsampling_required": upsampling,
        "upsampling_risk": risk,
        "recommended_output_resolution": (
            [1280, 720] if (upsampling and minimum < 0.75 and aspect_ratio == "16:9")
            else [720, 1280] if (upsampling and minimum < 0.75 and aspect_ratio == "9:16")
            else list(output_dimensions(aspect_ratio))
        ),
    }


def assess_spherical_hazards(
    direction_xyz: Sequence[float],
    angular_radius_rad: float = 0.0,
    hfov_rad: float = math.radians(85.0),
) -> dict:
    """Evaluate Section 3.4 panoramic hazards: stitch seams, zenith/nadir poles, selfie stick nadir."""
    yaw_deg, pitch_deg = _direction_to_yaw_pitch_deg(direction_xyz)
    radius_deg = math.degrees(angular_radius_rad)

    # Dual-lens stitch seams typically sit around ±90° yaw; ERP wrap seam sits at ±180°.
    dist_side_seam = abs(abs(yaw_deg) - 90.0)
    dist_wrap_seam = 180.0 - abs(yaw_deg)
    nearest_seam_deg = min(dist_side_seam, dist_wrap_seam)
    seam_margin = max(12.0, radius_deg + 8.0)
    seam_risk = max(0.0, min(1.0, (seam_margin - nearest_seam_deg) / seam_margin))

    # Zenith/nadir pole stretch risk when |pitch| > 55° (severe > 70°).
    effective_pitch = abs(pitch_deg) + radius_deg * 0.5
    pole_risk = max(0.0, min(1.0, (effective_pitch - 55.0) / 25.0))

    # Selfie stick / mount occlusion zone near nadir (pitch < -50°).
    nadir_overlap = (-pitch_deg + radius_deg * 0.5) - 50.0
    selfie_stick_risk = max(0.0, min(1.0, nadir_overlap / 30.0))

    # Wide FOV near poles amplifies rectilinear distortion.
    pole_fov_penalty = 0.15 if (pole_risk > 0.3 and math.degrees(hfov_rad) > 100.0) else 0.0
    safety = max(0.0, 1.0 - (0.45 * seam_risk + 0.40 * pole_risk + 0.30 * selfie_stick_risk + pole_fov_penalty))
    hazards = []
    if seam_risk >= 0.5:
        hazards.append("subject_near_stitch_seam")
    if pole_risk >= 0.5:
        hazards.append("subject_near_spherical_pole")
    if selfie_stick_risk >= 0.5:
        hazards.append("nadir_selfie_stick_risk")
    return {
        "yaw_deg": round(yaw_deg, 3),
        "pitch_deg": round(pitch_deg, 3),
        "nearest_seam_deg": round(nearest_seam_deg, 3),
        "seam_risk": round(seam_risk, 4),
        "pole_risk": round(pole_risk, 4),
        "selfie_stick_risk": round(selfie_stick_risk, 4),
        "spherical_safety_score": round(safety, 4),
        "hazards": hazards,
    }


def analyze_multi_subject_framing(
    directions: Sequence[Sequence[float]],
    radii: Optional[Sequence[float]] = None,
    max_shared_spread_deg: float = 75.0,
) -> dict:
    """Decide whether multiple subjects share one shot or split into primary + reaction (Section 3.4.4)."""
    if len(directions) < 2:
        center = list(directions[0]) if directions else [0.0, 0.0, 1.0]
        return {
            "subject_count": len(directions),
            "strategy": "SINGLE_SUBJECT",
            "max_spread_deg": 0.0,
            "shared_direction_xyz": center,
            "recommended_min_hfov_deg": None,
        }
    vecs = []
    for d in directions:
        arr = np.asarray(d, dtype=np.float64)
        n = float(np.linalg.norm(arr))
        vecs.append(arr / n if n > 1e-12 else np.array([0.0, 0.0, 1.0]))
    max_angle = 0.0
    for i in range(len(vecs)):
        for j in range(i + 1, len(vecs)):
            dot = max(-1.0, min(1.0, float(np.dot(vecs[i], vecs[j]))))
            max_angle = max(max_angle, math.acos(dot))
    spread_deg = math.degrees(max_angle)
    mean_vec = np.sum(vecs, axis=0)
    mean_norm = float(np.linalg.norm(mean_vec))
    shared_dir = (mean_vec / mean_norm).tolist() if mean_norm > 1e-9 else vecs[0].tolist()
    extra_margin_deg = math.degrees(max(radii)) * 2.0 if radii else 14.0
    if spread_deg <= max_shared_spread_deg:
        needed_hfov = min(MAX_EDITORIAL_HFOV_DEG, max(65.0, spread_deg + extra_margin_deg + 16.0))
        return {
            "subject_count": len(vecs),
            "strategy": "TWO_SHOT_SHARED_FRAME",
            "max_spread_deg": round(spread_deg, 3),
            "shared_direction_xyz": shared_dir,
            "recommended_min_hfov_deg": round(needed_hfov, 2),
        }
    return {
        "subject_count": len(vecs),
        "strategy": "SPLIT_PRIMARY_AND_REACTION",
        "max_spread_deg": round(spread_deg, 3),
        "shared_direction_xyz": None,
        "recommended_min_hfov_deg": None,
    }


def evaluate_composition(
    camera: VirtualCamera,
    subject_samples: Sequence[Tuple[int, Sequence[float], float]],
    *,
    scale: ShotScale = "medium_wide",
    viewpoint: Optional[ViewpointType] = None,
    aspect_ratio: str = "16:9",
) -> dict:
    """Compute objective composition metrics aligned with Section 3.3 and Section 7.6."""
    output_w, output_h = output_dimensions(aspect_ratio)
    occ_low, occ_high = SHOT_SCALE_SPECS[scale]["occupancy"]
    occ_target = 0.5 * (occ_low + occ_high)
    center_preferred = viewpoint in ("POV", "Front", "Environment")

    anchor_errors = []
    occupancies = []
    headrooms = []
    edge_margins = []
    horizon_errors_deg = []
    hazard_scores = []
    hazards_seen: set[str] = set()

    for media_time_ns, direction_xyz, angular_radius_rad in subject_samples:
        pose = camera.at(media_time_ns)
        hfov = pose.hfov_rad
        vfov = vertical_fov(hfov, output_w, output_h)
        horizon_errors_deg.append(abs(math.degrees(_quaternion_roll_rad(pose.quaternion_wxyz))))
        hazard = assess_spherical_hazards(direction_xyz, angular_radius_rad, hfov)
        hazard_scores.append(hazard["spherical_safety_score"])
        hazards_seen.update(hazard["hazards"])

        inv_rot = quaternion_to_matrix(quaternion_conjugate(pose.quaternion_wxyz))
        vec = np.asarray(direction_xyz, dtype=np.float64)
        vec /= max(1e-12, float(np.linalg.norm(vec)))
        cam = inv_rot @ vec
        if cam[2] <= 1e-6:
            anchor_errors.append(1.0)
            occupancies.append(0.0)
            headrooms.append(0.0)
            edge_margins.append(-1.0)
            continue
        tan_h = math.tan(hfov / 2.0)
        tan_v = math.tan(vfov / 2.0)
        u = float(cam[0] / (cam[2] * tan_h))  # [-1, 1] left..right
        v = float(cam[1] / (cam[2] * tan_v))  # [-1, 1] bottom..top
        # Target vertical anchor slightly above or near center (rule of thirds upper band for people/action).
        target_v = 0.0 if center_preferred else 0.08
        target_u = 0.0 if center_preferred else (math.copysign(0.22, u) if abs(u) > 0.05 else 0.0)
        anchor_err = min(1.0, math.hypot(u - target_u, v - target_v) / math.sqrt(2.0))
        anchor_errors.append(anchor_err)

        half_h_norm = math.tan(angular_radius_rad) / tan_v if angular_radius_rad > 0 else 0.15
        occ = min(1.0, max(0.0, half_h_norm))
        occupancies.append(occ)
        top_edge = v + half_h_norm
        bottom_edge = v - half_h_norm
        left_edge = u - (math.tan(angular_radius_rad) / tan_h if angular_radius_rad > 0 else 0.1)
        right_edge = u + (math.tan(angular_radius_rad) / tan_h if angular_radius_rad > 0 else 0.1)
        headroom = max(0.0, (1.0 - top_edge) * 0.5)
        headrooms.append(headroom)
        min_margin = min(1.0 - top_edge, bottom_edge + 1.0, 1.0 - right_edge, left_edge + 1.0) * 0.5
        edge_margins.append(min_margin)

    if not subject_samples:
        horizon_err = max(
            (abs(math.degrees(_quaternion_roll_rad(kf.quaternion_wxyz))) for kf in camera.keyframes),
            default=0.0,
        )
        return {
            "schema": "org.ovolab.vidovo.composition-qa/1",
            "status": "PASS" if horizon_err <= 2.0 else "PASS_WITH_GAP",
            "anchor_error": 0.0,
            "subject_occupancy": None,
            "scale_match_score": 0.8,
            "headroom_ratio": None,
            "min_edge_margin": None,
            "horizon_error_deg": round(horizon_err, 4),
            "spherical_safety_score": 1.0,
            "spherical_hazards": [],
            "composition_score": round(max(0.0, 0.85 - horizon_err * 0.05), 4),
        }

    mean_anchor_err = float(np.mean(anchor_errors))
    mean_occ = float(np.mean(occupancies))
    mean_headroom = float(np.mean(headrooms))
    min_margin = float(min(edge_margins))
    max_horizon = float(max(horizon_errors_deg))
    min_spherical_safety = float(min(hazard_scores))

    # Score occupancy match against target scale band.
    if occ_low <= mean_occ <= occ_high:
        scale_match = 1.0
    else:
        dist = min(abs(mean_occ - occ_low), abs(mean_occ - occ_high))
        scale_match = max(0.0, 1.0 - dist / max(0.25, occ_target))

    # Headroom target: 5%..12% (0.05..0.12). Soft penalty outside.
    if 0.05 <= mean_headroom <= 0.16:
        headroom_score = 1.0
    else:
        headroom_score = max(0.0, 1.0 - min(abs(mean_headroom - 0.05), abs(mean_headroom - 0.16)) * 3.0)

    margin_score = 1.0 if min_margin >= 0.04 else max(0.0, (min_margin + 0.15) / 0.19)
    horizon_score = max(0.0, 1.0 - max_horizon / 10.0)
    anchor_score = max(0.0, 1.0 - mean_anchor_err)

    comp_score = (
        0.28 * anchor_score
        + 0.22 * scale_match
        + 0.15 * headroom_score
        + 0.15 * margin_score
        + 0.10 * horizon_score
        + 0.10 * min_spherical_safety
    )
    issues = []
    if max_horizon > 3.0:
        issues.append(f"horizon_error {max_horizon:.2f} deg exceeds 3.0 deg")
    if min_margin < 0.0:
        issues.append("subject_edge_clipped")
    if min_spherical_safety < 0.5:
        issues.extend(sorted(hazards_seen))
    return {
        "schema": "org.ovolab.vidovo.composition-qa/1",
        "status": "PASS" if not issues else "PASS_WITH_GAP",
        "anchor_error": round(mean_anchor_err, 4),
        "subject_occupancy": round(mean_occ, 4),
        "target_occupancy_band": [occ_low, occ_high],
        "scale_match_score": round(scale_match, 4),
        "headroom_ratio": round(mean_headroom, 4),
        "min_edge_margin": round(min_margin, 4),
        "horizon_error_deg": round(max_horizon, 4),
        "spherical_safety_score": round(min_spherical_safety, 4),
        "spherical_hazards": sorted(hazards_seen),
        "issues": issues,
        "composition_score": round(max(0.0, min(1.0, comp_score)), 4),
    }


def compute_viewpoint_utility(
    *,
    visibility: float,
    composition: float,
    action_readability: float,
    environment_context: float,
    quality: float,
    novelty: float,
    edit_goal: str = "balanced",
) -> dict:
    """Compute Section 6.3 Viewpoint Utility V = 0.30S + 0.20C + 0.15A + 0.15E + 0.10Q + 0.10N."""
    components = {
        "visibility": max(0.0, min(1.0, visibility)),
        "composition": max(0.0, min(1.0, composition)),
        "action_readability": max(0.0, min(1.0, action_readability)),
        "environment_context": max(0.0, min(1.0, environment_context)),
        "quality": max(0.0, min(1.0, quality)),
        "novelty": max(0.0, min(1.0, novelty)),
    }
    modifiers = VIEWPOINT_GOAL_MODIFIERS.get(edit_goal, {})
    weights = {
        key: base * modifiers.get(key, 1.0)
        for key, base in VIEWPOINT_UTILITY_WEIGHTS.items()
    }
    total = sum(weights.values())
    normalized = {key: value / total for key, value in weights.items()}
    utility = sum(components[key] * normalized[key] for key in components)
    return {
        "utility": round(utility, 6),
        "components": {key: round(value, 4) for key, value in components.items()},
        "weights": {key: round(value, 4) for key, value in normalized.items()},
        "edit_goal": edit_goal,
    }
