"""Progressive proxy planning and generation for bounded media segments.

Proxies are low-resolution, time-mapped copies of source segments. They let a
reviewer browse while the high-resolution render is still pending; they are not
deliverables and their timestamps must map back to the source segment.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Optional

from agent360.media_decode import probe_duration_ns
from agent360.media_plan import plan_segments


def proxy_path(source: Path, output_dir: Path, index: int) -> Path:
    return Path(output_dir) / f"{Path(source).stem}.proxy.{index:04d}.mp4"


def build_proxy_command(
    source: Path,
    output: Path,
    start_ns: int,
    end_ns: int,
    *,
    height: int = 360,
    crf: int = 28,
) -> list[str]:
    if end_ns <= start_ns:
        raise ValueError("end_ns must be greater than start_ns")
    if height <= 0 or height % 2:
        raise ValueError("height must be a positive even integer")
    import imageio_ffmpeg

    return [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start_ns / 1e9:.3f}",
        "-i",
        str(source),
        "-t",
        f"{(end_ns - start_ns) / 1e9:.3f}",
        "-vf",
        f"scale=-2:{height}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        str(crf),
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(output),
    ]


def plan_proxies(
    source: Path,
    output_dir: Path,
    *,
    segment_ns: int,
    overlap_ns: int = 0,
    height: int = 360,
    duration_ns: Optional[int] = None,
) -> dict[str, Any]:
    total_ns = duration_ns or probe_duration_ns(Path(source))
    plan = plan_segments(total_ns, segment_ns, overlap_ns)
    proxies = []
    for segment in plan["segments"]:
        output = proxy_path(source, output_dir, segment["index"])
        proxies.append(
            {
                "index": segment["index"],
                "source": str(source),
                "output": str(output),
                "source_start_ns": segment["start_ns"],
                "source_end_ns": segment["end_ns"],
                "duration_ns": segment["duration_ns"],
                "height": height,
                "command": build_proxy_command(
                    source,
                    output,
                    segment["start_ns"],
                    segment["end_ns"],
                    height=height,
                ),
            }
        )
    return {
        "schema": "org.ovolab.vidovo.proxy-plan/1",
        "source": str(source),
        "duration_ns": total_ns,
        "segment_ns": segment_ns,
        "overlap_ns": overlap_ns,
        "height": height,
        "proxy_count": len(proxies),
        "proxies": proxies,
        "note": "Proxy generation is progressive browsing support, not final render quality.",
    }


def generate_proxy_segment(
    source: Path,
    output: Path,
    start_ns: int,
    end_ns: int,
    *,
    height: int = 360,
    crf: int = 28,
) -> dict[str, Any]:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    command = build_proxy_command(source, output, start_ns, end_ns, height=height, crf=crf)
    subprocess.run(command, check=True)
    if not output.is_file() or output.stat().st_size <= 0:
        raise RuntimeError(f"proxy was not written: {output}")
    actual_ns = probe_duration_ns(output)
    expected_ns = end_ns - start_ns
    tolerance_ns = max(100_000_000, int(expected_ns * 0.05))
    return {
        "schema": "org.ovolab.vidovo.proxy-receipt/1",
        "source": str(source),
        "output": str(output),
        "source_start_ns": start_ns,
        "source_end_ns": end_ns,
        "expected_duration_ns": expected_ns,
        "actual_duration_ns": actual_ns,
        "duration_delta_ns": actual_ns - expected_ns,
        "duration_within_tolerance": abs(actual_ns - expected_ns) <= tolerance_ns,
        "height": height,
        "note": "Proxy maps to the source segment; final render quality is separate.",
    }
