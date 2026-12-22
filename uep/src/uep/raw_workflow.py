from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from fractions import Fraction
import time
from pathlib import Path
from typing import Callable, Optional

import av
import imageio_ffmpeg

from uep.backends import (
    _workspace_root,
    ProcessCancelledError,
    extract_openosv_imu,
    probe_insv_studio,
    probe_openosv,
    render_insv_sphere_frame,
    render_openosv_sphere_frames,
    run_cancellable,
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
    cancelled: Optional[Callable[[], bool]] = None,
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
    cancel_event = threading.Event()

    def is_cancelled() -> bool:
        if cancel_event.is_set():
            return True
        if cancelled is not None and cancelled():
            cancel_event.set()
            return True
        return False

    def render(index: int) -> int:
        if is_cancelled():
            raise ProcessCancelledError("INSV frame stitch cancelled")
        if cancelled is not None:
            render_insv_sphere_frame(
                source,
                frames / f"{index:04d}.jpg",
                index / frame_rate,
                1440,
                cancelled=is_cancelled,
            )
        else:
            render_insv_sphere_frame(
                source,
                frames / f"{index:04d}.jpg",
                index / frame_rate,
                1440,
            )
        return index

    try:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
        futures = []
        try:
            for idx in range(frame_count):
                if is_cancelled():
                    raise ProcessCancelledError("INSV sphere stitch cancelled")
                futures.append(pool.submit(render, idx))
            for future in concurrent.futures.as_completed(futures):
                if is_cancelled():
                    for pending in futures:
                        pending.cancel()
                    raise ProcessCancelledError("INSV sphere stitch cancelled")
                future.result()
        except Exception:
            cancel_event.set()
            for pending in futures:
                pending.cancel()
            raise
        finally:
            pool.shutdown(wait=True, cancel_futures=True)

        if is_cancelled():
            raise ProcessCancelledError("INSV sphere encode cancelled")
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
        if cancelled is not None:
            run_cancellable(command, timeout=1800, cancelled=is_cancelled)
        else:
            subprocess.run(command, check=True)
        _assert_encoded_frame_count(output, frame_count)
        shutil.rmtree(frames, ignore_errors=True)
    except ProcessCancelledError:
        shutil.rmtree(frames, ignore_errors=True)
        raise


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
    cancelled: Optional[Callable[[], bool]] = None,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".openosv-frames-", dir=output.parent) as temporary:
        frames = Path(temporary)
        report = (
            render_openosv_sphere_frames(
                source, frames, "1440x720", frame_count, "auto", cancelled=cancelled
            )
            if cancelled is not None
            else render_openosv_sphere_frames(source, frames, "1440x720", frame_count, "auto")
        )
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
        if cancelled is not None:
            run_cancellable(command, timeout=1800, cancelled=cancelled)
        else:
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
    cancelled: Optional[Callable[[], bool]] = None,
) -> dict:
    if asset.brand not in ("dji", "insta360"):
        raise ValueError(f"RAW workflow does not support brand {asset.brand}")
    if frame_count is not None and frame_count <= 0:
        raise ValueError("frame count must be positive")
    if cancelled is not None and cancelled():
        raise ProcessCancelledError("RAW asset processing cancelled")
    source = _path_from_uri(asset.source_uris[0]).resolve()
    source_sha256 = sha256_file(source)
    output_directory.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter_ns()
    if asset.brand == "insta360":
        backend = "insv-studio"
        probe = probe_insv_studio(source, cancelled=cancelled) if cancelled is not None else probe_insv_studio(source)
        render_frame_count = (
            _insv_frame_count(probe["report_text"]) if frame_count is None else frame_count
        )
        frame_rate = _insv_frame_rate(probe["report_text"])
    else:
        backend = "openosv"
        probe = probe_openosv(source, cancelled=cancelled) if cancelled is not None else probe_openosv(source)
        frame_rate = _openosv_frame_rate(probe)
        render_frame_count = (
            _openosv_frame_count(probe) if frame_count is None else frame_count
        )
    (output_directory / "probe.json").write_text(json.dumps(probe, indent=2) + "\n", encoding="utf-8")

    proxy_path = None
    proxy_uri = asset.companion_uris.get("proxy")
    if proxy_uri:
        candidate = _path_from_uri(proxy_uri).resolve()
        if candidate.is_file():
            try:
                with av.open(str(candidate)) as proxy_container:
                    if proxy_container.streams.video:
                        proxy_video = proxy_container.streams.video[0]
                        proxy_fps = Fraction(proxy_video.average_rate)
                        proxy_frames = proxy_video.frames
                        proxy_width = proxy_video.width
                        proxy_height = proxy_video.height
                        if (
                            proxy_width == proxy_height * 2
                            and proxy_frames > 0
                            and proxy_frames == render_frame_count
                            and abs(float(proxy_fps) - frame_rate) < 0.01
                        ):
                            proxy_path = candidate
            except Exception:
                proxy_path = None
    sphere = proxy_path or output_directory / "sphere-1440.mp4"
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
    if proxy_path is None and not _source_sidecar_matches(sphere, descriptor):
        cache_key = hashlib.sha256(
            json.dumps(descriptor, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:32]
        cache_env = os.environ.get("VIDOVO_CACHE_DIR")
        cache_root = Path(cache_env) if cache_env else sphere.parent
        cache_path = (cache_root / f"{cache_key}.mp4") if cache_env else sphere
        cache_root.mkdir(parents=True, exist_ok=True)
        try:
            if cache_env and cache_path.is_file():
                try:
                    descriptor["sphere_sha256"] = sha256_file(cache_path)
                except OSError:
                    descriptor["sphere_sha256"] = None
                if descriptor["sphere_sha256"] is not None:
                    if sphere.is_symlink() or sphere.exists():
                        sphere.unlink()
                    sphere.symlink_to(cache_path)
                    _write_sphere_sidecar(sphere, descriptor, backend)
            else:
                temporary_cache = cache_path.with_name(f".{cache_path.stem}.tmp{cache_path.suffix}")
                try:
                    if asset.brand == "insta360":
                        insv_kwargs = {
                            "source_sha256": source_sha256,
                            "backend_version": probe["backend_version"],
                            "codec": codec,
                        }
                        if cancelled is not None:
                            insv_kwargs["cancelled"] = cancelled
                        _render_insv_sphere(
                            source,
                            temporary_cache,
                            render_frame_count,
                            frame_rate,
                            **insv_kwargs,
                        )
                    else:
                        if cancelled is not None:
                            _render_openosv_sphere(
                                source,
                                temporary_cache,
                                render_frame_count,
                                frame_rate,
                                codec,
                                cancelled=cancelled,
                            )
                        else:
                            _render_openosv_sphere(
                                source,
                                temporary_cache,
                                render_frame_count,
                                frame_rate,
                                codec,
                            )
                    descriptor["sphere_sha256"] = sha256_file(temporary_cache)
                    os.replace(temporary_cache, cache_path)
                    _write_sphere_sidecar(cache_path, descriptor, backend)
                    if cache_env:
                        if sphere.is_symlink() or sphere.exists():
                            sphere.unlink()
                        sphere.symlink_to(cache_path)
                    _write_sphere_sidecar(sphere, descriptor, backend)
                finally:
                    temporary_cache.unlink(missing_ok=True)
                    temporary_cache.with_suffix(temporary_cache.suffix + ".json").unlink(
                        missing_ok=True
                    )
        except Exception:
            # A cache failure must not poison the next job or leave a partial workspace.
            if sphere.is_symlink() and not sphere.exists():
                sphere.unlink()
            raise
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
            if cancelled is not None:
                extract_openosv_imu(source, imu_path, cancelled=cancelled)
            else:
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
        "analysis_source": "companion_proxy" if proxy_path is not None else backend,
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
    cancelled: Optional[Callable[[], bool]] = None,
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
    run_cancellable(command, timeout=1800, cancelled=cancelled)


def build_proxy_sphere(
    asset: SourceAsset,
    output_directory: Path,
    *,
    proxy_fps: float = 2.0,
    width: int = 1440,
    codec: str | None = None,
    cancelled: Optional[Callable[[], bool]] = None,
) -> dict:
    """Stage-1 two-stage proxy stitching: low-fps equirectangular proxy for fast full-source understanding."""
    if proxy_fps <= 0 or width <= 0 or width % 4 != 0:
        raise ValueError("proxy_fps must be positive and width must be a positive multiple of 4")
    if cancelled is not None and cancelled():
        raise ProcessCancelledError("proxy sphere build cancelled")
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
                    raise ProcessCancelledError("proxy stitch cancelled")
                t_s = min(max(0.0, source_duration_s - 1e-3), idx / proxy_fps)
                render_insv_sphere_frame(source, frames_dir / f"{idx:04d}.jpg", t_s, width, cancelled=is_cancelled)
                return idx

            pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
            futures = []
            try:
                for idx in range(frame_count):
                    if is_cancelled():
                        raise ProcessCancelledError("proxy stitch cancelled")
                    futures.append(pool.submit(_stitch, idx))
                for future in concurrent.futures.as_completed(futures):
                    if is_cancelled():
                        for pending in futures:
                            pending.cancel()
                        raise ProcessCancelledError("proxy stitch cancelled")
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
                    "-framerate", f"{proxy_fps:.6f}".rstrip("0").rstrip("."),
                    "-i", str(frames_dir / "%04d.jpg"),
                    "-i", str(source),
                    "-frames:v", str(frame_count),
                    "-map", "0:v:0", "-map", "1:a:0?",
                    *video_encoder_arguments(codec or default_video_codec()),
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                    "-movflags", "+faststart", str(proxy_path),
                ],
                timeout=1800,
                cancelled=is_cancelled,
            )
        finally:
            shutil.rmtree(frames_dir, ignore_errors=True)
        backend = "insv-studio-proxy"
    elif asset.brand == "gopro":
        _render_gopro_sphere(source, proxy_path, width=width, fps=proxy_fps, codec=codec, cancelled=cancelled)
        backend = "ffmpeg-v360-proxy"
    elif asset.brand == "dji":
        # OpenOSV supports fast equirect render; downscale to requested proxy fps/resolution.
        with tempfile.TemporaryDirectory(prefix=".openosv-proxy-", dir=output_directory) as temp_dir:
            probe = probe_openosv(source, cancelled=cancelled)
            total_frames = _openosv_frame_count(probe)
            src_fps = _openosv_frame_rate(probe)
            preview_frames = min(total_frames, max(1, int(round(min(source_duration_s, 15.0) * src_fps))))
            frames_dir = Path(temp_dir)
            render_openosv_sphere_frames(
                source,
                frames_dir,
                f"{width}x{width // 2}",
                preview_frames,
                "auto",
                cancelled=cancelled,
            )
            run_cancellable(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-framerate", f"{src_fps:.6f}".rstrip("0").rstrip("."),
                    "-i", str(frames_dir / "%05d.png"),
                    "-i", str(source),
                    "-vf", f"fps={proxy_fps:.6f}",
                    "-map", "0:v:0", "-map", "1:a:0?",
                    *video_encoder_arguments(codec or default_video_codec()),
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                    "-movflags", "+faststart", str(proxy_path),
                ],
                timeout=1800,
                cancelled=cancelled,
            )
        backend = "openosv-proxy"
    else:
        run_cancellable(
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
            timeout=1800,
            cancelled=cancelled,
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


from uep.raw_segment import render_highres_sphere_segment  # noqa: E402,F401
