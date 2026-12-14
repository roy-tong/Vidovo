"""Mixed flat + panoramic edit: combine planar trims and spherical shots on one timeline."""

from __future__ import annotations

import json
from pathlib import Path

from agent360.intent import parse_editing_intent
from agent360.jobs import JobManifest
from agent360.pipeline_router import is_equirectangular_video
from agent360.planar_pipeline import discover_flat_sources, execute_planar_edit
from uep.project import UEPProject
from uep.project_delivery import export_project_delivery, register_project_shots
from uep.validation import validate_project


def _read_shots(path: Path) -> list[dict]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return list(payload.get("shots") or [])


def _read_candidates(path: Path) -> list[dict]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return list(payload.get("candidates") or [])


def _split_target(job: JobManifest) -> tuple[int | None, int | None]:
    intent = parse_editing_intent(job.task, job.preferences, job.output)
    if intent.target_duration_ns is None:
        return None, None
    total_seconds = max(2, intent.target_duration_ns // 1_000_000_000)
    flat_seconds = max(1, total_seconds // 3)
    spatial_seconds = max(1, total_seconds - flat_seconds)
    return flat_seconds, spatial_seconds


def _mixed_order(flat_shots: list[dict], spatial_shots: list[dict]) -> list[dict]:
    if not flat_shots:
        return spatial_shots
    if not spatial_shots:
        return flat_shots
    return [flat_shots[0], *spatial_shots, *flat_shots[1:]]


def execute_mixed_edit(job: JobManifest, workspace: Path, cancelled, report) -> dict:
    from agent360.edit_pipeline import execute_spatial_edit
    from agent360.job_executor import finalize_delivery

    workspace.mkdir(parents=True, exist_ok=True)
    source = Path(job.source_directory).resolve()
    flat_paths = [
        path for path in discover_flat_sources(source)
        if not is_equirectangular_video(path)
    ]
    if not flat_paths:
        raise ValueError("mixed edit requires at least one non-panoramic flat video source")
    flat_seconds, spatial_seconds = _split_target(job)

    spatial_workspace = workspace / "spatial"
    spatial_job = job.model_copy(deep=True)
    spatial_job.job_id = f"{job.job_id}_spatial"
    spatial_job.preferences = {**job.preferences, "pipeline": "spatial"}
    spatial_job.output = job.output.model_copy(
        update={"include_uep": True, "highlight_reel": False, "individual_clips": False}
    )
    if spatial_seconds is not None:
        spatial_job.output.target_duration_seconds = spatial_seconds
    spatial_result = execute_spatial_edit(spatial_job, spatial_workspace, cancelled, report)
    spatial_project_path = spatial_workspace / "project.uep"
    spatial_shots = [
        shot
        for shot in _read_shots(spatial_project_path / "receipts" / "render_results.json")
        if shot.get("render_status") == "RENDERED"
    ]

    flat_input = workspace / "flat_inputs"
    flat_input.mkdir(parents=True, exist_ok=True)
    for index, path in enumerate(flat_paths):
        link = flat_input / f"{index:03d}_{path.name}"
        if not link.exists():
            link.symlink_to(path)
    flat_workspace = workspace / "flat"
    flat_job = job.model_copy(deep=True)
    flat_job.job_id = f"{job.job_id}_flat"
    flat_job.source_directory = str(flat_input)
    flat_job.preferences = {**job.preferences, "pipeline": "planar"}
    flat_job.output = job.output.model_copy(
        update={"include_uep": True, "highlight_reel": False, "individual_clips": False}
    )
    if flat_seconds is not None:
        flat_job.output.target_duration_seconds = flat_seconds
    flat_result = execute_planar_edit(flat_job, flat_workspace, cancelled, report)
    flat_shots = _read_shots(flat_workspace / "renders" / "planar_shots.json")
    flat_candidates = _read_candidates(flat_workspace / "renders" / "planar_candidates.json")

    if not spatial_shots and not flat_shots:
        return {
            "status": "PARTIAL",
            "error": "mixed edit produced no shots",
            "artifacts": [],
            "receipt_refs": [],
        }
    if not spatial_shots:
        return flat_result
    if not flat_shots:
        return spatial_result

    shots = _mixed_order(flat_shots, spatial_shots)
    project_path = workspace / "project.uep"
    project = (
        UEPProject.open(project_path)
        if (project_path / "manifest.json").is_file()
        else UEPProject.create(project_path, job.task)
    )
    register_project_shots(project, shots)
    exports = {}
    proof = validate_project(project)
    if job.output.include_uep:
        delivery = export_project_delivery(project, workspace / "exports")
        exports = {target: value["path"] for target, value in delivery["exports"].items()}
        proof = delivery["proof"]
    receipts = [
        str(spatial_project_path / "receipts" / "spatial_render_delivery.json"),
        str(flat_workspace / "renders" / "planar_render_delivery.json"),
    ]
    render_result = {
        "status": "DELIVERED",
        "shots": shots,
        "successful_shots": shots,
        "proof": proof,
        "exports": exports,
        "receipt": str(workspace / "renders" / "mixed_render_delivery.json"),
        "project_path": str(project.path),
    }
    receipt_path = Path(render_result["receipt"])
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(
        json.dumps(
            {
                "schema": "org.ovolab.vidovo.mixed-render-delivery/1",
                "status": "DELIVERED",
                "shot_count": len(shots),
                "shot_ids": [shot["shot_id"] for shot in shots],
                "flat_shot_ids": [shot["shot_id"] for shot in flat_shots],
                "spatial_shot_ids": [shot["shot_id"] for shot in spatial_shots],
                "exports": {target: str(path) for target, path in exports.items()},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    receipts.append(str(receipt_path))
    result = finalize_delivery(
        job,
        workspace,
        shots,
        flat_candidates,
        [],
        receipts,
        project=project,
        render_result=render_result,
    )
    inner_errors = [
        value
        for value in (spatial_result.get("error"), flat_result.get("error"))
        if value
    ]
    if spatial_result.get("status") != "DELIVERED" or flat_result.get("status") != "DELIVERED":
        result["status"] = "PARTIAL"
        result["error"] = "; ".join([*inner_errors, result.get("error") or ""]).strip("; ") or None
    result["project_path"] = str(project.path)
    return result
