"""Multi-angle cinematography proposals, fast spherical previews, and incremental highlight re-rendering."""

from __future__ import annotations

import json
import math
import shutil
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import numpy as np

from agent360.director import apply_sequence_selection, direct_shot_sequence
from agent360.highlight.contracts import HighlightDocument, ShotDesign
from agent360.highlight.viewpoints import yaw_pitch_deg
from agent360.spatial.graph import SpatialGraph
from agent360.spatial.planning import (
    ShotCandidatePlan,
    ShotPlanV2,
    compile_camera_trajectory,
)
from agent360.spatial.workflows import NAMESPACE, render_selected_project_shots
from uep.encoding import default_video_codec
from uep.media import EquirectangularSphericalStream
from uep.project import RenderRecipe, UEPProject, model_sha256, sha256_file
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler, slerp
from uep.stream_render import render_stream_shot
from uep.validation import _path_from_uri


from agent360.multi_angle_report import (
    _wrap_deg,
    build_multi_angle_option_report,
    build_multi_angle_options_for_event,
    preferred_viewpoint_for_intent,
    preferred_viewpoint_from_shot_design,
)

def render_multi_angle_previews(
    *,
    spherical_path: Path,
    asset_id: str,
    event_id: str,
    source_range_ns: tuple[int, int],
    options: Sequence[dict[str, Any]],
    output_dir: Path,
    aspect_ratio: str = "9:16",
    max_preview_seconds: float = 4.0,
    cancelled: Optional[Callable[[], bool]] = None,
) -> list[dict[str, Any]]:
    """Render fast low-resolution spherical preview MP4s for each candidate angle of an event."""
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    width, height = (270, 480) if aspect_ratio == "9:16" else (480, 270)
    aspect_tuple = (9, 16) if aspect_ratio == "9:16" else (16, 9)
    source_sha = sha256_file(spherical_path)
    rendered_options: list[dict[str, Any]] = []

    with EquirectangularSphericalStream(spherical_path) as stream:
        start_ns = max(0, min(source_range_ns[0], stream.duration_ns))
        max_ns = int(round(max_preview_seconds * 1_000_000_000))
        end_ns = min(stream.duration_ns, max(start_ns + 400_000_000, min(source_range_ns[1], start_ns + max_ns)))
        if end_ns <= start_ns:
            return [dict(item) for item in options]
        fps = stream.frame_rate
        # Sample one midpoint ERP frame to estimate global 360-sphere visual horizon leveling
        # so tilted handlebar/selfie-stick mounts are leveled across all candidate angles.
        from uep.horizon import apply_spherical_visual_horizon_leveling

        mid_erp_rgb: Optional[np.ndarray] = None
        try:
            mid_ns = (start_ns + end_ns) // 2
            mid_frame = stream.read_frame(mid_ns)
            if mid_frame is not None:
                mid_erp_rgb = mid_frame.rgb
        except Exception:
            mid_erp_rgb = None
        for opt in options:
            if cancelled is not None and cancelled():
                break
            entry = deepcopy(dict(opt))
            yaw0 = float(entry.get("yaw_deg", 0.0))
            pitch0 = float(entry.get("pitch_deg", 0.0))
            yaw1 = float(entry.get("end_yaw_deg", yaw0))
            pitch1 = float(entry.get("end_pitch_deg", pitch0))
            roll = float(entry.get("roll_deg", 0.0))
            fov0 = math.radians(max(25.0, min(135.0, float(entry.get("hfov_deg", 82.0)))))
            fov1 = math.radians(max(25.0, min(135.0, float(entry.get("end_hfov_deg", entry.get("hfov_deg", 82.0))))))
            q0 = quaternion_from_euler(math.radians(yaw0), math.radians(-pitch0), math.radians(roll))
            q1 = quaternion_from_euler(math.radians(yaw1), math.radians(-pitch1), math.radians(roll))
            kfs = [
                VirtualCameraKeyframe(media_time_ns=start_ns, quaternion_wxyz=q0.tolist(), hfov_rad=fov0),
                VirtualCameraKeyframe(
                    media_time_ns=(start_ns + end_ns) // 2,
                    quaternion_wxyz=slerp(q0, q1, 0.5).tolist(),
                    hfov_rad=0.5 * (fov0 + fov1),
                ),
                VirtualCameraKeyframe(media_time_ns=end_ns, quaternion_wxyz=q1.tolist(), hfov_rad=fov1),
            ]
            cam = VirtualCamera(
                camera_id=f"preview_{entry['shot_id']}",
                reference_frame="horizon",
                aspect_ratio=aspect_tuple,
                keyframes=kfs,
            )
            horizon_receipt: dict[str, Any] = {"applied": False, "status": "UNAVAILABLE"}
            if mid_erp_rgb is not None and abs(roll) < 1e-3:
                cam, horizon_receipt = apply_spherical_visual_horizon_leveling(cam, mid_erp_rgb)
                if horizon_receipt.get("applied"):
                    entry["horizon_leveling"] = horizon_receipt
                    entry["keyframes"] = [
                        {
                            "media_time_ns": int(kf.media_time_ns),
                            "yaw_deg": round(yaw0 if idx == 0 else yaw1, 2),
                            "pitch_deg": round(pitch0 if idx == 0 else pitch1, 2),
                            "roll_deg": 0.0,
                            "hfov_deg": round(math.degrees(kf.hfov_rad), 2),
                            "quaternion_wxyz": list(kf.quaternion_wxyz),
                        }
                        for idx, kf in enumerate(cam.keyframes)
                    ]
            cam_hash = model_sha256(cam)
            recipe = RenderRecipe(
                recipe_id=f"preview_{entry['shot_id']}_{cam_hash[:8]}",
                asset_id=asset_id,
                asset_sha256=source_sha,
                camera_id=cam.camera_id,
                virtual_camera_sha256=cam_hash,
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
            safe_name = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in str(entry["shot_id"]))
            preview_path = output_dir / f"preview_{safe_name}.mp4"
            result = render_stream_shot(stream, cam, recipe, preview_path)
            entry["preview_path"] = str(result.output_path)
            entry["preview_sha256"] = result.sha256
            entry["preview_range_ns"] = [start_ns, end_ns]
            entry["source_sha256"] = source_sha
            entry["preview_camera_sha256"] = cam_hash
            entry["preview_render_recipe_sha256"] = model_sha256(recipe)
            entry["preview_frame_rate"] = [fps.numerator, fps.denominator]
            rendered_options.append(entry)
    return rendered_options


def _normalize_viewpoint_dict(pv: dict[str, Any]) -> dict[str, Any]:
    """Strip volatile preview-only fields before persisting or comparing viewpoints."""
    cleaned = deepcopy(pv)
    for preview_field in (
        "preview_path",
        "preview_sha256",
        "preview_range_ns",
        "source_sha256",
        "preview_camera_sha256",
        "preview_render_recipe_sha256",
        "preview_frame_rate",
        "preview_url",
    ):
        cleaned.pop(preview_field, None)
    return cleaned


def apply_highlight_review_to_project(
    *,
    job,
    workspace: Path,
    reviewed_document: HighlightDocument,
    preferred_shots: dict[str, str],
    multi_angle_catalog: Optional[dict[str, list[dict[str, Any]]]] = None,
    explicit_decisions: Optional[dict[str, str]] = None,
    resequence: bool = False,
) -> dict[str, Any]:
    """Apply reviewed highlight decisions & preferred camera angles with strict single-shot isolation.

    Reuses unchanged shots byte-for-byte (same SHA-256) and re-renders ONLY shots whose
    preferred viewpoint or explicit selection changed. Never overwrites untouched shots with
    default viewpoints and never silently resequences or mutates untouched shot actions.
    """
    from agent360.edit_pipeline_highlight import _critic_reports
    from agent360.job_executor import finalize_delivery
    from agent360.qa.post_render_verifier import verify_rendered_sequence_pixels
    from agent360.review_pipeline import _copy_extensions, _next_version

    previous_path = Path(job.stage_refs.get("project_path") or (workspace / "project.uep"))
    if not (previous_path / "manifest.json").is_file():
        raise ValueError("job does not have a rendered UEP project to update")
    previous_project = UEPProject.open(previous_path)

    version_num = _next_version(workspace)
    version_workspace = workspace / "versions" / f"v{version_num}"
    version_workspace.mkdir(parents=True, exist_ok=True)
    new_project = UEPProject.create(version_workspace / "project.uep", job.task)
    _copy_extensions(previous_project, new_project)

    payload = deepcopy(new_project.read_extension(NAMESPACE, "shot_plans"))
    prev_seq_ext = None
    try:
        prev_seq_ext = deepcopy(new_project.read_extension(NAMESPACE, "sequence_plan"))
    except Exception:
        prev_seq_ext = None
    shots_by_id = {shot.shot_id: shot for shot in reviewed_document.shots}
    events_by_id = {event.event_id: event for event in reviewed_document.events}
    multi_angle_by_shot: dict[str, dict[str, Any]] = {}
    for event_opts in (multi_angle_catalog or {}).values():
        for opt in event_opts:
            if isinstance(opt, dict) and opt.get("shot_id"):
                multi_angle_by_shot[str(opt["shot_id"])] = opt

    # Only collect EXPLICIT angle overrides and EXPLICIT selection changes.
    # Untouched events MUST NOT get default viewpoints overwritten onto existing clips.
    explicit_angle_overrides: list[tuple[str, tuple[int, int], dict[str, Any]]] = []
    explicit_selected_events: list[tuple[str, tuple[int, int], Optional[dict[str, Any]]]] = []
    rejected_event_ranges: list[tuple[int, int]] = []
    explicit_dec = dict(explicit_decisions or {})
    for hl in reviewed_document.highlights:
        event = events_by_id.get(hl.event_id)
        if event is None:
            continue
        if hl.selection == "rejected":
            rejected_event_ranges.append(event.source_range_ns)
            continue
        chosen_shot_id = preferred_shots.get(hl.event_id) or preferred_shots.get(hl.highlight_id)
        pv: Optional[dict[str, Any]] = None
        if chosen_shot_id:
            if chosen_shot_id in multi_angle_by_shot:
                pv = _normalize_viewpoint_dict(multi_angle_by_shot[chosen_shot_id])
            elif chosen_shot_id in shots_by_id:
                pv = _normalize_viewpoint_dict(preferred_viewpoint_from_shot_design(shots_by_id[chosen_shot_id]))
        if pv is not None:
            explicit_angle_overrides.append((hl.event_id, event.source_range_ns, pv))
        # Only synthesize/add newly selected highlights if explicitly selected in this review payload
        if hl.selection == "selected" and (
            hl.highlight_id in explicit_dec or chosen_shot_id is not None
        ):
            explicit_selected_events.append((hl.event_id, event.source_range_ns, pv))

    from agent360.director import rebuild_sequence_plan
    from agent360.spatial.planning import ShotIntent, build_shot_plan
    from uep.evaluation import temporal_iou

    graph_doc_ids = payload.get("graph_document_ids") or {}
    graphs_by_asset: dict[str, SpatialGraph] = {}
    for doc_id in graph_doc_ids.values():
        try:
            g = SpatialGraph.model_validate(new_project.read_extension(NAMESPACE, doc_id))
            graphs_by_asset[g.asset_id] = g
        except Exception:
            pass
    if not graphs_by_asset and payload.get("graph_document_id"):
        g = SpatialGraph.model_validate(new_project.read_extension(NAMESPACE, payload["graph_document_id"]))
        graphs_by_asset[g.asset_id] = g

    candidates_list = payload.setdefault("candidates", [])
    updated_shot_ids: list[str] = []
    matched_events: set[str] = set()
    selection_changed = False

    # 1. Apply explicit angle overrides ONLY to matching clips (prefer already-selected clip).
    for ev_id, ev_range, pv in explicit_angle_overrides:
        best_entry = None
        best_score = (False, 0.0)
        for entry in candidates_list:
            plan_dict = entry["plan"]
            if plan_dict.get("asset_id") != reviewed_document.asset_id:
                continue
            plan_range = tuple(plan_dict["source_range_ns"])
            iou = temporal_iou(ev_range, plan_range)
            if iou < 0.15:
                continue
            score = (bool(entry.get("selected")), iou)
            if score > best_score:
                best_score = score
                best_entry = entry
        if best_entry is not None:
            plan_dict = best_entry["plan"]
            matched_events.add(ev_id)
            if not best_entry.get("selected"):
                best_entry["selected"] = True
                selection_changed = True
            prev_pv = plan_dict.get("preferred_viewpoint")
            prev_norm = _normalize_viewpoint_dict(prev_pv) if isinstance(prev_pv, dict) else prev_pv
            if prev_norm != pv:
                plan_dict["preferred_viewpoint"] = pv
                plan_dict["plan_revision"] = int(plan_dict.get("plan_revision") or 1) + 1
                plan_dict["status"] = "HUMAN_VERIFIED"
                updated_shot_ids.append(plan_dict["shot_id"])

    # 2. Apply explicit rejections ONLY to currently selected shots overlapping rejected ranges.
    for entry in candidates_list:
        if not entry.get("selected"):
            continue
        plan_dict = entry["plan"]
        if plan_dict.get("asset_id") != reviewed_document.asset_id:
            continue
        plan_range = tuple(plan_dict["source_range_ns"])
        if any(temporal_iou(rej_range, plan_range) >= 0.30 for rej_range in rejected_event_ranges):
            entry["selected"] = False
            selection_changed = True

    # 3. Synthesize ShotCandidatePlans ONLY for explicitly selected/overridden events missing from candidates.
    graph = graphs_by_asset.get(reviewed_document.asset_id) or next(iter(graphs_by_asset.values()), None)
    if graph is not None:
        aspect_ratio = job.output.aspect_ratio if job.output.aspect_ratio in ("16:9", "9:16") else "16:9"
        for ev_id, ev_range, pv in explicit_selected_events:
            if ev_id in matched_events:
                continue
            already_covered = any(
                entry.get("selected")
                and entry["plan"].get("asset_id") == reviewed_document.asset_id
                and temporal_iou(ev_range, tuple(entry["plan"]["source_range_ns"])) >= 0.15
                for entry in candidates_list
            )
            if already_covered:
                matched_events.add(ev_id)
                continue
            intent = ShotIntent(
                target_subject="scene_anchor",
                narrative_intent="highlight",
                camera_action="Follow",
                aspect_ratio=aspect_ratio,
            )
            plan = build_shot_plan(
                graph,
                intent,
                source_range_ns=ev_range,
                candidate_id=ev_id,
                review_id=f"{graph.asset_id}:{ev_id}",
                confidence=0.8,
            )
            if pv is not None:
                plan = plan.model_copy(
                    update={
                        "preferred_viewpoint": pv,
                        "status": "HUMAN_VERIFIED",
                    }
                )
            compile_camera_trajectory(plan, graph)
            cand = ShotCandidatePlan(
                plan=plan,
                recommendation_reason="Selected from highlight multi-angle review.",
                selected=True,
                constraint_status=plan.constraint_status,
                budget_status="INCLUDED",
                score=1.0,
            )
            candidates_list.append(cand.model_dump(mode="json", by_alias=True))
            updated_shot_ids.append(plan.shot_id)
            matched_events.add(ev_id)
            selection_changed = True

    # 4. Preserve sequence order & untouched shot actions! Only rebuild sequence when selection
    # changed or caller explicitly requests resequence=True, and ALWAYS pin camera actions and
    # preserve original edit_goal / scene from previous sequence_plan.
    cand_models = [ShotCandidatePlan.model_validate(item) for item in candidates_list]
    if any(c.selected for c in cand_models) and (resequence or selection_changed or prev_seq_ext is None):
        orig_goal = str((prev_seq_ext or {}).get("edit_goal") or "balanced")
        orig_scene = (prev_seq_ext or {}).get("scene")
        ordered, seq_plan = rebuild_sequence_plan(
            cand_models,
            edit_goal=orig_goal,
            scene=orig_scene,
            camera_action_pinned=not resequence,
        )
        apply_sequence_selection(candidates_list, ordered)
        new_project.save_extension(
            NAMESPACE,
            "sequence_plan",
            seq_plan.model_dump(mode="json", by_alias=True),
        )
    elif prev_seq_ext is not None:
        # Keep previous sequence_plan intact; update timestamps/revisions only for changed shots.
        new_project.save_extension(NAMESPACE, "sequence_plan", prev_seq_ext)

    new_project.save_extension(NAMESPACE, "shot_plans", payload)
    render_result = render_selected_project_shots(
        new_project,
        version_workspace / "renders",
        include_nle=job.output.include_uep,
        reuse_from_project=previous_project,
    )

    # 5. Carry forward and recompute quality receipts so revised delivery.json never hides defects.
    critic_list = _critic_reports(render_result)
    unresolved = [r["shot_id"] for r in critic_list if r.get("status") != "PASS"]
    critic_summary = {
        "status": "PASS" if not unresolved else "PASS_WITH_GAP",
        "reports": critic_list,
        "unresolved_shot_ids": unresolved,
        "rework_receipts": [],
    }
    pixel_verification = verify_rendered_sequence_pixels(render_result["shots"])
    render_result_with_qa = {
        **render_result,
        "shot_critic": critic_summary,
        "pixel_verification": pixel_verification,
    }
    # Preserve prior film_critic summary if available in previous workspace delivery.json
    prior_delivery_path = workspace / "delivery.json"
    if prior_delivery_path.is_file():
        try:
            prior_delivery = json.loads(prior_delivery_path.read_text(encoding="utf-8"))
            if "film_critic" in prior_delivery:
                render_result_with_qa["film_critic"] = prior_delivery["film_critic"]
        except (OSError, json.JSONDecodeError):
            pass

    delivery = finalize_delivery(
        job,
        version_workspace,
        render_result["shots"],
        [],
        [],
        [render_result["receipt"]],
        project=new_project,
        render_result=render_result_with_qa,
    )
    reused_ids = [shot["shot_id"] for shot in render_result["shots"] if shot.get("reused")]
    rerendered_ids = [
        shot["shot_id"]
        for shot in render_result["shots"]
        if shot.get("render_status") == "RENDERED" and not shot.get("reused")
    ]
    shot_hashes = {
        shot["shot_id"]: shot.get("sha256")
        for shot in render_result["shots"]
        if shot.get("sha256")
    }
    return {
        "status": delivery.get("status", "PARTIAL"),
        "version": f"v{version_num}",
        "project_path": str(new_project.path),
        "updated_shot_ids": updated_shot_ids,
        "reused_shot_ids": reused_ids,
        "rerendered_shot_ids": rerendered_ids,
        "shot_hashes": shot_hashes,
        "shot_critic": critic_summary,
        "pixel_verification": pixel_verification.model_dump(mode="json", by_alias=True),
        "artifacts": [a.model_dump(mode="json") for a in delivery.get("artifacts", [])],
        "shots": [
            {
                "shot_id": s["shot_id"],
                "output": s.get("output"),
                "sha256": s.get("sha256"),
                "reused": bool(s.get("reused")),
                "preferred_viewpoint": (s.get("plan") or {}).get("preferred_viewpoint"),
                "camera": s.get("camera"),
            }
            for s in render_result["shots"]
        ],
    }
