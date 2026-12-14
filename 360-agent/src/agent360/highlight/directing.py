"""Event-phase camera directing: five moves, quaternion-safe paths and motion constraints."""

from __future__ import annotations

import math
from typing import Optional, Sequence

import numpy as np

from agent360.highlight.contracts import (
    CameraKeyframe,
    CameraPath,
    EventCandidate,
    ViewpointSpec,
)
from agent360.highlight.taxonomy import (
    DEFAULT_MOTION_LIMITS,
    EventPhase,
    MotionLimits,
    SceneProfile,
    canonical_scene,
)
from agent360.highlight.understanding import interpolate_direction
from agent360.spatial.cinematography import assess_spherical_hazards
from agent360.spatial.graph import Observation, SpatialGraph
from uep.spatial import quaternion_from_euler

LEAD_DEG = 12.0
LEAD_SECONDS = 0.40
MAX_KEYFRAMES = 240


def _normalize(vector: Sequence[float]) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float64)
    magnitude = float(np.linalg.norm(array))
    if not math.isfinite(magnitude) or magnitude < 1e-12:
        raise ValueError("direction must be a finite non-zero vector")
    return array / magnitude


def _slerp(start: Sequence[float], end: Sequence[float], fraction: float) -> np.ndarray:
    first = _normalize(start)
    second = _normalize(end)
    fraction = max(0.0, min(1.0, float(fraction)))
    dot = max(-1.0, min(1.0, float(np.dot(first, second))))
    if dot > 0.999999:
        return _normalize(first + fraction * (second - first))
    if dot < -0.999999:
        helper = np.array([0.0, 1.0, 0.0])
        if abs(float(np.dot(first, helper))) > 0.9:
            helper = np.array([1.0, 0.0, 0.0])
        axis = _normalize(np.cross(first, helper))
        return _normalize(first * math.cos(math.pi * fraction) + axis * math.sin(math.pi * fraction))
    angle = math.acos(dot)
    sine = math.sin(angle)
    return _normalize(
        (math.sin((1.0 - fraction) * angle) * first + math.sin(fraction * angle) * second) / sine
    )


def _angle_deg(left: Sequence[float], right: Sequence[float]) -> float:
    return math.degrees(
        math.acos(max(-1.0, min(1.0, float(np.dot(_normalize(left), _normalize(right))))))
    )


def _smoothstep(value: float) -> float:
    value = max(0.0, min(1.0, value))
    return value * value * (3.0 - 2.0 * value)


def _offset_toward(direction: Sequence[float], tangent: Sequence[float], angle_deg: float) -> np.ndarray:
    base = _normalize(direction)
    tangent_array = _normalize(tangent)
    tangent_array = tangent_array - float(np.dot(tangent_array, base)) * base
    norm = float(np.linalg.norm(tangent_array))
    if norm < 1e-9:
        return base
    tangent_array /= norm
    angle = math.radians(angle_deg)
    return _normalize(base * math.cos(angle) + tangent_array * math.sin(angle))


def _subject_observations(
    graph: SpatialGraph,
    event: EventCandidate,
) -> list[Observation]:
    primary = next(
        (subject for subject in event.subjects if subject.role == "primary"),
        event.subjects[0] if event.subjects else None,
    )
    if primary is None:
        return []
    obj = next((item for item in graph.objects if item.object_id == primary.subject_id), None)
    if obj is None:
        return []
    return sorted(
        (
            observation
            for track in obj.tracks
            for observation in track.observations
            if event.source_range_ns[0] <= observation.media_time_ns <= event.source_range_ns[1]
        ),
        key=lambda item: item.media_time_ns,
    )


def _motion_direction(
    observations: Sequence[Observation],
    time_ns: int,
    fallback: Sequence[float],
) -> np.ndarray:
    if len(observations) < 2:
        return _normalize(fallback)
    before = interpolate_direction(observations, max(observations[0].media_time_ns, time_ns - 150_000_000))
    after = interpolate_direction(observations, min(observations[-1].media_time_ns, time_ns + 150_000_000))
    delta = after - before
    if float(np.linalg.norm(delta)) < 1e-9:
        return _normalize(fallback)
    return _normalize(delta)


def _reveal_end_direction(start: Sequence[float]) -> np.ndarray:
    base = _normalize(start)
    yaw = math.atan2(float(base[0]), float(base[2]))
    pitch = math.asin(max(-0.5, min(0.5, float(base[1]))))
    candidates = []
    for delta_deg in (35.0, -35.0, 22.0, -22.0):
        candidate_yaw = yaw + math.radians(delta_deg)
        candidate = np.array(
            [
                math.cos(pitch) * math.sin(candidate_yaw),
                math.sin(pitch),
                math.cos(pitch) * math.cos(candidate_yaw),
            ],
            dtype=np.float64,
        )
        safety = assess_spherical_hazards(candidate)["spherical_safety_score"]
        candidates.append((safety, candidate))
    return max(candidates, key=lambda item: item[0])[1]


def phase_moves(
    event: EventCandidate,
    *,
    scene_profile: Optional[SceneProfile] = None,
) -> dict[EventPhase, str]:
    """Map event phases to purposeful camera moves, not one global Follow."""
    category = event.categories[0]
    scene = canonical_scene(scene_profile or event.scene_profile)
    moves: dict[EventPhase, str] = {
        "prelude": "lead" if category in ("action", "achievement") else "static_lock",
        "build_up": "follow_tracking",
        "peak": "static_lock",
        "reaction": "follow_tracking" if category in ("emotion", "interaction") else "static_lock",
        "resolution": "reveal" if category in ("scenery", "discovery") or scene == "travel" else "zoom",
    }
    return moves  # type: ignore[return-value]


def _sample_times(start_ns: int, end_ns: int, *, max_hz: float = 10.0) -> list[int]:
    duration_s = max(1e-3, (end_ns - start_ns) / 1_000_000_000)
    count = max(2, min(MAX_KEYFRAMES, int(math.ceil(duration_s * max_hz)) + 1))
    return sorted({round(start_ns + (end_ns - start_ns) * index / (count - 1)) for index in range(count)})


def _phase_geometry(
    *,
    phase: EventPhase,
    move: str,
    start_ns: int,
    end_ns: int,
    observations: Sequence[Observation],
    base_direction: np.ndarray,
    reveal_end: np.ndarray,
    hfov_deg: float,
    limits: MotionLimits,
) -> list[tuple[int, np.ndarray, float]]:
    times = _sample_times(start_ns, end_ns)
    samples: list[tuple[int, np.ndarray, float]] = []
    for time_ns in times:
        fraction = (time_ns - start_ns) / max(1, end_ns - start_ns)
        subject = (
            interpolate_direction(observations, time_ns) if observations else base_direction
        )
        motion = _motion_direction(observations, time_ns, subject)
        if move == "static_lock":
            direction = _offset_toward(base_direction, motion, LEAD_DEG * 0.5)
            hfov = hfov_deg
        elif move == "follow_tracking":
            lead_deg = min(15.0, max(6.0, 10.0 + 40.0 * fraction))
            direction = _offset_toward(subject, motion, lead_deg)
            hfov = hfov_deg
        elif move == "lead":
            future_time = min(end_ns, time_ns + int(LEAD_SECONDS * 1_000_000_000))
            predicted = interpolate_direction(observations, future_time) if observations else subject
            blend = _smoothstep(fraction)
            direction = _slerp(predicted, subject, blend)
            hfov = hfov_deg
        elif move == "reveal":
            eased = _smoothstep(fraction)
            direction = _slerp(subject, reveal_end, eased)
            hfov = hfov_deg + eased * min(15.0, max(5.0, limits.max_fov_speed_deg_s * 0.5))
        elif move == "zoom":
            direction = subject
            hfov = hfov_deg * (1.0 - 0.18 * _smoothstep(fraction))
        else:
            raise ValueError(f"unknown camera move: {move}")
        samples.append((time_ns, _normalize(direction), max(5.0, min(150.0, hfov))))
    return samples


def _smooth_directions(samples: list[tuple[int, np.ndarray, float]], passes: int = 2) -> list[tuple[int, np.ndarray, float]]:
    result = samples
    for _ in range(max(0, passes)):
        smoothed: list[tuple[int, np.ndarray, float]] = []
        for index, (time_ns, direction, hfov) in enumerate(result):
            if index == 0 or index == len(result) - 1:
                smoothed.append((time_ns, direction, hfov))
                continue
            previous = result[index - 1][1]
            following = result[index + 1][1]
            blended = _normalize(0.25 * previous + 0.50 * direction + 0.25 * following)
            smoothed.append((time_ns, blended, hfov))
        result = smoothed
    return result


def _yaw_pitch_roll(direction: Sequence[float]) -> tuple[float, float, float]:
    vector = _normalize(direction)
    yaw = math.degrees(math.atan2(float(vector[0]), float(vector[2])))
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, float(vector[1])))))
    return yaw, pitch, 0.0


def _metrics(
    keyframes: Sequence[CameraKeyframe],
    *,
    peak_phase: Optional[tuple[int, int]],
    limits: MotionLimits,
) -> dict:
    speeds: list[tuple[float, float]] = []
    fov_speeds: list[float] = []
    accelerations: list[tuple[float, float]] = []
    jerks: list[float] = []
    reversal_count = 0
    fov_oscillation_count = 0
    fov_deltas: list[float] = []
    horizon_error = max((abs(keyframe.roll_deg) for keyframe in keyframes), default=0.0)
    for start, end in zip(keyframes, keyframes[1:]):
        dt = (end.media_time_ns - start.media_time_ns) / 1_000_000_000
        if dt <= 1e-9:
            continue
        start_vec = np.array(
            [
                math.cos(math.radians(start.pitch_deg)) * math.sin(math.radians(start.yaw_deg)),
                math.sin(math.radians(start.pitch_deg)),
                math.cos(math.radians(start.pitch_deg)) * math.cos(math.radians(start.yaw_deg)),
            ]
        )
        end_vec = np.array(
            [
                math.cos(math.radians(end.pitch_deg)) * math.sin(math.radians(end.yaw_deg)),
                math.sin(math.radians(end.pitch_deg)),
                math.cos(math.radians(end.pitch_deg)) * math.cos(math.radians(end.yaw_deg)),
            ]
        )
        angle = _angle_deg(start_vec, end_vec)
        speed = angle / dt
        speeds.append((0.5 * (start.media_time_ns + end.media_time_ns) / 1_000_000_000, speed))
        fov_delta = end.hfov_deg - start.hfov_deg
        fov_deltas.append(fov_delta)
        fov_speeds.append(abs(fov_delta) / dt)
        if angle > 90.0:
            reversal_count += 1
    for (left_time, left_speed), (right_time, right_speed) in zip(speeds, speeds[1:]):
        dt = max(1e-6, right_time - left_time)
        accelerations.append(
            (0.5 * (left_time + right_time), abs(right_speed - left_speed) / dt)
        )
    for (left_time, left_accel), (right_time, right_accel) in zip(accelerations, accelerations[1:]):
        dt = max(1e-6, right_time - left_time)
        jerks.append(abs(right_accel - left_accel) / dt)
    for left, right in zip(fov_deltas, fov_deltas[1:]):
        if left * right < 0:
            fov_oscillation_count += 1
    peak_stability = 0.0
    if peak_phase is not None:
        peak_start, peak_end = peak_phase
        for (segment_time, speed) in speeds:
            if peak_start <= segment_time * 1_000_000_000 <= peak_end:
                peak_stability = max(peak_stability, speed)
    return {
        "max_angular_speed_deg_s": max((speed for _, speed in speeds), default=0.0),
        "max_angular_acceleration_deg_s2": max((value for _, value in accelerations), default=0.0),
        "max_angular_jerk_deg_s3": max(jerks, default=0.0),
        "max_fov_speed_deg_s": max(fov_speeds, default=0.0),
        "horizon_error_deg": horizon_error,
        "peak_stability_deg_s": peak_stability,
        "reversal_count": reversal_count,
        "fov_oscillation_count": fov_oscillation_count,
    }


def compile_camera_path(
    event: EventCandidate,
    viewpoint: ViewpointSpec,
    graph: SpatialGraph,
    *,
    limits: MotionLimits = DEFAULT_MOTION_LIMITS,
    scene_profile: Optional[SceneProfile] = None,
) -> CameraPath:
    """Compile a phase-aware camera path from a viewpoint and subject track."""
    observations = _subject_observations(graph, event)
    base_direction = _normalize(viewpoint.direction_xyz)
    reveal_end = _reveal_end_direction(base_direction)
    moves = phase_moves(event, scene_profile=scene_profile)
    samples: list[tuple[int, np.ndarray, float, EventPhase]] = []
    for phase in sorted(event.phases, key=lambda item: item.start_ns):
        move = moves.get(phase.phase, "static_lock")
        geometry = _phase_geometry(
            phase=phase.phase,
            move=move,
            start_ns=phase.start_ns,
            end_ns=phase.end_ns,
            observations=observations,
            base_direction=base_direction,
            reveal_end=reveal_end,
            hfov_deg=viewpoint.hfov_deg,
            limits=limits,
        )
        if move in ("follow_tracking", "lead"):
            geometry = _smooth_directions(geometry, passes=2)
        for time_ns, direction, hfov in geometry:
            samples.append((time_ns, direction, hfov, phase.phase))

    if not samples:
        samples = [
            (event.source_range_ns[0], base_direction, viewpoint.hfov_deg, "peak"),
            (event.source_range_ns[1], base_direction, viewpoint.hfov_deg, "peak"),
        ]
    by_time: dict[int, tuple[np.ndarray, float, EventPhase]] = {}
    for time_ns, direction, hfov, phase in samples:
        by_time[int(time_ns)] = (direction, hfov, phase)
    times = sorted(by_time)
    if len(times) < 2:
        times.append(times[0] + 1)
    keyframes: list[CameraKeyframe] = []
    for time_ns in times:
        direction, hfov, phase = by_time.get(
            time_ns, (base_direction, viewpoint.hfov_deg, "peak")
        )
        yaw, pitch, roll = _yaw_pitch_roll(direction)
        quaternion = quaternion_from_euler(
            math.radians(yaw),
            math.radians(-pitch),
            math.radians(roll),
        )
        keyframes.append(
            CameraKeyframe(
                media_time_ns=int(time_ns),
                yaw_deg=round(yaw, 6),
                pitch_deg=round(pitch, 6),
                roll_deg=round(roll, 6),
                hfov_deg=round(hfov, 6),
                phase=phase,
                quaternion_wxyz=tuple(float(value) for value in quaternion),  # type: ignore[arg-type]
            )
        )
    # Guarantee strictly increasing times even for degenerate events.
    for index in range(1, len(keyframes)):
        if keyframes[index].media_time_ns <= keyframes[index - 1].media_time_ns:
            keyframes[index] = keyframes[index].model_copy(
                update={"media_time_ns": keyframes[index - 1].media_time_ns + 1}
            )
    peak_phase = next(
        ((phase.start_ns, phase.end_ns) for phase in event.phases if phase.phase == "peak"),
        None,
    )
    metrics = _metrics(keyframes, peak_phase=peak_phase, limits=limits)
    issues: list[str] = []
    if metrics["max_angular_speed_deg_s"] > limits.max_speed_deg_s * 1.05:
        issues.append(
            f"angular_speed {metrics['max_angular_speed_deg_s']:.2f} deg/s exceeds {limits.max_speed_deg_s:.2f} deg/s"
        )
    if metrics["max_angular_acceleration_deg_s2"] > limits.max_acceleration_deg_s2 * 1.10:
        issues.append(
            f"angular_acceleration {metrics['max_angular_acceleration_deg_s2']:.2f} deg/s^2 exceeds {limits.max_acceleration_deg_s2:.2f} deg/s^2"
        )
    if metrics["max_angular_jerk_deg_s3"] > limits.max_jerk_deg_s3 * 1.10:
        issues.append(
            f"angular_jerk {metrics['max_angular_jerk_deg_s3']:.2f} deg/s^3 exceeds {limits.max_jerk_deg_s3:.2f} deg/s^3"
        )
    if metrics["peak_stability_deg_s"] > limits.peak_speed_deg_s * 1.05:
        issues.append(
            f"peak_stability {metrics['peak_stability_deg_s']:.2f} deg/s exceeds {limits.peak_speed_deg_s:.2f} deg/s"
        )
    if metrics["max_fov_speed_deg_s"] > limits.max_fov_speed_deg_s * 1.10:
        issues.append(
            f"fov_speed {metrics['max_fov_speed_deg_s']:.2f} deg/s exceeds {limits.max_fov_speed_deg_s:.2f} deg/s"
        )
    if metrics["horizon_error_deg"] > limits.horizon_tolerance_deg:
        issues.append(
            f"horizon_error {metrics['horizon_error_deg']:.2f} deg exceeds {limits.horizon_tolerance_deg:.2f} deg"
        )
    if metrics["reversal_count"] > 0:
        issues.append("camera direction reverses more than 90 degrees; split the shot or use a transition")
    if metrics["fov_oscillation_count"] > 0:
        issues.append("FOV oscillates; hold a stable field of view")
    if issues:
        hard = any(
            term in issue
            for issue in issues
            for term in (
                "angular_speed",
                "angular_acceleration",
                "angular_jerk",
                "peak_stability",
                "reverses",
            )
        )
        status = "FAIL" if hard else "PASS_WITH_GAP"
    else:
        status = "PASS"
    return CameraPath(
        path_id=f"path_{event.event_id}_{viewpoint.viewpoint_id}",
        event_id=event.event_id,
        viewpoint_id=viewpoint.viewpoint_id,
        move=moves.get("peak", "static_lock"),  # type: ignore[arg-type]
        keyframes=keyframes,
        phase_moves={phase: moves.get(phase, "static_lock") for phase in moves},  # type: ignore[arg-type]
        max_angular_speed_deg_s=round(metrics["max_angular_speed_deg_s"], 6),
        max_angular_acceleration_deg_s2=round(metrics["max_angular_acceleration_deg_s2"], 6),
        max_angular_jerk_deg_s3=round(metrics["max_angular_jerk_deg_s3"], 6),
        max_fov_speed_deg_s=round(metrics["max_fov_speed_deg_s"], 6),
        horizon_error_deg=round(metrics["horizon_error_deg"], 6),
        peak_stability_deg_s=round(metrics["peak_stability_deg_s"], 6),
        status=status,  # type: ignore[arg-type]
        issues=issues,
    )


def temporal_completeness(event: EventCandidate, path: CameraPath) -> float:
    phases = {keyframe.phase for keyframe in path.keyframes}
    required = {phase.phase for phase in event.phases}
    if not required:
        return 0.0
    return len(phases & required) / len(required)
