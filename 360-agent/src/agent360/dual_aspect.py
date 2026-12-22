"""Single-command geometry-solved dual-aspect renderer (`16:9` + `9:16` from one spatial source)."""

from __future__ import annotations

import math
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional, Sequence

import av
import imageio_ffmpeg

from agent360.qa.post_render_verifier import verify_rendered_mp4_pixels
from uep.encoding import default_video_codec, video_encoder_arguments
from uep.horizon import apply_spherical_visual_horizon_leveling
from uep.media import EquirectangularSphericalStream
from uep.project import RenderRecipe, model_sha256, sha256_file
from uep.projection import detect_projection
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler
from uep.stream_render import render_stream_shot

DUAL_ASPECT_SCHEMA = "vidovo.dual-aspect-delivery/1"

_ASPECT_CONFIGS: dict[str, tuple[int, int, tuple[int, int], float]] = {
    # aspect: (width, height, aspect_tuple, default_hfov_deg)
    "16:9": (1280, 720, (16, 9), 92.0),
    "9:16": (720, 1280, (9, 16), 68.0),
    "1:1": (1080, 1080, (1, 1), 82.0),
}


def render_dual_aspect_cuts(
    source_path: str | Path,
    output_dir: str | Path,
    *,
    aspect_ratios: Sequence[str] = ("16:9", "9:16"),
    start_seconds: float = 0.0,
    duration_seconds: float = 3.0,
    yaw_deg: float = 0.0,
    pitch_deg: float = 0.0,
    auto_level_horizon: bool = True,
    projection_override: Optional[str] = None,
) -> dict[str, Any]:
    """Deliver independently reframed aspect ratios (e.g. 16:9 + 9:16) from a single spatial/planar source."""
    src = Path(source_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"source video not found: {src}")
    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    proj = detect_projection(src)
    proj_type = (projection_override or proj.projection.type).upper()
    is_panoramic = proj_type in ("EQUIRECTANGULAR", "PANORAMIC_EQUIRECTANGULAR", "PANORAMIC")
    source_sha = sha256_file(src)

    deliveries: dict[str, dict[str, Any]] = {}
    if is_panoramic:
        with EquirectangularSphericalStream(src) as stream:
            start_ns = max(0, min(int(round(start_seconds * 1e9)), max(0, stream.duration_ns - 200_000_000)))
            end_ns = min(stream.duration_ns, start_ns + max(400_000_000, int(round(duration_seconds * 1e9))))
            mid_erp = None
            if auto_level_horizon:
                try:
                    mid_erp = stream.read_frame((start_ns + end_ns) // 2).rgb
                except Exception:
                    mid_erp = None
            fps = stream.frame_rate
            for ar in aspect_ratios:
                w, h, ar_tuple, default_hfov = _ASPECT_CONFIGS.get(ar, _ASPECT_CONFIGS["16:9"])
                hfov_rad = math.radians(default_hfov)
                q = quaternion_from_euler(math.radians(yaw_deg), math.radians(-pitch_deg), 0.0)
                cam = VirtualCamera(
                    camera_id=f"dual_{ar.replace(':', 'x')}",
                    reference_frame="horizon",
                    aspect_ratio=ar_tuple,
                    keyframes=[
                        VirtualCameraKeyframe(media_time_ns=start_ns, quaternion_wxyz=q.tolist(), hfov_rad=hfov_rad),
                        VirtualCameraKeyframe(media_time_ns=end_ns, quaternion_wxyz=q.tolist(), hfov_rad=hfov_rad),
                    ],
                )
                horizon_receipt: dict[str, Any] = {"applied": False, "status": "SKIPPED"}
                if mid_erp is not None:
                    cam, horizon_receipt = apply_spherical_visual_horizon_leveling(cam, mid_erp)
                cam_hash = model_sha256(cam)
                recipe = RenderRecipe(
                    recipe_id=f"dual_{ar.replace(':', 'x')}_{cam_hash[:8]}",
                    asset_id=src.stem,
                    asset_sha256=source_sha,
                    camera_id=cam.camera_id,
                    virtual_camera_sha256=cam_hash,
                    source_range_ns=(start_ns, end_ns),
                    handle_before_ns=0,
                    handle_after_ns=0,
                    output_width=w,
                    output_height=h,
                    frame_rate_num=fps.numerator,
                    frame_rate_den=fps.denominator,
                    codec=default_video_codec(),
                    backend="cpu-stream-reference",
                    backend_version="1.2.0",
                )
                out_mp4 = out_dir / f"{src.stem}_{ar.replace(':', 'x')}.mp4"
                res = render_stream_shot(stream, cam, recipe, out_mp4)
                px = verify_rendered_mp4_pixels(out_mp4, shot_id=f"dual_{ar}")
                deliveries[ar] = {
                    "aspect_ratio": ar,
                    "output_path": str(res.output_path),
                    "sha256": res.sha256,
                    "width": w,
                    "height": h,
                    "hfov_deg": default_hfov,
                    "horizon_leveling": horizon_receipt,
                    "pixel_verdict": px.verdict,
                    "measured_defects": px.measured_defects,
                }
    else:
        with av.open(str(src)) as container:
            vstream = container.streams.video[0]
            sw, sh = int(vstream.width or 1280), int(vstream.height or 720)
            fps = Fraction(vstream.average_rate) if vstream.average_rate else Fraction(30, 1)
        for ar in aspect_ratios:
            w, h, _, _ = _ASPECT_CONFIGS.get(ar, _ASPECT_CONFIGS["16:9"])
            target_ar = w / h
            src_ar = sw / max(1, sh)
            if src_ar > target_ar:
                crop_h = sh
                crop_w = max(2, int(round(sh * target_ar)) // 2 * 2)
            else:
                crop_w = sw
                crop_h = max(2, int(round(sw / target_ar)) // 2 * 2)
            cx = max(0, (sw - crop_w) // 2)
            cy = max(0, (sh - crop_h) // 2)
            out_mp4 = out_dir / f"{src.stem}_{ar.replace(':', 'x')}.mp4"
            vf = f"crop={crop_w}:{crop_h}:{cx}:{cy},scale={w}:{h}:flags=lanczos"
            cmd = [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{max(0.0, start_seconds):.3f}",
                "-i", str(src),
                "-t", f"{max(0.5, duration_seconds):.3f}",
                "-vf", vf,
                *video_encoder_arguments(default_video_codec()),
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                str(out_mp4),
            ]
            subprocess.run(cmd, check=True)
            px = verify_rendered_mp4_pixels(out_mp4, shot_id=f"dual_{ar}")
            deliveries[ar] = {
                "aspect_ratio": ar,
                "output_path": str(out_mp4),
                "sha256": sha256_file(out_mp4),
                "width": w,
                "height": h,
                "crop": [cx, cy, crop_w, crop_h],
                "pixel_verdict": px.verdict,
                "measured_defects": px.measured_defects,
            }

    return {
        "schema": DUAL_ASPECT_SCHEMA,
        "source_path": str(src),
        "source_sha256": source_sha,
        "projection_type": proj_type,
        "is_panoramic": is_panoramic,
        "aspect_ratios": list(aspect_ratios),
        "deliveries": deliveries,
    }
