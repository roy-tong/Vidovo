from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Optional

import av
import imageio_ffmpeg
import numpy as np

from uep.encoding import ffmpeg_identity, video_encoder_arguments
from uep.media import SphericalStream
from uep.project import RenderRecipe, model_sha256, sha256_file
from uep.render import RenderResult, _ffmpeg_version
from uep.reproject import estimate_effective_horizontal_samples, render_perspective
from uep.spatial import VirtualCamera
from uep.temporal import TimeBase


VISUAL_MAE_THRESHOLD = 20.0


def _cached_result(
    output_path: Path,
    recipe: RenderRecipe,
    stream: SphericalStream,
    camera: VirtualCamera,
    frame_count: int,
) -> Optional[RenderResult]:
    sidecar_path = output_path.with_suffix(output_path.suffix + ".json")
    if not output_path.exists() or not sidecar_path.exists():
        return None
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    if (
        sidecar.get("render_recipe_sha256") != recipe.content_sha256()
        or sidecar.get("output_sha256") != sha256_file(output_path)
        or any(sidecar.get(key) != value for key, value in ffmpeg_identity().items())
    ):
        return None
    return RenderResult(
        output_path=output_path,
        sha256=sidecar["output_sha256"],
        frame_count=frame_count,
        cached=True,
        backend=recipe.backend,
        effective_horizontal_samples=estimate_effective_horizontal_samples(
            stream.width, camera.at(recipe.rendered_range_ns[0]).hfov_rad
        ),
    )


def render_stream_shot(
    stream: SphericalStream,
    camera: VirtualCamera,
    recipe: RenderRecipe,
    output_path: Path,
) -> RenderResult:
    output_path = output_path.resolve()
    if stream.source_path == output_path:
        raise ValueError("render output cannot overwrite its source")
    if sha256_file(stream.source_path) != recipe.asset_sha256:
        raise ValueError("render recipe source hash does not match the input stream")
    if model_sha256(camera) != recipe.virtual_camera_sha256:
        raise ValueError("render recipe camera hash does not match the virtual camera")
    if recipe.output_width % 2 or recipe.output_height % 2:
        raise ValueError("yuv420p output requires even width and height")
    time_base = TimeBase(num=recipe.frame_rate_den, den=recipe.frame_rate_num)
    frame_count = time_base.ns_to_frame_rounded(recipe.rendered_duration_ns)
    cached = _cached_result(output_path, recipe, stream, camera, frame_count)
    if cached is not None:
        return cached

    output_path.parent.mkdir(parents=True, exist_ok=True)
    start_ns, end_ns = recipe.rendered_range_ns
    if end_ns > stream.duration_ns:
        raise ValueError(
            f"render range ends at {end_ns} ns, beyond source duration {stream.duration_ns} ns"
        )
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
        "-ss",
        f"{start_ns / 1_000_000_000:.9f}",
        "-i",
        str(stream.source_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0?",
        "-frames:v",
        str(frame_count),
        "-t",
        f"{(end_ns - start_ns) / 1_000_000_000:.9f}",
        *video_encoder_arguments(recipe.codec),
        "-pix_fmt",
        recipe.pixel_format,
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
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    source_frames = stream.iter_frames(start_ns=start_ns, end_ns=end_ns)
    current = stream.read_frame(start_ns)
    following = next(source_frames, None)
    while following is not None and following.media_time_ns <= start_ns:
        current = following
        following = next(source_frames, None)
    try:
        for frame_index in range(frame_count):
            media_time_ns = start_ns + time_base.frame_to_ns(frame_index)
            while following is not None and following.media_time_ns <= media_time_ns:
                current = following
                following = next(source_frames, None)
            pose = camera.at(media_time_ns)
            frame = render_perspective(
                current.rgb,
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
    finally:
        source_frames.close()
    stderr = process.stderr.read().decode("utf-8", errors="replace")
    if process.wait():
        output_path.unlink(missing_ok=True)
        raise RuntimeError(f"stream rendering failed: {stderr.strip()}")

    output_hash = sha256_file(output_path)
    sidecar = {
        "schema": "uep.render-result/1",
        "render_recipe_sha256": recipe.content_sha256(),
        "output_sha256": output_hash,
        "frame_count": frame_count,
        "backend": recipe.backend,
        "backend_version": recipe.backend_version,
        **ffmpeg_identity(),
        "source": "continuous_spherical_video",
        "audio": "PRESERVED_AAC" if stream.has_audio else "NOT_PRESENT",
        "effective_horizontal_samples": estimate_effective_horizontal_samples(
            stream.width, camera.at(start_ns).hfov_rad
        ),
    }
    output_path.with_suffix(output_path.suffix + ".json").write_text(
        json.dumps(sidecar, indent=2) + "\n", encoding="utf-8"
    )
    return RenderResult(
        output_path=output_path,
        sha256=output_hash,
        frame_count=frame_count,
        cached=False,
        backend=recipe.backend,
        effective_horizontal_samples=sidecar["effective_horizontal_samples"],
    )


def validate_stream_render(
    stream: SphericalStream,
    camera: VirtualCamera,
    recipe: RenderRecipe,
    output_path: Path,
) -> dict:
    time_base = TimeBase(num=recipe.frame_rate_den, den=recipe.frame_rate_num)
    expected_count = time_base.ns_to_frame_exact(recipe.rendered_duration_ns)
    if expected_count <= 0:
        raise ValueError("visual parity requires at least one output frame")
    indices = sorted(set((0, expected_count // 2, expected_count - 1)))
    sampled_frames = {}
    decoded_count = 0
    with av.open(str(output_path)) as container:
        video = container.streams.video[0]
        audio_present = bool(container.streams.audio)
        for index, decoded in enumerate(container.decode(video=0)):
            if index in indices:
                sampled_frames[index] = decoded.to_ndarray(format="rgb24")
            decoded_count += 1
        video_duration_ns = (
            round(Fraction(video.duration) * Fraction(video.time_base) * 1_000_000_000)
            if video.duration is not None
            else None
        )
        audio_duration_ns = None
        if audio_present:
            audio = container.streams.audio[0]
            if audio.duration is not None:
                audio_duration_ns = round(
                    Fraction(audio.duration) * Fraction(audio.time_base) * 1_000_000_000
                )
    if decoded_count != expected_count:
        raise ValueError(f"expected {expected_count} output frames, got {decoded_count}")
    start_ns, _ = recipe.rendered_range_ns
    errors = []
    for index in indices:
        media_time_ns = start_ns + time_base.frame_to_ns(index)
        source_frame = stream.read_frame(media_time_ns)
        pose = camera.at(media_time_ns)
        expected = render_perspective(
            source_frame.rgb,
            recipe.output_width,
            recipe.output_height,
            pose.hfov_rad,
            pose.quaternion_wxyz,
        ).astype(np.float64)
        actual = sampled_frames[index].astype(np.float64)
        errors.append(float(np.mean(np.abs(expected - actual))))
    mean_absolute_error = float(np.mean(errors))
    av_duration_delta_ns = (
        abs(video_duration_ns - audio_duration_ns)
        if video_duration_ns is not None and audio_duration_ns is not None
        else None
    )
    av_sync_tolerance_ns = round(1_000_000_000 * recipe.frame_rate_den / recipe.frame_rate_num)
    av_delta_is_acceptable = av_duration_delta_ns is None or av_duration_delta_ns <= av_sync_tolerance_ns
    status = (
        "PASS"
        if mean_absolute_error <= VISUAL_MAE_THRESHOLD and av_delta_is_acceptable
        else "FAIL"
    )
    return {
        "gate": "visual_parity",
        "status": status,
        "sampled_frame_indices": indices,
        "mean_absolute_error_per_frame": errors,
        "mean_absolute_error": mean_absolute_error,
        "threshold": VISUAL_MAE_THRESHOLD,
        "frame_count": decoded_count,
        "audio_present": audio_present,
        "video_duration_ns": video_duration_ns,
        "audio_duration_ns": audio_duration_ns,
        "av_duration_delta_ns": av_duration_delta_ns,
        "av_sync_tolerance_ns": av_sync_tolerance_ns,
    }
