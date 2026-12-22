"""Deterministic IMU horizon leveling and image-based visual horizon tilt inspection."""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from uep.spatial import (
    VirtualCamera,
    VirtualCameraKeyframe,
    normalize_quaternion,
    quaternion_conjugate,
    quaternion_from_euler,
    quaternion_multiply,
    quaternion_to_matrix,
    slerp,
)


def _quaternion_from_two_vectors(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Minimal rotation quaternion (wxyz) rotating unit vector source onto unit vector target."""
    u = source / max(1e-12, float(np.linalg.norm(source)))
    v = target / max(1e-12, float(np.linalg.norm(target)))
    dot = max(-1.0, min(1.0, float(np.dot(u, v))))
    if dot > 1.0 - 1e-10:
        return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)
    if dot < -1.0 + 1e-10:
        axis = np.cross(u, np.array([1.0, 0.0, 0.0], dtype=np.float64))
        if float(np.linalg.norm(axis)) < 1e-6:
            axis = np.cross(u, np.array([0.0, 0.0, 1.0], dtype=np.float64))
        axis /= float(np.linalg.norm(axis))
        return np.array([0.0, axis[0], axis[1], axis[2]], dtype=np.float64)
    cross = np.cross(u, v)
    q = np.array([1.0 + dot, cross[0], cross[1], cross[2]], dtype=np.float64)
    return normalize_quaternion(q)


def level_quaternion_from_pose(pose_wxyz: Sequence[float]) -> np.ndarray:
    """Strip heading yaw from body pose and return roll/pitch leveling quaternion (wxyz)."""
    q = normalize_quaternion(pose_wxyz)
    rot = quaternion_to_matrix(q)
    # World-up expressed in camera body frame is rot^T * [0, 1, 0] = rot[1, :].
    world_up_in_body = rot[1, :]
    # Rotate camera body frame so its up axis aligns with world up [0, 1, 0], preserving yaw.
    return _quaternion_from_two_vectors(world_up_in_body, np.array([0.0, 1.0, 0.0], dtype=np.float64))


def estimate_level_quaternions_from_imu(
    samples: Sequence[dict[str, Any]],
    *,
    complementary_alpha: float = 0.94,
) -> list[tuple[int, np.ndarray]]:
    """Compute per-timestamp horizon-leveling quaternions from pose or accel+gyro IMU samples."""
    ordered = sorted(
        (s for s in samples if s.get("media_time_ns") is not None),
        key=lambda item: int(item["media_time_ns"]),
    )
    if not ordered:
        return []

    # Path A: direct fused pose quaternions (e.g. OpenOSV dense IMU CSV).
    if any(s.get("pose_quaternion_wxyz") for s in ordered):
        result = []
        for s in ordered:
            pose = s.get("pose_quaternion_wxyz")
            if pose and len(pose) == 4:
                result.append((int(s["media_time_ns"]), level_quaternion_from_pose(pose)))
        return result

    # Path B: accelerometer + gyroscope Mahony/complementary gravity tracking.
    gravity = None
    result = []
    prev_time_ns: int | None = None
    for s in ordered:
        t_ns = int(s["media_time_ns"])
        accl = s.get("accl")
        gyro = s.get("gyro")
        if accl is None or len(accl) != 3:
            continue
        acc_vec = np.asarray(accl, dtype=np.float64)
        acc_norm = float(np.linalg.norm(acc_vec))
        if acc_norm < 1e-6:
            continue
        acc_unit = acc_vec / acc_norm

        if gravity is None:
            gravity = acc_unit
        else:
            predicted = gravity.copy()
            if gyro is not None and len(gyro) == 3 and prev_time_ns is not None:
                dt = (t_ns - prev_time_ns) / 1_000_000_000
                if 0.0 < dt <= 0.5:
                    omega = np.asarray(gyro, dtype=np.float64)
                    # Rotate gravity opposite to body angular rate: dg/dt = -omega x g.
                    predicted = predicted - np.cross(omega, predicted) * dt
                    p_norm = float(np.linalg.norm(predicted))
                    if p_norm > 1e-9:
                        predicted /= p_norm
            blended = complementary_alpha * predicted + (1.0 - complementary_alpha) * acc_unit
            b_norm = float(np.linalg.norm(blended))
            gravity = blended / b_norm if b_norm > 1e-9 else acc_unit

        # Align measured upward gravity reaction vector onto canonical +Y up.
        q_level = _quaternion_from_two_vectors(gravity, np.array([0.0, 1.0, 0.0], dtype=np.float64))
        result.append((t_ns, q_level))
        prev_time_ns = t_ns
    return result


def _interpolate_level_quaternion(
    level_track: Sequence[tuple[int, np.ndarray]],
    media_time_ns: int,
) -> np.ndarray:
    if media_time_ns <= level_track[0][0]:
        return level_track[0][1]
    if media_time_ns >= level_track[-1][0]:
        return level_track[-1][1]
    # Binary search bracketing interval.
    lo, hi = 0, len(level_track) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if level_track[mid][0] <= media_time_ns:
            lo = mid
        else:
            hi = mid
    t0, q0 = level_track[lo]
    t1, q1 = level_track[hi]
    if t1 <= t0:
        return q0
    frac = (media_time_ns - t0) / (t1 - t0)
    return slerp(q0, q1, frac)


def apply_horizon_leveling(
    camera: VirtualCamera,
    sensor_samples: Sequence[dict[str, Any]],
) -> tuple[VirtualCamera, dict[str, Any]]:
    """Apply IMU-derived gravity horizon leveling onto a VirtualCamera trajectory."""
    level_track = estimate_level_quaternions_from_imu(sensor_samples)
    if not level_track:
        return camera, {
            "schema": "uep.horizon-leveling/1",
            "status": "UNAVAILABLE",
            "reason": "no IMU pose or accelerometer samples available",
            "applied": False,
            "max_correction_deg": 0.0,
            "mean_correction_deg": 0.0,
        }

    leveled_keyframes = []
    corrections_deg = []
    for kf in camera.keyframes:
        q_level = _interpolate_level_quaternion(level_track, kf.media_time_ns)
        # Apply inverse tilt correction in spherical world coordinates before virtual camera look pose.
        q_corr = normalize_quaternion(quaternion_multiply(quaternion_conjugate(q_level), kf.quaternion_wxyz))
        angle = 2.0 * math.acos(min(1.0, abs(float(q_level[0]))))
        corrections_deg.append(math.degrees(angle))
        leveled_keyframes.append(
            VirtualCameraKeyframe(
                media_time_ns=kf.media_time_ns,
                quaternion_wxyz=q_corr.tolist(),
                hfov_rad=kf.hfov_rad,
            )
        )

    leveled_camera = camera.model_copy(
        update={"keyframes": leveled_keyframes, "reference_frame": "horizon"}
    )
    return leveled_camera, {
        "schema": "uep.horizon-leveling/1",
        "status": "APPLIED",
        "applied": True,
        "sample_count": len(level_track),
        "max_correction_deg": round(max(corrections_deg, default=0.0), 3),
        "mean_correction_deg": round(float(np.mean(corrections_deg)) if corrections_deg else 0.0, 3),
    }


def _sky_boundary_tilt(rgb: np.ndarray) -> tuple[float, float] | None:
    """Estimate horizon tilt from the sky-to-ground boundary line via robust least squares."""
    step = max(1, min(rgb.shape[0], rgb.shape[1]) // 180)
    small = rgb[::step, ::step].astype(np.float64) / 255.0
    h, w, _ = small.shape
    r, g, b = small[..., 0], small[..., 1], small[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    sat = np.divide(mx - mn, mx, out=np.zeros_like(mx), where=mx > 1e-6)
    # Sky mask: blue sky or bright low-saturation overcast sky.
    is_sky = ((b > r + 0.08) & (b > 0.45)) | ((mx > 0.72) & (sat < 0.22))
    sky_frac = float(np.mean(is_sky))
    if not (0.08 <= sky_frac <= 0.85):
        return None
    # A real sky-to-ground horizon can be steeply tilted on tilted action mounts; reject only
    # when the sky is overwhelmingly at the bottom (upside-down bright floor/road).
    top_sky_frac = float(np.mean(is_sky[: max(1, h // 2), :]))
    bottom_sky_frac = float(np.mean(is_sky[max(1, h // 2) :, :]))
    if bottom_sky_frac > top_sky_frac + 0.15:
        return None
    # Measure sky-to-ground boundary orientation from the spatial gradient of the smoothed sky mask.
    sf = is_sky.astype(np.float64)
    # Box-blur 5x5 for clean boundary normal.
    padded = np.pad(sf, 2, mode="edge")
    blur = sum(
        padded[dy:dy + h, dx:dx + w]
        for dy in range(5) for dx in range(5)
    ) / 25.0
    gx = blur[1:-1, 2:] - blur[1:-1, :-2]
    gy = blur[2:, 1:-1] - blur[:-2, 1:-1]
    mag = np.hypot(gx, gy)
    boundary = mag > 0.12
    if int(np.sum(boundary)) < max(18, w // 4):
        return None
    # Boundary normal points away from sky (approx downward when level: gx=0, gy<0 -> tilt=0).
    nx = float(np.sum(gx[boundary]))
    ny = float(np.sum(gy[boundary]))
    norm = math.hypot(nx, ny)
    total_mag = float(np.sum(mag[boundary]))
    coherence = norm / max(1e-12, total_mag)
    if coherence < 0.45:
        return None
    # When level with sky on top, sf drops downward -> gy < 0, gx ~ 0 -> normal = (0, -1).
    # Angle of normal from (0, -1): atan2(nx, -ny).
    tilt_deg = math.degrees(math.atan2(nx, -ny))
    # Wrap to [-90, 90] for horizon tilt magnitude.
    if tilt_deg > 90.0:
        tilt_deg -= 180.0
    elif tilt_deg < -90.0:
        tilt_deg += 180.0
    # Allow detecting severe camera roll up to 78 deg when boundary coherence is strong (>= 0.62);
    # otherwise cap at 55 deg to avoid misreading vertical walls/poles as a horizon.
    max_tilt = 78.0 if coherence >= 0.62 else 55.0
    if abs(tilt_deg) > max_tilt:
        return None
    return tilt_deg, min(1.0, coherence)


def estimate_spherical_horizon_quaternion(erp_rgb: np.ndarray) -> dict[str, Any]:
    """Estimate a 3D world-up leveling quaternion from a full 360x180 equirectangular frame.

    Unlike 2D perspective tilt estimation (which breaks past ~55 deg roll), an equirectangular
    sphere captures the entire sky dome and ground hemisphere simultaneously. Computing the
    solid-angle-weighted dipole between sky and non-sky unit vectors recovers arbitrary 0-180 deg
    mounting tilt without requiring IMU telemetry.
    """
    if erp_rgb.ndim != 3 or erp_rgb.shape[0] < 16 or erp_rgb.shape[1] < 32:
        return {
            "schema": "uep.spherical-horizon/1",
            "status": "UNAVAILABLE",
            "method": "spherical_sky_dipole",
            "tilt_deg": 0.0,
            "confidence": 0.0,
            "sky_fraction": 0.0,
            "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
        }

    step = max(1, min(erp_rgb.shape[0], erp_rgb.shape[1]) // 128)
    small = erp_rgb[::step, ::step].astype(np.float64) / 255.0
    h, w, _ = small.shape
    r, g, b = small[..., 0], small[..., 1], small[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    sat = np.divide(mx - mn, mx, out=np.zeros_like(mx), where=mx > 1e-6)
    is_sky = ((b > r + 0.07) & (b > 0.42)) | ((mx > 0.82) & (sat < 0.15))

    # Build spherical unit direction grid matching uep.reproject optical ERP conventions:
    # u in [0, 1] -> lon in [-pi, pi], v in [0, 1] -> lat in [-pi/2, +pi/2] (-Y is sky/up, +Y is ground/down).
    v_coords = (np.arange(h, dtype=np.float64) + 0.5) / h
    u_coords = (np.arange(w, dtype=np.float64) + 0.5) / w
    lat = (v_coords - 0.5) * math.pi  # (h,): top row v=0 -> -pi/2 (-Y sky)
    lon = (u_coords - 0.5) * (2.0 * math.pi)  # (w,)
    cos_lat = np.cos(lat)[:, None]
    sin_lat = np.sin(lat)[:, None]
    sin_lon = np.sin(lon)[None, :]
    cos_lon = np.cos(lon)[None, :]

    solid_w = np.broadcast_to(np.maximum(1e-6, cos_lat), (h, w))
    dx = cos_lat * sin_lon
    dy = np.broadcast_to(sin_lat, (h, w))
    dz = cos_lat * cos_lon

    total_w = float(np.sum(solid_w))
    sky_w = float(np.sum(solid_w[is_sky]))
    ground_mask = ~is_sky
    ground_w = float(np.sum(solid_w[ground_mask]))
    sky_frac = sky_w / max(1e-12, total_w)

    if not (0.10 <= sky_frac <= 0.85) or sky_w <= 1e-6 or ground_w <= 1e-6:
        return {
            "schema": "uep.spherical-horizon/1",
            "status": "UNAVAILABLE",
            "method": "spherical_sky_dipole",
            "tilt_deg": 0.0,
            "confidence": 0.0,
            "sky_fraction": round(sky_frac, 4),
            "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
        }

    sky_vec = np.array(
        [
            float(np.sum(solid_w[is_sky] * dx[is_sky])) / sky_w,
            float(np.sum(solid_w[is_sky] * dy[is_sky])) / sky_w,
            float(np.sum(solid_w[is_sky] * dz[is_sky])) / sky_w,
        ],
        dtype=np.float64,
    )
    ground_vec = np.array(
        [
            float(np.sum(solid_w[ground_mask] * dx[ground_mask])) / ground_w,
            float(np.sum(solid_w[ground_mask] * dy[ground_mask])) / ground_w,
            float(np.sum(solid_w[ground_mask] * dz[ground_mask])) / ground_w,
        ],
        dtype=np.float64,
    )
    dipole = sky_vec - ground_vec
    separation = float(np.linalg.norm(dipole))
    # For a clean hemisphere split, sky_vec norm ~ 0.5 and ground_vec norm ~ 0.5 -> separation ~ 1.0.
    confidence = max(0.0, min(1.0, (separation - 0.18) / 0.65))
    if separation < 0.25 or confidence < 0.25:
        return {
            "schema": "uep.spherical-horizon/1",
            "status": "UNAVAILABLE",
            "method": "spherical_sky_dipole",
            "tilt_deg": 0.0,
            "confidence": round(confidence, 4),
            "sky_fraction": round(sky_frac, 4),
            "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
        }

    sky_unit = dipole / separation
    canonical_sky = np.array([0.0, -1.0, 0.0], dtype=np.float64)
    tilt_rad = math.acos(max(-1.0, min(1.0, float(np.dot(sky_unit, canonical_sky)))))
    tilt_deg = math.degrees(tilt_rad)
    q_level = _quaternion_from_two_vectors(sky_unit, canonical_sky)
    return {
        "schema": "uep.spherical-horizon/1",
        "status": "ESTIMATED",
        "method": "spherical_sky_dipole",
        "tilt_deg": round(tilt_deg, 2),
        "confidence": round(confidence, 4),
        "sky_fraction": round(sky_frac, 4),
        "world_up_in_camera": [round(float(v), 5) for v in sky_unit],
        "quaternion_wxyz": [round(float(v), 6) for v in q_level],
    }


def apply_spherical_visual_horizon_leveling(
    camera: VirtualCamera,
    erp_rgb: np.ndarray,
    *,
    min_tilt_deg: float = 3.0,
    max_tilt_deg: float = 78.0,
    min_confidence: float = 0.55,
) -> tuple[VirtualCamera, dict[str, Any]]:
    """Level a VirtualCamera trajectory using 360-sphere visual sky/ground dipole when IMU is absent."""
    est = estimate_spherical_horizon_quaternion(erp_rgb)
    if (
        est["status"] != "ESTIMATED"
        or est["confidence"] < min_confidence
        or est["tilt_deg"] < min_tilt_deg
        or est["tilt_deg"] > max_tilt_deg
    ):
        return camera, {
            "schema": "uep.horizon-leveling/1",
            "status": "SKIPPED" if est["status"] == "ESTIMATED" else "UNAVAILABLE",
            "method": "spherical_sky_dipole",
            "applied": False,
            "tilt_deg": est["tilt_deg"],
            "confidence": est["confidence"],
            "max_correction_deg": 0.0,
            "mean_correction_deg": 0.0,
        }

    q_level = normalize_quaternion(est["quaternion_wxyz"])
    q_inv = quaternion_conjugate(q_level)
    leveled_keyframes = [
        VirtualCameraKeyframe(
            media_time_ns=kf.media_time_ns,
            quaternion_wxyz=normalize_quaternion(quaternion_multiply(q_inv, kf.quaternion_wxyz)).tolist(),
            hfov_rad=kf.hfov_rad,
        )
        for kf in camera.keyframes
    ]
    leveled_camera = camera.model_copy(
        update={"keyframes": leveled_keyframes, "reference_frame": "horizon"}
    )
    return leveled_camera, {
        "schema": "uep.horizon-leveling/1",
        "status": "APPLIED",
        "method": "spherical_sky_dipole",
        "applied": True,
        "tilt_deg": est["tilt_deg"],
        "confidence": est["confidence"],
        "max_correction_deg": est["tilt_deg"],
        "mean_correction_deg": est["tilt_deg"],
    }


def estimate_image_horizon_tilt_deg(rgb: np.ndarray) -> dict[str, Any]:
    """Pure-NumPy visual horizon/structural tilt detector combining sky-boundary and edge orientation."""
    if rgb.ndim != 3 or rgb.shape[0] < 16 or rgb.shape[1] < 16:
        return {"tilt_deg": 0.0, "abs_tilt_deg": 0.0, "confidence": 0.0, "status": "UNCHECKED", "method": "none"}

    sky_est = _sky_boundary_tilt(rgb)
    if sky_est is not None:
        tilt_deg, conf = sky_est
        abs_tilt = abs(tilt_deg)
        status = "FAIL" if (conf >= 0.55 and abs_tilt >= 15.0) else (
            "PASS_WITH_GAP" if (conf >= 0.45 and abs_tilt >= 7.0) else "PASS"
        )
        return {
            "tilt_deg": round(tilt_deg, 2),
            "abs_tilt_deg": round(abs_tilt, 2),
            "confidence": round(conf, 4),
            "status": status,
            "method": "sky_boundary_normal",
        }

    # Fallback: gradient orientation histogram modulo 90 deg for indoor/non-sky scenes.
    step = max(1, min(rgb.shape[0], rgb.shape[1]) // 180)
    gray = rgb[::step, ::step].astype(np.float64).mean(axis=2)
    gx = gray[1:-1, 2:] - gray[1:-1, :-2]
    gy = gray[2:, 1:-1] - gray[:-2, 1:-1]
    mag = np.hypot(gx, gy)
    threshold = float(np.percentile(mag, 85))
    strong = mag > max(threshold, 8.0)
    if int(np.sum(strong)) < 25:
        return {"tilt_deg": 0.0, "abs_tilt_deg": 0.0, "confidence": 0.0, "status": "UNCHECKED", "method": "edge_hist"}

    angles_deg = (np.degrees(np.arctan2(gy[strong], gx[strong])) - 90.0) % 90.0
    angles_deg = np.where(angles_deg > 45.0, angles_deg - 90.0, angles_deg)
    weights = mag[strong]

    bins = np.linspace(-45.0, 45.0, 91)
    hist, edges = np.histogram(angles_deg, bins=bins, weights=weights)
    kernel = np.array([0.25, 0.5, 0.25], dtype=np.float64)
    smooth = np.convolve(hist, kernel, mode="same")
    peak_idx = int(np.argmax(smooth))
    tilt_deg = float(0.5 * (edges[peak_idx] + edges[peak_idx + 1]))

    lo = max(0, peak_idx - 4)
    hi = min(len(hist), peak_idx + 5)
    concentration = float(np.sum(hist[lo:hi]) / max(1e-12, float(np.sum(hist))))
    confidence = round(max(0.0, min(1.0, (concentration - 0.12) / 0.45)), 4)
    abs_tilt = abs(tilt_deg)
    status = "FAIL" if (confidence >= 0.40 and abs_tilt >= 15.0) else (
        "PASS_WITH_GAP" if (confidence >= 0.35 and abs_tilt >= 7.0) else "PASS"
    )
    return {
        "tilt_deg": round(tilt_deg, 2),
        "abs_tilt_deg": round(abs_tilt, 2),
        "confidence": confidence,
        "status": status,
        "method": "edge_hist",
    }
