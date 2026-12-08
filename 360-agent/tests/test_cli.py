import json

import pytest
from typer.testing import CliRunner

from agent360 import __version__ as vidovo_version
from agent360.cli import app
from agent360.jobs import JobManifest
from uep import __version__ as uep_version
from uep.backends import BackendUnavailable


runner = CliRunner()


def test_release_version():
    result = runner.invoke(app, ["version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == vidovo_version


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
    assert report["dependencies"]["agent360"] == vidovo_version
    assert report["dependencies"]["uep"] == uep_version == vidovo_version
    assert report["runtime_directory"]["writable"] is True
    assert report["media_backends"]["ffmpeg"]
    assert report["host_verification"] == "UNCHECKED"
    assert "distribution" in report


@pytest.mark.parametrize(
    ("backend", "resolver"),
    [("dji", "osvtool_executable"), ("insta360", "insv_studio_executable")],
)
def test_doctor_reports_backend_unavailable(tmp_path, monkeypatch, backend, resolver):
    error = BackendUnavailable(f"{resolver} is missing")

    def resolve():
        raise error

    monkeypatch.setattr(f"agent360.diagnostics.{resolver}", resolve, raising=False)

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["media_backends"][backend] == {
        "status": "UNAVAILABLE",
        "path": None,
        "error": str(error),
    }
    assert report["media_backends"]["ffmpeg"]
    assert report["status"] == "READY_FOR_LOCAL_VALIDATION"
    assert report["host_verification"] == "UNCHECKED"


@pytest.mark.parametrize(
    ("backend", "resolver"),
    [("dji", "osvtool_executable"), ("insta360", "insv_studio_executable")],
)
def test_doctor_reports_available_backend_path(tmp_path, monkeypatch, backend, resolver):
    executable = tmp_path / resolver
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setattr(f"agent360.diagnostics.{resolver}", lambda: executable, raising=False)

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["media_backends"][backend] == {
        "status": "AVAILABLE",
        "path": str(executable),
        "error": None,
    }
    assert report["media_backends"]["ffmpeg"]
    assert report["status"] == "READY_FOR_LOCAL_VALIDATION"
    assert report["host_verification"] == "UNCHECKED"


@pytest.mark.parametrize(
    ("backend", "resolver"),
    [("dji", "osvtool_executable"), ("insta360", "insv_studio_executable")],
)
def test_doctor_rejects_resolved_non_executable_file(tmp_path, monkeypatch, backend, resolver):
    non_executable = tmp_path / resolver
    non_executable.write_text("not executable", encoding="utf-8")
    non_executable.chmod(0o644)
    monkeypatch.setattr(f"agent360.diagnostics.{resolver}", lambda: non_executable, raising=False)

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["media_backends"][backend] == {
        "status": "UNAVAILABLE",
        "path": str(non_executable),
        "error": "resolved backend is not an executable file",
    }
    assert report["host_verification"] == "UNCHECKED"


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


def test_serve_command_forwards_host_port_remote_flag_and_token(monkeypatch):
    calls = {}

    def fake_serve(
        host,
        port,
        runtime_root,
        allow_remote=False,
        service=None,
        auth_token=None,
        public_hosts=None,
    ):
        calls.update(
            host=host,
            port=port,
            runtime_root=runtime_root,
            allow_remote=allow_remote,
            service=service,
            auth_token=auth_token,
            public_hosts=public_hosts,
        )

    monkeypatch.setattr("agent360.web_app.serve", fake_serve)
    result = runner.invoke(
        app,
        [
            "serve",
            "--host",
            "0.0.0.0",
            "--port",
            "8766",
            "--allow-remote",
            "--auth-token",
            "secret",
            "--public-host",
            "example.test",
        ],
    )

    assert result.exit_code == 0
    assert calls["host"] == "0.0.0.0"
    assert calls["port"] == 8766
    assert calls["allow_remote"] is True
    assert calls["auth_token"] == "secret"
    assert calls["public_hosts"] == ["example.test"]
    assert calls["service"] is None


def test_serve_command_uses_loopback_defaults(monkeypatch):
    calls = {}

    def fake_serve(
        host,
        port,
        runtime_root,
        allow_remote=False,
        service=None,
        auth_token=None,
        public_hosts=None,
    ):
        calls.update(
            host=host,
            port=port,
            allow_remote=allow_remote,
            auth_token=auth_token,
            public_hosts=public_hosts,
        )

    monkeypatch.setattr("agent360.web_app.serve", fake_serve)
    result = runner.invoke(app, ["serve"])

    assert result.exit_code == 0
    assert calls == {
        "host": "127.0.0.1",
        "port": 8765,
        "allow_remote": False,
        "auth_token": None,
        "public_hosts": [],
    }


def test_serve_cli_rejects_non_loopback_without_allow_remote():
    result = runner.invoke(app, ["serve", "--host", "0.0.0.0", "--port", "8765"])

    assert result.exit_code == 2
    assert "allow-remote" in result.output


def test_serve_cli_requires_auth_token_with_allow_remote():
    result = runner.invoke(
        app, ["serve", "--host", "0.0.0.0", "--port", "8765", "--allow-remote"]
    )

    assert result.exit_code == 2
    assert "auth-token" in result.output


def test_review_command_uses_agent_human_review_enrichment(tmp_path):
    pool_path = tmp_path / "candidate_pool.json"
    pool_path.write_text(
        json.dumps(
            {
                "schema": "uep.candidate-pool/1",
                "candidates": [
                    {
                        "candidate_id": "recommended_rejected",
                        "status": "SELECTED",
                        "selection_kind": "INFERRED",
                    },
                    {"candidate_id": "human_new_selection", "status": "UNVERIFIED"},
                ],
                "selected_highlights": [],
                "selection_status": "IN_PROGRESS",
            }
        ),
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "review",
            str(pool_path),
            "--select",
            "human_new_selection",
            "--reject",
            "recommended_rejected",
        ],
    )

    assert result.exit_code == 0
    stdout_report = json.loads(result.stdout)
    persisted_report = json.loads(pool_path.read_text(encoding="utf-8"))
    assert stdout_report == persisted_report
    by_id = {candidate["candidate_id"]: candidate for candidate in stdout_report["candidates"]}
    assert by_id["recommended_rejected"]["review_kind"] == "HUMAN_VERIFIED"
    assert by_id["recommended_rejected"]["selection_kind"] == "INFERRED"
    assert by_id["human_new_selection"]["review_kind"] == "HUMAN_VERIFIED"
    assert by_id["human_new_selection"]["selection_kind"] == "HUMAN_VERIFIED"
    highlights = stdout_report["selected_highlights"]
    assert len(highlights) == 1
    assert highlights[0]["candidate_id"] == "human_new_selection"
    assert highlights[0]["selection_kind"] == "HUMAN_VERIFIED"


def test_serve_cli_resolves_auth_token_from_environment(monkeypatch):
    calls = {}

    def fake_serve(
        host,
        port,
        runtime_root,
        allow_remote=False,
        service=None,
        auth_token=None,
        public_hosts=None,
    ):
        calls.update(auth_token=auth_token, public_hosts=public_hosts)

    monkeypatch.setenv("VIDOVO_TEST_TOKEN", "env-secret")
    monkeypatch.setattr("agent360.web_app.serve", fake_serve)
    result = runner.invoke(
        app,
        [
            "serve",
            "--host",
            "0.0.0.0",
            "--allow-remote",
            "--public-host",
            "example.test",
            "--auth-token-env",
            "VIDOVO_TEST_TOKEN",
        ],
    )

    assert result.exit_code == 0
    assert calls["auth_token"] == "env-secret"
    assert calls["public_hosts"] == ["example.test"]


def test_serve_cli_prefers_auth_token_argument_over_environment(monkeypatch):
    calls = {}

    def fake_serve(
        host,
        port,
        runtime_root,
        allow_remote=False,
        service=None,
        auth_token=None,
        public_hosts=None,
    ):
        calls.update(auth_token=auth_token)

    monkeypatch.setenv("VIDOVO_TEST_TOKEN", "env-secret")
    monkeypatch.setattr("agent360.web_app.serve", fake_serve)
    result = runner.invoke(
        app,
        [
            "serve",
            "--host",
            "0.0.0.0",
            "--allow-remote",
            "--public-host",
            "example.test",
            "--auth-token",
            "cli-secret",
            "--auth-token-env",
            "VIDOVO_TEST_TOKEN",
        ],
    )

    assert result.exit_code == 0
    assert calls["auth_token"] == "cli-secret"


def test_serve_cli_requires_public_host_for_wildcard(monkeypatch):
    result = runner.invoke(
        app,
        [
            "serve",
            "--host",
            "0.0.0.0",
            "--allow-remote",
            "--auth-token",
            "secret",
        ],
    )

    assert result.exit_code == 2
    assert "public-host" in result.output
