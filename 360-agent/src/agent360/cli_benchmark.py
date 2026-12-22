"""Benchmark CLI commands registered onto the main Vidovo Typer app."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Optional

import typer

from agent360 import __version__
from uep.diagnostics import benchmark_stream


def register_benchmark_cli_commands(app: typer.Typer, job_service_factory: Callable) -> None:
    @app.command("benchmark-run")
    def benchmark_run_command(
        job_id: str,
        version_label: str = typer.Option(__version__, "--version-label"),
    ) -> None:
        """Read candidate and rendered-shot records for one completed edit source."""
        from agent360.editorial_benchmark import method_run_from_job

        try:
            run = method_run_from_job(job_service_factory().get_job(job_id), version_label)
        except (KeyError, ValueError, OSError) as exc:
            raise typer.BadParameter(str(exc), param_hint="job_id") from exc
        typer.echo(run.model_dump_json(indent=2))


    @app.command("benchmark-review")
    def benchmark_review_command(
        manifest: Path = typer.Argument(..., exists=True, dir_okay=False),
        require_pass: bool = typer.Option(False, "--require-pass"),
        previous_report: Optional[Path] = typer.Option(None, "--previous-report", exists=True, dir_okay=False),
        markdown: Optional[Path] = typer.Option(None, "--markdown", dir_okay=False, help="Write standardized Markdown review report."),
    ) -> None:
        """Score frozen cases, baseline results and independent human review evidence."""
        from agent360.editorial_benchmark import (
            BenchmarkInput,
            evaluate_editorial_benchmark,
            render_benchmark_markdown_report,
        )

        try:
            document = BenchmarkInput.model_validate_json(manifest.read_text(encoding="utf-8"))
            prior = json.loads(previous_report.read_text(encoding="utf-8")) if previous_report else None
            if previous_report and not isinstance(prior, dict):
                raise ValueError("previous report must be a JSON object")
            report = evaluate_editorial_benchmark(document, prior)
            if markdown is not None:
                markdown.parent.mkdir(parents=True, exist_ok=True)
                markdown.write_text(render_benchmark_markdown_report(report), encoding="utf-8")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise typer.BadParameter(str(exc)) from exc
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        if report["status"] == "FAIL" or (require_pass and report["status"] != "PASS"):
            raise typer.Exit(1)


    @app.command("benchmark-init-pilot")
    def benchmark_init_pilot_command(
        output: Path = typer.Argument(..., dir_okay=False),
        dataset_version: str = typer.Option("pilot-v1-scaffold", "--dataset-version"),
    ) -> None:
        """Write the 56-case Pilot Benchmark scaffold (7 scenes x 8 cases) with shot rubric slots."""
        from agent360.editorial_benchmark import build_pilot_benchmark_scaffold

        scaffold = build_pilot_benchmark_scaffold(dataset_version=dataset_version)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(scaffold, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        typer.echo(json.dumps({"output": str(output), "cases": len(scaffold["cases"])}, ensure_ascii=False))


    @app.command("benchmark")
    def benchmark_command(
        source: Path = typer.Argument(..., exists=True),
        output: Path = typer.Argument(...),
        fps: int = typer.Option(30, min=1),
        width: int = typer.Option(1920, min=2),
        height: int = typer.Option(1080, min=2),
    ) -> None:
        report = benchmark_stream(source, output, width, height, fps)
        typer.echo(json.dumps(report, indent=2, ensure_ascii=False))
        if report["quality"]["status"] == "FAIL":
            raise typer.Exit(code=1)

