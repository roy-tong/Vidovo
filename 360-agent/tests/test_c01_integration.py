import json
import subprocess
from pathlib import Path

import imageio_ffmpeg
from typer.testing import CliRunner

from agent360.c01_contracts import export_c01_bundle
from agent360.cli import app
from agent360.runtime import create_job_service

runner = CliRunner()


def _make_vertical_video(path: Path, duration_seconds: int = 3) -> Path:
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
            f"testsrc2=size=360x640:rate=25:duration={duration_seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={duration_seconds}",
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


def test_c01_bundle_projects_a_real_job_service_delivery(tmp_path, monkeypatch):
    source = _make_vertical_video(tmp_path / "vertical.mp4")
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(runtime))
    result = runner.invoke(
        app,
        [
            "edit",
            str(source),
            "--task",
            "做成竖屏短片",
            "--pipeline",
            "planar",
            "--aspect-ratio",
            "9:16",
            "--target-duration-seconds",
            "3",
            "--max-shots",
            "1",
            "--mode",
            "pro",
            "--allow-partial",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout.split("\n", 1)[1])
    job_id = payload["job_id"]
    job = create_job_service(runtime).get_job(job_id)
    assert job.status in {"DELIVERED", "PARTIAL"}

    bundle = export_c01_bundle(
        job,
        authorization_ref="test-authorization",
        business_owner_id="qa-owner",
    )
    assert set(bundle) == {
        "task_result",
        "delegated_task",
        "result_receipt",
        "service_capability",
    }
    assert bundle["task_result"]["task_id"] == job_id
    assert bundle["delegated_task"]["authorization_ref"] == "test-authorization"
    assert bundle["result_receipt"]["run_id"] == job_id
    assert bundle["service_capability"]["service"] == "vidovo.spatial-editing"
    assert bundle["task_result"]["status"] in {
        "completed",
        "partial_result",
        "unable_to_complete",
        "needs_decision",
    }
