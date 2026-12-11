from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import av
import imageio_ffmpeg

from uep.backends import (
    extract_openosv_imu,
    probe_insv_studio,
    probe_openosv,
    render_insv_sphere_frame,
    render_openosv_sphere_frames,
)
from uep.diagnostics import _camera, _recipe
from uep.encoding import default_video_codec, ffmpeg_identity, video_encoder_arguments
from uep.ingest import SourceAsset, discover_media
from uep.media import EquirectangularSphericalStream
from uep.project import sha256_file
from uep.sensors import OpenOSVSensorStream, TelemetrySensorStream
from uep.stream_render import render_stream_shot, validate_stream_render
from uep.validation import _path_from_uri


def _source_sidecar_matches(path: Path, descriptor: dict) -> bool:
    sidecar_path = path.with_suffix(path.suffix + ".json")
    if not path.exists() or not sidecar_path.exists():
        return False
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        stored = sidecar.get("descriptor")
        if not isinstance(stored, dict):
            return False
        if any(stored.get(key) != value for key, value in descriptor.items()):
            return False
        return stored.get("sphere_sha256") == sha256_file(path)
    except (OSError, json.JSONDecodeError):
        return False


def _write_sphere_sidecar(path: Path, descriptor: dict, backend: str) -> dict:
    complete = {**descriptor, "sphere_sha256": sha256_file(path)}
    path.with_suffix(path.suffix + ".json").write_text(
        json.dumps(
            {
                "source_sha256": complete["source_sha256"],
                "backend": backend,
                "descriptor": complete,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return complete


def _render_insv_sphere(
    source: Path,
    output: Path,
    frame_count: int,
    frame_rate: float,
    *,
    source_sha256: str,
    backend_version: str,
    codec: str | None = None,
) -> None:
    version_identity = re.sub(r"[^A-Za-z0-9_.-]+", "_", backend_version)
    output.parent.mkdir(parents=True, exist_ok=True)
    frames = Path(
        tempfile.mkdtemp(
            prefix=(
                f"sphere_frames-{source_sha256}-insv-studio-{version_identity}-"
                f"{frame_count}-"
            ),
            dir=output.parent,
        )
    )

    def render(index: int) -> int:
        render_insv_sphere_frame(source, frames / f"{index:04d}.jpg", index / frame_rate, 1440)
        return index

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(render, range(frame_count)))
    expected_frames = [frames / f"{index:04d}.jpg" for index in range(frame_count)]
    missing_frames = [path.name for path in expected_frames if not path.is_file()]
    if missing_frames:
        raise RuntimeError(
            "INSV stitch is missing expected frames: " + ", ".join(missing_frames[:10])
        )
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-framerate",
        f"{frame_rate:.6f}".rstrip("0").rstrip("."),
        "-i",
        str(frames / "%04d.jpg"),
        "-i",
        str(source),
        "-frames:v",
        str(frame_count),
        "-t",
        f"{frame_count / frame_rate:.9f}",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0?",
        *video_encoder_arguments(codec or default_video_codec()),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output),
    ]
    subprocess.run(command, check=True)
    _assert_encoded_frame_count(output, frame_count)
    shutil.rmtree(frames, ignore_errors=True)


def _assert_encoded_frame_count(output: Path, expected: int) -> None:
    if not output.exists():
        raise RuntimeError(f"encoded video output is missing: {output}")
    with av.open(str(output)) as container:
        actual = sum(1 for _ in container.decode(video=0))
    if actual != expected:
        raise RuntimeError(f"encoded video frame count mismatch: {actual} != {expected}")


def _render_openosv_sphere(
    source: Path,
    output: Path,
    frame_count: int,
    frame_rate: float,
    codec: str | None = None,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".openosv-frames-", dir=output.parent) as temporary:
        frames = Path(temporary)
        report = render_openosv_sphere_frames(source, frames, "1440x720", frame_count, "auto")
        if report["frame_count"] != frame_count:
            raise RuntimeError(
                f"OpenOSV frame count mismatch: expected {frame_count}, "
                f"got {report['frame_count']}"
            )
        command = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-framerate",
            f"{frame_rate:.6f}".rstrip("0").rstrip("."),
            "-i",
            str(frames / "%05d.png"),
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0?",
            "-frames:v",
            str(frame_count),
            "-t",
            f"{frame_count / frame_rate:.9f}",
            *video_encoder_arguments(codec or default_video_codec()),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(output),
        ]
        subprocess.run(command, check=True, capture_output=True, text=True)
        _assert_encoded_frame_count(output, frame_count)


def _openosv_frame_count(probe: dict) -> int:
    try:
        frame_count = int(probe["report"]["frameCount"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("OpenOSV probe does not contain a positive frameCount") from error
    if frame_count <= 0:
        raise ValueError("OpenOSV probe frame count must be positive")
    return frame_count


def _openosv_frame_rate(probe: dict) -> float:
    try:
        value = probe["report"]["fps"]
        if isinstance(value, dict):
            if value.get("value") is not None:
                frame_rate = float(value["value"])
            else:
                frame_rate = float(value["num"]) / float(value["den"])
        else:
            frame_rate = float(value)
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as error:
        raise ValueError("OpenOSV probe does not contain a positive fps") from error
    if frame_rate <= 0:
        raise ValueError("OpenOSV probe frame rate must be positive")
    return frame_rate


def _insv_frame_rate(report_text: str) -> float:
    match = re.search(
        r"^\s*#\d+\s+vide\b[^\n]*?\b(\d+(?:\.\d+)?)\s*/\s*s\b",
        report_text,
        flags=re.MULTILINE,
    )
    if match is None or float(match.group(1)) <= 0:
        raise ValueError("INSV probe video track does not contain a positive frame rate")
    return float(match.group(1))


def _insv_frame_count(report_text: str) -> int:
    patterns = (
        r"^\s*#\d+\s+vide\b[^\n]*?\b(\d+)\s+samples\b",
        r"^Timing\b[^\n]*\(\d+(?:\.\d+)?s\),\s*(\d+)\s+frames\b",
        r"^\s*frames\b[^\n]*\(\d+(?:\.\d+)?s\),\s*(\d+)\s+frames\b",
    )
    match = next(
        (
            candidate
            for pattern in patterns
            if (candidate := re.search(pattern, report_text, flags=re.MULTILINE))
        ),
        None,
    )
    if match is None:
        raise ValueError("INSV probe Timing line does not contain a frame count")
    frame_count = int(match.group(1))
    if frame_count <= 0:
        raise ValueError("INSV probe frame count must be positive")
    return frame_count


def process_raw_asset(
    asset: SourceAsset,
    output_directory: Path,
    frame_count: int | None = 50,
    render_diagnostic: bool = True,
) -> dict:
    if asset.brand not in ("dji", "insta360"):
        raise ValueError(f"RAW workflow does not support brand {asset.brand}")
    if frame_count is not None and frame_count <= 0:
        raise ValueError("frame count must be positive")
    source = _path_from_uri(asset.source_uris[0]).resolve()
    source_sha256 = sha256_file(source)
    output_directory.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter_ns()
    if asset.brand == "insta360":
        backend = "insv-studio"
        probe = probe_insv_studio(source)
        render_frame_count = (
            _insv_frame_count(probe["report_text"]) if frame_count is None else frame_count
        )
        frame_rate = _insv_frame_rate(probe["report_text"])
    else:
        backend = "openosv"
        probe = probe_openosv(source)
        frame_rate = _openosv_frame_rate(probe)
        render_frame_count = (
            _openosv_frame_count(probe) if frame_count is None else frame_count
        )
    (output_directory / "probe.json").write_text(json.dumps(probe, indent=2) + "\n", encoding="utf-8")

    sphere = output_directory / "sphere-1440.mp4"
    codec = default_video_codec()
    ffmpeg = ffmpeg_identity()
    descriptor = {
        "source_sha256": source_sha256,
        "frame_count": render_frame_count,
        "requested_frame_count": frame_count,
        "full_source_coverage": frame_count is None,
        "frame_rate": frame_rate,
        "output_geometry": {"width": 1440, "height": 720, "pixel_format": "yuv420p"},
        "operation": "raw_to_equirectangular_sphere",
        "codec": codec,
        "codec_arguments": video_encoder_arguments(codec),
        "backend_version": probe.get("backend_version", "UNKNOWN"),
        "backend_sha256": probe.get("backend_sha256"),
        **ffmpeg,
    }
    sphere_started = time.perf_counter_ns()
    if not _source_sidecar_matches(sphere, descriptor):
        temporary_sphere = sphere.with_name(f".{sphere.stem}.tmp{sphere.suffix}")
        try:
            if asset.brand == "insta360":
                _render_insv_sphere(
                    source,
                    temporary_sphere,
                    render_frame_count,
                    frame_rate,
                    source_sha256=source_sha256,
                    backend_version=probe["backend_version"],
                    codec=codec,
                )
            else:
                _render_openosv_sphere(
                    source,
                    temporary_sphere,
                    render_frame_count,
                    frame_rate,
                    codec,
                )
            descriptor["sphere_sha256"] = sha256_file(temporary_sphere)
            os.replace(temporary_sphere, sphere)
            _write_sphere_sidecar(sphere, descriptor, backend)
        finally:
            temporary_sphere.unlink(missing_ok=True)
            temporary_sphere.with_suffix(temporary_sphere.suffix + ".json").unlink(
                missing_ok=True
            )
    sphere_ns = time.perf_counter_ns() - sphere_started

    if asset.brand == "insta360":
        sensors = TelemetrySensorStream.from_file(source)
        sensor_summary = {
            "status": sensors.status,
            "samples": len(sensors.read_range(-1_000_000_000, 60_000_000_000)),
            "clock_status": sensors.clock_alignment.status,
        }
    else:
        imu_path = output_directory / "imu-dense.csv"
        if not imu_path.exists():
            extract_openosv_imu(source, imu_path)
        sensors = OpenOSVSensorStream.from_csv(imu_path)
        sensor_summary = {
            "status": sensors.status,
            "samples": len(sensors.read_range(-1_000_000_000, 60_000_000_000)),
            "clock_status": sensors.clock_alignment.status,
        }

    result = None
    quality = None
    render_ns = 0
    if render_diagnostic:
        with EquirectangularSphericalStream(sphere, sensor_stream=sensors) as stream:
            duration_ns = stream.duration_ns
            camera = _camera(0, duration_ns, 0, 0.7853981633974483)
            recipe = _recipe(sphere, camera, 0, duration_ns, 1920, 1080, frame_rate)
            render_started = time.perf_counter_ns()
            result = render_stream_shot(
                stream, camera, recipe, output_directory / "uep-dynamic-1080p.mp4"
            )
            render_ns = time.perf_counter_ns() - render_started
            quality = validate_stream_render(stream, camera, recipe, result.output_path)
    receipt = {
        "schema": "uep.raw-vertical-slice-receipt/1",
        "brand": asset.brand,
        "backend": backend,
        "source": str(source),
        "source_sha256": source_sha256,
        "source_unchanged": sha256_file(source) == source_sha256,
        "sphere": str(sphere),
        "requested_frame_count": frame_count,
        "rendered_frame_count": render_frame_count,
        "full_source_coverage": frame_count is None,
        "codec": codec,
        "dynamic_output": str(result.output_path) if result is not None else None,
        "sensor": sensor_summary,
        "render_cached": result.cached if result is not None else False,
        "timing": {
            "sphere_wall_time_ns": sphere_ns,
            "uep_render_wall_time_ns": render_ns,
            "total_wall_time_ns": time.perf_counter_ns() - started,
            "uep_frames_per_second": (
                result.frame_count / (render_ns / 1_000_000_000) if result is not None else 0.0
            ),
        },
        "quality": quality,
        "status": quality["status"] if quality is not None else "PASS",
    }
    (output_directory / "workflow-receipt.json").write_text(
        json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
    )
    return receipt


def process_raw_directory(
    source_directory: Path, output_directory: Path, frame_count: int | None = 50
) -> dict:
    assets = [asset for asset in discover_media(source_directory) if asset.brand in ("dji", "insta360")]
    if not assets:
        raise ValueError(f"no DJI or Insta360 RAW assets found in {source_directory}")
    receipts = []
    for asset in assets:
        receipts.append(
            process_raw_asset(asset, output_directory / asset.asset_id, frame_count)
        )
    combined = {
        "schema": "uep.mixed-raw-receipt/1",
        "source_directory": str(source_directory.resolve()),
        "asset_count": len(receipts),
        "brands": sorted({receipt["brand"] for receipt in receipts}),
        "status": "PASS" if all(receipt["status"] == "PASS" for receipt in receipts) else "FAIL",
        "receipts": receipts,
    }
    output_directory.mkdir(parents=True, exist_ok=True)
    (output_directory / "mixed-receipt.json").write_text(
        json.dumps(combined, indent=2) + "\n", encoding="utf-8"
    )
    return combined


def _render_gopro_sphere(
    source: Path,
    output: Path,
    *,
    width: int = 3840,
    start_seconds: float | None = None,
    duration_seconds: float | None = None,
    fps: float | None = None,
    codec: str | None = None,
) -> None:
    """Convert GoPro MAX .360 (EAC projection) into standard 2:1 equirectangular MP4 via FFmpeg."""
    output.parent.mkdir(parents=True, exist_ok=True)
    height = width // 2
    filters = []
    if fps is not None and fps > 0:
        filters.append(f"fps={fps:.6f}".rstrip("0").rstrip("."))
    filters.append(f"v360=eac:e:w={width}:h={height}")
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
    ]
    if start_seconds is not None and start_seconds > 0:
        command.extend(["-ss", f"{start_seconds:.6f}"])
    command.extend(["-i", str(source.resolve())])
    if duration_seconds is not None and duration_seconds > 0:
        command.extend(["-t", f"{duration_seconds:.6f}"])
    command.extend(
        [
            "-vf",
            ",".join(filters),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            *video_encoder_arguments(codec or default_video_codec()),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(output),
        ]
    )
    subprocess.run(command, check=True)


def build_proxy_sphere(
    asset: SourceAsset,
    output_directory: Path,
    *,
    proxy_fps: float = 2.0,
    width: int = 1440,
    codec: str | None = None,
) -> dict:
    """Stage-1 two-stage proxy stitching: low-fps equirectangular proxy for fast full-source understanding."""
    if proxy_fps <= 0 or width <= 0 or width % 4 != 0:
        raise ValueError("proxy_fps must be positive and width must be a positive multiple of 4")
    source = _path_from_uri(asset.source_uris[0])
    source_sha256 = sha256_file(source)
    output_directory.mkdir(parents=True, exist_ok=True)
    proxy_path = output_directory / f"proxy_{width}x{width // 2}_{proxy_fps:g}fps.mp4"
    started = time.perf_counter_ns()

    with av.open(str(source)) as container:
        video = container.streams.video[0]
        source_duration_s = (
            float(video.duration * video.time_base)
            if video.duration is not None and video.time_base is not None
            else (float(container.duration) / 1_000_000.0 if container.duration else 0.0)
        )
    if source_duration_s <= 0:
        raise ValueError(f"cannot determine source duration for proxy build: {source}")
    frame_count = max(1, int(round(source_duration_s * proxy_fps)))

    if asset.brand == "insta360":
        frames_dir = Path(tempfile.mkdtemp(prefix="proxy_insv_", dir=output_directory))
        try:
            def _stitch(idx: int) -> int:
                t_s = min(max(0.0, source_duration_s - 1e-3), idx / proxy_fps)
                render_insv_sphere_frame(source, frames_dir / f"{idx:04d}.jpg", t_s, width)
                return idx

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(_stitch, range(frame_count)))
            subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-framerate", f"{proxy_fps:.6f}".rstrip("0").rstrip("."),
                    "-i", str(frames_dir / "%04d.jpg"),
                    "-i", str(source),
                    "-frames:v", str(frame_count),
                    "-map", "0:v:0", "-map", "1:a:0?",
                    *video_encoder_arguments(codec or default_video_codec()),
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                    "-movflags", "+faststart", str(proxy_path),
                ],
                check=True,
            )
        finally:
            shutil.rmtree(frames_dir, ignore_errors=True)
        backend = "insv-studio-proxy"
    elif asset.brand == "gopro":
        _render_gopro_sphere(source, proxy_path, width=width, fps=proxy_fps, codec=codec)
        backend = "ffmpeg-v360-proxy"
    else:
        # Generic stitched MP4/MOV or fallback downscale proxy.
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source),
                "-vf", f"fps={proxy_fps:.6f},scale={width}:{width // 2}",
                "-map", "0:v:0", "-map", "0:a:0?",
                *video_encoder_arguments(codec or default_video_codec()),
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart", str(proxy_path),
            ],
            check=True,
        )
        backend = "ffmpeg-scale-proxy"

    return {
        "schema": "uep.proxy-sphere-receipt/1",
        "brand": asset.brand,
        "backend": backend,
        "source": str(source),
        "source_sha256": source_sha256,
        "proxy_sphere": str(proxy_path),
        "proxy_sha256": sha256_file(proxy_path),
        "proxy_fps": proxy_fps,
        "dimensions": [width, width // 2],
        "frame_count": frame_count,
        "wall_time_ns": time.perf_counter_ns() - started,
        "status": "PASS",
    }


def render_highres_sphere_segment(
    asset: SourceAsset,
    output_directory: Path,
    *,
    start_ns: int,
    end_ns: int,
    width: int = 3840,
    frame_rate: float = 25.0,
    codec: str | None = None,
) -> dict:
    """Stage-2 targeted high-res stitching: stitch ONLY the selected shot range at 4K+ ERP."""
    if start_ns < 0 or end_ns <= start_ns:
        raise ValueError("high-res segment range must be non-empty")
    if width <= 0 or width % 4 != 0:
        raise ValueError("width must be a positive multiple of 4")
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
        try:
            def _stitch(idx: int) -> int:
                render_insv_sphere_frame(source, frames_dir / f"{idx:04d}.jpg", start_s + idx / frame_rate, width)
                return idx

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(_stitch, range(frame_count)))
            subprocess.run(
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
                check=True,
            )
        finally:
            shutil.rmtree(frames_dir, ignore_errors=True)
        backend = "insv-studio-targeted-highres"
    elif asset.brand == "gopro":
        _render_gopro_sphere(
            source, seg_path, width=width, start_seconds=start_s, duration_seconds=duration_s, codec=codec
        )
        backend = "ffmpeg-v360-targeted-highres"
    else:
        subprocess.run(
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
            check=True,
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
