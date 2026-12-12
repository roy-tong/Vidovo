"""``vidovo project job`` CLI backed by the unified Vidovo ``JobService`` runtime."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

import typer

from agent360.project_interop.runtime_bridge import interop_job_from_manifest
from agent360.runtime import create_job_service, default_runtime_root
from uep.interchange.pipeline import ConversionOptions

job_app = typer.Typer(help="Durable project conversion jobs (unified JobService runtime).", no_args_is_help=True)


def _service():
    return create_job_service(default_runtime_root())


def _echo(value) -> None:
    if hasattr(value, "model_dump"):
        payload = value.model_dump(mode="json", by_alias=True)
    else:
        payload = value
    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))


def _exit(status: str, *, allow_partial: bool = False) -> None:
    if status == "PARTIAL":
        if not allow_partial:
            raise typer.Exit(code=2)
        return
    if status in ("BLOCKED", "FAILED", "INTERRUPTED"):
        raise typer.Exit(code=1)
    if status == "CANCELLED":
        raise typer.Exit(code=3)


def _project(service, manifest):
    snap = service.store.snapshot(manifest.job_id)
    revision = int(snap["revision"]) if snap else 1
    return interop_job_from_manifest(manifest, revision=revision)


@job_app.command("submit")
def submit_command(
    source: Path = typer.Argument(..., exists=True),
    target: str = typer.Option(..., "--target"),
    output: Path = typer.Option(..., "--output"),
    options_json: Optional[Path] = typer.Option(None, "--options-json", exists=True, dir_okay=False),
    wait: bool = typer.Option(False, "--wait", help="Wait for completion instead of returning a queued job."),
    allow_partial: bool = typer.Option(False, "--allow-partial", help="Return exit 0 on PARTIAL delivery."),
) -> None:
    payload = {}
    if options_json is not None:
        payload = json.loads(options_json.read_text(encoding="utf-8"))
    payload.setdefault("target_application", target)
    options = ConversionOptions.model_validate(payload)
    service = _service()
    try:
        manifest = service.submit_interop(
            str(source),
            target,
            str(output),
            options.model_dump(mode="json", by_alias=True),
            wait=wait,
        )
        projected = _project(service, manifest)
    finally:
        service.close()
    _echo(projected)
    _exit(projected.status, allow_partial=allow_partial)


@job_app.command("status")
def status_command(
    job_id: str,
    task_result: bool = typer.Option(False, "--task-result"),
    allow_partial: bool = typer.Option(False, "--allow-partial"),
) -> None:
    service = _service()
    try:
        manifest = service.get_job(job_id)
        projected = _project(service, manifest)
    except (KeyError, ValueError) as error:
        _echo({"status": "ERROR", "message": str(error)})
        raise typer.Exit(code=1)
    finally:
        service.close()
    _echo(manifest.task_result() if task_result else projected)
    _exit(projected.status, allow_partial=allow_partial)


@job_app.command("cancel")
def cancel_command(job_id: str) -> None:
    service = _service()
    try:
        manifest = service.cancel_job(job_id)
        projected = _project(service, manifest)
    except (KeyError, ValueError) as error:
        _echo({"status": "ERROR", "message": str(error)})
        raise typer.Exit(code=1)
    finally:
        service.close()
    _echo(projected)
    _exit(projected.status)


@job_app.command("recover")
def recover_command(
    job_id: str,
    action: str = typer.Option("auto", "--action", help="auto, resume, blocked or wait"),
    wait: bool = typer.Option(False, "--wait", help="Wait for recovered job completion."),
    allow_partial: bool = typer.Option(False, "--allow-partial"),
) -> None:
    service = _service()
    try:
        service.recover_job(job_id, action)
        manifest = service.get_job(job_id)
        if wait and manifest.status in ("QUEUED", "RUNNING"):
            deadline = time.monotonic() + 300.0
            while manifest.status in ("QUEUED", "RUNNING") and time.monotonic() < deadline:
                time.sleep(0.05)
                manifest = service.get_job(job_id)
        projected = _project(service, manifest)
    except (KeyError, ValueError) as error:
        _echo({"status": "ERROR", "message": str(error)})
        raise typer.Exit(code=1)
    finally:
        service.close()
    _echo(projected)
    _exit(projected.status, allow_partial=allow_partial)


@job_app.command("list")
def list_command(limit: int = typer.Option(100, min=1, max=1000)) -> None:
    service = _service()
    try:
        jobs = [_project(service, m).model_dump(mode="json", by_alias=True) for m in service.list_jobs(mode="interop", limit=limit)]
    finally:
        service.close()
    _echo(jobs)
