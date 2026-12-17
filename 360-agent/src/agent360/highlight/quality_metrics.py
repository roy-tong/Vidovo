"""VID-02 / v1.15 (FIX-004, FIX-005, FIX-006): Independent panoramic quality & highlight-value metrics.

Schema: ``vidovo.panoramic-quality/1``.
Separates:
- Candidate Recall (1-to-1 temporal IoU against reference segments)
- Framing (FOV comfort, horizon stability, verified composition — NEVER inflating missing
  subject evidence to a fake 0.85 score; missing evidence stays UNCHECKED)
- Camera Smoothness (quaternion SLERP angular velocity, jerk, hemisphere continuity)
- Subject Visibility (true rectangular pinhole frustum projection with aspect ratio 16:9 / 9:16 / 1:1,
  roll awareness, angular-radius edge coverage, SLERP interpolation between sparse keyframes,
  +/-180 deg seam stability, and occlusion handling)
- Dynamic Intensity (renamed from Excitement Score so motion/saliency/pacing intensity is NOT
  conflated with overall highlight value; paired with 6-dimension Highlight Value scoring so calm
  scenic, emotional, and dialogue moments are not systematically undervalued)
"""

from __future__ import annotations

import math
from typing import Any, Optional, Sequence

from agent360.highlight.quality_geometry import (
    PANORAMIC_QUALITY_SCHEMA,
    SCENE_VALUE_WEIGHT_PROFILES,
    SIX_DIM_HIGHLIGHT_KEYS,
    _aggregate_verdict,
    _camera_basis,
    _clamp01,
    _cross,
    _euler_to_quat,
    _extract_segment_bounds,
    _get,
    _norm3,
    _parse_aspect_ratio,
    _quat_to_euler_deg,
    _slerp_quat,
    _temporal_iou,
    _yaw_pitch_to_dir,
    candidate_recall,
    project_direction_to_viewport,
)


def _parse_keyframe(kf: Any, index: int) -> dict[str, Any]:
    t_ns = _get(kf, "media_time_ns", _get(kf, "time_ns"))
    time_s = float(t_ns) / 1e9 if t_ns is not None else float(_get(kf, "time_s", _get(kf, "t", float(index))))
    quat = _get(kf, "quaternion_wxyz")
    if quat is not None and len(quat) == 4:
        q_raw = tuple(float(c) for c in quat)
        norm = math.hypot(*q_raw) or 1.0
        q_unit = tuple(c / norm for c in q_raw)
        yaw_deg, pitch_deg, roll_deg = _quat_to_euler_deg(q_unit)
    else:
        yaw_deg, pitch_deg, roll_deg = (
            float(_get(kf, "yaw_deg", 0.0)),
            float(_get(kf, "pitch_deg", 0.0)),
            float(_get(kf, "roll_deg", 0.0)),
        )
        q_unit = _euler_to_quat(yaw_deg, pitch_deg, roll_deg)

    hfov_deg = _get(kf, "hfov_deg", _get(kf, "fov_deg"))
    if hfov_deg is None:
        hfov_rad = _get(kf, "hfov_rad")
        hfov_deg = math.degrees(float(hfov_rad)) if hfov_rad is not None else 90.0
    return {
        "time_s": time_s,
        "quat": q_unit,
        "yaw_deg": yaw_deg,
        "pitch_deg": pitch_deg,
        "roll_deg": roll_deg,
        "hfov_deg": float(hfov_deg),
        "subject_offset_xy": _get(kf, "subject_offset_xy"),
        "edge_clipped": bool(_get(kf, "edge_clipped", False)),
    }


def _interpolate_keyframe(kfs: Sequence[dict[str, Any]], time_s: float) -> dict[str, Any]:
    """SLERP-interpolate camera orientation & FOV at arbitrary timestamp between sparse keyframes."""
    if len(kfs) == 1 or time_s <= kfs[0]["time_s"]:
        return kfs[0]
    if time_s >= kfs[-1]["time_s"]:
        return kfs[-1]
    for prev_kf, next_kf in zip(kfs, kfs[1:]):
        if prev_kf["time_s"] <= time_s <= next_kf["time_s"]:
            span = max(1e-9, next_kf["time_s"] - prev_kf["time_s"])
            t = (time_s - prev_kf["time_s"]) / span
            q = _slerp_quat(prev_kf["quat"], next_kf["quat"], t)
            yaw_deg, pitch_deg, roll_deg = _quat_to_euler_deg(q)
            hfov_deg = prev_kf["hfov_deg"] + t * (next_kf["hfov_deg"] - prev_kf["hfov_deg"])
            return {
                "time_s": time_s,
                "quat": q,
                "yaw_deg": yaw_deg,
                "pitch_deg": pitch_deg,
                "roll_deg": roll_deg,
                "hfov_deg": hfov_deg,
            }
    return kfs[-1]


def _extract_observations(tracks: Sequence[Any]) -> list[dict[str, Any]]:
    obs_list: list[dict[str, Any]] = []
    for item in tracks:
        nested = _get(item, "observations")
        raw_obs = nested if isinstance(nested, Sequence) and not isinstance(nested, (str, bytes)) else [item]
        for idx, ob in enumerate(raw_obs):
            t_ns = _get(ob, "media_time_ns", _get(ob, "time_ns"))
            time_s = float(t_ns) / 1e9 if t_ns is not None else float(_get(ob, "time_s", _get(ob, "t", idx)))
            direction = _get(ob, "direction_xyz")
            if isinstance(direction, (tuple, list)) and len(direction) == 3:
                dx, dy, dz = _norm3((float(direction[0]), float(direction[1]), float(direction[2])))
                yaw_deg = math.degrees(math.atan2(dx, dz))
                pitch_deg = math.degrees(math.asin(max(-1.0, min(1.0, dy))))
            else:
                yaw_deg, pitch_deg = float(_get(ob, "yaw_deg", 0.0)), float(_get(ob, "pitch_deg", 0.0))
                dx, dy, dz = _yaw_pitch_to_dir(yaw_deg, pitch_deg)
            status = str(_get(ob, "status", "OBSERVED")).upper()
            occluded = status in ("OCCLUDED", "MISSING", "DROPPED") or (_get(ob, "visible") is False)
            ang_rad = float(_get(ob, "angular_radius_rad", 0.0) or 0.0)
            obs_list.append(
                {
                    "time_s": time_s,
                    "dir": (dx, dy, dz),
                    "yaw_deg": yaw_deg,
                    "pitch_deg": pitch_deg,
                    "occluded": occluded,
                    "angular_radius_rad": ang_rad,
                }
            )
    return sorted(obs_list, key=lambda x: x["time_s"])


def _framing_detail(
    keyframes: Sequence[Any],
    *,
    tracks: Optional[Sequence[Any]] = None,
    aspect_ratio: str | float = "16:9",
) -> tuple[float, dict[str, Any]]:
    """FIX-004: Honest framing evaluation — never fabricates 0.85 when subject evidence is absent."""
    if not keyframes:
        return 0.0, {
            "keyframe_count": 0,
            "composition_status": "UNCHECKED",
            "subject_evidence_present": False,
            "reason": "no keyframes",
        }
    parsed = sorted((_parse_keyframe(kf, i) for i, kf in enumerate(keyframes)), key=lambda x: x["time_s"])
    obs = _extract_observations(tracks) if tracks else []
    fov_scores: list[float] = []
    horizon_scores: list[float] = []
    comp_scores: list[float] = []
    clipped_count = 0
    evidence_sources: set[str] = set()

    for kf in parsed:
        fov = kf["hfov_deg"]
        fov_s = (
            1.0
            if 45.0 <= fov <= 110.0
            else _clamp01(1.0 - (45.0 - fov) / 30.0 if fov < 45.0 else 1.0 - (fov - 110.0) / 40.0)
        )
        fov_scores.append(fov_s)
        roll_pen = max(0.0, abs(kf["roll_deg"]) - 3.0) / 25.0
        pitch_pen = max(0.0, abs(kf["pitch_deg"]) - 35.0) / 50.0
        horizon_scores.append(_clamp01(1.0 - 0.65 * roll_pen - 0.35 * pitch_pen))

        offset, clipped = kf["subject_offset_xy"], kf["edge_clipped"]
        if isinstance(offset, (tuple, list)) and len(offset) >= 2:
            dx, dy = abs(float(offset[0])), abs(float(offset[1]))
            dist_thirds = min(math.hypot(dx, dy), math.hypot(dx - 0.33, dy - 0.33))
            comp_s = _clamp01(1.0 - max(0.0, dist_thirds - 0.18) / 0.65)
            clipped = clipped or dx > 0.85 or dy > 0.85
            comp_scores.append(comp_s)
            clipped_count += int(clipped)
            evidence_sources.add("keyframe_offset")
        elif obs:
            nearest = min(obs, key=lambda o: abs(o["time_s"] - kf["time_s"]))
            if abs(nearest["time_s"] - kf["time_s"]) <= 1.5 and not nearest["occluded"]:
                proj = project_direction_to_viewport(
                    nearest["dir"],
                    yaw_deg=kf["yaw_deg"],
                    pitch_deg=kf["pitch_deg"],
                    roll_deg=kf["roll_deg"],
                    hfov_deg=kf["hfov_deg"],
                    aspect_ratio=aspect_ratio,
                    angular_radius_rad=nearest["angular_radius_rad"],
                )
                if proj["in_front"] and proj["ndc_x"] is not None and proj["ndc_y"] is not None:
                    dx, dy = abs(proj["ndc_x"]), abs(proj["ndc_y"])
                    dist_thirds = min(math.hypot(dx, dy), math.hypot(dx - 0.33, dy - 0.33))
                    comp_s = _clamp01((1.0 - max(0.0, dist_thirds - 0.18) / 0.65) * proj["coverage_ratio"])
                    clipped = clipped or bool(proj["edge_clipped"])
                else:
                    comp_s = 0.0
                    clipped = True
                comp_scores.append(comp_s)
                clipped_count += int(clipped)
                evidence_sources.add("projected_tracks")
        elif clipped:
            # Explicit edge clipping flag is negative evidence even without offset coordinates
            comp_scores.append(0.15)
            clipped_count += 1
            evidence_sources.add("edge_clipped_flag")

    mean_fov = sum(fov_scores) / len(fov_scores)
    mean_horizon = sum(horizon_scores) / len(horizon_scores)

    if comp_scores:
        mean_comp: Optional[float] = sum(comp_scores) / len(comp_scores)
        clip_ratio = clipped_count / len(comp_scores)
        score = _clamp01(
            0.28 * mean_fov
            + 0.32 * mean_horizon
            + 0.22 * mean_comp
            + 0.18 * _clamp01(1.0 - 0.85 * clip_ratio)
        )
        comp_status = "CHECKED"
        subject_evidence = True
    else:
        # FIX-004: Missing subject evidence MUST NOT be inflated to 0.85.
        # Report verified technical framing (FOV + horizon) capped conservatively,
        # and mark composition_status = UNCHECKED so callers never mistake it for verified framing.
        mean_comp = None
        clip_ratio = 0.0
        score = _clamp01(0.47 * mean_fov + 0.53 * mean_horizon) * 0.78
        comp_status = "UNCHECKED"
        subject_evidence = False

    return round(score, 4), {
        "keyframe_count": len(parsed),
        "fov_comfort_score": round(mean_fov, 4),
        "horizon_stability_score": round(mean_horizon, 4),
        "composition_score": round(mean_comp, 4) if mean_comp is not None else None,
        "composition_status": comp_status,
        "subject_evidence_present": subject_evidence,
        "evidence_sources": sorted(evidence_sources),
        "edge_clipped_ratio": round(clip_ratio, 4),
    }


def framing_score(
    keyframes: Sequence[Any],
    *,
    tracks: Optional[Sequence[Any]] = None,
    aspect_ratio: str | float = "16:9",
) -> float:
    """Evaluate FOV comfort, horizon roll/pitch stability, and verified composition."""
    return _framing_detail(keyframes, tracks=tracks, aspect_ratio=aspect_ratio)[0]


def _smoothness_detail(keyframes: Sequence[Any]) -> tuple[float, dict[str, Any]]:
    if not keyframes:
        return 0.0, {"keyframe_count": 0, "reason": "no keyframes"}
    parsed = sorted((_parse_keyframe(kf, i) for i, kf in enumerate(keyframes)), key=lambda x: x["time_s"])
    if len(parsed) == 1:
        return 1.0, {
            "keyframe_count": 1,
            "mean_angular_vel_deg_s": 0.0,
            "max_angular_vel_deg_s": 0.0,
            "mean_angular_jerk_deg_s3": 0.0,
            "hemisphere_flips": 0,
        }

    velocities: list[float] = []
    dts: list[float] = []
    hemisphere_flips = 0
    prev_q = parsed[0]["quat"]
    for idx in range(1, len(parsed)):
        dt = max(1e-3, parsed[idx]["time_s"] - parsed[idx - 1]["time_s"])
        curr_q = parsed[idx]["quat"]
        raw_dot = sum(a * b for a, b in zip(prev_q, curr_q))
        if raw_dot < 0.0:
            hemisphere_flips += 1
            curr_q = tuple(-c for c in curr_q)
            raw_dot = -raw_dot
        velocities.append(math.degrees(2.0 * math.acos(max(-1.0, min(1.0, raw_dot)))) / dt)
        dts.append(dt)
        prev_q = curr_q

    accels = [abs(velocities[i] - velocities[i - 1]) / max(1e-3, 0.5 * (dts[i] + dts[i - 1])) for i in range(1, len(velocities))]
    jerks = [abs(accels[i] - accels[i - 1]) / max(1e-3, dts[i + 1]) for i in range(1, len(accels))]
    mean_vel, max_vel = sum(velocities) / len(velocities), max(velocities)
    mean_jerk = sum(jerks) / len(jerks) if jerks else 0.0

    vel_s = _clamp01(1.0 - max(0.0, mean_vel - 45.0) / 160.0)
    peak_s = _clamp01(1.0 - max(0.0, max_vel - 90.0) / 240.0)
    jerk_s = _clamp01(1.0 - max(0.0, mean_jerk - 120.0) / 600.0)
    score = _clamp01(0.40 * vel_s + 0.30 * peak_s + 0.30 * jerk_s - min(0.15, 0.03 * hemisphere_flips))
    return round(score, 4), {
        "keyframe_count": len(parsed),
        "mean_angular_vel_deg_s": round(mean_vel, 3),
        "max_angular_vel_deg_s": round(max_vel, 3),
        "mean_angular_jerk_deg_s3": round(mean_jerk, 3),
        "hemisphere_flips": hemisphere_flips,
    }


def camera_smoothness(keyframes: Sequence[Any]) -> float:
    """Evaluate angular velocity, angular jerk and quaternion continuity across keyframes."""
    return _smoothness_detail(keyframes)[0]


def _visibility_detail(
    tracks: Sequence[Any],
    keyframes: Sequence[Any],
    *,
    aspect_ratio: str | float = "16:9",
) -> tuple[float, dict[str, Any]]:
    """FIX-005: True rectangular frustum & SLERP-interpolated subject visibility + coverage."""
    obs = _extract_observations(tracks)
    if not obs or not keyframes:
        return 0.0, {
            "observation_count": len(obs),
            "keyframe_count": len(keyframes),
            "aspect_ratio": str(aspect_ratio),
            "visibility_status": "UNCHECKED",
        }
    kfs = sorted((_parse_keyframe(kf, i) for i, kf in enumerate(keyframes)), key=lambda x: x["time_s"])

    in_frustum_count = 0
    dropout_count = 0
    edge_clipped_count = 0
    seam_crossings = 0
    seam_stable = 0
    coverages: list[float] = []
    prev_yaw: Optional[float] = None

    for ob in obs:
        kf = _interpolate_keyframe(kfs, ob["time_s"])
        if ob["occluded"]:
            is_visible = False
            cov = 0.0
            edge_clipped = False
        else:
            proj = project_direction_to_viewport(
                ob["dir"],
                yaw_deg=kf["yaw_deg"],
                pitch_deg=kf["pitch_deg"],
                roll_deg=kf["roll_deg"],
                hfov_deg=kf["hfov_deg"],
                aspect_ratio=aspect_ratio,
                angular_radius_rad=ob["angular_radius_rad"],
            )
            is_visible = bool(proj["in_frustum"])
            cov = float(proj["coverage_ratio"])
            edge_clipped = bool(proj["edge_clipped"]) and proj["in_front"]

        in_frustum_count += int(is_visible)
        dropout_count += int(not is_visible)
        edge_clipped_count += int(edge_clipped)
        coverages.append(cov)
        if prev_yaw is not None and abs(ob["yaw_deg"] - prev_yaw) > 180.0:
            seam_crossings += 1
            seam_stable += int(is_visible)
        prev_yaw = ob["yaw_deg"]

    in_fov_ratio = in_frustum_count / len(obs)
    dropout_ratio = dropout_count / len(obs)
    mean_coverage = sum(coverages) / len(coverages)
    edge_clip_ratio = edge_clipped_count / len(obs)
    seam_stability = (seam_stable / seam_crossings) if seam_crossings > 0 else 1.0
    seam_contrib = seam_stability if seam_crossings > 0 else in_fov_ratio
    score = _clamp01(
        0.45 * in_fov_ratio
        + 0.25 * mean_coverage
        + 0.20 * seam_contrib
        + 0.10 * (in_fov_ratio * (1.0 - edge_clip_ratio))
    )
    return round(score, 4), {
        "observation_count": len(obs),
        "aspect_ratio": str(aspect_ratio),
        "visibility_status": "CHECKED",
        "in_fov_ratio": round(in_fov_ratio, 4),
        "mean_subject_coverage": round(mean_coverage, 4),
        "edge_clipped_ratio": round(edge_clip_ratio, 4),
        "dropout_ratio": round(dropout_ratio, 4),
        "seam_crossing_count": seam_crossings,
        "seam_crossing_stability": round(seam_stability, 4),
    }


def subject_visibility(
    tracks: Sequence[Any],
    keyframes: Sequence[Any],
    *,
    aspect_ratio: str | float = "16:9",
) -> float:
    """Evaluate rectangular-frustum subject visibility, coverage, and +/-180 deg seam stability."""
    return _visibility_detail(tracks, keyframes, aspect_ratio=aspect_ratio)[0]


def _dynamic_intensity_detail(segments: Sequence[Any]) -> tuple[float, dict[str, Any]]:
    """FIX-006: Measure dynamic intensity (motion, saliency delta, pacing contrast) — NOT overall highlight worthiness."""
    if not segments:
        return 0.0, {"segment_count": 0}
    motions, saliencies, durations_s = [], [], []
    for idx, seg in enumerate(segments):
        motions.append(_clamp01(float(_get(seg, "motion_energy", _get(seg, "motion", 0.5)))))
        saliencies.append(_clamp01(float(_get(seg, "saliency_delta", _get(seg, "saliency", 0.5)))))
        try:
            _, s_ns, e_ns = _extract_segment_bounds(seg, f"seg_{idx}")
            durations_s.append(max(0.05, (e_ns - s_ns) / 1e9))
        except ValueError:
            dur = _get(seg, "duration_s")
            durations_s.append(max(0.05, float(dur)) if dur is not None else 3.0)

    mean_motion, mean_saliency = sum(motions) / len(motions), sum(saliencies) / len(saliencies)
    if len(durations_s) >= 2:
        mean_dur = sum(durations_s) / len(durations_s)
        cv = math.sqrt(sum((d - mean_dur) ** 2 for d in durations_s) / len(durations_s)) / max(mean_dur, 1e-6)
        pacing_contrast = _clamp01(1.0 - abs(cv - 0.35) / 0.55)
    else:
        pacing_contrast = 0.70
    score = _clamp01(0.45 * mean_motion + 0.35 * mean_saliency + 0.20 * pacing_contrast)
    return round(score, 4), {
        "segment_count": len(segments),
        "mean_motion_energy": round(mean_motion, 4),
        "mean_saliency_delta": round(mean_saliency, 4),
        "pacing_contrast": round(pacing_contrast, 4),
        "note": "Dynamic intensity is a motion/pacing feature only; calm high-value moments are scored via six_dimension_highlight_value.",
    }


def dynamic_intensity_score(segments: Sequence[Any]) -> float:
    """FIX-006: Evaluate motion energy, saliency delta, and pacing contrast (feature, not highlight value)."""
    return _dynamic_intensity_detail(segments)[0]


def excitement_score(segments: Sequence[Any]) -> float:
    """Backward-compatible alias for ``dynamic_intensity_score`` (deprecated name)."""
    return dynamic_intensity_score(segments)


def six_dimension_highlight_value(
    segment: Any,
    *,
    scene_profile: str = "default",
    custom_weights: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """FIX-006: Evaluate a segment across 6 independent highlight value dimensions [0, 1].

    Static high-value events (quiet sunset, child smiling, calm landscape reveal, key quote)
    receive high value from visual / emotion / information / personal dimensions regardless of
    low motion energy.
    """
    raw_dims = _get(segment, "six_dim_value")
    dims: dict[str, float] = {}
    for key in SIX_DIM_HIGHLIGHT_KEYS:
        val = None
        if isinstance(raw_dims, dict) and key in raw_dims:
            val = raw_dims[key]
        else:
            val = _get(segment, key)
        if val is not None:
            fval = float(val)
            dims[key] = _clamp01(fval / 100.0 if fval > 1.0 else fval)

    # Infer missing dimensions honestly from explicit semantic categories / cues if present
    cats = {str(c).lower() for c in (_get(segment, "categories") or ())}
    has_dialogue = bool(_get(segment, "has_dialogue", False) or _get(segment, "utterance_text"))
    motion = float(_get(segment, "motion_energy", _get(segment, "motion", 0.0)) or 0.0)
    if "action_value" not in dims:
        dims["action_value"] = _clamp01(max(motion, 0.78 if "action" in cats else 0.2))
    if "visual_value" not in dims:
        dims["visual_value"] = 0.85 if ({"visual", "scenery", "spatial", "discovery"} & cats) else 0.45
    if "emotion_value" not in dims:
        dims["emotion_value"] = 0.86 if ({"emotion", "interaction", "reaction", "memory"} & cats) else 0.35
    if "information_value" not in dims:
        dims["information_value"] = 0.88 if (has_dialogue or {"dialogue", "knowledge"} & cats) else 0.25
    if "event_value" not in dims:
        dims["event_value"] = 0.84 if ({"achievement", "surprise", "narrative", "discovery"} & cats) else max(0.40, dims["action_value"])
    if "personal_value" not in dims:
        dims["personal_value"] = 0.85 if ({"memory", "family"} & cats or _get(segment, "personal_subjects")) else 0.35

    weights = dict(SCENE_VALUE_WEIGHT_PROFILES.get(scene_profile, SCENE_VALUE_WEIGHT_PROFILES["default"]))
    if custom_weights:
        for k, v in custom_weights.items():
            if k in SIX_DIM_HIGHLIGHT_KEYS:
                weights[k] = max(0.0, float(v))

    # Combine weighted mean AND peak-dimension prominence so a standout static dimension
    # (e.g., visual=0.95 sunset or emotion=0.95 smile) is never drowned out by low motion!
    total_w = sum(weights.values()) or 1.0
    weighted_avg = sum(dims[k] * weights[k] for k in SIX_DIM_HIGHLIGHT_KEYS) / total_w
    weighted_peak = max((dims[k] * (weights[k] / max(weights.values() or [1.0]))) for k in SIX_DIM_HIGHLIGHT_KEYS)
    overall = _clamp01(0.55 * weighted_avg + 0.45 * weighted_peak)
    dominant_dim = max(SIX_DIM_HIGHLIGHT_KEYS, key=lambda k: dims[k] * weights[k])
    return {
        "highlight_value": round(overall, 4),
        "dominant_dimension": dominant_dim,
        "dimensions": {k: round(dims[k], 4) for k in SIX_DIM_HIGHLIGHT_KEYS},
        "weights": weights,
        "scene_profile": scene_profile,
    }


def evaluate_panoramic_quality(
    predicted_segments: Sequence[Any],
    keyframes: Sequence[Any],
    tracks: Sequence[Any],
    *,
    reference_segments: Optional[Sequence[Any]] = None,
    iou_threshold: float = 0.5,
    aspect_ratio: str | float = "16:9",
    scene_profile: str = "default",
) -> dict[str, Any]:
    """Run independent panoramic quality metrics with honest UNCHECKED reporting and 6-dim highlight value."""
    framing, framing_diag = _framing_detail(keyframes, tracks=tracks, aspect_ratio=aspect_ratio)
    smoothness, smooth_diag = _smoothness_detail(keyframes)
    visibility, vis_diag = _visibility_detail(tracks, keyframes, aspect_ratio=aspect_ratio)
    dyn_intensity, dyn_diag = _dynamic_intensity_detail(predicted_segments)
    hl_values = [
        six_dimension_highlight_value(seg, scene_profile=scene_profile)["highlight_value"]
        for seg in predicted_segments
    ]
    mean_hl_value = round(sum(hl_values) / len(hl_values), 4) if hl_values else 0.0

    recall_report: Optional[dict[str, Any]] = None
    findings: list[dict[str, str]] = []
    errors = unchecked = warnings = 0

    if reference_segments is None:
        unchecked += 1
        findings.append(
            {
                "severity": "unchecked",
                "code": "reference_segments_missing",
                "message": "reference_segments not supplied; candidate_recall stays UNCHECKED",
            }
        )
    else:
        recall_report = candidate_recall(predicted_segments, reference_segments, iou_threshold=iou_threshold)
        if recall_report["recall"] < 0.50:
            errors += 1
            findings.append(
                {
                    "severity": "error",
                    "code": "low_candidate_recall",
                    "message": f"candidate recall {recall_report['recall']:.2f} < 0.50",
                }
            )
        elif recall_report["recall"] < 0.80:
            warnings += 1
            findings.append(
                {
                    "severity": "warning",
                    "code": "moderate_candidate_recall",
                    "message": f"candidate recall {recall_report['recall']:.2f} < 0.80",
                }
            )

    if not framing_diag.get("subject_evidence_present", False):
        unchecked += 1
        findings.append(
            {
                "severity": "unchecked",
                "code": "subject_position_evidence_missing",
                "message": "no subject_offset_xy or track observations provided; composition stays UNCHECKED",
            }
        )

    if vis_diag.get("visibility_status") == "UNCHECKED":
        unchecked += 1
        findings.append(
            {
                "severity": "unchecked",
                "code": "subject_tracks_missing",
                "message": "tracks or keyframes missing; subject_visibility stays UNCHECKED",
            }
        )
    else:
        if visibility < 0.50:
            errors += 1
            findings.append(
                {
                    "severity": "error",
                    "code": "low_subject_visibility",
                    "message": f"subject_visibility {visibility:.3f} < 0.50",
                }
            )
        elif visibility < 0.75:
            warnings += 1
            findings.append(
                {
                    "severity": "warning",
                    "code": "gap_subject_visibility",
                    "message": f"subject_visibility {visibility:.3f} < 0.75",
                }
            )

    for name, value, warn_t, err_t in (
        ("framing_score", framing, 0.70, 0.45),
        ("camera_smoothness", smoothness, 0.70, 0.45),
    ):
        if value < err_t:
            errors += 1
            findings.append({"severity": "error", "code": f"low_{name}", "message": f"{name} {value:.3f} < {err_t:.2f}"})
        elif value < warn_t:
            warnings += 1
            findings.append({"severity": "warning", "code": f"gap_{name}", "message": f"{name} {value:.3f} < {warn_t:.2f}"})

    # FIX-006: Evaluate semantic highlight_value rather than failing calm scenes on low dynamic_intensity
    effective_value = max(dyn_intensity, mean_hl_value)
    if effective_value < 0.25:
        errors += 1
        findings.append(
            {
                "severity": "error",
                "code": "low_highlight_value",
                "message": f"effective highlight value {effective_value:.3f} < 0.25",
            }
        )
    elif effective_value < 0.50:
        warnings += 1
        findings.append(
            {
                "severity": "warning",
                "code": "gap_highlight_value",
                "message": f"effective highlight value {effective_value:.3f} < 0.50",
            }
        )

    overall_cine = round(0.28 * framing + 0.28 * smoothness + 0.26 * visibility + 0.18 * effective_value, 4)
    verdict, check_verdict = _aggregate_verdict(errors=errors, unchecked=unchecked, warnings=warnings)
    return {
        "schema": PANORAMIC_QUALITY_SCHEMA,
        "verdict": verdict,
        "check_verdict": check_verdict,
        "evaluation_layers": {
            "technical_quality": "AUTOMATABLE",
            "geometric_quality": "AUTOMATABLE",
            "semantic_correctness": "PARTIAL_REQUIRES_REFERENCE",
            "cinematography_aesthetics": "UNCHECKED_REQUIRES_CRITIC_OR_MOS",
            "user_preference": "UNCHECKED_REQUIRES_HUMAN_ACCEPTANCE",
        },
        "scores": {
            "candidate_recall": recall_report["recall"] if recall_report is not None else None,
            "candidate_precision": recall_report["precision"] if recall_report is not None else None,
            "candidate_f1": recall_report["f1"] if recall_report is not None else None,
            "framing_score": framing,
            "camera_smoothness": smoothness,
            "subject_visibility": visibility if vis_diag.get("visibility_status") == "CHECKED" else None,
            "dynamic_intensity": dyn_intensity,
            "excitement_score": dyn_intensity,
            "highlight_value": mean_hl_value,
            "overall_cinematography_score": overall_cine,
        },
        "diagnostics": {
            "candidate_recall": recall_report,
            "framing": framing_diag,
            "camera_smoothness": smooth_diag,
            "subject_visibility": vis_diag,
            "dynamic_intensity": dyn_diag,
            "excitement": dyn_diag,
        },
        "findings": findings,
        "boundary": (
            "Quantitative cinematography metrics measure geometric/signal quality only; "
            "they never replace dual-rater real-footage Gold Sets or human editorial acceptance."
        ),
    }
