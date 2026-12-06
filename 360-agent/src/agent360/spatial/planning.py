from __future__ import annotations

import math
from typing import Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from agent360.spatial.graph import SpatialGraph
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.viewpoints import quaternion_from_direction


class PlanningModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class FramingConstraints(PlanningModel):
    subject_visibility: Literal["high", "medium", "low"] = "high"
    motion_direction_space: Literal["preserve", "center", "ignore"] = "preserve"
    horizon: Literal["stable", "free"] = "stable"


class QualityConstraints(PlanningModel):
    max_angular_speed_rad_s: Optional[float] = Field(default=None, gt=0)
    min_subject_completeness: float = Field(default=0.9, ge=0, le=1)


class ShotIntent(PlanningModel):
    target_subject: str
    narrative_intent: str = "highlight"
    camera_action: Literal["Static", "Follow", "Reveal"]
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    framing_constraints: FramingConstraints = Field(default_factory=FramingConstraints)
    quality_constraints: QualityConstraints = Field(default_factory=QualityConstraints)


class ShotPlanV2(PlanningModel):
    schema_: Literal["org.ovolab.vidovo.shot-plan/2"] = Field(
        default="org.ovolab.vidovo.shot-plan/2", alias="schema"
    )
    shot_id: str
    plan_version: Literal["2"] = "2"
    plan_revision: int = Field(default=1, ge=1)
    graph_id: str
    graph_revision: int
    asset_id: str
    target_subject: str
    source_range_ns: Tuple[int, int]
    narrative_intent: str
    camera_action: Literal["Static", "Follow", "Reveal"]
    aspect_ratio: Literal["16:9", "9:16"]
    framing_constraints: FramingConstraints
    quality_constraints: QualityConstraints
    handle_before_ns: int = Field(default=2_000_000_000, ge=0)
    handle_after_ns: int = Field(default=2_000_000_000, ge=0)
    confidence: float = Field(default=0.5, ge=0, le=1)
    status: Literal["INFERRED", "HUMAN_VERIFIED", "CONFLICTED"] = "INFERRED"


def _track_for_subject(graph: SpatialGraph, subject_id: str):
    obj = next((obj for obj in graph.objects if obj.object_id == subject_id), None)
    if obj is None or not obj.tracks:
        raise ValueError(f"target subject has no track: {subject_id}")
    return max(obj.tracks, key=lambda track: len(track.observations))


def build_shot_plan(graph: SpatialGraph, intent: ShotIntent) -> ShotPlanV2:
    track = _track_for_subject(graph, intent.target_subject)
    observations = sorted(track.observations, key=lambda item: item.media_time_ns)
    start_ns = observations[0].media_time_ns
    end_ns = observations[-1].media_time_ns
    if end_ns <= start_ns:
        end_ns = start_ns + 200_000_000
    return ShotPlanV2(
        shot_id=f"shot_{intent.camera_action.lower()}_{intent.target_subject}_{graph.graph_id}_r{graph.graph_revision}",
        graph_id=graph.graph_id,
        graph_revision=graph.graph_revision,
        asset_id=graph.asset_id,
        target_subject=intent.target_subject,
        source_range_ns=(start_ns, end_ns),
        narrative_intent=intent.narrative_intent,
        camera_action=intent.camera_action,
        aspect_ratio=intent.aspect_ratio,
        framing_constraints=intent.framing_constraints,
        quality_constraints=intent.quality_constraints,
        handle_before_ns=min(2_000_000_000, start_ns),
        handle_after_ns=2_000_000_000,
    )


def compile_camera_trajectory(plan: ShotPlanV2, graph: SpatialGraph) -> VirtualCamera:
    if plan.graph_id != graph.graph_id or plan.graph_revision != graph.graph_revision:
        raise ValueError("shot plan and spatial graph revisions do not match")
    track = _track_for_subject(graph, plan.target_subject)
    observations = sorted(track.observations, key=lambda item: item.media_time_ns)
    if plan.camera_action == "Static":
        observations = observations[:1]
    keyframes = []
    for index, observation in enumerate(observations):
        fraction = index / max(1, len(observations) - 1)
        if plan.camera_action == "Reveal":
            start_fov, end_fov = (70, 95) if plan.aspect_ratio == "9:16" else (80, 110)
            hfov = math.radians(start_fov + fraction * (end_fov - start_fov))
        else:
            hfov = math.radians(75 if plan.aspect_ratio == "9:16" else 90)
        keyframes.append(
            VirtualCameraKeyframe(
                media_time_ns=observation.media_time_ns,
                quaternion_wxyz=quaternion_from_direction(observation.direction_xyz).tolist(),
                hfov_rad=hfov,
            )
        )
    return VirtualCamera(
        camera_id=f"vcam_{plan.shot_id}",
        reference_frame="horizon",
        aspect_ratio=tuple(int(value) for value in plan.aspect_ratio.split(":")),
        keyframes=keyframes,
        stabilization_ref=plan.target_subject,
    )


class ShotCandidatePlan(PlanningModel):
    plan: ShotPlanV2
    recommendation_reason: str
    selected: bool = False


def generate_viewpoint_candidates(
    graph: SpatialGraph,
    target_subject: str,
    aspect_ratio: Literal["16:9", "9:16"] = "16:9",
) -> list[ShotCandidatePlan]:
    reasons = {
        "Static": "Stable observation of the subject with minimal camera movement",
        "Follow": "Keep the tracked subject centered through the event",
        "Reveal": "Progress from the subject toward the surrounding environment",
    }
    return [
        ShotCandidatePlan(
            plan=build_shot_plan(
                graph,
                ShotIntent(
                    target_subject=target_subject,
                    camera_action=action,
                    aspect_ratio=aspect_ratio,
                ),
            ),
            recommendation_reason=reasons[action],
        )
        for action in ("Static", "Follow", "Reveal")
    ]
