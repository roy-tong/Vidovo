from __future__ import annotations

import math
from pathlib import Path

import av
import numpy as np

from agent360.spatial.graph import SpatialGraph
from agent360.spatial.planning import ShotPlanV2, evaluate_subject_completeness
from uep.horizon import estimate_image_horizon_tilt_deg
from uep.spatial import (
    VirtualCamera,
    quaternion_conjugate,
    quaternion_multiply,
    rotate_vector,
)


def compute_sharpness(rgb: np.ndarray) -> float:
    luminance = np.asarray(rgb, dtype=np.float64).mean(axis=2)
    laplacian = (
        -4 * luminance[1:-1, 1:-1]
        + luminance[:-2, 1:-1]
        + luminance[2:, 1:-1]
        + luminance[1:-1, :-2]
        + luminance[1:-1, 2:]
    )
    return float(np.var(laplacian))


NEAR_POLE_HORIZONTAL_THRESHOLD = 0.05
ADAPTIVE_SPEED_RATIO = 0.9
MAX_ADAPTIVE_DEPTH = 6


def _pose_angle(start, end) -> float:
    dot = min(1.0, abs(float(np.dot(start.quaternion_wxyz, end.quaternion_wxyz))))
    return 2 * math.acos(dot)


def _forward(pose) -> np.ndarray:
    return rotate_vector(pose.quaternion_wxyz, [0, 0, 1])


def _near_pole(pose) -> bool:
    forward = _forward(pose)
    return math.hypot(forward[0], forward[2]) < NEAR_POLE_HORIZONTAL_THRESHOLD


def _forward_circle(start, end):
    first = np.asarray(start.quaternion_wxyz, dtype=np.float64)
    second = np.asarray(end.quaternion_wxyz, dtype=np.float64)
    if float(np.dot(first, second)) < 0:
        second = -second
    relative = quaternion_multiply(quaternion_conjugate(first), second)
    angle = 2 * math.acos(min(1.0, max(0.0, float(relative[0]))))
    sine = float(np.linalg.norm(relative[1:]))
    forward = rotate_vector(first, [0, 0, 1])
    if sine < 1e-12 or angle < 1e-12:
        return forward, np.zeros(3), np.zeros(3), 0.0
    relative_axis = relative[1:] / sine
    axis = rotate_vector(first, relative_axis)
    center = axis * float(np.dot(axis, forward))
    cosine_axis = forward - center
    sine_axis = np.cross(axis, forward)
    return center, cosine_axis, sine_axis, angle


def _component_at(center, cosine_axis, sine_axis, angle: float) -> np.ndarray:
    return center + cosine_axis * math.cos(angle) + sine_axis * math.sin(angle)


def _component_extrema(center, cosine_axis, sine_axis, angle: float, index: int) -> tuple[float, float]:
    values = [
        _component_at(center, cosine_axis, sine_axis, 0.0)[index],
        _component_at(center, cosine_axis, sine_axis, angle)[index],
    ]
    if np.linalg.norm(cosine_axis) + np.linalg.norm(sine_axis) < 1e-12:
        return values[0], values[0]
    phase = math.atan2(sine_axis[index], cosine_axis[index])
    for base in (phase, phase + math.pi):
        for turn in range(-2, 3):
            critical = base + 2 * math.pi * turn
            if 0 <= critical <= angle:
                values.append(_component_at(center, cosine_axis, sine_axis, critical)[index])
    return min(values), max(values)


def _segment_uncertainties(start, end) -> set[str]:
    center, cosine_axis, sine_axis, angle = _forward_circle(start, end)
    if angle < 1e-12 or np.linalg.norm(cosine_axis) + np.linalg.norm(sine_axis) < 1e-12:
        return set()
    uncertainties = set()
    minimum_y, maximum_y = _component_extrema(center, cosine_axis, sine_axis, angle, 1)
    pole_y = math.sqrt(1 - NEAR_POLE_HORIZONTAL_THRESHOLD**2)
    if max(abs(minimum_y), abs(maximum_y)) >= pole_y:
        uncertainties.add("near_pole")

    x_radius = math.hypot(cosine_axis[0], sine_axis[0])
    x_constant = center[0]
    phase = math.atan2(sine_axis[0], cosine_axis[0])
    roots = []
    if x_radius < 1e-12:
        minimum_z, maximum_z = _component_extrema(center, cosine_axis, sine_axis, angle, 2)
        if abs(x_constant) < 1e-12 and minimum_z < 0 < maximum_z:
            uncertainties.add("yaw_seam")
    else:
        ratio = max(-1.0, min(1.0, -x_constant / x_radius))
        if abs(x_constant) <= x_radius:
            offset = math.acos(ratio)
            for base in (phase + offset, phase - offset):
                for turn in range(-2, 3):
                    root = base + 2 * math.pi * turn
                    if 0 <= root <= angle:
                        roots.append(root)
    for root in roots:
        if _component_at(center, cosine_axis, sine_axis, root)[2] < 0:
            uncertainties.add("yaw_seam")
            break
    return uncertainties


def _forward_speed_upper(start, end) -> float:
    angle = _pose_angle(start, end)
    duration_s = (end.media_time_ns - start.media_time_ns) / 1_000_000_000
    dot = min(1.0, abs(float(np.dot(start.quaternion_wxyz, end.quaternion_wxyz))))
    factor = 1.0
    if dot > 0.9995 and angle > 1e-12:
        factor = 2 * math.tan(angle / 2) / angle
    return angle / duration_s * factor


def _horizon_speed_upper(start, end) -> float:
    center, cosine_axis, sine_axis, angle = _forward_circle(start, end)
    minimum_y, maximum_y = _component_extrema(center, cosine_axis, sine_axis, angle, 1)
    h_min = math.sqrt(max(0.0, 1 - max(abs(minimum_y), abs(maximum_y))**2))
    forward_upper = _forward_speed_upper(start, end)
    if forward_upper == 0:
        return 0.0
    return math.sqrt(2) * forward_upper / h_min


def evaluate_camera_motion(
    camera: VirtualCamera,
    max_angular_speed_rad_s: float,
    sample_step_ns: int = 40_000_000,
) -> dict:
    """Use conservative per-interval certified uppers; samples only find overspeed.

    Horizon full-attitude speed is sqrt(yaw_dot²+pitch_dot²). Away from
    poles and yaw seams, h=cos(pitch) gives |yaw_dot| and |pitch_dot| each
    bounded by |forward_dot|/h, hence sqrt(2)*forward_upper/h_min. This is
    a conservative certified upper, not an actual peak. Nlerp uses the
    analytic midpoint factor 2*tan(theta/2)/theta; true slerp uses 1.
    """
    if sample_step_ns <= 0:
        raise ValueError("motion critic sample step must be positive")
    sample_times = {camera.keyframes[0].media_time_ns, camera.keyframes[-1].media_time_ns}
    keyframe_upper_bound = 0.0
    for start, end in zip(camera.keyframes, camera.keyframes[1:]):
        duration_ns = end.media_time_ns - start.media_time_ns
        keyframe_upper_bound = max(
            keyframe_upper_bound,
            _pose_angle(start, end) / (duration_ns / 1_000_000_000),
        )
        steps = max(1, math.ceil(duration_ns / sample_step_ns))
        for step in range(steps + 1):
            sample_times.add(round(start.media_time_ns + duration_ns * step / steps))
    times = sorted(sample_times)
    pose_cache = {media_time_ns: camera.at(media_time_ns) for media_time_ns in times}
    sampled_maximum = 0.0
    overspeed = False

    def pose_at(media_time_ns: int):
        if media_time_ns not in pose_cache:
            pose_cache[media_time_ns] = camera.at(media_time_ns)
        return pose_cache[media_time_ns]

    def measure(start_time: int, end_time: int) -> float:
        nonlocal sampled_maximum, overspeed
        start = pose_at(start_time)
        end = pose_at(end_time)
        speed = _pose_angle(start, end) / ((end_time - start_time) / 1_000_000_000)
        sampled_maximum = max(sampled_maximum, speed)
        if speed > max_angular_speed_rad_s + 1e-12:
            overspeed = True
        return speed

    def refine(start_time: int, end_time: int, depth: int = 0) -> None:
        if overspeed:
            return
        speed = measure(start_time, end_time)
        near_interval = _near_pole(pose_at(start_time)) or _near_pole(pose_at(end_time))
        if not near_interval and speed <= ADAPTIVE_SPEED_RATIO * max_angular_speed_rad_s:
            return
        start_forward = _forward(pose_at(start_time))
        end_forward = _forward(pose_at(end_time))
        if float(np.dot(start_forward, end_forward)) >= 1 - 1e-12:
            return
        if depth >= MAX_ADAPTIVE_DEPTH:
            return
        middle_time = round((start_time + end_time) / 2)
        if middle_time in (start_time, end_time):
            return
        refine(start_time, middle_time, depth + 1)
        refine(middle_time, end_time, depth + 1)

    for start_time, end_time in zip(times, times[1:]):
        refine(start_time, end_time)
        if overspeed:
            break

    uncertainties = set()
    interval_upper_bounds = []
    for start, end in zip(camera.keyframes, camera.keyframes[1:]):
        if camera.reference_frame != "horizon":
            interval_upper_bounds.append(_forward_speed_upper(start, end))
            continue
        segment_uncertainties = _segment_uncertainties(start, end)
        uncertainties.update(segment_uncertainties)
        if segment_uncertainties:
            interval_upper_bounds.append(None)
            continue
        start_forward = _forward(pose_at(start.media_time_ns))
        end_forward = _forward(pose_at(end.media_time_ns))
        if float(np.dot(start_forward, end_forward)) >= 1 - 1e-12:
            interval_upper_bounds.append(0.0)
        else:
            interval_upper_bounds.append(_horizon_speed_upper(start, end))
    certification_notes = []
    if "near_pole" in uncertainties:
        certification_notes.append("cannot certify continuous angular speed near pole")
    if "yaw_seam" in uncertainties:
        certification_notes.append("cannot certify continuous angular speed across yaw seam")
    finite_limit = math.isfinite(max_angular_speed_rad_s)
    issues = []
    if overspeed:
        issues.append(
            f"angular_speed {sampled_maximum:.6f} exceeds {max_angular_speed_rad_s:.6f} rad/s"
        )
    if finite_limit:
        issues.extend(certification_notes)

    continuous_speed_certified = not uncertainties
    continuous_upper_bound = None
    if uncertainties:
        continuous_speed_status = (
            "CANNOT_CERTIFY_NEAR_POLE"
            if "near_pole" in uncertainties
            else "CANNOT_CERTIFY_YAW_SEAM"
        )
    else:
        continuous_speed_status = "CERTIFIED"
        continuous_upper_bound = max(interval_upper_bounds, default=0.0)
        if continuous_upper_bound > max_angular_speed_rad_s + 1e-12 and not overspeed:
            issues.append(
                f"angular_speed {continuous_upper_bound:.6f} exceeds "
                f"{max_angular_speed_rad_s:.6f} rad/s"
            )
    sampled_times = sorted(pose_cache.keys())
    segment_speeds: list[tuple[float, float, np.ndarray]] = []
    for t0, t1 in zip(sampled_times, sampled_times[1:]):
        dt = (t1 - t0) / 1_000_000_000
        if dt <= 1e-6:
            continue
        f0 = _forward(pose_cache[t0])
        f1 = _forward(pose_cache[t1])
        ang = _pose_angle(pose_cache[t0], pose_cache[t1])
        tangent = f1 - float(np.dot(f1, f0)) * f0
        t_norm = float(np.linalg.norm(tangent))
        dir_vec = tangent / t_norm if t_norm > 1e-9 else np.zeros(3)
        segment_speeds.append((0.5 * (t0 + t1) / 1_000_000_000, ang / dt, dir_vec))

    max_angular_accel = 0.0
    max_angular_jerk = 0.0
    reversal_count = 0
    overshoot_count = 0
    accels: list[tuple[float, float]] = []
    for (t_a, s_a, d_a), (t_b, s_b, d_b) in zip(segment_speeds, segment_speeds[1:]):
        dt = t_b - t_a
        if dt <= 1e-6:
            continue
        accel = abs(s_b - s_a) / dt
        max_angular_accel = max(max_angular_accel, accel)
        accels.append((0.5 * (t_a + t_b), (s_b - s_a) / dt))
        if s_a > 0.12 and s_b > 0.12 and float(np.dot(d_a, d_b)) < -0.3:
            reversal_count += 1
            if abs(s_b - s_a) > 0.15 or s_a > 0.25:
                overshoot_count += 1
    for (t_a, a_a), (t_b, a_b) in zip(accels, accels[1:]):
        dt = t_b - t_a
        if dt > 1e-6:
            max_angular_jerk = max(max_angular_jerk, abs(a_b - a_a) / dt)

    fov_deltas = [
        b.hfov_rad - a.hfov_rad
        for a, b in zip(camera.keyframes, camera.keyframes[1:])
        if abs(b.hfov_rad - a.hfov_rad) > math.radians(1.0)
    ]
    fov_oscillation_count = sum(
        1 for d0, d1 in zip(fov_deltas, fov_deltas[1:]) if d0 * d1 < 0
    )

    return {
        "schema": "org.ovolab.vidovo.motion-critic/1",
        "status": "FAIL" if issues else "PASS",
        "max_angular_speed_rad_s": sampled_maximum,
        "sampled_max_angular_speed_rad_s": sampled_maximum,
        "max_angular_acceleration_rad_s2": round(max_angular_accel, 6),
        "max_angular_jerk_rad_s3": round(max_angular_jerk, 6),
        "reversal_count": reversal_count,
        "overshoot_count": overshoot_count,
        "fov_oscillation_count": fov_oscillation_count,
        "continuous_speed_certified": continuous_speed_certified,
        "continuous_speed_status": continuous_speed_status,
        "continuous_angular_speed_upper_bound_rad_s": continuous_upper_bound,
        "keyframe_angular_speed_upper_bound_rad_s": keyframe_upper_bound,
        "certified_interval_upper_bounds_rad_s": interval_upper_bounds,
        "issues": issues,
        "certification_notes": certification_notes,
        "sample_step_ns": sample_step_ns,
        "adaptive_max_depth": MAX_ADAPTIVE_DEPTH,
        "near_pole_horizontal_threshold": NEAR_POLE_HORIZONTAL_THRESHOLD,
        "sampled_pose_count": len(pose_cache),
        "pose_evaluation": "VIRTUAL_CAMERA_AT",
        "evaluation_kind": "OBJECTIVE_QUALITY_NOT_USER_PREFERENCE",
    }


def evaluate_perceptual_qa(
    rgb_frames: list[np.ndarray],
    camera: VirtualCamera,
    plan: ShotPlanV2,
    graph: SpatialGraph,
    sharpness_threshold: float = 0.5,
) -> dict:
    sharpness_values = [compute_sharpness(frame) for frame in rgb_frames]
    minimum = min(sharpness_values, default=0.0)
    mean = float(np.mean(sharpness_values)) if sharpness_values else 0.0
    sharpness_status = "PASS" if sharpness_values and minimum >= sharpness_threshold else "WARNING"
    sharpness = {
        "status": sharpness_status,
        "metric": "laplacian_variance",
        "values": sharpness_values,
        "minimum": minimum,
        "mean": mean,
        "threshold": sharpness_threshold,
        "sampled_frame_count": len(sharpness_values),
    }
    maximum_speed = plan.quality_constraints.max_angular_speed_rad_s
    motion = evaluate_camera_motion(camera, maximum_speed or float("inf"))
    motion["constraint_limit_rad_s"] = maximum_speed
    completeness = evaluate_subject_completeness(camera, plan, graph)
    horizon_checks = [estimate_image_horizon_tilt_deg(frame) for frame in rgb_frames]
    worst_horizon = max(
        horizon_checks,
        key=lambda item: (item["status"] == "FAIL", item["abs_tilt_deg"] * item["confidence"]),
        default={"tilt_deg": 0.0, "abs_tilt_deg": 0.0, "confidence": 0.0, "status": "UNCHECKED", "method": "none"},
    )
    visual_horizon = {
        "status": worst_horizon["status"],
        "max_abs_tilt_deg": max((h["abs_tilt_deg"] for h in horizon_checks), default=0.0),
        "worst_tilt_deg": worst_horizon["tilt_deg"],
        "confidence": worst_horizon["confidence"],
        "method": worst_horizon["method"],
        "sampled_frame_count": len(horizon_checks),
    }
    horizon_gap = (
        visual_horizon["status"] == "PASS_WITH_GAP"
        and visual_horizon["max_abs_tilt_deg"] >= 15.0
        and visual_horizon["confidence"] >= 0.45
    )
    allow_off_subject = bool(
        isinstance(plan.preferred_viewpoint, dict)
        and plan.preferred_viewpoint.get("allow_off_subject", True)
    )
    deterministic_failure = motion["status"] == "FAIL" or (
        completeness["status"] == "FAIL" and not allow_off_subject
    )
    status = "FAIL" if deterministic_failure else (
        "WARNING"
        if (
            sharpness_status == "WARNING"
            or visual_horizon["status"] == "FAIL"
            or horizon_gap
        )
        else "PASS"
    )
    warnings = []
    if sharpness_status == "WARNING":
        warnings.append(
            f"sharpness {minimum:.6f} is below advisory threshold {sharpness_threshold:.6f}"
        )
    if visual_horizon["status"] == "FAIL":
        warnings.append(
            f"visual horizon tilt {visual_horizon['worst_tilt_deg']:.1f} deg "
            f"(confidence {visual_horizon['confidence']:.2f}) exceeds 15 deg"
        )
    elif horizon_gap:
        warnings.append(
            f"visual horizon tilt {visual_horizon['worst_tilt_deg']:.1f} deg "
            f"(confidence {visual_horizon['confidence']:.2f}) requires review"
        )
    return {
        "schema": "org.ovolab.vidovo.perceptual-qa/1",
        "gate": "perceptual_qa",
        "status": status,
        "sharpness": sharpness,
        "motion": motion,
        "completeness": completeness,
        "visual_horizon": visual_horizon,
        "warnings": warnings,
        "delivery_blocking": deterministic_failure,
        "evaluation_kind": "OBJECTIVE_QUALITY_NOT_HUMAN_OR_MOS",
    }


def evaluate_render_perceptual_qa(
    output_path: Path,
    frame_count: int,
    camera: VirtualCamera,
    plan: ShotPlanV2,
    graph: SpatialGraph,
) -> dict:
    if frame_count <= 0:
        raise ValueError("perceptual QA requires at least one rendered frame")
    indices = sorted(set((0, frame_count // 2, frame_count - 1)))
    expected = set(indices)
    frames = []
    with av.open(str(output_path)) as container:
        for index, frame in enumerate(container.decode(video=0)):
            if index in expected:
                frames.append(frame.to_ndarray(format="rgb24"))
    if len(frames) != len(indices):
        raise ValueError(
            f"perceptual QA decoded {len(frames)} of {len(indices)} requested frames"
        )
    report = evaluate_perceptual_qa(frames, camera, plan, graph)
    report["sharpness"]["sampled_frame_indices"] = indices
    return report


def evaluate_post_render_shot_critic(
    plan: ShotPlanV2,
    quality: dict,
    *,
    frame_rate_fps: float = 30.0,
) -> dict:
    """Section 6.5 nine-point post-render shot inspection and bounded rework routing."""
    perceptual = quality.get("perceptual") or {}
    technical = quality.get("technical") or {}
    motion = perceptual.get("motion") or plan.motion_qa or {}
    completeness = perceptual.get("completeness") or plan.completeness_qa or {}
    composition = plan.composition_qa or {}
    sampling = plan.sampling_qa or {}

    min_visible = completeness.get("min_subject_completeness", 1.0)
    peak_out = bool(completeness.get("peak_fully_out_of_frame"))
    av_delta_ns = technical.get("av_duration_delta_ns")
    av_frames = (
        abs(av_delta_ns) / 1_000_000_000 * frame_rate_fps
        if av_delta_ns is not None and frame_rate_fps > 0
        else None
    )

    visual_horizon = perceptual.get("visual_horizon") or {}
    horizon_gap = (
        visual_horizon.get("status") == "PASS_WITH_GAP"
        and float(visual_horizon.get("max_abs_tilt_deg") or 0.0) >= 15.0
        and float(visual_horizon.get("confidence") or 0.0) >= 0.45
    )
    allow_off_subject = bool(
        isinstance(plan.preferred_viewpoint, dict)
        and plan.preferred_viewpoint.get("allow_off_subject", True)
    )
    checks = {
        "subject_visible": allow_off_subject or (min_visible >= plan.quality_constraints.min_subject_completeness),
        "action_complete": allow_off_subject or (not peak_out),
        "composition_aligned": allow_off_subject or (composition.get("status", "PASS") == "PASS"),
        "no_subject_out_of_frame": allow_off_subject or (min_visible > 0.0 and not peak_out),
        "motion_smooth": (
            motion.get("status", "PASS") == "PASS"
            and motion.get("overshoot_count", 0) <= 1
            and motion.get("reversal_count", 0) <= 1
        ),
        "fov_stable": motion.get("fov_oscillation_count", 0) == 0,
        "no_spherical_hazard": not bool(composition.get("spherical_hazards")),
        "visual_horizon_level": visual_horizon.get("status", "PASS") != "FAIL" and not horizon_gap,
        "sampling_adequate": sampling.get("status", "PASS") != "FAIL" and not sampling.get("upsampling_required", False),
        "av_sync_within_one_frame": True if av_frames is None else av_frames <= 1.0,
    }

    rework_route = "NONE"
    reasons = []
    if not checks["no_subject_out_of_frame"] or not checks["action_complete"]:
        rework_route = "ADJUST_VIEWPOINT"
        reasons.append("subject visibility or peak action completeness failed")
    elif not checks["visual_horizon_level"]:
        rework_route = "ADJUST_VIEWPOINT"
        reasons.append("rendered frame visual horizon tilt exceeds 15 deg")
    elif not checks["motion_smooth"] or not checks["fov_stable"]:
        rework_route = "SMOOTH_MOTION"
        reasons.append("camera motion smoothness, overshoot or FOV stability failed")
    elif not checks["composition_aligned"] or not checks["no_spherical_hazard"]:
        rework_route = "ADJUST_VIEWPOINT"
        reasons.append("composition or panoramic seam/pole safety check flagged")
    elif not checks["sampling_adequate"]:
        rework_route = "WIDEN_FOV_OR_DOWNSCALE"
        reasons.append("source pixel sampling ratio below 1.0x")
    elif not checks["av_sync_within_one_frame"] or technical.get("status") == "FAIL":
        rework_route = "TECHNICAL_FAIL"
        reasons.append("technical QA or A/V sync failed")

    status = "PASS" if all(checks.values()) else (
        "FAIL" if rework_route in ("ADJUST_VIEWPOINT", "SMOOTH_MOTION", "TECHNICAL_FAIL")
        else "PASS_WITH_GAP"
    )
    return {
        "schema": "org.ovolab.vidovo.shot-critic/1",
        "shot_id": plan.shot_id,
        "status": status,
        "checks": checks,
        "av_sync_error_frames": round(av_frames, 4) if av_frames is not None else None,
        "rework_route": rework_route,
        "reasons": reasons,
    }
