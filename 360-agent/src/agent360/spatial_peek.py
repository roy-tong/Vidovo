"""Zero-Nested-LLM Spatial Visual Probe (`vidovo peek` / MCP `peek_spatial_view`).

Gives any multimodal host agent (Claude Code, Codex, OpenClaw, Cursor, Gemini) direct
"spatial eyes" over 360-degree equirectangular and planar footage WITHOUT requiring a
second nested LLM API key inside Vidovo:
- Detects L0-L4 projection facts
- Optionally auto-levels tilted 360 mounts using 360-sphere sky/ground dipole leveling
- Renders a labeled 6-direction (or custom yaw/pitch) JPEG contact sheet + individual tiles
- Returns lightweight physical measurements + file paths for the host agent to inspect.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Optional, Sequence

import av
import numpy as np
from PIL import Image, ImageDraw

from uep.horizon import apply_spherical_visual_horizon_leveling, estimate_spherical_horizon_quaternion
from uep.media import EquirectangularSphericalStream
from uep.projection import detect_projection
from uep.reproject import render_perspective
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler

SPATIAL_PEEK_SCHEMA = "vidovo.spatial-peek/1"

DEFAULT_SIX_DIRECTIONS: tuple[tuple[str, float, float], ...] = (
    ("front", 0.0, 0.0),
    ("right", 90.0, 0.0),
    ("back", 180.0, 0.0),
    ("left", -90.0, 0.0),
    ("up", 0.0, 42.0),
    ("down", 0.0, -32.0),
)


def _frame_quick_stats(rgb: np.ndarray) -> dict[str, float]:
    arr = rgb.astype(np.float32)
    luma = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) * (100.0 / 255.0)
    mean_ire = float(np.mean(luma))
    if luma.shape[0] >= 4 and luma.shape[1] >= 4:
        lap = (
            -4.0 * luma[1:-1, 1:-1]
            + luma[:-2, 1:-1]
            + luma[2:, 1:-1]
            + luma[1:-1, :-2]
            + luma[1:-1, 2:]
        )
        sharpness = float(np.var(lap))
    else:
        sharpness = 0.0
    over_ratio = float(np.mean(luma >= 98.0))
    under_ratio = float(np.mean(luma <= 2.0))
    return {
        "mean_luma_ire": round(mean_ire, 2),
        "sharpness_var": round(sharpness, 2),
        "overexposed_ratio": round(over_ratio, 4),
        "underexposed_ratio": round(under_ratio, 4),
    }


def _annotate_tile(img: Image.Image, label: str) -> Image.Image:
    out = img.copy()
    draw = ImageDraw.Draw(out)
    pad = 4
    box_h = 20
    draw.rectangle([0, 0, out.width, box_h], fill=(12, 16, 22))
    draw.text((pad, 3), label, fill=(235, 245, 255))
    return out


def _compose_grid(tiles: Sequence[Image.Image], cols: int = 3) -> Image.Image:
    if not tiles:
        return Image.new("RGB", (320, 180), (15, 18, 24))
    tile_w = tiles[0].width
    tile_h = tiles[0].height
    rows = max(1, math.ceil(len(tiles) / max(1, cols)))
    sheet = Image.new("RGB", (tile_w * cols, tile_h * rows), (12, 15, 20))
    for idx, tile in enumerate(tiles):
        r = idx // cols
        c = idx % cols
        resized = tile if (tile.width == tile_w and tile.height == tile_h) else tile.resize((tile_w, tile_h))
        sheet.paste(resized, (c * tile_w, r * tile_h))
    return sheet


def _sample_planar_frames(media_path: Path, count: int = 6) -> tuple[list[tuple[float, np.ndarray]], float]:
    frames: list[tuple[float, np.ndarray]] = []
    duration_s = 0.0
    with av.open(str(media_path)) as container:
        if not container.streams.video:
            return frames, duration_s
        vstream = container.streams.video[0]
        if container.duration:
            duration_s = float(container.duration) / float(av.time_base)
        elif vstream.duration and vstream.time_base:
            duration_s = float(vstream.duration * vstream.time_base)
        total_frames = int(vstream.frames or 0)
        step = max(1, total_frames // max(1, count * 2)) if total_frames >= count else 1
        collected: list[tuple[float, np.ndarray]] = []
        for idx, frame in enumerate(container.decode(vstream)):
            if idx % step == 0:
                ts = float(frame.time) if frame.time is not None else float(idx) / max(1.0, float(vstream.average_rate or 25))
                rgb = frame.to_ndarray(format="rgb24")
                collected.append((ts, rgb))
                if len(collected) >= count * 3:
                    break
        if len(collected) <= count:
            frames = collected
        else:
            picks = [round(i * (len(collected) - 1) / (count - 1)) for i in range(count)]
            frames = [collected[i] for i in sorted(set(picks))]
        if duration_s <= 0.0 and frames:
            duration_s = max(0.04, frames[-1][0])
    return frames, duration_s


def _fast_seek_rgb_frame(
    media_path: Path,
    time_seconds: Optional[float],
    *,
    max_width: int = 1920,
) -> tuple[np.ndarray, float, float]:
    """Decode a single RGB frame near `time_seconds` using container seek + decoder-side scaling."""
    with av.open(str(media_path)) as container:
        if not container.streams.video:
            raise ValueError(f"no video stream found in {media_path}")
        vstream = container.streams.video[0]
        dur_s = 0.0
        if container.duration:
            dur_s = float(container.duration) / float(av.time_base)
        elif vstream.duration and vstream.time_base:
            dur_s = float(vstream.duration * vstream.time_base)
        target_s = (dur_s * 0.5) if time_seconds is None else max(0.0, min(dur_s or float(time_seconds), float(time_seconds)))
        if target_s > 0.25 and container.duration:
            try:
                container.seek(int(target_s * av.time_base), any_frame=False, backward=True)
            except Exception:
                pass
        sw = int(vstream.width or 1280)
        sh = int(vstream.height or 640)
        out_w = min(max_width, sw)
        out_h = max(2, int(round(sh * (out_w / max(1, sw)))) // 2 * 2)
        chosen_rgb: Optional[np.ndarray] = None
        chosen_ts = 0.0
        for idx, frame in enumerate(container.decode(vstream)):
            ts = float(frame.time) if frame.time is not None else 0.0
            chosen_ts = ts
            if ts >= target_s - 0.05 or idx >= 90:
                chosen_rgb = frame.reformat(width=out_w, height=out_h, format="rgb24").to_ndarray()
                break
            if chosen_rgb is None:
                chosen_rgb = frame.reformat(width=out_w, height=out_h, format="rgb24").to_ndarray()
        if chosen_rgb is None:
            raise ValueError(f"failed to decode any video frame from {media_path}")
        return chosen_rgb, round(chosen_ts, 3), round(dur_s, 3)


def peek_spatial_media(
    media_path: str | Path,
    output_dir: str | Path,
    *,
    time_seconds: Optional[float] = None,
    directions: Optional[Sequence[tuple[str, float, float]]] = None,
    hfov_deg: float = 92.0,
    tile_width: int = 420,
    tile_height: int = 236,
    auto_level_horizon: bool = True,
    projection_override: Optional[str] = None,
) -> dict[str, Any]:
    """Generate a leveled 6-direction perspective contact sheet (360) or temporal strip (planar)."""
    src = Path(media_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"media file not found: {src}")
    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if projection_override:
        proj_type = projection_override.upper()
        proj_conf = 1.0
    else:
        proj = detect_projection(src)
        proj_type = proj.projection.type.upper()
        proj_conf = round(float(proj.classification.confidence), 4)
    is_panoramic = proj_type in ("EQUIRECTANGULAR", "PANORAMIC_EQUIRECTANGULAR", "PANORAMIC")

    views_meta: list[dict[str, Any]] = []
    annotated_tiles: list[Image.Image] = []
    horizon_receipt: dict[str, Any] = {"status": "NOT_APPLICABLE", "applied": False}
    sampled_time_s = 0.0

    if is_panoramic:
        dirs = list(directions or DEFAULT_SIX_DIRECTIONS)
        erp_rgb, sampled_time_s, _dur_s = _fast_seek_rgb_frame(src, time_seconds, max_width=1920)

        if auto_level_horizon:
            est = estimate_spherical_horizon_quaternion(erp_rgb)
            horizon_receipt = dict(est)
        else:
            horizon_receipt = {"status": "DISABLED", "applied": False}

        hfov_rad = math.radians(max(30.0, min(125.0, float(hfov_deg))))
        for name, yaw_deg, pitch_deg in dirs:
            q = quaternion_from_euler(math.radians(yaw_deg), math.radians(-pitch_deg), 0.0)
            cam = VirtualCamera(
                camera_id=f"peek_{name}",
                reference_frame="horizon",
                aspect_ratio=(16, 9),
                keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=q.tolist(), hfov_rad=hfov_rad)],
            )
            leveled_applied = False
            if auto_level_horizon:
                cam, lvl = apply_spherical_visual_horizon_leveling(cam, erp_rgb)
                leveled_applied = bool(lvl.get("applied"))
                horizon_receipt["applied"] = leveled_applied
            rendered_rgb = render_perspective(
                erp_rgb,
                tile_width,
                tile_height,
                hfov_rad,
                cam.keyframes[0].quaternion_wxyz,
            )
            stats = _frame_quick_stats(rendered_rgb)
            tile_img = Image.fromarray(rendered_rgb)
            safe_name = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in name)
            tile_path = out_dir / f"peek_{safe_name}.jpg"
            tile_img.save(tile_path, format="JPEG", quality=88)
            label = f"{name} | yaw {yaw_deg:+.0f}° pitch {pitch_deg:+.0f}°" + (" [leveled]" if leveled_applied else "")
            annotated_tiles.append(_annotate_tile(tile_img, label))
            views_meta.append(
                {
                    "view_name": name,
                    "yaw_deg": round(yaw_deg, 2),
                    "pitch_deg": round(pitch_deg, 2),
                    "hfov_deg": round(hfov_deg, 2),
                    "horizon_leveled": leveled_applied,
                    "tile_path": str(tile_path),
                    **stats,
                }
            )
    else:
        sampled, dur_s = _sample_planar_frames(src, count=6)
        sampled_time_s = round(sampled[0][0], 3) if sampled else 0.0
        for idx, (ts, rgb) in enumerate(sampled):
            stats = _frame_quick_stats(rgb)
            tile_img = Image.fromarray(rgb).resize((tile_width, tile_height))
            tile_path = out_dir / f"peek_t{idx + 1:02d}.jpg"
            tile_img.save(tile_path, format="JPEG", quality=88)
            annotated_tiles.append(_annotate_tile(tile_img, f"frame #{idx + 1} | t={ts:.2f}s"))
            views_meta.append(
                {
                    "view_name": f"frame_{idx + 1:02d}",
                    "time_seconds": round(ts, 3),
                    "tile_path": str(tile_path),
                    **stats,
                }
            )

    sheet = _compose_grid(annotated_tiles, cols=3)
    sheet_path = out_dir / "peek_contact_sheet.jpg"
    sheet.save(sheet_path, format="JPEG", quality=90)

    return {
        "schema": SPATIAL_PEEK_SCHEMA,
        "media_path": str(src),
        "projection_type": proj_type,
        "projection_confidence": proj_conf,
        "is_panoramic": is_panoramic,
        "sampled_time_seconds": sampled_time_s,
        "horizon_leveling": horizon_receipt,
        "contact_sheet_path": str(sheet_path),
        "view_count": len(views_meta),
        "views": views_meta,
    }
