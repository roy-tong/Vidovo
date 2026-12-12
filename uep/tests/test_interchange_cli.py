import json
from pathlib import Path

from typer.testing import CliRunner

from uep.cli import app

runner = CliRunner()
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures/interchange"


def test_project_version():
    result = runner.invoke(app, ["project", "version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "1.0.0"


def test_project_inspect_reports_premiere_prproj():
    result = runner.invoke(
        app,
        [
            "project",
            "inspect",
            str(FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"),
        ],
    )

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["detection"]["application"] == "premiere"
    assert payload["detection"]["container"] == "gzip"


def test_project_adapters_and_matrix():
    adapters = runner.invoke(app, ["project", "adapters"])
    matrix = runner.invoke(app, ["project", "matrix"])

    assert adapters.exit_code == 0
    assert any(value["application"] == "premiere" for value in json.loads(adapters.stdout))
    assert matrix.exit_code == 0
    assert "spatial.camera" in json.loads(matrix.stdout)["insta360"]


def test_project_analyze_writes_canonical_project(tmp_path):
    output = tmp_path / "canonical.json"
    result = runner.invoke(
        app,
        [
            "project",
            "analyze",
            str(FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio"),
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "ANALYZED"
    assert payload["canonical_project_path"] == str(output)
    canonical = json.loads(output.read_text(encoding="utf-8"))
    assert canonical["schema"] == "uep.canonical-project/1"
    assert len(canonical["timelines"][0]["tracks"][0]["items"]) == 2


def test_project_convert_cli_delivers_package(tmp_path):
    output = tmp_path / "package"
    result = runner.invoke(
        app,
        [
            "project",
            "convert",
            str(FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"),
            "--target",
            "premiere",
            "--format",
            "fcp7_xml",
            "--output",
            str(output),
            "--allow-approximate",
        ],
    )

    assert result.exit_code == 2, result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "PARTIAL"
    assert (output / "manifest.json").is_file()
    assert payload["manifest"]["target_format"] == "fcp7_xml"


def test_project_convert_cli_blocks_strict_spatial_conversion(tmp_path):
    result = runner.invoke(
        app,
        [
            "project",
            "convert",
            str(FIXTURES / "projects/insta360/5.0/windows/basic_move/basic_move.insprj"),
            "--target",
            "premiere",
            "--format",
            "fcp7_xml",
            "--output",
            str(tmp_path / "blocked"),
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "BLOCKED"
    assert payload["plan"]["conflicts"]


def test_project_capabilities_application():
    result = runner.invoke(app, ["project", "capabilities", "insta360"])

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload[0]["feature_support"]["spatial.camera"] == "EXACT"
