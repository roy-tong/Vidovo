"""Color delivery, LUT intensity blending, macOS Rec.709-A tagging & NLE aspect/proxy guards."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, List, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field


ColorDeliveryMode = Literal["graded_direct", "log_passthrough"]
ColorProfile = Literal["rec709", "rec709a_macos", "log_10bit"]


class ColorDeliveryConfig(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    delivery_mode: ColorDeliveryMode = "graded_direct"
    color_profile: ColorProfile = "rec709"
    bit_depth: Literal[8, 10] = 8
    lut_cube_path: Optional[str] = None
    lut_intensity: float = Field(default=1.0, ge=0.0, le=1.0)
    apply_globally: bool = True


def build_color_ffmpeg_args(config: ColorDeliveryConfig) -> dict[str, Any]:
    """Translate ColorDeliveryConfig into deterministic FFmpeg filter & color-tag arguments."""
    vf_filters: List[str] = []
    color_tags: List[str] = []
    warnings: List[str] = []

    if config.delivery_mode == "log_passthrough":
        pixel_format = "yuv420p10le" if config.bit_depth == 10 else "yuv420p"
        if config.lut_cube_path:
            warnings.append("LUT ignored in log_passthrough mode to preserve 10-bit Log dynamic range for NLE grading.")
        return {
            "vf_filters": vf_filters,
            "color_tags": color_tags,
            "pixel_format": pixel_format,
            "warnings": warnings,
        }

    # Direct graded delivery: optional .cube LUT with adjustable intensity (0.0..1.0)
    if config.lut_cube_path and config.lut_intensity > 0.0:
        lut_path = Path(config.lut_cube_path).expanduser().resolve()
        if not lut_path.is_file():
            raise FileNotFoundError(f"LUT file not found: {lut_path}")
        escaped = str(lut_path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
        if config.lut_intensity >= 0.999:
            vf_filters.append(f"lut3d=file='{escaped}'")
        else:
            alpha = round(float(config.lut_intensity), 4)
            inv = round(1.0 - alpha, 4)
            vf_filters.append(
                f"split[orig][lutsrc];[lutsrc]lut3d=file='{escaped}'[graded];"
                f"[orig][graded]blend=all_expr='A*{inv}+B*{alpha}'"
            )

    if config.color_profile == "rec709a_macos":
        # macOS QuickTime Rec.709-A (nclc 1-1-1) prevents gamma shift on Apple displays
        color_tags = [
            "-color_primaries", "bt709",
            "-color_trc", "bt709",
            "-colorspace", "bt709",
            "-movflags", "+write_colr",
        ]
    elif config.color_profile == "rec709":
        color_tags = [
            "-color_primaries", "bt709",
            "-color_trc", "bt709",
            "-colorspace", "bt709",
        ]
    elif config.color_profile == "log_10bit":
        pixel_format = "yuv420p10le"
        return {
            "vf_filters": vf_filters,
            "color_tags": color_tags,
            "pixel_format": pixel_format,
            "warnings": warnings,
        }

    pixel_format = "yuv420p10le" if config.bit_depth == 10 else "yuv420p"
    return {
        "vf_filters": vf_filters,
        "color_tags": color_tags,
        "pixel_format": pixel_format,
        "warnings": warnings,
    }


def check_nle_aspect_letterbox(
    source_width: int,
    source_height: int,
    timeline_width: int,
    timeline_height: int,
) -> dict[str, Any]:
    """Detect 2:1 ERP (e.g. 7680x3840) -> 16:9 NLE (7680x4320) black letterbox mismatch."""
    if source_width <= 0 or source_height <= 0 or timeline_width <= 0 or timeline_height <= 0:
        raise ValueError("dimensions must be positive")
    src_ar = source_width / source_height
    tl_ar = timeline_width / timeline_height
    ratio_diff = abs(src_ar - tl_ar) / tl_ar
    has_letterbox_risk = ratio_diff > 0.02
    # Required uniform scale factor to fill timeline without top/bottom or left/right bars
    if src_ar > tl_ar:
        # Wider source (2:1 ERP) inside 16:9 timeline -> top/bottom black bars if fit-width
        fill_scale = round(src_ar / tl_ar, 4)
        bar_location = "top_bottom"
    elif src_ar < tl_ar:
        fill_scale = round(tl_ar / src_ar, 4)
        bar_location = "left_right"
    else:
        fill_scale = 1.0
        bar_location = "none"

    is_erp_2_1 = abs(src_ar - 2.0) < 0.03
    downscale_warning = timeline_width < source_width and is_erp_2_1
    recommendations: List[str] = []
    if has_letterbox_risk:
        recommendations.append(
            f"Source {source_width}x{source_height} (AR={src_ar:.3f}) in {timeline_width}x{timeline_height} "
            f"(AR={tl_ar:.3f}) causes {bar_location} black bars; apply uniform scale >= {fill_scale}x or "
            "enable spherical reframe plugin before export."
        )
    if downscale_warning:
        recommendations.append(
            f"Timeline width ({timeline_width}px) is smaller than 2:1 panoramic source ({source_width}px); "
            "use native-resolution timeline with 1/4 proxy editing to preserve reframed detail."
        )
    return {
        "has_letterbox_risk": has_letterbox_risk,
        "bar_location": bar_location,
        "recommended_fill_scale": fill_scale,
        "is_erp_2_1": is_erp_2_1,
        "downscale_detail_loss_risk": downscale_warning,
        "recommendations": recommendations,
    }


def recommend_nle_proxy_profile(
    source_width: int,
    source_height: int,
    *,
    platform_name: Optional[str] = None,
) -> dict[str, Any]:
    """Recommend 1/4-resolution NLE proxy codec & dimensions (ProRes 422 LT macOS / DNxHR LB Win)."""
    plat = platform_name or sys.platform
    scale_divisor = 4 if source_width >= 5760 else (2 if source_width >= 3840 else 1)
    proxy_w = max(2, (source_width // scale_divisor) // 2 * 2)
    proxy_h = max(2, (source_height // scale_divisor) // 2 * 2)
    if plat == "darwin":
        codec = "prores_422_lt"
        ffmpeg_codec = "prores_ks"
        container = "mov"
    else:
        codec = "dnxhr_lb"
        ffmpeg_codec = "dnxhd"
        container = "mov"
    return {
        "platform": plat,
        "scale_divisor": scale_divisor,
        "proxy_width": proxy_w,
        "proxy_height": proxy_h,
        "proxy_codec": codec,
        "ffmpeg_codec": ffmpeg_codec,
        "container": container,
        "disable_proxies_on_final_export": True,
    }


def compute_cross_shot_color_match(
    shot_rgb_samples: dict[str, "Any"],
    *,
    max_brightness_shift: float = 0.14,
    max_wb_gain_shift: float = 0.12,
) -> dict[str, dict[str, Any]]:
    """P2-8: Compute bounded per-shot exposure & white-balance matching filters across mixed flat + 360° cuts.

    Prevents jarring brightness or warmth jumps when cutting between smartphone planar clips and
    panoramic camera footage, returning deterministic FFmpeg ``eq`` and ``colorbalance`` filters per shot.
    """
    import numpy as np

    if not shot_rgb_samples:
        return {}

    stats: dict[str, tuple[float, float, float, float]] = {}
    for shot_id, sample in shot_rgb_samples.items():
        arr = np.asarray(sample, dtype=np.float32)
        if arr.ndim < 3 or arr.shape[-1] < 3 or arr.size == 0:
            continue
        r_med = float(np.median(arr[..., 0])) / 255.0
        g_med = float(np.median(arr[..., 1])) / 255.0
        b_med = float(np.median(arr[..., 2])) / 255.0
        luma = 0.2126 * r_med + 0.7152 * g_med + 0.0722 * b_med
        stats[shot_id] = (max(1e-3, luma), max(1e-3, r_med), max(1e-3, g_med), max(1e-3, b_med))

    if not stats:
        return {}

    target_luma = float(np.median([v[0] for v in stats.values()]))
    target_r_g = float(np.median([v[1] / v[2] for v in stats.values()]))
    target_b_g = float(np.median([v[3] / v[2] for v in stats.values()]))

    plan: dict[str, dict[str, Any]] = {}
    for shot_id, (luma, r_med, g_med, b_med) in stats.items():
        raw_b_shift = target_luma - luma
        b_shift = round(max(-max_brightness_shift, min(max_brightness_shift, raw_b_shift * 0.75)), 4)

        cur_r_g = r_med / g_med
        cur_b_g = b_med / g_med
        rm_shift = round(max(-max_wb_gain_shift, min(max_wb_gain_shift, (target_r_g - cur_r_g) * 0.5)), 4)
        bm_shift = round(max(-max_wb_gain_shift, min(max_wb_gain_shift, (target_b_g - cur_b_g) * 0.5)), 4)

        vf_parts: List[str] = []
        if abs(b_shift) >= 0.008:
            vf_parts.append(f"eq=brightness={b_shift:.4f}")
        if abs(rm_shift) >= 0.008 or abs(bm_shift) >= 0.008:
            vf_parts.append(f"colorbalance=rm={rm_shift:.4f}:bm={bm_shift:.4f}")

        plan[shot_id] = {
            "measured_luma": round(luma, 4),
            "target_luma": round(target_luma, 4),
            "brightness_shift": b_shift,
            "wb_red_mid_shift": rm_shift,
            "wb_blue_mid_shift": bm_shift,
            "ffmpeg_vf": ",".join(vf_parts),
        }
    return plan
