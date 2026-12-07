from __future__ import annotations

import json
import re
import time
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

import agent360.job_executor as legacy_executor
from agent360.jobs import ArtifactRef, JobManifest
from agent360.spatial.planning import ShotIntent, generate_viewpoint_candidates, rank_viewpoint_candidates
from agent360.spatial.render import source_range_for_plan
from agent360.spatial.workflows import NAMESPACE, render_selected_project_shots
from uep.media import EquirectangularSphericalStream
from uep.project import UEPProject, sha256_file


def _asset_key(asset_id: str, index: int) -> str:
    normalized = re.sub(r"[^a-z0-9_-]+", "_", asset_id.casefold()).strip("_")
    return f"{normalized or 'asset'}_{index + 1:03d}"


def _target_for_candidate(graph, candidate: dict) -> str:
    start_ns, end_ns = candidate["source_range_ns"]
    overlaps = []
    for obj in graph.objects:
        count = sum(
            start_ns <= observation.media_time_ns < end_ns
            for track in obj.tracks
            for observation in track.observations
        )
        if count:
            overlaps.append((-count, obj.object_id))
    return min(overlaps)[1] if overlaps else "scene_anchor"


def execute_spatial_edit(job: JobManifest, workspace: Path, cancelled, report) -> dict:
    started = time.monotonic()

    def checked_report(stage, progress):
        legacy_executor.check_budget(job, workspace, stage, time.monotonic() - started)
        report(stage, progress)

    workspace.mkdir(parents=True, exist_ok=True)
    project_path = workspace / "project.uep"
    project = (
        UEPProject.open(project_path)
        if (project_path / "manifest.json").is_file()
        else UEPProject.create(project_path, job.task)
    )
    job.stage_refs["project_path"] = str(project.path)
    artifacts = []
    receipts = []
    assets = [
        asset
        for asset in legacy_executor.discover_media(Path(job.source_directory))
        if asset.brand in ("dji", "insta360")
    ]
    if not assets:
        raise ValueError("no supported DJI or Insta360 RAW assets found")

    intent = legacy_executor.parse_editing_intent(job.task, job.preferences, job.output)
    all_plan_candidates = []
    budget_receipts = []
    graph_document_ids = {}
    candidates_for_review = []
    used_target_duration_ns = 0
    checked_report("ANALYZE", 0.15)
    for index, asset in enumerate(assets):
        if cancelled():
            return {"status": "PARTIAL", "artifacts": artifacts, "receipt_refs": receipts}
        key = _asset_key(asset.asset_id, index)
        workspace_asset = workspace / "assets" / key
        workspace_asset.mkdir(parents=True, exist_ok=True)
        raw_receipt = legacy_executor.process_raw_asset(
            asset,
            workspace_asset,
            frame_count=None,
            render_diagnostic=False,
        )
        receipts.append(str(workspace_asset / "workflow-receipt.json"))
        spherical = Path(raw_receipt["sphere"])
        sphere_sha256 = sha256_file(spherical)
        analysis = legacy_executor.analyze_spherical_asset(
            spherical,
            asset.asset_id,
            sphere_sha256,
            workspace_asset,
            cancelled=cancelled,
        )
        if analysis["status"] != "DELIVERED":
            return {"status": "PARTIAL", "artifacts": artifacts, "receipt_refs": receipts}
        checked_report("DISCOVER", 0.4)
        pool = analysis["pool"]
        sensors = legacy_executor._sensors_for_asset(asset, workspace_asset)
        motion = legacy_executor.motion_candidates(sensors)
        joint = legacy_executor.merge_candidate_events([*pool["candidates"], *motion])
        (workspace_asset / "joint_candidates.json").write_text(
            json.dumps({"schema": "uep.joint-candidate-pool/1", "candidates": joint}, indent=2) + "\n",
            encoding="utf-8",
        )
        graph = legacy_executor.build_spatial_graph_from_tracking(
            asset_id=asset.asset_id,
            source_asset_hash=sphere_sha256,
            tracking_report=analysis["tracking"],
            graph_id=f"graph_{key}",
            source_uri=spherical.resolve().as_uri(),
        )
        graph_document_id = f"spatial_graph_{key}_r{graph.graph_revision}"
        graph_document_ids[graph.graph_id] = graph_document_id
        project.save_extension(
            NAMESPACE,
            graph_document_id,
            graph.model_dump(mode="json", by_alias=True),
        )
        project.save_extension(
            NAMESPACE,
            f"spatial_graph_latest_{key}",
            {"graph_id": graph.graph_id, "document_id": graph_document_id},
        )
        coverage = analysis.get("coverage") or {
            key: analysis[key]
            for key in (
                "source_duration_ns",
                "planned_temporal_coverage",
                "analyzed_ranges_ns",
                "completed_segments",
                "status",
            )
            if key in analysis
        }
        coverage_document_id = f"analysis_coverage_{key}"
        project.save_extension(NAMESPACE, coverage_document_id, coverage)
        for candidate in pool["candidates"]:
            local_candidate_id = candidate["candidate_id"]
            candidate["local_candidate_id"] = local_candidate_id
            candidate["review_id"] = f"{asset.asset_id}:{local_candidate_id}"
        remaining_target_ns = (
            intent.target_duration_ns - used_target_duration_ns
            if intent.target_duration_ns is not None
            else None
        )
        if remaining_target_ns is not None and remaining_target_ns <= 0:
            pool = deepcopy(pool)
            pool["selected_highlights"] = []
            pool["selection_status"] = "INFERRED"
            pool["selection_receipt"] = {
                "duration": {
                    "status": "TARGET_BUDGET_EXHAUSTED",
                    "target_duration_ns": intent.target_duration_ns,
                    "remaining_target_duration_ns": 0,
                }
            }
        else:
            asset_intent = intent.model_copy(
                update={"target_duration_ns": remaining_target_ns}
            )
            pool = legacy_executor.select_highlights(pool, asset_intent, graph)
        pool["global_target_duration_ns"] = intent.target_duration_ns
        pool["remaining_target_duration_ns"] = remaining_target_ns
        pool_path = workspace_asset / "candidate_pool.json"
        pool_path.write_text(json.dumps(pool, indent=2) + "\n", encoding="utf-8")
        pool_document_id = f"candidate_pool_{key}"
        project.save_extension(NAMESPACE, pool_document_id, pool)
        checked_report("PLAN", 0.55)
        if intent.target_duration_ns is not None and pool["selected_highlights"]:
            with EquirectangularSphericalStream(spherical) as stream:
                source_duration_ns = stream.duration_ns
                source_frame_rate = stream.frame_rate
        else:
            source_duration_ns = None
            source_frame_rate = None
        frame_duration_ns = (
            Fraction(1_000_000_000 * source_frame_rate.denominator, source_frame_rate.numerator)
            if source_frame_rate is not None
            else None
        )
        asset_plan_candidates = []
        asset_budget_entries = []
        for candidate in pool["selected_highlights"]:
            candidate_budget_ns = remaining_target_ns
            budget_excluded = (
                candidate_budget_ns is not None
                and candidate_budget_ns < frame_duration_ns
            )
            exclusion_reason = (
                f"TARGET_BUDGET_EXHAUSTED: remaining {candidate_budget_ns}ns is less than "
                f"one output frame ({frame_duration_ns}ns)"
                if budget_excluded
                else None
            )
            target_subject = _target_for_candidate(graph, candidate)
            generated = generate_viewpoint_candidates(
                graph,
                target_subject,
                aspect_ratio=intent.aspect_ratio,
                source_range_ns=tuple(candidate["source_range_ns"]),
                candidate_id=candidate["candidate_id"],
                review_id=candidate["review_id"],
                target_duration_ns=None if budget_excluded else candidate_budget_ns,
            )
            generated = rank_viewpoint_candidates(
                generated,
                graph,
                intent=ShotIntent(
                    target_subject=target_subject,
                    narrative_intent=intent.style or "highlight",
                    camera_action=intent.camera_action,
                    aspect_ratio=intent.aspect_ratio,
                ),
            )
            aligned_duration_ns = None
            for plan_candidate in generated:
                selected = (
                    plan_candidate.plan.camera_action == intent.camera_action
                    and plan_candidate.constraint_status == "SATISFIED"
                    and not budget_excluded
                )
                if selected and candidate_budget_ns is not None:
                    planned_source_range = source_range_for_plan(
                        plan_candidate.plan,
                        source_duration_ns,
                        source_frame_rate,
                    )
                    aligned_duration_ns = planned_source_range[1] - planned_source_range[0]
                    used_target_duration_ns += aligned_duration_ns
                    remaining_target_ns -= aligned_duration_ns
                asset_plan_candidates.append(
                    plan_candidate.model_copy(
                        update={
                            "selected": selected,
                            "budget_status": (
                                "EXCLUDED" if budget_excluded else plan_candidate.budget_status
                            ),
                            "exclusion_reason": (
                                exclusion_reason if budget_excluded else plan_candidate.exclusion_reason
                            ),
                        }
                    )
                )
            asset_budget_entries.append(
                {
                    "review_id": candidate["review_id"],
                    "budget_status": "EXCLUDED" if budget_excluded else "INCLUDED",
                    "remaining_before_ns": candidate_budget_ns,
                    "frame_aligned_duration_ns": aligned_duration_ns,
                    "remaining_after_ns": remaining_target_ns,
                    "exclusion_reason": exclusion_reason,
                }
            )
            candidates_for_review.append(candidate)
        pool["actual_remaining_target_duration_ns"] = remaining_target_ns
        pool["planning_budget_receipt"] = {
            "target_duration_ns": intent.target_duration_ns,
            "candidates": asset_budget_entries,
        }
        pool_path.write_text(json.dumps(pool, indent=2) + "\n", encoding="utf-8")
        project.save_extension(NAMESPACE, pool_document_id, pool)
        plan_document_id = f"shot_plans_{key}"
        plan_payload = {
            "schema": "org.ovolab.vidovo.shot-plan-set/1",
            "asset_id": asset.asset_id,
            "graph_document_id": graph_document_id,
            "graph_document_ids": {graph.graph_id: graph_document_id},
            "candidate_pool_document_id": pool_document_id,
            "analysis_coverage_document_id": coverage_document_id,
            "budget_receipt": {
                "target_duration_ns": intent.target_duration_ns,
                "remaining_target_duration_ns": remaining_target_ns,
                "used_target_duration_ns": used_target_duration_ns,
                "candidates": asset_budget_entries,
            },
            "candidates": [
                candidate.model_dump(mode="json", by_alias=True)
                for candidate in asset_plan_candidates
            ],
        }
        project.save_extension(NAMESPACE, plan_document_id, plan_payload)
        all_plan_candidates.extend(plan_payload["candidates"])
        budget_receipts.append(plan_payload["budget_receipt"])
        artifacts.extend(
            [
                ArtifactRef(
                    artifact_id=f"{key}_pool",
                    kind="candidate_pool",
                    uri=str(pool_path),
                    status="AVAILABLE",
                ),
                ArtifactRef(
                    artifact_id=f"{key}_graph",
                    kind="spatial_graph",
                    uri=str(project.path / "extensions" / NAMESPACE / f"{graph_document_id}.json"),
                    status="AVAILABLE",
                ),
                ArtifactRef(
                    artifact_id=f"{key}_shot_plans",
                    kind="shot_plans",
                    uri=str(project.path / "extensions" / NAMESPACE / f"{plan_document_id}.json"),
                    status="AVAILABLE",
                ),
                ArtifactRef(
                    artifact_id=f"{key}_analysis_coverage",
                    kind="analysis_coverage",
                    uri=str(project.path / "extensions" / NAMESPACE / f"{coverage_document_id}.json"),
                    status="AVAILABLE",
                ),
            ]
        )

    first_graph_document_id = next(iter(graph_document_ids.values()), None)
    project.save_extension(
        NAMESPACE,
        "shot_plans",
        {
            "schema": "org.ovolab.vidovo.shot-plan-set/1",
            "graph_document_id": first_graph_document_id,
            "graph_document_ids": graph_document_ids,
            "budget_receipts": budget_receipts,
            "candidates": all_plan_candidates,
        },
    )
    job.stage_refs["shot_plans"] = str(
        project.path / "extensions" / NAMESPACE / "shot_plans.json"
    )
    checked_report("RENDER", 0.75)
    render_result = render_selected_project_shots(
        project,
        workspace / "renders",
        include_nle=job.output.include_uep,
    )
    receipts.append(render_result["receipt"])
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
    return result
