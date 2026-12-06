from __future__ import annotations

import numpy as np

from uep.spatial import VirtualCamera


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


def evaluate_camera_motion(camera: VirtualCamera, max_angular_speed_rad_s: float) -> dict:
    speeds = []
    for start, end in zip(camera.keyframes, camera.keyframes[1:]):
        dt = (end.media_time_ns - start.media_time_ns) / 1_000_000_000
        dot = min(1.0, abs(float(np.dot(start.quaternion_wxyz, end.quaternion_wxyz))))
        angle = 2 * np.arccos(dot)
        speeds.append(float(angle / dt))
    maximum = max(speeds, default=0.0)
    issues = []
    if maximum > max_angular_speed_rad_s:
        issues.append(f"angular_speed {maximum:.6f} exceeds {max_angular_speed_rad_s:.6f} rad/s")
    return {
        "schema": "org.ovolab.vidovo.motion-critic/1",
        "status": "FAIL" if issues else "PASS",
        "max_angular_speed_rad_s": maximum,
        "issues": issues,
        "evaluation_kind": "OBJECTIVE_QUALITY_NOT_USER_PREFERENCE",
    }
