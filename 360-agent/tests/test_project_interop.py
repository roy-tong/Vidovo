import json
from pathlib import Path

import pytest

from agent360.project_interop import (
    analyze_project,
    convert_project,
    get_project_capabilities,
    get_translation_receipt,
    inspect_project,
    parse_conversion_intent,
    review_conversion,
    validate_translation,
)

FIXTURES = Path(__file__).resolve().parent.parent.parent / "uep/fixtures/interchange"


def test_inspect_project_reports_application():
    report = inspect_project(
        FIXTURES / "projects/jianying/11.4/windows/basic_cut/draft_content.json"
    )

    assert report["detection"]["application"] == "jianying"
    assert report["capabilities"]["can_parse"] is True


def test_analyze_project_writes_canonical_json(tmp_path):
    output = tmp_path / "canonical.json"
    analysis = analyze_project(
        FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio", output
    )

    assert analysis["status"] == "ANALYZED"
    assert analysis["canonical_project_path"] == str(output)
    canonical = json.loads(output.read_text(encoding="utf-8"))
    assert canonical["schema"] == "uep.canonical-project/1"


def test_convert_project_and_read_receipt(tmp_path):
    output = tmp_path / "package"
    result = convert_project(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        "premiere",
        output,
        {"target_format": "fcp7_xml", "allow_approximate": True},
    )

    assert result["status"] == "PARTIAL"
    assert result["manifest"]["target_format"] == "fcp7_xml"
    receipt = get_translation_receipt(output)
    assert receipt["schema"] == "uep.translation-receipt/1"
    assert receipt["structural_validation"] == "PASS"


def test_validate_translation_keeps_host_unchecked(tmp_path):
    output = tmp_path / "package"
    result = convert_project(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        "premiere",
        output,
        {"target_format": "fcp7_xml", "allow_approximate": True},
    )
    generated = output / result["project_file"]

    validation = validate_translation(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        generated,
        application="fcp7-xml",
    )

    assert validation["structural"]["status"] == "PASS"
    assert validation["receipt"]["host_validation"] == "UNCHECKED"


def test_get_project_capabilities_includes_spatial_bake():
    capabilities = {
        value["application"]: value for value in get_project_capabilities()
    }

    assert capabilities["premiere"]["feature_support"]["spatial.camera"] == "BAKED"
    assert capabilities["insta360"]["feature_support"]["spatial.camera"] == "EXACT"


def test_parse_conversion_intent_chinese_names_target_and_loss_policy():
    intent = parse_conversion_intent(
        "把剪映工程转换成 Premiere 工程，允许近似",
        source_path=Path("source.draft"),
        output_directory=Path("out"),
    )

    assert intent.target_application == "premiere"
    assert intent.loss_policy.value == "allow_approximate"
    assert intent.source_path == "source.draft"
    assert intent.output_directory == "out"


def test_parse_conversion_intent_requires_convert_verb():
    with pytest.raises(ValueError, match="conversion verb"):
        parse_conversion_intent("Premiere 工程", source_path=Path("source.prproj"))


def test_review_conversion_surfaces_unchecked_gates(tmp_path):
    output = tmp_path / "package"
    result = convert_project(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        "premiere",
        output,
        {"target_format": "fcp7_xml", "allow_approximate": True},
    )

    review = review_conversion(result)

    assert review.status == "PARTIAL"
    assert review.gates["host_validation"] == "UNCHECKED"
    assert review.next_actions


def test_mcp_server_registers_interop_tools():
    from agent360 import mcp_server

    for name in (
        "inspect_project",
        "analyze_project",
        "get_project_capabilities",
        "convert_project",
        "validate_translation",
        "readback_interop_project",
        "diff_projects",
        "get_translation_receipt",
    ):
        assert hasattr(mcp_server, name)


def test_vidovo_project_cli_is_registered():
    from typer.testing import CliRunner

    from agent360.cli import app

    runner = CliRunner()
    version = runner.invoke(app, ["project", "version"])
    inspect = runner.invoke(
        app,
        [
            "project",
            "inspect",
            str(FIXTURES / "projects/jianying/11.4/windows/basic_cut/draft_content.json"),
        ],
    )

    assert version.exit_code == 0
    assert version.stdout.strip() == "1.0.0"
    assert inspect.exit_code == 0
    assert json.loads(inspect.stdout)["detection"]["application"] == "jianying"


def test_interop_job_submit_wait_persists_result_and_receipt(tmp_path):
    from agent360.project_interop.jobs import InteropJobRunner, InteropJobStore
    from uep.interchange.pipeline import ConversionOptions

    store = InteropJobStore(tmp_path / "runtime")
    job = InteropJobRunner(store).submit(
        str(FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"),
        "premiere",
        str(tmp_path / "package"),
        ConversionOptions(
            target_application="premiere",
            target_format="fcp7_xml",
            allow_approximate=True,
        ),
        wait=True,
    )

    assert job.status in ("DELIVERED", "PARTIAL")
    assert job.result_path is not None and Path(job.result_path).is_file()
    assert job.receipt_path is not None and Path(job.receipt_path).is_file()
    assert store.get(job.job_id).status == job.status
    assert job.task_result()["schema"] == "uep.interop-job-result/1"


def test_interop_job_cancel_queued(tmp_path):
    from agent360.project_interop.jobs import InteropJobRunner, InteropJobStore
    from uep.interchange.pipeline import ConversionOptions

    store = InteropJobStore(tmp_path / "runtime")
    job = store.create(
        str(FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio"),
        "otio",
        str(tmp_path / "package"),
        ConversionOptions(target_application="otio"),
    )

    cancelled = InteropJobRunner(store).cancel(job.job_id)

    assert cancelled.status == "CANCELLED"
    assert cancelled.cancel_requested is True


def test_interop_job_recover_interrupted(tmp_path):
    from agent360.project_interop.jobs import InteropJobStore
    from uep.interchange.pipeline import ConversionOptions

    store = InteropJobStore(tmp_path / "runtime")
    job = store.create(
        str(FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio"),
        "otio",
        str(tmp_path / "package"),
        ConversionOptions(target_application="otio"),
    )
    store.update(job.job_id, status="RUNNING", runner_pid=999_999_999, stage="compile")

    recovered = store.recover_interrupted()

    assert recovered
    assert store.get(job.job_id).status == "INTERRUPTED"


def test_interop_job_cli_submit_wait(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from agent360.cli import app

    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(tmp_path / "runtime"))
    runner = CliRunner()
    # Write the options file first, then invoke the command.
    options_path = tmp_path / "options.json"
    options_path.write_text(
        json.dumps({"target_format": "fcp7_xml", "allow_approximate": True}),
        encoding="utf-8",
    )
    result = runner.invoke(
        app,
        [
            "project",
            "job",
            "submit",
            str(FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"),
            "--target",
            "premiere",
            "--output",
            str(tmp_path / "package"),
            "--options-json",
            str(options_path),
            "--wait",
        ],
    )

    assert result.exit_code in (0, 2), result.stdout
    payload = json.loads(result.stdout)
    assert payload["schema"] == "uep.interop-job/1"
    assert payload["status"] in ("DELIVERED", "PARTIAL")


def test_project_conversion_job_mcp_tools_are_registered():
    from agent360 import mcp_server

    for name in (
        "submit_project_conversion",
        "get_project_conversion",
        "cancel_project_conversion",
        "recover_project_conversion",
        "list_project_conversions",
        "get_project_conversion_receipt",
    ):
        assert hasattr(mcp_server, name)

    # New capabilities are exposed via workflows and optional parameters on existing MCP tools
    # to stay within the OVO family <=30 MCP tool budget.
    from agent360.project_interop import workflows

    for wf in ("relink_media", "resolve_translation_conflicts", "merge_projects", "rea_diff_files"):
        assert hasattr(workflows, wf)


def test_vidovo_cli_does_not_mutate_uep_project_app():
    from typer.testing import CliRunner

    from agent360.cli import app as vidovo_app
    from uep.cli import app as uep_app

    runner = CliRunner()
    vidovo_help = runner.invoke(vidovo_app, ["project", "--help"])
    uep_help = runner.invoke(uep_app, ["project", "--help"])
    assert vidovo_help.exit_code == 0
    assert uep_help.exit_code == 0
    assert "job" in vidovo_help.stdout
    assert "job" not in uep_help.stdout
    assert "rea" in uep_help.stdout
    assert "merge" in uep_help.stdout


def test_parse_conversion_intent_word_boundaries_avoid_false_positives():
    intent = parse_conversion_intent(
        "convert jianying project to resolve with approximate",
        source_path=Path("draft_content.json"),
    )
    assert intent.target_application == "resolve"
    assert intent.loss_policy.value == "allow_approximate"

    fcpxml = parse_conversion_intent(
        "convert premiere to fcpxml",
        source_path=Path("a.prproj"),
    )
    assert fcpxml.target_application == "final-cut"

    no_spurious_version = parse_conversion_intent(
        "convert FCP7 to premiere 26.3",
        source_path=Path("a.xml"),
    )
    assert no_spurious_version.target_application == "premiere"
    assert no_spurious_version.target_version == "26.3"


def test_interop_job_recover_supersedes_interrupted_job(tmp_path):
    from agent360.project_interop.jobs import InteropJobRunner, InteropJobStore
    from uep.interchange.pipeline import ConversionOptions

    store = InteropJobStore(tmp_path / "runtime")
    job = store.create(
        str(FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio"),
        "otio",
        str(tmp_path / "package"),
        ConversionOptions(target_application="otio"),
    )
    store.update(job.job_id, status="INTERRUPTED", stage="interrupted")

    resumed = InteropJobRunner(store).recover(job.job_id, "auto", wait=True)
    old = store.get(job.job_id)

    assert resumed.job_id != job.job_id
    assert resumed.status in ("DELIVERED", "PARTIAL")
    assert old.status == "BLOCKED"
    assert old.recovered_job_id == resumed.job_id


def test_interop_job_cli_partial_exit_code_and_unknown_job_error(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from agent360.cli import app

    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(tmp_path / "runtime"))
    runner = CliRunner()
    options_path = tmp_path / "options.json"
    options_path.write_text(
        json.dumps({"target_format": "fcp7_xml", "allow_approximate": True}),
        encoding="utf-8",
    )
    partial = runner.invoke(
        app,
        [
            "project",
            "job",
            "submit",
            str(FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"),
            "--target",
            "premiere",
            "--output",
            str(tmp_path / "pkg1"),
            "--options-json",
            str(options_path),
            "--wait",
        ],
    )
    assert partial.exit_code == 2, partial.stdout

    allowed = runner.invoke(
        app,
        [
            "project",
            "job",
            "submit",
            str(FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"),
            "--target",
            "premiere",
            "--output",
            str(tmp_path / "pkg2"),
            "--options-json",
            str(options_path),
            "--wait",
            "--allow-partial",
        ],
    )
    assert allowed.exit_code == 0, allowed.stdout

    missing = runner.invoke(app, ["project", "job", "status", "interop_nonexistent"])
    assert missing.exit_code == 1
    assert json.loads(missing.stdout)["status"] == "ERROR"


def test_interop_jobs_run_on_unified_job_service_and_vidovo_job_cli(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from agent360.cli import app
    from agent360.runtime import create_job_service

    runtime_dir = tmp_path / "runtime"
    monkeypatch.setenv("AGENT360_RUNTIME_DIR", str(runtime_dir))
    runner = CliRunner()
    options_path = tmp_path / "opts.json"
    options_path.write_text(
        json.dumps({"target_format": "otio_json", "allow_approximate": True}),
        encoding="utf-8",
    )
    submit = runner.invoke(
        app,
        [
            "project",
            "job",
            "submit",
            str(FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio"),
            "--target",
            "resolve",
            "--output",
            str(tmp_path / "out_pkg"),
            "--options-json",
            str(options_path),
            "--wait",
            "--allow-partial",
        ],
    )
    assert submit.exit_code == 0, submit.stdout
    submitted = json.loads(submit.stdout)
    job_id = submitted["job_id"]
    assert submitted["schema"] == "uep.interop-job/1"

    # The exact same job_id must exist in JobService + jobs.sqlite3 and work with `vidovo job`.
    assert (runtime_dir / "jobs.sqlite3").is_file()
    service = create_job_service(runtime_dir)
    try:
        manifest = service.get_job(job_id)
        assert manifest.mode == "interop"
        assert manifest.status in ("DELIVERED", "PARTIAL")
        assert service.store.snapshot(job_id) is not None
    finally:
        service.close()

    vidovo_job = runner.invoke(app, ["job", job_id, "--task-result"])
    assert vidovo_job.exit_code == 0, vidovo_job.stdout
    tr = json.loads(vidovo_job.stdout)
    assert tr["schema"] == "ovo.task-result/1"
    assert tr["task_id"] == job_id
