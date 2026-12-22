"""Virtual camera trajectory compilation from ShotPlanV2 and SpatialGraph."""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

from agent360.spatial.cinematography import (
    MAX_EDITORIAL_HFOV_DEG,
    analyze_multi_subject_framing,
    assess_sampling,
    assess_spherical_hazards,
    evaluate_composition,
    fov_endpoints,
    vertical_fov,
)
from agent360.spatial.graph import Observation, SpatialGraph
from agent360.spatial.planning import (
    ShotPlanV2,
    _decimate_subject_observations,
    _default_reveal_end_direction,
    _densify_keyframes,
    _lead_room_directions,
    _quaternion_for_view,
    _subject_observations,
    evaluate_subject_completeness,
)
from uep.spatial import (
    VirtualCamera,
    VirtualCameraKeyframe,
    quaternion_conjugate,
    quaternion_from_euler,
    quaternion_to_matrix,
    rotate_vector,
    slerp,
)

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


def _compile_preferred_viewpoint_keyframes(
    plan: ShotPlanV2,
    pv: dict,
    observations: list[Observation],
) -> list[VirtualCameraKeyframe]:
    """Compile explicit VirtualCameraKeyframes from a chosen highlight/multi-angle viewpoint."""
    start_ns, end_ns = plan.source_range_ns
    raw_kfs = pv.get("keyframes")
    if isinstance(raw_kfs, list) and raw_kfs:
        parsed: list[VirtualCameraKeyframe] = []
        for idx, item in enumerate(raw_kfs):
            if not isinstance(item, dict):
                continue
            t_ns = int(item.get("media_time_ns", start_ns))
            t_ns = max(start_ns, min(end_ns, t_ns))
            hfov_deg = float(item.get("hfov_deg", pv.get("hfov_deg", 80.0)))
            hfov_rad = math.radians(max(25.0, min(135.0, hfov_deg)))
            if "yaw_deg" in item or "pitch_deg" in item or "roll_deg" in item:
                quat = quaternion_from_euler(
                    yaw_rad=math.radians(float(item.get("yaw_deg", pv.get("yaw_deg", 0.0)))),
                    pitch_rad=math.radians(-float(item.get("pitch_deg", pv.get("pitch_deg", 0.0)))),
                    roll_rad=math.radians(float(item.get("roll_deg", pv.get("roll_deg", 0.0)))),
                ).tolist()
            elif isinstance(item.get("quaternion_wxyz"), (list, tuple)) and len(item["quaternion_wxyz"]) == 4:
                q_arr = np.asarray(item["quaternion_wxyz"], dtype=np.float64)
                q_norm = float(np.linalg.norm(q_arr))
                quat = (q_arr / q_norm if q_norm > 1e-12 else np.array([1.0, 0.0, 0.0, 0.0])).tolist()
            else:
                quat = [1.0, 0.0, 0.0, 0.0]
            if parsed and t_ns <= parsed[-1].media_time_ns:
                continue
            parsed.append(
                VirtualCameraKeyframe(
                    media_time_ns=t_ns,
                    quaternion_wxyz=quat,
                    hfov_rad=hfov_rad,
                )
            )
        if parsed:
            if parsed[0].media_time_ns > start_ns:
                parsed.insert(
                    0,
                    parsed[0].model_copy(update={"media_time_ns": start_ns}),
                )
            if parsed[-1].media_time_ns < end_ns:
                parsed.append(
                    parsed[-1].model_copy(update={"media_time_ns": end_ns}),
                )
            return parsed

    # Single viewpoint spec or yaw/pitch offset relative to subject/scene.
    yaw_deg = pv.get("yaw_deg")
    pitch_deg = pv.get("pitch_deg")
    roll_deg = float(pv.get("roll_deg", 0.0) or 0.0)
    hfov_deg = float(pv.get("hfov_deg", 82.0) or 82.0)
    end_hfov_deg = float(pv.get("end_hfov_deg", hfov_deg) or hfov_deg)
    yaw_offset_deg = float(pv.get("yaw_offset_deg", 0.0) or 0.0)
    pitch_offset_deg = float(pv.get("pitch_offset_deg", 0.0) or 0.0)

    if yaw_deg is None and observations and (yaw_offset_deg != 0.0 or pitch_offset_deg != 0.0):
        # Track subject with explicit angular offset (e.g. +180 deg for forward road vs rider).
        times = [obs.media_time_ns for obs in observations]
        keyframes: list[VirtualCameraKeyframe] = []
        for idx, obs in enumerate(observations):
            direction = np.asarray(obs.direction_xyz, dtype=np.float64)
            norm = float(np.linalg.norm(direction))
            if norm > 1e-12:
                direction = direction / norm
            base_yaw = math.degrees(math.atan2(float(direction[0]), float(direction[2])))
            base_pitch = math.degrees(math.asin(max(-1.0, min(1.0, float(direction[1])))))
            frac = (obs.media_time_ns - times[0]) / max(1, times[-1] - times[0])
            cur_fov = hfov_deg + frac * (end_hfov_deg - hfov_deg)
            quat = quaternion_from_euler(
                yaw_rad=math.radians(base_yaw + yaw_offset_deg),
                pitch_rad=math.radians(-(max(-75.0, min(75.0, base_pitch + pitch_offset_deg)))),
                roll_rad=math.radians(roll_deg),
            ).tolist()
            keyframes.append(
                VirtualCameraKeyframe(
                    media_time_ns=obs.media_time_ns,
                    quaternion_wxyz=quat,
                    hfov_rad=math.radians(max(25.0, min(135.0, cur_fov))),
                )
            )
        if keyframes:
            return keyframes

    resolved_yaw = float(yaw_deg if yaw_deg is not None else 0.0) + yaw_offset_deg
    resolved_pitch = max(-75.0, min(75.0, float(pitch_deg if pitch_deg is not None else 0.0) + pitch_offset_deg))
    end_yaw = float(pv.get("end_yaw_deg", resolved_yaw) if pv.get("end_yaw_deg") is not None else resolved_yaw)
    end_pitch = max(
        -75.0,
        min(75.0, float(pv.get("end_pitch_deg", resolved_pitch) if pv.get("end_pitch_deg") is not None else resolved_pitch)),
    )
    first_pose = quaternion_from_euler(
        yaw_rad=math.radians(resolved_yaw),
        pitch_rad=math.radians(-resolved_pitch),
        roll_rad=math.radians(roll_deg),
    )
    last_pose = quaternion_from_euler(
        yaw_rad=math.radians(end_yaw),
        pitch_rad=math.radians(-end_pitch),
        roll_rad=math.radians(roll_deg),
    )
    first_fov = math.radians(max(25.0, min(135.0, hfov_deg)))
    last_fov = math.radians(max(25.0, min(135.0, end_hfov_deg)))
    if end_ns <= start_ns:
        return [VirtualCameraKeyframe(media_time_ns=start_ns, quaternion_wxyz=first_pose.tolist(), hfov_rad=first_fov)]
    steps = max(2, min(20, int(round((end_ns - start_ns) / 250_000_000))))
    keyframes = []
    for step in range(steps + 1):
        frac = step / steps
        eased = frac * frac * (3.0 - 2.0 * frac)
        t_ns = round(start_ns + frac * (end_ns - start_ns))
        keyframes.append(
            VirtualCameraKeyframe(
                media_time_ns=t_ns,
                quaternion_wxyz=slerp(first_pose, last_pose, eased).tolist(),
                hfov_rad=first_fov + eased * (last_fov - first_fov),
            )
        )
    return keyframes


def compile_camera_trajectory(plan: ShotPlanV2, graph: SpatialGraph) -> VirtualCamera:
    if plan.graph_id != graph.graph_id or plan.graph_revision != graph.graph_revision:
        raise ValueError("shot plan and spatial graph revisions do not match")
    start_ns, end_ns = plan.source_range_ns
    observations = _subject_observations(plan, graph)
    if plan.camera_action == "Follow" and len(observations) > 20:
        observations = _decimate_subject_observations(observations)
    explicit_viewpoint = isinstance(plan.preferred_viewpoint, dict) and bool(plan.preferred_viewpoint)
    if explicit_viewpoint:
        keyframes = _compile_preferred_viewpoint_keyframes(plan, plan.preferred_viewpoint, observations)
    else:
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
    if completeness["status"] == "FAIL" and not explicit_viewpoint:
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
    allow_off_subject = bool(explicit_viewpoint and plan.preferred_viewpoint.get("allow_off_subject", True))
    issues = [*motion["issues"]] if allow_off_subject else [*motion["issues"], *completeness["issues"]]
    if not allow_off_subject and completeness["peak_fully_out_of_frame"]:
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
