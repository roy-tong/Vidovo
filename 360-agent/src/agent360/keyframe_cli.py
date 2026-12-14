"""CLI for keyframe validation, autosaved edits and recovery."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from agent360.keyframe_editor import KeyframeEditor, KeyframeError, safe_area_guides, validate_plan

app = typer.Typer(help="Validate and edit shot-plan keyframes", no_args_is_help=True)


def _read(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise typer.BadParameter(str(error), param_hint="path") from error
    if not isinstance(payload, dict):
        raise typer.BadParameter("expected a JSON object", param_hint="path")
    return payload


def _write(payload: dict, output: Optional[Path]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if output is None:
        typer.echo(text, nl=False)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_name(output.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(output)


@app.command("validate")
def validate_command(
    plan: Path = typer.Argument(..., exists=True, dir_okay=False),
    aspect_ratio: str = typer.Option("16:9", "--aspect-ratio"),
) -> None:
    """Validate keyframe timing, pitch, roll, HFOV and shot-range consistency."""
    try:
        report = validate_plan(_read(plan), aspect_ratio=aspect_ratio)
    except KeyframeError as error:
        typer.echo(json.dumps({"status": "FAIL", "error": str(error)}, ensure_ascii=False, indent=2))
        raise typer.Exit(code=1) from error
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "PASS":
        raise typer.Exit(code=1)


@app.command("guides")
def guides_command(
    aspect_ratio: str = typer.Option("16:9", "--aspect-ratio"),
) -> None:
    typer.echo(json.dumps(safe_area_guides(aspect_ratio), ensure_ascii=False, indent=2))


@app.command("edit")
def edit_command(
    plan: Path = typer.Argument(..., exists=True, dir_okay=False),
    journal: Path = typer.Argument(..., dir_okay=False),
    index: int = typer.Option(..., "--index", min=0),
    yaw: Optional[float] = typer.Option(None, "--yaw"),
    pitch: Optional[float] = typer.Option(None, "--pitch"),
    roll: Optional[float] = typer.Option(None, "--roll"),
    hfov: Optional[float] = typer.Option(None, "--hfov"),
    actor: str = typer.Option("user", "--actor"),
    reason: str = typer.Option("", "--reason"),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
) -> None:
    """Apply one keyframe edit and append it to the journal."""
    updates = {}
    for field, value in (("yaw_deg", yaw), ("pitch_deg", pitch), ("roll_deg", roll), ("hfov_deg", hfov)):
        if value is not None:
            updates[field] = value
    if not updates:
        typer.echo("at least one of --yaw/--pitch/--roll/--hfov is required", err=True)
        raise typer.Exit(code=1)
    editor = KeyframeEditor(journal)
    current = editor.recover() or _read(plan)
    if editor.recover() is None:
        editor.record(current, actor=actor, reason="initial")
    try:
        updated = editor.apply(current, index, updates, actor=actor, reason=reason)
    except KeyframeError as error:
        typer.echo(json.dumps({"status": "REJECTED", "error": str(error)}, ensure_ascii=False, indent=2))
        raise typer.Exit(code=1) from error
    _write(updated, output)


@app.command("undo")
def undo_command(
    journal: Path = typer.Argument(..., exists=True, dir_okay=False),
    actor: str = typer.Option("user", "--actor"),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
) -> None:
    restored = KeyframeEditor(journal).undo(actor=actor)
    if restored is None:
        typer.echo("no previous keyframe revision", err=True)
        raise typer.Exit(code=1)
    _write(restored, output)


@app.command("redo")
def redo_command(
    journal: Path = typer.Argument(..., exists=True, dir_okay=False),
    actor: str = typer.Option("user", "--actor"),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
) -> None:
    restored = KeyframeEditor(journal).redo(actor=actor)
    if restored is None:
        typer.echo("no in-session redo available after restart", err=True)
        raise typer.Exit(code=1)
    _write(restored, output)


@app.command("recover")
def recover_command(
    journal: Path = typer.Argument(..., exists=True, dir_okay=False),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
) -> None:
    latest = KeyframeEditor(journal).recover()
    if latest is None:
        typer.echo("journal has no revisions", err=True)
        raise typer.Exit(code=1)
    _write(latest, output)
