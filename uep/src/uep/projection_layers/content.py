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

def detect_content_evidence(probe: MediaProbeSummary, frames: Sequence[np.ndarray]) -> list[EvidenceItem]:
    """L3: Multi-frame content verification (seam continuity, polar stretch, straight lines, wrap motion)."""
    if not frames or probe.width <= 0 or probe.height <= 0:
        return []
    ratio = probe.width / probe.height
    seam_ratios: list[float] = []
    polar_anisotropies: list[float] = []
    rectilinear_line_scores: list[float] = []
    for rgb in frames:
        (h, w, _) = rgb.shape
        if h < 16 or w < 32:
            continue
        gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        wrap_exact = float(np.mean(np.abs(rgb[:, 0, :] - rgb[:, -1, :])))
        wrap_inset = float(np.mean(np.abs(rgb[:, 1, :] - rgb[:, -2, :])))
        wrap_band = float(np.mean(np.abs(np.mean(rgb[:, 1:4, :], axis=1) - np.mean(rgb[:, -4:-1, :], axis=1))))
        wrap_diff = min(wrap_exact, wrap_inset, wrap_band)
        interior_diff = float(np.mean(np.abs(rgb[:, 1:, :] - rgb[:, :-1, :])))
        if interior_diff > 1.0:
            seam_ratios.append(wrap_diff / interior_diff)
        gx = np.abs(np.diff(gray, axis=1))[:, :]
        gy = np.abs(np.diff(gray, axis=0))[:, :]
        band = max(2, h // 10)
        pole_gx = float(np.mean(np.concatenate([gx[:band, :], gx[-band:, :]], axis=0)))
        pole_gy = float(np.mean(np.concatenate([gy[:band, :], gy[-band:, :]], axis=0)))
        (eq_start, eq_end) = (h // 3, 2 * h // 3)
        eq_gx = float(np.mean(gx[eq_start:eq_end, :]))
        eq_gy = float(np.mean(gy[eq_start:eq_end, :]))
        if eq_gx > 1.0 and eq_gy > 1.0 and (pole_gx + pole_gy > 0.5):
            pole_ratio = pole_gy / max(pole_gx, 0.25)
            eq_ratio = eq_gy / max(eq_gx, 0.25)
            polar_anisotropies.append(pole_ratio / max(eq_ratio, 0.25))
        dx = np.diff(gray, axis=1)[:-1, :]
        dy = np.diff(gray, axis=0)[:, :-1]
        mag = np.hypot(dx, dy)
        strong = mag > max(8.0, float(np.percentile(mag, 80)))
        if int(np.sum(strong)) > 20:
            angles = np.abs(np.degrees(np.arctan2(dy[strong], dx[strong])))
            axis_aligned = (angles < 10.0) | (angles > 170.0) | (angles > 80.0) & (angles < 100.0)
            rectilinear_line_scores.append(float(np.mean(axis_aligned)))
    evidence: list[EvidenceItem] = []
    if seam_ratios and 1.85 <= ratio <= 2.15:
        median_seam = float(np.median(seam_ratios))
        if median_seam <= 1.65:
            conf = min(0.85, max(0.55, 0.9 - 0.18 * median_seam))
            evidence.append(EvidenceItem(evidence_id='content.seam_continuous', layer='L3_CONTENT', kind='seam_continuity', supports='EQUIRECTANGULAR', score=conf, confidence=conf, weight=0.55, detail=f'Left/right wrap boundary is continuous (wrap/interior diff ratio={median_seam:.2f})', raw_value=round(median_seam, 4)))
        elif median_seam >= 3.0:
            conf = min(0.88, max(0.6, 0.5 + 0.08 * min(median_seam, 5.0)))
            evidence.append(EvidenceItem(evidence_id='content.seam_discontinuous', layer='L3_CONTENT', kind='seam_continuity', supports='RECTILINEAR', score=conf, confidence=conf, weight=0.65, detail=f'Strong left/right edge discontinuity (wrap/interior diff ratio={median_seam:.2f})', raw_value=round(median_seam, 4)))
    if polar_anisotropies and 1.85 <= ratio <= 2.15:
        median_aniso = float(np.median(polar_anisotropies))
        if median_aniso >= 1.55:
            conf = min(0.82, max(0.55, 0.45 + 0.15 * min(median_aniso, 2.5)))
            evidence.append(EvidenceItem(evidence_id='content.polar_stretch', layer='L3_CONTENT', kind='polar_stretch', supports='EQUIRECTANGULAR', score=conf, confidence=conf, weight=0.45, detail=f'Polar horizontal stretching detected (anisotropy={median_aniso:.2f})', raw_value=round(median_aniso, 4)))
        elif median_aniso <= 1.15:
            evidence.append(EvidenceItem(evidence_id='content.no_polar_stretch', layer='L3_CONTENT', kind='polar_stretch', supports='RECTILINEAR', score=0.58, confidence=0.55, weight=0.3, detail=f'No ERP polar stretching detected (anisotropy={median_aniso:.2f})', raw_value=round(median_aniso, 4)))
    if rectilinear_line_scores:
        mean_axis = float(np.mean(rectilinear_line_scores))
        if mean_axis >= 0.58:
            evidence.append(EvidenceItem(evidence_id='content.rectilinear_lines', layer='L3_CONTENT', kind='straight_line_consistency', supports='RECTILINEAR', score=min(0.8, mean_axis), confidence=0.65, weight=0.35, detail=f'High axis-aligned rectilinear edge consistency ({mean_axis:.2f})', raw_value=round(mean_axis, 4)))
    if len(frames) >= 2 and 1.85 <= ratio <= 2.15:
        edge_diffs = []
        center_diffs = []
        for (first, second) in zip(frames, frames[1:]):
            w = first.shape[1]
            strip = max(4, w // 16)
            edge_l = float(np.mean(np.abs(second[:, :strip, :] - first[:, :strip, :])))
            edge_r = float(np.mean(np.abs(second[:, -strip:, :] - first[:, -strip:, :])))
            mid = float(np.mean(np.abs(second[:, w // 2 - strip:w // 2 + strip, :] - first[:, w // 2 - strip:w // 2 + strip, :])))
            if mid > 0.5:
                edge_diffs.append(abs(edge_l - edge_r) / max(edge_l + edge_r, 1.0))
                center_diffs.append(mid)
        if edge_diffs:
            asym = float(np.median(edge_diffs))
            if asym < 0.15:
                evidence.append(EvidenceItem(evidence_id='content.wrap_motion_consistent', layer='L3_CONTENT', kind='wrap_motion_consistency', supports='EQUIRECTANGULAR', score=0.62, confidence=0.55, weight=0.25, detail=f'Left/right wrap boundary motion is symmetric (asymmetry={asym:.2f})', raw_value=round(asym, 4)))
    return evidence
