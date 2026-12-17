"""Frame-Level Shot Quality Gate, Dead-Pause/Hesitation Trimming, Mixed-Move Splitting & B-Roll Pool (v1.19 P0).

Encodes core professional shot-selection rules extracted from editor workflows
(BV1fniyBVEjk, BV1zp4y1Y7N7, BV1Zp4y1a7ah):
1. 0-100 IRE luminance waveform gate (rejects clipped highlights / crushed shadows / severe blur / shake).
2. Dead-pause & hesitation trimming (cuts pre-action setup stillness and post-action trailing pauses).
3. Mixed intra-shot camera-move splitting (splits push-then-pull or pan-then-zoom hesitation).
4. Dedicated Empty-Shot (B-Roll) Pool indexed by mood, scale, motion energy, and editorial function.
"""

from __future__ import annotations

import math
from typing import Any, Literal, Optional, Sequence

import numpy as np
from pydantic import BaseModel, ConfigDict, Field


class FrameQualityGateReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frame_count: int
    mean_ire: float = Field(ge=0.0, le=100.0)
    overexposed_ratio: float = Field(ge=0.0, le=1.0)
    underexposed_ratio: float = Field(ge=0.0, le=1.0)
    sharpness_score: float = Field(ge=0.0)
    camera_shake_rms: float = Field(ge=0.0)
    defects: list[str] = Field(default_factory=list)
    verdict: Literal["PASS", "PASS_WITH_GAP", "QUALITY_REJECTED"]


def _rgb_to_luma_ire(frame_rgb: np.ndarray) -> np.ndarray:
    arr = np.asarray(frame_rgb, dtype=np.float32)
    if arr.ndim == 2:
        luma = arr
    else:
        luma = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
    # Map 0..255 to 0..100 IRE scale
    return luma * (100.0 / 255.0)


def _laplacian_sharpness(luma_ire: np.ndarray) -> float:
    if luma_ire.shape[0] < 3 or luma_ire.shape[1] < 3:
        return 0.0
    lap = (
        -4.0 * luma_ire[1:-1, 1:-1]
        + luma_ire[:-2, 1:-1]
        + luma_ire[2:, 1:-1]
        + luma_ire[1:-1, :-2]
        + luma_ire[1:-1, 2:]
    )
    return float(np.var(lap))


def analyze_frame_quality_gate(
    frames_rgb: Sequence[np.ndarray],
    *,
    max_overexposed_ratio: float = 0.22,
    max_underexposed_ratio: float = 0.35,
    min_sharpness_var: float = 4.0,
    max_shake_rms: float = 18.0,
    intentional_shake: bool = False,
) -> FrameQualityGateReport:
    """Evaluate 0-100 IRE exposure clipping, focus sharpness, and camera stability on sampled frames."""
    if not frames_rgb:
        return FrameQualityGateReport(
            frame_count=0,
            mean_ire=0.0,
            overexposed_ratio=0.0,
            underexposed_ratio=0.0,
            sharpness_score=0.0,
            camera_shake_rms=0.0,
            defects=["no_frames"],
            verdict="QUALITY_REJECTED",
        )

    ires: list[float] = []
    over_ratios: list[float] = []
    under_ratios: list[float] = []
    sharpnesses: list[float] = []
    frame_diffs: list[float] = []
    prev_luma: Optional[np.ndarray] = None

    for frame in frames_rgb:
        luma = _rgb_to_luma_ire(frame)
        ires.append(float(np.mean(luma)))
        over_ratios.append(float(np.mean(luma >= 98.0)))
        under_ratios.append(float(np.mean(luma <= 2.0)))
        sharpnesses.append(_laplacian_sharpness(luma))
        if prev_luma is not None and prev_luma.shape == luma.shape:
            frame_diffs.append(float(np.sqrt(np.mean((luma - prev_luma) ** 2))))
        prev_luma = luma

    mean_ire = float(np.mean(ires))
    over_r = float(np.mean(over_ratios))
    under_r = float(np.mean(under_ratios))
    sharp = float(np.mean(sharpnesses))
    shake = float(np.mean(frame_diffs)) if frame_diffs else 0.0

    defects: list[str] = []
    hard_fail = False
    if over_r > max_overexposed_ratio:
        defects.append("overexposed_clipped")
        hard_fail = True
    elif over_r > max_overexposed_ratio * 0.65:
        defects.append("highlight_clipping_warning")

    if under_r > max_underexposed_ratio:
        defects.append("underexposed_crushed")
        hard_fail = True

    if sharp < min_sharpness_var:
        defects.append("out_of_focus_or_soft")
        hard_fail = True

    if not intentional_shake and shake > max_shake_rms:
        defects.append("unstable_camera_shake")
        hard_fail = True

    verdict: Literal["PASS", "PASS_WITH_GAP", "QUALITY_REJECTED"] = (
        "QUALITY_REJECTED" if hard_fail else ("PASS_WITH_GAP" if defects else "PASS")
    )
    return FrameQualityGateReport(
        frame_count=len(frames_rgb),
        mean_ire=round(mean_ire, 2),
        overexposed_ratio=round(over_r, 4),
        underexposed_ratio=round(under_r, 4),
        sharpness_score=round(sharp, 3),
        camera_shake_rms=round(shake, 3),
        defects=defects,
        verdict=verdict,
    )


def trim_dead_pauses_and_hesitation(
    motion_samples: Sequence[tuple[int, float]],
    start_ns: int,
    end_ns: int,
    *,
    active_threshold: float = 0.18,
    lead_pad_ns: int = 160_000_000,
    tail_pad_ns: int = 200_000_000,
    min_kept_duration_ns: int = 600_000_000,
) -> dict[str, Any]:
    """Trim pre-action dead setup stillness and post-action trailing pauses so cuts land on action."""
    if end_ns <= start_ns:
        raise ValueError("end_ns must be greater than start_ns")
    in_range = sorted(
        [(int(t), float(m)) for t, m in motion_samples if start_ns <= int(t) <= end_ns],
        key=lambda x: x[0],
    )
    if not in_range:
        return {
            "trimmed_start_ns": start_ns,
            "trimmed_end_ns": end_ns,
            "trimmed_head_ns": 0,
            "trimmed_tail_ns": 0,
            "trimmed": False,
        }

    active = [t for t, m in in_range if m >= active_threshold]
    if not active:
        return {
            "trimmed_start_ns": start_ns,
            "trimmed_end_ns": end_ns,
            "trimmed_head_ns": 0,
            "trimmed_tail_ns": 0,
            "trimmed": False,
        }

    new_start = max(start_ns, active[0] - lead_pad_ns)
    new_end = min(end_ns, active[-1] + tail_pad_ns)
    if new_end - new_start < min_kept_duration_ns:
        mid = (active[0] + active[-1]) // 2
        new_start = max(start_ns, mid - min_kept_duration_ns // 2)
        new_end = min(end_ns, new_start + min_kept_duration_ns)
        if new_end - new_start < min_kept_duration_ns:
            new_start = max(start_ns, new_end - min_kept_duration_ns)

    head_cut = new_start - start_ns
    tail_cut = end_ns - new_end
    return {
        "trimmed_start_ns": new_start,
        "trimmed_end_ns": new_end,
        "trimmed_head_ns": head_cut,
        "trimmed_tail_ns": tail_cut,
        "trimmed": (head_cut > 0 or tail_cut > 0),
    }


def split_mixed_camera_moves(
    velocity_samples: Sequence[tuple[int, float, float]],
    start_ns: int,
    end_ns: int,
    *,
    min_segment_ns: int = 800_000_000,
    reversal_threshold: float = 6.0,
) -> list[dict[str, Any]]:
    """Split a single shot that contains contradictory moves (e.g. push-then-pull or pan-then-zoom).

    Each sample is ``(media_time_ns, pan_vel_deg_s, zoom_vel_deg_s)``.
    """
    pts = sorted(
        [(int(t), float(pv), float(zv)) for t, pv, zv in velocity_samples if start_ns <= int(t) <= end_ns],
        key=lambda x: x[0],
    )
    if len(pts) < 3:
        return [{"start_ns": start_ns, "end_ns": end_ns, "dominant_move": "single"}]

    split_points: list[int] = [start_ns]
    prev_dom: Optional[str] = None
    prev_sign = 0

    for t_ns, pv, zv in pts:
        if abs(pv) < reversal_threshold and abs(zv) < reversal_threshold:
            continue
        if abs(pv) >= abs(zv):
            dom = "pan"
            sign = 1 if pv > 0 else -1
        else:
            dom = "zoom"
            sign = 1 if zv > 0 else -1

        changed = prev_dom is not None and (dom != prev_dom or sign != prev_sign)
        if changed and (t_ns - split_points[-1]) >= min_segment_ns and (end_ns - t_ns) >= min_segment_ns:
            split_points.append(t_ns)
        prev_dom, prev_sign = dom, sign

    split_points.append(end_ns)
    segments: list[dict[str, Any]] = []
    for a, b in zip(split_points, split_points[1:]):
        sub = [p for p in pts if a <= p[0] <= b]
        mean_pv = sum(abs(p[1]) for p in sub) / max(1, len(sub))
        mean_zv = sum(abs(p[2]) for p in sub) / max(1, len(sub))
        if mean_pv < reversal_threshold and mean_zv < reversal_threshold:
            move = "static"
        elif mean_pv >= mean_zv:
            move = "pan"
        else:
            move = "zoom"
        segments.append({"start_ns": a, "end_ns": b, "dominant_move": move})
    return segments


class EmptyShotEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shot_or_event_id: str
    start_ns: int
    end_ns: int
    mood: Literal["bright", "calm", "dramatic", "warm", "neutral"]
    scale: str = "WS"
    motion_energy: float = Field(default=0.2, ge=0.0, le=1.0)
    functions: list[Literal["establish", "transition", "neutral_axis_fix", "elevation"]] = Field(default_factory=list)
    description: str = ""


def classify_broll_pool(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Build a dedicated Empty-Shot (B-Roll) Pool indexed by mood and editorial function (BV1Zp4y1a7ah)."""
    entries: list[EmptyShotEntry] = []
    by_function: dict[str, list[str]] = {
        "establish": [],
        "transition": [],
        "neutral_axis_fix": [],
        "elevation": [],
    }

    for idx, item in enumerate(items):
        subjs = list(item.get("subjects") or item.get("subject_ids") or ())
        cats = [str(c).lower() for c in (item.get("categories") or ())]
        roles = [str(r).upper() for r in (item.get("shot_roles") or ())]
        is_empty = (len(subjs) == 0) or ("b_roll" in cats) or ("scenery" in cats and not subjs) or ("B_ROLL" in roles)
        if not is_empty:
            continue

        item_id = str(item.get("shot_id") or item.get("event_id") or f"broll_{idx + 1:03d}")
        start_ns = int(item.get("start_ns", 0))
        end_ns = max(start_ns + 500_000_000, int(item.get("end_ns", start_ns + 3_000_000_000)))
        desc = str(item.get("what_happened") or item.get("description") or "Empty environmental shot")
        lower_desc = desc.lower()
        motion = min(1.0, max(0.0, float(item.get("motion_energy", 0.25))))
        scale = str(item.get("shot_scale") or ("EWS" if "aerial" in lower_desc or "landscape" in lower_desc else "WS"))

        if any(k in lower_desc for k in ("storm", "dark", "cloud", "night", "rain", "阴", "乌云", "夜")):
            mood: Literal["bright", "calm", "dramatic", "warm", "neutral"] = "dramatic"
        elif any(k in lower_desc for k in ("sunset", "golden", "warm", "sunlight", "夕阳", "日落", "暖")):
            mood = "warm"
        elif any(k in lower_desc for k in ("sky", "sun", "blue", "bright", "晴", "阳光", "花")):
            mood = "bright"
        elif motion <= 0.3:
            mood = "calm"
        else:
            mood = "neutral"

        funcs: list[Literal["establish", "transition", "neutral_axis_fix", "elevation"]] = ["transition"]
        if scale in ("EWS", "WS"):
            funcs.append("establish")
        if motion <= 0.45:
            funcs.append("neutral_axis_fix")
        if mood in ("warm", "dramatic", "bright") or float((item.get("six_dim_value") or {}).get("visual_value", 0.0)) >= 0.7:
            funcs.append("elevation")

        entry = EmptyShotEntry(
            shot_or_event_id=item_id,
            start_ns=start_ns,
            end_ns=end_ns,
            mood=mood,
            scale=scale,
            motion_energy=round(motion, 4),
            functions=funcs,
            description=desc,
        )
        entries.append(entry)
        for fn in funcs:
            by_function[fn].append(item_id)

    return {
        "count": len(entries),
        "by_function": by_function,
        "entries": [e.model_dump(mode="json") for e in entries],
    }


def measure_clip_complexity_and_motion_energy(
    media_path: "Any",
    start_ns: int = 0,
    end_ns: Optional[int] = None,
    *,
    max_samples: int = 8,
) -> dict[str, float]:
    """P1-6 (v1.23): Decode real video frames in [start_ns, end_ns] to measure spatial texture
    ``information_complexity`` in [0.05, 1.0] and temporal ``motion_energy`` in [0.02, 1.0].
    """
    from pathlib import Path
    import av

    p = Path(media_path)
    if not p.is_file():
        return {"information_complexity": 0.5, "motion_energy": 0.35}

    lumas: list[np.ndarray] = []
    try:
        with av.open(str(p)) as container:
            if not container.streams.video:
                return {"information_complexity": 0.5, "motion_energy": 0.35}
            vstream = container.streams.video[0]
            tb = float(vstream.time_base) if vstream.time_base is not None else (1.0 / 30.0)
            fps = float(vstream.average_rate) if vstream.average_rate is not None else 25.0
            clip_dur_s = ((end_ns - start_ns) / 1e9) if (end_ns is not None and end_ns > start_ns) else 4.0
            approx_frames = max(1, int(round(clip_dur_s * fps)))
            step = max(1, approx_frames // max(2, max_samples))
            seen_in_window = 0
            for idx, frame in enumerate(container.decode(vstream)):
                t_ns = int(round(frame.pts * tb * 1e9)) if frame.pts is not None else int(round((idx / max(1.0, fps)) * 1e9))
                if t_ns < start_ns:
                    continue
                if end_ns is not None and t_ns > end_ns:
                    break
                if seen_in_window % step == 0:
                    rgb = frame.reformat(width=96, height=54, format="rgb24").to_ndarray().astype(np.float32)
                    luma = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) / 255.0
                    lumas.append(luma)
                    if len(lumas) >= max_samples:
                        break
                seen_in_window += 1
    except Exception:
        return {"information_complexity": 0.5, "motion_energy": 0.35}

    if not lumas:
        return {"information_complexity": 0.5, "motion_energy": 0.35}

    # Spatial gradient density -> information_complexity
    grad_means: list[float] = []
    for luma in lumas:
        gx = float(np.mean(np.abs(np.diff(luma, axis=1))))
        gy = float(np.mean(np.abs(np.diff(luma, axis=0))))
        grad_means.append(0.5 * (gx + gy))
    # Typical natural image gradient mean at 96x54 is ~0.02 (flat sky) to ~0.16 (dense crowd/foliage)
    raw_comp = sum(grad_means) / len(grad_means)
    complexity = round(min(1.0, max(0.05, raw_comp / 0.14)), 4)

    # Inter-frame luminance RMS -> motion_energy
    if len(lumas) >= 2:
        diffs = [float(np.sqrt(np.mean((b - a) ** 2))) for a, b in zip(lumas, lumas[1:])]
        raw_mot = sum(diffs) / len(diffs)
        motion = round(min(1.0, max(0.02, raw_mot / 0.18)), 4)
    else:
        motion = 0.25

    return {"information_complexity": complexity, "motion_energy": motion}
