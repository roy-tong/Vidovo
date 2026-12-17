"""Mixed flat + panoramic edit powered by Plan-First Global Director & Selective Rendering.

FIX-001: Removes fixed 1/3 flat vs 2/3 spatial duration split — global candidate quality decides duration.
FIX-002: Removes hardcoded 82/78/84 scores & engine-based role assignments — every candidate carries
         evidence-backed scores, roles, phases and provenance from its real highlight engine.
FIX-003: Plan-first, render-selected-only — runs Spatial & Planar discovery/planning first, merges into
         UnifiedShotPool, selects strictly via Director without appending rejected tail shots, and
         renders ONLY the selected shots.
"""

from __future__ import annotations

import json
import math
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional, Sequence

from agent360.director_v2.event_graph import CrossAssetEventGraph, build_cross_asset_event_graph
from agent360.director_v2.intent import parse_edit_intent_v2
from agent360.director_v2.planner import DirectorSequencePlanV2, plan_director_sequence
from agent360.director_v2.shot_pool import UnifiedShotPool
from agent360.highlight.spatial_v2 import SpatialHighlightEngineV2
from agent360.intent import parse_editing_intent
from agent360.jobs import JobManifest
from agent360.pipeline_router import is_equirectangular_video, route_assets
from agent360.planar.engine import PlanarHighlightEngine
from agent360.planar_pipeline import (
    FlatAsset,
    FlatClip,
    _camera_for_clip,
    _planar_visual_mae,
    _recipe_for_clip,
    _render_clip,
    discover_flat_sources,
    probe_flat_asset,
)
from agent360.qa.gates import (
    assemble_dual_engine_proof,
    evaluate_g0_import_gate,
    evaluate_g1_highlight_gate,
    evaluate_g2_shot_gate,
    evaluate_g3_delivery_gate,
)
from agent360.spatial.cinematography import output_dimensions
from agent360.v2.contracts import CandidateShotV2, EventDescriptorV2, TimeRangeV2
from agent360.v2.recipes import QuaternionTrajectory, ViewpointRecipe
from uep.encoding import default_video_codec
from uep.media import EquirectangularSphericalStream
from uep.planar_transform import PlanarTransformGraph, PlanarTransformKeyframe
from uep.project import RenderRecipe, UEPProject, model_sha256, sha256_file
from uep.project_delivery import export_project_delivery, register_project_shots
from uep.projection import ProjectionDescriptorV2, detect_projection
from uep.quality import validate_mp4_output
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.stream_render import render_stream_shot, validate_stream_render
from uep.validation import _path_from_uri, validate_project


def _aspect_ratio_for_job(job: JobManifest) -> str:
    if job.output.aspect_ratio in ("16:9", "9:16"):
        return job.output.aspect_ratio
    intent = parse_editing_intent(job.task, job.preferences, job.output)
    return intent.aspect_ratio if intent.aspect_ratio in ("16:9", "9:16") else "16:9"


def _build_virtual_camera_from_candidate(
    shot_id: str,
    candidate: CandidateShotV2,
    aspect_ratio: str,
    start_ns: int,
    end_ns: int,
) -> VirtualCamera:
    ar_parts = [int(v) for v in aspect_ratio.split(":")] if ":" in aspect_ratio else [16, 9]
    proj_mode = (
        candidate.framing_recipe.projection_mode
        if isinstance(candidate.framing_recipe, ViewpointRecipe)
        else "rectilinear"
    )
    max_hfov = 168.0 if proj_mode in ("stereographic", "fisheye") else (138.0 if proj_mode == "panini" else 125.0)
    ref_frame = (
        candidate.motion_recipe.reference_frame
        if isinstance(candidate.motion_recipe, QuaternionTrajectory)
        else "horizon"
    )

    keyframes: list[VirtualCameraKeyframe] = []
    has_non_linear = False
    if isinstance(candidate.motion_recipe, QuaternionTrajectory) and candidate.motion_recipe.keyframes:
        for kf in candidate.motion_recipe.keyframes:
            t_ns = max(start_ns, min(end_ns, int(kf.media_time_ns)))
            easing_val = kf.easing if kf.easing in ("linear", "ease_in_out", "cubic_bezier", "hold") else "linear"
            if easing_val != "linear":
                has_non_linear = True
            keyframes.append(
                VirtualCameraKeyframe(
                    media_time_ns=t_ns,
                    quaternion_wxyz=[float(c) for c in kf.quaternion_wxyz],
                    hfov_rad=math.radians(max(32.0, min(max_hfov, float(kf.hfov_deg)))),
                    easing=easing_val,
                )
            )
    if not keyframes:
        hfov_deg = (
            float(candidate.framing_recipe.hfov_deg)
            if isinstance(candidate.framing_recipe, ViewpointRecipe)
            else 90.0
        )
        keyframes = [
            VirtualCameraKeyframe(
                media_time_ns=start_ns,
                quaternion_wxyz=[1.0, 0.0, 0.0, 0.0],
                hfov_rad=math.radians(max(32.0, min(max_hfov, hfov_deg))),
                easing="hold",
            )
        ]

    # Deduplicate timestamps & ensure monotonic order covering [start_ns, end_ns]
    by_t: dict[int, VirtualCameraKeyframe] = {}
    for kf in sorted(keyframes, key=lambda item: item.media_time_ns):
        by_t[kf.media_time_ns] = kf
    ordered = [by_t[t] for t in sorted(by_t)]
    if ordered[0].media_time_ns > start_ns:
        ordered.insert(0, ordered[0].model_copy(update={"media_time_ns": start_ns, "easing": "hold"}))
    if ordered[-1].media_time_ns < end_ns and len(ordered) == 1:
        ordered.append(ordered[-1].model_copy(update={"media_time_ns": end_ns, "easing": "hold"}))
    return VirtualCamera(
        camera_id=f"vcam_{shot_id}",
        reference_frame=ref_frame,
        projection=proj_mode,  # type: ignore[arg-type]
        distortion=0.65 if proj_mode == "fisheye" else 0.0,
        aspect_ratio=(ar_parts[0], ar_parts[1]),
        keyframes=ordered,
        fov_interpolation="eased" if has_non_linear else "linear",
    )


def _align_range_to_fps(start_ns: int, end_ns: int, duration_ns: int, fps: Fraction) -> tuple[int, int]:
    frame_ns = Fraction(1_000_000_000 * fps.denominator, fps.numerator)
    clamped_start = max(0, min(start_ns, max(0, duration_ns - int(frame_ns))))
    clamped_end = max(clamped_start + int(frame_ns), min(end_ns, duration_ns))
    aligned_start = round(math.floor(Fraction(clamped_start) / frame_ns) * frame_ns)
    aligned_end = round(math.floor(Fraction(clamped_end) / frame_ns) * frame_ns)
    if aligned_end <= aligned_start:
        aligned_end = min(duration_ns, aligned_start + round(frame_ns))
    if aligned_end <= aligned_start:
        aligned_start = 0
        aligned_end = min(duration_ns, max(round(frame_ns), duration_ns))
    return int(aligned_start), int(aligned_end)


def _render_selected_spatial_shot(
    *,
    project: UEPProject,
    shot_id: str,
    candidate: CandidateShotV2,
    planned_start_ns: int,
    planned_end_ns: int,
    aspect_ratio: str,
    width: int,
    height: int,
    renders_dir: Path,
) -> dict[str, Any]:
    if not candidate.source_path:
        raise ValueError(f"spatial candidate {candidate.shot_id} missing source_path")
    source_path = Path(candidate.source_path).resolve()
    asset = next((a for a in project.assets() if a.uri == source_path.as_uri()), None)
    if asset is None:
        asset = project.register_asset(source_path)

    with EquirectangularSphericalStream(source_path) as stream:
        fps = stream.frame_rate
        start_ns, end_ns = _align_range_to_fps(planned_start_ns, planned_end_ns, stream.duration_ns, fps)
        camera = _build_virtual_camera_from_candidate(shot_id, candidate, aspect_ratio, start_ns, end_ns)
        recipe = RenderRecipe(
            recipe_id=f"recipe_{shot_id}",
            asset_id=asset.asset_id,
            asset_sha256=asset.sha256,
            camera_id=camera.camera_id,
            virtual_camera_sha256=model_sha256(camera),
            source_range_ns=(start_ns, end_ns),
            handle_before_ns=0,
            handle_after_ns=0,
            output_width=width,
            output_height=height,
            frame_rate_num=fps.numerator,
            frame_rate_den=fps.denominator,
            codec=default_video_codec(),
            backend="cpu-stream-reference",
            backend_version="1.2.0",
        )
        output_path = renders_dir / f"{shot_id}.mp4"
        rendered = render_stream_shot(stream, camera, recipe, output_path)
        visual = validate_stream_render(stream, camera, recipe, output_path)
        technical = validate_mp4_output(
            output_path,
            expected_width=width,
            expected_height=height,
            expected_fps=fps,
            expected_frames=rendered.frame_count,
            expected_has_audio=stream.has_audio,
        )
        technical["gate"] = "technical_qa"
        visual_status = visual.get("status", "PASS")
        tech_status = technical.get("status", "PASS")
        quality = {
            "status": "PASS" if (tech_status == "PASS" and visual_status == "PASS") else "WARNING",
            "technical": technical,
            "visual": visual,
            "perceptual": {
                "schema": "org.ovolab.vidovo.perceptual-qa/1",
                "gate": "perceptual_qa",
                "status": "UNCHECKED",
                "delivery_blocking": False,
            },
            "mean_absolute_error": visual.get("mean_absolute_error"),
            "video_duration_ns": technical.get("video_duration_ns"),
            "audio_duration_ns": technical.get("audio_duration_ns"),
            "av_duration_delta_ns": technical.get("av_duration_delta_ns"),
        }
        return {
            "shot_id": shot_id,
            "clip_instance_id": f"clip_{shot_id}",
            "candidate_id": candidate.shot_id,
            "local_candidate_id": candidate.shot_id,
            "review_id": f"{candidate.asset_id}:{shot_id}",
            "engine": "SPATIAL",
            "spherical_source": str(source_path),
            "output": str(output_path),
            "sha256": rendered.sha256,
            "frame_count": rendered.frame_count,
            "cached": rendered.cached,
            "reused": rendered.cached,
            "render_status": "RENDERED",
            "status": "RENDERED",
            "error": None,
            "camera": camera.model_dump(mode="json", by_alias=True),
            "recipe": recipe.model_dump(mode="json", by_alias=True),
            "quality": quality,
            "event_value": candidate.event_value,
            "shot_quality": candidate.shot_quality,
            "score_provenance": candidate.score_provenance,
        }


def _render_selected_planar_shot(
    *,
    project: UEPProject,
    shot_id: str,
    candidate: CandidateShotV2,
    flat_asset: FlatAsset,
    planned_start_ns: int,
    planned_end_ns: int,
    aspect_ratio: str,
    width: int,
    height: int,
    renders_dir: Path,
    transform_graph: Optional[PlanarTransformGraph] = None,
) -> dict[str, Any]:
    start_ns = max(0, min(planned_start_ns, max(0, flat_asset.duration_ns - 800_000_000)))
    end_ns = max(start_ns + 800_000_000, min(planned_end_ns, flat_asset.duration_ns))
    if end_ns > flat_asset.duration_ns:
        end_ns = flat_asset.duration_ns
        start_ns = max(0, end_ns - min(end_ns, 800_000_000))
    clip = FlatClip(asset=flat_asset, start_ns=start_ns, end_ns=end_ns, score=candidate.event_value)
    output_path = renders_dir / f"{shot_id}.mp4"
    rendered = _render_clip(clip, output_path, flat_asset.frame_rate, width, height)

    if transform_graph is not None:
        project.save_planar_transform(transform_graph.model_copy(update={"transform_id": f"ptg_{shot_id}"}))
    else:
        project.save_planar_transform(
            PlanarTransformGraph(
                transform_id=f"ptg_{shot_id}",
                asset_id=flat_asset.asset_id,
                source_width=flat_asset.width,
                source_height=flat_asset.height,
                output_width=width,
                output_height=height,
                framing_mode="STATIC_CROP",
                motion_mode="PRESERVE",
                keyframes=[
                    PlanarTransformKeyframe(media_time_ns=0, cx=0.5, cy=0.5, width=1.0, height=1.0),
                    PlanarTransformKeyframe(
                        media_time_ns=max(1, rendered["duration_ns"]),
                        cx=0.5,
                        cy=0.5,
                        width=1.0,
                        height=1.0,
                    ),
                ],
            )
        )

    asset = next((a for a in project.assets() if a.uri == flat_asset.path.resolve().as_uri()), None)
    if asset is None:
        asset = project.register_asset(flat_asset.path)
    camera = _camera_for_clip(shot_id, aspect_ratio)
    recipe = _recipe_for_clip(
        shot_id,
        asset,
        camera,
        rendered["duration_ns"],
        width,
        height,
        flat_asset.frame_rate,
    )
    mae = _planar_visual_mae(
        flat_asset.path,
        output_path,
        rendered["start_frame"],
        rendered["frame_count"],
        flat_asset.frame_rate,
        width,
        height,
    )
    sidecar = {
        "schema": "uep.render-result/1",
        "render_recipe_sha256": recipe.content_sha256(),
        "output_sha256": rendered["sha256"],
        "frame_count": rendered["frame_count"],
        "backend": recipe.backend,
        "backend_version": recipe.backend_version,
        "source": "flat_video_trim",
        "audio": "PRESERVED_AAC" if flat_asset.has_audio else "NOT_PRESENT",
        "effective_horizontal_samples": 0,
        "perceptual_qa": {
            "schema": "org.ovolab.vidovo.perceptual-qa/1",
            "gate": "perceptual_qa",
            "status": "UNCHECKED",
            "delivery_blocking": False,
        },
    }
    output_path.with_suffix(output_path.suffix + ".json").write_text(
        json.dumps(sidecar, indent=2) + "\n", encoding="utf-8"
    )
    technical = rendered["technical"]
    quality = {
        "status": "PASS" if mae <= 20.0 else "WARNING",
        "technical": technical,
        "visual": {
            "gate": "visual_parity",
            "status": "PASS" if mae <= 20.0 else "WARNING",
            "mean_absolute_error": mae,
            "threshold": 20.0,
            "method": "sampled_rgb_mae_after_planar_crop",
        },
        "perceptual": sidecar["perceptual_qa"],
        "mean_absolute_error": mae,
        "video_duration_ns": rendered["duration_ns"],
        "audio_duration_ns": technical.get("audio_duration_ns"),
        "av_duration_delta_ns": technical.get("av_duration_delta_ns"),
    }
    return {
        "shot_id": shot_id,
        "clip_instance_id": f"clip_{shot_id}",
        "candidate_id": candidate.shot_id,
        "local_candidate_id": candidate.shot_id,
        "review_id": f"{flat_asset.asset_id}:{shot_id}",
        "engine": "PLANAR",
        "spherical_source": str(flat_asset.path),
        "output": str(output_path),
        "sha256": rendered["sha256"],
        "frame_count": rendered["frame_count"],
        "cached": False,
        "reused": False,
        "render_status": "RENDERED",
        "status": "RENDERED",
        "error": None,
        "camera": camera.model_dump(mode="json", by_alias=True),
        "recipe": recipe.model_dump(mode="json", by_alias=True),
        "quality": quality,
        "event_value": candidate.event_value,
        "shot_quality": candidate.shot_quality,
        "score_provenance": candidate.score_provenance,
    }


def plan_mixed_candidates(
    planar_paths: Sequence[Path],
    spatial_paths: Sequence[Path],
    job: JobManifest,
    *,
    aspect_ratio: str = "16:9",
) -> dict[str, Any]:
    """FIX-001/002/003: Plan-first discovery across Spatial + Planar engines with global Director optimization.

    - Zero hardcoded engine duration ratios (no 1/3 vs 2/3 split)
    - Zero hardcoded 82/78/84 scores or engine-based roles
    - Zero rendering of unselected shots
    - Zero tail-appending of rejected shots
    """
    legacy_intent = parse_editing_intent(job.task, job.preferences, job.output)
    intent_v2 = parse_edit_intent_v2(
        job.task,
        target_duration_seconds=(
            int(legacy_intent.target_duration_ns // 1_000_000_000)
            if legacy_intent.target_duration_ns
            else None
        ),
        aspect_ratio=aspect_ratio if aspect_ratio in ("16:9", "9:16", "1:1") else "16:9",
        preferences={
            **job.preferences,
            "max_shots": legacy_intent.max_shots,
        },
    )

    planar_engine = PlanarHighlightEngine()
    spatial_engine = SpatialHighlightEngineV2()

    all_events: list[EventDescriptorV2] = []
    all_candidates: list[CandidateShotV2] = []
    flat_assets_by_id: dict[str, FlatAsset] = {}
    planar_transforms_by_shot: dict[str, PlanarTransformGraph] = {}
    projections_by_path: dict[str, ProjectionDescriptorV2] = {}

    for idx, p in enumerate(planar_paths):
        resolved = p.resolve()
        flat_asset = probe_flat_asset(resolved)
        asset_id = f"planar_{idx:03d}_{flat_asset.asset_id}"
        flat_asset.asset_id = asset_id
        flat_assets_by_id[asset_id] = flat_asset
        desc = detect_projection(resolved, asset_id=asset_id)
        projections_by_path[str(resolved)] = desc
        doc = planar_engine.run_document(
            resolved,
            desc,
            scene_profile=intent_v2.scene_profile,
            aspect_ratio=aspect_ratio,
            user_goal=job.task,
            target_duration_ns=intent_v2.target_duration_ns,
        )
        all_events.extend(doc.events)
        # Prefix shot_id with asset_id to guarantee global uniqueness across batch assets
        for cand, ptg in zip(doc.candidate_shots, doc.transform_graphs):
            unique_id = f"{asset_id}__{cand.shot_id}"
            unique_cand = cand.model_copy(
                update={
                    "shot_id": unique_id,
                    "event_id": f"{asset_id}__{cand.event_id}",
                    "asset_id": asset_id,
                    "source_path": str(resolved),
                }
            )
            all_candidates.append(unique_cand)
            planar_transforms_by_shot[unique_id] = ptg

    for idx, p in enumerate(spatial_paths):
        resolved = p.resolve()
        asset_id = f"spatial_{idx:03d}_{resolved.stem[:32]}"
        desc = detect_projection(resolved, asset_id=asset_id)
        projections_by_path[str(resolved)] = desc
        events, _hls, cands = spatial_engine.produce_candidates(
            resolved,
            desc,
            scene_profile=intent_v2.scene_profile,
            aspect_ratio=aspect_ratio,
            user_goal=job.task,
            target_duration_ns=intent_v2.target_duration_ns,
        )
        all_events.extend(events)
        for cand in cands:
            unique_id = f"{asset_id}__{cand.shot_id}"
            all_candidates.append(
                cand.model_copy(
                    update={
                        "shot_id": unique_id,
                        "event_id": f"{asset_id}__{cand.event_id}",
                        "asset_id": asset_id,
                        "source_path": str(resolved),
                    }
                )
            )

    from agent360.director_v2.creative_director import build_causal_creative_brief
    from agent360.director_v2.production_bridge import enrich_candidates_with_measured_dynamics
    from agent360.director_v2.rhythm_and_sound import plan_five_axis_rhythm_timeline
    from agent360.director_v2.sequence_groups import plan_shot_groups
    from agent360.editing_skills.registry import EditingSkillRegistry
    from agent360.qa.multi_level_critic import run_multi_level_director_rework

    all_candidates = enrich_candidates_with_measured_dynamics(all_candidates)
    pool = UnifiedShotPool()
    by_id: dict[str, CandidateShotV2] = {}
    for cand in all_candidates:
        enriched = pool.add(cand)
        by_id[enriched.shot_id] = enriched

    enriched_list = list(by_id.values())
    brief = build_causal_creative_brief(intent_v2, enriched_list)
    shot_group_plan = plan_shot_groups(brief, enriched_list, intent=intent_v2)

    event_graph = build_cross_asset_event_graph(all_events) if all_events else None
    plan: DirectorSequencePlanV2 = plan_director_sequence(
        pool,
        intent_v2,
        event_graph=event_graph,
    )

    # Pre-render Multi-Level Critic & 5-Axis Rhythm pass over selected candidates
    selected_cands = [by_id[ps.shot_id] for ps in plan.shots if ps.shot_id in by_id]
    rhythm_plan = None
    if selected_cands:
        skill_reg = EditingSkillRegistry.load_default()
        rework_pre = run_multi_level_director_rework(
            selected_cands,
            brief,
            candidate_pool=enriched_list,
            required_subjects=intent_v2.include_subjects,
            skill_registry=skill_reg,
        )
        for rev_c in rework_pre.revised_shots:
            by_id[rev_c.shot_id] = rev_c
        rhythm_plan, _ = plan_five_axis_rhythm_timeline(rework_pre.revised_shots, brief)

    return {
        "intent": intent_v2,
        "brief": brief,
        "shot_group_plan": shot_group_plan,
        "rhythm_plan": rhythm_plan,
        "plan": plan,
        "candidates_by_id": by_id,
        "total_planned_candidates": len(all_candidates),
        "flat_assets_by_id": flat_assets_by_id,
        "planar_transforms_by_shot": planar_transforms_by_shot,
        "projections_by_path": projections_by_path,
    }


def execute_mixed_edit(job: JobManifest, workspace: Path, cancelled, report) -> dict:
    from agent360.job_executor import finalize_delivery

    workspace.mkdir(parents=True, exist_ok=True)
    source = Path(job.source_directory).resolve()
    all_videos = discover_flat_sources(source)
    routing = route_assets(all_videos, policy="best_effort")

    flat_paths = [Path(item.path) for item in routing.planar_assets]
    spatial_paths = [Path(item.path) for item in routing.spatial_assets]
    if not flat_paths:
        flat_paths = [path for path in all_videos if is_equirectangular_video(path) is False]
    if not spatial_paths:
        spatial_paths = [path for path in all_videos if is_equirectangular_video(path) is True]
    if not flat_paths:
        raise ValueError("mixed edit requires at least one non-panoramic flat video source")
    if not spatial_paths:
        raise ValueError("mixed edit requires at least one panoramic spatial video source")

    aspect_ratio = _aspect_ratio_for_job(job)
    width, height = output_dimensions(aspect_ratio)

    report("UNDERSTAND", 0.20)
    if cancelled():
        return {"status": "PARTIAL", "error": "cancelled", "artifacts": [], "receipt_refs": []}

    # Phase 1 & 2: Plan-First Global Discovery & Director Selection (ZERO unselected rendering!)
    planned_bundle = plan_mixed_candidates(
        flat_paths,
        spatial_paths,
        job,
        aspect_ratio=aspect_ratio,
    )
    plan: DirectorSequencePlanV2 = planned_bundle["plan"]
    candidates_by_id: dict[str, CandidateShotV2] = planned_bundle["candidates_by_id"]
    flat_assets_by_id: dict[str, FlatAsset] = planned_bundle["flat_assets_by_id"]
    planar_transforms_by_shot: dict[str, PlanarTransformGraph] = planned_bundle["planar_transforms_by_shot"]
    projections_by_path: dict[str, ProjectionDescriptorV2] = planned_bundle["projections_by_path"]

    if not plan.shots:
        return {
            "status": "PARTIAL",
            "error": "mixed edit director selected no shots",
            "artifacts": [],
            "receipt_refs": [],
        }

    report("PLAN", 0.45)
    project_path = workspace / "project.uep"
    project = (
        UEPProject.open(project_path)
        if (project_path / "manifest.json").is_file()
        else UEPProject.create(project_path, job.task)
    )
    renders_dir = workspace / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)

    # Phase 3: Render ONLY Director-selected shots (FIX-003)
    rendered_shots: list[dict[str, Any]] = []
    flat_shot_ids: list[str] = []
    spatial_shot_ids: list[str] = []
    candidates_for_review: list[dict[str, Any]] = []

    for idx, planned_shot in enumerate(plan.shots):
        if cancelled():
            return {"status": "PARTIAL", "error": "cancelled", "artifacts": [], "receipt_refs": []}
        cand = candidates_by_id[planned_shot.shot_id]
        render_shot_id = f"mixed_{idx + 1:03d}_{planned_shot.engine.lower()}"
        if planned_shot.engine == "PLANAR":
            shot_dict = _render_selected_planar_shot(
                project=project,
                shot_id=render_shot_id,
                candidate=cand,
                flat_asset=flat_assets_by_id[cand.asset_id],
                planned_start_ns=planned_shot.planned_start_ns,
                planned_end_ns=planned_shot.planned_end_ns,
                aspect_ratio=aspect_ratio,
                width=width,
                height=height,
                renders_dir=renders_dir,
                transform_graph=planar_transforms_by_shot.get(cand.shot_id),
            )
            flat_shot_ids.append(render_shot_id)
        else:
            shot_dict = _render_selected_spatial_shot(
                project=project,
                shot_id=render_shot_id,
                candidate=cand,
                planned_start_ns=planned_shot.planned_start_ns,
                planned_end_ns=planned_shot.planned_end_ns,
                aspect_ratio=aspect_ratio,
                width=width,
                height=height,
                renders_dir=renders_dir,
            )
            spatial_shot_ids.append(render_shot_id)

        rendered_shots.append(shot_dict)
        candidates_for_review.append(
            {
                "candidate_id": cand.shot_id,
                "shot_id": render_shot_id,
                "engine": planned_shot.engine,
                "assigned_role": planned_shot.assigned_role,
                "event": {"type": cand.categories[0] if cand.categories else "highlight", "description": planned_shot.sequence_value.rationale},
                "source_range_ns": [planned_shot.planned_start_ns, planned_shot.planned_end_ns],
                "status": "SELECTED",
                "asset_id": cand.asset_id,
                "event_value": planned_shot.event_value,
                "shot_quality": planned_shot.shot_quality,
                "score_provenance": cand.score_provenance,
            }
        )

    report("RENDER", 0.75)
    register_project_shots(project, rendered_shots)
    for asset in project.assets():
        if not asset.projection_ref:
            src_path = _path_from_uri(asset.uri)
            if src_path.is_file():
                cached_desc = projections_by_path.get(str(src_path.resolve()))
                desc = (
                    cached_desc.model_copy(update={"asset_id": asset.asset_id})
                    if cached_desc is not None
                    else detect_projection(src_path, asset_id=asset.asset_id)
                )
                project.save_asset_projection(asset.asset_id, desc)

    exports = {}
    proof = validate_project(project)
    if job.output.include_uep:
        delivery = export_project_delivery(project, workspace / "exports")
        exports = {target: value["path"] for target, value in delivery["exports"].items()}
        proof = delivery["proof"]

    director_plan_path = renders_dir / "director_sequence_plan.json"
    director_plan_path.write_text(
        plan.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8"
    )
    dual_proof = assemble_dual_engine_proof(
        job.job_id,
        g0=evaluate_g0_import_gate(
            actionable_count=len(routing.spatial_assets) + len(routing.planar_assets) + len(routing.stitch_assets),
            blocked_assets=[item.model_dump(mode="json") for item in routing.blocked_assets],
            skipped_assets=[item.model_dump(mode="json") for item in routing.skipped_assets],
        ),
        g1=evaluate_g1_highlight_gate(planned_bundle["total_planned_candidates"], len(rendered_shots)),
        g2=evaluate_g2_shot_gate([], len(rendered_shots)),
        g3=evaluate_g3_delivery_gate(
            rendered_files_exist=bool(rendered_shots),
            technical_qa_passed=proof["gates"]["technical_qa"] == "PASS",
            uep_integrity_passed=proof["gates"]["schema_integrity"] == "PASS",
        ),
        rendered_artifact_exists=bool(rendered_shots),
        user_accepted=False,
        projection_summary=[
            {"path": item.path, "route": item.route, "projection": item.projection_type}
            for item in [*routing.spatial_assets, *routing.planar_assets, *routing.stitch_assets]
        ],
    )
    dual_proof_path = renders_dir / "dual_engine_proof.json"
    dual_proof_path.write_text(dual_proof.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8")

    receipt_path = renders_dir / "mixed_render_delivery.json"
    unrendered_count = max(0, planned_bundle["total_planned_candidates"] - len(rendered_shots))
    receipt_path.write_text(
        json.dumps(
            {
                "schema": "org.ovolab.vidovo.mixed-render-delivery/1",
                "status": "DELIVERED",
                "planning_mode": "plan_first_render_selected",
                "duration_allocation_mode": "global_candidate_quality",
                "total_planned_candidates": planned_bundle["total_planned_candidates"],
                "unrendered_rejected_candidates": unrendered_count,
                "shot_count": len(rendered_shots),
                "shot_ids": [shot["shot_id"] for shot in rendered_shots],
                "flat_shot_ids": flat_shot_ids,
                "spatial_shot_ids": spatial_shot_ids,
                "director_plan": str(director_plan_path),
                "dual_engine_proof": str(dual_proof_path),
                "exports": {target: str(path) for target, path in exports.items()},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    from agent360.director_v2.production_bridge import audit_rendered_shots_with_director

    selected_post_cands = [
        candidates_by_id[ps.shot_id]
        for ps in plan.shots
        if ps.shot_id in candidates_by_id
    ]
    director_audit = audit_rendered_shots_with_director(
        rendered_shots,
        job=job,
        renders_dir=renders_dir,
        selected_candidates=selected_post_cands or None,
        candidate_pool=list(candidates_by_id.values()),
        brief=planned_bundle.get("brief"),
        group_plan=planned_bundle.get("shot_group_plan"),
        rhythm_plan=planned_bundle.get("rhythm_plan"),
    )
    receipts = [str(dual_proof_path), str(receipt_path)]
    render_result = {
        "status": "DELIVERED",
        "shots": rendered_shots,
        "successful_shots": rendered_shots,
        "proof": proof,
        "exports": exports,
        "receipt": str(receipt_path),
        "project_path": str(project.path),
        "rhythm_sound_plan": director_audit["rhythm_sound_plan"],
        "film_critic": director_audit["film_critic"],
        "pixel_verification": director_audit["pixel_verification"],
        "color_match_plan": director_audit["color_match_plan"],
    }
    result = finalize_delivery(
        job,
        workspace,
        rendered_shots,
        candidates_for_review,
        [],
        receipts,
        project=project,
        render_result=render_result,
    )
    result["project_path"] = str(project.path)
    return result
