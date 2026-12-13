import json
import subprocess
from pathlib import Path

import imageio_ffmpeg
from typer.testing import CliRunner

from agent360.cli import app
from uep.project import UEPProject
from uep.synthetic import create_synthetic_video

runner = CliRunner()


def _make_vertical(path: Path) -> None:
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
            "testsrc2=size=360x640:rate=25:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=3",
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


def test_mixed_edit_combines_flat_and_panoramic_shots(tmp_path, monkeypatch):
    source = tmp_path / "mixed"
    source.mkdir()
    create_synthetic_video(
        source / "sphere.mp4",
        width=320,
        height=160,
        frame_rate=25,
        duration_ns=4_000_000_000,
    )
    _make_vertical(source / "phone.mp4")
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(tmp_path / "runtime"))

    result = runner.invoke(
        app,
        [
            "edit",
            str(source),
            "--task",
            "手机开场，全景骑行，手机结尾",
            "--aspect-ratio",
            "9:16",
            "--target-duration-seconds",
            "6",
            "--max-shots",
            "2",
            "--mode",
            "pro",
            "--allow-partial",
        ],
    )

    assert result.exit_code == 0, result.output
    job = json.loads(result.stdout.split("\n", 1)[1])
    assert job["status"] in ("DELIVERED", "PARTIAL")
    workspace = Path(job["stage_refs"]["workspace"])
    receipt = json.loads((workspace / "renders" / "mixed_render_delivery.json").read_text())
    assert receipt["flat_shot_ids"]
    assert receipt["spatial_shot_ids"]
    assert (workspace / "highlight_reel.mp4").is_file()
    assert (workspace / "exports" / "timeline_premiere.xml").is_file()
    assert (workspace / "exports" / "timeline_resolve.otio").is_file()
    project = UEPProject.open(Path(job["stage_refs"]["project_path"]))
    assert len(project.assets()) >= 2
    assert len(project.shots()) == len(receipt["flat_shot_ids"]) + len(receipt["spatial_shot_ids"])
