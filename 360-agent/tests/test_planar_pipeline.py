import json
import subprocess
from fractions import Fraction
from pathlib import Path

import av
import imageio_ffmpeg
from typer.testing import CliRunner

from agent360.cli import app
from agent360.intent import parse_editing_intent
from agent360.jobs import JobManifest, OutputTarget
from agent360.pipeline_router import select_edit_pipeline
from agent360.planar_pipeline import FlatAsset, _select_clips
from uep.project import UEPProject
from uep.synthetic import create_synthetic_video

runner = CliRunner()


def _make_vertical_video(path: Path, duration_seconds: int = 6) -> Path:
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


def _flat_asset(path: Path, asset_id: str) -> FlatAsset:
    return FlatAsset(
        asset_id=asset_id,
        path=path,
        duration_ns=10_000_000_000,
        width=360,
        height=640,
        frame_rate=Fraction(25),
        has_audio=True,
        sha256="a" * 64,
    )


def test_flat_clip_selection_respects_budget_and_orders_chronologically(tmp_path):
    first = _flat_asset(tmp_path / "first.mp4", "first")
    second = _flat_asset(tmp_path / "second.mp4", "second")
    candidates = {
        "first": [
            {"candidate_id": "a", "asset_id": "first", "source_range_ns": [6_000_000_000, 9_000_000_000], "score": 80.0},
            {"candidate_id": "b", "asset_id": "first", "source_range_ns": [0, 3_000_000_000], "score": 70.0},
        ],
        "second": [
            {"candidate_id": "c", "asset_id": "second", "source_range_ns": [2_000_000_000, 5_000_000_000], "score": 90.0}
        ],
    }
    intent = parse_editing_intent(
        "运动集锦",
        {"max_shots": "2"},
        OutputTarget(target_duration_seconds=8, aspect_ratio="9:16"),
    )

    clips = _select_clips([first, second], candidates, intent)

    assert [(clip.asset.asset_id, clip.start_ns) for clip in clips] == [
        ("first", 6_000_000_000),
        ("second", 2_000_000_000),
    ]
    assert sum(clip.end_ns - clip.start_ns for clip in clips) <= 8_000_000_000


def test_pipeline_router_separates_flat_and_panoramic_inputs(tmp_path):
    flat = _make_vertical_video(tmp_path / "vertical.mp4")
    sphere = tmp_path / "sphere.mp4"
    create_synthetic_video(
        sphere,
        width=160,
        height=80,
        frame_rate=5,
        duration_ns=2_000_000_000,
    )

    flat_job = JobManifest(
        job_id="job_flat",
        source_directory=str(flat),
        task="edit",
    )
    sphere_job = JobManifest(
        job_id="job_sphere",
        source_directory=str(sphere),
        task="edit",
    )

    assert select_edit_pipeline(flat_job) == "planar"
    assert select_edit_pipeline(sphere_job) == "spatial"
    forced = flat_job.model_copy(update={"preferences": {"pipeline": "spatial"}})
    assert select_edit_pipeline(forced) == "spatial"


def test_planar_cli_delivers_vertical_reel_with_project_exports(tmp_path, monkeypatch):
    source = _make_vertical_video(tmp_path / "vertical.mp4")
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(tmp_path / "runtime"))

    result = runner.invoke(
        app,
        [
            "edit",
            str(source),
            "--task",
            "做成竖屏运动集锦",
            "--pipeline",
            "planar",
            "--aspect-ratio",
            "9:16",
            "--target-duration-seconds",
            "4",
            "--max-shots",
            "2",
            "--mode",
            "pro",
            "--allow-partial",
        ],
    )

    assert result.exit_code == 0, result.output
    job = json.loads(result.stdout.split("\n", 1)[1])
    assert job["status"] == "DELIVERED"
    workspace = Path(job["stage_refs"]["workspace"])
    delivery = json.loads((workspace / "delivery.json").read_text())
    assert delivery["proof_gates"]["technical_qa"] == "PASS"
    assert delivery["proof_gates"]["visual_parity"] == "PASS"
    assert delivery["shot_count"] >= 1
    assert (workspace / "highlight_reel.mp4").is_file()
    assert (workspace / "exports" / "timeline_premiere.xml").is_file()
    assert (workspace / "exports" / "timeline_resolve.otio").is_file()
    with av.open(str(workspace / "highlight_reel.mp4")) as container:
        assert container.streams.video
        assert container.streams.audio
        frame_count = sum(1 for _ in container.decode(video=0))
    assert frame_count == 100
    project = UEPProject.open(Path(job["stage_refs"]["project_path"]))
    assert len(project.shots()) >= 1
    validation = json.loads((project.path / "receipts" / "validation.json").read_text())
    assert validation["gates"]["technical_qa"] == "PASS"
    assert validation["gates"]["visual_parity"] == "UNCHECKED"
    assert validation["visual_skipped_sources"]


def test_discovery_only_delivers_candidates_for_generic_equirectangular(tmp_path, monkeypatch):
    source_dir = tmp_path / "clips"
    source_dir.mkdir()
    source = source_dir / "sphere.mp4"
    create_synthetic_video(
        source,
        width=320,
        height=160,
        frame_rate=5,
        duration_ns=3_000_000_000,
    )
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(runtime))
    result = runner.invoke(
        app,
        [
            "edit",
            str(source_dir),
            "--task",
            "找出所有精彩片段",
            "--discovery-only",
            "--allow-partial",
        ],
    )
    assert result.exit_code == 0, result.output
    job = json.loads(result.stdout.split("\n", 1)[1])
    assert job["mode"] == "discovery"
    workspace = Path(job["stage_refs"]["workspace"])
    assert not (workspace / "highlight_reel.mp4").exists()
    kinds = {artifact["kind"] for artifact in job["artifacts"]}
    assert "candidate_pool" in kinds
    assert "viewport_evidence" in kinds


def test_discovery_only_rejects_flat_video_with_a_visible_reason(tmp_path, monkeypatch):
    source_dir = tmp_path / "clips"
    source_dir.mkdir()
    _make_vertical_video(source_dir / "flat.mp4", duration_seconds=3)
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(runtime))
    result = runner.invoke(
        app,
        [
            "edit",
            str(source_dir),
            "--task",
            "找出所有精彩片段",
            "--discovery-only",
            "--allow-partial",
        ],
    )
    assert result.exit_code == 1
    job = json.loads(result.stdout.split("\n", 1)[1])
    assert job["status"] == "FAILED"
    assert "generic equirectangular" in job["error"]


def test_reframe_only_exports_clips_without_a_highlight_reel(tmp_path, monkeypatch):
    source = _make_vertical_video(tmp_path / "vertical.mp4", duration_seconds=3)
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(runtime))
    result = runner.invoke(
        app,
        [
            "edit",
            str(source),
            "--task",
            "只重取景",
            "--pipeline",
            "planar",
            "--reframe-only",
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
    job = json.loads(result.stdout.split("\n", 1)[1])
    workspace = Path(job["stage_refs"]["workspace"])
    assert not (workspace / "highlight_reel.mp4").exists()
    assert list((workspace / "renders").glob("*.mp4"))


def test_planar_directory_edit_registers_multiple_flat_assets(tmp_path, monkeypatch):
    source_dir = tmp_path / "clips"
    source_dir.mkdir()
    _make_vertical_video(source_dir / "a.mp4", duration_seconds=3)
    _make_vertical_video(source_dir / "b.mp4", duration_seconds=3)
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(tmp_path / "runtime"))

    result = runner.invoke(
        app,
        [
            "edit",
            str(source_dir),
            "--task",
            "多素材竖屏混剪",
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
    assert job["status"] == "DELIVERED"
    project = UEPProject.open(Path(job["stage_refs"]["project_path"]))
    assert len(project.assets()) == 2
    assert len(project.shots()) >= 1
    assert (Path(job["stage_refs"]["workspace"]) / "highlight_reel.mp4").is_file()
