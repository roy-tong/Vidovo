import json

from typer.testing import CliRunner

from agent360.cli import app
from uep.synthetic import create_synthetic_video


runner = CliRunner()


def test_internal_probe_and_render_frame_cli(tmp_path):
    source = tmp_path / "sphere.mp4"
    frame = tmp_path / "frame.png"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=1_000_000_000)

    probed = runner.invoke(app, ["probe", str(source)])
    rendered = runner.invoke(
        app,
        ["render-frame", str(source), str(frame), "--media-time-ns", "0", "--width", "64", "--height", "64"],
    )

    assert probed.exit_code == 0, probed.stdout
    assert json.loads(probed.stdout)["video"]["frame_count"] == 4
    assert rendered.exit_code == 0, rendered.stdout
    assert json.loads(rendered.stdout)["output"] == str(frame)
    assert frame.exists()


def test_internal_render_clip_cli(tmp_path):
    source = tmp_path / "sphere.mp4"
    output = tmp_path / "clip.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=1_000_000_000)

    result = runner.invoke(
        app,
        [
            "render-clip",
            str(source),
            str(output),
            "--duration-ns",
            "1000000000",
            "--fps",
            "4",
            "--width",
            "64",
            "--height",
            "64",
        ],
    )

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["render"]["frame_count"] == 4
    assert payload["quality"]["audio_present"] is True


def test_basic_discovery_cli_outputs_candidate_pool(tmp_path):
    source = tmp_path / "sphere.mp4"
    output = tmp_path / "pool"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=1_000_000_000, cut_frame_index=2)

    result = runner.invoke(app, ["discover", str(source), str(output), "--sample-interval-ms", "250"])

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["planned_temporal_coverage"] == 1.0
    assert payload["selection_status"] == "NOT_STARTED"
    assert (output / "candidate_pool.json").exists()
