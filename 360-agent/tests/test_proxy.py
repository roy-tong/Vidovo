from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg

from agent360.media_decode import probe_duration_ns
from agent360.proxy import generate_proxy_segment, plan_proxies
from agent360.cli import app
from typer.testing import CliRunner

runner = CliRunner()


def _video(path: Path, seconds: int = 1, rate: int = 10) -> Path:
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
            f"testsrc2=size=320x180:rate={rate}:duration={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={seconds}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )
    return path


def test_proxy_plan_maps_each_segment_back_to_source_time(tmp_path):
    source = _video(tmp_path / "clip.mp4", seconds=1)
    plan = plan_proxies(
        source,
        tmp_path / "proxies",
        segment_ns=500_000_000,
        height=180,
    )
    assert plan["proxy_count"] == 2
    assert plan["proxies"][0]["source_start_ns"] == 0
    assert plan["proxies"][1]["source_end_ns"] == probe_duration_ns(source)
    assert all(item["height"] == 180 for item in plan["proxies"])
    assert all(item["command"] for item in plan["proxies"])


def test_generate_proxy_segment_writes_time_mapped_video(tmp_path):
    source = _video(tmp_path / "clip.mp4", seconds=1)
    output = tmp_path / "proxies" / "part0.mp4"
    receipt = generate_proxy_segment(source, output, 0, 500_000_000, height=180)
    assert output.is_file()
    assert receipt["duration_within_tolerance"] is True
    assert receipt["actual_duration_ns"] > 0
    assert receipt["source_start_ns"] == 0
    assert receipt["source_end_ns"] == 500_000_000


def test_media_proxy_cli_generates_a_batch(tmp_path):
    source = _video(tmp_path / "clip.mp4", seconds=1)
    output_dir = tmp_path / "proxies"
    result = runner.invoke(
        app,
        [
            "media-proxy",
            str(source),
            "--output-dir",
            str(output_dir),
            "--segment-seconds",
            "1",
            "--height",
            "180",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    assert '"proxy_count": 1' in result.output
    assert list(output_dir.glob("*.mp4"))
