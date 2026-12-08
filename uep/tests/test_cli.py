import json

from typer.testing import CliRunner

from uep import __version__
from uep.cli import app


runner = CliRunner()


def test_release_version():
    result = runner.invoke(app, ["version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == __version__


def test_inspect_marks_private_camera_backend_unchecked(tmp_path):
    source = tmp_path / "sample.insv"
    source.write_bytes(b"not-a-real-camera-file")

    result = runner.invoke(app, ["inspect", str(source)])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload[0]["backend_status"] == "UNCHECKED"
    assert payload[0]["sha256"]


def test_synthetic_validate_and_export_cli(tmp_path):
    project = tmp_path / "cli-demo.uep"
    created = runner.invoke(
        app,
        [
            "synthetic",
            str(project),
            "--width",
            "64",
            "--height",
            "64",
            "--fps",
            "30",
            "--duration-ns",
            "2000000000",
            "--targets",
            "resolve,premiere",
        ],
    )
    assert created.exit_code == 0, created.stdout
    assert json.loads(created.stdout)["proof"]["gates"]["visual_parity"] == "PASS"

    validated = runner.invoke(app, ["validate", str(project)])
    assert validated.exit_code == 0
    assert json.loads(validated.stdout)["gates"]["host_verification"] == "UNCHECKED"

    readback = runner.invoke(
        app,
        [
            "readback",
            str(project),
            "--target",
            "premiere",
            "--input",
            str(tmp_path / "cli-demo.xml"),
            "--apply",
        ],
    )
    assert readback.exit_code == 0, readback.stdout
    assert json.loads(readback.stdout)["status"] == "PASS"
    assert json.loads(readback.stdout)["applied"] is True
