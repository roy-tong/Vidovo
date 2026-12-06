from __future__ import annotations

import json
import time
from fractions import Fraction
from pathlib import Path

from agent360.jobs import ArtifactRef, JobManifest, OutputTarget
from agent360.spatial.graph import build_spatial_graph_from_tracking
from agent360.spatial.persistence import load_or_build_graph
from agent360.spatial.viewport import ViewportRequest, render_viewport_evidence
from uep.backends import extract_openosv_imu
from uep.discovery import write_candidate_pool
from uep.editing import assemble_reel, build_shot_plan, render_shot, validate_reel
from uep.ingest import discover_media
from uep.media import EquirectangularSphericalStream
from uep.motion import merge_candidate_events, motion_candidates
from uep.project import UEPProject
from uep.project_delivery import create_project_from_shots, export_project_delivery
from uep.raw_workflow import process_raw_asset
from uep.review import review_candidates
from uep.review_report import write_review_report
from uep.sensors import OpenOSVSensorStream, TelemetrySensorStream
from uep.tracking import WHITE_TARGET, track_spherical_subjects
from uep.validation import _path_from_uri
from uep.viewpoints import viewpoint_candidates


def check_budget(job: JobManifest, workspace: Path, stage: str, elapsed_seconds: float) -> None:
    if stage in ("ANALYZE", "DISCOVER", "PLAN") and job.budget.max_analysis_seconds is not None:
        if elapsed_seconds > job.budget.max_analysis_seconds:
            raise TimeoutError(f"analysis budget exceeded: {elapsed_seconds:.3f}s")
    if stage in ("RENDER", "VALIDATE") and job.budget.max_render_seconds is not None:
        if elapsed_seconds > job.budget.max_render_seconds:
            raise TimeoutError(f"render budget exceeded: {elapsed_seconds:.3f}s")
    if job.budget.max_disk_bytes is not None and workspace.exists():
        size = sum(path.stat().st_size for path in workspace.rglob("*") if path.is_file())
        if size > job.budget.max_disk_bytes:
            raise ValueError(f"disk budget exceeded: {size} bytes")


def output_dimensions(output: OutputTarget) -> tuple[int, int]:
    return (1080, 1920) if output.aspect_ratio == "9:16" else (1920, 1080)


def build_discovery_pool(visual_candidates, sensor_candidates, graph) -> dict:
    candidates = []
    for source in [*visual_candidates, *sensor_candidates]:
        signal = source["event"]["type"]
        candidates.append(
            {
                **source,
                "event": {"type": "UNKNOWN", "description": "Unverified candidate signal"},
                "source_signals": [signal],
                "spatial_graph_id": graph.graph_id,
                "graph_revision": graph.graph_revision,
                "status": "UNKNOWN",
            }
        )
    return {
        "schema": "org.ovolab.vidovo.discovery-pool/1",
        "spatial_graph_id": graph.graph_id,
        "graph_revision": graph.graph_revision,
        "candidates": candidates,
        "selected_highlights": [],
        "selection_status": "NOT_STARTED",
    }


def _sensors_for_asset(asset, workspace: Path):
    source = _path_from_uri(asset.source_uris[0])
    if asset.brand == "insta360":
        return TelemetrySensorStream.from_file(source)
    imu_path = workspace / "imu-dense.csv"
    if not imu_path.exists():
        extract_openosv_imu(source, imu_path)
    return OpenOSVSensorStream.from_csv(imu_path)


def finalize_delivery(
    job: JobManifest,
    workspace: Path,
    shots: list,
    candidates_for_review: list,
    artifacts=None,
    receipts=None,
) -> dict:
    artifacts = list(artifacts or [])
    receipts = list(receipts or [])
    if not shots:
        return {
            "status": "PARTIAL",
            "error": "No candidates were selected; no shots or project outputs were rendered.",
            "artifacts": artifacts,
            "receipt_refs": receipts,
        }
    if job.output.individual_clips:
        for shot in shots:
            artifacts.append(
                ArtifactRef(
                    artifact_id=shot["shot_id"],
                    kind="mp4",
                    uri=shot["output"],
                    status="AVAILABLE",
                )
            )
    validation = {"status": "PASS"}
    target_ns = job.output.target_duration_seconds * 1_000_000_000 if job.output.target_duration_seconds else None
    reel = None
    if job.output.highlight_reel:
        reel = assemble_reel(shots, workspace / "highlight_reel.mp4", target_ns)
        validation = validate_reel(reel, len(shots), Fraction(25))
        review_path = write_review_report(workspace / "review.html", shots, reel, candidates_for_review)
        artifacts.extend(
            [
                ArtifactRef(
                    artifact_id="highlight_reel",
                    kind="mp4",
                    uri=str(reel.output_path),
                    status="AVAILABLE",
                ),
                ArtifactRef(
                    artifact_id="review",
                    kind="html",
                    uri=str(review_path),
                    status="AVAILABLE",
                ),
            ]
        )
    if job.output.include_uep:
        project = create_project_from_shots(workspace / "project.uep", shots, job.task)
        delivery = export_project_delivery(project, workspace / "exports")
        artifacts.extend(
            [
                ArtifactRef(
                    artifact_id="uep_project",
                    kind="uep_project",
                    uri=str(project.path),
                    status="AVAILABLE",
                ),
                ArtifactRef(
                    artifact_id="premiere_project",
                    kind="premiere_xml",
                    uri=str(delivery["exports"]["premiere"]["path"]),
                    status="AVAILABLE",
                ),
                ArtifactRef(
                    artifact_id="resolve_project",
                    kind="resolve_otio",
                    uri=str(delivery["exports"]["resolve"]["path"]),
                    status="AVAILABLE",
                ),
                ArtifactRef(
                    artifact_id="proof_bundle",
                    kind="proof_bundle",
                    uri=str(project.path / "receipts" / "proof_bundle.json"),
                    status="AVAILABLE",
                ),
            ]
        )
        receipts.extend(
            [
                str(project.path / "receipts" / "proof_bundle.json"),
                str(project.path / "receipts" / "translation_premiere.json"),
                str(project.path / "receipts" / "translation_resolve.json"),
            ]
        )
    receipt = {
        "schema": "agent360.delivery-receipt/1",
        "job_id": job.job_id,
        "status": validation["status"],
        "shot_count": len(shots),
        "reel_duration_ns": reel.duration_ns if reel else None,
        "target_duration_ns": target_ns,
        "note": reel.note if reel else "Independent clips and requested project outputs were delivered without a reel.",
        "av_duration_delta_ns": reel.av_duration_delta_ns if reel else None,
    }
    receipt_path = workspace / "delivery.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    receipts.append(str(receipt_path))
    return {
        "status": "DELIVERED" if validation["status"] == "PASS" else "PARTIAL",
        "artifacts": artifacts,
        "receipt_refs": receipts,
    }


def execute_edit_job(job: JobManifest, workspace: Path, cancelled, report) -> dict:
    started = time.monotonic()

    def checked_report(stage, progress):
        check_budget(job, workspace, stage, time.monotonic() - started)
        report(stage, progress)

    artifacts = []
    receipts = []
    assets = [asset for asset in discover_media(Path(job.source_directory)) if asset.brand in ("dji", "insta360")]
    if not assets:
        raise ValueError("no supported DJI or Insta360 RAW assets found")
    checked_report("ANALYZE", 0.15)
    shots = []
    candidates_for_review = []
    for asset in assets:
        if cancelled():
            return {"status": "PARTIAL", "artifacts": artifacts, "receipt_refs": receipts}
        workspace_brand = workspace / asset.brand
        raw_receipt = process_raw_asset(asset, workspace_brand, frame_count=50)
        receipts.append(str(workspace_brand / "workflow-receipt.json"))
        spherical = Path(raw_receipt["sphere"])
        checked_report("DISCOVER", 0.4)
        with EquirectangularSphericalStream(spherical) as stream:
            pool = write_candidate_pool(stream, asset.brand, workspace_brand)
        sensors = _sensors_for_asset(asset, workspace_brand)
        motion = motion_candidates(sensors)
        joint = merge_candidate_events([*pool["candidates"], *motion])
        (workspace_brand / "joint_candidates.json").write_text(
            json.dumps({"schema": "uep.joint-candidate-pool/1", "candidates": joint}, indent=2) + "\n",
            encoding="utf-8",
        )
        with EquirectangularSphericalStream(spherical) as stream:
            tracking = track_spherical_subjects(stream, WHITE_TARGET)
        (workspace_brand / "subject_tracking.json").write_text(
            json.dumps(tracking, indent=2) + "\n", encoding="utf-8"
        )
        if job.mode == "discovery":
            graph = build_spatial_graph_from_tracking(
                asset_id=asset.brand,
                source_asset_hash=raw_receipt["source_sha256"],
                tracking_report=tracking,
                graph_id=f"graph_{asset.brand}",
                source_uri=spherical.resolve().as_uri(),
            )
            project = UEPProject.create(workspace_brand / "discovery.uep", f"{asset.brand} Discovery")
            graph = load_or_build_graph(project, graph, lambda: graph)
            discovery_pool = build_discovery_pool(pool["candidates"], motion, graph)
            pool_path = workspace_brand / "discovery_pool.json"
            pool_path.write_text(json.dumps(discovery_pool, indent=2) + "\n", encoding="utf-8")
            project.save_extension("org.ovolab.vidovo", "discovery_pool", discovery_pool)
            first_observation = next(
                (
                    observation
                    for obj in graph.objects
                    for track in obj.tracks
                    for observation in track.observations
                ),
                None,
            )
            direction = first_observation.direction_xyz if first_observation else (0, 0, 1)
            if discovery_pool["candidates"]:
                start_ns, end_ns = discovery_pool["candidates"][0]["source_range_ns"]
                media_times = sorted({start_ns, (start_ns + end_ns) // 2})
            else:
                media_times = [0]
            evidence = render_viewport_evidence(
                EquirectangularSphericalStream(spherical),
                ViewportRequest(
                    request_id=f"viewport_{asset.brand}",
                    asset_id=asset.brand,
                    direction_xyz=direction,
                    hfov_rad=1.5707963267948966,
                    media_times_ns=media_times,
                    width=640,
                    height=360,
                ),
                workspace_brand / "viewport",
            )
            evidence_path = workspace_brand / "viewport_evidence.json"
            evidence_path.write_text(evidence.model_dump_json(by_alias=True, indent=2), encoding="utf-8")
            project.save_extension(
                "org.ovolab.vidovo",
                "viewport_evidence",
                evidence.model_dump(mode="json", by_alias=True),
            )
            artifacts.extend(
                [
                    ArtifactRef(
                        artifact_id=f"{asset.brand}_pool",
                        kind="candidate_pool",
                        uri=str(pool_path),
                        status="AVAILABLE",
                    ),
                    ArtifactRef(
                        artifact_id=f"{asset.brand}_graph",
                        kind="spatial_graph",
                        uri=str(project.path / "extensions/org.ovolab.vidovo/spatial_graph_r1.json"),
                        status="AVAILABLE",
                    ),
                    ArtifactRef(
                        artifact_id=f"{asset.brand}_viewport",
                        kind="viewport_evidence",
                        uri=str(evidence_path),
                        status="AVAILABLE",
                    ),
                ]
            )
            continue
        camera = next(
            item["camera"] for item in viewpoint_candidates(tracking) if item["type"] == "follow"
        )
        checked_report("PLAN", 0.55)
        decisions = {candidate["candidate_id"]: "SELECTED" for candidate in pool["candidates"]}
        pool = review_candidates(workspace_brand / "candidate_pool.json", decisions)
        for candidate in pool["selected_highlights"]:
            width, height = output_dimensions(job.output)
            plan = build_shot_plan(candidate, camera, Fraction(25), width, height)
            output = workspace_brand / f"{plan.shot_id}.mp4"
            shot = render_shot(spherical, camera, plan, output)
            shots.append(shot)
            candidates_for_review.append(candidate)
        pool_path = workspace_brand / "candidate_pool.json"
        artifacts.append(ArtifactRef(artifact_id=f"{asset.brand}_pool", kind="candidate_pool", uri=str(pool_path), status="AVAILABLE"))
        artifacts.append(ArtifactRef(artifact_id=f"{asset.brand}_tracking", kind="tracking", uri=str(workspace_brand / "subject_tracking.json"), status="AVAILABLE"))

    if job.mode == "discovery":
        receipt_path = workspace / "delivery.json"
        receipt_path.write_text(
            json.dumps(
                {
                    "schema": "agent360.discovery-delivery-receipt/1",
                    "job_id": job.job_id,
                    "status": "PASS",
                    "mode": "discovery",
                    "selected_highlights": 0,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        receipts.append(str(receipt_path))
        checked_report("VALIDATE", 0.9)
        return {"status": "DELIVERED", "artifacts": artifacts, "receipt_refs": receipts}

    checked_report("RENDER", 0.75)
    result = finalize_delivery(job, workspace, shots, candidates_for_review, artifacts, receipts)
    checked_report("VALIDATE", 0.9)
    return result
