from __future__ import annotations

import math
from concurrent.futures import CancelledError
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from uep.media import SphericalStream
from uep.reproject import perspective_rays, render_perspective
from uep.spatial import quaternion_from_euler, quaternion_to_matrix


@dataclass(frozen=True)
class ColorTarget:
    name: str
    hue_min: Optional[float] = None
    hue_max: Optional[float] = None
    saturation_min: float = 0
    saturation_max: float = 1
    value_min: float = 0
    value_max: float = 1
    min_area: int = 3
    min_area_fraction: float = 0.0


WHITE_TARGET = ColorTarget("white_subject", saturation_max=0.2, value_min=0.8, min_area=2)
RED_TARGET = ColorTarget("red_subject", saturation_min=0.45, value_min=0.25, min_area=4, min_area_fraction=0.0005)
BLUE_TARGET = ColorTarget("blue_subject", saturation_min=0.45, value_min=0.25, min_area=4, min_area_fraction=0.0005)


def _hsv(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    values = rgb.astype(np.float64) / 255
    maximum = values.max(axis=-1)
    minimum = values.min(axis=-1)
    delta = maximum - minimum
    saturation = np.divide(delta, maximum, out=np.zeros_like(delta), where=maximum > 1e-12)
    hue = np.zeros_like(maximum)
    nonzero = delta > 1e-12
    red, green, blue = values[..., 0], values[..., 1], values[..., 2]
    max_red = (maximum == red) & nonzero
    max_green = (maximum == green) & nonzero & ~max_red
    max_blue = (maximum == blue) & nonzero & ~max_red & ~max_green
    hue[max_red] = ((green - blue)[max_red] / delta[max_red]) % 6
    hue[max_green] = (blue - red)[max_green] / delta[max_green] + 2
    hue[max_blue] = (red - green)[max_blue] / delta[max_blue] + 4
    hue /= 6
    return hue, saturation, maximum


def _components(mask: np.ndarray) -> List[np.ndarray]:
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    components = []
    for y, x in zip(*np.nonzero(mask)):
        if visited[y, x]:
            continue
        stack = [(y, x)]
        visited[y, x] = True
        points = []
        while stack:
            cy, cx = stack.pop()
            points.append((cy, cx))
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
                ny, nx = cy + dy, cx + dx
                if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not visited[ny, nx]:
                    visited[ny, nx] = True
                    stack.append((ny, nx))
        components.append(np.asarray(points, dtype=np.int64))
    return components


def _view_directions() -> Dict[str, np.ndarray]:
    return {
        "front": np.array([1.0, 0, 0, 0]),
        "right": quaternion_from_euler(yaw_rad=math.pi / 2),
        "back": quaternion_from_euler(yaw_rad=math.pi),
        "left": quaternion_from_euler(yaw_rad=-math.pi / 2),
    }


def detect_spherical_subjects(
    rgb: np.ndarray,
    target: ColorTarget,
    media_time_ns: int,
) -> List[dict]:
    detections = []
    for view_name, quaternion in _view_directions().items():
        view = render_perspective(rgb, 180, 90, math.pi / 2, quaternion)
        hue, saturation, value = _hsv(view)
        mask = (
            (saturation >= target.saturation_min)
            & (saturation <= target.saturation_max)
            & (value >= target.value_min)
            & (value <= target.value_max)
        )
        if target.name == "red_subject":
            mask &= (hue < 0.06) | (hue > 0.94)
        elif target.name == "blue_subject":
            mask &= (hue > 0.48) & (hue < 0.75)
        if target.hue_min is not None:
            mask &= hue >= target.hue_min
        if target.hue_max is not None:
            mask &= hue <= target.hue_max
        height, width = mask.shape
        rays = perspective_rays(width, height, math.pi / 2)
        directions = np.einsum("...i,ji->...j", rays, quaternion_to_matrix(quaternion), optimize=False)
        components = sorted(_components(mask), key=len, reverse=True)[:3]
        min_area = max(target.min_area, math.ceil(width * height * target.min_area_fraction))
        for component in components:
            if len(component) < min_area:
                continue
            ys, xs = component[:, 0], component[:, 1]
            component_directions = directions[ys, xs]
            center = component_directions.mean(axis=0)
            center /= np.linalg.norm(center)
            dot = np.clip(np.einsum("ij,j->i", component_directions, center), -1, 1)
            radius = float(np.max(np.arccos(dot)))
            detections.append(
                {
                    "subject_hint": target.name,
                    "media_time_ns": media_time_ns,
                    "direction_xyz": center.tolist(),
                    "direction_wxyz": center.tolist(),
                    "angular_radius_rad": radius,
                    "area_px": len(component),
                    "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
                    "view": view_name,
                    "observation_type": "DETECTION",
                    "signal_strength": min(1.0, len(component) / (width * height * 0.05)),
                    "confidence": None,
                    "status": "UNVERIFIED",
                }
            )
    return _deduplicate_detections(detections)


def _angular_distance(left: List[float], right: List[float]) -> float:
    dot = min(1.0, max(-1.0, float(np.dot(left, right))))
    return float(np.arccos(dot))


def _deduplicate_detections(detections: List[dict]) -> List[dict]:
    result = []
    for detection in sorted(detections, key=lambda item: (item["angular_radius_rad"], -item["signal_strength"])):
        if all(
            _angular_distance(detection["direction_xyz"], item["direction_xyz"]) >= 0.05
            for item in result
        ):
            result.append(detection)
    return result


def detect_spherical_subject_range(
    stream: SphericalStream,
    target: ColorTarget,
    sample_interval_ns: int = 200_000_000,
    start_ns: int = 0,
    end_ns: int | None = None,
    cancelled=None,
) -> list[dict]:
    if sample_interval_ns <= 0:
        raise ValueError("sample interval must be positive")
    end_ns = stream.duration_ns if end_ns is None else min(end_ns, stream.duration_ns)
    if start_ns < 0 or end_ns <= start_ns:
        raise ValueError("detection range must be positive and non-empty")
    cancelled = cancelled or (lambda: False)
    detections = []
    first_sample_ns = (
        (start_ns + sample_interval_ns - 1) // sample_interval_ns * sample_interval_ns
    )
    for media_time_ns in range(first_sample_ns, end_ns, sample_interval_ns):
        if cancelled():
            raise CancelledError("spherical subject detection cancelled")
        frame = stream.read_frame(media_time_ns)
        detections.extend(detect_spherical_subjects(frame.rgb, target, media_time_ns))
    return detections


def track_spherical_detections(
    detections,
    target_name: str,
    sample_interval_ns: int,
) -> dict:
    tracks: List[dict] = []
    for detection in sorted(detections, key=lambda item: item["media_time_ns"]):
        media_time_ns = detection["media_time_ns"]
        best = None
        best_distance = 0.35
        for track in tracks:
            if track["observations"][-1]["media_time_ns"] == media_time_ns:
                continue
            distance = _angular_distance(track["observations"][-1]["direction_wxyz"], detection["direction_wxyz"])
            if distance < best_distance:
                best, best_distance = track, distance
        if best is None:
            best = {
                "subject_id": f"subject_{len(tracks) + 1:02d}",
                "subject_hint": target_name,
                "observations": [],
            }
            tracks.append(best)
        best["observations"].append(detection)
    summaries = []
    for track in tracks:
        observations = track["observations"]
        expanded = []
        for previous, following in zip(observations, observations[1:]):
            expanded.append(previous)
            gap = following["media_time_ns"] - previous["media_time_ns"]
            if gap > sample_interval_ns * 1.5:
                expanded.append(
                    {
                        **previous,
                        "media_time_ns": previous["media_time_ns"] + sample_interval_ns,
                        "observation_type": "PREDICTION",
                        "visibility": "PREDICTED",
                        "signal_strength": None,
                    }
                )
        expanded.append(observations[-1])
        detection_count = sum(item["observation_type"] == "DETECTION" for item in expanded)
        summaries.append(
            {
                "subject_id": track["subject_id"],
                "subject_hint": track["subject_hint"],
                "start_ns": observations[0]["media_time_ns"],
                "end_ns": observations[-1]["media_time_ns"],
                "detection_count": detection_count,
                "prediction_count": len(expanded) - detection_count,
                "visibility_ratio": detection_count / len(expanded),
                "observations": expanded,
                "status": "UNVERIFIED",
            }
        )
    return {
        "schema": "uep.subject-tracking/1",
        "target": target_name,
        "sample_interval_ns": sample_interval_ns,
        "track_count": len(summaries),
        "identity_switches": max(0, len(summaries) - 1),
        "tracks": summaries,
        "status": "UNVERIFIED",
    }


def track_spherical_subjects(
    stream: SphericalStream,
    target: ColorTarget,
    sample_interval_ns: int = 200_000_000,
) -> dict:
    detections = detect_spherical_subject_range(
        stream, target, sample_interval_ns
    )
    return track_spherical_detections(detections, target.name, sample_interval_ns)
