from __future__ import annotations

from pathlib import Path

from agent360.review import apply_shot_decisions, modify_shot_candidate, plans_to_render
from agent360.spatial.graph import SpatialGraph
from agent360.spatial.planning import ShotCandidatePlan, compile_camera_trajectory, generate_viewpoint_candidates
from agent360.spatial.render import build_render_recipe_for_plan
from uep.media import EquirectangularSphericalStream
from uep.project import UEPProject
from uep.quality import validate_mp4_output
from uep.stream_render import render_stream_shot
from uep.validation import _path_from_uri

NAMESPACE = "org.ovolab.vidovo"


def plan_shots_for_project(
    project: UEPProject,
    graph_document_id: str,
    target_subject: str,
    aspect_ratio: str,
) -> dict:
    graph = SpatialGraph.model_validate(project.read_extension(NAMESPACE, graph_document_id))
    candidates = generate_viewpoint_candidates(graph, target_subject, aspect_ratio)
    payload = {
        "schema": "org.ovolab.vidovo.shot-plan-set/1",
        "graph_document_id": graph_document_id,
        "candidates": [candidate.model_dump(mode="json", by_alias=True) for candidate in candidates],
    }
    project.save_extension(NAMESPACE, "shot_plans", payload)
    return payload


def review_project_shot_plans(
    project: UEPProject,
    decisions: dict,
    modifications: dict | None = None,
) -> dict:
    payload = project.read_extension(NAMESPACE, "shot_plans")
    candidates = [ShotCandidatePlan.model_validate(value) for value in payload["candidates"]]
    for shot_id, changes in (modifications or {}).items():
        candidates = modify_shot_candidate(candidates, shot_id, changes)
    candidates = apply_shot_decisions(candidates, decisions)
    payload["candidates"] = [candidate.model_dump(mode="json", by_alias=True) for candidate in candidates]
    project.save_extension(NAMESPACE, "shot_plans", payload)
    return {
        "selected_shot_ids": [candidate.plan.shot_id for candidate in plans_to_render(candidates)],
        "candidates": payload["candidates"],
    }


def render_selected_project_shots(project: UEPProject, output_directory: Path) -> dict:
    payload = project.read_extension(NAMESPACE, "shot_plans")
    graph = SpatialGraph.model_validate(project.read_extension(NAMESPACE, payload["graph_document_id"]))
    if graph.source_uri is None:
        raise ValueError("spatial graph has no spherical source URI")
    source = _path_from_uri(graph.source_uri)
    candidates = [ShotCandidatePlan.model_validate(value) for value in payload["candidates"]]
    selected = plans_to_render(candidates)
    shots = []
    output_directory.mkdir(parents=True, exist_ok=True)
    with EquirectangularSphericalStream(source) as stream:
        for candidate in selected:
            plan = candidate.plan
            camera = compile_camera_trajectory(plan, graph)
            recipe = build_render_recipe_for_plan(
                plan,
                camera,
                source,
                graph.source_asset_hash,
                stream.duration_ns,
                stream.frame_rate,
            )
            output = output_directory / f"{plan.shot_id}.mp4"
            result = render_stream_shot(stream, camera, recipe, output)
            quality = validate_mp4_output(
                output,
                expected_width=recipe.output_width,
                expected_height=recipe.output_height,
                expected_fps=stream.frame_rate,
                expected_frames=result.frame_count,
                expected_has_audio=stream.has_audio,
                expected_recipe_sha256=recipe.content_sha256(),
                expected_output_sha256=result.sha256,
            )
            shots.append(
                {
                    "shot_id": plan.shot_id,
                    "output": str(output),
                    "sha256": result.sha256,
                    "quality": quality,
                }
            )
    return {"status": "DELIVERED" if shots else "PARTIAL", "shots": shots}
