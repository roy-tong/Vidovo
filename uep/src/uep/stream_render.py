from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

import av
import imageio_ffmpeg
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from uep.color import ColorDeliveryConfig, build_color_ffmpeg_args
from uep.encoding import ffmpeg_identity, video_encoder_arguments
from uep.media import SphericalStream
from uep.project import RenderRecipe, model_sha256, sha256_file
from uep.render import RenderResult, _ffmpeg_version
from uep.reproject import estimate_effective_horizontal_samples, render_perspective, render_projection
from uep.spatial import VirtualCamera
from uep.temporal import TimeBase


VISUAL_MAE_THRESHOLD = 20.0


class SpeedRampPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_offset_ns: int = Field(ge=0)
    speed: float = Field(gt=0.05, le=16.0)


class SpeedCurve(BaseModel):
    """Piecewise-linear speed ramp / native slow-motion curve over a rendered shot."""

    model_config = ConfigDict(extra="forbid")

    points: List[SpeedRampPoint] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_points(self) -> "SpeedCurve":
        offsets = [p.source_offset_ns for p in self.points]
        if offsets != sorted(offsets) or len(offsets) != len(set(offsets)):
            raise ValueError("speed curve points must have strictly increasing source_offset_ns")
        return self

    @classmethod
    def constant(cls, speed: float) -> "SpeedCurve":
        return cls(points=[SpeedRampPoint(source_offset_ns=0, speed=speed)])

    @property
    def min_speed(self) -> float:
        return min(p.speed for p in self.points)

    def speed_at_source_offset(self, source_offset_ns: int) -> float:
        if source_offset_ns <= self.points[0].source_offset_ns:
            return self.points[0].speed
        if source_offset_ns >= self.points[-1].source_offset_ns:
            return self.points[-1].speed
        for a, b in zip(self.points, self.points[1:]):
            if a.source_offset_ns <= source_offset_ns <= b.source_offset_ns:
                frac = (source_offset_ns - a.source_offset_ns) / max(1, b.source_offset_ns - a.source_offset_ns)
                return a.speed + frac * (b.speed - a.speed)
        return self.points[-1].speed

    def sample_output_to_source_offsets(
        self,
        source_duration_ns: int,
        frame_duration_ns: int,
    ) -> List[int]:
        """Integrate speed curve to produce source offset (ns) per output frame."""
        if source_duration_ns <= 0 or frame_duration_ns <= 0:
            raise ValueError("source_duration_ns and frame_duration_ns must be positive")
        offsets: List[int] = []
        src_cursor = 0.0
        max_frames = max(1, int(source_duration_ns / max(1, frame_duration_ns) * 20) + 10)
        while src_cursor < source_duration_ns - 1e-3 and len(offsets) < max_frames:
            offsets.append(min(source_duration_ns - 1, int(round(src_cursor))))
            v = self.speed_at_source_offset(int(round(src_cursor)))
            # Midpoint RK2 step for smooth ramp accuracy
            mid_pos = min(float(source_duration_ns), src_cursor + 0.5 * v * frame_duration_ns)
            v_mid = self.speed_at_source_offset(int(round(mid_pos)))
            src_cursor += v_mid * frame_duration_ns
        return offsets or [0]


def check_native_slowmo_support(
    source_fps: float,
    output_fps: float,
    target_speed: float,
) -> dict[str, Any]:
    """Check whether target slow-motion speed is natively supported by high-FPS source (e.g. 120fps -> 30fps @ 0.25x)."""
    if source_fps <= 0 or output_fps <= 0 or target_speed <= 0:
        raise ValueError("fps and target_speed must be positive")
    min_native_speed = round(output_fps / source_fps, 4)
    effective_source_fps = source_fps * target_speed
    native_supported = target_speed >= min_native_speed - 1e-4
    return {
        "source_fps": round(source_fps, 3),
        "output_fps": round(output_fps, 3),
        "target_speed": round(target_speed, 4),
        "min_native_speed": min_native_speed,
        "effective_frame_rate": round(effective_source_fps, 3),
        "native_supported": native_supported,
        "needs_optical_flow": not native_supported,
        "recommendation": (
            f"Native {target_speed}x slow-mo supported cleanly ({source_fps:.0f}fps -> {output_fps:.0f}fps)."
            if native_supported
            else f"Source {source_fps:.0f}fps is below required {output_fps / target_speed:.0f}fps; "
            f"clamp speed to >= {min_native_speed}x or enable optical-flow frame interpolation."
        ),
    }


def build_atempo_filter_chain(effective_speed: float) -> str:
    """Build chained FFmpeg ``atempo`` stages (each within [0.5, 2.0]) to preserve retimed audio."""
    spd = min(16.0, max(0.0625, float(effective_speed)))
    stages: List[str] = []
    while spd < 0.5 - 1e-6:
        stages.append("atempo=0.5000")
        spd /= 0.5
    while spd > 2.0 + 1e-6:
        stages.append("atempo=2.0000")
        spd /= 2.0
    stages.append(f"atempo={spd:.4f}")
    return ",".join(stages)


def _render_frame_with_motion_blur(
    source_rgb: np.ndarray,
    camera: VirtualCamera,
    media_time_ns: int,
    output_width: int,
    output_height: int,
    *,
    frame_duration_ns: int,
    motion_blur_samples: int = 1,
    shutter_angle_deg: float = 180.0,
) -> np.ndarray:
    samples = max(1, int(motion_blur_samples))
    if samples == 1:
        pose = camera.at(media_time_ns)
        return render_projection(
            source_rgb,
            output_width,
            output_height,
            pose.hfov_rad,
            pose.quaternion_wxyz,
            projection=camera.projection,
            distortion=camera.distortion,
        )
    shutter_span_ns = int(round(frame_duration_ns * (min(360.0, max(10.0, shutter_angle_deg)) / 360.0)))
    half_span = shutter_span_ns // 2
    accum = np.zeros((output_height, output_width, 3), dtype=np.float64)
    for i in range(samples):
        frac = i / max(1, samples - 1) - 0.5
        t_sample = max(0, media_time_ns + int(round(frac * 2.0 * half_span)))
        pose = camera.at(t_sample)
        sub = render_projection(
            source_rgb,
            output_width,
            output_height,
            pose.hfov_rad,
            pose.quaternion_wxyz,
            projection=camera.projection,
            distortion=camera.distortion,
        )
        accum += sub.astype(np.float64)
    return np.clip(np.rint(accum / samples), 0, 255).astype(np.uint8)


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
    *,
    speed_curve: Optional[SpeedCurve] = None,
    motion_blur_samples: int = 1,
    shutter_angle_deg: float = 180.0,
    color_config: Optional[ColorDeliveryConfig] = None,
    source_time_offset_ns: int = 0,
    source_sha256: Optional[str] = None,
) -> RenderResult:
    output_path = output_path.resolve()
    if stream.source_path == output_path:
        raise ValueError("render output cannot overwrite its source")
    expected_source_sha256 = source_sha256 or recipe.asset_sha256
    if sha256_file(stream.source_path) != expected_source_sha256:
        raise ValueError("render recipe source hash does not match the input stream")
    if model_sha256(camera) != recipe.virtual_camera_sha256:
        raise ValueError("render recipe camera hash does not match the virtual camera")
    if recipe.output_width % 2 or recipe.output_height % 2:
        raise ValueError("yuv420p output requires even width and height")
    time_base = TimeBase(num=recipe.frame_rate_den, den=recipe.frame_rate_num)
    frame_duration_ns = int(round(float(time_base.frame_duration_ns)))
    if speed_curve is not None:
        source_offsets_ns = speed_curve.sample_output_to_source_offsets(
            recipe.rendered_duration_ns, frame_duration_ns
        )
        frame_count = len(source_offsets_ns)
    else:
        frame_count = time_base.ns_to_frame_rounded(recipe.rendered_duration_ns)
        source_offsets_ns = [time_base.frame_to_ns(i) for i in range(frame_count)]
    use_default_pipeline = (
        speed_curve is None and motion_blur_samples <= 1 and color_config is None
    )
    cached = _cached_result(output_path, recipe, stream, camera, frame_count) if use_default_pipeline else None
    if cached is not None:
        return cached

    output_path.parent.mkdir(parents=True, exist_ok=True)
    start_ns, end_ns = recipe.rendered_range_ns
    if source_time_offset_ns < 0:
        raise ValueError("source time offset cannot be negative")
    if start_ns < source_time_offset_ns:
        raise ValueError("render range starts before the shifted source")
    duration_tolerance_ns = frame_duration_ns // 2
    if end_ns - source_time_offset_ns > stream.duration_ns + duration_tolerance_ns:
        raise ValueError(
            f"render range ends at {end_ns} ns, beyond shifted source duration "
            f"{stream.duration_ns + source_time_offset_ns} ns"
        )
    seek_ns = start_ns - source_time_offset_ns
    rate = f"{recipe.frame_rate_num}/{recipe.frame_rate_den}"
    color_args = build_color_ffmpeg_args(color_config) if color_config is not None else None
    pixel_fmt = color_args["pixel_format"] if color_args is not None else recipe.pixel_format
    output_duration_s = frame_count * recipe.frame_rate_den / recipe.frame_rate_num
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
    ]
    src_duration_s = max(1e-3, (end_ns - start_ns) / 1_000_000_000.0)
    preserve_speed_audio = speed_curve is not None and stream.has_audio
    if speed_curve is None:
        command.extend(
            [
                "-ss",
                f"{seek_ns / 1_000_000_000:.9f}",
                "-i",
                str(stream.source_path),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0?",
                "-frames:v",
                str(frame_count),
                "-t",
                f"{src_duration_s:.9f}",
            ]
        )
    elif preserve_speed_audio:
        command.extend(
            [
                "-ss",
                f"{seek_ns / 1_000_000_000:.9f}",
                "-t",
                f"{src_duration_s:.9f}",
                "-i",
                str(stream.source_path),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0?",
                "-frames:v",
                str(frame_count),
                "-t",
                f"{output_duration_s:.9f}",
            ]
        )
    else:
        command.extend(
            [
                "-map",
                "0:v:0",
                "-frames:v",
                str(frame_count),
                "-t",
                f"{output_duration_s:.9f}",
            ]
        )
    if color_args and color_args["vf_filters"]:
        command.extend(["-vf", ",".join(color_args["vf_filters"])])
    command.extend(
        [
            *video_encoder_arguments(recipe.codec),
            "-pix_fmt",
            pixel_fmt,
        ]
    )
    if color_args and color_args["color_tags"]:
        command.extend(color_args["color_tags"])
    if speed_curve is None:
        command.extend(
            [
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-af",
                "aresample=async=1:first_pts=0",
            ]
        )
    elif preserve_speed_audio:
        eff_speed = src_duration_s / max(1e-3, output_duration_s)
        atempo_chain = build_atempo_filter_chain(eff_speed)
        command.extend(
            [
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-af",
                f"{atempo_chain},afade=t=in:st=0:d=0.03,aresample=async=1:first_pts=0",
            ]
        )
    command.extend(["-movflags", "+faststart", str(output_path)])

    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    iteration_start_ns = seek_ns
    iteration_end_ns = end_ns - source_time_offset_ns
    source_frames = stream.iter_frames(start_ns=iteration_start_ns, end_ns=iteration_end_ns)
    current = stream.read_frame(iteration_start_ns)
    following = next(source_frames, None)
    while following is not None and following.media_time_ns <= iteration_start_ns:
        current = following
        following = next(source_frames, None)
    try:
        for offset_ns in source_offsets_ns:
            media_time_ns = start_ns + offset_ns
            while (
                following is not None
                and following.media_time_ns <= media_time_ns - source_time_offset_ns
            ):
                current = following
                following = next(source_frames, None)
            frame = _render_frame_with_motion_blur(
                current.rgb,
                camera,
                media_time_ns,
                recipe.output_width,
                recipe.output_height,
                frame_duration_ns=frame_duration_ns,
                motion_blur_samples=motion_blur_samples,
                shutter_angle_deg=shutter_angle_deg,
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
        "projection": camera.projection,
        "motion_blur_samples": max(1, int(motion_blur_samples)),
        "speed_retimed": speed_curve is not None,
        "audio": (
            ("RETIMED_ATEMPO_AAC" if preserve_speed_audio else "NOT_PRESENT")
            if speed_curve is not None
            else ("PRESERVED_AAC" if stream.has_audio else "NOT_PRESENT")
        ),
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
    *,
    source_time_offset_ns: int = 0,
) -> dict:
    time_base = TimeBase(num=recipe.frame_rate_den, den=recipe.frame_rate_num)
    expected_count = time_base.ns_to_frame_rounded(recipe.rendered_duration_ns)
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
        source_frame = stream.read_frame(media_time_ns - source_time_offset_ns)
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
