from __future__ import annotations

import json
import os
import shutil
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path

from agent360.director import apply_sequence_selection, rebuild_sequence_plan
from agent360.review import apply_shot_decisions, modify_shot_candidate, plans_to_render
from agent360.review_report import write_shot_plan_review
from agent360.spatial.critic import evaluate_render_perceptual_qa
from agent360.spatial.graph import SpatialGraph
from agent360.spatial.cinematography import assess_sampling
from agent360.spatial.planning import (
    ShotCandidatePlan,
    compile_camera_trajectory,
    evaluate_subject_completeness,
    generate_viewpoint_candidates,
)
from agent360.spatial.render import build_render_recipe_for_plan
from uep.horizon import apply_horizon_leveling, apply_spherical_visual_horizon_leveling
from uep.interchange.spatial_stitch import render_raw_sphere_window
from uep.spatial import roll_virtual_camera
from uep.media import EquirectangularSphericalStream
from uep.project import RenderRecipe, UEPProject, sha256_file
from uep.project_delivery import (
    export_project_delivery,
    reconcile_project_shots,
    register_project_shots,
)
from uep.projection import ProjectionDescriptorV2
from uep.quality import validate_mp4_output
from uep.stream_render import render_stream_shot, validate_stream_render
from uep.validation import _path_from_uri, validate_project

NAMESPACE = "org.ovolab.vidovo"


def plan_shots_for_project(
    project: UEPProject,
    graph_document_id: str,
    target_subject: str,
    aspect_ratio: str,
) -> dict:
    graph = SpatialGraph.model_validate(project.read_extension(NAMESPACE, graph_document_id))
    candidates = generate_viewpoint_candidates(graph, target_subject, aspect_ratio)
    review_path = write_shot_plan_review(project.path / "shot-plan-review.html", candidates)
    payload = {
        "schema": "org.ovolab.vidovo.shot-plan-set/1",
        "graph_document_id": graph_document_id,
        "candidates": [candidate.model_dump(mode="json", by_alias=True) for candidate in candidates],
        "review_path": str(review_path),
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
    review_path = write_shot_plan_review(project.path / "shot-plan-review.html", candidates)
    payload["candidates"] = [candidate.model_dump(mode="json", by_alias=True) for candidate in candidates]
    payload["review_path"] = str(review_path)
    ordered, sequence_plan = rebuild_sequence_plan(candidates)
    apply_sequence_selection(payload["candidates"], ordered)
    project.save_extension(NAMESPACE, "shot_plans", payload)
    project.save_extension(
        NAMESPACE,
        "sequence_plan",
        sequence_plan.model_dump(mode="json", by_alias=True),
    )
    return {
        "selected_shot_ids": [candidate.plan.shot_id for candidate in plans_to_render(
            [ShotCandidatePlan.model_validate(value) for value in payload["candidates"]],
            sequence_plan,
        )],
        "candidates": payload["candidates"],
        "review_path": payload["review_path"],
    }


def _quality_payload(technical: dict, visual: dict, perceptual: dict | None = None) -> dict:
    perceptual = perceptual or {
        "gate": "perceptual_qa",
        "status": "UNCHECKED",
        "delivery_blocking": False,
    }
    deterministic_failure = (
        technical["status"] != "PASS"
        or visual["status"] != "PASS"
        or perceptual["status"] == "FAIL"
    )
    status = (
        "FAIL"
        if deterministic_failure
        else "WARNING"
        if perceptual["status"] == "WARNING"
        else "UNCHECKED"
        if perceptual["status"] == "UNCHECKED"
        else "PASS"
    )
    return {
        "status": status,
        "technical": technical,
        "visual": visual,
        "perceptual": perceptual,
        "mean_absolute_error": visual.get("mean_absolute_error"),
        "video_duration_ns": technical.get("video_duration_ns"),
        "audio_duration_ns": technical.get("audio_duration_ns"),
        "av_duration_delta_ns": technical.get("av_duration_delta_ns"),
    }


def _failed_quality(error: str) -> dict:
    return _quality_payload(
        {"gate": "technical_qa", "status": "FAIL", "reasons": [error]},
        {"gate": "visual_parity", "status": "FAIL", "error": error},
        {"gate": "perceptual_qa", "status": "UNCHECKED", "delivery_blocking": False},
    )


def _output_path_for_recipe(
    project: UEPProject,
    plan,
    recipe: RenderRecipe,
    output_directory: Path,
) -> Path:
    binding = next((shot for shot in project.shots() if shot.shot_id == plan.shot_id), None)
    if binding is None:
        return output_directory / f"{plan.shot_id}.mp4"
    current_recipe = None
    for path in (project.path / "spatial" / "render_recipes").glob("*.json"):
        candidate_recipe = RenderRecipe.model_validate_json(path.read_text(encoding="utf-8"))
        if candidate_recipe.content_sha256() == binding.render_recipe_sha256:
            current_recipe = candidate_recipe
            break
    if current_recipe is not None:
        comparable = current_recipe.model_copy(update={"asset_id": recipe.asset_id})
        if comparable.content_sha256() == recipe.content_sha256():
            representation = project.representations()[binding.representation_id]
            return _path_from_uri(representation.uri)
    return output_directory / f"{plan.shot_id}_{recipe.content_sha256()[:12]}.mp4"


def _reusable_shot(
    previous_project: UEPProject,
    plan,
    recipe: RenderRecipe,
) -> tuple[Path, Path, dict, int] | None:
    binding = next(
        (shot for shot in previous_project.shots() if shot.shot_id == plan.shot_id),
        None,
    )
    if binding is None:
        return None
    previous_recipe = None
    for path in (previous_project.path / "spatial" / "render_recipes").glob("*.json"):
        candidate = RenderRecipe.model_validate_json(path.read_text(encoding="utf-8"))
        if candidate.content_sha256() == binding.render_recipe_sha256:
            previous_recipe = candidate
            break
    if previous_recipe is None:
        return None
    comparable = recipe.model_copy(update={"asset_id": previous_recipe.asset_id})
    if comparable.content_sha256() != binding.render_recipe_sha256:
        return None
    representation = previous_project.representations().get(binding.representation_id)
    if representation is None:
        return None
    output = _path_from_uri(representation.uri)
    sidecar_path = output.with_suffix(output.suffix + ".json")
    if not output.is_file() or not sidecar_path.is_file():
        return None
    if sha256_file(output) != representation.sha256:
        return None
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        frame_count = sidecar["frame_count"]
        if sidecar["output_sha256"] != representation.sha256:
            return None
    except (KeyError, ValueError, json.JSONDecodeError):
        return None
    return output, sidecar_path, sidecar, frame_count


def _restore_file(path: Path, content: bytes | None) -> None:
    if content is None:
        path.unlink(missing_ok=True)
    else:
        path.write_bytes(content)


def _commit_rendered_shot(
    project: UEPProject,
    shot: dict,
    recipe: RenderRecipe,
    camera,
    output: Path,
    temporary_output: Path,
) -> dict:
    temporary_sidecar = temporary_output.with_suffix(temporary_output.suffix + ".json")
    output_sidecar = output.with_suffix(output.suffix + ".json")
    backup_output = output.with_name(f"{output.stem}.rollback{output.suffix}")
    backup_sidecar = output.with_name(f"{output.name}.rollback.json")
    metadata_paths = {
        project.path / "assets" / "registry.json",
        project.path / "assets" / "representations.json",
        project.path / "bindings" / "shot_media_map.json",
        project.path / "timelines" / "main.otio",
        project.path / "spatial" / "virtual_cameras" / f"{camera.camera_id}.json",
        project.path / "spatial" / "render_recipes" / f"{recipe.recipe_id}.json",
    }
    metadata = {path: path.read_bytes() if path.exists() else None for path in metadata_paths}
    output_existed = output.exists()
    sidecar_existed = output_sidecar.exists()
    try:
        if output_existed:
            shutil.copy2(output, backup_output)
        if sidecar_existed:
            shutil.copy2(output_sidecar, backup_sidecar)
        os.replace(temporary_output, output)
        os.replace(temporary_sidecar, output_sidecar)
        return register_project_shots(project, [shot])[0]
    except Exception:
        for path, content in metadata.items():
            _restore_file(path, content)
        if output_existed:
            os.replace(backup_output, output)
        else:
            output.unlink(missing_ok=True)
        if sidecar_existed:
            os.replace(backup_sidecar, output_sidecar)
        else:
            output_sidecar.unlink(missing_ok=True)
        raise
    finally:
        temporary_output.unlink(missing_ok=True)
        temporary_sidecar.unlink(missing_ok=True)
        backup_output.unlink(missing_ok=True)
        backup_sidecar.unlink(missing_ok=True)


from agent360.spatial.workflow_checkpoints import (
    _durations_within_one_frame,
    _has_perceptual_metrics,
    _otio_clip_durations,
    _otio_clip_names,
    _perceptual_gate,
    _persist_render_checkpoint,
    _shot_checkpoint_proof,
    evaluate_sequence_consistency,
)


def _inherit_asset_projection_facts(previous_project: UEPProject, project: UEPProject) -> None:
    current_uris = {asset.uri for asset in project.assets()}
    for asset in previous_project.assets():
        if asset.uri in current_uris or not asset.projection_ref:
            continue
        descriptor = previous_project.get_asset_projection(asset.asset_id)
        if descriptor is None:
            continue
        project.register_asset(_path_from_uri(asset.uri), projection=descriptor)
        current_uris.add(asset.uri)
    for descriptor_path in (previous_project.path / "assets" / "projections").glob("*.json"):
        descriptor = ProjectionDescriptorV2.model_validate_json(descriptor_path.read_text(encoding="utf-8"))
        if not descriptor.source_uri or descriptor.source_uri in current_uris:
            continue
        project.register_asset(_path_from_uri(descriptor.source_uri), projection=descriptor)
        current_uris.add(descriptor.source_uri)


def render_selected_project_shots(
    project: UEPProject,
    output_directory: Path,
    include_nle: bool = False,
    reuse_from_project: UEPProject | None = None,
    repair_shot_ids: frozenset[str] = frozenset(),
    horizon_samples_by_asset: dict[str, list[dict]] | None = None,
) -> dict:
    if reuse_from_project is not None:
        _inherit_asset_projection_facts(reuse_from_project, project)
    payload = project.read_extension(NAMESPACE, "shot_plans")
    graph_document_ids = payload.get("graph_document_ids") or {
        value["plan"]["graph_id"]: payload["graph_document_id"]
        for value in payload["candidates"]
    }
    graphs = {
        graph_id: SpatialGraph.model_validate(project.read_extension(NAMESPACE, document_id))
        for graph_id, document_id in graph_document_ids.items()
    }
    candidates = [ShotCandidatePlan.model_validate(value) for value in payload["candidates"]]
    try:
        sequence_plan = project.read_extension(NAMESPACE, "sequence_plan")
    except FileNotFoundError:
        sequence_plan = None
    selected = plans_to_render(candidates, sequence_plan)
    unknown = repair_shot_ids - {candidate.plan.shot_id for candidate in selected}
    if unknown:
        raise ValueError("repair requires selected shot IDs: " + ", ".join(sorted(unknown)))
    shots = []
    output_directory.mkdir(parents=True, exist_ok=True)
    status = "PARTIAL"
    proof = {}
    receipt_path = str(project.path / "receipts" / "spatial_render_delivery.json")
    analysis_hashes: dict[str, str] = {}
    raw_hashes: dict[str, str] = {}
    with ExitStack() as stack:
        for candidate in selected:
            plan = candidate.plan
            shot = {
                "shot_id": plan.shot_id,
                "clip_instance_id": f"clip_{plan.shot_id}",
                "candidate_id": plan.candidate_id,
                "local_candidate_id": plan.local_candidate_id,
                "review_id": plan.review_id,
                "plan": plan.model_dump(mode="json", by_alias=True),
                "render_status": "FAILED",
                "status": "FAILED",
                "error": None,
                "frame_count": 0,
                "cached": False,
                "reused": False,
            }
            temporary_output = None
            try:
                graph = graphs[plan.graph_id]
                if graph.source_uri is None:
                    raise ValueError("spatial graph has no spherical source URI")
                source = _path_from_uri(graph.source_uri)
                shot["spherical_source"] = str(source.resolve())
                analysis_stream = stack.enter_context(EquirectangularSphericalStream(source))
                if plan.graph_id not in analysis_hashes:
                    analysis_hashes[plan.graph_id] = sha256_file(source)
                source_hash = analysis_hashes[plan.graph_id]
                camera = compile_camera_trajectory(plan, graph)
                asset_imu = (horizon_samples_by_asset or {}).get(plan.asset_id)
                if asset_imu and plan.framing_constraints.horizon == "stable":
                    leveled_camera, horizon_receipt = apply_horizon_leveling(camera, asset_imu)
                    leveled_completeness = evaluate_subject_completeness(
                        leveled_camera, plan, graph
                    )
                    if leveled_completeness["status"] == "PASS":
                        camera = leveled_camera
                        horizon_receipt["subject_completeness"] = leveled_completeness
                    else:
                        horizon_receipt["applied"] = False
                        horizon_receipt["rejected_reason"] = (
                            "horizon leveling would push the tracked subject out of frame: "
                            + "; ".join(leveled_completeness.get("issues") or [])
                        )
                    shot["horizon_leveling"] = horizon_receipt
                elif plan.framing_constraints.horizon == "stable":
                    # When IMU is absent (e.g. stitched 360 MP4), fall back to global 360-sphere visual
                    # sky/ground dipole leveling on full-resolution streams (>= 320px wide).
                    try:
                        mid_ns = (plan.source_range_ns[0] + plan.source_range_ns[1]) // 2
                        mid_frame = analysis_stream.read_frame(mid_ns)
                        if mid_frame is not None and mid_frame.rgb.shape[1] >= 320:
                            leveled_camera, horizon_receipt = apply_spherical_visual_horizon_leveling(
                                camera, mid_frame.rgb
                            )
                            if horizon_receipt.get("applied") and float(horizon_receipt.get("tilt_deg", 0.0)) <= 78.0:
                                leveled_completeness = evaluate_subject_completeness(
                                    leveled_camera, plan, graph
                                )
                                if leveled_completeness["status"] == "PASS":
                                    camera = leveled_camera
                                    horizon_receipt["subject_completeness"] = leveled_completeness
                                else:
                                    horizon_receipt["applied"] = False
                            shot["horizon_leveling"] = horizon_receipt
                    except Exception:
                        pass
                if plan.camera_roll_deg:
                    camera = roll_virtual_camera(camera, plan.camera_roll_deg)
                    shot["camera_roll_deg"] = plan.camera_roll_deg
                shot["plan"] = plan.model_dump(mode="json", by_alias=True)
                recipe = build_render_recipe_for_plan(
                    plan,
                    camera,
                    source,
                    source_hash,
                    analysis_stream.duration_ns,
                    analysis_stream.frame_rate,
                )
                shot["camera"] = camera.model_dump(mode="json", by_alias=True)
                shot["recipe"] = recipe.model_dump(mode="json", by_alias=True)
                output = _output_path_for_recipe(project, plan, recipe, output_directory)
                shot["output"] = str(output)
                if output.exists():
                    shot["sha256"] = sha256_file(output)
                temporary_output = output.with_name(
                    f"{output.stem}.{recipe.content_sha256()[:12]}.tmp{output.suffix}"
                )
                temporary_sidecar = temporary_output.with_suffix(temporary_output.suffix + ".json")
                stream = analysis_stream
                render_offset_ns = 0
                render_source_sha256 = source_hash
                raw_source = _path_from_uri(graph.raw_source_uri) if graph.raw_source_uri else None
                render_width = int(os.environ.get("VIDOVO_RENDER_SPHERE_WIDTH", "5760"))
                if (
                    raw_source is not None
                    and raw_source.suffix.lower() in (".osv", ".insv")
                    and render_width > analysis_stream.width
                ):
                    rendered_start_ns, rendered_end_ns = recipe.rendered_range_ns
                    if plan.graph_id not in raw_hashes:
                        raw_hashes[plan.graph_id] = sha256_file(raw_source)
                    raw_hash = raw_hashes[plan.graph_id]
                    cache_env = os.environ.get("VIDOVO_CACHE_DIR")
                    render_dir = (
                        Path(cache_env) / "render_sources"
                        if cache_env
                        else project.path / "spatial" / "render_sources"
                    )
                    render_path = render_dir / (
                        f"{raw_hash[:16]}_{rendered_start_ns}_{rendered_end_ns}_{render_width}.mp4"
                    )
                    render_meta_path = render_path.with_suffix(render_path.suffix + ".json")
                    if render_path.is_file() and render_meta_path.is_file():
                        render_offset_ns = int(
                            json.loads(render_meta_path.read_text(encoding="utf-8"))[
                                "source_time_offset_ns"
                            ]
                        )
                    else:
                        render_dir.mkdir(parents=True, exist_ok=True)
                        temporary_render = render_path.with_name(
                            f".{render_path.stem}.tmp{render_path.suffix}"
                        )
                        try:
                            rendered_path, render_offset_ns = render_raw_sphere_window(
                                raw_source,
                                temporary_render,
                                start_ns=rendered_start_ns,
                                end_ns=rendered_end_ns,
                                frame_rate=analysis_stream.frame_rate,
                                sphere_width=render_width,
                                work_dir=render_dir,
                                source_frame_count=round(
                                    analysis_stream.duration_ns
                                    * float(analysis_stream.frame_rate)
                                    / 1_000_000_000
                                ),
                            )
                            os.replace(rendered_path, render_path)
                        finally:
                            temporary_render.unlink(missing_ok=True)
                        render_meta_path.write_text(
                            json.dumps(
                                {
                                    "source_uri": raw_source.as_uri(),
                                    "source_time_offset_ns": render_offset_ns,
                                    "source_range_ns": [rendered_start_ns, rendered_end_ns],
                                    "sphere_width": render_width,
                                    "sphere_height": render_width // 2,
                                },
                                indent=2,
                            )
                            + "\n",
                            encoding="utf-8",
                        )
                    stream = stack.enter_context(EquirectangularSphericalStream(render_path))
                    render_source_sha256 = sha256_file(render_path)
                    shot["render_source"] = {
                        "source": str(raw_source),
                        "path": str(render_path),
                        "source_time_offset_ns": render_offset_ns,
                        "width": render_width,
                        "height": render_width // 2,
                        "sha256": render_source_sha256,
                    }
                    plan = plan.model_copy(
                        update={
                            "source_dimensions": (render_width, render_width // 2),
                            "sampling_qa": assess_sampling(
                                camera,
                                (render_width, render_width // 2),
                                plan.aspect_ratio,
                            ),
                        }
                    )
                    shot["plan"] = plan.model_dump(mode="json", by_alias=True)
                reusable = (
                    _reusable_shot(reuse_from_project, plan, recipe)
                    if reuse_from_project is not None and plan.shot_id not in repair_shot_ids
                    else None
                )
                if reusable is not None:
                    previous_output, previous_sidecar, sidecar, frame_count = reusable
                    shutil.copy2(previous_output, temporary_output)
                    shutil.copy2(previous_sidecar, temporary_sidecar)
                    shot["sha256"] = sha256_file(temporary_output)
                    shot["frame_count"] = frame_count
                    shot["cached"] = True
                    shot["reused"] = True
                else:
                    if repair_shot_ids and plan.shot_id not in repair_shot_ids:
                        raise ValueError("untargeted shot has no verified render; include it in the repair selection")
                    if output.exists() and plan.shot_id not in repair_shot_ids:
                        shutil.copy2(output, temporary_output)
                        output_sidecar = output.with_suffix(output.suffix + ".json")
                        if output_sidecar.exists():
                            shutil.copy2(output_sidecar, temporary_sidecar)
                    if render_offset_ns or render_source_sha256 != recipe.asset_sha256:
                        result = render_stream_shot(
                            stream,
                            camera,
                            recipe,
                            temporary_output,
                            source_time_offset_ns=render_offset_ns,
                            source_sha256=render_source_sha256,
                        )
                    else:
                        result = render_stream_shot(stream, camera, recipe, temporary_output)
                    shot["sha256"] = result.sha256
                    shot["frame_count"] = result.frame_count
                    shot["cached"] = result.cached
                    sidecar = json.loads(temporary_sidecar.read_text(encoding="utf-8"))
                sidecar.pop("package_render_recipe_sha256", None)
                temporary_sidecar.write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
                try:
                    technical = validate_mp4_output(
                        temporary_output,
                        expected_width=recipe.output_width,
                        expected_height=recipe.output_height,
                        expected_fps=Fraction(recipe.frame_rate_num, recipe.frame_rate_den),
                        expected_frames=shot["frame_count"],
                        expected_has_audio=stream.has_audio,
                        expected_recipe_sha256=recipe.content_sha256(),
                        expected_output_sha256=shot["sha256"],
                    )
                except Exception as error:
                    technical = {"status": "FAIL", "reasons": [str(error)]}
                technical["gate"] = "technical_qa"
                try:
                    if render_offset_ns:
                        visual = validate_stream_render(
                            stream,
                            camera,
                            recipe,
                            temporary_output,
                            source_time_offset_ns=render_offset_ns,
                        )
                    else:
                        visual = validate_stream_render(stream, camera, recipe, temporary_output)
                except Exception as error:
                    visual = {"gate": "visual_parity", "status": "FAIL", "error": str(error)}
                try:
                    perceptual = evaluate_render_perceptual_qa(
                        temporary_output,
                        shot["frame_count"],
                        camera,
                        plan,
                        graph,
                    )
                except Exception as error:
                    perceptual = {
                        "gate": "perceptual_qa",
                        "status": "FAIL",
                        "error": str(error),
                        "delivery_blocking": True,
                    }
                sidecar["perceptual_qa"] = perceptual
                temporary_sidecar.write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
                shot["quality"] = _quality_payload(technical, visual, perceptual)
                if technical["status"] != "PASS":
                    raise RuntimeError(f"technical_qa failed: {technical.get('reasons')}")
                if visual["status"] != "PASS":
                    raise RuntimeError(f"visual_parity failed: {visual.get('error', visual)}")
                if perceptual["status"] == "FAIL":
                    raise RuntimeError(f"perceptual_qa failed: {perceptual.get('error', perceptual)}")
                shot = _commit_rendered_shot(
                    project,
                    shot,
                    recipe,
                    camera,
                    output,
                    temporary_output,
                )
                shot["render_status"] = "RENDERED"
                shot["status"] = "RENDERED"
                shot["error"] = None
            except Exception as error:
                shot["render_status"] = "FAILED"
                shot["status"] = "FAILED"
                shot["error"] = str(error)
                if shot.get("output") is not None:
                    shot["discarded_output"] = shot["output"]
                if shot.get("sha256") is not None:
                    shot["discarded_sha256"] = shot["sha256"]
                if "quality" not in shot:
                    shot["quality"] = _failed_quality(str(error))
            finally:
                if temporary_output is not None:
                    temporary_output.unlink(missing_ok=True)
                    temporary_output.with_suffix(temporary_output.suffix + ".json").unlink(missing_ok=True)
            shots.append(shot)
            status, proof, receipt_path = _persist_render_checkpoint(
                project,
                payload,
                shots,
                len(selected),
                include_nle,
                full_qa=False,
            )

    status, proof, receipt_path = _persist_render_checkpoint(
        project,
        payload,
        shots,
        len(selected),
        include_nle,
    )
    exports = {}
    if include_nle and status == "DELIVERED":
        delivery = export_project_delivery(project, output_directory / "exports")
        exports = {target: value["path"] for target, value in delivery["exports"].items()}
        status, proof, receipt_path = _persist_render_checkpoint(
            project,
            payload,
            shots,
            len(selected),
            include_nle,
            exports,
            validated_proof=delivery["proof"],
        )
    successful_shots = [shot for shot in shots if shot["render_status"] == "RENDERED"]
    consistency = evaluate_sequence_consistency(
        project,
        successful_shots,
        exports,
        include_nle=include_nle,
    )
    return {
        "status": status,
        "shots": shots,
        "successful_shots": successful_shots,
        "reused_shot_ids": [shot["shot_id"] for shot in successful_shots if shot.get("reused")],
        "proof": proof,
        "exports": exports,
        "receipt": receipt_path,
        "sequence_consistency": consistency,
        "project_path": str(project.path),
    }
