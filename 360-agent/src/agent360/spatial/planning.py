from __future__ import annotations

import math
import re
from typing import Literal, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from agent360.spatial.graph import Observation, SpatialGraph
from uep.spatial import (
    VirtualCamera,
    VirtualCameraKeyframe,
    quaternion_conjugate,
    quaternion_from_euler,
    quaternion_to_matrix,
    rotate_vector,
    slerp,
)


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
    display_name: Optional[str] = None
    plan_version: Literal["2"] = "2"
    plan_revision: int = Field(default=1, ge=1)
    graph_id: str
    graph_revision: int
    asset_id: str
    candidate_id: Optional[str] = None
    local_candidate_id: Optional[str] = None
    review_id: Optional[str] = None
    target_subject: str
    source_range_ns: Tuple[int, int]
    requested_source_range_ns: Optional[Tuple[int, int]] = None
    target_duration_ns: Optional[int] = Field(default=None, gt=0)
    anchor_type: Literal["subject", "scene_anchor"] = "subject"
    anchor_status: Literal["OBSERVED", "INFERRED", "UNKNOWN", "CONFLICTED", "HUMAN_VERIFIED"] = "UNKNOWN"
    anchor_provenance: Literal["spatial_graph", "candidate_anchor"] = "spatial_graph"
    scene_direction_xyz: Optional[Tuple[float, float, float]] = None
    narrative_intent: str
    camera_action: Literal["Static", "Follow", "Reveal"]
    aspect_ratio: Literal["16:9", "9:16"]
    framing_constraints: FramingConstraints
    quality_constraints: QualityConstraints
    handle_before_ns: int = Field(default=2_000_000_000, ge=0)
    handle_after_ns: int = Field(default=2_000_000_000, ge=0)
    constraint_status: Literal["UNCHECKED", "SATISFIED", "UNSATISFIED", "CONFLICTED"] = "UNCHECKED"
    constraint_issues: list[str] = Field(default_factory=list)
    motion_qa: dict = Field(default_factory=dict)
    completeness_qa: dict = Field(default_factory=dict)
    confidence: float = Field(default=0.5, ge=0, le=1)
    status: Literal["INFERRED", "HUMAN_VERIFIED", "CONFLICTED"] = "INFERRED"


def _track_for_subject(graph: SpatialGraph, subject_id: str):
    obj = next((obj for obj in graph.objects if obj.object_id == subject_id), None)
    if obj is None or not obj.tracks:
        raise ValueError(f"target subject has no track: {subject_id}")
    return max(obj.tracks, key=lambda track: len(track.observations))


def _safe_identifier(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", value).strip("_") or "unknown"


def build_shot_plan(
    graph: SpatialGraph,
    intent: ShotIntent,
    source_range_ns: Optional[Tuple[int, int]] = None,
    candidate_id: Optional[str] = None,
    review_id: Optional[str] = None,
    scene_direction_xyz: Optional[Tuple[float, float, float]] = None,
    target_duration_ns: Optional[int] = None,
) -> ShotPlanV2:
    is_scene_anchor = intent.target_subject == "scene_anchor"
    if source_range_ns is None:
        if is_scene_anchor:
            raise ValueError("scene anchor planning requires a candidate source range")
        track = _track_for_subject(graph, intent.target_subject)
        observations = sorted(track.observations, key=lambda item: item.media_time_ns)
        start_ns = observations[0].media_time_ns
        end_ns = observations[-1].media_time_ns
        if end_ns <= start_ns:
            end_ns = start_ns + 200_000_000
    else:
        start_ns, end_ns = source_range_ns
        if start_ns < 0 or end_ns <= start_ns:
            raise ValueError("candidate source range must be positive and non-empty")
        if not is_scene_anchor:
            _track_for_subject(graph, intent.target_subject)
    requested_range = (start_ns, end_ns)
    if target_duration_ns is not None:
        if target_duration_ns <= 0:
            raise ValueError("target duration must be positive")
        end_ns = min(end_ns, start_ns + target_duration_ns)
    candidate_part = f"_{_safe_identifier(candidate_id)}" if candidate_id else ""
    return ShotPlanV2(
        shot_id=(
            f"shot_{intent.camera_action.lower()}_{_safe_identifier(intent.target_subject)}"
            f"{candidate_part}_{_safe_identifier(graph.graph_id)}_r{graph.graph_revision}"
        ),
        display_name=f"{intent.camera_action} · {intent.target_subject}",
        graph_id=graph.graph_id,
        graph_revision=graph.graph_revision,
        asset_id=graph.asset_id,
        candidate_id=candidate_id,
        local_candidate_id=candidate_id,
        review_id=review_id or (f"{graph.asset_id}:{candidate_id}" if candidate_id else None),
        target_subject=intent.target_subject,
        source_range_ns=(start_ns, end_ns),
        requested_source_range_ns=requested_range if source_range_ns is not None else None,
        target_duration_ns=target_duration_ns,
        anchor_type="scene_anchor" if is_scene_anchor else "subject",
        anchor_status="UNKNOWN",
        anchor_provenance="candidate_anchor" if is_scene_anchor else "spatial_graph",
        scene_direction_xyz=(scene_direction_xyz or (0, 0, 1)) if is_scene_anchor else None,
        narrative_intent=intent.narrative_intent,
        camera_action=intent.camera_action,
        aspect_ratio=intent.aspect_ratio,
        framing_constraints=intent.framing_constraints,
        quality_constraints=intent.quality_constraints,
        handle_before_ns=min(2_000_000_000, start_ns),
        handle_after_ns=2_000_000_000,
    )


LEAD_ROOM_RAD = math.radians(12)
MAX_SLERP_STEP_RAD = math.radians(15)
COMPLETENESS_SAMPLE_COUNT = 2048


def _subject_observations(plan: ShotPlanV2, graph: SpatialGraph) -> list[Observation]:
    if plan.anchor_type == "scene_anchor":
        return []
    start_ns, end_ns = plan.source_range_ns
    track = _track_for_subject(graph, plan.target_subject)
    by_time = {
        observation.media_time_ns: observation
        for observation in track.observations
        if start_ns <= observation.media_time_ns <= end_ns
    }
    observations = sorted(by_time.values(), key=lambda item: item.media_time_ns)
    if not observations:
        raise ValueError(f"target subject has no observations in shot range: {plan.target_subject}")
    return observations


def _lead_room_directions(plan: ShotPlanV2, observations: list[Observation]) -> list[np.ndarray]:
    directions = [np.asarray(observation.direction_xyz, dtype=np.float64) for observation in observations]
    if plan.camera_action == "Static":
        return [directions[0]] * len(directions)
    if plan.framing_constraints.motion_direction_space != "preserve":
        return directions
    result = []
    for index, current in enumerate(directions):
        previous = directions[max(0, index - 1)]
        following = directions[min(len(directions) - 1, index + 1)]
        tangent = following - previous
        tangent = tangent - float(np.dot(tangent, current)) * current
        norm = float(np.linalg.norm(tangent))
        if norm < 1e-9:
            result.append(current)
            continue
        tangent /= norm
        result.append(
            current * math.cos(LEAD_ROOM_RAD) + tangent * math.sin(LEAD_ROOM_RAD)
        )
    return result


def _quaternion_for_view(direction: np.ndarray) -> np.ndarray:
    direction = direction / np.linalg.norm(direction)
    return quaternion_from_euler(
        yaw_rad=math.atan2(direction[0], direction[2]),
        pitch_rad=-math.asin(direction[1]),
        roll_rad=0.0,
    )


def _quaternion_angle(start, end) -> float:
    dot = min(1.0, abs(float(np.dot(start.quaternion_wxyz, end.quaternion_wxyz))))
    return 2 * math.acos(dot)


def _densify_keyframes(keyframes: list[VirtualCameraKeyframe]) -> list[VirtualCameraKeyframe]:
    if not keyframes:
        return []
    result = [keyframes[0]]
    for start, end in zip(keyframes, keyframes[1:]):
        steps = max(1, math.ceil(_quaternion_angle(start, end) / MAX_SLERP_STEP_RAD))
        for step in range(1, steps + 1):
            fraction = step / steps
            result.append(
                VirtualCameraKeyframe(
                    media_time_ns=round(
                        start.media_time_ns
                        + fraction * (end.media_time_ns - start.media_time_ns)
                    ),
                    quaternion_wxyz=slerp(
                        start.quaternion_wxyz,
                        end.quaternion_wxyz,
                        fraction,
                    ).tolist(),
                    hfov_rad=start.hfov_rad + fraction * (end.hfov_rad - start.hfov_rad),
                )
            )
    return result


def _subject_at(observations: list[Observation], media_time_ns: int) -> tuple[np.ndarray, float]:
    if media_time_ns <= observations[0].media_time_ns:
        first = observations[0]
        return np.asarray(first.direction_xyz, dtype=np.float64), first.angular_radius_rad
    if media_time_ns >= observations[-1].media_time_ns:
        last = observations[-1]
        return np.asarray(last.direction_xyz, dtype=np.float64), last.angular_radius_rad
    for start, end in zip(observations, observations[1:]):
        if start.media_time_ns <= media_time_ns <= end.media_time_ns:
            fraction = (media_time_ns - start.media_time_ns) / (
                end.media_time_ns - start.media_time_ns
            )
            first = np.asarray(start.direction_xyz, dtype=np.float64)
            second = np.asarray(end.direction_xyz, dtype=np.float64)
            dot = min(1.0, max(-1.0, float(np.dot(first, second))))
            angle = math.acos(dot)
            if angle < 1e-9:
                direction = first
            elif abs(math.pi - angle) < 1e-9:
                axis = np.cross(first, [0, 1, 0])
                if np.linalg.norm(axis) < 1e-9:
                    axis = np.cross(first, [1, 0, 0])
                axis /= np.linalg.norm(axis)
                direction = first * math.cos(math.pi * fraction) + axis * math.sin(math.pi * fraction)
            else:
                direction = (
                    math.sin((1 - fraction) * angle) * first
                    + math.sin(fraction * angle) * second
                ) / math.sin(angle)
            radius = start.angular_radius_rad + fraction * (
                end.angular_radius_rad - start.angular_radius_rad
            )
            return direction / np.linalg.norm(direction), radius
    raise AssertionError("unreachable subject interpolation state")


def _cap_samples(direction: np.ndarray, angular_radius_rad: float) -> np.ndarray:
    if angular_radius_rad <= 0:
        return direction.reshape(1, 3)
    helper = np.array([0, 1, 0], dtype=np.float64)
    if abs(float(np.dot(direction, helper))) > 0.9:
        helper = np.array([1, 0, 0], dtype=np.float64)
    right = np.cross(direction, helper)
    right /= np.linalg.norm(right)
    up = np.cross(right, direction)
    indices = np.arange(COMPLETENESS_SAMPLE_COUNT, dtype=np.float64)
    cosine = 1 - (1 - math.cos(angular_radius_rad)) * (indices + 0.5) / COMPLETENESS_SAMPLE_COUNT
    sine = np.sqrt(np.maximum(0.0, 1 - cosine * cosine))
    azimuth = indices * math.pi * (3 - math.sqrt(5))
    ring = np.cos(azimuth)[:, None] * right + np.sin(azimuth)[:, None] * up
    return cosine[:, None] * direction + sine[:, None] * ring


def _visible_fraction(
    direction: np.ndarray,
    angular_radius_rad: float,
    quaternion_wxyz,
    horizontal_fov_rad: float,
    vertical_fov_rad: float,
) -> float:
    samples = _cap_samples(direction, angular_radius_rad)
    inverse_rotation = quaternion_to_matrix(quaternion_conjugate(quaternion_wxyz))
    camera_space = samples @ inverse_rotation.T
    depth = camera_space[:, 2]
    visible = depth > 0
    visible &= np.abs(camera_space[:, 0]) <= depth * math.tan(horizontal_fov_rad / 2) + 1e-12
    visible &= np.abs(camera_space[:, 1]) <= depth * math.tan(vertical_fov_rad / 2) + 1e-12
    return float(np.mean(visible))


def evaluate_subject_completeness(
    camera: VirtualCamera,
    plan: ShotPlanV2,
    graph: SpatialGraph,
) -> dict:
    observations = _subject_observations(plan, graph)
    metrics = []
    aspect_width, aspect_height = camera.aspect_ratio
    for keyframe in camera.keyframes:
        if observations:
            direction, angular_radius = _subject_at(observations, keyframe.media_time_ns)
            view = rotate_vector(keyframe.quaternion_wxyz, [0, 0, 1])
            sight_offset = math.acos(min(1.0, max(-1.0, float(np.dot(view, direction)))))
        else:
            direction = np.asarray(plan.scene_direction_xyz or (0, 0, 1), dtype=np.float64)
            angular_radius = 0.0
            sight_offset = 0.0
        horizontal_fov = keyframe.hfov_rad
        vertical_fov = 2 * math.atan(
            math.tan(horizontal_fov / 2) * aspect_height / aspect_width
        )
        visible_fraction = _visible_fraction(
            direction,
            angular_radius,
            keyframe.quaternion_wxyz,
            horizontal_fov,
            vertical_fov,
        )
        metrics.append(
            {
                "media_time_ns": keyframe.media_time_ns,
                "visible_fraction": visible_fraction,
                "angular_radius_rad": angular_radius,
                "sight_offset_rad": sight_offset,
                "lead_room_rad": (
                    sight_offset
                    if plan.framing_constraints.motion_direction_space == "preserve"
                    else 0.0
                ),
                "horizontal_fov_rad": horizontal_fov,
                "vertical_fov_rad": vertical_fov,
                "sample_count": len(_cap_samples(direction, angular_radius)),
            }
        )
    minimum = min((metric["visible_fraction"] for metric in metrics), default=1.0)
    required = plan.quality_constraints.min_subject_completeness
    issues = []
    if minimum + 1e-12 < required:
        issues.append(
            f"subject_completeness {minimum:.6f} is below required {required:.6f}"
        )
    return {
        "schema": "org.ovolab.vidovo.subject-completeness/1",
        "status": "FAIL" if issues else "PASS",
        "constraint_status": "UNSATISFIED" if issues else "SATISFIED",
        "min_subject_completeness": minimum,
        "required_min_subject_completeness": required,
        "keyframes": metrics,
        "issues": issues,
        "evaluation_kind": "OBJECTIVE_SPHERICAL_CAP_SAMPLE",
    }


def _camera_with_fov_delta(camera: VirtualCamera, delta_rad: float) -> VirtualCamera:
    return camera.model_copy(
        update={
            "keyframes": [
                keyframe.model_copy(
                    update={"hfov_rad": min(math.pi - 1e-6, keyframe.hfov_rad + delta_rad)}
                )
                for keyframe in camera.keyframes
            ]
        }
    )


def compile_camera_trajectory(plan: ShotPlanV2, graph: SpatialGraph) -> VirtualCamera:
    if plan.graph_id != graph.graph_id or plan.graph_revision != graph.graph_revision:
        raise ValueError("shot plan and spatial graph revisions do not match")
    start_ns, end_ns = plan.source_range_ns
    observations = _subject_observations(plan, graph)
    if plan.anchor_type == "scene_anchor":
        times = [start_ns] if plan.camera_action == "Static" else sorted({start_ns, end_ns})
        directions = [np.asarray(plan.scene_direction_xyz or (0, 0, 1), dtype=np.float64)] * len(times)
    else:
        times = [observation.media_time_ns for observation in observations]
        directions = _lead_room_directions(plan, observations)
    keyframes = []
    for index, (media_time_ns, direction_xyz) in enumerate(zip(times, directions)):
        fraction = index / max(1, len(times) - 1)
        if plan.camera_action == "Reveal":
            start_fov, end_fov = (70, 95) if plan.aspect_ratio == "9:16" else (80, 110)
            hfov = math.radians(start_fov + fraction * (end_fov - start_fov))
        else:
            hfov = math.radians(75 if plan.aspect_ratio == "9:16" else 90)
        keyframes.append(
            VirtualCameraKeyframe(
                media_time_ns=media_time_ns,
                quaternion_wxyz=_quaternion_for_view(direction_xyz).tolist(),
                hfov_rad=hfov,
            )
        )
    camera = VirtualCamera(
        camera_id=f"vcam_{plan.shot_id}",
        reference_frame="horizon",
        aspect_ratio=tuple(int(value) for value in plan.aspect_ratio.split(":")),
        keyframes=(
            _densify_keyframes(keyframes)
            if plan.quality_constraints.max_angular_speed_rad_s is not None
            else keyframes
        ),
        stabilization_ref=plan.target_subject if plan.anchor_type == "subject" else None,
    )
    completeness = evaluate_subject_completeness(camera, plan, graph)
    if completeness["status"] == "FAIL":
        maximum_delta = math.pi - 1e-6 - max(keyframe.hfov_rad for keyframe in camera.keyframes)
        widest = _camera_with_fov_delta(camera, maximum_delta)
        widest_report = evaluate_subject_completeness(widest, plan, graph)
        if widest_report["status"] == "PASS":
            low = 0.0
            high = maximum_delta
            for _ in range(28):
                middle = (low + high) / 2
                candidate = _camera_with_fov_delta(camera, middle)
                report = evaluate_subject_completeness(candidate, plan, graph)
                if report["status"] == "PASS":
                    high = middle
                    widest = candidate
                    widest_report = report
                else:
                    low = middle
            camera = widest
            completeness = widest_report
        else:
            camera = widest
            completeness = widest_report

    from agent360.spatial.critic import evaluate_camera_motion

    maximum_speed = plan.quality_constraints.max_angular_speed_rad_s
    motion = evaluate_camera_motion(camera, maximum_speed or float("inf"))
    motion["constraint_limit_rad_s"] = maximum_speed
    issues = [*motion["issues"], *completeness["issues"]]
    plan.motion_qa = motion
    plan.completeness_qa = completeness
    plan.constraint_issues = issues
    plan.constraint_status = "UNSATISFIED" if issues else "SATISFIED"
    return camera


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


def generate_viewpoint_candidates(
    graph: SpatialGraph,
    target_subject: str,
    aspect_ratio: Literal["16:9", "9:16"] = "16:9",
    source_range_ns: Optional[Tuple[int, int]] = None,
    candidate_id: Optional[str] = None,
    review_id: Optional[str] = None,
    scene_direction_xyz: Optional[Tuple[float, float, float]] = None,
    target_duration_ns: Optional[int] = None,
) -> list[ShotCandidatePlan]:
    reasons = {
        "Static": "Stable observation of the subject with minimal camera movement",
        "Follow": "Keep the tracked subject centered through the event",
        "Reveal": "Progress from the subject toward the surrounding environment",
    }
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
                scene_direction_xyz=scene_direction_xyz,
                target_duration_ns=target_duration_ns,
            ),
            recommendation_reason=reasons[action],
        )
        for action in ("Static", "Follow", "Reveal")
    ]
    return rank_viewpoint_candidates(candidates, graph)


def rank_viewpoint_candidates(
    candidates: list[ShotCandidatePlan],
    graph: SpatialGraph,
    intent: Optional[ShotIntent] = None,
) -> list[ShotCandidatePlan]:
    ranked = []
    for candidate in candidates:
        plan = candidate.plan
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
        score = (
            (100 * intent_match if satisfied else 0)
            + 20 * motion_quality
            + 40 * completeness
            + style_preference
            - (0 if satisfied else 1000)
        )
        exclusion_reason = candidate.exclusion_reason
        budget_status = candidate.budget_status
        if not satisfied:
            budget_status = "EXCLUDED"
            exclusion_reason = "CONSTRAINT_UNSATISFIED: " + "; ".join(plan.constraint_issues)
        reason = (
            f"Deterministic rule score: intent={intent_match:.2f}, "
            f"motion={motion_quality:.3f}, completeness={completeness:.3f}, "
            f"transparent_style_preference={style_preference:.2f}; "
            f"constraints={plan.constraint_status}. Not a human aesthetic judgment."
        )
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
