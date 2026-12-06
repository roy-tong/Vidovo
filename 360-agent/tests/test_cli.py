import json

from typer.testing import CliRunner

from agent360.cli import app
from agent360.jobs import JobManifest


runner = CliRunner()


def test_release_version():
    result = runner.invoke(app, ["version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "1.5.0"


def test_agent_inspect_delegates_to_uep(tmp_path):
    source = tmp_path / "sample.osv"
    source.write_bytes(b"not-a-real-camera-file")

    result = runner.invoke(app, ["inspect", str(source)])

    assert result.exit_code == 0
    assert json.loads(result.stdout)[0]["backend"] == "OpenOSV/osvcut"


def test_capabilities_do_not_claim_unimplemented_ai():
    result = runner.invoke(app, ["capabilities"])

    assert result.exit_code == 0
    capabilities = json.loads(result.stdout)
    assert capabilities["discover"] == "BASIC_VISUAL_CHANGE_AVAILABLE"
    assert capabilities["inspect"] == "AVAILABLE"
    assert capabilities["uep_delivery"] == "PREMIERE_AND_RESOLVE_AVAILABLE"
    assert capabilities["readback"] == "LIMITED_BASELINE_READBACK_AVAILABLE"
    assert capabilities["reframe"] == "SHOT_REFRAME_AVAILABLE"


def test_doctor_reports_local_release_readiness_without_claiming_host_validation():
    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["schema"] == "agent360.doctor-report/1"
    assert report["product"]["name"] == "OVO Lab · Vidovo"
    assert report["python"]["status"] == "PASS"
    assert report["dependencies"]["agent360"] == "1.5.0"
    assert report["dependencies"]["uep"] == "1.5.0"
    assert report["runtime_directory"]["writable"] is True
    assert report["media_backends"]["ffmpeg"]
    assert report["host_verification"] == "UNCHECKED"
    assert "distribution" in report


def test_edit_command_passes_delivery_options_to_runtime(tmp_path, monkeypatch):
    captured = {}

    class Service:
        def submit(self, source, task, output, **kwargs):
            captured["output"] = output
            return JobManifest(
                job_id="job_test",
                source_directory=source,
                task=task,
                output=output,
                status="DELIVERED",
                current_stage="DELIVERED",
                progress=1,
            )

        def get_job(self, job_id):
            return self.submit("unused", "unused", captured["output"])

    monkeypatch.setattr("agent360.cli._job_service", lambda: Service())
    result = runner.invoke(
        app,
        ["edit", str(tmp_path), "--aspect-ratio", "9:16", "--uep", "--no-reel"],
    )

    assert result.exit_code == 0
    assert captured["output"].aspect_ratio == "9:16"
    assert captured["output"].include_uep is True
    assert captured["output"].highlight_reel is False
