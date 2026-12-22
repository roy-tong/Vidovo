"""Highlight document selection, writeback receipt, metrics, and camera action helpers for edit_pipeline."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re

from agent360.editorial import CAMERA_ACTIONS, preferred_motion
from agent360.failure_receipts import append_failure_receipt
from agent360.highlight.engine import build_highlight_document
from agent360.highlight.integration import signals_from_pool
from agent360.highlight.taxonomy import HIGHLIGHT_CATEGORIES, category_for_event_type
from agent360.jobs import ArtifactRef
from agent360.multi_angle_runtime import preferred_viewpoint_from_shot_design
from agent360.spatial.critic import evaluate_post_render_shot_critic
from agent360.spatial.cinematography import assess_spherical_hazards
from agent360.spatial.planning import ShotPlanV2
from agent360.spatial.workflows import NAMESPACE
from uep.evaluation import temporal_iou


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


def _select_from_highlight(
    pool: dict,
    document,
    *,
    min_iou: float = 0.30,
    preferred_shots: dict[str, str] | None = None,
) -> dict:
    """Select candidate-pool entries that match human/reviewed highlight events
    and propagate chosen ShotDesign viewpoints/trajectories into rendering.
    """
    events = {event.event_id: event for event in document.events}
    shots_by_id = {shot.shot_id: shot for shot in getattr(document, "shots", [])}
    preferred_shots = dict(preferred_shots or {})
    selected: list[dict] = []
    seen: set[str] = set()
    unmatched: list[str] = []
    applied_viewpoints: dict[str, str] = {}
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
        chosen_entry = deepcopy(best)
        chosen_shot_id = preferred_shots.get(event.event_id) or preferred_shots.get(highlight.highlight_id)
        chosen_shot = shots_by_id.get(chosen_shot_id) if chosen_shot_id else None
        if chosen_shot is None:
            chosen_shot = next(
                (
                    s
                    for s in getattr(document, "shots", [])
                    if s.event_id == event.event_id and s.status == "SELECTED"
                ),
                None,
            )
        if chosen_shot is not None:
            chosen_entry["preferred_viewpoint"] = preferred_viewpoint_from_shot_design(chosen_shot)
            chosen_entry["highlight_event_id"] = event.event_id
            chosen_entry["highlight_id"] = highlight.highlight_id
            applied_viewpoints[event.event_id] = chosen_shot.shot_id
        selected.append(chosen_entry)
    updated = deepcopy(pool)
    updated["selected_highlights"] = selected
    updated["selection_status"] = "HUMAN_VERIFIED" if preferred_shots else "INFERRED"
    updated["selection_receipt"] = {
        "source": "highlight_plan",
        "document_id": document.document_id,
        "selected": len(selected),
        "selected_highlights": [item.highlight_id for item in document.highlights if item.selection == "selected"],
        "rejected_highlights": [item.highlight_id for item in document.highlights if item.selection == "rejected"],
        "unmatched_highlights": unmatched,
        "applied_viewpoints": applied_viewpoints,
        "minimum_time_iou": min_iou,
    }
    return updated


def _highlight_writeback_receipt(document, pool: dict) -> dict:
    """Record what a review document changed in the render selection."""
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
    """Build the optional panoramic highlight plan and attach it to the edit job."""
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


def _subject_has_panoramic_hazard(graph, subject_id: str, source_range_ns) -> bool:
    obj = next((item for item in graph.objects if item.object_id == subject_id), None)
    if obj is None:
        return False
    observations = [
        observation
        for track in obj.tracks
        for observation in track.observations
        if source_range_ns[0] <= observation.media_time_ns < source_range_ns[1]
    ]
    if not observations:
        return False
    middle = observations[len(observations) // 2]
    hazards = assess_spherical_hazards(
        middle.direction_xyz, middle.angular_radius_rad
    )
    return bool(hazards["hazards"])


def _target_for_candidate(graph, candidate: dict) -> str:
    start_ns, end_ns = candidate.get("planned_source_range_ns", candidate["source_range_ns"])
    editorial = candidate.get("editorial")
    declared_subjects = editorial["subject_ids"] if editorial else []
    if declared_subjects:
        # The event carries primary-first subject order. Prefer that order over
        # observation count so a secondary subject cannot displace the primary one.
        visible_declared = []
        for subject_id in declared_subjects:
            count = sum(
                start_ns <= observation.media_time_ns < end_ns
                for obj in graph.objects if obj.object_id == subject_id
                for track in obj.tracks
                for observation in track.observations
            )
            if count:
                visible_declared.append(subject_id)
        if not visible_declared:
            return "scene_anchor"
        safe_declared = [
            subject_id
            for subject_id in visible_declared
            if not _subject_has_panoramic_hazard(graph, subject_id, (start_ns, end_ns))
        ]
        return (safe_declared or visible_declared)[0]
    overlaps = []
    for obj in graph.objects:
        count = sum(
            start_ns <= observation.media_time_ns < end_ns
            for track in obj.tracks
            for observation in track.observations
        )
        if count:
            overlaps.append((-count, obj.object_id))
    if not overlaps:
        return "scene_anchor"
    safe = [
        item
        for item in overlaps
        if not _subject_has_panoramic_hazard(graph, item[1], (start_ns, end_ns))
    ]
    return min(safe or overlaps)[1]
