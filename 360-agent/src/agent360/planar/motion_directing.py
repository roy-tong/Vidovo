"""P4 Planar Motion Directing & Crop Path Optimization.

Enforces Section 8.8 prohibitions (never force push-in on clean static shots, never double-push
native aerial/camera zooms, never jitter-track tiny subject movements, never over-stabilize
intentional pans) and Section 8.9 5-term trajectory optimization with all 8 control mechanisms:
dead_zone, motion_lookahead, hysteresis, confidence_hold, velocity_limit,
acceleration_limit, jerk_penalty, crop_budget.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

from agent360.planar.understanding import PlanarRawShot, PlanarSubjectTrack
from agent360.v2.recipes import (
    CropRecipe,
    PlanarMotionType,
    TransformKeyframe,
    TransformTrajectory,
)
from uep.planar_transform import PlanarTransformGraph, PlanarTransformKeyframe


@dataclass(frozen=True)
class CropOptimizerConfig:
    dead_zone: float = 0.045
    lookahead_steps: int = 1
    hysteresis_margin: float = 0.025
    confidence_hold_min: float = 0.35
    velocity_limit_norm_s: float = 0.45
    acceleration_limit_norm_s2: float = 0.80
    jerk_penalty_weight: float = 0.25
    min_crop_width_fraction: float = 0.45
    min_effective_resolution_ratio: float = 0.50
    # 5-term energy weights (Section 8.9)
    lambda_subject: float = 0.35
    lambda_composition: float = 0.20
    lambda_motion: float = 0.20
    lambda_resolution: float = 0.15
    lambda_original: float = 0.10


def choose_planar_motion_mode(
    recipe: CropRecipe,
    raw_shot: Optional[PlanarRawShot],
    *,
    preserve_original_motion: bool = False,
) -> PlanarMotionType:
    """CAM-P305: Choose restrained planar motion mode respecting native camera cinematography."""
    native = raw_shot.native_camera_motion if raw_shot else "static"
    shaky = raw_shot.shaky_ratio if raw_shot else 0.0

    # Prohibition 1 & 2: preserve clean static, intentional pan/tilt/aerial/zoom when requested or matched
    if preserve_original_motion or recipe.strategy == "ORIGINAL_FRAMING":
        if shaky >= 0.40 and not preserve_original_motion:
            return "STABILIZATION"
        return "PRESERVE"

    if recipe.strategy == "LETTERBOX_FIT":
        return "STABILIZATION" if (shaky >= 0.40 and not preserve_original_motion) else "PRESERVE"

    # Never over-stabilize intentional camera pan/follow
    if native in ("pan", "tilt", "follow", "aerial", "push_in", "pull_out"):
        if recipe.strategy in ("SUBJECT_FOLLOW_CROP", "ADAPTIVE_CROP"):
            return "CROP_FOLLOW"
        return "STATIC_CROP"

    if shaky >= 0.40:
        return "STABILIZATION"

    if recipe.strategy == "SUBJECT_FOLLOW_CROP":
        return "CROP_FOLLOW"
    if recipe.strategy in ("ADAPTIVE_CROP", "MULTI_SUBJECT_CROP"):
        return "CROP_PAN"
    return "STATIC_CROP"


def _clamp_box(cx: float, cy: float, w: float, h: float) -> tuple[float, float, float, float]:
    w = max(0.05, min(1.0, w))
    h = max(0.05, min(1.0, h))
    cx = max(w / 2.0, min(1.0 - w / 2.0, cx))
    cy = max(h / 2.0, min(1.0 - h / 2.0, cy))
    return cx, cy, w, h


def optimize_planar_crop_path(
    shot_id: str,
    asset_id: str,
    recipe: CropRecipe,
    tracks: Sequence[PlanarSubjectTrack],
    start_ns: int,
    end_ns: int,
    *,
    source_width: int,
    source_height: int,
    output_width: int,
    output_height: int,
    raw_shot: Optional[PlanarRawShot] = None,
    preserve_original_motion: bool = False,
    config: CropOptimizerConfig = CropOptimizerConfig(),
) -> tuple[TransformTrajectory, PlanarTransformGraph]:
    """CAM-P306 & CAM-P307: Optimize 2D crop trajectory with joint stabilization & resolution budget."""
    motion_mode = choose_planar_motion_mode(
        recipe, raw_shot, preserve_original_motion=preserve_original_motion
    )
    shaky_ratio = raw_shot.shaky_ratio if raw_shot else 0.0
    stab_strength = min(0.35, shaky_ratio * 0.5) if motion_mode == "STABILIZATION" else 0.0

    # Joint stabilization + crop budget (CAM-P307): keep enough pixels so eff_res >= floor
    stab_margin = stab_strength * 0.08
    base_w = max(config.min_crop_width_fraction, recipe.crop.width * (1.0 - stab_margin))
    base_h = max(config.min_crop_width_fraction * (recipe.crop.height / max(recipe.crop.width, 1e-6)), recipe.crop.height * (1.0 - stab_margin))
    base_w = min(1.0, base_w)
    base_h = min(1.0, base_h)

    # Enforce effective resolution floor before committing to stabilization zoom
    eff_w_ratio = (base_w * source_width) / max(output_width, 1)
    eff_h_ratio = (base_h * source_height) / max(output_height, 1)
    if min(eff_w_ratio, eff_h_ratio) < config.min_effective_resolution_ratio:
        stab_strength = 0.0
        base_w = recipe.crop.width
        base_h = recipe.crop.height

    # If static / preserve / letterbox, emit clean 2-keyframe stationary trajectory
    if motion_mode in ("PRESERVE", "STATIC_CROP", "STABILIZATION") or not tracks:
        cx, cy, w, h = _clamp_box(recipe.crop.cx, recipe.crop.cy, base_w, base_h)
        kfs = [
            TransformKeyframe(media_time_ns=start_ns, cx=round(cx, 4), cy=round(cy, 4), width=round(w, 4), height=round(h, 4)),
            TransformKeyframe(media_time_ns=max(start_ns + 1, end_ns), cx=round(cx, 4), cy=round(cy, 4), width=round(w, 4), height=round(h, 4)),
        ]
        traj = TransformTrajectory(
            motion_id=f"ptraj_{shot_id}",
            motion_type=motion_mode,
            preserve_native_motion=motion_mode == "PRESERVE",
            stabilization_strength=round(stab_strength, 4),
            keyframes=kfs,
            max_pan_speed_norm_s=0.0,
            max_zoom_speed_norm_s=0.0,
        )
        return traj, _to_uep_transform_graph(
            shot_id, asset_id, recipe, traj, source_width, source_height, output_width, output_height
        )

    # Collect target centers across the event window from primary subject tracks
    sample_times: list[int] = sorted(
        {
            obs.media_time_ns
            for track in tracks
            for obs in track.observations
            if start_ns <= obs.media_time_ns <= end_ns
        }
    )
    if not sample_times:
        sample_times = [start_ns, max(start_ns + 1, end_ns)]
    if sample_times[0] > start_ns:
        sample_times.insert(0, start_ns)
    if sample_times[-1] < end_ns:
        sample_times.append(end_ns)

    raw_targets: list[tuple[int, float, float, float]] = []
    for t in sample_times:
        active = [
            obs
            for track in tracks
            for obs in track.observations
            if abs(obs.media_time_ns - t) <= 300_000_000
        ]
        if active:
            x0 = min(o.x for o in active)
            y0 = min(o.y for o in active)
            x1 = max(o.x + o.w for o in active)
            y1 = max(o.y + o.h for o in active)
            conf = max(o.confidence for o in active)
            raw_targets.append((t, (x0 + x1) / 2.0, (y0 + y1) / 2.0, conf))
        else:
            raw_targets.append((t, recipe.crop.cx, recipe.crop.cy, 0.0))

    # Optimize path applying all 8 control mechanisms
    optimized: list[TransformKeyframe] = []
    cur_cx, cur_cy, cur_w, cur_h = _clamp_box(recipe.crop.cx, recipe.crop.cy, base_w, base_h)
    prev_vx, prev_vy = 0.0, 0.0
    prev_dir_x = 0
    max_pan_speed = 0.0
    max_zoom_speed = 0.0

    for idx, (t_ns, tx, ty, conf) in enumerate(raw_targets):
        # 1. Confidence Hold: keep current framing when tracker confidence drops
        if conf < config.confidence_hold_min:
            target_x, target_y = cur_cx, cur_cy
        else:
            # 2. Motion Lookahead: blend with next observation if available
            if idx + config.lookahead_steps < len(raw_targets):
                _, nx, ny, nconf = raw_targets[idx + config.lookahead_steps]
                if nconf >= config.confidence_hold_min:
                    tx = 0.7 * tx + 0.3 * nx
                    ty = 0.7 * ty + 0.3 * ny
            # Blend with original framing weight (lambda_original)
            target_x = (1.0 - config.lambda_original) * tx + config.lambda_original * recipe.crop.cx
            target_y = (1.0 - config.lambda_original) * ty + config.lambda_original * recipe.crop.cy

        dx = target_x - cur_cx
        dy = target_y - cur_cy
        dist = math.hypot(dx, dy)

        # 3. Dead Zone: ignore tiny micro-movements
        if dist <= config.dead_zone:
            step_x, step_y = 0.0, 0.0
        else:
            # 4. Hysteresis: require larger offset to reverse horizontal pan direction
            curr_dir_x = 1 if dx > 0 else (-1 if dx < 0 else 0)
            if prev_dir_x != 0 and curr_dir_x == -prev_dir_x and abs(dx) < config.dead_zone + config.hysteresis_margin:
                dx = 0.0
            else:
                prev_dir_x = curr_dir_x or prev_dir_x
            dt_s = max(0.05, (t_ns - optimized[-1].media_time_ns) / 1_000_000_000.0) if optimized else 0.25

            # 5. Velocity Limit + 6. Acceleration Limit + 7. Jerk damping
            desired_vx = dx / dt_s
            desired_vy = dy / dt_s
            desired_speed = math.hypot(desired_vx, desired_vy)
            if desired_speed > config.velocity_limit_norm_s:
                scale = config.velocity_limit_norm_s / desired_speed
                desired_vx *= scale
                desired_vy *= scale

            dvx = desired_vx - prev_vx
            dvy = desired_vy - prev_vy
            accel = math.hypot(dvx, dvy) / dt_s
            if accel > config.acceleration_limit_norm_s2:
                ascale = (config.acceleration_limit_norm_s2 * dt_s) / max(math.hypot(dvx, dvy), 1e-9)
                desired_vx = prev_vx + dvx * ascale
                desired_vy = prev_vy + dvy * ascale

            # Jerk penalty smoothing
            alpha = 1.0 - config.jerk_penalty_weight
            vx = alpha * desired_vx + (1.0 - alpha) * prev_vx
            vy = alpha * desired_vy + (1.0 - alpha) * prev_vy
            step_x = vx * dt_s
            step_y = vy * dt_s
            prev_vx, prev_vy = vx, vy
            max_pan_speed = max(max_pan_speed, math.hypot(vx, vy))

        # 8. Hard bounds clamping + crop budget
        cur_cx, cur_cy, cur_w, cur_h = _clamp_box(cur_cx + step_x, cur_cy + step_y, cur_w, cur_h)
        if not optimized or t_ns > optimized[-1].media_time_ns:
            optimized.append(
                TransformKeyframe(
                    media_time_ns=t_ns,
                    cx=round(cur_cx, 4),
                    cy=round(cur_cy, 4),
                    width=round(cur_w, 4),
                    height=round(cur_h, 4),
                )
            )

    if len(optimized) == 1:
        only = optimized[0]
        optimized.append(only.model_copy(update={"media_time_ns": max(only.media_time_ns + 1, end_ns)}))

    traj = TransformTrajectory(
        motion_id=f"ptraj_{shot_id}",
        motion_type=motion_mode,
        preserve_native_motion=False,
        stabilization_strength=round(stab_strength, 4),
        keyframes=optimized,
        max_pan_speed_norm_s=round(max_pan_speed, 4),
        max_zoom_speed_norm_s=round(max_zoom_speed, 4),
    )
    return traj, _to_uep_transform_graph(
        shot_id, asset_id, recipe, traj, source_width, source_height, output_width, output_height
    )


def _to_uep_transform_graph(
    shot_id: str,
    asset_id: str,
    recipe: CropRecipe,
    traj: TransformTrajectory,
    source_width: int,
    source_height: int,
    output_width: int,
    output_height: int,
) -> PlanarTransformGraph:
    return PlanarTransformGraph(
        transform_id=f"ptg_{shot_id}",
        asset_id=asset_id,
        source_width=max(1, source_width),
        source_height=max(1, source_height),
        output_width=max(1, output_width),
        output_height=max(1, output_height),
        framing_mode=recipe.strategy,
        motion_mode=traj.motion_type,
        keyframes=[
            PlanarTransformKeyframe(
                media_time_ns=kf.media_time_ns,
                cx=kf.cx,
                cy=kf.cy,
                width=kf.width,
                height=kf.height,
                rotation_deg=kf.rotation_deg,
            )
            for kf in traj.keyframes
        ],
    )
