import json
import subprocess

import imageio_ffmpeg

from uep.diagnostics import benchmark_stream, probe_media, probe_projection_media
from uep.synthetic import create_synthetic_video


def test_probe_reports_real_streams_and_sensor_limit(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=1_000_000_000)

    report = probe_media(source)

    assert report["video"]["width"] == 128
    assert report["video"]["height"] == 64
    assert report["video"]["frame_count"] == 4
    assert report["audio"]["present"] is True
    assert report["audio"]["sample_rate"] == 48000
    assert report["sensor_status"] == "UNAVAILABLE"


def test_benchmark_covers_dynamic_render_cache_and_quality(tmp_path):
    source = tmp_path / "sphere.mp4"
    output = tmp_path / "clip.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=2_000_000_000)

    report = benchmark_stream(source, output, width=64, height=64, frame_rate=4)

    assert report["render"]["frame_count"] == 8
    assert report["render"]["frames_per_second"] > 0
    assert report["cache"]["hit"] is True
    assert report["quality"]["status"] == "PASS"
    assert report["quality"]["audio_present"] is True
    assert json.loads((tmp_path / "clip.benchmark.json").read_text())["schema"] == "uep.stream-benchmark/1"


def test_probe_gopro_eac_reports_partial_without_equirectangular_assumption(tmp_path):
    source = tmp_path / "gopro.360"
    base = tmp_path / "base.mp4"
    create_synthetic_video(base, width=96, height=48, frame_rate=4, duration_ns=1_000_000_000)
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(base), "-vf", "scale=96:64", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "mp4", str(source),
        ],
        check=True,
    )

    report = probe_projection_media(source)

    assert report["status"] == "PARTIAL"
    assert report["projection"] == "CUBEMAP"
    assert report["processing_state"] == "UNSTITCHED"
    assert report["video"]["width"] == 96
    assert report["video"]["height"] == 64
    assert report["capabilities"]["needs_stitching"] is True


def test_probe_reports_flat_mp4_as_planar_without_raising(tmp_path):
    source = tmp_path / "flat.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=gray:s=1280x720:r=25:d=1",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        check=True,
    )

    report = probe_media(source)

    assert report["status"] == "PLANAR"
    assert report["projection"] == "rectilinear"
    assert report["video"]["width"] == 1280
    assert report["video"]["height"] == 720
