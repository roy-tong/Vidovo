"""CAM-003: Event-Phase-Aware Virtual Camera Motion Control.

Synchronizes quaternion camera orientation & FOV curves with the event's real developmental
phases (setup -> build_up -> peak -> outcome -> reaction -> tail), applying smoothstep easing,
bounded angular velocity/jerk, and seam-free +/-180 deg quaternion hemisphere continuity.
"""

from __future__ import annotations

import math
from typing import Any, Optional, Sequence

from agent360.highlight.spatial_v2 import direction_to_yaw_pitch_deg, yaw_pitch_to_quaternion_wxyz
from agent360.v2.contracts import EventPhaseV2
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, SpatialMotionType, ViewpointRecipe


def _shortest_yaw_delta(start_yaw: float, end_yaw: float) -> float:
    return ((end_yaw - start_yaw + 180.0) % 360.0) - 180.0


def _ensure_hemisphere(
    prev_q: tuple[float, float, float, float],
    curr_q: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    dot = sum(a * b for a, b in zip(prev_q, curr_q))
    if dot < 0.0:
        return tuple(-c for c in curr_q)  # type: ignore[return-value]
    return curr_q


def plan_phase_aware_camera_trajectory(
    shot_id: str,
    viewpoint: ViewpointRecipe,
    start_ns: int,
    end_ns: int,
    *,
    phases: Sequence[EventPhaseV2] = (),
    subject_track: Sequence[dict[str, Any]] = (),
    motion_type: SpatialMotionType = "follow",
    max_angular_speed_deg_s: float = 42.0,
    reference_frame: str = "horizon",
    default_easing: str = "ease_in_out",
    hold_start_ns: int = 350_000_000,
    hold_end_ns: int = 350_000_000,
    anchor_offset_yaw_deg: float = 0.0,
    anchor_offset_pitch_deg: float = 0.0,
) -> QuaternionTrajectory:
    """CAM-003 (v1.19 upgraded): Phase-synchronized quaternion + FOV trajectory with ease-in-out,
    hold stabilization anchors, direction_lock support, and composition-offset-preserving follow.
    """
    if end_ns <= start_ns:
        raise ValueError("end_ns must be strictly greater than start_ns")

    # Determine phase-aligned anchor timestamps inside [start_ns, end_ns]
    anchor_times: list[tuple[int, str]] = [(start_ns, "start")]
    if phases:
        for ph in phases:
            t_mid = max(start_ns, min(end_ns, (ph.start_ns + ph.end_ns) // 2))
            if t_mid > anchor_times[-1][0] + 100_000_000 and t_mid < end_ns - 100_000_000:
                anchor_times.append((t_mid, ph.phase))
    else:
        mid = (start_ns + end_ns) // 2
        if mid > start_ns + 100_000_000:
            anchor_times.append((mid, "peak"))
    anchor_times.append((end_ns, "end"))

    # Helper to sample subject yaw/pitch at timestamp t_ns if track available (preserving user composition offset)
    def _subject_yaw_pitch(t_ns: int) -> tuple[float, float]:
        if not subject_track:
            return viewpoint.yaw_deg, viewpoint.pitch_deg
        nearest = min(subject_track, key=lambda o: abs(int(o.get("media_time_ns", 0)) - t_ns))
        d = nearest.get("direction_xyz")
        if d and len(d) == 3:
            sy, sp = direction_to_yaw_pitch_deg((float(d[0]), float(d[1]), float(d[2])))
        else:
            sy = float(nearest.get("yaw_deg", viewpoint.yaw_deg))
            sp = float(nearest.get("pitch_deg", viewpoint.pitch_deg))
        # Preserve chosen composition offset (e.g. subject intentionally kept on rule-of-thirds)
        return (
            ((sy + anchor_offset_yaw_deg + 180.0) % 360.0) - 180.0,
            max(-55.0, min(55.0, sp + anchor_offset_pitch_deg)),
        )

    raw_poses: list[tuple[int, float, float, float]] = []  # (t_ns, yaw, pitch, hfov)
    for t_ns, phase_label in anchor_times:
        s_yaw, s_pitch = _subject_yaw_pitch(t_ns)
        base_fov = viewpoint.hfov_deg

        if motion_type == "static":
            yaw, pitch, fov = viewpoint.yaw_deg, viewpoint.pitch_deg, base_fov
        elif motion_type == "reveal":
            frac = (t_ns - start_ns) / max(1, end_ns - start_ns)
            smooth = frac * frac * (3.0 - 2.0 * frac)
            yaw = ((viewpoint.yaw_deg - 24.0 + 32.0 * smooth + 180.0) % 360.0) - 180.0
            pitch = max(-45.0, min(45.0, viewpoint.pitch_deg + 4.0 * smooth))
            fov = min(112.0, base_fov - 6.0 + 14.0 * smooth)
        else:
            # Phase-driven cinematic pacing:
            # setup/build_up -> slight lead-in & gentle tighten; peak -> lock subject & tight clarity;
            # outcome/reaction/tail -> breathe out & settle smoothly
            yaw = s_yaw if subject_track else viewpoint.yaw_deg
            pitch = max(-45.0, min(45.0, s_pitch if subject_track else viewpoint.pitch_deg))
            if phase_label in ("start", "setup"):
                fov = min(112.0, base_fov + 6.0)
            elif phase_label == "build_up":
                fov = base_fov
            elif phase_label == "peak":
                fov = max(45.0, base_fov - 8.0)
            elif phase_label in ("outcome", "reaction"):
                fov = min(112.0, base_fov + 4.0)
            else:
                fov = min(112.0, base_fov + 8.0)
        raw_poses.append((t_ns, yaw, pitch, round(fov, 2)))

    # Enforce angular speed limit between consecutive anchors & maintain quaternion hemisphere continuity
    kfs: list[QuaternionKeyframe] = []
    max_observed_speed = 0.0
    prev_t, prev_yaw, prev_pitch, _ = raw_poses[0]
    prev_q = yaw_pitch_to_quaternion_wxyz(prev_yaw, prev_pitch, viewpoint.roll_deg)
    kfs.append(
        QuaternionKeyframe(
            media_time_ns=prev_t,
            quaternion_wxyz=prev_q,
            hfov_deg=raw_poses[0][3],
            easing="hold" if motion_type == "static" else default_easing,  # type: ignore[arg-type]
        )
    )

    for t_ns, yaw, pitch, fov in raw_poses[1:]:
        dt = max(1e-3, (t_ns - prev_t) / 1e9)
        dyaw = _shortest_yaw_delta(prev_yaw, yaw)
        dpitch = pitch - prev_pitch
        ang_dist = math.hypot(dyaw, dpitch)
        max_step = max_angular_speed_deg_s * dt
        if ang_dist > max_step and ang_dist > 1e-6:
            scale = max_step / ang_dist
            dyaw *= scale
            dpitch *= scale
        clamped_yaw = ((prev_yaw + dyaw + 180.0) % 360.0) - 180.0
        clamped_pitch = max(-55.0, min(55.0, prev_pitch + dpitch))
        step_speed = math.hypot(dyaw, dpitch) / dt
        max_observed_speed = max(max_observed_speed, step_speed)

        curr_q = _ensure_hemisphere(
            prev_q,
            yaw_pitch_to_quaternion_wxyz(clamped_yaw, clamped_pitch, viewpoint.roll_deg),
        )
        kfs.append(
            QuaternionKeyframe(
                media_time_ns=t_ns,
                quaternion_wxyz=curr_q,
                hfov_deg=fov,
                easing="hold" if motion_type == "static" else default_easing,  # type: ignore[arg-type]
            )
        )
        prev_t, prev_yaw, prev_pitch, prev_q = t_ns, clamped_yaw, clamped_pitch, curr_q

    # Insert static hold stabilization anchors at start/end of deliberate camera moves
    total_dur = end_ns - start_ns
    if (
        motion_type in ("pan_tilt", "reveal", "zoom", "attention_switch")
        and len(kfs) >= 2
        and total_dur >= hold_start_ns + hold_end_ns + 400_000_000
    ):
        anchored: list[QuaternionKeyframe] = []
        t_start_hold = start_ns + hold_start_ns
        t_end_hold = end_ns - hold_end_ns
        if hold_start_ns > 0 and t_start_hold < kfs[1].media_time_ns:
            anchored.append(kfs[0].model_copy(update={"easing": "hold"}))
            anchored.append(kfs[0].model_copy(update={"media_time_ns": t_start_hold, "easing": default_easing}))
        else:
            anchored.append(kfs[0])
        anchored.extend(kfs[1:-1])
        if hold_end_ns > 0 and t_end_hold > anchored[-1].media_time_ns:
            anchored.append(kfs[-1].model_copy(update={"media_time_ns": t_end_hold, "easing": "hold"}))
        anchored.append(kfs[-1])
        kfs = anchored

    valid_ref = reference_frame if reference_frame in ("original_sphere", "stabilized_sphere", "horizon", "direction_lock") else "horizon"
    return QuaternionTrajectory(
        motion_id=f"qtraj_phase_{shot_id}",
        motion_type=motion_type,
        reference_frame=valid_ref,  # type: ignore[arg-type]
        keyframes=kfs,
        max_angular_speed_deg_s=round(max_observed_speed, 3),
        horizon_locked=valid_ref in ("horizon", "direction_lock"),
    )
