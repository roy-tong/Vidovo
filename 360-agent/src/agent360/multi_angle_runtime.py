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


def _wrap_deg(angle_deg: float) -> float:
    wrapped = (float(angle_deg) + 180.0) % 360.0 - 180.0
    return 180.0 if wrapped == -180.0 else wrapped


def preferred_viewpoint_from_shot_design(shot: ShotDesign) -> dict[str, Any]:
    """Convert a HighlightDocument ShotDesign (viewpoint + camera_path) into ShotPlanV2.preferred_viewpoint."""
    vp = shot.viewpoint
    payload: dict[str, Any] = {
        "shot_id": shot.shot_id,
        "event_id": shot.event_id,
        "scheme": shot.scheme,
        "label": f"{shot.scheme} ({vp.angle_class})",
        "yaw_deg": float(vp.yaw_deg),
        "pitch_deg": float(vp.pitch_deg),
        "roll_deg": float(vp.roll_deg),
        "hfov_deg": float(vp.hfov_deg),
        "allow_off_subject": True,
    }
    if shot.camera_path is not None and shot.camera_path.keyframes:
        payload["move"] = shot.camera_path.move
        payload["keyframes"] = [
            {
                "media_time_ns": int(kf.media_time_ns),
                "yaw_deg": float(kf.yaw_deg),
                "pitch_deg": float(kf.pitch_deg),
                "roll_deg": float(kf.roll_deg),
                "hfov_deg": float(kf.hfov_deg),
                "quaternion_wxyz": list(kf.quaternion_wxyz),
            }
            for kf in shot.camera_path.keyframes
        ]
    return payload


def preferred_viewpoint_for_intent(
    intent,
    graph: SpatialGraph,
    target_subject: str,
    source_range_ns: tuple[int, int],
) -> Optional[dict[str, Any]]:
    """Derive a concrete preferred_viewpoint when the user's prompt asks for a specific framing role."""
    pref = getattr(intent, "viewpoint_preference", None)
    focus = getattr(intent, "subject_focus", None)
    if not pref and not focus:
        return None
    if pref == "rider_follow" and focus != "road_ahead":
        # Default subject tracking already follows the primary subject; keep standard tracking unless overridden.
        return None

    base_yaw = 0.0
    base_pitch = 0.0
    start_ns, end_ns = source_range_ns
    if target_subject != "scene_anchor":
        obj = next((item for item in graph.objects if item.object_id == target_subject), None)
        if obj and obj.tracks:
            obs = [
                o
                for track in obj.tracks
                for o in track.observations
                if start_ns <= o.media_time_ns <= end_ns
            ]
            if not obs:
                obs = [o for track in obj.tracks for o in track.observations]
            if obs:
                mid = obs[len(obs) // 2]
                base_yaw, base_pitch = yaw_pitch_deg(mid.direction_xyz)

    if focus == "road_ahead" or pref == "road_pov":
        road_yaw = _wrap_deg(base_yaw + 180.0)
        return {
            "shot_id": f"intent_road_pov_{target_subject}",
            "scheme": "road_pov",
            "label": "第一人称道路",
            "yaw_deg": round(road_yaw, 2),
            "pitch_deg": -4.0,
            "roll_deg": 0.0,
            "hfov_deg": 94.0,
            "allow_off_subject": True,
        }
    if pref == "third_person_env" or focus == "environment":
        env_yaw = _wrap_deg(base_yaw + 48.0)
        return {
            "shot_id": f"intent_third_person_env_{target_subject}",
            "scheme": "third_person_env",
            "label": "第三人称环境",
            "yaw_deg": round(env_yaw, 2),
            "pitch_deg": max(-12.0, min(12.0, round(base_pitch - 2.0, 2))),
            "roll_deg": 0.0,
            "hfov_deg": 100.0,
            "allow_off_subject": True,
        }
    if pref == "dynamic_reveal":
        return {
            "shot_id": f"intent_dynamic_reveal_{target_subject}",
            "scheme": "dynamic_reveal",
            "label": "动态拉远揭示",
            "yaw_deg": round(base_yaw, 2),
            "pitch_deg": max(-12.0, min(12.0, round(base_pitch, 2))),
            "end_yaw_deg": round(_wrap_deg(base_yaw + 28.0), 2),
            "end_pitch_deg": max(-10.0, min(15.0, round(base_pitch + 3.0, 2))),
            "roll_deg": 0.0,
            "hfov_deg": 68.0,
            "end_hfov_deg": 104.0,
            "allow_off_subject": True,
        }
    return None


def build_multi_angle_options_for_event(
    *,
    event_id: str,
    source_range_ns: tuple[int, int],
    base_yaw_deg: float,
    base_pitch_deg: float,
    existing_shots: Sequence[ShotDesign] = (),
) -> list[dict[str, Any]]:
    """Build 4 distinct, watchable camera angle presets for a highlight event.

    Preserves existing HighlightDocument shot IDs where available and adds distinct
    cinematography angles (Rider Follow, Road POV, 3rd-Person Environment, Dynamic Pull-Back Reveal).
    """
    existing_by_scheme = {shot.scheme: shot for shot in existing_shots}
    start_ns, end_ns = source_range_ns

    def _kf_pair(
        yaw0: float,
        pitch0: float,
        fov0: float,
        yaw1: Optional[float] = None,
        pitch1: Optional[float] = None,
        fov1: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        y1 = yaw0 if yaw1 is None else yaw1
        p1 = pitch0 if pitch1 is None else pitch1
        f1 = fov0 if fov1 is None else fov1
        q0 = quaternion_from_euler(math.radians(yaw0), math.radians(-pitch0), 0.0).tolist()
        q1 = quaternion_from_euler(math.radians(y1), math.radians(-p1), 0.0).tolist()
        return [
            {
                "media_time_ns": int(start_ns),
                "yaw_deg": round(yaw0, 2),
                "pitch_deg": round(pitch0, 2),
                "roll_deg": 0.0,
                "hfov_deg": round(fov0, 2),
                "quaternion_wxyz": q0,
            },
            {
                "media_time_ns": int(end_ns),
                "yaw_deg": round(y1, 2),
                "pitch_deg": round(p1, 2),
                "roll_deg": 0.0,
                "hfov_deg": round(f1, 2),
                "quaternion_wxyz": q1,
            },
        ]

    options: list[dict[str, Any]] = []

    # 1. Subject / Rider Follow (mapped to best_moment shot if available)
    best = existing_by_scheme.get("best_moment")
    if best is not None:
        pv = preferred_viewpoint_from_shot_design(best)
        pv["angle_key"] = "rider_follow"
        pv["label"] = "主体跟拍"
        pv["description"] = "优先保留主体与核心动作，稳定跟随。"
        options.append(pv)
    else:
        options.append(
            {
                "shot_id": f"{event_id}_rider_follow",
                "event_id": event_id,
                "angle_key": "rider_follow",
                "scheme": "best_moment",
                "label": "主体跟拍",
                "description": "优先保留主体与核心动作，稳定跟随。",
                "yaw_deg": round(base_yaw_deg, 2),
                "pitch_deg": round(base_pitch_deg, 2),
                "roll_deg": 0.0,
                "hfov_deg": 78.0,
                "allow_off_subject": True,
                "keyframes": _kf_pair(base_yaw_deg, base_pitch_deg, 78.0),
            }
        )

    # 2. First-Person Forward Road POV (opposite hemisphere ~+180 deg)
    road_yaw = _wrap_deg(base_yaw_deg + 180.0)
    natural = existing_by_scheme.get("natural")
    road_shot_id = natural.shot_id if natural is not None else f"{event_id}_road_pov"
    options.append(
        {
            "shot_id": road_shot_id,
            "event_id": event_id,
            "angle_key": "road_pov",
            "scheme": "road_pov",
            "label": "第一人称道路",
            "description": "面向前方道路与弯道走势，地平线水平锁定。",
            "yaw_deg": round(road_yaw, 2),
            "pitch_deg": -4.0,
            "roll_deg": 0.0,
            "hfov_deg": 94.0,
            "allow_off_subject": True,
            "keyframes": _kf_pair(road_yaw, -4.0, 94.0),
        }
    )

    # 3. Third-Person Environment (3/4 wider angle)
    env_yaw = _wrap_deg(base_yaw_deg + 48.0)
    env_pitch = max(-12.0, min(12.0, base_pitch_deg - 2.0))
    options.append(
        {
            "shot_id": f"{event_id}_third_person_env",
            "event_id": event_id,
            "angle_key": "third_person_env",
            "scheme": "third_person_env",
            "label": "第三人称环境",
            "description": "兼顾主体与周围环境尺度，视野更开阔。",
            "yaw_deg": round(env_yaw, 2),
            "pitch_deg": round(env_pitch, 2),
            "roll_deg": 0.0,
            "hfov_deg": 100.0,
            "allow_off_subject": True,
            "keyframes": _kf_pair(env_yaw, env_pitch, 100.0),
        }
    )

    # 4. Dynamic Pull-Back Reveal (mapped to cinematic shot if available)
    cinematic = existing_by_scheme.get("cinematic")
    reveal_shot_id = cinematic.shot_id if cinematic is not None else f"{event_id}_dynamic_reveal"
    reveal_end_yaw = _wrap_deg(base_yaw_deg + 28.0)
    reveal_end_pitch = max(-10.0, min(15.0, base_pitch_deg + 3.0))
    options.append(
        {
            "shot_id": reveal_shot_id,
            "event_id": event_id,
            "angle_key": "dynamic_reveal",
            "scheme": "cinematic",
            "label": "动态拉远揭示",
            "description": "从主体出发平滑拉远并小幅横摇，揭示空间环境。",
            "yaw_deg": round(base_yaw_deg, 2),
            "pitch_deg": round(base_pitch_deg, 2),
            "end_yaw_deg": round(reveal_end_yaw, 2),
            "end_pitch_deg": round(reveal_end_pitch, 2),
            "roll_deg": 0.0,
            "hfov_deg": 68.0,
            "end_hfov_deg": 104.0,
            "allow_off_subject": True,
            "keyframes": _kf_pair(base_yaw_deg, base_pitch_deg, 68.0, reveal_end_yaw, reveal_end_pitch, 104.0),
        }
    )
    return options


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
            rendered_options.append(entry)
    return rendered_options


def apply_highlight_review_to_project(
    *,
    job,
    workspace: Path,
    reviewed_document: HighlightDocument,
    preferred_shots: dict[str, str],
    multi_angle_catalog: Optional[dict[str, list[dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """Apply reviewed highlight decisions & preferred camera angles with incremental re-rendering.

    Reuses unchanged shots byte-for-byte (same SHA-256) and re-renders ONLY shots whose
    preferred viewpoint or range changed, updating MP4 reel and UEP/NLE project outputs.
    """
    from agent360.job_executor import finalize_delivery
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
    shots_by_id = {shot.shot_id: shot for shot in reviewed_document.shots}
    events_by_id = {event.event_id: event for event in reviewed_document.events}
    multi_angle_by_shot: dict[str, dict[str, Any]] = {}
    for event_opts in (multi_angle_catalog or {}).values():
        for opt in event_opts:
            if isinstance(opt, dict) and opt.get("shot_id"):
                multi_angle_by_shot[str(opt["shot_id"])] = opt

    # Map each selected/rejected highlight event to its chosen preferred_viewpoint (if any).
    selected_event_ranges: list[tuple[str, tuple[int, int], Optional[dict[str, Any]]]] = []
    rejected_event_ranges: list[tuple[int, int]] = []
    for hl in reviewed_document.highlights:
        event = events_by_id.get(hl.event_id)
        if event is None:
            continue
        if hl.selection == "rejected":
            rejected_event_ranges.append(event.source_range_ns)
            continue
        if hl.selection != "selected":
            continue
        chosen_shot_id = preferred_shots.get(hl.event_id) or preferred_shots.get(hl.highlight_id)
        pv: Optional[dict[str, Any]] = None
        if chosen_shot_id:
            if chosen_shot_id in multi_angle_by_shot:
                pv = deepcopy(multi_angle_by_shot[chosen_shot_id])
                pv.pop("preview_path", None)
                pv.pop("preview_sha256", None)
                pv.pop("preview_range_ns", None)
            elif chosen_shot_id in shots_by_id:
                pv = preferred_viewpoint_from_shot_design(shots_by_id[chosen_shot_id])
        else:
            default_shot = next(
                (s for s in reviewed_document.shots if s.event_id == hl.event_id and s.status == "SELECTED"),
                None,
            )
            if default_shot is not None:
                pv = preferred_viewpoint_from_shot_design(default_shot)
        selected_event_ranges.append((hl.event_id, event.source_range_ns, pv))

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

    for entry in candidates_list:
        plan_dict = entry["plan"]
        if plan_dict.get("asset_id") != reviewed_document.asset_id:
            continue
        plan_range = tuple(plan_dict["source_range_ns"])
        best_match = None
        best_iou = 0.0
        for ev_id, ev_range, pv in selected_event_ranges:
            iou = temporal_iou(ev_range, plan_range)
            if iou > best_iou:
                best_iou = iou
                best_match = (ev_id, ev_range, pv)
        if best_match is not None and best_iou >= 0.15:
            ev_id, _, pv = best_match
            if entry.get("selected") or ev_id not in matched_events:
                entry["selected"] = True
                matched_events.add(ev_id)
                if pv is not None:
                    prev_pv = plan_dict.get("preferred_viewpoint")
                    if prev_pv != pv:
                        plan_dict["preferred_viewpoint"] = pv
                        plan_dict["plan_revision"] = int(plan_dict.get("plan_revision") or 1) + 1
                        plan_dict["status"] = "HUMAN_VERIFIED"
                        updated_shot_ids.append(plan_dict["shot_id"])
        elif entry.get("selected"):
            if any(temporal_iou(rej_range, plan_range) >= 0.30 for rej_range in rejected_event_ranges):
                entry["selected"] = False

    # Synthesize ShotCandidatePlans for selected highlight events that had no prior candidate plan
    # (e.g. when HighlightDocument has 5 events while initial auto-edit only planned 3 shots).
    graph = graphs_by_asset.get(reviewed_document.asset_id) or next(iter(graphs_by_asset.values()), None)
    if graph is not None:
        aspect_ratio = job.output.aspect_ratio if job.output.aspect_ratio in ("16:9", "9:16") else "16:9"
        for ev_id, ev_range, pv in selected_event_ranges:
            if ev_id in matched_events:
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

    # Rebuild sequence_plan from updated selected candidates so plans_to_render matches current selections.
    cand_models = [ShotCandidatePlan.model_validate(item) for item in candidates_list]
    if any(c.selected for c in cand_models):
        ordered, seq_plan = rebuild_sequence_plan(cand_models)
        apply_sequence_selection(candidates_list, ordered)
        new_project.save_extension(
            NAMESPACE,
            "sequence_plan",
            seq_plan.model_dump(mode="json", by_alias=True),
        )
    new_project.save_extension(NAMESPACE, "shot_plans", payload)
    render_result = render_selected_project_shots(
        new_project,
        version_workspace / "renders",
        include_nle=job.output.include_uep,
        reuse_from_project=previous_project,
    )
    delivery = finalize_delivery(
        job,
        version_workspace,
        render_result["shots"],
        [],
        [],
        [render_result["receipt"]],
        project=new_project,
        render_result=render_result,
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
