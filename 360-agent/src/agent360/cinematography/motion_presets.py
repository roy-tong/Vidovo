"""Parameterized 360° camera motion presets with editable direction overrides (v1.20 P1).

Inspired by practical 360° creator workflows (BV1g56sBHExS, BV1Y1sse1E5k):
- High-frequency moves (tilt-down reveal, orbit pan, sky roll spin, speed pullback, horizon sweep)
  are encoded as smooth ease-in-out quaternion curves with optional hold anchors.
- Users can override the start or target viewing direction without rebuilding keyframes;
  the preset recalculates the delta smoothly and reports ``direction_modified=True``.
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.spatial_v2 import yaw_pitch_to_quaternion_wxyz
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, SpatialMotionType

MotionPresetName = Literal[
    "tilt_down_reveal",
    "counterclockwise_orbit_pan",
    "sky_roll_spin",
    "speed_pullback",
    "horizon_sweep",
]


class CameraMotionPresetResult(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    preset_name: MotionPresetName
    base_yaw_deg: float
    base_pitch_deg: float
    target_yaw_deg: float
    target_pitch_deg: float
    direction_modified: bool = False
    update_prompt: str = ""
    trajectory: QuaternionTrajectory


def _wrap_yaw(yaw_deg: float) -> float:
    return ((yaw_deg + 180.0) % 360.0) - 180.0


def _ensure_hemi(
    prev_q: tuple[float, float, float, float],
    curr_q: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    if sum(a * b for a, b in zip(prev_q, curr_q)) < 0.0:
        return tuple(-c for c in curr_q)  # type: ignore[return-value]
    return curr_q


def build_motion_preset(
    shot_id: str,
    preset_name: MotionPresetName,
    start_ns: int,
    end_ns: int,
    *,
    base_yaw_deg: float = 0.0,
    base_pitch_deg: float = 0.0,
    base_hfov_deg: float = 88.0,
    hold_ns: int = 300_000_000,
) -> CameraMotionPresetResult:
    """Build a parameterized 360° camera motion preset with ease-in-out and hold anchors."""
    if end_ns <= start_ns:
        raise ValueError("end_ns must be strictly greater than start_ns")
    dur = end_ns - start_ns
    eff_hold = hold_ns if dur >= hold_ns * 2 + 400_000_000 else 0
    move_start = start_ns + eff_hold
    move_end = end_ns - eff_hold

    motion_type: SpatialMotionType = "reveal"
    reference_frame: Literal["horizon", "stabilized_sphere"] = "horizon"
    # List of (frac_in_move, yaw, pitch, roll, hfov)
    if preset_name == "tilt_down_reveal":
        motion_type = "reveal"
        poses = [
            (0.0, base_yaw_deg, min(55.0, base_pitch_deg + 32.0), 0.0, min(108.0, base_hfov_deg + 10.0)),
            (1.0, base_yaw_deg, base_pitch_deg, 0.0, base_hfov_deg),
        ]
    elif preset_name == "counterclockwise_orbit_pan":
        motion_type = "pan_tilt"
        poses = [
            (0.0, _wrap_yaw(base_yaw_deg + 35.0), base_pitch_deg, 0.0, base_hfov_deg + 4.0),
            (0.5, base_yaw_deg, base_pitch_deg, 0.0, base_hfov_deg),
            (1.0, _wrap_yaw(base_yaw_deg - 35.0), base_pitch_deg, 0.0, base_hfov_deg + 4.0),
        ]
    elif preset_name == "sky_roll_spin":
        motion_type = "rhythm_move"
        reference_frame = "stabilized_sphere"
        poses = [
            (0.0, base_yaw_deg, min(50.0, base_pitch_deg + 25.0), 0.0, min(110.0, base_hfov_deg + 14.0)),
            (0.5, base_yaw_deg, base_pitch_deg + 10.0, -180.0, min(104.0, base_hfov_deg + 8.0)),
            (1.0, base_yaw_deg, base_pitch_deg, -360.0, base_hfov_deg),
        ]
    elif preset_name == "speed_pullback":
        motion_type = "zoom"
        poses = [
            (0.0, base_yaw_deg, base_pitch_deg, 0.0, max(48.0, base_hfov_deg - 24.0)),
            (1.0, base_yaw_deg, base_pitch_deg + 3.0, 0.0, min(112.0, base_hfov_deg + 16.0)),
        ]
    else:  # horizon_sweep
        motion_type = "pan_tilt"
        poses = [
            (0.0, _wrap_yaw(base_yaw_deg - 45.0), base_pitch_deg, 0.0, min(106.0, base_hfov_deg + 6.0)),
            (1.0, _wrap_yaw(base_yaw_deg + 45.0), base_pitch_deg, 0.0, min(106.0, base_hfov_deg + 6.0)),
        ]

    kfs: list[QuaternionKeyframe] = []
    prev_q: tuple[float, float, float, float] | None = None
    max_speed = 0.0
    prev_meta: tuple[int, float, float] | None = None

    def _append(t_ns: int, yaw: float, pitch: float, roll: float, fov: float, easing: str) -> None:
        nonlocal prev_q, max_speed, prev_meta
        q = yaw_pitch_to_quaternion_wxyz(yaw, pitch, roll)
        if prev_q is not None:
            q = _ensure_hemi(prev_q, q)
        if prev_meta is not None and t_ns > prev_meta[0]:
            dt = (t_ns - prev_meta[0]) / 1e9
            dy = ((yaw - prev_meta[1] + 180.0) % 360.0) - 180.0
            dp = pitch - prev_meta[2]
            max_speed = max(max_speed, math.hypot(dy, dp) / dt)
        kfs.append(
            QuaternionKeyframe(
                media_time_ns=t_ns,
                quaternion_wxyz=q,
                hfov_deg=round(max(25.0, min(145.0, fov)), 2),
                easing=easing,  # type: ignore[arg-type]
            )
        )
        prev_q = q
        prev_meta = (t_ns, yaw, pitch)

    if eff_hold > 0:
        _, y0, p0, r0, f0 = poses[0]
        _append(start_ns, y0, p0, r0, f0, "hold")
    for idx, (frac, y, p, r, f) in enumerate(poses):
        t_ns = move_start + int(round((move_end - move_start) * frac))
        if kfs and t_ns <= kfs[-1].media_time_ns:
            t_ns = kfs[-1].media_time_ns + 1_000_000
        easing = "hold" if (idx == len(poses) - 1 and eff_hold > 0) else "ease_in_out"
        _append(t_ns, y, p, r, f, easing)
    if eff_hold > 0 and end_ns > kfs[-1].media_time_ns:
        _, y1, p1, r1, f1 = poses[-1]
        _append(end_ns, y1, p1, r1, f1, "hold")

    traj = QuaternionTrajectory(
        motion_id=f"qtraj_preset_{preset_name}_{shot_id}",
        motion_type=motion_type,
        reference_frame=reference_frame,
        keyframes=kfs,
        max_angular_speed_deg_s=round(max_speed, 3),
        horizon_locked=(reference_frame == "horizon"),
    )
    return CameraMotionPresetResult(
        preset_name=preset_name,
        base_yaw_deg=round(_wrap_yaw(base_yaw_deg), 2),
        base_pitch_deg=round(base_pitch_deg, 2),
        target_yaw_deg=round(_wrap_yaw(poses[-1][1]), 2),
        target_pitch_deg=round(poses[-1][2], 2),
        direction_modified=False,
        trajectory=traj,
    )


def override_preset_direction(
    preset: CameraMotionPresetResult,
    *,
    new_yaw_deg: float,
    new_pitch_deg: float | None = None,
) -> CameraMotionPresetResult:
    """Apply a user drag/direction override to an existing preset without destroying timing/easing."""
    target_pitch = preset.base_pitch_deg if new_pitch_deg is None else max(-55.0, min(55.0, float(new_pitch_deg)))
    start_ns = preset.trajectory.keyframes[0].media_time_ns
    end_ns = preset.trajectory.keyframes[-1].media_time_ns
    base_fov = preset.trajectory.keyframes[-1].hfov_deg
    rebuilt = build_motion_preset(
        shot_id=preset.trajectory.motion_id.split("_")[-1],
        preset_name=preset.preset_name,
        start_ns=start_ns,
        end_ns=end_ns,
        base_yaw_deg=new_yaw_deg,
        base_pitch_deg=target_pitch,
        base_hfov_deg=base_fov,
    )
    return rebuilt.model_copy(
        update={
            "direction_modified": True,
            "update_prompt": (
                f"Viewpoint direction updated to yaw={round(_wrap_yaw(new_yaw_deg), 1)}deg, "
                f"pitch={round(target_pitch, 1)}deg while preserving preset '{preset.preset_name}' timing."
            ),
        }
    )
