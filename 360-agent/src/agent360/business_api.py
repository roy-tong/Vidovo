"""Business-level operations shared by the CLI, MCP host and Agent skill.

Every operation returns the same ``org.ovolab.vidovo.business-result/1``
envelope. A result is a planning or delivery receipt, never editorial
acceptance: real Gold Sets, NLE hosts and user review remain separate gates.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from agent360.highlight.contracts import HighlightDocument
from agent360.highlight.corrections import apply_corrections
from agent360.highlight.editing import plan_edit
from agent360.highlight.engine import build_highlight_document
from agent360.jobs import OutputTarget
from agent360.preferences import require_confirmation
from agent360.runtime import create_job_service, default_runtime_root
from agent360.spatial.graph import SpatialGraph

RESULT_SCHEMA = "org.ovolab.vidovo.business-result/1"
REVIEW_SCHEMA = "org.ovolab.vidovo.highlight-review/1"

PLANNING_LIMITATION = (
    "Planning artifact only; real Gold Set, rendered MOS, NLE host and user "
    "acceptance remain unverified."
)


class BusinessError(ValueError):
    """A business operation rejected its input."""


def _result(operation: str, *, status: str = "OK", **fields: Any) -> dict[str, Any]:
    payload = {
        "schema": RESULT_SCHEMA,
        "operation": operation,
        "status": status,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "limitations": [PLANNING_LIMITATION],
    }
    payload.update(fields)
    return payload


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BusinessError(f"cannot read JSON {path}: {error}") from error
    if not isinstance(payload, dict):
        raise BusinessError(f"expected a JSON object: {path}")
    return payload


def _signals_from_payload(payload: dict[str, Any] | list[Any]) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    for key in ("candidates", "signals"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
    raise BusinessError("signals JSON must be a list or an object with candidates/signals")


def _load_document(path: Path) -> HighlightDocument:
    try:
        return HighlightDocument.model_validate_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise BusinessError(f"invalid highlight document {path}: {error}") from error


def _write_document(document: HighlightDocument, output: Optional[Path]) -> Optional[Path]:
    if output is None:
        return None
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_name(output.name + ".tmp")
    temp.write_text(
        json.dumps(document.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temp, output)
    return output


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)
    return path


def _event_map(document: HighlightDocument) -> dict[str, Any]:
    return {event.event_id: event for event in document.events}


def _shot_sort_key(shot) -> tuple:
    quality = shot.quality.score if shot.quality else 0.0
    return (
        1 if shot.status == "SELECTED" else 0,
        quality,
        shot.viewpoint.utility,
    )


def discover_highlights(
    graph_path: Path,
    signals_path: Path,
    *,
    output: Optional[Path] = None,
    source_duration_ns: Optional[int] = None,
    aspect_ratio: str = "16:9",
    scene_profile: Optional[str] = None,
    goal_categories: Sequence[str] = (),
    edit_goal: str = "balanced",
    target_duration_ns: Optional[int] = None,
    max_shots: Optional[int] = None,
    source_dimensions: Optional[tuple[int, int]] = None,
    include_document: bool = False,
) -> dict[str, Any]:
    """Discover events and plan highlight shots from a spatial graph and signals."""
    graph = SpatialGraph.model_validate(_read_json(Path(graph_path)))
    signals = _signals_from_payload(_read_json(Path(signals_path)))
    document = build_highlight_document(
        graph,
        signals,
        source_duration_ns=source_duration_ns,
        source_dimensions=source_dimensions,
        aspect_ratio=aspect_ratio,
        scene_profile=scene_profile,  # type: ignore[arg-type]
        goal_categories=tuple(goal_categories),  # type: ignore[arg-type]
        edit_goal=edit_goal,  # type: ignore[arg-type]
        target_duration_ns=target_duration_ns,
        max_shots=max_shots,
    )
    path = _write_document(document, output)
    receipt = {
        "document_id": document.document_id,
        "asset_id": document.asset_id,
        "events": len(document.events),
        "highlights": len(document.highlights),
        "shots": len(document.shots),
        "edit_cuts": len(document.edit_plan.cuts),
        "critic_status": document.critic.status,
        "status": document.status,
        "output": str(path) if path else None,
    }
    fields: dict[str, Any] = {"receipt": receipt}
    if include_document:
        fields["document"] = document.model_dump(mode="json", by_alias=True)
    return _result("discover_highlights", **fields)


def review_highlights(
    document_path: Path,
    decisions: dict[str, str],
    *,
    reasons: Optional[dict[str, str]] = None,
    preferred_shots: Optional[dict[str, str]] = None,
    reviewer: str = "unknown",
    note: str = "",
    output: Optional[Path] = None,
) -> dict[str, Any]:
    """Apply explicit selection decisions and persist a durable review sidecar."""
    if not isinstance(decisions, dict) or not decisions:
        raise BusinessError("decisions must be a non-empty object")
    normalized = {
        "selected": "selected",
        "rejected": "rejected",
        "SELECTED": "selected",
        "REJECTED": "rejected",
    }
    invalid = sorted(set(decisions.values()) - set(normalized))
    if invalid:
        raise BusinessError("invalid decisions: " + ", ".join(invalid))
    document = _load_document(Path(document_path))
    known = {highlight.highlight_id for highlight in document.highlights}
    unknown = sorted(set(decisions) - known)
    if unknown:
        raise BusinessError("unknown highlight IDs: " + ", ".join(unknown))
    reasons = reasons or {}
    if not isinstance(reasons, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in reasons.items()
    ):
        raise BusinessError("reasons must be an object of string values")
    preferred_shots = preferred_shots or {}
    if not isinstance(preferred_shots, dict) or not all(
        isinstance(key, str) and isinstance(value, str)
        for key, value in preferred_shots.items()
    ):
        raise BusinessError("preferred_shots must be an object of string values")
    known_shots = {shot.shot_id for shot in document.shots}
    unknown_shots = sorted(set(preferred_shots.values()) - known_shots)
    if unknown_shots:
        raise BusinessError("unknown shots: " + ", ".join(unknown_shots))

    highlights = [
        highlight.model_copy(update={"selection": normalized[decisions[highlight.highlight_id]]})
        if highlight.highlight_id in decisions
        else highlight
        for highlight in document.highlights
    ]
    updated = document.model_copy(update={"highlights": highlights})
    events = _event_map(document)
    shots_by_event: dict[str, list[str]] = {}
    for shot in document.shots:
        shots_by_event.setdefault(shot.event_id, []).append(shot.shot_id)
    decision_rows = []
    for highlight in updated.highlights:
        if highlight.highlight_id not in decisions:
            continue
        event = events.get(highlight.event_id)
        decision_rows.append(
            {
                "highlight_id": highlight.highlight_id,
                "event_id": highlight.event_id,
                "decision": normalized[decisions[highlight.highlight_id]],
                "reason": reasons.get(highlight.highlight_id, ""),
                "note": note,
                "source_range_ns": list(event.source_range_ns) if event else None,
                "shot_ids": shots_by_event.get(highlight.event_id, []),
            }
        )

    output_path = Path(output) if output is not None else Path(document_path)
    sidecar_path = output_path.with_suffix(output_path.suffix + ".review.json")
    history: list[dict[str, Any]] = []
    if sidecar_path.is_file():
        try:
            previous = json.loads(sidecar_path.read_text(encoding="utf-8"))
            history = list(previous.get("history") or [])
            if previous.get("decisions"):
                history.append(
                    {
                        "reviewer": previous.get("reviewer", "unknown"),
                        "updated_at": previous.get("updated_at", ""),
                        "decisions": previous["decisions"],
                    }
                )
        except (OSError, json.JSONDecodeError):
            history = []
    state = {
        "schema": REVIEW_SCHEMA,
        "document_id": updated.document_id,
        "asset_id": updated.asset_id,
        "reviewer": reviewer.strip() or "unknown",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "note": note,
        "decisions": decision_rows,
        "preferred_shots": preferred_shots,
        "history": history,
    }
    written = _write_document(updated, output_path)
    _write_json(sidecar_path, state)
    receipt = {
        "document_id": updated.document_id,
        "asset_id": updated.asset_id,
        "decisions": decision_rows,
        "reviewed_document": str(written) if written else None,
        "review_sidecar": str(sidecar_path),
        "render_required": True,
        "note": "Selection changes do not re-render by themselves; run edit/render again.",
    }
    return _result("review_highlights", receipt=receipt)


def correct_highlights(
    document_path: Path,
    corrections: list[dict[str, Any]],
    *,
    output: Optional[Path] = None,
) -> dict[str, Any]:
    """Apply event-boundary, viewpoint or selection corrections to a plan."""
    document = _load_document(Path(document_path))
    updated, receipt = apply_corrections(document, corrections)
    written = _write_document(updated, output) if receipt["status"] == "APPLIED" else None
    receipt["output"] = str(written) if written else None
    status = "OK" if receipt["status"] == "APPLIED" else "REJECTED"
    return _result("correct_highlights", status=status, receipt=receipt)


def plan_viewpoints(
    document_path: Path,
    *,
    event_id: Optional[str] = None,
    include_camera_path: bool = True,
) -> dict[str, Any]:
    """Return ranked viewpoint candidates already planned for each event."""
    document = _load_document(Path(document_path))
    events = _event_map(document)
    if event_id is not None and event_id not in events:
        raise BusinessError(f"unknown event: {event_id}")
    grouped: dict[str, list[Any]] = {}
    for shot in document.shots:
        if event_id is not None and shot.event_id != event_id:
            continue
        grouped.setdefault(shot.event_id, []).append(shot)
    entries = []
    for selected_event_id in sorted(grouped):
        shots = sorted(grouped[selected_event_id], key=_shot_sort_key, reverse=True)
        event = events.get(selected_event_id)
        recommended = shots[0] if shots else None
        alternatives = shots[1:]
        entries.append(
            {
                "event_id": selected_event_id,
                "categories": list(event.categories) if event else [],
                "source_range_ns": list(event.source_range_ns) if event else None,
                "recommended": _shot_payload(recommended, include_camera_path),
                "alternatives": [
                    _shot_payload(shot, include_camera_path) for shot in alternatives
                ],
                "candidate_count": len(shots),
            }
        )
    return _result(
        "plan_viewpoints",
        receipt={"document_id": document.document_id, "events": entries},
        status="OK" if entries else "UNCHECKED",
    )


def _shot_payload(shot, include_camera_path: bool) -> Optional[dict[str, Any]]:
    if shot is None:
        return None
    payload = {
        "shot_id": shot.shot_id,
        "event_id": shot.event_id,
        "scheme": shot.scheme,
        "status": shot.status,
        "viewpoint": shot.viewpoint.model_dump(mode="json"),
        "quality": shot.quality.model_dump(mode="json") if shot.quality else None,
        "reason": shot.reason,
    }
    if include_camera_path:
        payload["camera_path"] = (
            shot.camera_path.model_dump(mode="json") if shot.camera_path else None
        )
    return payload


def direct_shot(
    document_path: Path,
    highlight_id: str,
    *,
    scheme: Optional[str] = None,
) -> dict[str, Any]:
    """Select the best planned shot for one highlight, with alternatives."""
    document = _load_document(Path(document_path))
    highlight = next(
        (item for item in document.highlights if item.highlight_id == highlight_id), None
    )
    if highlight is None:
        raise BusinessError(f"unknown highlight: {highlight_id}")
    shots = [shot for shot in document.shots if shot.event_id == highlight.event_id]
    if scheme is not None:
        shots = [shot for shot in shots if shot.scheme == scheme]
    if not shots:
        return _result(
            "direct_shot",
            status="BLOCKED",
            receipt={
                "highlight_id": highlight_id,
                "event_id": highlight.event_id,
                "reason": "no planned shot satisfies the request",
                "requested_scheme": scheme,
            },
        )
    shots.sort(key=_shot_sort_key, reverse=True)
    chosen = shots[0]
    receipt = {
        "highlight_id": highlight_id,
        "event_id": highlight.event_id,
        "shot": _shot_payload(chosen, include_camera_path=True),
        "alternatives": [_shot_payload(shot, include_camera_path=False) for shot in shots[1:]],
        "requested_scheme": scheme,
        "note": "Camera path is planned, not rendered; parallax is not synthesised.",
    }
    return _result("direct_shot", receipt=receipt)


def build_edit_sequence(
    document_path: Path,
    *,
    edit_goal: Optional[str] = None,
    target_duration_seconds: Optional[int] = None,
    max_shots: Optional[int] = None,
    output: Optional[Path] = None,
) -> dict[str, Any]:
    """Re-plan the cut sequence from current selections; no media is re-rendered."""
    document = _load_document(Path(document_path))
    goal = edit_goal or document.edit_goal
    target_ns = (
        target_duration_seconds * 1_000_000_000
        if target_duration_seconds is not None
        else document.target_duration_ns
    )
    edit_plan = plan_edit(
        document.highlights,
        document.shots,
        document.events,
        target_duration_ns=target_ns,
        max_shots=max_shots,
        edit_goal=goal,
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
        for shot in document.shots
    ]
    updated = document.model_copy(
        update={
            "shots": shots,
            "edit_plan": edit_plan,
            "edit_goal": goal,  # type: ignore[arg-type]
            "target_duration_ns": target_ns,
        }
    )
    written = _write_document(updated, output)
    receipt = {
        "document_id": updated.document_id,
        "edit_goal": goal,
        "target_duration_ns": target_ns,
        "total_duration_ns": edit_plan.total_duration_ns,
        "shot_count": edit_plan.shot_count,
        "status": edit_plan.status,
        "cuts": [cut.model_dump(mode="json") for cut in edit_plan.cuts],
        "output": str(written) if written else None,
    }
    return _result("build_edit_sequence", receipt=receipt)


def render_video(
    source_directory: Path,
    task: str,
    *,
    preferences: Optional[dict[str, str]] = None,
    output: Optional[dict[str, Any]] = None,
    task_id: Optional[str] = None,
    confirmation_action: Optional[str] = None,
    root: Optional[Path] = None,
) -> dict[str, Any]:
    """Submit a local render job through the unified JobService.

    Actions in the external-delivery set must have a recorded approval for the
    supplied task id. Local rendering itself is not blocked.
    """
    action = (confirmation_action or "").strip()
    if action:
        gate = require_confirmation(task_id or "", action, root=root)
        if not gate["allowed"]:
            return _result(
                "render_video",
                status="BLOCKED",
                receipt={
                    "reason": "confirmation_required",
                    "action": action,
                    "task_id": task_id,
                    "confirmation": gate.get("confirmation"),
                },
            )
    service = create_job_service(Path(root) if root is not None else default_runtime_root())
    job = service.submit(
        str(source_directory),
        task,
        preferences,
        OutputTarget(**output) if output else None,
    )
    receipt = {
        "job_id": job.job_id,
        "status": job.status,
        "mode": job.mode,
        "source_directory": job.source_directory,
        "output": job.output.model_dump(mode="json"),
        "confirmation_action": action or None,
        "note": "Submitted to JobService; delivery and editorial acceptance are separate.",
    }
    return _result("render_video", status="OK", receipt=receipt)


def output_summary(job) -> dict[str, Any]:
    """Summarise one job's delivery artifacts without claiming acceptance."""
    artifacts = []
    for artifact in job.artifacts:
        if artifact.status != "AVAILABLE":
            continue
        artifacts.append(
            {
                "artifact_id": artifact.artifact_id,
                "kind": artifact.kind,
                "uri": artifact.uri,
                "metadata": artifact.metadata,
            }
        )
    kinds = {item["kind"] for item in artifacts}
    metrics = None
    for item in artifacts:
        if item["kind"] != "highlight_metrics" or not item["uri"]:
            continue
        try:
            payload = json.loads(Path(item["uri"]).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            metrics = payload
        break
    receipt = {
        "job_id": job.job_id,
        "job_status": job.status,
        "mode": job.mode,
        "artifacts": artifacts,
        "metrics": metrics,
        "has_render": bool(kinds & {"render_manifest", "highlight_reel", "individual_clips"}),
        "has_metrics": "highlight_metrics" in kinds,
        "has_critic": "highlight_plan" in kinds,
        "has_writeback": "highlight_writeback" in kinds,
        "gates": {
            "editorial": "UNVERIFIED",
            "host": "UNVERIFIED",
            "platform": "UNVERIFIED",
            "user_acceptance": "UNVERIFIED",
        },
        "note": "Rendered or generated artifacts are not editorial acceptance.",
    }
    status = "UNVERIFIED" if job.status in ("DELIVERED", "PARTIAL") else job.status
    return _result("review_output", status=status, receipt=receipt)


def review_output(
    job_id: str,
    *,
    root: Optional[Path] = None,
) -> dict[str, Any]:
    """Summarise delivery artifacts without claiming editorial acceptance."""
    service = create_job_service(Path(root) if root is not None else default_runtime_root())
    return output_summary(service.get_job(job_id))
