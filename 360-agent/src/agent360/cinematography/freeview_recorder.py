"""UX-04 (v1.22): Interactive Free-View / Virtual Gyro Trajectory Recorder.

Inspired by Video 03 (BV1Y1sse1E5k): 1:1 interactive spatial re-exploration ("like playing a VR game
starring yourself") is an intrinsic user joy, not merely tedious labor to eliminate.
This module records raw user drag/gyro samples ``(media_time_ns, yaw_deg, pitch_deg, hfov_deg)``,
applies jitter smoothing, simplifies redundant collinear points into clean editable keyframes,
and compiles an authoritative ``QuaternionTrajectory`` ready for UEP / Direct mode refinement.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.spatial_v2 import yaw_pitch_to_quaternion_wxyz
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory


class FreeViewSample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_time_ns: int = Field(ge=0)
    yaw_deg: float
    pitch_deg: float = 0.0
    hfov_deg: float = Field(default=90.0, gt=20.0, lt=160.0)


def _wrap_yaw(yaw_deg: float) -> float:
    return ((yaw_deg + 180.0) % 360.0) - 180.0


def compile_freeview_recording(
    shot_id: str,
    samples: Sequence[FreeViewSample],
    *,
    smoothing_alpha: float = 0.45,
    angle_tolerance_deg: float = 2.5,
    fov_tolerance_deg: float = 2.0,
) -> dict[str, Any]:
    """Smooth and simplify raw interactive free-view / gyro samples into editable UEP keyframes."""
    if not samples:
        raise ValueError("freeview recording requires at least one sample")
    ordered = sorted(samples, key=lambda s: s.media_time_ns)
    # Deduplicate identical timestamps
    dedup: list[FreeViewSample] = [ordered[0]]
    for s in ordered[1:]:
        if s.media_time_ns > dedup[-1].media_time_ns:
            dedup.append(s)

    if len(dedup) == 1:
        q = yaw_pitch_to_quaternion_wxyz(dedup[0].yaw_deg, dedup[0].pitch_deg, 0.0)
        traj = QuaternionTrajectory(
            motion_id=f"qtraj_freeview_{shot_id}",
            motion_type="static",
            reference_frame="horizon",
            keyframes=[QuaternionKeyframe(media_time_ns=dedup[0].media_time_ns, quaternion_wxyz=q, hfov_deg=dedup[0].hfov_deg, easing="hold")],
            max_angular_speed_deg_s=0.0,
            horizon_locked=True,
        )
        return {"raw_sample_count": len(samples), "keyframe_count": 1, "compression_ratio": 1.0, "trajectory": traj}

    # 1. Unwrap yaw for continuous EMA smoothing across +/-180 seam
    alpha = min(1.0, max(0.05, float(smoothing_alpha)))
    unwrapped_yaw = [dedup[0].yaw_deg]
    for s in dedup[1:]:
        delta = _wrap_yaw(s.yaw_deg - _wrap_yaw(unwrapped_yaw[-1]))
        unwrapped_yaw.append(unwrapped_yaw[-1] + delta)

    sm_yaw = [unwrapped_yaw[0]]
    sm_pitch = [max(-55.0, min(55.0, dedup[0].pitch_deg))]
    sm_fov = [dedup[0].hfov_deg]
    for idx in range(1, len(dedup)):
        sm_yaw.append(alpha * unwrapped_yaw[idx] + (1.0 - alpha) * sm_yaw[-1])
        sm_pitch.append(max(-55.0, min(55.0, alpha * dedup[idx].pitch_deg + (1.0 - alpha) * sm_pitch[-1])))
        sm_fov.append(alpha * dedup[idx].hfov_deg + (1.0 - alpha) * sm_fov[-1])
    # Preserve exact user final resting framing
    sm_yaw[-1] = unwrapped_yaw[-1]
    sm_pitch[-1] = max(-55.0, min(55.0, dedup[-1].pitch_deg))
    sm_fov[-1] = dedup[-1].hfov_deg

    # 2. Ramer-Douglas-Peucker simplification over (t, yaw, pitch, fov)
    times = [s.media_time_ns for s in dedup]

    def _keep_indices(lo: int, hi: int) -> list[int]:
        if hi <= lo + 1:
            return [lo, hi]
        t0, t1 = times[lo], times[hi]
        span = max(1, t1 - t0)
        max_err = -1.0
        split_idx = lo
        for i in range(lo + 1, hi):
            frac = (times[i] - t0) / span
            iy = sm_yaw[lo] + frac * (sm_yaw[hi] - sm_yaw[lo])
            ip = sm_pitch[lo] + frac * (sm_pitch[hi] - sm_pitch[lo])
            ifov = sm_fov[lo] + frac * (sm_fov[hi] - sm_fov[lo])
            ang_err = math.hypot(sm_yaw[i] - iy, sm_pitch[i] - ip) / max(0.1, angle_tolerance_deg)
            fov_err = abs(sm_fov[i] - ifov) / max(0.1, fov_tolerance_deg)
            err = max(ang_err, fov_err)
            if err > max_err:
                max_err = err
                split_idx = i
        if max_err > 1.0:
            left = _keep_indices(lo, split_idx)
            right = _keep_indices(split_idx, hi)
            return left[:-1] + right
        return [lo, hi]

    kept = sorted(set(_keep_indices(0, len(dedup) - 1)))
    kfs: list[QuaternionKeyframe] = []
    prev_q: tuple[float, float, float, float] | None = None
    max_speed = 0.0
    for j, idx in enumerate(kept):
        q = yaw_pitch_to_quaternion_wxyz(_wrap_yaw(sm_yaw[idx]), sm_pitch[idx], 0.0)
        if prev_q is not None and sum(a * b for a, b in zip(prev_q, q)) < 0.0:
            q = tuple(-c for c in q)  # type: ignore[assignment]
        if j > 0:
            p_idx = kept[j - 1]
            dt = max(1e-3, (times[idx] - times[p_idx]) / 1e9)
            spd = math.hypot(sm_yaw[idx] - sm_yaw[p_idx], sm_pitch[idx] - sm_pitch[p_idx]) / dt
            max_speed = max(max_speed, spd)
        # Hold if segment barely moves, else linear smooth to preserve user gesture feel
        easing = "linear"
        if j + 1 < len(kept):
            n_idx = kept[j + 1]
            if math.hypot(sm_yaw[n_idx] - sm_yaw[idx], sm_pitch[n_idx] - sm_pitch[idx]) < 1.2 and abs(sm_fov[n_idx] - sm_fov[idx]) < 1.0:
                easing = "hold"
        kfs.append(
            QuaternionKeyframe(
                media_time_ns=times[idx],
                quaternion_wxyz=q,
                hfov_deg=round(sm_fov[idx], 2),
                easing=easing,  # type: ignore[arg-type]
            )
        )
        prev_q = q

    traj = QuaternionTrajectory(
        motion_id=f"qtraj_freeview_{shot_id}",
        motion_type="follow" if max_speed >= 3.0 else "static",
        reference_frame="horizon",
        keyframes=kfs,
        max_angular_speed_deg_s=round(max_speed, 3),
        horizon_locked=True,
    )
    return {
        "raw_sample_count": len(samples),
        "keyframe_count": len(kfs),
        "compression_ratio": round(len(samples) / max(1, len(kfs)), 2),
        "max_angular_speed_deg_s": traj.max_angular_speed_deg_s,
        "trajectory": traj,
    }
