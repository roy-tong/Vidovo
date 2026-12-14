"""P3 Planar Composition Planning: native framing evaluation, safe zones, aspect conversion & candidate pool.

Core principle: Default to respecting native cinematography; modify framing only when
secondary composition clearly improves the shot or target aspect ratio requires it.
"""

from __future__ import annotations

import math
from typing import Optional, Sequence

import numpy as np
from pydantic import BaseModel, ConfigDict

from agent360.planar.understanding import PlanarSubjectTrack, TrackedObservation
from agent360.v2.recipes import (
    CropBox,
    CropRecipe,
    PlanarAspectStrategy,
    PlanarCompositionType,
)


class NativeCompositionAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archetype: PlanarCompositionType
    native_score: float
    needs_reframe: bool
    reason: str
    safe_region: CropBox


def parse_aspect_ratio(aspect_ratio: str) -> float:
    parts = aspect_ratio.strip().split(":")
    if len(parts) != 2:
        return 16.0 / 9.0
    num, den = float(parts[0]), float(parts[1])
    return num / den if den > 0 else 16.0 / 9.0


def _observations_in_range(
    tracks: Sequence[PlanarSubjectTrack],
    start_ns: int,
    end_ns: int,
) -> list[tuple[str, TrackedObservation]]:
    out: list[tuple[str, TrackedObservation]] = []
    for track in tracks:
        for obs in track.observations:
            if start_ns <= obs.media_time_ns <= end_ns:
                out.append((track.subject_id, obs))
    return out


def compute_safe_region(
    tracks: Sequence[PlanarSubjectTrack],
    start_ns: int,
    end_ns: int,
    *,
    ocr_regions: Sequence[dict] = (),
    headroom_pad: float = 0.06,
    side_pad: float = 0.05,
) -> tuple[CropBox, int, tuple[float, float]]:
    """CAM-P302: Union safe region covering subjects (with headroom/limbs), OCR text, and motion lead."""
    obs_list = _observations_in_range(tracks, start_ns, end_ns)
    distinct_subjects = len({sid for sid, _ in obs_list})
    boxes: list[tuple[float, float, float, float]] = [
        (obs.x, obs.y, obs.x + obs.w, obs.y + obs.h) for _, obs in obs_list
    ]
    for r in ocr_regions:
        t = int(r.get("media_time_ns", start_ns))
        if start_ns <= t <= end_ns:
            x, y, w, h = float(r["x"]), float(r["y"]), float(r["w"]), float(r["h"])
            boxes.append((x, y, x + w, y + h))

    # Estimate horizontal/vertical motion trend for motion lead room
    vx, vy = 0.0, 0.0
    if len(obs_list) >= 2:
        first_obs = obs_list[0][1]
        last_obs = obs_list[-1][1]
        vx = (last_obs.x + last_obs.w / 2.0) - (first_obs.x + first_obs.w / 2.0)
        vy = (last_obs.y + last_obs.h / 2.0) - (first_obs.y + first_obs.h / 2.0)

    if not boxes:
        return CropBox(cx=0.5, cy=0.5, width=1.0, height=1.0), 0, (0.0, 0.0)

    x0 = max(0.0, min(b[0] for b in boxes) - side_pad)
    y0 = max(0.0, min(b[1] for b in boxes) - headroom_pad)
    x1 = min(1.0, max(b[2] for b in boxes) + side_pad)
    y1 = min(1.0, max(b[3] for b in boxes) + side_pad)
    w = max(0.05, min(1.0, x1 - x0))
    h = max(0.05, min(1.0, y1 - y0))
    cx = max(w / 2.0, min(1.0 - w / 2.0, (x0 + x1) / 2.0))
    cy = max(h / 2.0, min(1.0 - h / 2.0, (y0 + y1) / 2.0))
    return CropBox(cx=round(cx, 4), cy=round(cy, 4), width=round(w, 4), height=round(h, 4)), distinct_subjects, (vx, vy)


def assess_native_composition(
    tracks: Sequence[PlanarSubjectTrack],
    start_ns: int,
    end_ns: int,
    *,
    source_width: int,
    source_height: int,
    target_aspect_ratio: str = "16:9",
    ocr_regions: Sequence[dict] = (),
) -> NativeCompositionAssessment:
    """CAM-P301: Classify native composition across 8 archetypes and decide if reframe is needed."""
    safe_box, subject_count, (vx, _vy) = compute_safe_region(
        tracks, start_ns, end_ns, ocr_regions=ocr_regions
    )
    src_ar = source_width / max(source_height, 1)
    tgt_ar = parse_aspect_ratio(target_aspect_ratio)
    ar_mismatch = abs(src_ar - tgt_ar) / max(tgt_ar, 1e-6) > 0.08

    if subject_count >= 2:
        archetype: PlanarCompositionType = "relationship"
        score = 0.85 if safe_box.width <= 0.85 else 0.72
    elif subject_count == 0:
        archetype = "negative_space" if src_ar >= 1.7 else "symmetry"
        score = 0.82
    else:
        cx, cy = safe_box.cx, safe_box.cy
        if abs(vx) >= 0.08 and ((vx > 0 and cx < 0.55) or (vx < 0 and cx > 0.45)):
            archetype = "motion_lead_room"
            score = 0.88
        elif min(abs(cx - 1.0 / 3.0), abs(cx - 2.0 / 3.0)) <= 0.10:
            archetype = "rule_of_thirds"
            score = 0.90
        elif abs(cx - 0.5) <= 0.08 and abs(cy - 0.5) <= 0.12:
            archetype = "center"
            score = 0.84
        elif safe_box.width < 0.25 and (cx < 0.25 or cx > 0.75):
            archetype = "lead_room_gaze"
            score = 0.78
        elif safe_box.width * safe_box.height < 0.06:
            archetype = "negative_space"
            score = 0.76
        else:
            archetype = "leading_lines"
            score = 0.72

    edge_clipped = safe_box.left < 0.02 or safe_box.right > 0.98 or safe_box.top < 0.02
    needs_reframe = ar_mismatch or (score < 0.65) or edge_clipped
    reason = (
        f"Target aspect ratio {target_aspect_ratio} differs from source ({src_ar:.2f})"
        if ar_mismatch
        else "Native composition is strong; preserve original framing by default"
        if not needs_reframe
        else "Subject approaches frame boundary; secondary framing beneficial"
    )
    return NativeCompositionAssessment(
        archetype=archetype,
        native_score=round(score, 4),
        needs_reframe=needs_reframe,
        reason=reason,
        safe_region=safe_box,
    )


def _fit_crop_box(
    center_x: float,
    center_y: float,
    source_width: int,
    source_height: int,
    target_ar: float,
    zoom_scale: float = 1.0,
) -> CropBox:
    """Compute a maximally sized normalized crop box matching target_ar inside [0, 1] x [0, 1]."""
    src_ar = source_width / max(source_height, 1)
    if src_ar >= target_ar:
        # Source is wider than target (e.g., 16:9 -> 9:16): height = 1.0 / zoom, width = (target_ar / src_ar) / zoom
        base_h = 1.0 / max(1.0, zoom_scale)
        base_w = (target_ar / src_ar) * base_h
    else:
        base_w = 1.0 / max(1.0, zoom_scale)
        base_h = (src_ar / target_ar) * base_w

    w = max(0.05, min(1.0, base_w))
    h = max(0.05, min(1.0, base_h))
    cx = max(w / 2.0, min(1.0 - w / 2.0, center_x))
    cy = max(h / 2.0, min(1.0 - h / 2.0, center_y))
    return CropBox(cx=round(cx, 4), cy=round(cy, 4), width=round(w, 4), height=round(h, 4))


def _subject_safety(crop: CropBox, safe_region: CropBox) -> float:
    """Fraction of safe_region retained inside crop."""
    ix1 = max(crop.left, safe_region.left)
    iy1 = max(crop.top, safe_region.top)
    ix2 = min(crop.right, safe_region.right)
    iy2 = min(crop.bottom, safe_region.bottom)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    area = max(1e-6, safe_region.width * safe_region.height)
    return round(min(1.0, inter / area), 4)


def plan_planar_framing_candidates(
    event_id: str,
    tracks: Sequence[PlanarSubjectTrack],
    start_ns: int,
    end_ns: int,
    *,
    source_width: int,
    source_height: int,
    output_width: int,
    output_height: int,
    target_aspect_ratio: str = "16:9",
    ocr_regions: Sequence[dict] = (),
    allow_split_layout: bool = False,
) -> list[CropRecipe]:
    """CAM-P303 & CAM-P304: Generate 1-4 meaningfully distinct CropRecipe candidates."""
    assessment = assess_native_composition(
        tracks,
        start_ns,
        end_ns,
        source_width=source_width,
        source_height=source_height,
        target_aspect_ratio=target_aspect_ratio,
        ocr_regions=ocr_regions,
    )
    safe_box, subject_count, (vx, _vy) = compute_safe_region(
        tracks, start_ns, end_ns, ocr_regions=ocr_regions
    )
    tgt_ar = parse_aspect_ratio(target_aspect_ratio)
    src_ar = source_width / max(source_height, 1)
    ar_matches = abs(src_ar - tgt_ar) / max(tgt_ar, 1e-6) <= 0.08
    candidates: list[CropRecipe] = []

    def eff_res(crop: CropBox) -> float:
        return round(
            min(
                (crop.width * source_width) / max(output_width, 1),
                (crop.height * source_height) / max(output_height, 1),
            ),
            4,
        )

    # Candidate 1: Original framing when aspect already matches (respects native cinematography!)
    if ar_matches:
        full_box = CropBox(cx=0.5, cy=0.5, width=1.0, height=1.0)
        candidates.append(
            CropRecipe(
                recipe_id=f"crop_{event_id}_original",
                strategy="ORIGINAL_FRAMING",
                composition_type=assessment.archetype,
                preserve_original_framing=True,
                crop=full_box,
                target_aspect_ratio=target_aspect_ratio,
                effective_resolution_ratio=eff_res(full_box),
                subject_safety_margin=1.0,
            )
        )
        # Only add an alternative tighter reframe if native framing genuinely needs improvement
        if assessment.needs_reframe and subject_count >= 1:
            tight_box = _fit_crop_box(safe_box.cx, safe_box.cy, source_width, source_height, tgt_ar, zoom_scale=1.18)
            candidates.append(
                CropRecipe(
                    recipe_id=f"crop_{event_id}_reframe",
                    strategy="STATIC_CROP",
                    composition_type="rule_of_thirds",
                    preserve_original_framing=False,
                    crop=tight_box,
                    target_aspect_ratio=target_aspect_ratio,
                    effective_resolution_ratio=eff_res(tight_box),
                    subject_safety_margin=_subject_safety(tight_box, safe_box),
                )
            )
        return candidates

    # Cross-aspect conversion (e.g. 16:9 -> 9:16 or 9:16 -> 16:9)
    # Apply subtle motion lead room offset instead of dead-centering blindly
    lead_shift = max(-0.08, min(0.08, vx * 0.4))
    target_cx = max(0.15, min(0.85, safe_box.cx + lead_shift))
    target_cy = safe_box.cy

    primary_crop = _fit_crop_box(target_cx, target_cy, source_width, source_height, tgt_ar, zoom_scale=1.0)
    safety = _subject_safety(primary_crop, safe_box)

    if subject_count == 0:
        candidates.append(
            CropRecipe(
                recipe_id=f"crop_{event_id}_scene_aware",
                strategy="SCENE_AWARE_CROP",
                composition_type="symmetry",
                preserve_original_framing=False,
                crop=primary_crop,
                target_aspect_ratio=target_aspect_ratio,
                effective_resolution_ratio=eff_res(primary_crop),
                subject_safety_margin=1.0,
            )
        )
    elif subject_count == 1:
        strategy: PlanarAspectStrategy = "SUBJECT_FOLLOW_CROP" if abs(vx) >= 0.06 else "STATIC_CROP"
        comp: PlanarCompositionType = "motion_lead_room" if abs(vx) >= 0.06 else "rule_of_thirds"
        candidates.append(
            CropRecipe(
                recipe_id=f"crop_{event_id}_{strategy.lower()}",
                strategy=strategy,
                composition_type=comp,
                preserve_original_framing=False,
                crop=primary_crop,
                target_aspect_ratio=target_aspect_ratio,
                effective_resolution_ratio=eff_res(primary_crop),
                subject_safety_margin=safety,
            )
        )
    else:
        # Multi-subject: check if single crop safely contains all subjects
        if safety >= 0.90:
            candidates.append(
                CropRecipe(
                    recipe_id=f"crop_{event_id}_multi_subject",
                    strategy="MULTI_SUBJECT_CROP",
                    composition_type="relationship",
                    preserve_original_framing=False,
                    crop=primary_crop,
                    target_aspect_ratio=target_aspect_ratio,
                    effective_resolution_ratio=eff_res(primary_crop),
                    subject_safety_margin=safety,
                )
            )
        else:
            # Subjects too wide apart for a single 9:16 crop -> prefer LETTERBOX_FIT (and optional SPLIT_LAYOUT)
            full_box = CropBox(cx=0.5, cy=0.5, width=1.0, height=1.0)
            candidates.append(
                CropRecipe(
                    recipe_id=f"crop_{event_id}_letterbox_safe",
                    strategy="LETTERBOX_FIT",
                    composition_type="relationship",
                    preserve_original_framing=True,
                    crop=full_box,
                    target_aspect_ratio=target_aspect_ratio,
                    effective_resolution_ratio=eff_res(full_box),
                    subject_safety_margin=1.0,
                    letterbox_background="blur",
                )
            )
            if allow_split_layout:
                left_panel = _fit_crop_box(0.28, 0.5, source_width, source_height, tgt_ar * 2.0, zoom_scale=1.0)
                right_panel = _fit_crop_box(0.72, 0.5, source_width, source_height, tgt_ar * 2.0, zoom_scale=1.0)
                candidates.append(
                    CropRecipe(
                        recipe_id=f"crop_{event_id}_split_layout",
                        strategy="SPLIT_LAYOUT",
                        composition_type="relationship",
                        preserve_original_framing=False,
                        crop=full_box,
                        target_aspect_ratio=target_aspect_ratio,
                        effective_resolution_ratio=eff_res(full_box),
                        subject_safety_margin=0.95,
                        split_panels=[left_panel, right_panel],
                    )
                )
            # Also keep adaptive crop as fallback candidate
            candidates.append(
                CropRecipe(
                    recipe_id=f"crop_{event_id}_adaptive",
                    strategy="ADAPTIVE_CROP",
                    composition_type="relationship",
                    preserve_original_framing=False,
                    crop=primary_crop,
                    target_aspect_ratio=target_aspect_ratio,
                    effective_resolution_ratio=eff_res(primary_crop),
                    subject_safety_margin=safety,
                )
            )

    # Always offer LETTERBOX_FIT as a safe fallback if primary crop has low subject safety or low resolution
    if not any(c.strategy == "LETTERBOX_FIT" for c in candidates) and (
        safety < 0.85 or eff_res(primary_crop) < 0.55
    ):
        full_box = CropBox(cx=0.5, cy=0.5, width=1.0, height=1.0)
        candidates.append(
            CropRecipe(
                recipe_id=f"crop_{event_id}_letterbox_fallback",
                strategy="LETTERBOX_FIT",
                composition_type=assessment.archetype,
                preserve_original_framing=True,
                crop=full_box,
                target_aspect_ratio=target_aspect_ratio,
                effective_resolution_ratio=eff_res(full_box),
                subject_safety_margin=1.0,
                letterbox_background="blur",
            )
        )
    return candidates
