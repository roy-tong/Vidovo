from __future__ import annotations

import functools
import math
from typing import Any, Sequence

import numpy as np

from uep.reproject_native import sample_bilinear_lut_u8
from uep.spatial import normalize_quaternion, quaternion_to_matrix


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


def panini_rays(width: int, height: int, hfov_rad: float, d: float = 1.0) -> np.ndarray:
    """General Panini projection rays: preserves vertical lines with far less wide-angle edge stretching."""
    if width <= 0 or height <= 0:
        raise ValueError("output dimensions must be positive")
    if not 0 < hfov_rad < 2 * math.pi * 0.92:
        raise ValueError("horizontal field of view out of valid Panini range")
    d = max(0.0, float(d))
    half_lon = hfov_rad / 2.0
    max_x = (d + 1.0) * math.sin(half_lon) / (d + math.cos(half_lon))
    scale = (width / 2.0) / max_x
    hx = (np.arange(width, dtype=np.float64) + 0.5 - width / 2.0) / scale
    hy = (np.arange(height, dtype=np.float64) + 0.5 - height / 2.0) / scale
    xx, yy = np.meshgrid(hx, hy)

    # Inverse Panini: solve for cylindrical longitude phi from xx = (d+1)*sin(phi)/(d+cos(phi))
    k = xx / (d + 1.0)
    k2 = k * k
    disc = np.clip(1.0 + k2 * (1.0 - d * d), 0.0, None)
    cos_phi = (-d * k2 + np.sqrt(disc)) / (1.0 + k2)
    cos_phi = np.clip(cos_phi, -1.0, 1.0)
    sin_phi = k * (d + cos_phi)
    # Height mapping: y_cyl = yy * (d + cos_phi) / (d + 1)
    tan_lat = yy * (d + cos_phi) / (d + 1.0)
    rays = np.stack((sin_phi, tan_lat, cos_phi), axis=-1)
    return rays / np.linalg.norm(rays, axis=-1, keepdims=True)


def fisheye_rays(
    width: int,
    height: int,
    hfov_rad: float,
    distortion: float = 0.5,
) -> np.ndarray:
    """Blended rectilinear-to-equidistant fisheye projection controlled by ``distortion`` in [0, 1]."""
    if width <= 0 or height <= 0:
        raise ValueError("output dimensions must be positive")
    if not 0 < hfov_rad < math.pi * 1.65:
        raise ValueError("horizontal field of view out of valid fisheye range")
    dist = min(1.0, max(0.0, float(distortion)))
    if dist <= 1e-6 and hfov_rad < math.pi:
        return perspective_rays(width, height, hfov_rad)
    # Equidistant fisheye ray field
    half_angle = hfov_rad / 2.0
    x = (np.arange(width, dtype=np.float64) + 0.5 - width / 2.0) / (width / 2.0)
    y = (np.arange(height, dtype=np.float64) + 0.5 - height / 2.0) / (width / 2.0)
    xx, yy = np.meshgrid(x, y)
    r = np.hypot(xx, yy)
    theta_eq = r * half_angle
    if hfov_rad < math.pi * 0.96:
        theta_rect = np.arctan(r * math.tan(half_angle))
        theta = (1.0 - dist) * theta_rect + dist * theta_eq
    else:
        theta = theta_eq
    theta = np.clip(theta, 0.0, math.pi - 1e-4)
    phi = np.arctan2(yy, xx)
    sin_t = np.sin(theta)
    rays = np.stack((sin_t * np.cos(phi), sin_t * np.sin(phi), np.cos(theta)), axis=-1)
    return rays / np.linalg.norm(rays, axis=-1, keepdims=True)


def stereographic_rays(width: int, height: int, hfov_rad: float) -> np.ndarray:
    """Stereographic (Tiny Planet / Crystal Ball) projection rays."""
    if width <= 0 or height <= 0:
        raise ValueError("output dimensions must be positive")
    if not 0 < hfov_rad < 2 * math.pi * 0.98:
        raise ValueError("horizontal field of view out of valid stereographic range")
    r_max = 2.0 * math.tan(hfov_rad / 4.0)
    x = (np.arange(width, dtype=np.float64) + 0.5 - width / 2.0) / (width / 2.0) * r_max
    y = (np.arange(height, dtype=np.float64) + 0.5 - height / 2.0) / (width / 2.0) * r_max
    xx, yy = np.meshgrid(x, y)
    r2 = xx * xx + yy * yy
    denom = 4.0 + r2
    rx = 4.0 * xx / denom
    ry = 4.0 * yy / denom
    rz = (4.0 - r2) / denom
    rays = np.stack((rx, ry, rz), axis=-1)
    return rays / np.linalg.norm(rays, axis=-1, keepdims=True)


def projection_rays(
    width: int,
    height: int,
    hfov_rad: float,
    *,
    projection: str = "rectilinear",
    distortion: float = 0.0,
) -> np.ndarray:
    if projection == "rectilinear":
        return perspective_rays(width, height, hfov_rad)
    if projection == "panini":
        return panini_rays(width, height, hfov_rad, d=1.0)
    if projection == "fisheye":
        return fisheye_rays(width, height, hfov_rad, distortion=distortion)
    if projection == "stereographic":
        return stereographic_rays(width, height, hfov_rad)
    raise ValueError(f"unsupported projection mode: {projection}")


@functools.lru_cache(maxsize=48)
def _cached_projection_rays_f32(
    width: int,
    height: int,
    hfov_key: int,
    projection: str,
    dist_key: int,
) -> np.ndarray:
    rays = projection_rays(
        width,
        height,
        hfov_key * 1e-6,
        projection=projection,
        distortion=dist_key * 1e-6,
    ).astype(np.float32)
    rays.setflags(write=False)
    return rays


@functools.lru_cache(maxsize=24)
def _cached_bilinear_sample_lut(
    src_height: int,
    src_width: int,
    out_width: int,
    out_height: int,
    hfov_key: int,
    quat_key: tuple[int, int, int, int],
    projection: str,
    dist_key: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Cached bilinear sampling LUT so stationary Hold frames skip 100% of ray rotation & inverse trig."""
    rays = _cached_projection_rays_f32(out_width, out_height, hfov_key, projection, dist_key)
    q_arr = np.array([c * 1e-6 for c in quat_key], dtype=np.float64)
    rot_f32 = quaternion_to_matrix(q_arr).astype(np.float32)
    directions = rays @ rot_f32.T

    x = directions[..., 0]
    y = directions[..., 1]
    z = directions[..., 2]
    longitude = np.arctan2(x, z)
    latitude = np.arcsin(np.clip(y, -1.0, 1.0))
    sample_x = (longitude * np.float32(1.0 / (2.0 * math.pi)) + np.float32(0.5)) * np.float32(src_width) - np.float32(0.5)
    sample_y = (latitude * np.float32(1.0 / math.pi) + np.float32(0.5)) * np.float32(src_height) - np.float32(0.5)

    floor_x = np.floor(sample_x)
    floor_y = np.floor(sample_y)
    fx = (sample_x - floor_x)[..., None].astype(np.float32)
    fy = (sample_y - floor_y)[..., None].astype(np.float32)
    x0 = (floor_x.astype(np.int32) % src_width)
    x1 = ((x0 + 1) % src_width).astype(np.int32)
    y0 = np.clip(floor_y.astype(np.int32), 0, src_height - 1)
    y1 = np.clip(y0 + 1, 0, src_height - 1)
    for arr in (x0, x1, y0, y1, fx, fy):
        arr.setflags(write=False)
    return (x0, x1, y0, y1, fx, fy)


def _sample_with_lut(
    image: np.ndarray,
    lut: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray],
) -> np.ndarray:
    """Bilinear sample converting ONLY output pixels to float32 instead of casting the entire 5.7K/8K source."""
    x0, x1, y0, y1, fx, fy = lut
    one_minus_fx = np.float32(1.0) - fx
    one_minus_fy = np.float32(1.0) - fy
    p00 = image[y0, x0].astype(np.float32)
    p01 = image[y0, x1].astype(np.float32)
    p10 = image[y1, x0].astype(np.float32)
    p11 = image[y1, x1].astype(np.float32)
    top = p00 * one_minus_fx + p01 * fx
    bottom = p10 * one_minus_fx + p11 * fx
    return top * one_minus_fy + bottom * fy


def _bilinear_sample_equirectangular(image: np.ndarray, directions: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    x, y, z = directions[..., 0], directions[..., 1], directions[..., 2]
    longitude = np.arctan2(x, z)
    latitude = np.arcsin(np.clip(y, -1, 1))
    sample_x = (longitude / (2 * math.pi) + 0.5) * width - 0.5
    sample_y = (latitude / math.pi + 0.5) * height - 0.5

    floor_x = np.floor(sample_x)
    floor_y = np.floor(sample_y)
    fraction_x = (sample_x - floor_x)[..., None].astype(np.float32)
    fraction_y = (sample_y - floor_y)[..., None].astype(np.float32)
    x0 = floor_x.astype(np.int32) % width
    x1 = (x0 + 1) % width
    y0 = np.clip(floor_y.astype(np.int32), 0, height - 1)
    y1 = np.clip(y0 + 1, 0, height - 1)
    return _sample_with_lut(image, (x0, x1, y0, y1, fraction_x, fraction_y))


def reprojection_cache_stats() -> dict[str, Any]:
    """Return ray-field and stationary-pose LUT cache hit statistics."""
    ray_info = _cached_projection_rays_f32.cache_info()
    lut_info = _cached_bilinear_sample_lut.cache_info()
    return {
        "ray_cache_hits": ray_info.hits,
        "ray_cache_misses": ray_info.misses,
        "lut_cache_hits": lut_info.hits,
        "lut_cache_misses": lut_info.misses,
    }


def clear_reprojection_caches() -> None:
    _cached_projection_rays_f32.cache_clear()
    _cached_bilinear_sample_lut.cache_clear()


def render_projection(
    equirectangular_image: np.ndarray,
    width: int,
    height: int,
    hfov_rad: float,
    sphere_from_camera: Sequence[float],
    *,
    projection: str = "rectilinear",
    distortion: float = 0.0,
) -> np.ndarray:
    image = np.asarray(equirectangular_image)
    if image.ndim != 3 or image.shape[2] != 3:
        raise ValueError("expected an HxWx3 equirectangular RGB image")
    # Validate FOV range early via projection_rays bounds check through quantized key
    if width <= 0 or height <= 0:
        raise ValueError("output dimensions must be positive")
    q_norm = normalize_quaternion(sphere_from_camera)
    # Canonicalize quaternion sign (q and -q represent identical rotation) for high LUT cache hit rate
    if q_norm[0] < 0 or (abs(q_norm[0]) < 1e-9 and q_norm[1] < 0):
        q_norm = -q_norm
    hfov_key = int(round(float(hfov_rad) * 1_000_000))
    dist_key = int(round(min(1.0, max(0.0, float(distortion))) * 1_000_000))
    q_key = (
        int(round(float(q_norm[0]) * 1_000_000)),
        int(round(float(q_norm[1]) * 1_000_000)),
        int(round(float(q_norm[2]) * 1_000_000)),
        int(round(float(q_norm[3]) * 1_000_000)),
    )
    src_h, src_w = image.shape[:2]
    lut = _cached_bilinear_sample_lut(
        src_h,
        src_w,
        width,
        height,
        hfov_key,
        q_key,
        projection,
        dist_key,
    )
    native_out = sample_bilinear_lut_u8(image, lut)
    if native_out is not None:
        return native_out
    sampled = _sample_with_lut(image, lut)
    return np.clip(np.rint(sampled), 0, 255).astype(np.uint8)


def render_perspective(
    equirectangular_image: np.ndarray,
    width: int,
    height: int,
    hfov_rad: float,
    sphere_from_camera: Sequence[float],
) -> np.ndarray:
    return render_projection(
        equirectangular_image,
        width,
        height,
        hfov_rad,
        sphere_from_camera,
        projection="rectilinear",
        distortion=0.0,
    )


def estimate_effective_horizontal_samples(source_width: int, hfov_rad: float) -> float:
    return source_width * hfov_rad / (2 * math.pi)
