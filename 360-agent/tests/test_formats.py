from __future__ import annotations

import json

from typer.testing import CliRunner

from agent360.cli import app
from uep.synthetic import create_synthetic_video


def test_formats_matrix_reports_explicit_support_states():
    result = CliRunner().invoke(app, ["formats", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["schema"] == "org.ovolab.vidovo.format-matrix/1"
    ids = {item["id"] for item in payload["formats"]}
    assert {"equirectangular_mp4", "insta360_insv", "dji_osv", "gopro_max_360"} <= ids
    allowed = {"SUPPORTED", "PARTIAL", "BLOCKED_BACKEND", "UNSUPPORTED"}
    assert all(item["status"] in allowed for item in payload["formats"])
    assert payload["real_sample_gate"]


def test_formats_check_detects_equirectangular_mp4(tmp_path):
    video = tmp_path / "sphere.mp4"
    create_synthetic_video(video, width=320, height=160, frame_rate=5, duration_ns=1_000_000_000)
    result = CliRunner().invoke(app, ["formats", "--check", str(video)])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["format_id"] == "equirectangular_mp4"
    assert payload["status"] == "SUPPORTED"
    assert payload["projection"] == "EQUIRECTANGULAR"
