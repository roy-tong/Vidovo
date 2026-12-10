"""Frame size, perspective field of view and ERP sampling estimates."""

from __future__ import annotations

import math

from uep.spatial import VirtualCamera

# Initial horizontal field-of-view ranges in degrees for semantic camera moves.
FOV = {
    "Static": (75, 75),
    "Pan": (95, 95),
    "Zoom": (90, 75),
    "Follow": (85, 85),
    "Reveal": (85, 105),
}
MAX_EDITORIAL_HFOV_DEG = 120
MIN_SAMPLING_RATIO = 1.0


def output_dimensions(aspect_ratio: str) -> tuple[int, int]:
    return (1080, 1920) if aspect_ratio == "9:16" else (1920, 1080)


def vertical_fov(horizontal_rad: float, width: int, height: int) -> float:
    return 2 * math.atan(math.tan(horizontal_rad / 2) * height / width)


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


def fov_endpoints(action: str, source: tuple[int, int] | None, aspect_ratio: str) -> tuple[float, float]:
    if source is None and action in ("Static", "Follow", "Reveal"):
        if action == "Reveal":
            endpoints = (70, 95) if aspect_ratio == "9:16" else (80, 110)
        else:
            endpoints = (75, 75) if aspect_ratio == "9:16" else (90, 90)
        return tuple(map(math.radians, endpoints))

    start, end = FOV[action]
    if source is not None:
        # Widen both endpoints together where possible so the intended change survives.
        required = math.degrees(sampling_hfov_floor(source, aspect_ratio))
        delta = min(max(0, required - min(start, end)), MAX_EDITORIAL_HFOV_DEG - max(start, end))
        start += delta
        end += delta
    return math.radians(start), math.radians(end)


def assess_sampling(camera: VirtualCamera, source: tuple[int, int] | None, aspect_ratio: str) -> dict:
    if source is None:
        return {"status": "UNCHECKED", "reason": "source dimensions unavailable"}

    narrowest = min(keyframe.hfov_rad for keyframe in camera.keyframes)
    horizontal, vertical, vertical_rad = _sampling_ratio(narrowest, source, aspect_ratio)
    minimum = min(horizontal, vertical)
    return {
        "status": "PASS" if minimum + 1e-9 >= MIN_SAMPLING_RATIO else "PASS_WITH_GAP",
        "method": "ERP_ANGULAR_EXTENT_ESTIMATE",
        "source_dimensions": list(source),
        "output_dimensions": list(output_dimensions(aspect_ratio)),
        "initial_viewport_hfov_deg": math.degrees(camera.keyframes[0].hfov_rad),
        "min_hfov_deg": math.degrees(narrowest),
        "min_vfov_deg": math.degrees(vertical_rad),
        "source_ifov_deg_per_pixel": [360 / source[0], 180 / source[1]],
        "min_horizontal_sampling_ratio": horizontal,
        "min_vertical_sampling_ratio": vertical,
        "min_sampling_ratio": minimum,
        "upsampling_required": minimum + 1e-9 < MIN_SAMPLING_RATIO,
    }
