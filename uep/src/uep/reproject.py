from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from uep.spatial import quaternion_to_matrix


def equirectangular_direction(u: float, v: float) -> np.ndarray:
    longitude = (np.asarray(u) - 0.5) * 2 * math.pi
    latitude = (np.asarray(v) - 0.5) * math.pi
    cos_latitude = np.cos(latitude)
    return np.stack(
        (
            cos_latitude * np.sin(longitude),
            np.sin(latitude),
            cos_latitude * np.cos(longitude),
        ),
        axis=-1,
    )


def direction_to_equirectangular(direction: Sequence[float]) -> tuple[float, float]:
    vector = np.asarray(direction, dtype=np.float64)
    if vector.shape != (3,) or not np.isfinite(vector).all() or np.linalg.norm(vector) < 1e-12:
        raise ValueError("direction must be a finite non-zero XYZ vector")
    vector /= np.linalg.norm(vector)
    x, y, z = vector
    u = np.arctan2(x, z) / (2 * math.pi) + 0.5
    v = np.arcsin(np.clip(y, -1, 1)) / math.pi + 0.5
    return float(u), float(v)


def direction_field(width: int, height: int) -> np.ndarray:
    u = (np.arange(width, dtype=np.float64) + 0.5) / width
    v = (np.arange(height, dtype=np.float64) + 0.5) / height
    red = np.broadcast_to(u[None, :], (height, width))
    green = np.broadcast_to(v[:, None], (height, width))
    blue = np.full((height, width), 0.5)
    return np.rint(np.stack((red, green, blue), axis=-1) * 255).astype(np.uint8)


def perspective_rays(width: int, height: int, hfov_rad: float) -> np.ndarray:
    if width <= 0 or height <= 0:
        raise ValueError("output dimensions must be positive")
    if not 0 < hfov_rad < math.pi:
        raise ValueError("horizontal field of view must be between zero and pi")
    focal = width / (2 * math.tan(hfov_rad / 2))
    x = (np.arange(width, dtype=np.float64) + 0.5 - width / 2) / focal
    y = (np.arange(height, dtype=np.float64) + 0.5 - height / 2) / focal
    xx, yy = np.meshgrid(x, y)
    rays = np.stack((xx, yy, np.ones_like(xx)), axis=-1)
    return rays / np.linalg.norm(rays, axis=-1, keepdims=True)


def _bilinear_sample_equirectangular(image: np.ndarray, directions: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    x, y, z = directions[..., 0], directions[..., 1], directions[..., 2]
    longitude = np.arctan2(x, z)
    latitude = np.arcsin(np.clip(y, -1, 1))
    sample_x = (longitude / (2 * math.pi) + 0.5) * width - 0.5
    sample_y = (latitude / math.pi + 0.5) * height - 0.5

    floor_x = np.floor(sample_x)
    floor_y = np.floor(sample_y)
    fraction_x = (sample_x - floor_x)[..., None]
    fraction_y = (sample_y - floor_y)[..., None]
    x0 = floor_x.astype(np.int64) % width
    x1 = (x0 + 1) % width
    y0 = np.clip(floor_y.astype(np.int64), 0, height - 1)
    y1 = np.clip(y0 + 1, 0, height - 1)

    source = image.astype(np.float64)
    top = source[y0, x0] * (1 - fraction_x) + source[y0, x1] * fraction_x
    bottom = source[y1, x0] * (1 - fraction_x) + source[y1, x1] * fraction_x
    return top * (1 - fraction_y) + bottom * fraction_y


def render_perspective(
    equirectangular_image: np.ndarray,
    width: int,
    height: int,
    hfov_rad: float,
    sphere_from_camera: Sequence[float],
) -> np.ndarray:
    image = np.asarray(equirectangular_image)
    if image.ndim != 3 or image.shape[2] != 3:
        raise ValueError("expected an HxWx3 equirectangular RGB image")
    rays = perspective_rays(width, height, hfov_rad)
    rotation = quaternion_to_matrix(sphere_from_camera)
    directions = np.einsum("...i,ji->...j", rays, rotation, optimize=False)
    sampled = _bilinear_sample_equirectangular(image, directions)
    return np.clip(np.rint(sampled), 0, 255).astype(np.uint8)


def estimate_effective_horizontal_samples(source_width: int, hfov_rad: float) -> float:
    return source_width * hfov_rad / (2 * math.pi)
