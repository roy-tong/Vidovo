from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Dict, Optional

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw

from uep.encoding import default_video_codec, video_encoder_arguments
from uep.reproject import direction_field


def create_synthetic_sphere(path: Path, width: int = 1440, height: int = 720) -> Dict:
    if width % 2 or height % 2:
        raise ValueError("synthetic sphere dimensions must be even")
    image = Image.fromarray(direction_field(width, height))
    draw = ImageDraw.Draw(image)
    for column in range(0, width, max(1, width // 12)):
        draw.line((column, 0, column, height - 1), fill=(255, 255, 255), width=1)
    for row in range(0, height, max(1, height // 6)):
        draw.line((0, row, width - 1, row), fill=(255, 255, 255), width=1)

    labels = {
        "FRONT +Z": (0.50, 0.50),
        "RIGHT +X": (0.75, 0.50),
        "LEFT -X": (0.25, 0.50),
        "BACK -Z": (0.01, 0.50),
        "DOWN +Y": (0.50, 0.75),
        "UP -Y": (0.50, 0.25),
    }
    for label, (u, v) in labels.items():
        x, y = int(u * width), int(v * height)
        draw.rectangle((x - 4, y - 14, x + 92, y + 14), fill=(0, 0, 0))
        draw.text((x + 4, y - 8), label, fill=(255, 255, 255))

    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    metadata = {
        "schema": "uep.synthetic-sphere/1",
        "projection": "equirectangular",
        "coordinate_convention": "right-handed RDF",
        "longitude_range_rad": [-math.pi, math.pi],
        "latitude_range_rad": [-math.pi / 2, math.pi / 2],
        "known_directions": labels,
        "width": width,
        "height": height,
    }
    path.with_suffix(".json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return metadata


def create_synthetic_video(
    path: Path,
    width: int = 720,
    height: int = 360,
    frame_rate: int = 30,
    duration_ns: int = 2_000_000_000,
    cut_frame_index: Optional[int] = None,
    draw_grid: bool = True,
) -> Dict:
    if width != height * 2 or width % 2 or height % 2:
        raise ValueError("synthetic video requires even 2:1 dimensions")
    frame_count = round(duration_ns * frame_rate / 1_000_000_000)
    if frame_count < 2 or frame_count * 1_000_000_000 != duration_ns * frame_rate:
        raise ValueError("duration must contain an exact integer number of frames")
    if cut_frame_index is not None and not 0 <= cut_frame_index < frame_count:
        raise ValueError("cut frame index must be inside the video")
    path.parent.mkdir(parents=True, exist_ok=True)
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
        f"{width}x{height}",
        "-r",
        str(frame_rate),
        "-i",
        "-",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=48000:duration={duration_ns / 1_000_000_000}",
        "-frames:v",
        str(frame_count),
        *video_encoder_arguments(default_video_codec(), preset="veryfast"),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-metadata",
        "projection_type=equirectangular",
        "-movflags",
        "+faststart+use_metadata_tags",
        str(path),
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    base = direction_field(width, height)
    block_width = max(2, width // 32)
    band_start = height // 3
    band_end = band_start + max(2, height // 12)
    try:
        for frame_index in range(frame_count):
            frame = base.copy()
            if cut_frame_index is not None and frame_index >= cut_frame_index:
                frame = 255 - frame
            if draw_grid:
                frame[:: max(1, height // 6), :, :] = 255
                frame[:, :: max(1, width // 12), :] = 255
            start_x = round(frame_index * (width + block_width) / (frame_count - 1)) - block_width
            columns = (np.arange(block_width) + start_x) % width
            frame[band_start:band_end, columns, :] = (255, 255, 255)
            marker_x = (frame_index * 7) % width
            frame[:2, marker_x : marker_x + 1, :] = (frame_index * 255 // (frame_count - 1), 0, 0)
            process.stdin.write(frame.tobytes())
        process.stdin.close()
    except Exception:
        process.kill()
        path.unlink(missing_ok=True)
        raise
    stderr = process.stderr.read().decode("utf-8", errors="replace")
    if process.wait():
        path.unlink(missing_ok=True)
        raise RuntimeError(f"synthetic video encoding failed: {stderr.strip()}")
    metadata = {
        "schema": "uep.synthetic-video/1",
        "width": width,
        "height": height,
        "frame_rate": frame_rate,
        "frame_count": frame_count,
        "duration_ns": duration_ns,
        "audio": {"codec": "aac", "sample_rate": 48000, "frequency_hz": 440},
        "moving_subject": "white band crossing the equirectangular seam",
        "draw_grid": draw_grid,
    }
    path.with_suffix(".json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return metadata
