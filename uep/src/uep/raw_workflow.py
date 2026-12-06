from __future__ import annotations

import concurrent.futures
import json
import subprocess
import time
from pathlib import Path

import imageio_ffmpeg

from uep.backends import (
    extract_openosv_imu,
    probe_insv_studio,
    probe_openosv,
    render_insv_sphere_frame,
    render_openosv_sphere,
)
from uep.diagnostics import _camera, _recipe
from uep.ingest import SourceAsset, discover_media
from uep.media import EquirectangularSphericalStream
from uep.project import sha256_file
from uep.sensors import OpenOSVSensorStream, TelemetrySensorStream
from uep.stream_render import render_stream_shot, validate_stream_render
from uep.validation import _path_from_uri


def _source_sidecar_matches(path: Path, source_sha256: str) -> bool:
    sidecar = path.with_suffix(path.suffix + ".json")
    if not path.exists() or not sidecar.exists():
        return False
    try:
        return json.loads(sidecar.read_text(encoding="utf-8")).get("source_sha256") == source_sha256
    except (OSError, json.JSONDecodeError):
        return False


def _write_sphere_sidecar(path: Path, source_sha256: str, backend: str) -> None:
    path.with_suffix(path.suffix + ".json").write_text(
        json.dumps({"source_sha256": source_sha256, "backend": backend}, indent=2) + "\n",
        encoding="utf-8",
    )


def _render_insv_sphere(source: Path, output: Path, frame_count: int, frame_rate: int) -> None:
    frames = output.parent / "sphere_frames"
    frames.mkdir(parents=True, exist_ok=True)

    def render(index: int) -> int:
        render_insv_sphere_frame(source, frames / f"{index:04d}.jpg", index / frame_rate, 1440)
        return index

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(render, range(frame_count)))
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-framerate",
        str(frame_rate),
        "-i",
        str(frames / "%04d.jpg"),
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0?",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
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


def process_raw_asset(asset: SourceAsset, output_directory: Path, frame_count: int = 50) -> dict:
    if asset.brand not in ("dji", "insta360"):
        raise ValueError(f"RAW workflow does not support brand {asset.brand}")
    if frame_count <= 0:
        raise ValueError("frame count must be positive")
    source = _path_from_uri(asset.source_uris[0]).resolve()
    source_sha256 = sha256_file(source)
    output_directory.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter_ns()
    if asset.brand == "insta360":
        backend = "insv-studio"
        probe = probe_insv_studio(source)
        frame_rate = 25
    else:
        backend = "openosv"
        probe = probe_openosv(source)
        frame_rate = 25
    (output_directory / "probe.json").write_text(json.dumps(probe, indent=2) + "\n", encoding="utf-8")

    sphere = output_directory / "sphere-1440.mp4"
    sphere_started = time.perf_counter_ns()
    if not _source_sidecar_matches(sphere, source_sha256):
        if asset.brand == "insta360":
            _render_insv_sphere(source, sphere, frame_count, frame_rate)
        else:
            render_openosv_sphere(source, sphere, "1440x720", f"0-{frame_count - 1}", "auto")
        _write_sphere_sidecar(sphere, source_sha256, backend)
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

    duration_ns = frame_count * 1_000_000_000 // frame_rate
    camera = _camera(0, duration_ns, 0, 0.7853981633974483)
    recipe = _recipe(sphere, camera, 0, duration_ns, 1920, 1080, frame_rate)
    with EquirectangularSphericalStream(sphere, sensor_stream=sensors) as stream:
        render_started = time.perf_counter_ns()
        result = render_stream_shot(stream, camera, recipe, output_directory / "uep-dynamic-1080p.mp4")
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
        "dynamic_output": str(result.output_path),
        "sensor": sensor_summary,
        "render_cached": result.cached,
        "timing": {
            "sphere_wall_time_ns": sphere_ns,
            "uep_render_wall_time_ns": render_ns,
            "total_wall_time_ns": time.perf_counter_ns() - started,
            "uep_frames_per_second": result.frame_count / (render_ns / 1_000_000_000),
        },
        "quality": quality,
        "status": "PASS" if quality["mean_absolute_error"] <= quality["threshold"] else "FAIL",
    }
    (output_directory / "workflow-receipt.json").write_text(
        json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
    )
    return receipt


def process_raw_directory(source_directory: Path, output_directory: Path, frame_count: int = 50) -> dict:
    assets = [asset for asset in discover_media(source_directory) if asset.brand in ("dji", "insta360")]
    if not assets:
        raise ValueError(f"no DJI or Insta360 RAW assets found in {source_directory}")
    receipts = []
    for asset in assets:
        receipts.append(process_raw_asset(asset, output_directory / asset.brand, frame_count))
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
