from __future__ import annotations

import json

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
