from __future__ import annotations

import json

import av
import numpy as np

from typer.testing import CliRunner

from agent360.cli import app
from uep.synthetic import create_synthetic_video


def test_qc_reports_streams_and_unchecked_gates(tmp_path):
    video = tmp_path / "clip.mp4"
    create_synthetic_video(video, width=64, height=32, frame_rate=5, duration_ns=1_000_000_000)
    result = CliRunner().invoke(app, ["qc", str(video), "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["schema"] == "org.ovolab.vidovo.delivery-qc/1"
    assert report["status"] in ("PASS", "PASS_WITH_GAP")
    assert report["gates"]["editorial"] == "UNCHECKED"
    assert any(item["id"] == "video_stream" and item["status"] == "PASS" for item in report["checks"])


def test_qc_can_require_audio_and_color(tmp_path, monkeypatch):
    from agent360.qc import qc_report

    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    monkeypatch.setattr(
        "agent360.qc.probe_media",
        lambda path: {
            "sha256": "a" * 64,
            "video": {
                "width": 64,
                "height": 32,
                "frame_count": 5,
                "duration_ns": 1_000_000_000,
                "color_space": "UNSPECIFIED",
                "color_primaries": "UNSPECIFIED",
                "color_transfer": "UNSPECIFIED",
            },
            "audio": {"present": False, "channels": 0},
        },
    )
    report = qc_report(video, require_audio=True, require_color=True)
    assert report["status"] == "FAIL"
    failed = {item["id"] for item in report["checks"] if item["status"] == "FAIL"}
    assert {"audio", "color_tags"} <= failed


def test_qc_fails_on_expected_duration_mismatch(tmp_path):
    video = tmp_path / "clip.mp4"
    create_synthetic_video(video, width=64, height=32, frame_rate=5, duration_ns=1_000_000_000)
    result = CliRunner().invoke(
        app, ["qc", str(video), "--expected-duration-seconds", "10", "--json"]
    )
    assert result.exit_code == 1
    report = json.loads(result.output)
    assert report["status"] == "FAIL"
    assert any(item["id"] == "expected_duration" and item["status"] == "FAIL" for item in report["checks"])


def test_qc_accepts_planar_delivery_without_spherical_assumption(tmp_path):
    video = tmp_path / "planar.mp4"
    with av.open(str(video), "w") as container:
        stream = container.add_stream("libx264", rate=5)
        stream.width = 64
        stream.height = 64
        stream.pix_fmt = "yuv420p"
        for index in range(5):
            pixels = np.full((64, 64, 3), 40 + index * 10, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)

    result = CliRunner().invoke(app, ["qc", str(video), "--json"])

    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["status"] == "PASS_WITH_GAP"
    assert report["video"]["width"] == 64 and report["video"]["height"] == 64
    assert report["video"]["frame_count"] == 5
    assert next(item for item in report["checks"] if item["id"] == "video_stream")["status"] == "PASS"
