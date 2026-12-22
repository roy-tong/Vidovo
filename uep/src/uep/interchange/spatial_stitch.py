"""Local raw spherical (`.insv` / `.osv`) stitching bridge for E1 planar baking.

Delegates to UEP's already-integrated local backends (`insv-studio` CLI and
`OpenOSV` `osvtool`) when installed. Never fabricates stitched media when the
backend executable is absent; raises ``BackendUnavailable`` so the caller keeps
the E1 bake request ``UNCHECKED``.
"""

from __future__ import annotations

import concurrent.futures
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Tuple

import imageio_ffmpeg

from uep.backends import (
    BackendUnavailable,
    insv_studio_executable,
    osvtool_executable,
    render_insv_sphere_frame,
    render_openosv_sphere,
    render_openosv_sphere_frames,
)
from uep.encoding import default_video_codec, video_encoder_arguments

RAW_SPHERICAL_SUFFIXES = {".insv", ".osv"}


def render_raw_sphere_window(
    source_path: Path,
    output_path: Path,
    *,
    start_ns: int,
    end_ns: int,
    frame_rate,
    sphere_width: int = 5760,
    work_dir: Path | None = None,
    source_frame_count: int | None = None,
) -> tuple[Path, int]:
    """Render a high-resolution equirectangular window from an `.insv`/`.osv` source.

    Returns ``(rendered_mp4_path, window_start_ns)``. The MP4 begins at
    ``window_start_ns`` so a caller can render absolute camera times by seeking
    at ``media_time_ns - window_start_ns``.
    """
    import math

    source_path = Path(source_path).resolve()
    output_path = Path(output_path).resolve()
    if end_ns <= start_ns:
        raise ValueError("sphere render window must be positive")
    fps = max(1e-9, float(frame_rate.numerator) / float(frame_rate.denominator))
    if sphere_width < 2 or sphere_width % 2:
        raise ValueError("sphere width must be a positive even number")
    sphere_height = sphere_width // 2
    suffix = source_path.suffix.lower()

    if suffix == ".osv":
        osvtool_executable()
        start_frame = max(0, math.floor(start_ns * fps / 1_000_000_000))
        end_frame = max(start_frame, math.ceil(end_ns * fps / 1_000_000_000) - 1)
        if source_frame_count is not None:
            if source_frame_count <= 0:
                raise ValueError("source frame count must be positive")
            end_frame = min(end_frame, source_frame_count - 1)
        render_openosv_sphere(
            source_path,
            output_path,
            f"{sphere_width}x{sphere_height}",
            f"{start_frame}-{end_frame}",
            "auto",
        )
        return output_path, round(start_frame / fps * 1_000_000_000)

    if suffix == ".insv":
        insv_studio_executable()
        work_dir = Path(work_dir or output_path.parent)
        stitched, _backend, window_start_ns = stitch_raw_spherical_to_equirect(
            source_path,
            start_ns=start_ns,
            end_ns=end_ns,
            handle_before_ns=0,
            handle_after_ns=0,
            fps_num=frame_rate.numerator,
            fps_den=frame_rate.denominator,
            work_dir=work_dir,
            index=0,
            sphere_width=sphere_width,
        )
        if stitched.resolve() != output_path:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(stitched), str(output_path))
        return output_path, window_start_ns

    raise BackendUnavailable(f"unsupported raw spherical suffix: {suffix}")


def stitch_raw_spherical_to_equirect(
    source_path: Path,
    *,
    start_ns: int,
    end_ns: int,
    handle_before_ns: int,
    handle_after_ns: int,
    fps_num: int,
    fps_den: int,
    work_dir: Path,
    index: int,
    sphere_width: int = 1440,
) -> Tuple[Path, str, int]:
    """Stitch the requested time window of an `.insv`/`.osv` clip to an equirectangular MP4.

    Returns ``(stitched_mp4_path, backend_label, window_start_ns)``.
    The returned MP4 begins at ``window_start_ns`` (0 for `.osv` which renders from t=0).
    """

    suffix = source_path.suffix.lower()
    fps = max(1.0, float(fps_num) / max(1, float(fps_den)))
    fps_str = f"{fps:.6f}".rstrip("0").rstrip(".")
    window_start_ns = max(0, start_ns - handle_before_ns)
    window_end_ns = max(window_start_ns + 1_000_000_000, end_ns + handle_after_ns)
    work_dir.mkdir(parents=True, exist_ok=True)
    stitched_mp4 = work_dir / f"stitched_sphere_{index:04d}.mp4"

    if suffix == ".insv":
        insv_studio_executable()  # raises BackendUnavailable if missing
        duration_s = max(1.0 / fps, (window_end_ns - window_start_ns) / 1e9)
        frame_count = max(1, int(round(duration_s * fps)))
        start_s = window_start_ns / 1e9
        frames_dir = Path(tempfile.mkdtemp(prefix=f"e1_insv_{index:04d}_", dir=work_dir))
        try:
            def _render_one(i: int) -> None:
                render_insv_sphere_frame(
                    source_path,
                    frames_dir / f"{i:04d}.jpg",
                    start_s + (i / fps),
                    sphere_width,
                )

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(_render_one, range(frame_count)))
            _encode_frames_to_mp4(
                frames_dir / "%04d.jpg",
                source_path,
                stitched_mp4,
                fps_str=fps_str,
                frame_count=frame_count,
                start_s=start_s,
                duration_s=frame_count / fps,
            )
        finally:
            shutil.rmtree(frames_dir, ignore_errors=True)
        return stitched_mp4, "uep.backends.insv_studio", window_start_ns

    if suffix == ".osv":
        osvtool_executable()  # raises BackendUnavailable if missing
        # OpenOSV renders sequentially from t=0; render enough frames to cover window_end_ns.
        total_s = max(1.0 / fps, window_end_ns / 1e9)
        frame_count = max(1, int(round(total_s * fps)))
        frames_dir = Path(tempfile.mkdtemp(prefix=f"e1_osv_{index:04d}_", dir=work_dir))
        try:
            sphere_height = max(2, (sphere_width // 2) // 2 * 2)
            report = render_openosv_sphere_frames(
                source_path,
                frames_dir,
                f"{sphere_width}x{sphere_height}",
                frame_count,
                "auto",
            )
            actual_frames = sorted(
                list(frames_dir.glob("*.jpg")) + list(frames_dir.glob("*.png"))
            )
            if not actual_frames:
                raise RuntimeError(f"OpenOSV produced no stitched frames: {report}")
            pattern = _normalize_frame_sequence(actual_frames, frames_dir)
            _encode_frames_to_mp4(
                pattern,
                source_path,
                stitched_mp4,
                fps_str=fps_str,
                frame_count=len(actual_frames),
                start_s=0.0,
                duration_s=len(actual_frames) / fps,
            )
        finally:
            shutil.rmtree(frames_dir, ignore_errors=True)
        return stitched_mp4, "uep.backends.openosv", 0

    raise BackendUnavailable(f"unsupported raw spherical suffix: {suffix}")


def _normalize_frame_sequence(frames: list[Path], frames_dir: Path) -> Path:
    ext = frames[0].suffix.lower()
    seq_dir = frames_dir / "_seq"
    seq_dir.mkdir(exist_ok=True)
    for idx, src in enumerate(frames):
        dst = seq_dir / f"{idx:06d}{ext}"
        shutil.copy2(src, dst)
    return seq_dir / f"%06d{ext}"


def _encode_frames_to_mp4(
    frame_pattern: Path,
    audio_source: Path,
    output_mp4: Path,
    *,
    fps_str: str,
    frame_count: int,
    start_s: float,
    duration_s: float,
) -> None:
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-framerate",
        fps_str,
        "-i",
        str(frame_pattern),
    ]
    if start_s > 0:
        cmd.extend(["-ss", f"{start_s:.6f}"])
    cmd.extend(
        [
            "-i",
            str(audio_source),
            "-frames:v",
            str(frame_count),
            "-t",
            f"{duration_s:.9f}",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0?",
            *video_encoder_arguments(default_video_codec()),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
    )
    subprocess.run(cmd, check=True)
