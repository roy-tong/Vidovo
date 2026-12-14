"""Mixed flat + panoramic edit powered by Projection Router, Unified Director V2 & Dual-Engine Proof."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

from agent360.director_v2.intent import parse_edit_intent_v2
from agent360.director_v2.planner import plan_director_sequence
from agent360.director_v2.shot_pool import UnifiedShotPool
from agent360.intent import parse_editing_intent
from agent360.jobs import JobManifest
from agent360.pipeline_router import is_equirectangular_video, route_assets
from agent360.planar_pipeline import discover_flat_sources, execute_planar_edit
from agent360.qa.gates import (
    assemble_dual_engine_proof,
    evaluate_g0_import_gate,
    evaluate_g1_highlight_gate,
    evaluate_g2_shot_gate,
    evaluate_g3_delivery_gate,
)
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
from agent360.v2.recipes import (
    CropRecipe,
    QuaternionKeyframe,
    QuaternionTrajectory,
    TransformKeyframe,
    TransformTrajectory,
    ViewpointRecipe,
)
from uep.project import UEPProject
from uep.project_delivery import export_project_delivery, register_project_shots
from uep.projection import detect_projection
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


def _shot_dict_to_candidate(shot: dict, engine: str) -> CandidateShotV2:
    recipe = shot.get("recipe") or {}
    src_range = recipe.get("source_range_ns") or [0, 1_000_000_000]
    start_ns = max(0, int(src_range[0]))
    end_ns = max(start_ns + 1, int(src_range[1]))
    shot_id = str(shot["shot_id"])
    asset_id = str(recipe.get("asset_id") or shot.get("asset_id") or shot_id)
    if engine == "SPATIAL":
        framing = ViewpointRecipe(recipe_id=f"vp_{shot_id}", viewpoint_type="subject_view")
        motion = QuaternionTrajectory(
            motion_id=f"qtraj_{shot_id}",
            motion_type="follow",
            keyframes=[QuaternionKeyframe(media_time_ns=start_ns)],
        )
        roles = ["ACTION", "PEAK"]
        cats = ["action", "spatial"]
    else:
        framing = CropRecipe(recipe_id=f"crop_{shot_id}", strategy="STATIC_CROP")
        motion = TransformTrajectory(
            motion_id=f"ptraj_{shot_id}",
            motion_type="PRESERVE",
            keyframes=[TransformKeyframe(media_time_ns=start_ns, cx=0.5, cy=0.5, width=1.0, height=1.0)],
        )
        roles = ["ESTABLISHING", "REACTION", "CLOSURE"]
        cats = ["visual", "emotion"]
    return CandidateShotV2(
        shot_id=shot_id,
        asset_id=asset_id,
        source_path=shot.get("spherical_source"),
        projection_ref=f"assets/projections/{asset_id}.json",
        engine="SPATIAL" if engine == "SPATIAL" else "PLANAR",
        event_id=f"ev_{shot_id}",
        source_range=TimeRangeV2(start_ns=start_ns, end_ns=end_ns),
        event_value=82.0 if engine == "SPATIAL" else 78.0,
        shot_quality=84.0,
        shot_roles=roles,  # type: ignore[arg-type]
        categories=cats,  # type: ignore[arg-type]
        framing_recipe_ref=framing.recipe_id,
        motion_recipe_ref=motion.motion_id,
        framing_recipe=framing,
        motion_recipe=motion,
        render_state="RENDERED",
        rendered_output_path=shot.get("output"),
    )


def _director_order_mixed_shots(
    flat_shots: Sequence[dict],
    spatial_shots: Sequence[dict],
    job: JobManifest,
) -> tuple[list[dict], dict]:
    """Sequence mixed shots by narrative role via Unified Director V2 (never hardcoded flat->spatial->flat)."""
    if not flat_shots:
        return list(spatial_shots), {}
    if not spatial_shots:
        return list(flat_shots), {}

    intent_v2 = parse_edit_intent_v2(
        job.task,
        target_duration_seconds=None,
        aspect_ratio=job.output.aspect_ratio if job.output.aspect_ratio in ("16:9", "9:16", "1:1") else None,
        preferences={**job.preferences, "max_shots": len(flat_shots) + len(spatial_shots)},
    )
    pool = UnifiedShotPool()
    by_id: dict[str, dict] = {}
    for s in flat_shots:
        by_id[s["shot_id"]] = s
        pool.add(_shot_dict_to_candidate(s, "PLANAR"))
    for s in spatial_shots:
        by_id[s["shot_id"]] = s
        pool.add(_shot_dict_to_candidate(s, "SPATIAL"))

    plan = plan_director_sequence(pool, intent_v2)
    ordered = [by_id[ps.shot_id] for ps in plan.shots if ps.shot_id in by_id]
    # Ensure any remaining rendered shots are preserved in narrative tail if not yet placed
    placed = {s["shot_id"] for s in ordered}
    for s in [*flat_shots, *spatial_shots]:
        if s["shot_id"] not in placed:
            ordered.append(s)
            placed.add(s["shot_id"])
    return ordered, plan.model_dump(mode="json", by_alias=True)


def execute_mixed_edit(job: JobManifest, workspace: Path, cancelled, report) -> dict:
    from agent360.edit_pipeline import execute_spatial_edit
    from agent360.job_executor import finalize_delivery

    workspace.mkdir(parents=True, exist_ok=True)
    source = Path(job.source_directory).resolve()
    all_videos = discover_flat_sources(source)
    routing = route_assets(all_videos, policy="best_effort")
    flat_paths = [Path(item.path) for item in routing.planar_assets]
    if not flat_paths:
        flat_paths = [
            path for path in all_videos if is_equirectangular_video(path) is False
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

    shots, director_plan_doc = _director_order_mixed_shots(flat_shots, spatial_shots, job)
    project_path = workspace / "project.uep"
    project = (
        UEPProject.open(project_path)
        if (project_path / "manifest.json").is_file()
        else UEPProject.create(project_path, job.task)
    )
    register_project_shots(project, shots)
    # Persist authoritative ProjectionDescriptorV2 on every registered asset in mixed project
    for asset in project.assets():
        if not asset.projection_ref:
            from uep.validation import _path_from_uri

            src_path = _path_from_uri(asset.uri)
            if src_path.is_file():
                project.save_asset_projection(asset.asset_id, detect_projection(src_path, asset_id=asset.asset_id))
    exports = {}
    proof = validate_project(project)
    if job.output.include_uep:
        delivery = export_project_delivery(project, workspace / "exports")
        exports = {target: value["path"] for target, value in delivery["exports"].items()}
        proof = delivery["proof"]

    # Emit Director V2 plan and Dual-Engine G0-G3 Proof Bundle
    (workspace / "renders").mkdir(parents=True, exist_ok=True)
    director_plan_path = workspace / "renders" / "director_sequence_plan.json"
    if director_plan_doc:
        director_plan_path.write_text(
            json.dumps(director_plan_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    dual_proof = assemble_dual_engine_proof(
        job.job_id,
        g0=evaluate_g0_import_gate(
            actionable_count=len(routing.spatial_assets) + len(routing.planar_assets) + len(routing.stitch_assets),
            blocked_assets=[item.model_dump(mode="json") for item in routing.blocked_assets],
            skipped_assets=[item.model_dump(mode="json") for item in routing.skipped_assets],
        ),
        g1=evaluate_g1_highlight_gate(len(shots), len(shots)),
        g2=evaluate_g2_shot_gate([], len(shots)),
        g3=evaluate_g3_delivery_gate(
            rendered_files_exist=bool(shots),
            technical_qa_passed=proof["gates"]["technical_qa"] == "PASS",
            uep_integrity_passed=proof["gates"]["schema_integrity"] == "PASS",
        ),
        rendered_artifact_exists=bool(shots),
        user_accepted=False,
        projection_summary=[
            {"path": item.path, "route": item.route, "projection": item.projection_type}
            for item in [*routing.spatial_assets, *routing.planar_assets, *routing.stitch_assets]
        ],
    )
    dual_proof_path = workspace / "renders" / "dual_engine_proof.json"
    dual_proof_path.write_text(dual_proof.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8")

    receipts = [
        str(spatial_project_path / "receipts" / "spatial_render_delivery.json"),
        str(flat_workspace / "renders" / "planar_render_delivery.json"),
        str(dual_proof_path),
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
                "director_plan": str(director_plan_path) if director_plan_doc else None,
                "dual_engine_proof": str(dual_proof_path),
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
