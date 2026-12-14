"""CLI surface for the shared business operations and preference receipts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from agent360 import business_api
from agent360.preferences import (
    PreferenceError,
    load_preferences,
    record_confirmation,
    require_confirmation,
    set_task_overrides,
    update_long_term,
)

app = typer.Typer(help="Business-level highlight and delivery operations", no_args_is_help=True)
preferences_app = typer.Typer(help="Long-term preferences and per-task confirmations", no_args_is_help=True)
app.add_typer(preferences_app, name="preferences")


def _echo(payload: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    typer.echo(f"{payload.get('operation')}: {payload.get('status')}")
    receipt = payload.get("receipt")
    if isinstance(receipt, dict):
        typer.echo(json.dumps(receipt, ensure_ascii=False, indent=2))


def _run(operation, as_json: bool, **kwargs) -> None:
    try:
        payload = operation(**kwargs)
    except (business_api.BusinessError, PreferenceError, ValueError, OSError) as error:
        typer.echo(json.dumps({"schema": business_api.RESULT_SCHEMA, "status": "REJECTED", "error": str(error)}, ensure_ascii=False, indent=2))
        raise typer.Exit(code=1) from error
    _echo(payload, as_json)
    if payload.get("status") in {"BLOCKED", "REJECTED"}:
        raise typer.Exit(code=1)


@app.command("discover")
def discover_command(
    graph: Path = typer.Argument(..., exists=True, dir_okay=False),
    signals: Path = typer.Argument(..., exists=True, dir_okay=False),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
    scene: Optional[str] = typer.Option(None, "--scene"),
    goal: list[str] = typer.Option([], "--goal"),
    edit_goal: str = typer.Option("balanced", "--edit-goal"),
    target_duration_seconds: Optional[int] = typer.Option(None, "--target-duration-seconds", min=1),
    aspect_ratio: str = typer.Option("16:9", "--aspect-ratio"),
    source_duration_ns: Optional[int] = typer.Option(None, "--source-duration-ns", min=1),
    max_shots: Optional[int] = typer.Option(None, "--max-shots", min=1),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Discover highlights and return the shared business receipt."""
    _run(
        business_api.discover_highlights,
        as_json,
        graph_path=graph,
        signals_path=signals,
        output=output,
        scene_profile=scene,
        goal_categories=goal,
        edit_goal=edit_goal,
        target_duration_ns=(
            target_duration_seconds * 1_000_000_000
            if target_duration_seconds is not None
            else None
        ),
        aspect_ratio=aspect_ratio,
        source_duration_ns=source_duration_ns,
        max_shots=max_shots,
    )


@app.command("review")
def review_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    select: list[str] = typer.Option([], "--select", "--accept"),
    reject: list[str] = typer.Option([], "--reject"),
    reject_reason: list[str] = typer.Option([], "--reject-reason"),
    preferred_shot: list[str] = typer.Option(
        [], "--preferred-shot", help="Repeatable HIGHLIGHT_ID=SHOT_ID planning preference."
    ),
    reviewer: str = typer.Option("unknown", "--reviewer"),
    note: str = typer.Option("", "--note"),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Record selection decisions with the same contract used by MCP hosts."""
    decisions = {highlight_id: "selected" for highlight_id in select}
    decisions.update({highlight_id: "rejected" for highlight_id in reject})
    overlap = set(select) & set(reject)
    if overlap:
        typer.echo("a highlight cannot be both selected and rejected", err=True)
        raise typer.Exit(code=1)
    reasons: dict[str, str] = {}
    for item in reject_reason:
        if "=" not in item:
            typer.echo("expected HIGHLIGHT_ID=REASON", err=True)
            raise typer.Exit(code=1)
        highlight_id, reason = item.split("=", 1)
        reasons[highlight_id.strip()] = reason.strip()
    preferred: dict[str, str] = {}
    for item in preferred_shot:
        if "=" not in item:
            typer.echo("expected HIGHLIGHT_ID=SHOT_ID", err=True)
            raise typer.Exit(code=1)
        highlight_id, shot_id = item.split("=", 1)
        preferred[highlight_id.strip()] = shot_id.strip()
    _run(
        business_api.review_highlights,
        as_json,
        document_path=document,
        decisions=decisions,
        reasons=reasons,
        preferred_shots=preferred,
        reviewer=reviewer,
        note=note,
        output=output,
    )


@app.command("correct")
def correct_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    corrections: Path = typer.Argument(..., exists=True, dir_okay=False),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Apply event-range, viewpoint or selection corrections."""
    try:
        payload = json.loads(corrections.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    items = payload.get("corrections") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        typer.echo("corrections JSON must be a list or an object with corrections", err=True)
        raise typer.Exit(code=1)
    _run(
        business_api.correct_highlights,
        as_json,
        document_path=document,
        corrections=items,
        output=output,
    )


@app.command("viewpoints")
def viewpoints_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    event_id: Optional[str] = typer.Option(None, "--event"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _run(
        business_api.plan_viewpoints,
        as_json,
        document_path=document,
        event_id=event_id,
    )


@app.command("direct")
def direct_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    highlight_id: str = typer.Argument(...),
    scheme: Optional[str] = typer.Option(None, "--scheme"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _run(
        business_api.direct_shot,
        as_json,
        document_path=document,
        highlight_id=highlight_id,
        scheme=scheme,
    )


@app.command("edit")
def edit_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    edit_goal: Optional[str] = typer.Option(None, "--edit-goal"),
    target_duration_seconds: Optional[int] = typer.Option(None, "--target-duration-seconds", min=1),
    max_shots: Optional[int] = typer.Option(None, "--max-shots", min=1),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _run(
        business_api.build_edit_sequence,
        as_json,
        document_path=document,
        edit_goal=edit_goal,
        target_duration_seconds=target_duration_seconds,
        max_shots=max_shots,
        output=output,
    )


@app.command("render")
def render_command(
    source_directory: Path = typer.Argument(..., exists=True, file_okay=False),
    task: str = typer.Argument(...),
    preferences: Optional[str] = typer.Option(None, "--preferences", help="JSON object string."),
    output: Optional[str] = typer.Option(None, "--output", help="JSON object string."),
    task_id: Optional[str] = typer.Option(None, "--task-id"),
    confirm_action: Optional[str] = typer.Option(
        None, "--confirm-action", help="External action that needs a recorded approval."
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    def _parse_object(value: Optional[str]) -> Optional[dict]:
        if value is None:
            return None
        try:
            payload = json.loads(value)
        except json.JSONDecodeError as error:
            raise typer.BadParameter(str(error)) from error
        if not isinstance(payload, dict):
            raise typer.BadParameter("expected a JSON object")
        return payload

    _run(
        business_api.render_video,
        as_json,
        source_directory=source_directory,
        task=task,
        preferences=_parse_object(preferences),
        output=_parse_object(output),
        task_id=task_id,
        confirmation_action=confirm_action,
    )


@app.command("review-output")
def review_output_command(
    job_id: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _run(business_api.review_output, as_json, job_id=job_id)


@preferences_app.command("show")
def preferences_show(
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _echo({"operation": "preferences_show", "status": "OK", "receipt": load_preferences()}, as_json)


@preferences_app.command("set")
def preferences_set(
    key: str = typer.Argument(...),
    value: str = typer.Argument(...),
    owner: str = typer.Option("unknown", "--owner"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        parsed = value
    _run(
        lambda **kwargs: {
            "operation": "preferences_set",
            "status": "OK",
            "receipt": update_long_term(**kwargs),
        },
        as_json,
        changes={key: parsed},
        owner=owner,
    )


@preferences_app.command("task")
def preferences_task(
    task_id: str = typer.Argument(...),
    key: str = typer.Argument(...),
    value: str = typer.Argument(...),
    owner: str = typer.Option("unknown", "--owner"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        parsed = value
    _run(
        lambda **kwargs: {
            "operation": "preferences_task",
            "status": "OK",
            "receipt": set_task_overrides(**kwargs),
        },
        as_json,
        task_id=task_id,
        overrides={key: parsed},
        owner=owner,
    )


@preferences_app.command("confirm")
def preferences_confirm(
    task_id: str = typer.Argument(...),
    action: str = typer.Argument(...),
    approve: bool = typer.Option(False, "--approve/--deny"),
    owner: str = typer.Option("unknown", "--owner"),
    note: str = typer.Option("", "--note"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _run(
        lambda **kwargs: {
            "operation": "preferences_confirm",
            "status": "OK",
            "receipt": record_confirmation(**kwargs),
        },
        as_json,
        task_id=task_id,
        action=action,
        approved=approve,
        owner=owner,
        note=note,
    )


@preferences_app.command("check")
def preferences_check(
    task_id: str = typer.Argument(...),
    action: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    _echo(
        {
            "operation": "preferences_check",
            "status": "OK",
            "receipt": require_confirmation(task_id, action),
        },
        as_json,
    )
