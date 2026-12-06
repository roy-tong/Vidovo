from __future__ import annotations

import statistics
from typing import List, Optional

import numpy as np

from uep.spatial import rotate_vector


def normalize_imu_samples(samples, sensor_from_body: Optional[List[float]] = None) -> dict:
    normalized = []
    missing_gyro = 0
    missing_accl = 0
    for sample in sorted(samples, key=lambda item: item.get("media_time_ns", round(item.get("timestamp_ms", 0) * 1_000_000))):
        media_time_ns = sample.get("media_time_ns", round(sample.get("timestamp_ms", 0) * 1_000_000))
        gyro = sample.get("gyro")
        accl = sample.get("accl")
        missing_gyro += gyro is None
        missing_accl += accl is None
        if sensor_from_body is not None:
            gyro = rotate_vector(sensor_from_body, gyro).tolist() if gyro is not None else None
            accl = rotate_vector(sensor_from_body, accl).tolist() if accl is not None else None
        normalized.append(
            {
                "media_time_ns": media_time_ns,
                "gyro": list(gyro) if gyro is not None else None,
                "accl": list(accl) if accl is not None else None,
                "pose_quaternion_wxyz": sample.get("pose_quaternion_wxyz"),
            }
        )
    times = [sample["media_time_ns"] for sample in normalized]
    deltas = [later - earlier for earlier, later in zip(times, times[1:]) if later > earlier]
    sample_rate = 1_000_000_000 / statistics.median(deltas) if deltas else None
    return {
        "schema": "uep.imu-normalization-report/1",
        "samples": normalized,
        "sample_rate_hz": sample_rate,
        "gyro_unit": "rad/s",
        "accl_unit": "m/s^2",
        "coordinate_frame": "body" if sensor_from_body is not None else "sensor",
        "missing_gyro": missing_gyro,
        "missing_accl": missing_accl,
        "status": "UNAVAILABLE" if not normalized else ("DEGRADED" if missing_gyro or missing_accl else "AVAILABLE"),
    }


def extract_motion_features(samples: List[dict]) -> List[dict]:
    candidates = []
    for previous, current in zip(samples, samples[1:]):
        if previous.get("gyro") is None or current.get("gyro") is None or previous.get("accl") is None or current.get("accl") is None:
            continue
        dt = (current["media_time_ns"] - previous["media_time_ns"]) / 1_000_000_000
        if dt <= 0:
            continue
        gyro = np.asarray(current["gyro"], dtype=np.float64)
        previous_gyro = np.asarray(previous["gyro"], dtype=np.float64)
        accl = np.asarray(current["accl"], dtype=np.float64)
        previous_accl = np.asarray(previous["accl"], dtype=np.float64)
        gyro_norm = float(np.linalg.norm(gyro))
        accl_norm = float(np.linalg.norm(accl))
        angular_acceleration = float(np.linalg.norm((gyro - previous_gyro) / dt))
        jerk = float(np.linalg.norm((accl - previous_accl) / dt))
        impact = accl_norm > 20
        rotation = gyro_norm > 1
        if not (impact or rotation or angular_acceleration > 5):
            continue
        candidates.append(
            {
                "candidate_id": f"motion_{len(candidates) + 1:04d}",
                "source_range_ns": [previous["media_time_ns"], current["media_time_ns"]],
                "event": {"type": "sensor_motion", "description": "Unverified IMU motion candidate"},
                "features": {
                    "gyro_norm": gyro_norm,
                    "accl_norm": accl_norm,
                    "angular_acceleration": angular_acceleration,
                    "jerk": jerk,
                    "impact": impact,
                    "rotation": rotation,
                },
                "confidence": None,
                "evidence_refs": [],
                "status": "UNVERIFIED",
            }
        )
    return candidates
