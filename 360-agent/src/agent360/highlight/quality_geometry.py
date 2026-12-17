"""Spherical geometry, pinhole frustum projection, and 1-to-1 temporal-IoU recall helpers."""
from __future__ import annotations

import math
from typing import Any, Sequence

PANORAMIC_QUALITY_SCHEMA = "vidovo.panoramic-quality/1"

SIX_DIM_HIGHLIGHT_KEYS: tuple[str, ...] = (
    "event_value",
    "visual_value",
    "action_value",
    "emotion_value",
    "information_value",
    "personal_value",
)

SCENE_VALUE_WEIGHT_PROFILES: dict[str, dict[str, float]] = {
    "sports": {
        "event_value": 5.0,
        "visual_value": 3.0,
        "action_value": 5.0,
        "emotion_value": 3.0,
        "information_value": 1.0,
        "personal_value": 2.0,
    },
    "travel": {
        "event_value": 3.0,
        "visual_value": 5.0,
        "action_value": 2.0,
        "emotion_value": 3.0,
        "information_value": 2.0,
        "personal_value": 3.0,
    },
    "family": {
        "event_value": 3.0,
        "visual_value": 3.0,
        "action_value": 2.0,
        "emotion_value": 5.0,
        "information_value": 2.0,
        "personal_value": 5.0,
    },
    "interview": {
        "event_value": 3.0,
        "visual_value": 2.0,
        "action_value": 1.0,
        "emotion_value": 3.0,
        "information_value": 5.0,
        "personal_value": 2.0,
    },
    "default": {
        "event_value": 4.0,
        "visual_value": 4.0,
        "action_value": 3.5,
        "emotion_value": 4.0,
        "information_value": 3.0,
        "personal_value": 3.0,
    },
}


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _get(item: Any, key: str, default: Any = None) -> Any:
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def _parse_aspect_ratio(aspect_ratio: str | float) -> float:
    if isinstance(aspect_ratio, (int, float)):
        val = float(aspect_ratio)
        if val <= 0.0:
            raise ValueError("aspect_ratio must be positive")
        return val
    text = str(aspect_ratio or "16:9").strip()
    if ":" in text:
        parts = text.split(":", 1)
        w, h = float(parts[0]), float(parts[1])
        if w <= 0.0 or h <= 0.0:
            raise ValueError(f"invalid aspect_ratio: {aspect_ratio!r}")
        return w / h
    val = float(text)
    if val <= 0.0:
        raise ValueError(f"invalid aspect_ratio: {aspect_ratio!r}")
    return val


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


def _slerp_quat(
    q0: tuple[float, float, float, float],
    q1: tuple[float, float, float, float],
    t: float,
) -> tuple[float, float, float, float]:
    t = _clamp01(t)
    dot = sum(a * b for a, b in zip(q0, q1))
    if dot < 0.0:
        q1 = tuple(-c for c in q1)  # type: ignore[assignment]
        dot = -dot
    if dot > 0.9995:
        out = tuple(a + t * (b - a) for a, b in zip(q0, q1))
        norm = math.hypot(*out) or 1.0
        return tuple(c / norm for c in out)  # type: ignore[return-value]
    theta = math.acos(max(-1.0, min(1.0, dot)))
    sin_theta = math.sin(theta)
    s0 = math.sin((1.0 - t) * theta) / sin_theta
    s1 = math.sin(t * theta) / sin_theta
    out = tuple(s0 * a + s1 * b for a, b in zip(q0, q1))
    norm = math.hypot(*out) or 1.0
    return tuple(c / norm for c in out)  # type: ignore[return-value]


def _yaw_pitch_to_dir(yaw_deg: float, pitch_deg: float) -> tuple[float, float, float]:
    yr, pr = math.radians(yaw_deg), math.radians(pitch_deg)
    cp = math.cos(pr)
    return (math.sin(yr) * cp, math.sin(pr), math.cos(yr) * cp)


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm3(v: tuple[float, float, float]) -> tuple[float, float, float]:
    mag = math.hypot(v[0], v[1], v[2]) or 1.0
    return (v[0] / mag, v[1] / mag, v[2] / mag)


def _camera_basis(yaw_deg: float, pitch_deg: float, roll_deg: float = 0.0) -> tuple[
    tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]
]:
    """Return orthonormal (right, up, forward) basis in +X-right, +Y-up, +Z-forward world frame."""
    forward = _norm3(_yaw_pitch_to_dir(yaw_deg, pitch_deg))
    world_up = (0.0, 1.0, 0.0)
    if abs(forward[1]) > 0.995:
        world_up = (0.0, 0.0, -1.0 if forward[1] > 0 else 1.0)
    r0 = _norm3(_cross(world_up, forward))
    u0 = _norm3(_cross(forward, r0))
    if abs(roll_deg) < 1e-6:
        return r0, u0, forward
    rr = math.radians(roll_deg)
    cr, sr = math.cos(rr), math.sin(rr)
    right = _norm3((cr * r0[0] + sr * u0[0], cr * r0[1] + sr * u0[1], cr * r0[2] + sr * u0[2]))
    up = _norm3((-sr * r0[0] + cr * u0[0], -sr * r0[1] + cr * u0[1], -sr * r0[2] + cr * u0[2]))
    return right, up, forward


def project_direction_to_viewport(
    direction_xyz: Sequence[float],
    *,
    yaw_deg: float,
    pitch_deg: float,
    roll_deg: float = 0.0,
    hfov_deg: float = 90.0,
    aspect_ratio: str | float = "16:9",
    angular_radius_rad: float = 0.0,
) -> dict[str, Any]:
    """FIX-005: True rectangular pinhole frustum projection & subject coverage check.

    Projects a unit direction (and optional angular radius) onto the normalized
    rectangular viewport ``[-1, 1] x [-1, 1]``, accounting for horizontal/vertical
    aspect ratio, camera roll, behind-camera rejection, edge clipping, and +/-180 deg wrap.
    """
    ar = _parse_aspect_ratio(aspect_ratio)
    dx, dy, dz = _norm3((float(direction_xyz[0]), float(direction_xyz[1]), float(direction_xyz[2])))
    right, up, forward = _camera_basis(yaw_deg, pitch_deg, roll_deg)

    cx = dx * right[0] + dy * right[1] + dz * right[2]
    cy = dx * up[0] + dy * up[1] + dz * up[2]
    cz = dx * forward[0] + dy * forward[1] + dz * forward[2]

    hfov_clamped = max(10.0, min(170.0, float(hfov_deg)))
    tan_h = math.tan(math.radians(hfov_clamped) * 0.5)
    tan_v = tan_h / ar
    vfov_deg = math.degrees(2.0 * math.atan(tan_v))

    if cz <= 1e-4:
        return {
            "in_front": False,
            "in_frustum": False,
            "edge_clipped": True,
            "ndc_x": None,
            "ndc_y": None,
            "coverage_ratio": 0.0,
            "vfov_deg": round(vfov_deg, 3),
        }

    ndc_x = (cx / cz) / tan_h
    ndc_y = (cy / cz) / tan_v
    ang_r = max(0.0, min(math.pi * 0.45, float(angular_radius_rad)))

    if ang_r <= 1e-6:
        inside = abs(ndc_x) <= 1.0 and abs(ndc_y) <= 1.0
        coverage = 1.0 if inside else 0.0
        clipped = not inside or abs(ndc_x) > 0.92 or abs(ndc_y) > 0.92
    else:
        # Project angular radius conservatively onto NDC half-extents at depth cz
        tan_r = math.tan(ang_r)
        rx = (tan_r / max(cz, 0.15)) / tan_h
        ry = (tan_r / max(cz, 0.15)) / tan_v
        x0, x1 = ndc_x - rx, ndc_x + rx
        y0, y1 = ndc_y - ry, ndc_y + ry
        ix = max(0.0, min(1.0, x1) - max(-1.0, x0))
        iy = max(0.0, min(1.0, y1) - max(-1.0, y0))
        box_area = max(1e-9, (2.0 * rx) * (2.0 * ry))
        coverage = _clamp01((ix * iy) / box_area)
        inside = coverage >= 0.50
        clipped = (x0 < -1.0) or (x1 > 1.0) or (y0 < -1.0) or (y1 > 1.0)

    return {
        "in_front": True,
        "in_frustum": inside,
        "edge_clipped": clipped,
        "ndc_x": round(ndc_x, 4),
        "ndc_y": round(ndc_y, 4),
        "coverage_ratio": round(coverage, 4),
        "vfov_deg": round(vfov_deg, 3),
    }
