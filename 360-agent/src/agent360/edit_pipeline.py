from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

import agent360.job_executor as legacy_executor
from agent360.director import (
    apply_sequence_selection,
    direct_shot_sequence,
    expand_event_sub_ranges,
)
from agent360.editorial import (
    CAMERA_ACTIONS,
    EditorialInput,
    attach_highlight_events,
    preferred_motion,
)
from agent360.editorial_understand import analyze_audio_editorial_cues, discover_editorial_understanding
from agent360.failure_receipts import append_failure_receipt
from agent360.highlight.contracts import HighlightDocument
from agent360.highlight.engine import build_highlight_document
from agent360.highlight.integration import signals_from_pool
from agent360.highlight.taxonomy import HIGHLIGHT_CATEGORIES, category_for_event_type
from agent360.jobs import ArtifactRef, JobManifest
from agent360.selection import editorial_range_for_budget
from agent360.spatial.critic import evaluate_post_render_shot_critic
from agent360.spatial.graph import EventNode, Provenance
from agent360.spatial.planning import (
    ShotCandidatePlan,
    ShotIntent,
    ShotPlanV2,
    generate_viewpoint_candidates,
)
from agent360.spatial.render import source_range_for_plan
from agent360.spatial.workflows import NAMESPACE, render_selected_project_shots
from agent360.vlm_editorial import (
    OpenAICompatibleVLMProvider,
    build_panoramic_contact_sheet,
    vlm_plan_candidate_direction,
    yaw_pitch_deg_to_xyz,
)
from uep.audio import analyze_audio_file
from uep.evaluation import temporal_iou
from uep.ingest import SourceAsset
from uep.media import EquirectangularSphericalStream
from uep.project import UEPProject, sha256_file
from uep.raw_workflow import _render_gopro_sphere
from uep.validation import _path_from_uri
from uep.vlm import CloudConsent, VLMTaskRouter


def _asset_key(asset_id: str, index: int) -> str:
    normalized = re.sub(r"[^a-z0-9_-]+", "_", asset_id.casefold()).strip("_")
    return f"{normalized or 'asset'}_{index + 1:03d}"


def _critic_reports(render_result: dict) -> list[dict]:
    reports = []
    for shot in render_result["shots"]:
        plan_dict = shot.get("plan")
        if plan_dict:
            reports.append(
                evaluate_post_render_shot_critic(
                    ShotPlanV2.model_validate(plan_dict),
                    shot.get("quality") or {},
                )
            )
    return reports


def _build_highlight_document(*, graph, pool: dict, intent):
    goal_categories = [
        category_for_event_type(event_type)
        for event_type in intent.requested_events
    ]
    goal_categories = [item for item in goal_categories if item in HIGHLIGHT_CATEGORIES]
    dimensions = pool.get("source_dimensions")
    return build_highlight_document(
        graph,
        signals_from_pool(pool),
        source_duration_ns=pool.get("source_duration_ns"),
        source_dimensions=tuple(dimensions) if dimensions else None,
        aspect_ratio=intent.aspect_ratio,
        scene_profile=intent.scene,
        goal_categories=tuple(goal_categories),
        edit_goal=intent.edit_goal,
        target_duration_ns=intent.target_duration_ns,
    )


def _select_from_highlight(pool: dict, document, *, min_iou: float = 0.30) -> dict:
    """Select candidate-pool entries that match human/reviewed highlight events.

    The highlight document selects events; the edit pipeline still owns the
    deterministic ShotPlan/render path. This keeps one render source while
    letting Discovery drive what is worth rendering.
    """
    events = {event.event_id: event for event in document.events}
    selected: list[dict] = []
    seen: set[str] = set()
    unmatched: list[str] = []
    for highlight in document.highlights:
        if highlight.selection != "selected":
            continue
        event = events.get(highlight.event_id)
        if event is None:
            unmatched.append(highlight.highlight_id)
            continue
        best = None
        best_iou = 0.0
        for candidate in pool.get("candidates", []):
            candidate_range = candidate.get("source_range_ns")
            if not candidate_range or len(candidate_range) != 2:
                continue
            iou = temporal_iou(event.source_range_ns, tuple(candidate_range))
            if iou > best_iou:
                best_iou = iou
                best = candidate
        if best is None or best_iou < min_iou:
            unmatched.append(highlight.highlight_id)
            continue
        candidate_id = str(best.get("candidate_id") or best.get("local_candidate_id") or "")
        if candidate_id and candidate_id in seen:
            continue
        if candidate_id:
            seen.add(candidate_id)
        selected.append(best)
    updated = deepcopy(pool)
    updated["selected_highlights"] = selected
    updated["selection_status"] = "INFERRED"
    updated["selection_receipt"] = {
        "source": "highlight_plan",
        "document_id": document.document_id,
        "selected": len(selected),
        "selected_highlights": [item.highlight_id for item in document.highlights if item.selection == "selected"],
        "rejected_highlights": [item.highlight_id for item in document.highlights if item.selection == "rejected"],
        "unmatched_highlights": unmatched,
        "minimum_time_iou": min_iou,
    }
    return updated


def _highlight_writeback_receipt(document, pool: dict) -> dict:
    """Record what a review document changed in the render selection.

    The receipt is a writeback record, not a render or quality claim. A local
    rerun still goes through the normal edit pipeline or ``repair-shots``.
    """
    receipt = dict(pool.get("selection_receipt") or {})
    return {
        "schema": "org.ovolab.vidovo.highlight-writeback/1",
        "document_id": document.document_id,
        "asset_id": document.asset_id,
        "selected_highlights": list(receipt.get("selected_highlights") or []),
        "rejected_highlights": list(receipt.get("rejected_highlights") or []),
        "unmatched_highlights": list(receipt.get("unmatched_highlights") or []),
        "applied_candidate_count": len(pool.get("selected_highlights") or []),
        "render_required": True,
        "note": "Selection writeback only; render and editorial acceptance are separate.",
    }


def _highlight_metrics(document) -> dict:
    selected_highlights = [item for item in document.highlights if item.selection == "selected"]
    selected_shots = [item for item in document.shots if item.status == "SELECTED"]
    return {
        "schema": "org.ovolab.vidovo.highlight-metrics/1",
        "document_id": document.document_id,
        "asset_id": document.asset_id,
        "status": document.status,
        "event_count": len(document.events),
        "highlight_count": len(document.highlights),
        "selected_highlight_count": len(selected_highlights),
        "shot_count": len(document.shots),
        "selected_shot_count": len(selected_shots),
        "critic_status": document.critic.status,
        "unresolved_shot_ids": list(document.critic.unresolved_shot_ids),
        "evaluation": {
            "event_recall_at_k": None,
            "selected_precision_at_k": None,
            "event_temporal_iou": None,
            "mos": None,
            "status": "UNVERIFIED",
            "reason": "requires a real two-reviewer Gold Set and blind MOS",
        },
        "real_gold_set": "UNCHECKED",
        "editorial_acceptance": "UNCHECKED",
    }


def _highlight_plan_artifact(*, graph, pool: dict, intent, workspace_asset: Path, key: str, project, document=None) -> ArtifactRef:
    """Build the optional panoramic highlight plan and attach it to the edit job.

    A planning-only failure must not fail the edit/render job; it is recorded as a
    FAILED artifact with a visible reason and can be retried independently.
    """
    path = workspace_asset / "highlight_plan.json"
    try:
        if document is None:
            document = _build_highlight_document(graph=graph, pool=pool, intent=intent)
        path.write_text(document.model_dump_json(by_alias=True, indent=2) + "\n", encoding="utf-8")
        project.save_extension(NAMESPACE, f"highlight_plan_{key}", document.model_dump(mode="json", by_alias=True))
        return ArtifactRef(
            artifact_id=f"{key}_highlight_plan",
            kind="highlight_plan",
            uri=str(path),
            status="AVAILABLE",
            metadata={
                "status": document.status,
                "events": str(len(document.events)),
                "shots": str(len(document.shots)),
            },
        )
    except Exception as exc:  # noqa: BLE001 - optional planning artifact must not fail edit
        reason = f"{type(exc).__name__}: {exc}"[:300]
        append_failure_receipt(
            workspace_asset / "failure_receipts.jsonl",
            stage="HIGHLIGHT_PLAN",
            code="PLAN_FAILED",
            message=reason,
            refs=[key],
        )
        return ArtifactRef(
            artifact_id=f"{key}_highlight_plan",
            kind="highlight_plan",
            status="FAILED",
            metadata={"reason": reason},
        )


def _allowed_camera_action(intent, candidate: dict, editorial, target_subject: str) -> str:
    if intent.camera_action_pinned:
        return intent.camera_action
    override = candidate.get("director_action_override")
    action = override or (
        preferred_motion(editorial["scene"], target_subject) if editorial else intent.camera_action
    )
    if action in intent.camera_action_exclusions:
        action = next(
            (value for value in CAMERA_ACTIONS if value not in intent.camera_action_exclusions),
            "Static",
        )
    return action


def _target_for_candidate(graph, candidate: dict) -> str:
    start_ns, end_ns = candidate.get("planned_source_range_ns", candidate["source_range_ns"])
    overlaps = []
    editorial = candidate.get("editorial")
    declared_subjects = editorial["subject_ids"] if editorial else []
    for obj in graph.objects:
        if declared_subjects and obj.object_id not in declared_subjects:
            continue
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
    stage_trace: list[dict] = []

    def checked_report(stage, progress):
        elapsed = time.monotonic() - started
        legacy_executor.check_budget(job, workspace, stage, elapsed)
        stage_trace.append(
            {
                "stage": stage,
                "progress": progress,
                "elapsed_seconds": round(elapsed, 3),
                "at": datetime.now(timezone.utc).isoformat(),
            }
        )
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
    source = Path(job.source_directory).resolve()
    if source.is_file():
        suffix = source.suffix.casefold()
        if suffix not in (".mp4", ".mov", ".360"):
            raise ValueError("a single-file edit input must be an equirectangular MP4, MOV, or GoPro .360")
        assets = [SourceAsset(
            asset_id=source.stem,
            brand="gopro" if suffix == ".360" else "generic",
            source_format=suffix[1:],
            source_uris=[source.as_uri()],
            size_bytes=source.stat().st_size,
        )]
    else:
        from agent360.pipeline_router import is_equirectangular_video

        discovered = legacy_executor.discover_media(source)
        assets = [
            asset for asset in discovered
            if asset.brand in ("dji", "insta360", "gopro")
        ]
        assets.extend(
            asset
            for asset in discovered
            if asset.brand == "generic"
            and asset.source_uris
            and is_equirectangular_video(_path_from_uri(asset.source_uris[0])) is True
        )
    if not assets:
        raise ValueError("no supported panoramic assets found")

    intent = legacy_executor.parse_editing_intent(job.task, job.preferences, job.output)
    raw_evidence = job.preferences.get("editorial_input")
    evidence = EditorialInput.model_validate_json(raw_evidence) if raw_evidence is not None else None
    evidence_assets = {item.asset_id: item for item in evidence.assets} if evidence else {}
    unexpected = evidence_assets.keys() - {asset.asset_id for asset in assets}
    if unexpected:
        raise ValueError(f"editorial input refers to unknown asset IDs: {sorted(unexpected)}")

    all_plan_candidates = []
    all_grouped_candidates: list[list[ShotCandidatePlan]] = []
    asset_plan_document_ids: dict[str, str] = {}
    budget_receipts = []
    graph_document_ids = {}
    highlight_documents_by_key = {}
    candidates_for_review = []
    used_target_duration_ns = 0
    all_beat_times_ns: list[int] = []
    all_audio_cues: list[dict] = []
    horizon_samples_by_asset: dict[str, list[dict]] = {}
    auto_editorial = str(job.preferences.get("auto_editorial", "")).strip().lower() in ("1", "true", "yes")
    vlm_guided = str(job.preferences.get("vlm_guided", "")).strip().lower() in ("1", "true", "yes")
    horizon_lock = str(job.preferences.get("horizon_lock", "true")).strip().lower() not in ("0", "false", "no")
    checked_report("ANALYZE", 0.15)
    for index, asset in enumerate(assets):
        if cancelled():
            return {"status": "PARTIAL", "artifacts": artifacts, "receipt_refs": receipts}
        key = _asset_key(asset.asset_id, index)
        workspace_asset = workspace / "assets" / key
        workspace_asset.mkdir(parents=True, exist_ok=True)
        if asset.brand == "gopro":
            spherical = workspace_asset / f"{asset.asset_id}_erp.mp4"
            _render_gopro_sphere(Path(asset.source_uris[0].removeprefix("file://")), spherical)
        elif source.is_file() or asset.brand == "generic":
            spherical = source if source.is_file() else _path_from_uri(asset.source_uris[0])
        else:
            raw_receipt = legacy_executor.process_raw_asset(
                asset,
                workspace_asset,
                frame_count=None,
                render_diagnostic=False,
            )
            receipts.append(str(workspace_asset / "workflow-receipt.json"))
            spherical = Path(raw_receipt["sphere"])
        sphere_sha256 = sha256_file(spherical)
        asset_evidence = evidence_assets.get(asset.asset_id)
        if asset_evidence and asset_evidence.sphere_sha256 != sphere_sha256:
            raise ValueError(f"editorial input SHA-256 mismatch for {asset.asset_id}")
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
        motion = []
        if not source.is_file() and asset.brand in ("dji", "insta360"):
            sensors = legacy_executor._sensors_for_asset(asset, workspace_asset)
            motion = legacy_executor.motion_candidates(sensors)
            if horizon_lock and getattr(sensors, "status", None) == "AVAILABLE":
                try:
                    imu_samples = sensors.read_range(0, max(1, int(pool["source_duration_ns"])))
                    if imu_samples:
                        horizon_samples_by_asset[asset.asset_id] = imu_samples
                except Exception:
                    pass
        audio = analyze_audio_file(spherical)["candidates"] if (asset_evidence or auto_editorial) else []
        audio_editorial = (
            analyze_audio_editorial_cues(spherical)
            if (asset_evidence or auto_editorial)
            else {"status": "UNAVAILABLE", "beat_times_ns": [], "cues": [], "cue_types": []}
        )
        all_beat_times_ns.extend(audio_editorial.get("beat_times_ns", []))
        all_audio_cues.extend(audio_editorial.get("cues", []))
        joint = legacy_executor.merge_candidate_events(deepcopy([*pool["candidates"], *motion, *audio]))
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
        effective_evidence = evidence
        if asset_evidence is None and (auto_editorial or vlm_guided):
            scene_graph_doc, event_graph_doc, auto_input = discover_editorial_understanding(
                asset_id=asset.asset_id,
                sphere_sha256=sphere_sha256,
                source_duration_ns=pool["source_duration_ns"],
                graph=graph,
                visual_candidates=pool["candidates"],
                motion_candidates=motion,
                audio_analysis=audio_editorial,
                intent_scene=intent.scene,
            )
            if vlm_guided:
                provider = OpenAICompatibleVLMProvider()
                router = VLMTaskRouter(
                    provider=provider,
                    max_calls=8,
                    cloud_authorized=provider.configured,
                    cloud_consent=CloudConsent(
                        allowed_assets=[asset.asset_id],
                        allow_frames=True,
                        allow_audio=False,
                        allow_original_video=False,
                        retention_policy="delete_after_task",
                    ),
                )
                refined_events = []
                with EquirectangularSphericalStream(spherical) as stream:
                    for ev in auto_input.assets[0].events:
                        mid_ns = (ev.source_range_ns[0] + ev.source_range_ns[1]) // 2
                        sheet_path = workspace_asset / f"contact_sheet_{ev.event_id}.jpg"
                        build_panoramic_contact_sheet(stream.read_frame(mid_ns).rgb, sheet_path)
                        guidance = vlm_plan_candidate_direction(
                            router=router,
                            asset_id=asset.asset_id,
                            candidate_id=ev.event_id,
                            source_range_ns=ev.source_range_ns,
                            contact_sheet_path=sheet_path,
                        )
                        updates: dict = {}
                        if guidance.status == "APPLIED":
                            if guidance.start_yaw_deg is not None:
                                updates["viewport_start_direction_xyz"] = yaw_pitch_deg_to_xyz(
                                    guidance.start_yaw_deg, guidance.start_pitch_deg or 0.0
                                )
                            if guidance.end_yaw_deg is not None:
                                updates["viewport_end_direction_xyz"] = yaw_pitch_deg_to_xyz(
                                    guidance.end_yaw_deg, guidance.end_pitch_deg or 0.0
                                )
                            if guidance.relevance_score is not None:
                                dims = dict(ev.dimensions)
                                dims["goal_relevance"] = guidance.relevance_score
                                updates["dimensions"] = dims
                            updates["evidence_refs"] = [*ev.evidence_refs, sheet_path.name]
                        refined_events.append(ev.model_copy(update=updates) if updates else ev)
                auto_input = auto_input.model_copy(
                    update={"assets": [auto_input.assets[0].model_copy(update={"events": refined_events})]}
                )
            project.save_extension(
                NAMESPACE, f"scene_graph_{key}", scene_graph_doc.model_dump(mode="json", by_alias=True),
            )
            project.save_extension(
                NAMESPACE, f"event_graph_{key}", event_graph_doc.model_dump(mode="json", by_alias=True),
            )
            effective_evidence = auto_input
            asset_evidence = auto_input.assets[0]
        if asset_evidence and effective_evidence:
            attach_highlight_events(
                pool, asset_evidence, effective_evidence, intent, signal_candidates=[*motion, *audio],
            )
        elif evidence:
            pool["editorial_evidence"] = {"source_kind": "UNCHECKED", "event_count": 0}
        if asset_evidence and effective_evidence:
            graph = graph.model_copy(update={"events": [
                EventNode(
                    event_id=event.event_id, event_type=event.event_type,
                    source_range_ns=event.source_range_ns, subject_ids=event.subject_ids,
                    evidence_refs=event.evidence_refs,
                    status="HUMAN_VERIFIED" if effective_evidence.source_kind == "HUMAN" else "INFERRED",
                    provenance=Provenance(source=effective_evidence.provenance,
                                          analysis_recipe_version=graph.analysis_recipe_version),
                )
                for event in asset_evidence.events
            ]})
        if analysis.get("source_dimensions"):
            pool["source_dimensions"] = list(analysis["source_dimensions"])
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
            highlight_document = None
            review_document_path = str(job.preferences.get("highlight_document", "") or "").strip()
            if review_document_path:
                try:
                    candidate_document = HighlightDocument.model_validate_json(
                        Path(review_document_path).read_text(encoding="utf-8")
                    )
                    if candidate_document.asset_id == asset.asset_id:
                        highlight_document = candidate_document
                except (OSError, ValueError) as exc:
                    reason = f"highlight_document_unreadable: {type(exc).__name__}: {exc}"[:300]
                    pool.setdefault("selection_warnings", []).append(reason)
                    append_failure_receipt(
                        workspace_asset / "failure_receipts.jsonl",
                        stage="HIGHLIGHT_REVIEW",
                        code="DOCUMENT_UNREADABLE",
                        message=reason,
                        refs=[review_document_path],
                    )
            if highlight_document is None and str(job.preferences.get("highlight_plan", "")).strip().lower() in ("1", "true", "yes"):
                try:
                    highlight_document = _build_highlight_document(graph=graph, pool=pool, intent=intent)
                except Exception:
                    highlight_document = None
            if highlight_document is not None and highlight_document.highlights:
                pool = _select_from_highlight(pool, highlight_document)
            else:
                pool = legacy_executor.select_highlights(pool, asset_intent, graph)
            highlight_documents_by_key[key] = highlight_document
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
        planned_candidates = []
        enable_multi = str(job.preferences.get("enable_multi_shot_expansion", "")).strip().lower() in (
            "1", "true", "yes"
        )
        for raw_candidate in pool["selected_highlights"]:
            if enable_multi:
                planned_candidates.extend(
                    expand_event_sub_ranges(raw_candidate, remaining_budget_ns=remaining_target_ns)
                )
            else:
                planned_candidates.append(raw_candidate)
        for candidate in planned_candidates:
            candidate_budget_ns = remaining_target_ns
            planned_range = editorial_range_for_budget(candidate, candidate_budget_ns)
            budget_excluded = planned_range is None or (
                candidate_budget_ns is not None and candidate_budget_ns < frame_duration_ns
            )
            exclusion_reason = None
            if budget_excluded:
                exclusion_reason = "TARGET_BUDGET_EXHAUSTED: no complete frame or event peak fits"
            target_subject = _target_for_candidate(
                graph, {**candidate, "planned_source_range_ns": planned_range or candidate["source_range_ns"]},
            )
            editorial = candidate.get("editorial")
            if editorial and editorial["subject_ids"] and target_subject == "scene_anchor":
                exclusion_reason = "NO_TRACK_FOR_ANNOTATED_SUBJECT"
            camera_action = _allowed_camera_action(intent, candidate, editorial, target_subject)
            plan_intent = ShotIntent(
                target_subject=target_subject,
                narrative_intent=intent.style or "highlight",
                camera_action=camera_action,
                aspect_ratio=intent.aspect_ratio,
            )
            generated = generate_viewpoint_candidates(
                graph,
                target_subject,
                aspect_ratio=intent.aspect_ratio,
                source_range_ns=planned_range or tuple(candidate["source_range_ns"]),
                candidate_id=candidate["candidate_id"],
                review_id=candidate["review_id"],
                target_duration_ns=None if budget_excluded else candidate_budget_ns,
                source_dimensions=analysis.get("source_dimensions"),
                editorial=editorial,
                intent=plan_intent,
                edit_goal=intent.edit_goal,
            )
            chosen = next((
                item for item in generated
                if item.constraint_status == "SATISFIED"
                and item.plan.camera_action not in intent.camera_action_exclusions
                and (item.plan.camera_action == camera_action or (editorial and not intent.camera_action_pinned))
            ), None)
            if chosen is None and exclusion_reason is None:
                exclusion_reason = "NO_ELIGIBLE_SHOT_PLAN"
            aligned_duration_ns = None
            group_models: list[ShotCandidatePlan] = []
            for plan_candidate in generated:
                selected = plan_candidate is chosen and exclusion_reason is None
                rejected_reason = exclusion_reason
                if selected and candidate_budget_ns is not None:
                    try:
                        aligned_start, aligned_end = source_range_for_plan(
                            plan_candidate.plan, source_duration_ns, source_frame_rate,
                        )
                    except ValueError:
                        selected = False
                        rejected_reason = "NO_COMPLETE_OUTPUT_FRAME"
                    else:
                        peak = plan_candidate.plan.editorial and plan_candidate.plan.editorial.peak_range_ns
                        if peak and not (aligned_start <= peak[0] < peak[1] <= aligned_end):
                            selected = False
                            rejected_reason = "EVENT_PEAK_EXCEEDS_FRAME_ALIGNED_BUDGET"
                        else:
                            aligned_duration_ns = aligned_end - aligned_start
                            used_target_duration_ns += aligned_duration_ns
                            remaining_target_ns -= aligned_duration_ns
                if plan_candidate is chosen:
                    exclusion_reason = rejected_reason
                updated_candidate = plan_candidate.model_copy(
                    update={
                        "selected": selected,
                        "budget_status": (
                            "EXCLUDED" if rejected_reason else plan_candidate.budget_status
                        ),
                        "exclusion_reason": plan_candidate.exclusion_reason or rejected_reason,
                    }
                )
                asset_plan_candidates.append(updated_candidate)
                group_models.append(updated_candidate)
            all_grouped_candidates.append(group_models)
            asset_budget_entries.append(
                {
                    "review_id": candidate["review_id"],
                    "budget_status": "EXCLUDED" if exclusion_reason else "INCLUDED",
                    "remaining_before_ns": candidate_budget_ns,
                    "frame_aligned_duration_ns": aligned_duration_ns,
                    "remaining_after_ns": remaining_target_ns,
                    "exclusion_reason": exclusion_reason,
                }
            )
            candidates_for_review.append(candidate)
        for candidate, entry in zip(pool["selected_highlights"], asset_budget_entries):
            candidate["planning_exclusion_reason"] = entry["exclusion_reason"]
        pool["actual_remaining_target_duration_ns"] = remaining_target_ns
        pool["planning_budget_receipt"] = {
            "target_duration_ns": intent.target_duration_ns,
            "candidates": asset_budget_entries,
        }
        pool_path.write_text(json.dumps(pool, indent=2) + "\n", encoding="utf-8")
        project.save_extension(NAMESPACE, pool_document_id, pool)
        plan_document_id = f"shot_plans_{key}"
        asset_plan_document_ids[asset.asset_id] = plan_document_id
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
        artifacts.append(
            _highlight_plan_artifact(
                graph=graph,
                pool=pool,
                intent=intent,
                workspace_asset=workspace_asset,
                key=key,
                project=project,
                document=highlight_documents_by_key.get(key),
            )
        )
        failure_path = workspace_asset / "failure_receipts.jsonl"
        if failure_path.is_file():
            artifacts.append(
                ArtifactRef(
                    artifact_id=f"{key}_failure_receipts",
                    kind="failure_receipts",
                    uri=str(failure_path),
                    status="AVAILABLE",
                )
            )
        highlight_document = highlight_documents_by_key.get(key)
        if highlight_document is not None:
            metrics_path = workspace_asset / "highlight_metrics.json"
            metrics_path.write_text(
                json.dumps(_highlight_metrics(highlight_document), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            artifacts.append(
                ArtifactRef(
                    artifact_id=f"{key}_highlight_metrics",
                    kind="highlight_metrics",
                    uri=str(metrics_path),
                    status="AVAILABLE",
                )
            )
            writeback_path = workspace_asset / "highlight_writeback.json"
            writeback_path.write_text(
                json.dumps(
                    _highlight_writeback_receipt(highlight_document, pool),
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            artifacts.append(
                ArtifactRef(
                    artifact_id=f"{key}_highlight_writeback",
                    kind="highlight_writeback",
                    uri=str(writeback_path),
                    status="AVAILABLE",
                )
            )

    ordered, sequence_plan = direct_shot_sequence(
        all_grouped_candidates,
        edit_goal=intent.edit_goal,
        scene=intent.scene,
        pace=intent.pace,
        beat_times_ns=all_beat_times_ns,
        audio_cues=all_audio_cues,
        camera_action_pinned=intent.camera_action_pinned,
    )
    apply_sequence_selection(all_plan_candidates, ordered)
    first_graph_document_id = next(iter(graph_document_ids.values()), None)

    def save_plan_documents() -> None:
        project.save_extension(
            NAMESPACE,
            "sequence_plan",
            sequence_plan.model_dump(mode="json", by_alias=True),
        )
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
        for asset_id, document_id in asset_plan_document_ids.items():
            document = project.read_extension(NAMESPACE, document_id)
            document["candidates"] = [
                candidate
                for candidate in all_plan_candidates
                if candidate["plan"]["asset_id"] == asset_id
            ]
            project.save_extension(NAMESPACE, document_id, document)

    save_plan_documents()
    job.stage_refs["sequence_plan"] = str(
        project.path / "extensions" / NAMESPACE / "sequence_plan.json"
    )
    job.stage_refs["shot_plans"] = str(
        project.path / "extensions" / NAMESPACE / "shot_plans.json"
    )
    checked_report("RENDER", 0.75)
    render_kwargs = {"include_nle": job.output.include_uep}
    if horizon_lock and horizon_samples_by_asset:
        render_kwargs["horizon_samples_by_asset"] = horizon_samples_by_asset
    render_result = render_selected_project_shots(
        project,
        workspace / "renders",
        **render_kwargs,
    )
    # Section 6.5: nine-point post-render shot critic and bounded single-round local rework.
    critic_reports = _critic_reports(render_result)
    rework_receipts = []
    roll_receipts = []
    quality_by_shot = {
        shot["shot_id"]: shot.get("quality") or {} for shot in render_result["shots"]
    }
    planned_by_id = {item["plan"]["shot_id"]: item for item in all_plan_candidates}
    for critic_report in critic_reports:
        if (
            critic_report["status"] != "FAIL"
            or critic_report["rework_route"] not in ("ADJUST_VIEWPOINT", "SMOOTH_MOTION")
        ):
            continue
        failed_id = critic_report["shot_id"]
        failed = planned_by_id.get(failed_id)
        if failed is None:
            continue
        if not critic_report["checks"].get("visual_horizon_level", True):
            horizon = (
                (quality_by_shot.get(failed_id) or {}).get("perceptual") or {}
            ).get("visual_horizon") or {}
            confidence = float(horizon.get("confidence") or 0.0)
            tilt = float(horizon.get("worst_tilt_deg") or 0.0)
            if confidence >= 0.45 and abs(tilt) >= 7.0:
                current = float(failed["plan"].get("camera_roll_deg") or 0.0)
                corrected = max(-90.0, min(90.0, current - tilt))
                failed["plan"]["camera_roll_deg"] = corrected
                roll_receipts.append(
                    {
                        "shot_id": failed_id,
                        "rework_route": "ROLL_CORRECTION",
                        "tilt_deg": tilt,
                        "confidence": confidence,
                        "camera_roll_deg": corrected,
                        "reasons": critic_report["reasons"],
                    }
                )
                continue
        alternative = next(
            (
                item for item in all_plan_candidates
                if item["plan"]["asset_id"] == failed["plan"]["asset_id"]
                and item["plan"]["local_candidate_id"] == failed["plan"]["local_candidate_id"]
                and item["plan"]["shot_id"] != failed_id
                and item["plan"]["camera_action"] not in intent.camera_action_exclusions
                and (
                    not intent.camera_action_pinned
                    or item["plan"]["camera_action"] == intent.camera_action
                )
                and item["constraint_status"] == "SATISFIED"
                and item["budget_status"] == "INCLUDED"
            ),
            None,
        )
        if alternative is None:
            continue
        failed["selected"] = False
        alternative["selected"] = True
        rework_receipts.append(
            {
                "replaced_shot_id": failed_id,
                "replacement_shot_id": alternative["plan"]["shot_id"],
                "rework_route": critic_report["rework_route"],
                "reasons": critic_report["reasons"],
            }
        )
    if rework_receipts or roll_receipts:
        if rework_receipts:
            plan_by_shot_id = {item["plan"]["shot_id"]: item for item in all_plan_candidates}
            updated_groups = [
                [
                    ShotCandidatePlan.model_validate(plan_by_shot_id[item.plan.shot_id])
                    for item in group
                ]
                for group in all_grouped_candidates
            ]
            ordered, sequence_plan = direct_shot_sequence(
                updated_groups,
                edit_goal=intent.edit_goal,
                scene=intent.scene,
                pace=intent.pace,
                beat_times_ns=all_beat_times_ns,
                audio_cues=all_audio_cues,
                camera_action_pinned=intent.camera_action_pinned,
                excluded_shot_ids=frozenset(
                    receipt["replaced_shot_id"] for receipt in rework_receipts
                ),
            )
            apply_sequence_selection(all_plan_candidates, ordered)
        save_plan_documents()
        render_result = render_selected_project_shots(
            project,
            workspace / "renders",
            **render_kwargs,
        )
        critic_reports = _critic_reports(render_result)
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
