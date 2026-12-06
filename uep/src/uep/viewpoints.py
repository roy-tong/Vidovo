from __future__ import annotations

import math
from typing import List

import numpy as np

from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler


def quaternion_from_direction(direction: List[float]) -> np.ndarray:
    x, y, z = direction
    if not np.isfinite([x, y, z]).all() or np.linalg.norm(direction) < 1e-12:
        raise ValueError("view direction must be finite and non-zero")
    return quaternion_from_euler(yaw_rad=math.atan2(x, z), pitch_rad=math.asin(y))


def follow_camera_for_track(track: dict, fov_degrees: float = 90) -> VirtualCamera:
    observations = sorted(track["observations"], key=lambda item: item["media_time_ns"])
    if not observations:
        raise ValueError("follow camera requires subject observations")
    keyframes = []
    for observation in observations:
        keyframes.append(
            VirtualCameraKeyframe(
                media_time_ns=observation["media_time_ns"],
                quaternion_wxyz=quaternion_from_direction(observation["direction_wxyz"]).tolist(),
                hfov_rad=math.radians(fov_degrees),
            )
        )
    return VirtualCamera(
        camera_id=f"vcam_follow_{track['subject_id']}",
        reference_frame="stabilized_sphere",
        keyframes=keyframes,
        stabilization_ref=track["subject_id"],
    )


def viewpoint_candidates(tracking_report: dict) -> List[dict]:
    tracks = tracking_report["tracks"]
    if not tracks:
        return []
    track = max(tracks, key=lambda item: item["detection_count"])
    follow = follow_camera_for_track(track)
    first = follow.keyframes[0]
    static = VirtualCamera(
        camera_id=f"vcam_static_{track['subject_id']}",
        reference_frame="stabilized_sphere",
        keyframes=[first.model_copy(deep=True)],
        stabilization_ref=track["subject_id"],
    )
    return [
        {
            "type": "static",
            "subject_id": track["subject_id"],
            "camera": static,
            "status": "UNVERIFIED",
        },
        {
            "type": "follow",
            "subject_id": track["subject_id"],
            "camera": follow,
            "status": "UNVERIFIED",
        },
    ]
