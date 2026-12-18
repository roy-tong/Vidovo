from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image

from uep.encoding import ffmpeg_identity, video_encoder_arguments
from uep.project import RenderRecipe, sha256_file
from uep.reproject import estimate_effective_horizontal_samples, render_perspective
from uep.spatial import VirtualCamera
from uep.temporal import TimeBase


@dataclass(frozen=True)
class RenderResult:
    output_path: Path
    sha256: str
    frame_count: int
    cached: bool
    backend: str
    effective_horizontal_samples: float


def _ffmpeg_version() -> str:
    executable = imageio_ffmpeg.get_ffmpeg_exe()
    output = subprocess.run(
        [executable, "-version"], check=True, capture_output=True, text=True
    ).stdout
    return output.splitlines()[0]


def render_shot(
    spherical_image_path: Path,
    camera: VirtualCamera,
    recipe: RenderRecipe,
    output_path: Path,
) -> RenderResult:
    source = spherical_image_path.resolve()
    output_path = output_path.resolve()
    if source == output_path:
        raise ValueError("render output cannot overwrite its source")
    if recipe.output_width % 2 or recipe.output_height % 2:
        raise ValueError("yuv420p output requires even width and height")
    time_base = TimeBase(num=recipe.frame_rate_den, den=recipe.frame_rate_num)
    frame_count = time_base.ns_to_frame_rounded(recipe.rendered_duration_ns)
    recipe_hash = recipe.content_sha256()
    sidecar_path = output_path.with_suffix(output_path.suffix + ".json")

    if output_path.exists() and sidecar_path.exists():
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        if (
            sidecar.get("render_recipe_sha256") == recipe_hash
            and sidecar.get("output_sha256") == sha256_file(output_path)
            and all(sidecar.get(key) == value for key, value in ffmpeg_identity().items())
        ):
            return RenderResult(
                output_path=output_path,
                sha256=sidecar["output_sha256"],
                frame_count=frame_count,
                cached=True,
                backend=recipe.backend,
                effective_horizontal_samples=estimate_effective_horizontal_samples(
                    Image.open(source).width,
                    camera.at(recipe.rendered_range_ns[0]).hfov_rad,
                ),
            )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    spherical = np.asarray(Image.open(source).convert("RGB"))
    start_ns, _ = recipe.rendered_range_ns
    rate = f"{recipe.frame_rate_num}/{recipe.frame_rate_den}"
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s:v",
        f"{recipe.output_width}x{recipe.output_height}",
        "-r",
        rate,
        "-i",
        "-",
        "-an",
        "-frames:v",
        str(frame_count),
        *video_encoder_arguments(recipe.codec),
        "-pix_fmt",
        recipe.pixel_format,
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for frame_index in range(frame_count):
            media_time_ns = start_ns + time_base.frame_to_ns(frame_index)
            pose = camera.at(media_time_ns)
            frame = render_perspective(
                spherical,
                recipe.output_width,
                recipe.output_height,
                pose.hfov_rad,
                pose.quaternion_wxyz,
            )
            process.stdin.write(frame.tobytes())
        process.stdin.close()
    except Exception:
        process.kill()
        output_path.unlink(missing_ok=True)
        raise
    stderr = process.stderr.read().decode("utf-8", errors="replace")
    return_code = process.wait()
    if return_code:
        output_path.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg rendering failed: {stderr.strip()}")

    output_hash = sha256_file(output_path)
    effective_samples = estimate_effective_horizontal_samples(
        spherical.shape[1], camera.at(start_ns).hfov_rad
    )
    sidecar = {
        "schema": "uep.render-result/1",
        "render_recipe_sha256": recipe_hash,
        "output_sha256": output_hash,
        "frame_count": frame_count,
        "backend": recipe.backend,
        "backend_version": recipe.backend_version,
        **ffmpeg_identity(),
        "effective_horizontal_samples": effective_samples,
        "audio": "NOT_PRESENT_IN_SYNTHETIC_SOURCE",
    }
    sidecar_path.write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
    return RenderResult(
        output_path=output_path,
        sha256=output_hash,
        frame_count=frame_count,
        cached=False,
        backend=recipe.backend,
        effective_horizontal_samples=effective_samples,
    )
