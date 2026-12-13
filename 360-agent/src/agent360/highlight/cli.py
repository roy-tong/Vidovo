"""CLI for the panoramic highlight engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from agent360.highlight.contracts import (
    CameraPath,
    EventCandidate,
    HighlightDocument,
    ShotDesign,
    ViewpointSpec,
)
from agent360.highlight.critic import apply_rework, critique_sequence
from agent360.highlight.editing import plan_edit
from agent360.highlight.engine import (
    build_highlight_document,
    synthetic_demo_document,
)
from agent360.highlight.integration import document_from_job
from agent360.highlight.metrics import ReferenceEvent, benchmark_scaffold, evaluate_document
from agent360.highlight.review import write_highlight_review
from agent360.highlight.taxonomy import (
    EDIT_GOALS,
    HIGHLIGHT_CATEGORIES,
    SCENE_PROFILES,
)
from agent360.runtime import create_job_service, default_runtime_root
from agent360.spatial.graph import SpatialGraph

app = typer.Typer(help="Panoramic highlight engine: events, viewpoints, directing, editing and critic.")


def _read_json(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise typer.BadParameter(str(error), param_hint=str(path)) from error
    if not isinstance(payload, dict):
        raise typer.BadParameter("expected a JSON object", param_hint=str(path))
    return payload


def _signals_from_payload(payload: dict | list) -> list[dict]:
    if isinstance(payload, list):
        return payload
    for key in ("candidates", "signals"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
    raise typer.BadParameter("signals JSON must be a list or an object with candidates/signals")


def _write_document(document: HighlightDocument, output: Optional[Path]) -> None:
    payload = document.model_dump(mode="json", by_alias=True)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@app.command("schema")
def schema_command(kind: str = typer.Argument("document")) -> None:
    """Print a JSON Schema for one highlight-engine contract."""
    models = {
        "document": HighlightDocument,
        "event": EventCandidate,
        "viewpoint": ViewpointSpec,
        "camera-path": CameraPath,
        "shot": ShotDesign,
    }
    if kind not in models:
        raise typer.BadParameter(
            "expected " + ", ".join(sorted(models)),
            param_hint="kind",
        )
    typer.echo(json.dumps(models[kind].model_json_schema(), ensure_ascii=False, indent=2))


@app.command("discover")
def discover_command(
    graph: Path = typer.Argument(..., exists=True, dir_okay=False),
    signals: Path = typer.Argument(..., exists=True, dir_okay=False),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
    source_duration_ns: Optional[int] = typer.Option(None, "--source-duration-ns", min=1),
    aspect_ratio: str = typer.Option("16:9", "--aspect-ratio"),
    scene: Optional[str] = typer.Option(None, "--scene"),
    goal: list[str] = typer.Option([], "--goal", help="Repeatable highlight category."),
    edit_goal: str = typer.Option("balanced", "--edit-goal"),
    target_duration_seconds: Optional[int] = typer.Option(None, "--target-duration-seconds", min=1),
    max_shots: Optional[int] = typer.Option(None, "--max-shots", min=1),
    source_width: Optional[int] = typer.Option(None, "--source-width", min=1),
    source_height: Optional[int] = typer.Option(None, "--source-height", min=1),
) -> None:
    """Discover events and plan highlight shots from a spatial graph and signal pool."""
    if aspect_ratio not in ("16:9", "9:16"):
        raise typer.BadParameter("expected 16:9 or 9:16", param_hint="--aspect-ratio")
    if scene is not None and scene not in SCENE_PROFILES:
        raise typer.BadParameter(
            "expected " + ", ".join(SCENE_PROFILES),
            param_hint="--scene",
        )
    if edit_goal not in EDIT_GOALS:
        raise typer.BadParameter("expected " + ", ".join(EDIT_GOALS), param_hint="--edit-goal")
    for category in goal:
        if category not in HIGHLIGHT_CATEGORIES:
            raise typer.BadParameter(
                "expected " + ", ".join(HIGHLIGHT_CATEGORIES),
                param_hint="--goal",
            )
    try:
        graph_model = SpatialGraph.model_validate(_read_json(graph))
        signal_payload = json.loads(signals.read_text(encoding="utf-8"))
        signal_list = _signals_from_payload(signal_payload)
    except (ValueError, OSError, json.JSONDecodeError) as error:
        raise typer.BadParameter(str(error)) from error
    dimensions = (
        (source_width, source_height)
        if source_width is not None and source_height is not None
        else None
    )
    document = build_highlight_document(
        graph_model,
        signal_list,
        source_duration_ns=source_duration_ns,
        source_dimensions=dimensions,
        aspect_ratio=aspect_ratio,
        scene_profile=scene,  # type: ignore[arg-type]
        goal_categories=tuple(goal),  # type: ignore[arg-type]
        edit_goal=edit_goal,  # type: ignore[arg-type]
        target_duration_ns=(
            target_duration_seconds * 1_000_000_000
            if target_duration_seconds is not None
            else None
        ),
        max_shots=max_shots,
    )
    _write_document(document, output)


@app.command("critique")
def critique_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
) -> None:
    """Re-run the critic over an existing document and report unresolved shots."""
    try:
        model = HighlightDocument.model_validate_json(document.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise typer.BadParameter(str(error), param_hint="document") from error
    critic = critique_sequence(
        [shot for shot in model.shots if shot.status in ("SELECTED", "CANDIDATE")],
        model.edit_plan,
        events=model.events,
    )
    updated = model.model_copy(
        update={
            "critic": critic,
            "status": "PARTIAL" if critic.status == "FAIL" else model.status,
        }
    )
    _write_document(updated, output)


@app.command("rework")
def rework_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
) -> None:
    """Apply one bounded rework round: swap failed shots for acceptable candidates."""
    try:
        model = HighlightDocument.model_validate_json(document.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise typer.BadParameter(str(error), param_hint="document") from error
    critic = critique_sequence(
        [shot for shot in model.shots if shot.status in ("SELECTED", "CANDIDATE")],
        model.edit_plan,
        events=model.events,
    )
    shots, critic, receipts = apply_rework(model.shots, critic)
    edit_plan = plan_edit(
        model.highlights,
        shots,
        model.events,
        target_duration_ns=model.target_duration_ns,
        edit_goal=model.edit_goal,
    )
    selected_ids = {cut.shot_id for cut in edit_plan.cuts}
    shots = [
        shot.model_copy(
            update={
                "status": (
                    "SELECTED"
                    if shot.shot_id in selected_ids
                    else "CANDIDATE"
                    if shot.status == "SELECTED"
                    else shot.status
                )
            }
        )
        for shot in shots
    ]
    updated = model.model_copy(
        update={
            "shots": shots,
            "critic": critic.model_copy(update={"rework_receipts": receipts}),
            "edit_plan": edit_plan,
            "status": "PARTIAL" if critic.status == "FAIL" else model.status,
        }
    )
    _write_document(updated, output)


@app.command("review")
def review_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    select: list[str] = typer.Option([], "--select"),
    reject: list[str] = typer.Option([], "--reject"),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
) -> None:
    """Record human selection decisions on a planning document."""
    try:
        model = HighlightDocument.model_validate_json(document.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise typer.BadParameter(str(error), param_hint="document") from error
    select_ids = set(select)
    reject_ids = set(reject)
    if select_ids & reject_ids:
        raise typer.BadParameter("a highlight cannot be both selected and rejected")
    known = {highlight.highlight_id for highlight in model.highlights}
    unknown = (select_ids | reject_ids) - known
    if unknown:
        raise typer.BadParameter("unknown highlight IDs: " + ", ".join(sorted(unknown)))
    highlights = [
        highlight.model_copy(
            update={
                "selection": (
                    "selected"
                    if highlight.highlight_id in select_ids
                    else "rejected"
                    if highlight.highlight_id in reject_ids
                    else highlight.selection
                )
            }
        )
        for highlight in model.highlights
    ]
    updated = model.model_copy(update={"highlights": highlights})
    _write_document(updated, output)


@app.command("from-job")
def from_job_command(
    job_id: str = typer.Argument(...),
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
) -> None:
    """Build a highlight document from a completed edit job's pool and spatial graph."""
    try:
        job = create_job_service(default_runtime_root()).get_job(job_id)
        document = document_from_job(job)
    except (ValueError, KeyError, OSError) as error:
        raise typer.BadParameter(str(error), param_hint="job_id") from error
    _write_document(document, output)


@app.command("demo")
def demo_command(
    output: Optional[Path] = typer.Option(None, "--output", dir_okay=False),
) -> None:
    """Write a deterministic synthetic demo document without video or network access."""
    _write_document(synthetic_demo_document(), output)


@app.command("report")
def report_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    output: Path = typer.Option(..., "--output", dir_okay=False),
) -> None:
    """Write a static HTML review report plus a JSON sidecar."""
    try:
        model = HighlightDocument.model_validate_json(document.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise typer.BadParameter(str(error), param_hint="document") from error
    path = write_highlight_review(model, output)
    typer.echo(
        json.dumps(
            {
                "report": str(path),
                "sidecar": str(path.with_suffix(path.suffix + ".json")),
                "events": len(model.events),
                "shots": len(model.shots),
                "critic_status": model.critic.status,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@app.command("metrics")
def metrics_command(
    document: Path = typer.Argument(..., exists=True, dir_okay=False),
    references: Path = typer.Argument(..., exists=True, dir_okay=False),
    source_kind: str = typer.Option("SYNTHETIC_FIXTURE", "--source-kind"),
) -> None:
    """Score Candidate Recall, Selected Precision, temporal IoU and shot quality."""
    if source_kind not in ("SYNTHETIC_FIXTURE", "REAL_WORLD_GOLD"):
        raise typer.BadParameter(
            "expected SYNTHETIC_FIXTURE or REAL_WORLD_GOLD",
            param_hint="--source-kind",
        )
    try:
        model = HighlightDocument.model_validate_json(document.read_text(encoding="utf-8"))
        payload = json.loads(references.read_text(encoding="utf-8"))
    except (ValueError, OSError, json.JSONDecodeError) as error:
        raise typer.BadParameter(str(error)) from error
    items = payload.get("events") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise typer.BadParameter("references must be a list or an object with events")
    try:
        reference_events = [ReferenceEvent.model_validate(item) for item in items]
    except ValueError as error:
        raise typer.BadParameter(str(error), param_hint="references") from error
    report = evaluate_document(model, reference_events, source_kind=source_kind)
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))


@app.command("benchmark-scaffold")
def benchmark_scaffold_command(
    dataset: str = typer.Argument(...),
    output: Path = typer.Option(..., "--output", dir_okay=False),
) -> None:
    """Write an explicitly empty D-S01..D-S06 reference scaffold."""
    try:
        scaffold = benchmark_scaffold(dataset)
    except ValueError as error:
        raise typer.BadParameter(str(error), param_hint="dataset") from error
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(scaffold, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    typer.echo(json.dumps({"output": str(output), "dataset": dataset}, ensure_ascii=False))


@app.command("capabilities")
def capabilities_command() -> None:
    typer.echo(
        json.dumps(
            {
                "event_understanding": "MULTIMODAL_HEURISTIC",
                "highlight_evaluation": "SEPARATE_EVENT_AND_SHOT_SCORES",
                "viewpoint_planning": "SPHERICAL_TOP_K_WITH_FOV_IFOV",
                "camera_directing": "STATIC_FOLLOW_REVEAL_LEAD_ZOOM",
                "highlight_editing": "SCENE_AWARE_DURATION_AND_DIVERSITY",
                "quality_critic": "OBJECTIVE_REWORK_ROUTING",
                "real_gold_set": "UNCHECKED",
                "editorial_acceptance": "UNCHECKED",
            },
            indent=2,
        )
    )
