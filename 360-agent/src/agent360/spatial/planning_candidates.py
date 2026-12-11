from __future__ import annotations

import math
from typing import Literal, Optional, Tuple

import numpy as np
from pydantic import Field

from agent360.editorial import CAMERA_ACTIONS, CameraAction
from agent360.spatial.cinematography import (
    ShotScale,
    ViewpointType,
    analyze_multi_subject_framing,
    compute_viewpoint_utility,
)
from agent360.spatial.graph import SpatialGraph
from agent360.spatial.planning import (
    EditorialShot,
    PlanningModel,
    ShotIntent,
    ShotPlanV2,
    _track_for_subject,
    build_shot_plan,
    compile_camera_trajectory,
)


class ShotCandidatePlan(PlanningModel):
    plan: ShotPlanV2
    recommendation_reason: str
    selected: bool = False
    budget_status: Literal["INCLUDED", "EXCLUDED"] = "INCLUDED"
    exclusion_reason: Optional[str] = None
    motion_quality: float = Field(default=0.0, ge=0, le=1)
    subject_completeness: float = Field(default=0.0, ge=0, le=1)
    intent_match: float = Field(default=0.0, ge=0, le=1)
    constraint_status: Literal["UNCHECKED", "SATISFIED", "UNSATISFIED", "CONFLICTED"] = "UNCHECKED"
    score: float = 0.0


def _infer_viewpoint_and_scale(
    event: dict,
    subject: str,
    action: CameraAction,
    graph: Optional[SpatialGraph] = None,
    source_range_ns: Optional[Tuple[int, int]] = None,
) -> tuple[ViewpointType, ShotScale, Literal["establishing", "action", "detail", "reaction", "transition", "ending"]]:
    """Infer Section 3.1 viewpoint, Section 3.2 shot scale, and Section 5.1 shot role."""
    scene = event["scene"]
    event_type = event["event_type"]

    viewpoint: ViewpointType
    if scene == "pov" and action in ("Static", "Follow"):
        viewpoint = "POV"
    elif event_type in ("reaction", "group_reaction", "applause"):
        viewpoint = "Reaction"
    elif subject == "scene_anchor" or action == "Reveal" or event_type == "scenery_reveal":
        viewpoint = "Environment"
    elif action == "Pan" and scene in ("sports", "performance", "pets"):
        viewpoint = "Side"
    elif action == "Zoom":
        viewpoint = "Reaction" if scene in ("family", "social") else "Front"
    elif action == "Static" and scene in ("family", "social", "performance"):
        viewpoint = "Front"
    elif action == "Follow" and scene == "sports" and event_type in ("turn", "overtake", "finish"):
        viewpoint = "Rear"
    else:
        viewpoint = "Follow"

    if graph is not None and subject != "scene_anchor" and viewpoint in ("Follow", "Front", "Rear"):
        try:
            track = _track_for_subject(graph, subject, source_range_ns)
            obs = sorted(track.observations, key=lambda item: item.media_time_ns)
            if source_range_ns:
                obs = [o for o in obs if source_range_ns[0] <= o.media_time_ns <= source_range_ns[1]]
            if len(obs) >= 2:
                dr = obs[-1].angular_radius_rad - obs[0].angular_radius_rad
                d_start = np.asarray(obs[0].direction_xyz, dtype=np.float64)
                d_end = np.asarray(obs[-1].direction_xyz, dtype=np.float64)
                lateral_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(d_start, d_end))))))
                if action == "Pan" and lateral_deg >= 18.0:
                    viewpoint = "Side"
                elif action == "Follow" and dr < -0.04 and scene in ("sports", "pov"):
                    viewpoint = "Rear"
                elif action in ("Static", "Zoom") and dr > 0.04 and scene in ("family", "pets", "social"):
                    viewpoint = "Front"
        except ValueError:
            pass

    scale: ShotScale
    if viewpoint == "Environment" and event_type in ("scenery_reveal", "arrival") and scene == "travel":
        scale = "extreme_wide"
    elif viewpoint in ("Environment", "POV"):
        scale = "wide"
    elif action == "Zoom" and event_type in ("local_detail",):
        scale = "detail"
    elif action == "Zoom" or (viewpoint == "Reaction" and scene in ("family", "pets")):
        scale = "close_up"
    elif scene in ("family", "social") and action == "Static":
        scale = "medium"
    elif scene in ("sports", "pov", "performance") and event_type in ("jump", "turn", "obstacle", "climax"):
        scale = "medium_wide"
    else:
        scale = "medium_wide"

    role: Literal["establishing", "action", "detail", "reaction", "transition", "ending"]
    if event_type in ("reaction", "group_reaction", "applause") or viewpoint == "Reaction":
        role = "reaction"
    elif scale in ("detail",) or (action == "Zoom" and event_type == "local_detail"):
        role = "detail"
    elif viewpoint == "Environment" and event_type in ("scenery_reveal", "arrival", "entrance"):
        role = "establishing"
    elif event_type in ("finish",):
        role = "ending"
    elif action == "Reveal":
        role = "transition"
    else:
        role = "action"

    return viewpoint, scale, role


def _editorial_shot(
    event: dict,
    subject: str,
    action: CameraAction,
    graph: Optional[SpatialGraph] = None,
    source_range_ns: Optional[Tuple[int, int]] = None,
) -> EditorialShot:
    viewpoint, scale, role = _infer_viewpoint_and_scale(event, subject, action, graph, source_range_ns)
    return EditorialShot(
        event_id=event["event_id"],
        scene=event["scene"],
        role=role,
        scale=scale,
        viewpoint=viewpoint,
        subject_ids=event["subject_ids"],
        peak_range_ns=event["phases"].get("peak"),
        evidence_refs=event["evidence_refs"],
        viewport_end_direction_xyz=event.get("viewport_end_direction_xyz"),
    )


def _multi_subject_scene_anchor(
    graph: SpatialGraph,
    subject_ids: list[str],
    source_range_ns: Optional[Tuple[int, int]],
) -> Optional[dict]:
    if len(subject_ids) < 2:
        return None
    dirs = []
    radii = []
    for sid in subject_ids:
        try:
            track = _track_for_subject(graph, sid, source_range_ns)
            obs = track.observations
            if source_range_ns:
                in_range = [o for o in obs if source_range_ns[0] <= o.media_time_ns <= source_range_ns[1]]
                obs = in_range or obs
            mid = obs[len(obs) // 2]
            dirs.append(mid.direction_xyz)
            radii.append(mid.angular_radius_rad)
        except ValueError:
            continue
    if len(dirs) < 2:
        return None
    return analyze_multi_subject_framing(dirs, radii)


def generate_viewpoint_candidates(
    graph: SpatialGraph,
    target_subject: str,
    aspect_ratio: Literal["16:9", "9:16"] = "16:9",
    source_range_ns: Optional[Tuple[int, int]] = None,
    candidate_id: Optional[str] = None,
    review_id: Optional[str] = None,
    scene_direction_xyz: Optional[Tuple[float, float, float]] = None,
    target_duration_ns: Optional[int] = None,
    *,
    source_dimensions: Optional[Tuple[int, int]] = None,
    editorial: Optional[dict] = None,
    intent: Optional[ShotIntent] = None,
    edit_goal: str = "balanced",
) -> list[ShotCandidatePlan]:
    reasons = {
        "Static": "Stable observation of the subject with minimal camera movement",
        "Follow": "Keep the tracked subject centered through the event",
        "Pan": "Ease between two observed subject directions",
        "Zoom": "Narrow the view around a fixed observation direction",
        "Reveal": "Progress from the subject toward the surrounding environment",
    }
    actions = ("Static", "Follow", "Reveal")
    if editorial is not None or (intent and intent.camera_action in ("Pan", "Zoom")):
        actions = CAMERA_ACTIONS

    multi_framing = (
        _multi_subject_scene_anchor(graph, editorial["subject_ids"], source_range_ns)
        if editorial and len(editorial.get("subject_ids", [])) >= 2
        else None
    )
    resolved_scene_dir = (
        tuple(multi_framing["shared_direction_xyz"])
        if multi_framing and multi_framing.get("shared_direction_xyz")
        else (editorial.get("viewport_start_direction_xyz") or scene_direction_xyz if editorial else scene_direction_xyz)
    )

    candidates = [
        ShotCandidatePlan(
            plan=build_shot_plan(
                graph,
                ShotIntent(
                    target_subject=target_subject,
                    camera_action=action,
                    aspect_ratio=aspect_ratio,
                ),
                source_range_ns=source_range_ns,
                candidate_id=candidate_id,
                review_id=review_id,
                scene_direction_xyz=resolved_scene_dir,
                target_duration_ns=target_duration_ns,
                source_dimensions=source_dimensions,
                editorial=_editorial_shot(editorial, target_subject, action, graph, source_range_ns) if editorial else None,
                confidence=editorial["confidence"] if editorial else 0.5,
            ),
            recommendation_reason=reasons[action],
        )
        for action in actions
        if editorial is None or target_subject != "scene_anchor" or action in ("Static", "Reveal")
        or (action == "Pan" and editorial.get("viewport_end_direction_xyz") is not None)
    ]
    return rank_viewpoint_candidates(candidates, graph, intent, edit_goal=edit_goal)


def rank_viewpoint_candidates(
    candidates: list[ShotCandidatePlan],
    graph: SpatialGraph,
    intent: Optional[ShotIntent] = None,
    *,
    edit_goal: str = "balanced",
) -> list[ShotCandidatePlan]:
    ranked = []
    for candidate in candidates:
        plan = candidate.plan.model_copy()
        if intent is not None:
            plan = plan.model_copy(
                update={
                    "framing_constraints": intent.framing_constraints,
                    "quality_constraints": intent.quality_constraints,
                    "narrative_intent": intent.narrative_intent,
                    "aspect_ratio": intent.aspect_ratio,
                }
            )
        compile_camera_trajectory(plan, graph)
        maximum_speed = plan.motion_qa.get("max_angular_speed_rad_s", 0.0)
        motion_quality = 1 / (1 + maximum_speed) if plan.motion_qa.get("status") == "PASS" else 0.0
        completeness = plan.completeness_qa.get("min_subject_completeness", 0.0)
        intent_match = (
            float(plan.camera_action == intent.camera_action)
            if intent is not None
            else 0.0
        )
        narrative = plan.narrative_intent.lower()
        preferred_action = None
        if "cinematic" in narrative or "reveal" in narrative:
            preferred_action = "Reveal"
        elif "stable" in narrative:
            preferred_action = "Static"
        elif "follow" in narrative:
            preferred_action = "Follow"
        style_preference = 0.05 if plan.camera_action == preferred_action else 0.0
        satisfied = plan.constraint_status == "SATISFIED"
        sampling = min(1.0, plan.sampling_qa.get("min_sampling_ratio", 0.0))

        comp_score = plan.composition_qa.get("composition_score", 0.7)
        overshoot_penalty = min(0.4, 0.15 * plan.motion_qa.get("overshoot_count", 0))
        action_readability = max(0.0, min(1.0, 0.55 * motion_quality + 0.45 * completeness - overshoot_penalty))
        scale_val = plan.editorial.scale if plan.editorial else "medium_wide"
        env_context = {
            "extreme_wide": 1.0,
            "wide": 0.9,
            "medium_wide": 0.72,
            "medium": 0.55,
            "close_up": 0.35,
            "detail": 0.25,
        }.get(scale_val, 0.65)
        novelty_map = {
            "Reveal": 0.92,
            "Pan": 0.80,
            "Follow": 0.75,
            "Zoom": 0.72,
            "Static": 0.55,
        }
        novelty = novelty_map.get(plan.camera_action, 0.65)
        utility_report = compute_viewpoint_utility(
            visibility=completeness,
            composition=comp_score,
            action_readability=action_readability,
            environment_context=env_context,
            quality=sampling if plan.source_dimensions else 0.8,
            novelty=novelty,
            edit_goal=edit_goal,
        )
        plan.viewpoint_utility = utility_report

        if plan.editorial is not None:
            score = (
                (100 * intent_match if satisfied else 0)
                + 100 * utility_report["utility"]
                + style_preference
                - (0 if satisfied else 1000)
            )
            reason = (
                f"ViewpointUtility={utility_report['utility']:.3f} "
                f"(S={completeness:.2f}, C={comp_score:.2f}, A={action_readability:.2f}, "
                f"E={env_context:.2f}, Q={sampling:.2f}, N={novelty:.2f}); "
                f"intent={intent_match:.2f}, viewpoint={plan.editorial.viewpoint}, scale={plan.editorial.scale}, "
                f"sampling={plan.sampling_qa.get('status')}, constraints={plan.constraint_status}."
            )
        else:
            score = (
                (100 * intent_match if satisfied else 0)
                + 20 * motion_quality
                + 40 * completeness
                + 10 * sampling
                + style_preference
                - (0 if satisfied else 1000)
            )
            reason = (
                f"Deterministic rule score: intent={intent_match:.2f}, "
                f"motion={motion_quality:.3f}, completeness={completeness:.3f}, "
                f"sampling={plan.sampling_qa.get('status')}, style={style_preference:.2f}; "
                f"constraints={plan.constraint_status}. Not a human aesthetic judgment."
            )
        exclusion_reason = candidate.exclusion_reason
        budget_status = candidate.budget_status
        if not satisfied:
            budget_status = "EXCLUDED"
            exclusion_reason = "CONSTRAINT_UNSATISFIED: " + "; ".join(plan.constraint_issues)
        ranked.append(
            candidate.model_copy(
                update={
                    "plan": plan,
                    "selected": candidate.selected and satisfied,
                    "budget_status": budget_status,
                    "exclusion_reason": exclusion_reason,
                    "motion_quality": motion_quality,
                    "subject_completeness": completeness,
                    "intent_match": intent_match,
                    "constraint_status": plan.constraint_status,
                    "score": score,
                    "recommendation_reason": reason,
                }
            )
        )
    return sorted(ranked, key=lambda candidate: candidate.score, reverse=True)
