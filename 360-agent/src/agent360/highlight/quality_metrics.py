"""VID-02: Independent quantitative panoramic highlight & cinematography quality metrics.

Schema: ``org.ovolab.vidovo.panoramic-quality/1``.
Evaluates five orthogonal dimensions so failure attribution separates discovery
recall, framing, camera smoothness, subject visibility (including +/-180 deg
seam crossings), and excitement/pacing.
"""

from __future__ import annotations

import math
from typing import Any, Optional, Sequence

PANORAMIC_QUALITY_SCHEMA = "vidovo.panoramic-quality/1"


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _get(item: Any, key: str, default: Any = None) -> Any:
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def _aggregate_verdict(*, errors: int = 0, unchecked: int = 0, warnings: int = 0) -> tuple[str, str]:
    try:
        from ovo_acceptance.verdicts import aggregate, to_canonical

        check_verdict = aggregate(errors=errors, unchecked=unchecked, warnings=warnings)
        return to_canonical(check_verdict), check_verdict
    except Exception:
        if errors:
            return "FAIL", "FAIL"
        if unchecked:
            return "UNPROVEN", "UNCHECKED"
        if warnings:
            return "PASS_WITH_GAP", "PASS_WITH_GAP"
        return "PASS", "PASS"


def _extract_segment_bounds(seg: Any, fallback_id: str) -> tuple[str, float, float]:
    if isinstance(seg, (tuple, list)) and len(seg) >= 2:
        return fallback_id, float(seg[0]), float(seg[1])
    seg_id = str(_get(seg, "segment_id") or _get(seg, "event_id") or _get(seg, "id") or fallback_id)
    src_range = _get(seg, "source_range_ns")
    if isinstance(src_range, (tuple, list)) and len(src_range) >= 2:
        return seg_id, float(src_range[0]), float(src_range[1])
    start_ns, end_ns = _get(seg, "start_ns"), _get(seg, "end_ns")
    if start_ns is not None and end_ns is not None:
        return seg_id, float(start_ns), float(end_ns)
    start_s, end_s = _get(seg, "start_s", _get(seg, "start")), _get(seg, "end_s", _get(seg, "end"))
    if start_s is not None and end_s is not None:
        return seg_id, float(start_s) * 1e9, float(end_s) * 1e9
    raise ValueError(f"segment {seg_id!r} missing start/end bounds")


def _temporal_iou(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    inter = max(0.0, min(a_end, b_end) - max(a_start, b_start))
    union = max(a_end, b_end) - min(a_start, b_start)
    return inter / union if union > 0.0 else 0.0


def candidate_recall(
    predicted_segments: Sequence[Any],
    reference_segments: Sequence[Any],
    iou_threshold: float = 0.5,
) -> dict[str, Any]:
    """Compute 1-to-1 temporal-IoU candidate recall, precision, F1 and matched pairs."""
    if not 0.0 < iou_threshold <= 1.0:
        raise ValueError("iou_threshold must be in (0.0, 1.0]")
    preds = [_extract_segment_bounds(s, f"pred_{i}") for i, s in enumerate(predicted_segments)]
    refs = [_extract_segment_bounds(s, f"ref_{i}") for i, s in enumerate(reference_segments)]
    pairs = sorted(
        (
            (iou, pi, ri)
            for pi, (_, ps, pe) in enumerate(preds)
            for ri, (_, rs, re_) in enumerate(refs)
            if (iou := _temporal_iou(ps, pe, rs, re_)) >= iou_threshold
        ),
        key=lambda item: (-item[0], item[1], item[2]),
    )
    used_p: set[int] = set()
    used_r: set[int] = set()
    matched: list[dict[str, Any]] = []
    for iou, pi, ri in pairs:
        if pi in used_p or ri in used_r:
            continue
        used_p.add(pi)
        used_r.add(ri)
        matched.append({"predicted_id": preds[pi][0], "reference_id": refs[ri][0], "temporal_iou": round(iou, 4)})

    recall = len(matched) / len(refs) if refs else 0.0
    precision = len(matched) / len(preds) if preds else 0.0
    f1 = (2.0 * recall * precision / (recall + precision)) if (recall + precision) > 0.0 else 0.0
    mean_iou = sum(m["temporal_iou"] for m in matched) / len(matched) if matched else 0.0
    return {
        "iou_threshold": iou_threshold,
        "recall": round(recall, 4),
        "precision": round(precision, 4),
        "f1": round(f1, 4),
        "mean_iou": round(mean_iou, 4),
        "matched_count": len(matched),
        "predicted_count": len(preds),
        "reference_count": len(refs),
        "matched_pairs": matched,
    }


def _euler_to_quat(yaw_deg: float, pitch_deg: float, roll_deg: float) -> tuple[float, float, float, float]:
    cy, sy = math.cos(math.radians(yaw_deg) * 0.5), math.sin(math.radians(yaw_deg) * 0.5)
    cp, sp = math.cos(math.radians(pitch_deg) * 0.5), math.sin(math.radians(pitch_deg) * 0.5)
    cr, sr = math.cos(math.radians(roll_deg) * 0.5), math.sin(math.radians(roll_deg) * 0.5)
    w = cy * cp * cr + sy * sp * sr
    x = cy * sp * cr + sy * cp * sr
    y = sy * cp * cr - cy * sp * sr
    z = cy * cp * sr - sy * sp * cr
    norm = math.hypot(w, x, y, z) or 1.0
    return (w / norm, x / norm, y / norm, z / norm)


def _quat_to_euler_deg(q: Sequence[float]) -> tuple[float, float, float]:
    w, x, y, z = float(q[0]), float(q[1]), float(q[2]), float(q[3])
    norm = math.hypot(w, x, y, z) or 1.0
    w, x, y, z = w / norm, x / norm, y / norm, z / norm
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, 2.0 * (w * x - y * z)))))
    yaw = math.degrees(math.atan2(2.0 * (w * y + x * z), 1.0 - 2.0 * (x * x + y * y)))
    roll = math.degrees(math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (x * x + z * z)))
    return yaw, pitch, roll


def _yaw_pitch_to_dir(yaw_deg: float, pitch_deg: float) -> tuple[float, float, float]:
    yr, pr = math.radians(yaw_deg), math.radians(pitch_deg)
    cp = math.cos(pr)
    return (math.sin(yr) * cp, math.sin(pr), math.cos(yr) * cp)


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
        yaw_deg, pitch_deg, roll_deg = float(_get(kf, "yaw_deg", 0.0)), float(_get(kf, "pitch_deg", 0.0)), float(_get(kf, "roll_deg", 0.0))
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


def _framing_detail(keyframes: Sequence[Any]) -> tuple[float, dict[str, Any]]:
    if not keyframes:
        return 0.0, {"keyframe_count": 0, "reason": "no keyframes"}
    parsed = [_parse_keyframe(kf, i) for i, kf in enumerate(keyframes)]
    fov_scores, horizon_scores, comp_scores = [], [], []
    clipped_count = 0

    for kf in parsed:
        fov = kf["hfov_deg"]
        fov_s = 1.0 if 45.0 <= fov <= 110.0 else _clamp01(1.0 - (45.0 - fov) / 30.0 if fov < 45.0 else 1.0 - (fov - 110.0) / 40.0)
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
        else:
            comp_s = 0.85
        clipped_count += int(clipped)
        comp_scores.append(comp_s)

    mean_fov = sum(fov_scores) / len(fov_scores)
    mean_horizon = sum(horizon_scores) / len(horizon_scores)
    mean_comp = sum(comp_scores) / len(comp_scores)
    clip_ratio = clipped_count / len(parsed)
    score = _clamp01(0.28 * mean_fov + 0.32 * mean_horizon + 0.22 * mean_comp + 0.18 * _clamp01(1.0 - 0.85 * clip_ratio))
    return round(score, 4), {
        "keyframe_count": len(parsed),
        "fov_comfort_score": round(mean_fov, 4),
        "horizon_stability_score": round(mean_horizon, 4),
        "composition_score": round(mean_comp, 4),
        "edge_clipped_ratio": round(clip_ratio, 4),
    }


def framing_score(keyframes: Sequence[Any]) -> float:
    """Evaluate FOV comfort, horizon roll/pitch stability, composition offset and edge clipping."""
    return _framing_detail(keyframes)[0]


def _smoothness_detail(keyframes: Sequence[Any]) -> tuple[float, dict[str, Any]]:
    if not keyframes:
        return 0.0, {"keyframe_count": 0, "reason": "no keyframes"}
    parsed = sorted((_parse_keyframe(kf, i) for i, kf in enumerate(keyframes)), key=lambda x: x["time_s"])
    if len(parsed) == 1:
        return 1.0, {"keyframe_count": 1, "mean_angular_vel_deg_s": 0.0, "max_angular_vel_deg_s": 0.0, "mean_angular_jerk_deg_s3": 0.0, "hemisphere_flips": 0}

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
                dx, dy, dz = float(direction[0]), float(direction[1]), float(direction[2])
                norm = math.hypot(dx, dy, dz) or 1.0
                dx, dy, dz = dx / norm, dy / norm, dz / norm
                yaw_deg, pitch_deg = math.degrees(math.atan2(dx, dz)), math.degrees(math.asin(max(-1.0, min(1.0, dy))))
            else:
                yaw_deg, pitch_deg = float(_get(ob, "yaw_deg", 0.0)), float(_get(ob, "pitch_deg", 0.0))
                dx, dy, dz = _yaw_pitch_to_dir(yaw_deg, pitch_deg)
            status = str(_get(ob, "status", "OBSERVED")).upper()
            occluded = status in ("OCCLUDED", "MISSING", "DROPPED") or (_get(ob, "visible") is False)
            obs_list.append({"time_s": time_s, "dir": (dx, dy, dz), "yaw_deg": yaw_deg, "pitch_deg": pitch_deg, "occluded": occluded})
    return sorted(obs_list, key=lambda x: x["time_s"])


def _visibility_detail(tracks: Sequence[Any], keyframes: Sequence[Any]) -> tuple[float, dict[str, Any]]:
    obs = _extract_observations(tracks)
    if not obs or not keyframes:
        return 0.0, {"observation_count": len(obs), "keyframe_count": len(keyframes)}
    kfs = sorted((_parse_keyframe(kf, i) for i, kf in enumerate(keyframes)), key=lambda x: x["time_s"])

    in_fov_count = dropout_count = seam_crossings = seam_stable = 0
    prev_yaw: Optional[float] = None
    for ob in obs:
        kf = min(kfs, key=lambda item: abs(item["time_s"] - ob["time_s"]))
        cam_dir = _yaw_pitch_to_dir(kf["yaw_deg"], kf["pitch_deg"])
        sep_deg = math.degrees(math.acos(max(-1.0, min(1.0, sum(a * b for a, b in zip(cam_dir, ob["dir"]))))))
        is_in_fov = (not ob["occluded"]) and (sep_deg <= max(10.0, kf["hfov_deg"] * 0.5))
        in_fov_count += int(is_in_fov)
        dropout_count += int(not is_in_fov)
        if prev_yaw is not None and abs(ob["yaw_deg"] - prev_yaw) > 180.0:
            seam_crossings += 1
            seam_stable += int(is_in_fov)
        prev_yaw = ob["yaw_deg"]

    in_fov_ratio = in_fov_count / len(obs)
    dropout_ratio = dropout_count / len(obs)
    seam_stability = (seam_stable / seam_crossings) if seam_crossings > 0 else 1.0
    score = _clamp01(0.55 * in_fov_ratio + 0.25 * seam_stability + 0.20 * (1.0 - dropout_ratio))
    return round(score, 4), {
        "observation_count": len(obs),
        "in_fov_ratio": round(in_fov_ratio, 4),
        "dropout_ratio": round(dropout_ratio, 4),
        "seam_crossing_count": seam_crossings,
        "seam_crossing_stability": round(seam_stability, 4),
    }


def subject_visibility(tracks: Sequence[Any], keyframes: Sequence[Any]) -> float:
    """Evaluate in-FOV ratio, +/-180 deg seam-crossing stability, and dropout ratio."""
    return _visibility_detail(tracks, keyframes)[0]


def _excitement_detail(segments: Sequence[Any]) -> tuple[float, dict[str, Any]]:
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
    }


def excitement_score(segments: Sequence[Any]) -> float:
    """Evaluate motion energy, saliency delta and editorial pacing contrast."""
    return _excitement_detail(segments)[0]


def evaluate_panoramic_quality(
    predicted_segments: Sequence[Any],
    keyframes: Sequence[Any],
    tracks: Sequence[Any],
    *,
    reference_segments: Optional[Sequence[Any]] = None,
    iou_threshold: float = 0.5,
) -> dict[str, Any]:
    """Run all five independent panoramic quality metrics and return an aggregate verdict."""
    framing, framing_diag = _framing_detail(keyframes)
    smoothness, smooth_diag = _smoothness_detail(keyframes)
    visibility, vis_diag = _visibility_detail(tracks, keyframes)
    excitement, exc_diag = _excitement_detail(predicted_segments)

    recall_report: Optional[dict[str, Any]] = None
    findings: list[dict[str, str]] = []
    errors = unchecked = warnings = 0

    if reference_segments is None:
        unchecked += 1
        findings.append({
            "severity": "unchecked",
            "code": "reference_segments_missing",
            "message": "reference_segments not supplied; candidate_recall stays UNCHECKED",
        })
    else:
        recall_report = candidate_recall(predicted_segments, reference_segments, iou_threshold=iou_threshold)
        if recall_report["recall"] < 0.50:
            errors += 1
            findings.append({"severity": "error", "code": "low_candidate_recall", "message": f"candidate recall {recall_report['recall']:.2f} < 0.50"})
        elif recall_report["recall"] < 0.80:
            warnings += 1
            findings.append({"severity": "warning", "code": "moderate_candidate_recall", "message": f"candidate recall {recall_report['recall']:.2f} < 0.80"})

    for name, value, warn_t, err_t in (
        ("framing_score", framing, 0.70, 0.45),
        ("camera_smoothness", smoothness, 0.70, 0.45),
        ("subject_visibility", visibility, 0.75, 0.50),
        ("excitement_score", excitement, 0.50, 0.25),
    ):
        if value < err_t:
            errors += 1
            findings.append({"severity": "error", "code": f"low_{name}", "message": f"{name} {value:.3f} < {err_t:.2f}"})
        elif value < warn_t:
            warnings += 1
            findings.append({"severity": "warning", "code": f"gap_{name}", "message": f"{name} {value:.3f} < {warn_t:.2f}"})

    overall_cine = round(0.28 * framing + 0.28 * smoothness + 0.26 * visibility + 0.18 * excitement, 4)
    verdict, check_verdict = _aggregate_verdict(errors=errors, unchecked=unchecked, warnings=warnings)
    return {
        "schema": PANORAMIC_QUALITY_SCHEMA,
        "verdict": verdict,
        "check_verdict": check_verdict,
        "scores": {
            "candidate_recall": recall_report["recall"] if recall_report is not None else None,
            "candidate_precision": recall_report["precision"] if recall_report is not None else None,
            "candidate_f1": recall_report["f1"] if recall_report is not None else None,
            "framing_score": framing,
            "camera_smoothness": smoothness,
            "subject_visibility": visibility,
            "excitement_score": excitement,
            "overall_cinematography_score": overall_cine,
        },
        "diagnostics": {
            "candidate_recall": recall_report,
            "framing": framing_diag,
            "camera_smoothness": smooth_diag,
            "subject_visibility": vis_diag,
            "excitement": exc_diag,
        },
        "findings": findings,
        "boundary": (
            "Quantitative cinematography metrics measure geometric/signal quality only; "
            "they never replace dual-rater real-footage Gold Sets or human editorial acceptance."
        ),
    }
