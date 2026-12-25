from __future__ import annotations
from dataclasses import MISSING as _LAZY_DEFAULT
import hashlib
import math
import re
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal, Optional, Sequence
import av
import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

def _sample_frames(path: Path, probe: MediaProbeSummary, max_frames: int=5) -> list[np.ndarray]:
    """Decode up to max_frames evenly spaced RGB frames downscaled for fast L2/L3 analysis."""
    if probe.probe_error or probe.width <= 0 or probe.height <= 0:
        return []
    target_w = 256
    target_h = max(32, int(round(256 * probe.height / max(probe.width, 1))))
    if probe.is_image:
        try:
            with Image.open(path) as img:
                resized = img.convert('RGB').resize((target_w, target_h))
                return [np.asarray(resized, dtype=np.float32)]
        except Exception:
            return []
    frames: list[np.ndarray] = []
    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                return []
            video = container.streams.video[0]
            total_frames = int(video.frames or 0)
            if total_frames <= 0 and probe.duration_ns > 0 and (probe.frame_rate_num > 0):
                total_frames = max(1, int(round(probe.duration_ns * probe.frame_rate_num / (1000000000 * probe.frame_rate_den))))
            stride = max(1, total_frames // max_frames) if total_frames > max_frames else 1
            for (idx, frame) in enumerate(container.decode(video)):
                if idx % stride == 0:
                    rgb = frame.reformat(width=target_w, height=target_h, format='rgb24').to_ndarray()
                    frames.append(rgb.astype(np.float32))
                    if len(frames) >= max_frames:
                        break
    except Exception:
        return frames
    return frames

def detect_geometry_evidence(probe: MediaProbeSummary, frames: Sequence[np.ndarray]) -> list[EvidenceItem]:
    """L2: Aspect ratio (weak hint only!), dual-fisheye circular discs, letterbox borders, cubemap."""
    evidence: list[EvidenceItem] = []
    if probe.width <= 0 or probe.height <= 0:
        return evidence
    ratio = probe.width / probe.height
    if 1.95 <= ratio <= 2.05:
        evidence.append(EvidenceItem(evidence_id='geometry.aspect_2_1_weak_hint', layer='L2_GEOMETRY', kind='aspect_ratio', supports='EQUIRECTANGULAR', score=0.25, confidence=0.2, weight=0.15, detail=f'2:1 aspect ratio ({probe.width}x{probe.height}, ratio={ratio:.3f}) is a weak hint only', raw_value=round(ratio, 4)))
    elif abs(ratio - 1.5) < 0.05 and probe.width >= 900:
        evidence.append(EvidenceItem(evidence_id='geometry.aspect_3_2', layer='L2_GEOMETRY', kind='aspect_ratio', supports=None, score=0.0, confidence=0.1, weight=0.05, detail=f'3:2 aspect ratio ({probe.width}x{probe.height})', raw_value=round(ratio, 4)))
    elif ratio < 1.85 or ratio > 2.15:
        evidence.append(EvidenceItem(evidence_id='geometry.non_erp_aspect', layer='L2_GEOMETRY', kind='aspect_ratio', supports='RECTILINEAR', score=0.72, confidence=0.7, weight=0.5, detail=f'Non-2:1 aspect ratio ({probe.width}x{probe.height}, ratio={ratio:.3f}) favors rectilinear', raw_value=round(ratio, 4)))
    if not frames:
        return evidence
    mean_frame = np.mean(np.stack(frames, axis=0), axis=0)
    gray = 0.299 * mean_frame[:, :, 0] + 0.587 * mean_frame[:, :, 1] + 0.114 * mean_frame[:, :, 2]
    (h, w) = gray.shape
    if 1.85 <= ratio <= 2.15 and h >= 32 and (w >= 64):
        half_w = w // 2
        (yy, xx) = np.mgrid[0:h, 0:half_w]
        (cy, cx) = ((h - 1) / 2.0, (half_w - 1) / 2.0)
        radius = min(h, half_w) * 0.45
        dist = np.hypot(yy - cy, xx - cx)
        inside = dist <= radius * 0.8
        corners = dist >= radius * 1.08
        if np.any(corners) and np.any(inside):
            left = gray[:, :half_w]
            right = gray[:, w - half_w:]
            (left_in, left_out) = (float(np.mean(left[inside])), float(np.mean(left[corners])))
            (right_in, right_out) = (float(np.mean(right[inside])), float(np.mean(right[corners])))
            if left_out < 12.0 and right_out < 12.0 and (left_in > 30.0) and (right_in > 30.0):
                evidence.append(EvidenceItem(evidence_id='geometry.dual_fisheye_circles', layer='L2_GEOMETRY', kind='dual_fisheye_mask', supports='DUAL_FISHEYE', score=0.92, confidence=0.9, weight=0.85, detail=f'Side-by-side circular fisheye mask detected (in={left_in:.1f}/{right_in:.1f}, corners={left_out:.1f}/{right_out:.1f})'))
    if h >= 32:
        band = max(2, h // 12)
        top_bar = float(np.mean(gray[:band, :]))
        bot_bar = float(np.mean(gray[-band:, :]))
        center_luma = float(np.mean(gray[band:-band, :]))
        if top_bar < 6.0 and bot_bar < 6.0 and (center_luma > 25.0):
            evidence.append(EvidenceItem(evidence_id='geometry.letterbox_bars', layer='L2_GEOMETRY', kind='letterbox_detection', supports='RECTILINEAR', score=0.78, confidence=0.75, weight=0.55, detail=f'Dark top/bottom letterbox bars detected (top={top_bar:.1f}, bot={bot_bar:.1f})'))
    return evidence
