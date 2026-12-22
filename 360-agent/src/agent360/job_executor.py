from __future__ import annotations

import json
import time
from fractions import Fraction
from pathlib import Path

from agent360.editorial import EditorialInput, requested_event_coverage
from agent360.spatial.cinematography import output_dimensions as dimensions_for_aspect
from agent360.analysis import analyze_spherical_asset
from agent360.intent import parse_editing_intent
from agent360.jobs import ArtifactRef, JobManifest, OutputTarget
from agent360.selection import select_highlights
from agent360.spatial.graph import build_spatial_graph_from_tracking
from agent360.spatial.persistence import load_or_build_graph
from agent360.spatial.viewport import ViewportRequest, render_viewport_evidence
from uep.backends import extract_openosv_imu
from uep.discovery import write_candidate_pool
from uep.editing import assemble_reel, validate_reel
from uep.ingest import discover_media
from uep.media import EquirectangularSphericalStream
from uep.motion import merge_candidate_events, motion_candidates
from uep.project import UEPProject, sha256_file
from uep.project_delivery import create_project_from_shots, export_project_delivery
from uep.raw_workflow import process_raw_asset
from uep.review import review_candidates
from uep.review_report import write_review_report
from uep.sensors import OpenOSVSensorStream, TelemetrySensorStream
from uep.tracking import WHITE_TARGET, track_spherical_subjects
from uep.validation import _is_equirectangular_video, _path_from_uri, validate_project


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
    return dimensions_for_aspect(output.aspect_ratio)


def build_discovery_pool(
    visual_candidates,
    sensor_candidates,
    graph,
    asset_id: str | None = None,
) -> dict:
    resolved_asset_id = asset_id or graph.asset_id
    candidates = []
    for index, source in enumerate([*visual_candidates, *sensor_candidates]):
        signal = source["event"]["type"]
        local_candidate_id = (
            source.get("local_candidate_id")
            or source.get("candidate_id")
            or f"candidate_{index + 1:04d}"
        )
        candidates.append(
            {
                **source,
                "candidate_id": local_candidate_id,
                "local_candidate_id": local_candidate_id,
                "asset_id": resolved_asset_id,
                "review_id": f"{resolved_asset_id}:{local_candidate_id}",
                "event": {"type": "UNKNOWN", "description": "Unverified candidate signal"},
                "source_signals": [signal],
                "spatial_graph_id": graph.graph_id,
                "graph_revision": graph.graph_revision,
                "status": "UNKNOWN",
            }
        )
    return {
        "schema": "org.ovolab.vidovo.discovery-pool/1",
        "asset_id": resolved_asset_id,
        "spatial_graph_id": graph.graph_id,
        "graph_revision": graph.graph_revision,
        "candidates": candidates,
        "selected_highlights": [],
        "selection_status": "NOT_STARTED",
    }


def _sensors_for_asset(asset, workspace: Path):
    if asset.brand == "generic":
        return None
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
    *,
    project=None,
    render_result=None,
) -> dict:
    artifacts = list(artifacts or [])
    receipts = list(receipts or [])
    if render_result and "successful_shots" in render_result:
        shots = list(render_result["successful_shots"])
    else:
        shots = [shot for shot in shots if shot.get("render_status") != "FAILED"]
    event_coverage = None
    if "editorial_input" in job.preferences:
        intent = parse_editing_intent(job.task, job.preferences, job.output)
        evidence = EditorialInput.model_validate_json(job.preferences["editorial_input"])
        event_coverage = requested_event_coverage(evidence, intent.requested_events, shots)
    if not shots:
        proof = render_result.get("proof") if render_result else None
        receipt = {
            "schema": "agent360.delivery-receipt/1",
            "job_id": job.job_id,
            "status": "FAIL",
            "shot_count": 0,
            "project_path": str(project.path) if project else None,
            "proof_gates": proof["gates"] if proof else None,
        }
        if event_coverage:
            receipt["requested_event_coverage"] = event_coverage
        workspace.mkdir(parents=True, exist_ok=True)
        receipt_path = workspace / "delivery.json"
        receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        receipts.append(str(receipt_path))
        if project and (project.path / "receipts" / "proof_bundle.json").exists():
            receipts.append(str(project.path / "receipts" / "proof_bundle.json"))
        return {
            "status": "PARTIAL",
            "error": "No candidates were selected or all shot renders failed; no reel was rendered.",
            "artifacts": artifacts,
            "receipt_refs": receipts,
            "project_path": str(project.path) if project else None,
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
    shots_passed = all(shot.get("quality", {}).get("status") in ("PASS", "WARNING") for shot in shots)
    render_passed = not render_result or render_result.get("status") == "DELIVERED"
    validation = {"status": "PASS" if shots_passed and render_passed else "FAIL"}
    project = project or create_project_from_shots(workspace / "project.uep", shots, job.task)
    job.stage_refs["project_path"] = str(project.path)
    proof = render_result.get("proof") if render_result else validate_project(project)
    required_gates = ("schema_integrity", "structural_roundtrip", "technical_qa", "visual_parity")
    if not all(proof["gates"][gate] == "PASS" for gate in required_gates):
        validation["status"] = "FAIL"
    elif proof["gates"].get("perceptual_qa") == "FAIL":
        validation["status"] = "FAIL"
    elif proof.get("perceptual_metrics") and proof["gates"].get("perceptual_qa") not in (
        "PASS",
        "WARNING",
    ):
        validation = {
            "status": "PARTIAL",
            "reasons": ["perceptual QA coverage is incomplete for some shots"],
        }
    critic = (render_result or {}).get("critic") or {}
    unresolved_shot_ids = critic.get("unresolved_shot_ids") or []
    consistency = (render_result or {}).get("sequence_consistency") or {}
    if validation["status"] == "PASS" and (
        unresolved_shot_ids or consistency.get("status") == "FAIL"
    ):
        validation = {
            "status": "PARTIAL",
            "reasons": [
                *(
                    [f"shot critic unresolved: {', '.join(unresolved_shot_ids)}"]
                    if unresolved_shot_ids else []
                ),
                *(
                    ["sequence plan, render and NLE exports disagree"]
                    if consistency.get("status") == "FAIL" else []
                ),
            ],
        }
    target_ns = parse_editing_intent(job.task, job.preferences, job.output).target_duration_ns
    reel = None
    sound_mix_receipt = None
    if job.output.highlight_reel:
        reel = assemble_reel(shots, workspace / "highlight_reel.mp4", target_ns)
        rhythm_sound_plan = (render_result or {}).get("rhythm_sound_plan")
        music_bed_pref = job.preferences.get("music_bed_path")
        music_bed = Path(str(music_bed_pref)).expanduser() if music_bed_pref else None
        if rhythm_sound_plan is not None or (music_bed is not None and music_bed.is_file()):
            from dataclasses import replace as _dc_replace
            from agent360.director_v2.audio_renderer import mux_six_layer_sound_into_reel

            sound_mix_receipt = mux_six_layer_sound_into_reel(
                reel.output_path,
                shots,
                rhythm_sound_plan=rhythm_sound_plan,
                music_bed_path=music_bed,
            )
            if sound_mix_receipt.get("status") == "MIXED":
                reel = _dc_replace(
                    reel,
                    duration_ns=sound_mix_receipt["video_duration_ns"],
                    audio_duration_ns=sound_mix_receipt["audio_duration_ns"],
                    av_duration_delta_ns=sound_mix_receipt["av_duration_delta_ns"],
                )
        expected_content_duration_ns = sum(
            shot["recipe"]["source_range_ns"][1] - shot["recipe"]["source_range_ns"][0]
            if shot.get("recipe")
            else shot["quality"]["video_duration_ns"]
            for shot in shots
        )
        first_recipe = shots[0].get("recipe", {})
        reel_frame_rate = Fraction(
            first_recipe.get("frame_rate_num", 25),
            first_recipe.get("frame_rate_den", 1),
        )
        reel_validation = validate_reel(
            reel,
            len(shots),
            reel_frame_rate,
            expected_content_duration_ns,
        )
        if reel_validation["status"] != "PASS":
            validation = reel_validation
        review_path = write_review_report(
            workspace / "review.html",
            shots,
            reel,
            candidates_for_review,
            delivery_status=validation["status"],
        )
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
    exports = dict(render_result.get("exports", {})) if render_result else {}
    if job.output.include_uep and not exports and validation["status"] == "PASS":
        delivery = export_project_delivery(project, workspace / "exports")
        proof = delivery["proof"]
        exports = {target: value["path"] for target, value in delivery["exports"].items()}
    if job.output.include_uep:
        artifacts.extend(
            [
                ArtifactRef(
                    artifact_id="uep_project",
                    kind="uep_project",
                    uri=str(project.path),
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
        for target, artifact_id, kind in (
            ("premiere", "premiere_project", "premiere_xml"),
            ("resolve", "resolve_project", "resolve_otio"),
        ):
            if target in exports:
                artifacts.append(
                    ArtifactRef(
                        artifact_id=artifact_id,
                        kind=kind,
                        uri=str(exports[target]),
                        status="AVAILABLE",
                    )
                )
                translation_receipt = project.path / "receipts" / f"translation_{target}.json"
                if translation_receipt.exists():
                    receipts.append(str(translation_receipt))
    proof_path = project.path / "receipts" / "proof_bundle.json"
    if proof_path.exists():
        receipts.append(str(proof_path))
    receipt = {
        "schema": "agent360.delivery-receipt/1",
        "job_id": job.job_id,
        "status": validation["status"],
        "shot_count": len(shots),
        "reel_duration_ns": reel.duration_ns if reel else None,
        "target_duration_ns": target_ns,
        "note": reel.note if reel else "Independent clips and requested project outputs were delivered without a reel.",
        "av_duration_delta_ns": reel.av_duration_delta_ns if reel else None,
        "project_path": str(project.path),
        "proof_gates": proof["gates"],
        "perceptual_warnings": proof.get("perceptual_warnings", []),
        "perceptual_metrics": proof.get("perceptual_metrics", []),
    }
    if event_coverage:
        receipt["requested_event_coverage"] = event_coverage
    missing_events = event_coverage["missing"] if event_coverage else []
    if critic:
        receipt["shot_critic"] = {
            "status": critic.get("status"),
            "unresolved_shot_ids": unresolved_shot_ids,
            "rework_receipts": critic.get("rework_receipts", []),
        }
    if consistency:
        receipt["sequence_consistency"] = consistency
        consistency_receipt = consistency.get("receipt_path")
        if consistency_receipt and consistency_receipt not in receipts:
            receipts.append(consistency_receipt)
    if sound_mix_receipt is not None:
        receipt["sound_mix"] = sound_mix_receipt
    if render_result and render_result.get("film_critic") is not None:
        fc = render_result["film_critic"]
        receipt["film_critic"] = fc.model_dump(mode="json", by_alias=True) if hasattr(fc, "model_dump") else fc
    if render_result and render_result.get("pixel_verification") is not None:
        pv = render_result["pixel_verification"]
        receipt["pixel_verification"] = pv.model_dump(mode="json", by_alias=True) if hasattr(pv, "model_dump") else pv
    receipt_path = workspace / "delivery.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    receipts.append(str(receipt_path))
    errors = []
    if missing_events:
        errors.append(
            f"Requested annotated event types are absent from the render: {', '.join(missing_events)}"
        )
    errors.extend(validation.get("reasons", []))
    return {
        "status": "DELIVERED" if validation["status"] == "PASS" and not missing_events else "PARTIAL",
        "error": "; ".join(errors) if errors else None,
        "artifacts": artifacts,
        "receipt_refs": receipts,
        "project_path": str(project.path),
    }


def execute_edit_job(job: JobManifest, workspace: Path, cancelled, report) -> dict:
    if job.mode == "interop":
        from agent360.project_interop.runtime_bridge import execute_interop_job

        return execute_interop_job(job, workspace, cancelled, report)
    if job.mode == "edit":
        from agent360.pipeline_router import select_edit_pipeline

        pipeline = select_edit_pipeline(job)
        if pipeline == "planar":
            from agent360.planar_pipeline import execute_planar_edit

            return execute_planar_edit(job, workspace, cancelled, report)
        if pipeline == "mixed":
            from agent360.mixed_pipeline import execute_mixed_edit

            return execute_mixed_edit(job, workspace, cancelled, report)
        from agent360.edit_pipeline import execute_spatial_edit

        return execute_spatial_edit(job, workspace, cancelled, report)

    started = time.monotonic()

    def checked_report(stage, progress):
        check_budget(job, workspace, stage, time.monotonic() - started)
        report(stage, progress)

    artifacts = []
    receipts = []
    source_path = Path(job.source_directory)
    scan_root = source_path if source_path.is_dir() else source_path.parent
    discovered = discover_media(scan_root)
    if source_path.is_file():
        target = source_path.resolve()
        discovered = [
            asset
            for asset in discovered
            if any(_path_from_uri(uri).resolve() == target for uri in asset.source_uris)
        ]
    assets = [
        asset for asset in discovered if asset.brand in ("dji", "insta360")
    ]
    if not assets:
        assets = [
            asset
            for asset in discovered
            if asset.brand == "generic"
            and asset.source_uris
            and _is_equirectangular_video(_path_from_uri(asset.source_uris[0]))
        ]
    if not assets:
        raise ValueError(
            "no supported DJI/Insta360 RAW assets or generic equirectangular video found"
        )
    checked_report("ANALYZE", 0.15)
    for asset in assets:
        if cancelled():
            return {"status": "PARTIAL", "artifacts": artifacts, "receipt_refs": receipts}
        workspace_asset = workspace / asset.asset_id
        if asset.brand in ("dji", "insta360"):
            raw_receipt = process_raw_asset(
                asset,
                workspace_asset,
                frame_count=None,
                render_diagnostic=False,
                cancelled=cancelled,
            )
            if cancelled():
                return {"status": "PARTIAL", "artifacts": artifacts, "receipt_refs": receipts}
            receipts.append(str(workspace_asset / "workflow-receipt.json"))
            spherical = Path(raw_receipt["sphere"])
        else:
            spherical = _path_from_uri(asset.source_uris[0])
            raw_receipt = {
                "source_sha256": sha256_file(spherical),
                "sphere": str(spherical),
            }
        raw_source_path = Path(raw_receipt["source"]) if raw_receipt.get("source") else None
        raw_source_uri = (
            raw_source_path.resolve().as_uri()
            if raw_source_path is not None
            and raw_source_path.is_file()
            and raw_source_path.suffix.lower() in (".osv", ".insv")
            else None
        )
        checked_report("DISCOVER", 0.4)
        analysis = analyze_spherical_asset(
            spherical,
            asset.asset_id,
            sha256_file(spherical),
            workspace_asset,
            cancelled=cancelled,
        )
        if analysis["status"] != "DELIVERED":
            return {"status": "PARTIAL", "artifacts": artifacts, "receipt_refs": receipts}
        pool = analysis["pool"]
        tracking = analysis["tracking"]
        sensors = _sensors_for_asset(asset, workspace_asset)
        motion = motion_candidates(sensors) if sensors is not None else []
        joint = merge_candidate_events([*pool["candidates"], *motion])
        (workspace_asset / "joint_candidates.json").write_text(
            json.dumps({"schema": "uep.joint-candidate-pool/1", "candidates": joint}, indent=2) + "\n",
            encoding="utf-8",
        )
        graph = build_spatial_graph_from_tracking(
            asset_id=asset.asset_id,
            source_asset_hash=raw_receipt["source_sha256"],
            tracking_report=tracking,
            graph_id=f"graph_{asset.asset_id}",
            source_uri=spherical.resolve().as_uri(),
            raw_source_uri=raw_source_uri,
        )
        if job.mode == "discovery":
            project = UEPProject.create(
                workspace_asset / "discovery.uep", f"{asset.asset_id} Discovery"
            )
            graph = load_or_build_graph(project, graph, lambda: graph)
            discovery_pool = build_discovery_pool(
                pool["candidates"], motion, graph, asset_id=asset.asset_id
            )
            pool_path = workspace_asset / "discovery_pool.json"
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
                    request_id=f"viewport_{asset.asset_id}",
                    asset_id=asset.asset_id,
                    direction_xyz=direction,
                    hfov_rad=1.5707963267948966,
                    media_times_ns=media_times,
                    width=640,
                    height=360,
                ),
                workspace_asset / "viewport",
            )
            evidence_path = workspace_asset / "viewport_evidence.json"
            evidence_path.write_text(evidence.model_dump_json(by_alias=True, indent=2), encoding="utf-8")
            project.save_extension(
                "org.ovolab.vidovo",
                "viewport_evidence",
                evidence.model_dump(mode="json", by_alias=True),
            )
            # Also persist highlight_plan & multi_angle_options so discovery-only jobs immediately
            # support multi-angle previewing and selective rendering without /highlight 404.
            try:
                from agent360.edit_pipeline_highlight import _build_highlight_document, _highlight_plan_artifact
                from agent360.intent import parse_edit_intent
                from agent360.multi_angle_runtime import build_multi_angle_options_for_event

                disc_intent = parse_edit_intent(job.task or "", job.preferences or {}, job.output)
                hl_doc = _build_highlight_document(graph=graph, pool=pool, intent=disc_intent)
                hl_ref = _highlight_plan_artifact(
                    graph=graph,
                    pool=pool,
                    intent=disc_intent,
                    workspace_asset=workspace_asset,
                    key=asset.asset_id,
                    project=project,
                    document=hl_doc,
                )
                artifacts.append(hl_ref)
                events_opts: dict[str, list[dict]] = {}
                for ev in hl_doc.events:
                    ev_shots = [s for s in hl_doc.shots if s.event_id == ev.event_id]
                    base_yaw = float(ev_shots[0].viewpoint.yaw_deg) if ev_shots else 0.0
                    base_pitch = float(ev_shots[0].viewpoint.pitch_deg) if ev_shots else 0.0
                    events_opts[ev.event_id] = build_multi_angle_options_for_event(
                        event_id=ev.event_id,
                        source_range_ns=ev.source_range_ns,
                        base_yaw_deg=base_yaw,
                        base_pitch_deg=base_pitch,
                        existing_shots=ev_shots,
                    )
                catalog_path = workspace_asset / "multi_angle_options.json"
                catalog_path.write_text(
                    json.dumps(
                        {
                            "asset_id": hl_doc.asset_id,
                            "spherical_source": str(spherical.resolve()),
                            "aspect_ratio": job.output.aspect_ratio or "9:16",
                            "events": events_opts,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
            except Exception:
                pass
            artifacts.extend(
                [
                    ArtifactRef(
                        artifact_id=f"{asset.asset_id}_pool",
                        kind="candidate_pool",
                        uri=str(pool_path),
                        status="AVAILABLE",
                    ),
                    ArtifactRef(
                        artifact_id=f"{asset.asset_id}_graph",
                        kind="spatial_graph",
                        uri=str(project.path / "extensions/org.ovolab.vidovo/spatial_graph_r1.json"),
                        status="AVAILABLE",
                    ),
                    ArtifactRef(
                        artifact_id=f"{asset.asset_id}_viewport",
                        kind="viewport_evidence",
                        uri=str(evidence_path),
                        status="AVAILABLE",
                    ),
                ]
            )
            continue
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
