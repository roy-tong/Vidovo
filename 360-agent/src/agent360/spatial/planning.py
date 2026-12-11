from __future__ import annotations

import math
import re
from typing import Annotated, Literal, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from agent360.editorial import CAMERA_ACTIONS, CameraAction, recommended_handles_ns
from agent360.spatial.cinematography import (
    MAX_EDITORIAL_HFOV_DEG,
    ShotScale,
    ViewpointType,
    analyze_multi_subject_framing,
    assess_sampling,
    assess_spherical_hazards,
    compute_viewpoint_utility,
    evaluate_composition,
    fov_endpoints,
    vertical_fov,
)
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
    camera_action: CameraAction
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    framing_constraints: FramingConstraints = Field(default_factory=FramingConstraints)
    quality_constraints: QualityConstraints = Field(default_factory=QualityConstraints)


class EditorialShot(PlanningModel):
    event_id: str
    scene: str
    role: Literal["establishing", "action", "detail", "reaction", "transition", "ending"]
    scale: Literal["extreme_wide", "wide", "medium_wide", "medium", "close_up", "detail"]
    viewpoint: Optional[Literal["POV", "Front", "Side", "Rear", "Follow", "Environment", "Reaction"]]
    viewport_end_direction_xyz: Optional[Tuple[float, float, float]] = None
    subject_ids: list[str]
    peak_range_ns: Optional[Tuple[int, int]] = None
    evidence_refs: list[str]
    transition: Literal["cut"] = "cut"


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
    source_dimensions: Optional[Tuple[Annotated[int, Field(gt=0)], Annotated[int, Field(gt=0)]]] = None
    editorial: Optional[EditorialShot] = None
    sampling_qa: dict = Field(default_factory=dict)
    anchor_type: Literal["subject", "scene_anchor"] = "subject"
    anchor_status: Literal["OBSERVED", "INFERRED", "UNKNOWN", "CONFLICTED", "HUMAN_VERIFIED"] = "UNKNOWN"
    anchor_provenance: Literal["spatial_graph", "candidate_anchor"] = "spatial_graph"
    scene_direction_xyz: Optional[Tuple[float, float, float]] = None
    narrative_intent: str
    camera_action: CameraAction
    aspect_ratio: Literal["16:9", "9:16"]
    framing_constraints: FramingConstraints
    quality_constraints: QualityConstraints
    handle_before_ns: int = Field(default=2_000_000_000, ge=0)
    handle_after_ns: int = Field(default=2_000_000_000, ge=0)
    constraint_status: Literal["UNCHECKED", "SATISFIED", "UNSATISFIED", "CONFLICTED"] = "UNCHECKED"
    constraint_issues: list[str] = Field(default_factory=list)
    motion_qa: dict = Field(default_factory=dict)
    completeness_qa: dict = Field(default_factory=dict)
    composition_qa: dict = Field(default_factory=dict)
    viewpoint_utility: dict = Field(default_factory=dict)
    confidence: float = Field(default=0.5, ge=0, le=1)
    status: Literal["INFERRED", "HUMAN_VERIFIED", "CONFLICTED"] = "INFERRED"


def _track_for_subject(
    graph: SpatialGraph, subject_id: str, source_range_ns: Optional[Tuple[int, int]] = None,
):
    obj = next((obj for obj in graph.objects if obj.object_id == subject_id), None)
    if obj is None or not obj.tracks:
        raise ValueError(f"target subject has no track: {subject_id}")
    if source_range_ns is None:
        return max(obj.tracks, key=lambda track: len(track.observations))
    start, end = source_range_ns
    return max(obj.tracks, key=lambda track: sum(
        start <= item.media_time_ns <= end for item in track.observations
    ))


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
    source_dimensions: Optional[Tuple[int, int]] = None,
    editorial: Optional[EditorialShot] = None,
    confidence: float = 0.5,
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
    handle_before, handle_after = (
        recommended_handles_ns(editorial.scene) if editorial is not None else (2_000_000_000, 2_000_000_000)
    )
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
        source_dimensions=source_dimensions,
        editorial=editorial,
        confidence=confidence,
        anchor_type="scene_anchor" if is_scene_anchor else "subject",
        anchor_status="UNKNOWN",
        anchor_provenance="candidate_anchor" if is_scene_anchor else "spatial_graph",
        scene_direction_xyz=(scene_direction_xyz or (0, 0, 1)) if is_scene_anchor else None,
        narrative_intent=intent.narrative_intent,
        camera_action=intent.camera_action,
        aspect_ratio=intent.aspect_ratio,
        framing_constraints=intent.framing_constraints,
        quality_constraints=intent.quality_constraints,
        handle_before_ns=min(handle_before, start_ns),
        handle_after_ns=handle_after,
    )


LEAD_ROOM_RAD = math.radians(12)
MAX_SLERP_STEP_RAD = math.radians(15)
COMPLETENESS_SAMPLE_COUNT = 2048


def _subject_observations(plan: ShotPlanV2, graph: SpatialGraph) -> list[Observation]:
    if plan.anchor_type == "scene_anchor":
        return []
    start_ns, end_ns = plan.source_range_ns
    track = _track_for_subject(graph, plan.target_subject, plan.source_range_ns)
    by_time = {
        observation.media_time_ns: observation
        for observation in track.observations
        if start_ns <= observation.media_time_ns <= end_ns
    }
    observations = sorted(by_time.values(), key=lambda item: item.media_time_ns)
    if not observations:
        raise ValueError(f"target subject has no observations in shot range: {plan.target_subject}")
    return observations


def _alpha_beta_smooth_directions(
    observations: list[Observation], alpha: float = 0.55, beta: float = 0.15,
) -> list[np.ndarray]:
    """Predictive alpha-beta tracker on the unit sphere to suppress jitter and overshoot."""
    raw = [np.asarray(obs.direction_xyz, dtype=np.float64) for obs in observations]
    if len(raw) <= 2:
        return raw
    pos = raw[0].copy()
    vel = np.zeros(3, dtype=np.float64)
    result = [pos.copy()]
    for index in range(1, len(raw)):
        dt = (observations[index].media_time_ns - observations[index - 1].media_time_ns) / 1_000_000_000
        if dt <= 1e-6 or dt > 1.0:
            pos = raw[index].copy()
            vel = np.zeros(3, dtype=np.float64)
            result.append(pos.copy())
            continue
        predicted = pos + vel * dt
        p_norm = float(np.linalg.norm(predicted))
        if p_norm > 1e-9:
            predicted /= p_norm
        else:
            predicted = raw[index].copy()
        residual = raw[index] - predicted
        # Dampen abrupt reversals / jitter spikes > 25 deg.
        dot = max(-1.0, min(1.0, float(np.dot(predicted, raw[index]))))
        effective_alpha = alpha if math.acos(dot) <= math.radians(25.0) else 0.75
        updated = predicted + effective_alpha * residual
        u_norm = float(np.linalg.norm(updated))
        pos = updated / u_norm if u_norm > 1e-9 else raw[index].copy()
        vel = vel + (beta / dt) * residual
        # Keep tangent velocity bounded to avoid overshoot.
        vel = vel - float(np.dot(vel, pos)) * pos
        v_norm = float(np.linalg.norm(vel))
        if v_norm > 1.5:
            vel = vel / v_norm * 1.5
        result.append(pos.copy())
    return result


def _lead_room_directions(plan: ShotPlanV2, observations: list[Observation]) -> list[np.ndarray]:
    directions = [np.asarray(observation.direction_xyz, dtype=np.float64) for observation in observations]
    if plan.camera_action in ("Static", "Zoom"):
        return [directions[0]] * len(directions)
    if plan.editorial and plan.camera_action == "Follow":
        directions = _alpha_beta_smooth_directions(observations)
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
        # Adaptive lead room scaled mildly by motion magnitude, bounded within [6 deg, 15 deg].
        lead_rad = LEAD_ROOM_RAD if not plan.editorial else min(math.radians(15.0), max(math.radians(6.0), norm * 0.45))
        result.append(
            current * math.cos(lead_rad) + tangent * math.sin(lead_rad)
        )
    return result


def _default_reveal_end_direction(start_dir: np.ndarray) -> np.ndarray:
    """Choose a seam-safe horizontal reveal destination (+35 deg or -35 deg yaw) when none is annotated."""
    base = start_dir / max(1e-12, float(np.linalg.norm(start_dir)))
    yaw = math.atan2(float(base[0]), float(base[2]))
    pitch = math.asin(max(-0.5, min(0.5, float(base[1]))))
    candidates = []
    for delta_deg in (35.0, -35.0, 22.0, -22.0):
        cand_yaw = yaw + math.radians(delta_deg)
        cand = np.array(
            [math.cos(pitch) * math.sin(cand_yaw), math.sin(pitch), math.cos(pitch) * math.cos(cand_yaw)],
            dtype=np.float64,
        )
        safety = assess_spherical_hazards(cand)["spherical_safety_score"]
        candidates.append((safety, cand))
    return max(candidates, key=lambda item: item[0])[1]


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
    samples = [(item.media_time_ns, item) for item in camera.keyframes]
    if plan.editorial is not None:
        times = {keyframe.media_time_ns for keyframe in camera.keyframes}
        times.update(observation.media_time_ns for observation in observations)
        times.update(
            (left.media_time_ns + right.media_time_ns) // 2
            for left, right in zip(camera.keyframes, camera.keyframes[1:])
        )
        if plan.editorial and plan.editorial.peak_range_ns:
            left, right = plan.editorial.peak_range_ns
            times.update((left, (left + right) // 2, right))
        samples = [(time, camera.at(time)) for time in sorted(times)]
    for sample_time, keyframe in samples:
        if observations:
            direction, angular_radius = _subject_at(observations, sample_time)
            view = rotate_vector(keyframe.quaternion_wxyz, [0, 0, 1])
            sight_offset = math.acos(min(1.0, max(-1.0, float(np.dot(view, direction)))))
        else:
            direction = np.asarray(plan.scene_direction_xyz or (0, 0, 1), dtype=np.float64)
            angular_radius = 0.0
            sight_offset = 0.0
        horizontal_fov = keyframe.hfov_rad
        viewport_vfov = vertical_fov(horizontal_fov, aspect_width, aspect_height)
        visible_fraction = _visible_fraction(
            direction,
            angular_radius,
            keyframe.quaternion_wxyz,
            horizontal_fov,
            viewport_vfov,
        )
        metrics.append(
            {
                "media_time_ns": sample_time,
                "visible_fraction": visible_fraction,
                "angular_radius_rad": angular_radius,
                "sight_offset_rad": sight_offset,
                "lead_room_rad": (
                    sight_offset
                    if plan.framing_constraints.motion_direction_space == "preserve"
                    else 0.0
                ),
                "horizontal_fov_rad": horizontal_fov,
                "vertical_fov_rad": viewport_vfov,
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
    peak_range = plan.editorial.peak_range_ns if plan.editorial else None
    peak_observations = [
        item for item in observations
        if peak_range and peak_range[0] <= item.media_time_ns <= peak_range[1]
        and item.observation_type == "DETECTION" and item.status in ("OBSERVED", "HUMAN_VERIFIED")
    ]
    peak_metrics = [metric for metric in metrics if peak_range
                    and peak_range[0] <= metric["media_time_ns"] <= peak_range[1]]
    detected_peak_times = {item.media_time_ns for item in peak_observations}
    return {
        "schema": "org.ovolab.vidovo.subject-completeness/1",
        "subject_evidence": "TRACK" if observations else "SCENE_ANCHOR_ONLY",
        "peak_detection_count": len(peak_observations),
        "peak_sample_count": len(peak_metrics),
        "peak_fully_out_of_frame": bool(peak_observations and any(
            metric["visible_fraction"] <= 0 and metric["media_time_ns"] in detected_peak_times
            for metric in peak_metrics
        )),
        "status": "FAIL" if issues else "PASS",
        "constraint_status": "UNSATISFIED" if issues else "SATISFIED",
        "min_subject_completeness": minimum,
        "required_min_subject_completeness": required,
        "keyframes": metrics,
        "issues": issues,
        "evaluation_kind": "OBJECTIVE_SPHERICAL_CAP_SAMPLE",
    }


def _camera_with_fov_delta(
    camera: VirtualCamera, delta_rad: float, maximum_fov: float = math.pi - 1e-6,
) -> VirtualCamera:
    return camera.model_copy(
        update={
            "keyframes": [
                keyframe.model_copy(
                    update={"hfov_rad": min(maximum_fov, keyframe.hfov_rad + delta_rad)}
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
        if plan.editorial and plan.editorial.viewport_end_direction_xyz and plan.camera_action in ("Pan", "Reveal"):
            directions[-1] = np.asarray(plan.editorial.viewport_end_direction_xyz, dtype=np.float64)
        elif plan.editorial and plan.camera_action == "Reveal" and len(directions) >= 2:
            directions[-1] = _default_reveal_end_direction(directions[0])
    else:
        times = [observation.media_time_ns for observation in observations]
        directions = _lead_room_directions(plan, observations)
    mean_radius = (
        float(np.mean([obs.angular_radius_rad for obs in observations]))
        if observations else 0.0
    )
    first_fov, last_fov = fov_endpoints(
        plan.camera_action,
        plan.source_dimensions if plan.editorial else None,
        plan.aspect_ratio,
        scale=plan.editorial.scale if plan.editorial else None,
        angular_radius_rad=mean_radius if plan.editorial else 0.0,
    )
    keyframes = []
    if plan.camera_action in ("Pan", "Zoom") or (
        plan.camera_action == "Reveal" and plan.editorial is not None
    ):
        first_pose = _quaternion_for_view(directions[0])
        last_pose = first_pose if plan.camera_action == "Zoom" else _quaternion_for_view(directions[-1])
        # Sample the eased curve into deterministic quaternion and independent FOV keys.
        hold_ns = min(500_000_000, (end_ns - start_ns) // 10)
        step_ns = 100_000_000
        times = sorted({start_ns, start_ns + hold_ns, end_ns - hold_ns, end_ns,
                        *range(start_ns + hold_ns, end_ns - hold_ns, step_ns)})
        for time_ns in times:
            fraction = min(1.0, max(0.0, (time_ns - start_ns - hold_ns) /
                                   (end_ns - start_ns - 2 * hold_ns)))
            eased = fraction * fraction * (3 - 2 * fraction)
            keyframes.append(VirtualCameraKeyframe(
                media_time_ns=time_ns,
                quaternion_wxyz=slerp(first_pose, last_pose, eased).tolist(),
                hfov_rad=first_fov + eased * (last_fov - first_fov),
            ))
    else:
        for media_time_ns, direction_xyz in zip(times, directions):
            elapsed_fraction = (media_time_ns - times[0]) / max(1, times[-1] - times[0])
            keyframes.append(VirtualCameraKeyframe(
                media_time_ns=media_time_ns,
                quaternion_wxyz=_quaternion_for_view(direction_xyz).tolist(),
                hfov_rad=first_fov + elapsed_fraction * (last_fov - first_fov),
            ))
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
        maximum_fov = (
            math.radians(MAX_EDITORIAL_HFOV_DEG) if plan.editorial else math.pi - 1e-6
        )
        maximum_delta = max(0.0, maximum_fov - min(keyframe.hfov_rad for keyframe in camera.keyframes))
        widest = _camera_with_fov_delta(camera, maximum_delta, maximum_fov)
        widest_report = evaluate_subject_completeness(widest, plan, graph)
        if widest_report["status"] == "PASS":
            low = 0.0
            high = maximum_delta
            for _ in range(28):
                middle = (low + high) / 2
                candidate = _camera_with_fov_delta(camera, middle, maximum_fov)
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
    if completeness["peak_fully_out_of_frame"]:
        issues.append("A detected subject is fully outside the viewport during the annotated peak.")
    subject_samples = [
        (obs.media_time_ns, obs.direction_xyz, obs.angular_radius_rad)
        for obs in observations
    ]
    composition = evaluate_composition(
        camera,
        subject_samples,
        scale=plan.editorial.scale if plan.editorial else "medium_wide",
        viewpoint=plan.editorial.viewpoint if plan.editorial else None,
        aspect_ratio=plan.aspect_ratio,
    )
    plan.sampling_qa = assess_sampling(camera, plan.source_dimensions, plan.aspect_ratio)
    plan.motion_qa = motion
    plan.completeness_qa = completeness
    plan.composition_qa = composition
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

    # Determine viewpoint across all 7 standard types.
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
        # Rear follow emphasizes route, depth and speed when subject moves along forward path.
        viewpoint = "Rear"
    else:
        viewpoint = "Follow"

    # Refine Front vs Rear vs Side from tracked subject radial size trend when observations exist.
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

    # Determine 6-level shot scale (complete action first over close-up).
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

    # Determine Section 5.1 narrative role.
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

        # Section 6.3 Viewpoint Utility: V = 0.30S + 0.20C + 0.15A + 0.15E + 0.10Q + 0.10N.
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
