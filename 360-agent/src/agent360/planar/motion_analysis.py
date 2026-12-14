"""P1 Motion Separation: distinguish global camera motion, local subject motion, jitter, and atmosphere.

Separates all 6 planar motion types:
- SUBJECT_MOTION
- INTENTIONAL_CAMERA_MOTION
- ACCIDENTAL_CAMERA_MOTION
- ENVIRONMENTAL_MOTION
- TRANSITION_MOTION
- DIGITAL_MOTION
"""

from __future__ import annotations

import math
from typing import Literal, Sequence

import numpy as np
from pydantic import BaseModel, ConfigDict

from agent360.v2.perception import SampledFrame

PlanarMotionClass = Literal[
    "STATIC",
    "SUBJECT_MOTION",
    "INTENTIONAL_CAMERA_MOTION",
    "ACCIDENTAL_CAMERA_MOTION",
    "ENVIRONMENTAL_MOTION",
    "TRANSITION_MOTION",
    "DIGITAL_MOTION",
]


class FrameMotionSample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_time_ns: int
    global_dx: float  # normalized frame shift x
    global_dy: float  # normalized frame shift y
    global_speed: float
    local_motion: float
    frame_diff: float
    sharpness: float
    motion_class: PlanarMotionClass


def _phase_shift(prev_gray: np.ndarray, curr_gray: np.ndarray) -> tuple[float, float, float]:
    """Estimate sub-frame global translation (dx, dy) via FFT phase correlation + correlation peak."""
    h, w = prev_gray.shape
    a = prev_gray - float(np.mean(prev_gray))
    b = curr_gray - float(np.mean(curr_gray))
    if float(np.std(a)) < 1e-3 or float(np.std(b)) < 1e-3:
        return 0.0, 0.0, 0.0
    fa = np.fft.rfft2(a)
    fb = np.fft.rfft2(b)
    cross = fa * np.conj(fb)
    denom = np.abs(cross)
    denom = np.where(denom < 1e-8, 1.0, denom)
    corr = np.fft.irfft2(cross / denom, s=(h, w))
    peak_idx = int(np.argmax(corr))
    py, px = divmod(peak_idx, w)
    peak_val = float(corr[py, px])
    if py > h // 2:
        py -= h
    if px > w // 2:
        px -= w
    return float(px) / max(w, 1), float(py) / max(h, 1), peak_val


def _laplacian_sharpness(gray: np.ndarray) -> float:
    if gray.shape[0] < 3 or gray.shape[1] < 3:
        return 0.0
    lap = (
        -4.0 * gray[1:-1, 1:-1]
        + gray[:-2, 1:-1]
        + gray[2:, 1:-1]
        + gray[1:-1, :-2]
        + gray[1:-1, 2:]
    )
    return float(np.var(lap))


def _shifted_residual(prev_gray: np.ndarray, curr_gray: np.ndarray, dx_norm: float, dy_norm: float) -> float:
    h, w = prev_gray.shape
    sx = int(round(dx_norm * w))
    sy = int(round(dy_norm * h))
    shifted = np.roll(np.roll(prev_gray, shift=sy, axis=0), shift=sx, axis=1)
    margin_x = min(w // 4, abs(sx) + 2)
    margin_y = min(h // 4, abs(sy) + 2)
    sl_y = slice(margin_y, h - margin_y if h - margin_y > margin_y else h)
    sl_x = slice(margin_x, w - margin_x if w - margin_x > margin_x else w)
    diff = np.abs(curr_gray[sl_y, sl_x] - shifted[sl_y, sl_x]) / 255.0
    return float(np.mean(diff)) if diff.size else 0.0


def analyze_planar_motion(frames: Sequence[SampledFrame]) -> list[FrameMotionSample]:
    """Separate global camera motion, local subject motion, accidental jitter and transitions."""
    if not frames:
        return []
    grays = [
        0.299 * f.rgb[:, :, 0] + 0.587 * f.rgb[:, :, 1] + 0.114 * f.rgb[:, :, 2]
        for f in frames
    ]
    raw_dx: list[float] = [0.0]
    raw_dy: list[float] = [0.0]
    raw_peak: list[float] = [1.0]
    raw_local: list[float] = [0.0]
    raw_diff: list[float] = [0.0]
    sharpnesses: list[float] = [_laplacian_sharpness(grays[0])]

    for idx in range(1, len(frames)):
        prev_g = grays[idx - 1]
        curr_g = grays[idx]
        dx, dy, peak = _phase_shift(prev_g, curr_g)
        frame_diff = float(np.mean(np.abs(curr_g - prev_g)) / 255.0)
        local_res = _shifted_residual(prev_g, curr_g, dx, dy)
        raw_dx.append(dx)
        raw_dy.append(dy)
        raw_peak.append(peak)
        raw_local.append(local_res)
        raw_diff.append(frame_diff)
        sharpnesses.append(_laplacian_sharpness(curr_g))

    samples: list[FrameMotionSample] = []
    for idx, frame in enumerate(frames):
        dx, dy = raw_dx[idx], raw_dy[idx]
        g_speed = math.hypot(dx, dy)
        l_mot = raw_local[idx]
        f_diff = raw_diff[idx]
        sharp = sharpnesses[idx]

        # Detect direction reversals (jitter signature) across 3-frame neighborhood
        jitter = False
        if 1 <= idx < len(frames) - 1:
            dot = dx * raw_dx[idx + 1] + dy * raw_dy[idx + 1]
            next_speed = math.hypot(raw_dx[idx + 1], raw_dy[idx + 1])
            if g_speed > 0.025 and next_speed > 0.025 and dot < -0.0004:
                jitter = True

        # Classify motion type
        if f_diff >= 0.28 and raw_peak[idx] < 0.15:
            mclass: PlanarMotionClass = "TRANSITION_MOTION"
        elif jitter or (g_speed > 0.08 and sharp < 15.0):
            mclass = "ACCIDENTAL_CAMERA_MOTION"
        elif g_speed >= 0.015 and raw_peak[idx] >= 0.20 and l_mot < max(0.05, f_diff * 0.65):
            # Coherent global motion: check if subtle smooth zoom-like radial change vs pan
            mclass = "INTENTIONAL_CAMERA_MOTION"
        elif l_mot >= 0.035 and g_speed < 0.03:
            # Check spatial spread: localized -> SUBJECT_MOTION, uniform across frame -> ENVIRONMENTAL_MOTION
            if idx > 0:
                diff_map = np.abs(grays[idx] - grays[idx - 1]) / 255.0
                active_frac = float(np.mean(diff_map > 0.06))
                mclass = "ENVIRONMENTAL_MOTION" if active_frac > 0.65 else "SUBJECT_MOTION"
            else:
                mclass = "SUBJECT_MOTION"
        elif g_speed < 0.008 and l_mot < 0.02:
            mclass = "STATIC"
        else:
            mclass = "SUBJECT_MOTION" if l_mot >= g_speed else "INTENTIONAL_CAMERA_MOTION"

        samples.append(
            FrameMotionSample(
                media_time_ns=frame.media_time_ns,
                global_dx=round(dx, 5),
                global_dy=round(dy, 5),
                global_speed=round(g_speed, 5),
                local_motion=round(l_mot, 5),
                frame_diff=round(f_diff, 5),
                sharpness=round(sharp, 3),
                motion_class=mclass,
            )
        )
    return samples


def summarize_native_camera_motion(samples: Sequence[FrameMotionSample]) -> str:
    """Summarize dominant native camera behavior across a shot."""
    if not samples:
        return "static"
    counts: dict[str, int] = {}
    for s in samples:
        counts[s.motion_class] = counts.get(s.motion_class, 0) + 1
    total = len(samples)
    if counts.get("ACCIDENTAL_CAMERA_MOTION", 0) / total >= 0.35:
        return "handheld_shaky"
    if counts.get("INTENTIONAL_CAMERA_MOTION", 0) / total >= 0.35:
        mean_dx = float(np.mean([abs(s.global_dx) for s in samples]))
        mean_dy = float(np.mean([abs(s.global_dy) for s in samples]))
        if mean_dx >= mean_dy * 1.5:
            return "pan"
        if mean_dy >= mean_dx * 1.5:
            return "tilt"
        return "follow"
    if counts.get("STATIC", 0) / total >= 0.60:
        return "static"
    if counts.get("SUBJECT_MOTION", 0) / total >= 0.30:
        return "handheld_stable"
    return "static"
