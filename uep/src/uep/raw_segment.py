"""Targeted Stage-2 high-resolution 360° segment stitcher."""
from __future__ import annotations

import concurrent.futures
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Callable, Optional

import imageio_ffmpeg

from uep.backends import ProcessCancelledError, render_insv_sphere_frame, run_cancellable
from uep.encoding import default_video_codec, video_encoder_arguments
from uep.ingest import SourceAsset
from uep.project import sha256_file
from uep.validation import _path_from_uri


def _delegate_gopro_sphere(*args, **kwargs):
    from uep.raw_workflow import _render_gopro_sphere
    return _render_gopro_sphere(*args, **kwargs)


def render_highres_sphere_segment(
    asset: SourceAsset,
    output_directory: Path,
    *,
    start_ns: int,
    end_ns: int,
    width: int = 3840,
    frame_rate: float = 25.0,
    codec: str | None = None,
    cancelled: Optional[Callable[[], bool]] = None,
) -> dict:
    """Stage-2 targeted high-res stitching: stitch ONLY the selected shot range at 4K+ ERP."""
    if start_ns < 0 or end_ns <= start_ns:
        raise ValueError("high-res segment range must be non-empty")
    if width <= 0 or width % 4 != 0:
        raise ValueError("width must be a positive multiple of 4")
    if cancelled is not None and cancelled():
        raise ProcessCancelledError("high-res segment stitch cancelled")
    source = _path_from_uri(asset.source_uris[0])
    source_sha256 = sha256_file(source)
    output_directory.mkdir(parents=True, exist_ok=True)
    seg_path = output_directory / f"highres_{start_ns}_{end_ns}_{width}x{width // 2}.mp4"
    start_s = start_ns / 1_000_000_000
    duration_s = (end_ns - start_ns) / 1_000_000_000
    frame_count = max(1, int(round(duration_s * frame_rate)))
    started = time.perf_counter_ns()

    if asset.brand == "insta360":
        frames_dir = Path(tempfile.mkdtemp(prefix="highres_insv_", dir=output_directory))
        cancel_event = threading.Event()

        def is_cancelled() -> bool:
            if cancel_event.is_set():
                return True
            if cancelled is not None and cancelled():
                cancel_event.set()
                return True
            return False

        try:
            def _stitch(idx: int) -> int:
                if is_cancelled():
                    raise ProcessCancelledError("high-res stitch cancelled")
                render_insv_sphere_frame(
                    source, frames_dir / f"{idx:04d}.jpg", start_s + idx / frame_rate, width, cancelled=is_cancelled
                )
                return idx

            pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
            futures = []
            try:
                for idx in range(frame_count):
                    if is_cancelled():
                        raise ProcessCancelledError("high-res stitch cancelled")
                    futures.append(pool.submit(_stitch, idx))
                for future in concurrent.futures.as_completed(futures):
                    if is_cancelled():
                        for pending in futures:
                            pending.cancel()
                        raise ProcessCancelledError("high-res stitch cancelled")
                    future.result()
            except Exception:
                cancel_event.set()
                for pending in futures:
                    pending.cancel()
                raise
            finally:
                pool.shutdown(wait=True, cancel_futures=True)

            run_cancellable(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-framerate", f"{frame_rate:.6f}".rstrip("0").rstrip("."),
                    "-i", str(frames_dir / "%04d.jpg"),
                    "-ss", f"{start_s:.6f}", "-t", f"{duration_s:.6f}",
                    "-i", str(source),
                    "-frames:v", str(frame_count),
                    "-map", "0:v:0", "-map", "1:a:0?",
                    *video_encoder_arguments(codec or default_video_codec()),
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", str(seg_path),
                ],
                timeout=1800,
                cancelled=is_cancelled,
            )
        finally:
            shutil.rmtree(frames_dir, ignore_errors=True)
        backend = "insv-studio-targeted-highres"
    elif asset.brand == "gopro":
        _delegate_gopro_sphere(
            source,
            seg_path,
            width=width,
            start_seconds=start_s,
            duration_seconds=duration_s,
            codec=codec,
            cancelled=cancelled,
        )
        backend = "ffmpeg-v360-targeted-highres"
    else:
        run_cancellable(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{start_s:.6f}", "-t", f"{duration_s:.6f}",
                "-i", str(source),
                "-vf", f"scale={width}:{width // 2}",
                "-map", "0:v:0", "-map", "0:a:0?",
                *video_encoder_arguments(codec or default_video_codec()),
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", str(seg_path),
            ],
            timeout=1800,
            cancelled=cancelled,
        )
        backend = "ffmpeg-targeted-highres"

    return {
        "schema": "uep.highres-segment-receipt/1",
        "brand": asset.brand,
        "backend": backend,
        "source": str(source),
        "source_sha256": source_sha256,
        "segment_sphere": str(seg_path),
        "segment_sha256": sha256_file(seg_path),
        "source_range_ns": [start_ns, end_ns],
        "dimensions": [width, width // 2],
        "frame_count": frame_count,
        "wall_time_ns": time.perf_counter_ns() - started,
        "status": "PASS",
    }
