"""CAM-P308 Planar Render Backend: execute PlanarRenderPlanV2 with FFmpeg crop/letterbox/audio."""

from __future__ import annotations

import json
import math
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Optional

import imageio_ffmpeg

from agent360.v2.recipes import CropRecipe, PlanarRenderPlanV2, TransformTrajectory
from uep.encoding import default_video_codec, video_encoder_arguments
from uep.project import sha256_file
from uep.quality import validate_mp4_output


def build_planar_video_filter(
    plan: PlanarRenderPlanV2,
    *,
    source_width: int,
    source_height: int,
    frame_rate: Fraction,
) -> str:
    """Translate CropRecipe + TransformTrajectory into an exact FFmpeg filtergraph."""
    w_out, h_out = plan.output_width, plan.output_height
    fps_str = f"{frame_rate.numerator}/{frame_rate.denominator}"

    if plan.framing.strategy == "LETTERBOX_FIT":
        if plan.framing.letterbox_background == "black":
            return (
                f"scale={w_out}:{h_out}:force_original_aspect_ratio=decrease,"
                f"pad={w_out}:{h_out}:(ow-iw)/2:(oh-ih)/2:color=black,"
                f"fps={fps_str}"
            )
        # Default safe pad with dark neutral background
        return (
            f"scale={w_out}:{h_out}:force_original_aspect_ratio=decrease,"
            f"pad={w_out}:{h_out}:(ow-iw)/2:(oh-ih)/2:color=0x101010,"
            f"fps={fps_str}"
        )

    kfs = plan.motion.keyframes
    first = kfs[0]
    last = kfs[-1]
    is_dynamic = len(kfs) >= 2 and (
        abs(first.cx - last.cx) > 1e-3 or abs(first.cy - last.cy) > 1e-3
    )

    crop_w = max(2, min(source_width, int(round(first.width * source_width)) // 2 * 2))
    crop_h = max(2, min(source_height, int(round(first.height * source_height)) // 2 * 2))
    x0 = max(0, min(source_width - crop_w, int(round((first.cx - first.width / 2.0) * source_width))))
    y0 = max(0, min(source_height - crop_h, int(round((first.cy - first.height / 2.0) * source_height))))

    stab_strength = float(getattr(plan.motion, "stabilization_strength", 0.0) or 0.0)
    stab_filter = ""
    if stab_strength >= 0.08:
        # Bounded FFmpeg deshake edge-mirror stabilization governed by resolution budget
        rx = max(8, min(48, int(round(stab_strength * 48))))
        ry = max(8, min(48, int(round(stab_strength * 48))))
        stab_filter = f"deshake=x=-1:y=-1:w=-1:h=-1:rx={rx}:ry={ry}:edge=mirror,"

    if is_dynamic:
        x1 = max(0, min(source_width - crop_w, int(round((last.cx - last.width / 2.0) * source_width))))
        y1 = max(0, min(source_height - crop_h, int(round((last.cy - last.height / 2.0) * source_height))))
        dur_s = max(0.05, (plan.source_range_ns[1] - plan.source_range_ns[0]) / 1_000_000_000.0)
        x_expr = f"max(0\\,min({source_width - crop_w}\\,{x0}+({x1 - x0})*min(1\\,t/{dur_s:.4f})))"
        y_expr = f"max(0\\,min({source_height - crop_h}\\,{y0}+({y1 - y0})*min(1\\,t/{dur_s:.4f})))"
        return (
            f"{stab_filter}"
            f"crop=w={crop_w}:h={crop_h}:x='{x_expr}':y='{y_expr}',"
            f"scale={w_out}:{h_out}:flags=lanczos,"
            f"fps={fps_str}"
        )

    return (
        f"{stab_filter}"
        f"crop={crop_w}:{crop_h}:{x0}:{y0},"
        f"scale={w_out}:{h_out}:flags=lanczos,"
        f"fps={fps_str}"
    )


def render_planar_plan(
    source_path: Path,
    plan: PlanarRenderPlanV2,
    output_path: Path,
    *,
    source_width: int,
    source_height: int,
    frame_rate: Fraction,
    has_audio: bool,
    recipe_sha256: Optional[str] = None,
) -> dict:
    """Execute PlanarRenderPlanV2 and emit MP4 + sidecar + technical QA."""
    start_ns, end_ns = plan.source_range_ns
    start_frame = math.floor(start_ns * frame_rate.numerator / (1_000_000_000 * frame_rate.denominator))
    end_frame = math.floor(end_ns * frame_rate.numerator / (1_000_000_000 * frame_rate.denominator))
    end_frame = max(start_frame + 1, end_frame)
    frame_count = end_frame - start_frame
    start_seconds = start_frame * frame_rate.denominator / frame_rate.numerator
    duration_seconds = frame_count * frame_rate.denominator / frame_rate.numerator

    output_path.parent.mkdir(parents=True, exist_ok=True)
    vf = build_planar_video_filter(
        plan,
        source_width=source_width,
        source_height=source_height,
        frame_rate=frame_rate,
    )
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start_seconds:.9f}",
        "-i",
        str(source_path),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-frames:v",
        str(frame_count),
        "-t",
        f"{duration_seconds:.9f}",
        "-vf",
        vf,
        *video_encoder_arguments(default_video_codec()),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-af",
        "aresample=async=1:first_pts=0",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    subprocess.run(command, check=True)
    output_sha = sha256_file(output_path)
    technical = validate_mp4_output(
        output_path,
        expected_width=plan.output_width,
        expected_height=plan.output_height,
        expected_fps=frame_rate,
        expected_frames=frame_count,
        expected_has_audio=has_audio,
    )
    if technical["status"] != "PASS":
        raise RuntimeError(f"planar render backend technical QA failed: {technical.get('reasons')}")
    technical["gate"] = "technical_qa"

    duration_ns = round(frame_count * 1_000_000_000 * frame_rate.denominator / frame_rate.numerator)
    sidecar = {
        "schema": "uep.render-result/1",
        "render_recipe_sha256": recipe_sha256 or "",
        "output_sha256": output_sha,
        "frame_count": frame_count,
        "backend": "planar-v2",
        "backend_version": "2.0.0",
        "source": "planar_render_plan_v2",
        "framing_strategy": plan.framing.strategy,
        "motion_type": plan.motion.motion_type,
        "audio": "PRESERVED_AAC" if has_audio else "NOT_PRESENT",
        "effective_horizontal_samples": 0,
        "perceptual_qa": {
            "schema": "org.ovolab.vidovo.perceptual-qa/1",
            "gate": "perceptual_qa",
            "status": "UNCHECKED",
            "delivery_blocking": False,
        },
    }
    output_path.with_suffix(output_path.suffix + ".json").write_text(
        json.dumps(sidecar, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "output": output_path,
        "sha256": output_sha,
        "frame_count": frame_count,
        "start_frame": start_frame,
        "duration_ns": duration_ns,
        "video_filter": vf,
        "technical": technical,
    }
