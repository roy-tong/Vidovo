from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg

from agent360.media_decode import iter_segment_frames, probe_duration_ns, segment_frame_counts
from agent360.cli import app
from typer.testing import CliRunner

runner = CliRunner()


def _video(path: Path, seconds: int = 2, rate: int = 25) -> Path:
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
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    return path


def test_probe_and_segment_counts_cover_the_source_once(tmp_path):
    source = _video(tmp_path / "clip.mp4", seconds=2, rate=25)
    duration_ns = probe_duration_ns(source)
    assert 1_800_000_000 <= duration_ns <= 2_200_000_000
    report = segment_frame_counts(source, 1_000_000_000)
    assert report["frame_count"] == 50
    assert [item["index"] for item in report["segment_frame_counts"]] == [0, 1]
    assert sum(item["frame_count"] for item in report["segment_frame_counts"]) == 50


def test_iter_segment_frames_has_monotonic_timestamps_and_bounded_segments(tmp_path):
    source = _video(tmp_path / "clip.mp4", seconds=1, rate=10)
    timestamps = []
    segment_indexes = set()
    for segment, frame in iter_segment_frames(source, 400_000_000):
        segment_indexes.add(segment["index"])
        timestamps.append(int(float(frame.pts * frame.time_base) * 1_000_000_000))
    assert timestamps == sorted(timestamps)
    assert len(timestamps) == len(set(timestamps)) == 10
    assert segment_indexes == {0, 1, 2}


def test_overlap_does_not_duplicate_frames(tmp_path):
    source = _video(tmp_path / "clip.mp4", seconds=1, rate=10)
    report = segment_frame_counts(source, 600_000_000, overlap_ns=200_000_000)
    assert report["frame_count"] == 10
    assert sum(item["frame_count"] for item in report["segment_frame_counts"]) == 10


def test_media_scan_cli_reports_segment_counts(tmp_path):
    source = _video(tmp_path / "clip.mp4", seconds=1, rate=10)
    result = runner.invoke(
        app,
        ["media-scan", str(source), "--segment-seconds", "1", "--json"],
    )
    assert result.exit_code == 0, result.output
    assert '"frame_count": 10' in result.output
