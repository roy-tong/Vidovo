"""CLI for the IPD research repository and evidence gates."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from pydantic import ValidationError

from agent360.ipd.metrics import market_model
from agent360.ipd.repository import (
    build_gate_report,
    build_status,
    build_trace_report,
    load_repository,
    validate_repository,
)

DEFAULT_REPOSITORY = Path("docs/ipd/repository.json")


def _emit(payload: dict) -> None:
    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))


def _error(message: str, **context: object) -> dict:
    return {"schema": "vidovo.ipd-error/1", "error": message, **context}


def _load(path: Path):
    try:
        return load_repository(path)
    except FileNotFoundError:
        _emit(_error("repository not found", path=str(path)))
    except json.JSONDecodeError as error:
        _emit(_error(f"repository is not valid JSON: {error}", path=str(path)))
    except ValidationError as error:
        _emit(
            _error(
                "repository does not match vidovo.ipd-repository/1",
                path=str(path),
                validation_errors=error.errors(include_url=False),
            )
        )
    except OSError as error:
        _emit(_error(f"cannot read repository: {error}", path=str(path)))
    raise typer.Exit(code=1)


def _gate_exit_code(status: str) -> int:
    if status == "PASSED":
        return 0
    if status in {"READY_FOR_REVIEW", "HELD"}:
        return 2
    return 1


def build_ipd_app() -> typer.Typer:
    ipd_app = typer.Typer(
        help="IPD research repository, evidence gates, traceability and market model.",
        no_args_is_help=True,
    )

    @ipd_app.command("status")
    def status_command(
        repo: Path = typer.Option(DEFAULT_REPOSITORY, "--repo", "-r", help="IPD repository JSON."),
    ) -> None:
        """Show evidence counts, gate status and the next blocked gate."""
        _emit(build_status(_load(repo)))

    @ipd_app.command("validate")
    def validate_command(
        repo: Path = typer.Option(DEFAULT_REPOSITORY, "--repo", "-r", help="IPD repository JSON."),
    ) -> None:
        """Validate references, evidence rules and gate-decision consistency."""
        report = validate_repository(_load(repo))
        _emit(report)
        raise typer.Exit(code=0 if report["valid"] else 1)

    @ipd_app.command("gate")
    def gate_command(
        gate_id: Optional[str] = typer.Argument(None, help="Gate ID, e.g. G0. Omit for all gates."),
        repo: Path = typer.Option(DEFAULT_REPOSITORY, "--repo", "-r", help="IPD repository JSON."),
    ) -> None:
        """Evaluate a gate without allowing a GO decision to override missing evidence."""
        report = build_gate_report(_load(repo))
        if gate_id is None:
            _emit(report)
            raise typer.Exit(code=0 if report["all_passed"] else 1)
        row = next((gate for gate in report["gates"] if gate["gate_id"] == gate_id), None)
        if row is None:
            _emit(_error("gate not found", gate_id=gate_id))
            raise typer.Exit(code=1)
        _emit(row)
        raise typer.Exit(code=_gate_exit_code(row["status"]))

    @ipd_app.command("trace")
    def trace_command(
        repo: Path = typer.Option(DEFAULT_REPOSITORY, "--repo", "-r", help="IPD repository JSON."),
    ) -> None:
        """Check opportunity -> need -> capability -> work order -> evidence coverage."""
        report = build_trace_report(_load(repo))
        _emit(report)
        raise typer.Exit(code=0 if report["valid"] else 1)

    @ipd_app.command("model")
    def model_command(
        input_path: Path = typer.Argument(..., exists=True, dir_okay=False, help="Market model JSON."),
    ) -> None:
        """Calculate bottom-up TAM/SAM/SOM from explicit segment assumptions."""
        try:
            payload = json.loads(input_path.read_text(encoding="utf-8"))
            result = market_model(
                payload["segments"],
                currency=payload.get("currency", "USD"),
            )
        except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError) as error:
            _emit(_error(f"invalid market model: {error}", path=str(input_path)))
            raise typer.Exit(code=1)
        _emit(result)

    return ipd_app


__all__ = ["build_ipd_app"]
