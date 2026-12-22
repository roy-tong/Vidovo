from __future__ import annotations

import json
import math
import platform
import time
from fractions import Fraction
from pathlib import Path

import av
from PIL import Image

from uep.encoding import default_video_codec
from uep.media import EquirectangularSphericalStream
from uep.project import RenderRecipe, model_sha256, sha256_file
from uep.projection import detect_projection
from uep.reproject import render_perspective
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler
from uep.stream_render import render_stream_shot, validate_stream_render


def _camera(
    start_ns: int,
    end_ns: int,
    start_yaw_rad: float = 0,
    end_yaw_rad: float = math.pi / 2,
) -> VirtualCamera:
    return VirtualCamera(
        camera_id="vcam_diagnostic_001",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=start_ns,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=start_yaw_rad).tolist(),
                hfov_rad=math.radians(90),
            ),
            VirtualCameraKeyframe(
                media_time_ns=end_ns,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=end_yaw_rad).tolist(),
                hfov_rad=math.radians(80),
            ),
        ],
    )


def _recipe(source: Path, camera: VirtualCamera, start_ns: int, end_ns: int, width: int, height: int, frame_rate) -> RenderRecipe:
    rate = Fraction(str(frame_rate)).limit_denominator(1001)
    return RenderRecipe(
        recipe_id="recipe_diagnostic_001",
        asset_id="asset_diagnostic_001",
        asset_sha256=sha256_file(source),
        camera_id=camera.camera_id,
        virtual_camera_sha256=model_sha256(camera),
        source_range_ns=(start_ns, end_ns),
        output_width=width,
        output_height=height,
        frame_rate_num=rate.numerator,
        frame_rate_den=rate.denominator,
        codec=default_video_codec(),
        backend="cpu-stream-reference",
        backend_version="0.1.0",
    )


def probe_media(source_path: Path) -> dict:
    source_path = source_path.resolve()
    with av.open(str(source_path)) as container:
        if not container.streams.video:
            raise ValueError(f"no video stream: {source_path}")
        video = container.streams.video[0]
        width = video.codec_context.width
        height = video.codec_context.height
        if width != height * 2:
            is_still = (
                video.codec_context.name == "mjpeg"
                and video.frames == 0
                and container.duration is None
            )
            duration_ns = (
                round(Fraction(video.duration) * Fraction(video.time_base) * 1_000_000_000)
                if video.duration is not None and video.time_base is not None
                else (container.duration * 1000 if container.duration is not None else 0)
            )
            audio_stream = container.streams.audio[0] if container.streams.audio else None
            return {
                "schema": "uep.media-probe/1",
                "status": "STILL_IMAGE" if is_still else "PLANAR",
                "source": str(source_path),
                "sha256": sha256_file(source_path),
                "projection": "rectilinear",
                "reference_frame": "delivery",
                "sensor_status": "NOT_APPLICABLE",
                "video": {
                    "codec": video.codec_context.name,
                    "pixel_format": video.codec_context.pix_fmt,
                    "width": width,
                    "height": height,
                    "frame_rate": str(Fraction(video.average_rate)) if video.average_rate else "0",
                    "frame_count": video.frames,
                    "duration_ns": duration_ns,
                    "first_pts_ticks": video.start_time,
                    "time_base": str(video.time_base),
                    "color_space": str(video.codec_context.colorspace),
                    "color_range": str(video.codec_context.color_range),
                    "color_primaries": str(video.codec_context.color_primaries),
                    "color_transfer": str(video.codec_context.color_trc),
                },
                "audio": {
                    "present": audio_stream is not None,
                    "sample_rate": audio_stream.sample_rate if audio_stream else None,
                    "channels": audio_stream.channels if audio_stream else None,
                },
                "note": "non-2:1 input is reported as planar/still, not as an equirectangular sphere",
            }
    with EquirectangularSphericalStream(source_path) as stream:
        with av.open(str(source_path)) as container:
            video = container.streams.video[0]
            codec = video.codec_context.name
            pixel_format = video.codec_context.pix_fmt
            color_space = str(video.codec_context.colorspace)
            color_range = str(video.codec_context.color_range)
            color_primaries = str(video.codec_context.color_primaries)
            color_transfer = str(video.codec_context.color_trc)
            frame_count = video.frames
        return {
            "schema": "uep.media-probe/1",
            "source": str(source_path),
            "sha256": sha256_file(source_path),
            "projection": stream.projection,
            "reference_frame": stream.reference_frame,
            "sensor_status": stream.sensor_stream.status,
            "video": {
                "codec": codec,
                "pixel_format": pixel_format,
                "width": stream.width,
                "height": stream.height,
                "frame_rate": str(stream.frame_rate),
                "frame_count": frame_count,
                "duration_ns": stream.duration_ns,
                "first_pts_ticks": stream.first_pts,
                "time_base": str(stream.time_base),
                "color_space": color_space,
                "color_range": color_range,
                "color_primaries": color_primaries,
                "color_transfer": color_transfer,
            },
            "audio": {
                "present": stream.has_audio,
                "sample_rate": stream.audio_sample_rate,
                "channels": stream.audio_channels,
            },
        }


def probe_delivery_media(source_path: Path) -> dict:
    source_path = source_path.resolve()
    with av.open(str(source_path)) as container:
        if not container.streams.video:
            raise ValueError("delivery contains no video stream")
        video = container.streams.video[0]
        duration_ns = (
            round(Fraction(video.duration) * Fraction(video.time_base) * 1_000_000_000)
            if video.duration is not None
            else (container.duration * 1000 if container.duration is not None else 0)
        )
        audio_stream = container.streams.audio[0] if container.streams.audio else None
        return {
            "schema": "uep.media-probe/1",
            "status": "PASS",
            "source": str(source_path),
            "sha256": sha256_file(source_path),
            "projection": "NOT_APPLICABLE",
            "reference_frame": "delivery",
            "sensor_status": "NOT_APPLICABLE",
            "video": {
                "codec": video.codec_context.name,
                "pixel_format": video.codec_context.pix_fmt,
                "width": video.width,
                "height": video.height,
                "frame_rate": str(Fraction(video.average_rate)),
                "frame_count": video.frames,
                "duration_ns": duration_ns,
                "first_pts_ticks": video.start_time,
                "time_base": str(video.time_base),
                "color_space": str(video.codec_context.colorspace),
                "color_range": str(video.codec_context.color_range),
                "color_primaries": str(video.codec_context.color_primaries),
                "color_transfer": str(video.codec_context.color_trc),
            },
            "audio": {
                "present": audio_stream is not None,
                "sample_rate": audio_stream.sample_rate if audio_stream is not None else None,
                "channels": audio_stream.channels if audio_stream is not None else 0,
            },
        }


def probe_projection_media(source_path: Path) -> dict:
    source_path = source_path.resolve()
    descriptor = detect_projection(source_path)
    probe = descriptor.media_probe
    if probe.probe_error:
        raise ValueError(f"media probe failed: {probe.probe_error}")
    return {
        "schema": "uep.media-probe/1",
        "status": "PARTIAL" if descriptor.capabilities.needs_stitching else "PASS",
        "source": str(source_path),
        "sha256": sha256_file(source_path),
        "projection": descriptor.projection.type,
        "projection_status": descriptor.classification.status,
        "processing_state": descriptor.processing_state,
        "reference_frame": descriptor.coordinate_frame_id,
        "sensor_status": "AVAILABLE" if descriptor.capabilities.has_imu else "UNAVAILABLE",
        "video": {
            "codec": probe.video_codec,
            "pixel_format": probe.pixel_format,
            "width": probe.width,
            "height": probe.height,
            "frame_rate": f"{probe.frame_rate_num}/{probe.frame_rate_den}",
            "frame_count": None,
            "duration_ns": probe.duration_ns,
            "first_pts_ticks": None,
            "time_base": None,
            "color_space": probe.color_space,
            "color_range": None,
            "color_primaries": None,
            "color_transfer": None,
        },
        "audio": {"present": probe.has_audio, "sample_rate": None, "channels": None},
        "capabilities": descriptor.capabilities.model_dump(mode="json"),
        "capture_origin": descriptor.capture_origin.model_dump(mode="json"),
    }


def render_frame(
    source_path: Path,
    output_path: Path,
    media_time_ns: int,
    width: int,
    height: int,
    yaw_degrees: float,
    pitch_degrees: float,
    fov_degrees: float,
) -> dict:
    quaternion = quaternion_from_euler(
        yaw_rad=math.radians(yaw_degrees),
        pitch_rad=math.radians(pitch_degrees),
    )
    with EquirectangularSphericalStream(source_path) as stream:
        source_frame = stream.read_frame(media_time_ns)
        output = render_perspective(
            source_frame.rgb,
            width,
            height,
            math.radians(fov_degrees),
            quaternion,
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(output).save(output_path)
    return {
        "schema": "uep.frame-render/1",
        "source": str(source_path),
        "output": str(output_path),
        "media_time_ns": media_time_ns,
        "source_pts_ticks": source_frame.pts_ticks,
        "source_time_base": str(source_frame.time_base),
    }


def render_clip(
    source_path: Path,
    output_path: Path,
    start_ns: int,
    duration_ns: int,
    width: int,
    height: int,
    frame_rate: int,
    start_yaw_degrees: float = 0,
    end_yaw_degrees: float = 90,
) -> dict:
    end_ns = start_ns + duration_ns
    camera = _camera(
        start_ns,
        end_ns,
        math.radians(start_yaw_degrees),
        math.radians(end_yaw_degrees),
    )
    recipe = _recipe(source_path, camera, start_ns, end_ns, width, height, frame_rate)
    with EquirectangularSphericalStream(source_path) as stream:
        result = render_stream_shot(stream, camera, recipe, output_path)
        quality = validate_stream_render(stream, camera, recipe, output_path)
    return {
        "schema": "uep.clip-render/1",
        "render": {
            "output": str(result.output_path),
            "sha256": result.sha256,
            "frame_count": result.frame_count,
            "cached": result.cached,
        },
        "quality": quality,
    }


def benchmark_stream(
    source_path: Path,
    output_path: Path,
    width: int,
    height: int,
    frame_rate: int,
) -> dict:
    source_path = source_path.resolve()
    output_path = output_path.resolve()
    decode_started = time.perf_counter_ns()
    with EquirectangularSphericalStream(source_path) as stream:
        decoded_frames = sum(1 for _ in stream.iter_frames())
        source_duration_ns = stream.duration_ns
    decode_ns = time.perf_counter_ns() - decode_started

    end_ns = min(source_duration_ns, 2_000_000_000)
    end_ns = end_ns // 1_000_000_000 * 1_000_000_000
    if end_ns <= 0:
        raise ValueError("benchmark requires at least one second of source video")
    camera = _camera(0, end_ns)
    recipe = _recipe(source_path, camera, 0, end_ns, width, height, frame_rate)
    with EquirectangularSphericalStream(source_path) as stream:
        render_started = time.perf_counter_ns()
        result = render_stream_shot(stream, camera, recipe, output_path)
        render_ns = time.perf_counter_ns() - render_started
        cache_started = time.perf_counter_ns()
        cached = render_stream_shot(stream, camera, recipe, output_path)
        cache_ns = time.perf_counter_ns() - cache_started
        quality = validate_stream_render(stream, camera, recipe, output_path)
    frame_duration_ns = round(1_000_000_000 / frame_rate)
    av_delta = quality["av_duration_delta_ns"]
    quality_ok = (
        quality["mean_absolute_error"] <= quality["threshold"]
        and quality["audio_present"] == stream.has_audio
        and (av_delta is None or av_delta <= frame_duration_ns)
    )
    report = {
        "schema": "uep.stream-benchmark/1",
        "source": str(source_path),
        "source_sha256": sha256_file(source_path),
        "platform": {
            "system": platform.system(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "decode": {
            "frame_count": decoded_frames,
            "wall_time_ns": decode_ns,
            "frames_per_second": decoded_frames / (decode_ns / 1_000_000_000),
        },
        "render": {
            "width": width,
            "height": height,
            "frame_rate": frame_rate,
            "frame_count": result.frame_count,
            "wall_time_ns": render_ns,
            "frames_per_second": result.frame_count / (render_ns / 1_000_000_000),
            "source_duration_ns": end_ns,
            "real_time_factor": (end_ns / 1_000_000_000) / (render_ns / 1_000_000_000),
            "peak_memory": "UNCHECKED",
        },
        "cache": {
            "hit": cached.cached,
            "wall_time_ns": cache_ns,
            "speedup": render_ns / cache_ns if cache_ns else None,
        },
        "quality": {
            "status": "PASS" if quality_ok else "FAIL",
            "av_sync_threshold_ns": frame_duration_ns,
            **quality,
        },
        "limitations": [
            "Synthetic equirectangular MP4 is not evidence of INSV or OSV support.",
            "CPU timing on one sample is not a GPU or production throughput claim.",
        ],
    }
    output_path.with_suffix(".benchmark.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report
