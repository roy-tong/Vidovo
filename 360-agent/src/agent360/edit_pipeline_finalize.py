"""Projection registration & post-render delivery finalization for spatial edit pipeline."""
from __future__ import annotations

import json
import time
from pathlib import Path

import agent360.job_executor as legacy_executor
from agent360.jobs import ArtifactRef, JobManifest
from agent360.spatial.workflows import NAMESPACE
from uep.project import UEPProject
from uep.projection import apply_projection_override, detect_projection


def _ensure_spherical_asset_projection(project: UEPProject, source: Path) -> None:
    source = source.resolve()
    existing = next((asset for asset in project.assets() if asset.uri == source.as_uri()), None)
    if existing is not None and existing.projection_ref:
        return
    descriptor = detect_projection(
        source,
        asset_id=existing.asset_id if existing is not None else None,
        sample_frames=0,
    )
    if not descriptor.is_panoramic:
        descriptor = apply_projection_override(
            descriptor,
            "EQUIRECTANGULAR",
            operator="spatial_pipeline",
            reason="explicit spatial pipeline routing; media probe retained without repeated content sampling",
        )
    if existing is None:
        project.register_asset(source, projection=descriptor)
    else:
        project.save_asset_projection(existing.asset_id, descriptor)


def finalize_spatial_edit_delivery(
    *,
    job: JobManifest,
    workspace: Path,
    project: UEPProject,
    render_result: dict,
    critic_reports: list[dict],
    roll_receipts: list[dict],
    rework_receipts: list[dict],
    candidates_for_review: list,
    artifacts: list,
    receipts: list,
    stage_trace: list[dict],
    started: float,
    checked_report,
) -> dict:
    all_rework_receipts = [*roll_receipts, *rework_receipts]
    unresolved_shot_ids = [
        report["shot_id"] for report in critic_reports if report["status"] == "FAIL"
    ]
    project.save_extension(
        NAMESPACE,
        "shot_critic",
        {
            "schema": "org.ovolab.vidovo.shot-critic-set/1",
            "status": "PARTIAL" if unresolved_shot_ids else "PASS",
            "reports": critic_reports,
            "rework_receipts": all_rework_receipts,
            "unresolved_shot_ids": unresolved_shot_ids,
        },
    )
    render_result["critic"] = {
        "status": "PARTIAL" if unresolved_shot_ids else "PASS",
        "reports": critic_reports,
        "rework_receipts": all_rework_receipts,
        "unresolved_shot_ids": unresolved_shot_ids,
    }
    receipts.append(render_result["receipt"])
    trace_path = workspace / "stage_trace.json"
    trace_payload = {
        "schema": "org.ovolab.vidovo.stage-trace/1",
        "job_id": job.job_id,
        "entries": stage_trace,
        "total_elapsed_seconds": round(time.monotonic() - started, 3),
    }
    trace_path.write_text(json.dumps(trace_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    job.stage_refs["stage_trace"] = str(trace_path)
    artifacts.append(
        ArtifactRef(
            artifact_id="stage_trace",
            kind="stage_trace",
            uri=str(trace_path),
            status="AVAILABLE",
        )
    )
    checked_report("QA", 0.85)
    from agent360.director_v2.production_bridge import audit_rendered_shots_with_director

    director_audit = audit_rendered_shots_with_director(
        render_result["shots"],
        job=job,
        renders_dir=workspace / "renders",
    )
    render_result["rhythm_sound_plan"] = director_audit["rhythm_sound_plan"]
    render_result["film_critic"] = director_audit["film_critic"]
    render_result["pixel_verification"] = director_audit["pixel_verification"]
    render_result["color_match_plan"] = director_audit["color_match_plan"]
    project.save_extension(
        NAMESPACE,
        "film_critic",
        director_audit["film_critic"].model_dump(mode="json", by_alias=True),
    )
    result = legacy_executor.finalize_delivery(
        job,
        workspace,
        render_result["shots"],
        candidates_for_review,
        artifacts,
        receipts,
        project=project,
        render_result=render_result,
    )
    result["project_path"] = str(project.path)
    checked_report("VALIDATE", 0.9)
    checked_report("DELIVER", 1.0)
    trace_payload = {
        "schema": "org.ovolab.vidovo.stage-trace/1",
        "job_id": job.job_id,
        "entries": stage_trace,
        "total_elapsed_seconds": round(time.monotonic() - started, 3),
    }
    trace_path.write_text(json.dumps(trace_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
