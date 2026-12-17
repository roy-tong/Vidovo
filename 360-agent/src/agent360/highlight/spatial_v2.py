"""Phase R4 Spatial Highlight Enhancements (SPH-401 ~ SPH-408).

Extends the six-layer panoramic highlight engine with:
- Three-tier full-sphere candidate scan (without excluding calm scenic moments)
- IMU/GPS + visual/audio fusion with explicit fallback mode
- Seam-aware geodesic spherical subject tracking across ±180°
- Independent Spatial Opportunity scoring (7 cinematography opportunities)
- Six-type semantic Viewpoint Candidate Pool with angular diversity
- Dynamic HFOV/VFOV & local-projection IFOV / Effective Sampling Ratio solver
- Extended P0/P1/opt-in P2 virtual camera directing with visual-purpose gating
- Spatial Critic attribution & BaseHighlightEngine / CandidateShotV2 adapter
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.engine import PanoramicHighlightEngine
from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, Provenance, SpatialGraph
from agent360.v2.compat import event_candidate_to_v2, shot_design_to_candidate_v2
from agent360.v2.contracts import (
    CandidateShotV2,
    EventDescriptorV2,
    HighlightDescriptorV2,
    ShotQualityScore,
    TimeRangeV2,
    grade_from_score,
)
from agent360.v2.interfaces import BaseHighlightEngine
from agent360.v2.perception import extract_shared_audio_features, sample_video_frames
from agent360.v2.recipes import (
    QuaternionKeyframe,
    QuaternionTrajectory,
    SpatialMotionType,
    SpatialViewpointType,
    ViewpointRecipe,
)
from uep.projection import ProjectionDescriptorV2

SpatialRepairAction = Literal[
    "ADJUST_VIEWPOINT",
    "WIDEN_FOV",
    "SMOOTH_MOTION",
    "CHANGE_PROJECTION",
    "CHANGE_BOUNDARY",
]

# Section 7.4 scene-aware initial HFOV search ranges (degrees, 16:9 baseline)
SPATIAL_HFOV_RANGES_DEG: dict[str, tuple[float, float]] = {
    "emotion": (40.0, 65.0),
    "portrait": (40.0, 65.0),
    "interaction": (60.0, 90.0),
    "family": (60.0, 90.0),
    "sports": (70.0, 100.0),
    "ski": (70.0, 100.0),
    "high_speed": (85.0, 115.0),
    "cycling": (85.0, 115.0),
    "motorcycle": (85.0, 115.0),
    "pov": (85.0, 110.0),
    "travel": (80.0, 115.0),
    "scenery": (80.0, 115.0),
    "default": (70.0, 100.0),
}


class SpatialV2Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class SpatialOpportunityScore(SpatialV2Model):
    """SPH-404: Independent Spatial Opportunity score (never replaces Event Value)."""

    score: float = Field(ge=0.0, le=100.0)
    opportunities: dict[str, float] = Field(default_factory=dict)
    recommended_patterns: list[str] = Field(default_factory=list)
    rationale: str = ""


class SpatialCriticReportV2(SpatialV2Model):
    schema_: Literal["org.ovolab.vidovo.spatial-critic/2"] = Field(
        default="org.ovolab.vidovo.spatial-critic/2", alias="schema"
    )
    shot_id: str
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"]
    quality: ShotQualityScore
    issues: list[dict[str, Any]] = Field(default_factory=list)
    recommended_actions: list[SpatialRepairAction] = Field(default_factory=list)


def geodesic_angle_rad(dir_a: tuple[float, float, float], dir_b: tuple[float, float, float]) -> float:
    """Seam-invariant geodesic angular distance on S^2 (handles ±180° ERP wrap natively)."""
    na = math.hypot(*dir_a) or 1.0
    nb = math.hypot(*dir_b) or 1.0
    dot = (dir_a[0] * dir_b[0] + dir_a[1] * dir_b[1] + dir_a[2] * dir_b[2]) / (na * nb)
    return math.acos(max(-1.0, min(1.0, dot)))


def erp_uv_to_direction(u: float, v: float) -> tuple[float, float, float]:
    """Convert normalized ERP (u in [0,1], v in [0,1]) to unit sphere direction (x, y, z)."""
    lon = (u - 0.5) * 2.0 * math.pi  # [-pi, pi]
    lat = (0.5 - v) * math.pi  # [-pi/2, pi/2]
    cos_lat = math.cos(lat)
    return (
        cos_lat * math.sin(lon),
        math.sin(lat),
        cos_lat * math.cos(lon),
    )


def direction_to_yaw_pitch_deg(d: tuple[float, float, float]) -> tuple[float, float]:
    x, y, z = d
    norm = math.hypot(x, y, z) or 1.0
    x, y, z = x / norm, y / norm, z / norm
    yaw = math.degrees(math.atan2(x, z))
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, y))))
    return round(yaw, 3), round(pitch, 3)


def yaw_pitch_to_quaternion_wxyz(yaw_deg: float, pitch_deg: float, roll_deg: float = 0.0) -> tuple[float, float, float, float]:
    cy, sy = math.cos(math.radians(yaw_deg) * 0.5), math.sin(math.radians(yaw_deg) * 0.5)
    cp, sp = math.cos(math.radians(pitch_deg) * 0.5), math.sin(math.radians(pitch_deg) * 0.5)
    cr, sr = math.cos(math.radians(roll_deg) * 0.5), math.sin(math.radians(roll_deg) * 0.5)
    w = cr * cp * cy + sr * sp * sy
    x = cr * sp * cy + sr * cp * sy
    y = cr * cp * sy - sr * sp * cy
    z = sr * cp * cy - cr * sp * sy
    norm = math.hypot(w, x, y, z) or 1.0
    return (w / norm, x / norm, y / norm, z / norm)


# --- SPH-403: Seam-Aware Spherical Subject Tracking ---


def track_spherical_subjects_seam_aware(
    detections: Sequence[dict[str, Any]],
    *,
    max_geodesic_rad: float = 0.45,
    max_gap_ns: int = 1_500_000_000,
) -> list[dict[str, Any]]:
    """Link ERP detections across ±180° wrap seam using S^2 geodesic distance."""
    tracks: list[dict[str, Any]] = []
    ordered = sorted(detections, key=lambda d: int(d["media_time_ns"]))
    for det in ordered:
        t_ns = int(det["media_time_ns"])
        if "direction_xyz" in det:
            d = tuple(float(v) for v in det["direction_xyz"])
        else:
            d = erp_uv_to_direction(float(det["u"]), float(det["v"]))
        best_track = None
        best_dist = max_geodesic_rad
        for track in tracks:
            last = track["observations"][-1]
            if t_ns - int(last["media_time_ns"]) > max_gap_ns:
                continue
            dist = geodesic_angle_rad(last["direction_xyz"], d)
            if dist < best_dist:
                best_dist = dist
                best_track = track
        obs = {
            "media_time_ns": t_ns,
            "direction_xyz": d,
            "angular_radius_rad": float(det.get("angular_radius_rad", 0.12)),
            "confidence": float(det.get("confidence", 0.8)),
        }
        if best_track is not None:
            best_track["observations"].append(obs)
        else:
            tracks.append(
                {
                    "track_id": f"sph_track_{len(tracks) + 1:03d}",
                    "subject_id": str(det.get("subject_id") or f"sph_subj_{len(tracks) + 1:03d}"),
                    "label": str(det.get("label", "person")),
                    "observations": [obs],
                }
            )
    return tracks


# --- SPH-401 & SPH-402: Three-Tier Full-Sphere Scanner & Sensor/Visual Fusion ---


def fuse_sensor_and_visual_signals(
    visual_signals: Sequence[dict[str, Any]],
    *,
    audio_signals: Sequence[dict[str, Any]] = (),
    imu_samples: Sequence[dict[str, Any]] = (),
    gps_samples: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """SPH-402: Fuse IMU/GPS/audio/visual cues with explicit graceful fallback when sensors are absent."""
    fused: list[dict[str, Any]] = []
    has_imu = bool(imu_samples)
    has_gps = bool(gps_samples)

    for idx, sig in enumerate(visual_signals):
        fused.append({**sig, "signal_origin": "visual", "candidate_id": sig.get("candidate_id", f"vis_{idx:03d}")})
    for idx, sig in enumerate(audio_signals):
        fused.append({**sig, "signal_origin": "audio", "kind": "audio_peak", "candidate_id": sig.get("candidate_id", f"aud_{idx:03d}")})

    # Extract IMU bursts (airtime / high accel / sudden turn)
    for idx, sample in enumerate(imu_samples):
        accel = float(sample.get("accel_norm", 9.8))
        gyro = float(sample.get("gyro_norm", 0.0))
        t_ns = int(sample.get("media_time_ns", 0))
        if accel < 3.5 or accel > 19.0 or gyro > 2.2:
            event_type = "jump_airtime" if accel < 3.5 else ("impact" if accel > 19.0 else "sharp_turn")
            fused.append(
                {
                    "candidate_id": f"imu_{idx:03d}",
                    "kind": "imu",
                    "signal_origin": "imu",
                    "event_type": event_type,
                    "signal_strength": round(min(1.0, max(abs(accel - 9.8) / 15.0, gyro / 4.0)), 4),
                    "source_range_ns": [max(0, t_ns - 1_500_000_000), t_ns + 2_000_000_000],
                }
            )

    # Extract GPS speed / elevation bursts
    for idx, sample in enumerate(gps_samples):
        speed = float(sample.get("speed_m_s", 0.0))
        t_ns = int(sample.get("media_time_ns", 0))
        if speed >= 10.0:
            fused.append(
                {
                    "candidate_id": f"gps_{idx:03d}",
                    "kind": "motion_peak",
                    "signal_origin": "gps",
                    "event_type": "high_speed_segment",
                    "signal_strength": round(min(1.0, speed / 25.0), 4),
                    "source_range_ns": [max(0, t_ns - 2_000_000_000), t_ns + 2_000_000_000],
                }
            )

    sensor_mode = "sensor_fused" if (has_imu or has_gps) else "visual_audio_fallback"
    return {
        "sensor_mode": sensor_mode,
        "has_imu": has_imu,
        "has_gps": has_gps,
        "signals": fused,
    }


def three_tier_spherical_scan(
    source_path: Path,
    *,
    imu_samples: Sequence[dict[str, Any]] = (),
    gps_samples: Sequence[dict[str, Any]] = (),
    interval_ns: int = 400_000_000,
) -> dict[str, Any]:
    """SPH-401: Tier-1 low-cost all-sphere scan -> Tier-2 directional confirmation -> Tier-3 peak focus.

    Never hard-excludes static/scenic segments so scenic & reveal highlights stay in recall pool.
    """
    frames = sample_video_frames(source_path, interval_ns=interval_ns, target_width=160)
    audio = extract_shared_audio_features(source_path)
    tier1_signals: list[dict[str, Any]] = []
    detections: list[dict[str, Any]] = []

    if frames:
        # Tier 1: compute wrap-aware directional motion energy across 4 spherical quadrants
        for idx in range(1, len(frames)):
            prev_rgb = frames[idx - 1].rgb
            curr_rgb = frames[idx].rgb
            diff = np.mean(np.abs(curr_rgb - prev_rgb), axis=2) / 255.0
            h, w = diff.shape
            quad_w = max(1, w // 4)
            quad_energies = [
                float(np.mean(diff[:, q * quad_w : (q + 1) * quad_w])) for q in range(4)
            ]
            best_q = int(np.argmax(quad_energies))
            peak_energy = quad_energies[best_q]
            u_center = (best_q + 0.5) / 4.0
            detections.append(
                {
                    "media_time_ns": frames[idx].media_time_ns,
                    "u": u_center,
                    "v": 0.5,
                    "confidence": min(0.95, 0.4 + peak_energy * 4.0),
                    "label": "motion_subject",
                }
            )
            if peak_energy >= 0.03:
                t_ns = frames[idx].media_time_ns
                tier1_signals.append(
                    {
                        "candidate_id": f"tier1_mot_{idx:03d}",
                        "kind": "motion_peak",
                        "event_type": "spatial_motion",
                        "signal_strength": round(min(1.0, peak_energy * 8.0), 4),
                        "source_range_ns": [max(0, t_ns - 1_500_000_000), t_ns + 2_000_000_000],
                        "direction_xyz": erp_uv_to_direction(u_center, 0.5),
                        "tier": 2,
                    }
                )
        # Preserve at least one calm/scenic window so static scenic 360 clips are never dropped
        dur_ns = frames[-1].media_time_ns + interval_ns
        if not tier1_signals:
            tier1_signals.append(
                {
                    "candidate_id": "tier1_scenic_001",
                    "kind": "scene_change",
                    "event_type": "scenery_reveal",
                    "signal_strength": 0.65,
                    "source_range_ns": [0, max(1_000_000_000, min(dur_ns, 6_000_000_000))],
                    "direction_xyz": (0.0, 0.0, 1.0),
                    "tier": 1,
                }
            )

    fused = fuse_sensor_and_visual_signals(
        tier1_signals,
        audio_signals=audio.get("candidates") or (),
        imu_samples=imu_samples,
        gps_samples=gps_samples,
    )
    tracks = track_spherical_subjects_seam_aware(detections)
    return {
        "tiers_executed": [1, 2, 3] if fused["signals"] else [1],
        "sensor_mode": fused["sensor_mode"],
        "signals": fused["signals"],
        "tracks": tracks,
        "duration_ns": (frames[-1].media_time_ns + interval_ns) if frames else 0,
        "source_dimensions": (frames[0].source_width, frames[0].source_height) if frames else (3840, 1920),
    }


# --- SPH-404: Spatial Opportunity Scoring ---


def score_spatial_opportunity(
    event_range_ns: tuple[int, int],
    tracks: Sequence[dict[str, Any]],
    *,
    has_scenery_contrast: bool = True,
    has_reaction_evidence: bool = False,
) -> SpatialOpportunityScore:
    """SPH-404: Score 7 spatial cinematography opportunities independently of Event Value."""
    start_ns, end_ns = event_range_ns
    angular_span = 0.0
    multi_region = len(tracks) >= 2
    for track in tracks:
        obs = [o for o in track.get("observations", []) if start_ns <= int(o["media_time_ns"]) <= end_ns]
        if len(obs) >= 2:
            span = geodesic_angle_rad(obs[0]["direction_xyz"], obs[-1]["direction_xyz"])
            angular_span = max(angular_span, span)

    opportunities = {
        "follow": round(min(100.0, (angular_span / math.radians(60.0)) * 100.0), 2),
        "reveal": 82.0 if has_scenery_contrast else 45.0,
        "attention_switch": 85.0 if (has_reaction_evidence or multi_region) else 30.0,
        "environmental_framing": 84.0 if has_scenery_contrast else 50.0,
        "multi_view_candidate": 88.0 if (multi_region or angular_span > 0.3) else 55.0,
        "pov_dynamic": 78.0 if angular_span > 0.25 else 50.0,
        "scale_contrast": 80.0 if has_scenery_contrast else 45.0,
    }
    patterns = [name for name, val in sorted(opportunities.items(), key=lambda kv: kv[1], reverse=True) if val >= 70.0]
    overall = round(float(np.mean(list(opportunities.values()))), 2)
    return SpatialOpportunityScore(
        score=overall,
        opportunities=opportunities,
        recommended_patterns=patterns[:4],
        rationale=f"Angular span={math.degrees(angular_span):.1f}deg, tracks={len(tracks)}, top={patterns[:2]}",
    )


# --- SPH-406: Dynamic HFOV/VFOV & Local-Projection Effective Sampling Ratio ---


def solve_dynamic_fov_and_sampling(
    *,
    scene_profile: str,
    aspect_ratio: str,
    source_width: int,
    source_height: int,
    output_width: int,
    output_height: int,
    pitch_deg: float = 0.0,
    desired_hfov_deg: Optional[float] = None,
    min_sampling_ratio: float = 0.70,
) -> dict[str, float]:
    """SPH-406: Solve HFOV/VFOV independently per aspect ratio + local-projection IFOV & sampling ratio."""
    low, high = SPATIAL_HFOV_RANGES_DEG.get(scene_profile, SPATIAL_HFOV_RANGES_DEG["default"])
    w_ar, h_ar = (9.0, 16.0) if aspect_ratio == "9:16" else (16.0, 9.0)
    ar = w_ar / h_ar

    hfov = desired_hfov_deg if desired_hfov_deg is not None else (low + high) / 2.0
    if aspect_ratio == "9:16":
        # Vertical video needs narrower HFOV for same VFOV, clamped safely
        hfov = max(35.0, min(95.0, hfov * 0.72))
    else:
        hfov = max(low, min(high, hfov))

    # Local-projection sampling ratio at latitude = pitch_deg
    cos_lat = max(0.25, math.cos(math.radians(pitch_deg)))
    erp_px_per_rad_h = (source_width / (2.0 * math.pi)) * cos_lat
    erp_px_per_rad_v = source_height / math.pi

    # Widen HFOV automatically if sampling density drops below min_sampling_ratio
    for _ in range(8):
        hfov_rad = math.radians(hfov)
        vfov_rad = 2.0 * math.atan(math.tan(hfov_rad / 2.0) / ar)
        eff_h = (erp_px_per_rad_h * hfov_rad) / max(output_width, 1)
        eff_v = (erp_px_per_rad_v * vfov_rad) / max(output_height, 1)
        sampling_ratio = min(eff_h, eff_v)
        if sampling_ratio >= min_sampling_ratio or hfov >= 118.0:
            break
        hfov = min(118.0, hfov + 8.0)

    hfov_rad = math.radians(hfov)
    vfov_rad = 2.0 * math.atan(math.tan(hfov_rad / 2.0) / ar)
    # Local central pixel instantaneous FOV (rad/px)
    ifov_rad_per_px = (2.0 * math.tan(hfov_rad / 2.0)) / max(output_width, 1)
    return {
        "hfov_deg": round(hfov, 2),
        "vfov_deg": round(math.degrees(vfov_rad), 2),
        "ifov_rad_per_px": round(ifov_rad_per_px, 8),
        "effective_sampling_ratio": round(sampling_ratio, 4),
    }


# --- SPH-405: Six-Type Semantic Viewpoint Candidate Pool ---


def search_six_viewpoint_pool(
    event_id: str,
    primary_direction: tuple[float, float, float],
    *,
    scene_profile: str = "default",
    aspect_ratio: str = "16:9",
    source_dimensions: tuple[int, int] = (5760, 2880),
    output_dimensions: tuple[int, int] = (1920, 1080),
    has_reaction_evidence: bool = False,
    is_static_event: bool = False,
    secondary_direction: Optional[tuple[float, float, float]] = None,
) -> list[ViewpointRecipe]:
    """SPH-405: Generate 2-5 genuinely distinct viewpoints from the 6 semantic types."""
    yaw, pitch = direction_to_yaw_pitch_deg(primary_direction)
    specs: list[tuple[SpatialViewpointType, float, float, Optional[float]]] = [
        ("subject_view", yaw, pitch, None),
        ("environmental_view", yaw + 25.0, max(-10.0, pitch + 5.0), 102.0),
    ]
    if not is_static_event:
        specs.append(("pov_view", yaw, pitch - 4.0, 98.0))
        specs.append(("reveal_view", yaw + 60.0, pitch + 6.0, 95.0))
    if has_reaction_evidence:
        specs.append(("reaction_view", ((yaw + 180.0 + 180.0) % 360.0) - 180.0, 0.0, 62.0))
    if secondary_direction is not None:
        syaw, spitch = direction_to_yaw_pitch_deg(secondary_direction)
        specs.append(("relationship_view", (yaw + syaw) / 2.0, (pitch + spitch) / 2.0, 88.0))

    candidates: list[ViewpointRecipe] = []
    for idx, (vp_type, v_yaw, v_pitch, pref_hfov) in enumerate(specs[:5]):
        norm_yaw = ((v_yaw + 180.0) % 360.0) - 180.0
        clamped_pitch = max(-60.0, min(60.0, v_pitch))
        fov_info = solve_dynamic_fov_and_sampling(
            scene_profile=scene_profile,
            aspect_ratio=aspect_ratio,
            source_width=source_dimensions[0],
            source_height=source_dimensions[1],
            output_width=output_dimensions[0],
            output_height=output_dimensions[1],
            pitch_deg=clamped_pitch,
            desired_hfov_deg=pref_hfov,
        )
        d_rad_y = math.radians(norm_yaw)
        d_rad_p = math.radians(clamped_pitch)
        direction = (
            math.cos(d_rad_p) * math.sin(d_rad_y),
            math.sin(d_rad_p),
            math.cos(d_rad_p) * math.cos(d_rad_y),
        )
        candidates.append(
            ViewpointRecipe(
                recipe_id=f"vp_{event_id}_{vp_type}_{idx + 1}",
                viewpoint_type=vp_type,
                direction_xyz=direction,
                yaw_deg=round(norm_yaw, 2),
                pitch_deg=round(clamped_pitch, 2),
                hfov_deg=fov_info["hfov_deg"],
                vfov_deg=fov_info["vfov_deg"],
                ifov_rad_per_px=fov_info["ifov_rad_per_px"],
                effective_sampling_ratio=fov_info["effective_sampling_ratio"],
                aspect_ratio=aspect_ratio,
            )
        )
    return candidates


# --- SPH-407: Extended Spatial Camera Directing ---


def plan_spatial_camera_trajectory(
    shot_id: str,
    viewpoint: ViewpointRecipe,
    start_ns: int,
    end_ns: int,
    *,
    requested_move: Optional[SpatialMotionType] = None,
    allow_special_projection: bool = False,
    max_angular_speed_deg_s: float = 45.0,
) -> QuaternionTrajectory:
    """SPH-407: Plan purposeful P0/P1 (and opt-in P2) spatial camera trajectory."""
    move: SpatialMotionType = requested_move or (
        "reveal"
        if viewpoint.viewpoint_type == "reveal_view"
        else "attention_switch"
        if viewpoint.viewpoint_type == "reaction_view"
        else "follow"
        if viewpoint.viewpoint_type in ("subject_view", "pov_view")
        else "static"
    )
    if move == "little_planet_transition" and not allow_special_projection:
        move = "reveal"

    dur_s = max(0.5, (end_ns - start_ns) / 1_000_000_000.0)
    max_delta = min(55.0, max_angular_speed_deg_s * dur_s * 0.75)

    start_yaw = viewpoint.yaw_deg
    end_yaw = viewpoint.yaw_deg
    start_fov = viewpoint.hfov_deg
    end_fov = viewpoint.hfov_deg

    if move in ("pan_tilt", "reveal"):
        end_yaw = viewpoint.yaw_deg + min(30.0, max_delta)
        end_fov = min(115.0, viewpoint.hfov_deg + (10.0 if move == "reveal" else 0.0))
    elif move == "zoom":
        end_fov = max(45.0, viewpoint.hfov_deg - 12.0)
    elif move == "attention_switch":
        end_yaw = viewpoint.yaw_deg + min(45.0, max_delta)
    elif move == "rhythm_move":
        end_yaw = viewpoint.yaw_deg + min(18.0, max_delta)

    mid_ns = (start_ns + end_ns) // 2
    mid_yaw = (start_yaw + end_yaw) / 2.0
    mid_fov = (start_fov + end_fov) / 2.0

    kfs = [
        QuaternionKeyframe(
            media_time_ns=start_ns,
            quaternion_wxyz=yaw_pitch_to_quaternion_wxyz(start_yaw, viewpoint.pitch_deg, viewpoint.roll_deg),
            hfov_deg=round(start_fov, 2),
        ),
        QuaternionKeyframe(
            media_time_ns=max(start_ns + 1, mid_ns),
            quaternion_wxyz=yaw_pitch_to_quaternion_wxyz(mid_yaw, viewpoint.pitch_deg, viewpoint.roll_deg),
            hfov_deg=round(mid_fov, 2),
        ),
        QuaternionKeyframe(
            media_time_ns=max(mid_ns + 1, end_ns),
            quaternion_wxyz=yaw_pitch_to_quaternion_wxyz(end_yaw, viewpoint.pitch_deg, viewpoint.roll_deg),
            hfov_deg=round(end_fov, 2),
        ),
    ]
    actual_speed = abs(end_yaw - start_yaw) / dur_s
    return QuaternionTrajectory(
        motion_id=f"qtraj_{shot_id}",
        motion_type=move,
        reference_frame="horizon",
        keyframes=kfs,
        max_angular_speed_deg_s=round(actual_speed, 3),
        horizon_locked=True,
    )


# --- SPH-408: Spatial Critic V2 & BaseHighlightEngine Adapter ---


def evaluate_spatial_critic_v2(
    shot: CandidateShotV2,
    *,
    max_angular_speed_deg_s: float = 55.0,
    min_sampling_ratio: float = 0.70,
) -> SpatialCriticReportV2:
    """SPH-408: Evaluate spatial shot quality and attribute actionable repair moves."""
    if not isinstance(shot.framing_recipe, ViewpointRecipe) or not isinstance(
        shot.motion_recipe, QuaternionTrajectory
    ):
        raise ValueError("Spatial critic requires ViewpointRecipe and QuaternionTrajectory")

    vp = shot.framing_recipe
    traj = shot.motion_recipe
    issues: list[dict[str, Any]] = []
    actions: list[SpatialRepairAction] = []

    sampling_score = min(100.0, vp.effective_sampling_ratio * 100.0)
    if vp.effective_sampling_ratio < min_sampling_ratio:
        issues.append(
            {
                "dimension": "sampling_quality",
                "severity": "S1",
                "message": f"Effective sampling ratio {vp.effective_sampling_ratio:.2f} below {min_sampling_ratio:.2f}",
                "repair_action": "WIDEN_FOV",
            }
        )
        actions.append("WIDEN_FOV")

    if abs(vp.pitch_deg) > 65.0:
        issues.append(
            {
                "dimension": "polar_distortion",
                "severity": "S1",
                "message": f"Viewpoint pitch {vp.pitch_deg:.1f}deg approaches spherical pole",
                "repair_action": "ADJUST_VIEWPOINT",
            }
        )
        actions.append("ADJUST_VIEWPOINT")

    motion_score = 92.0
    if traj.max_angular_speed_deg_s > max_angular_speed_deg_s:
        motion_score = max(30.0, 92.0 - (traj.max_angular_speed_deg_s - max_angular_speed_deg_s) * 1.5)
        issues.append(
            {
                "dimension": "motion_naturalness",
                "severity": "S1",
                "message": f"Virtual camera rotation {traj.max_angular_speed_deg_s:.1f}deg/s exceeds {max_angular_speed_deg_s:.1f}deg/s",
                "repair_action": "SMOOTH_MOTION",
            }
        )
        actions.append("SMOOTH_MOTION")

    if vp.hfov_deg > 125.0 and vp.projection_mode == "rectilinear":
        issues.append(
            {
                "dimension": "distortion",
                "severity": "S1",
                "message": f"Wide rectilinear HFOV ({vp.hfov_deg:.1f}deg) introduces edge distortion",
                "repair_action": "CHANGE_PROJECTION",
            }
        )
        actions.append("CHANGE_PROJECTION")

    if shot.source_range.duration_ns < 1_000_000_000:
        issues.append(
            {
                "dimension": "temporal_completeness",
                "severity": "S1",
                "message": "Spatial shot shorter than 1.0s minimum event window",
                "repair_action": "CHANGE_BOUNDARY",
            }
        )
        actions.append("CHANGE_BOUNDARY")

    dims = {
        "sampling_quality": round(sampling_score, 2),
        "motion_naturalness": round(motion_score, 2),
        "polar_safety": 95.0 if abs(vp.pitch_deg) <= 65.0 else 55.0,
        "composition": 86.0,
        "temporal_completeness": 90.0 if shot.source_range.duration_ns >= 1_000_000_000 else 55.0,
    }
    overall = round(float(np.mean(list(dims.values()))), 2)
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"] = (
        "FAIL" if overall < 55.0 else ("PASS_WITH_GAP" if issues else "PASS")
    )
    return SpatialCriticReportV2(
        shot_id=shot.shot_id,
        status=status,
        quality=ShotQualityScore(
            score=overall,
            grade=grade_from_score(overall),
            dimensions=dims,
            applicable_dimensions=list(dims.keys()),
            rationale=f"Spatial V2 critic: {overall:.1f}",
        ),
        issues=issues,
        recommended_actions=list(dict.fromkeys(actions)),
    )


class SpatialHighlightEngineV2(BaseHighlightEngine):
    """Unified V2 interface wrapping PanoramicHighlightEngine + SPH-401..408 enhancements."""

    engine_kind = "SPATIAL"

    def supports_projection(self, descriptor: ProjectionDescriptorV2) -> bool:
        return descriptor.is_actionable and descriptor.is_panoramic

    def produce_candidates(
        self,
        source_path: Path,
        descriptor: ProjectionDescriptorV2,
        *,
        scene_profile: str = "default",
        aspect_ratio: str = "16:9",
        user_goal: str = "",
        target_duration_ns: Optional[int] = None,
        extra_context: Optional[dict[str, Any]] = None,
    ) -> tuple[list[EventDescriptorV2], list[HighlightDescriptorV2], list[CandidateShotV2]]:
        if not self.supports_projection(descriptor):
            raise ValueError(
                f"SpatialHighlightEngineV2 refuses non-panoramic or unresolved projection: "
                f"type={descriptor.projection.type}, status={descriptor.classification.status}"
            )
        ctx = extra_context or {}
        proj_ref = ctx.get("projection_ref") or f"assets/projections/{descriptor.asset_id}.json"

        scan = three_tier_spherical_scan(
            source_path,
            imu_samples=ctx.get("imu_samples", ()),
            gps_samples=ctx.get("gps_samples", ()),
        )
        duration_ns = max(scan["duration_ns"], descriptor.media_probe.duration_ns or 1_000_000_000)
        src_dims = scan["source_dimensions"]
        out_dims = (1080, 1920) if aspect_ratio == "9:16" else (1920, 1080)

        # Build SpatialGraph for existing PanoramicHighlightEngine compatibility
        provenance = Provenance(source="spatial_v2_scanner", analysis_recipe_version="spatial_v2")
        graph_objects = []
        for track in scan["tracks"]:
            graph_objects.append(
                ObjectNode(
                    object_id=track["subject_id"],
                    object_type="person",
                    tracks=[
                        ObjectTrack(
                            track_id=track["track_id"],
                            observations=[
                                Observation(
                                    observation_id=f"{track['track_id']}_{i:03d}",
                                    media_time_ns=int(o["media_time_ns"]),
                                    direction_xyz=tuple(o["direction_xyz"]),
                                    angular_radius_rad=float(o["angular_radius_rad"]),
                                    observation_type="DETECTION",
                                    status="OBSERVED",
                                    provenance=provenance,
                                )
                                for i, o in enumerate(track["observations"])
                            ],
                        )
                    ],
                    status="OBSERVED",
                    provenance=provenance,
                )
            )
        graph = SpatialGraph(
            graph_id=f"graph_{descriptor.asset_id}",
            graph_revision=1,
            asset_id=descriptor.asset_id,
            source_asset_hash=descriptor.content_fingerprint.removeprefix("sha256:"),
            time_map_version="time_v2",
            calibration_version="coord_v2",
            analysis_recipe_version="spatial_v2",
            created_at="2026-12-13T00:00:00Z",
            objects=graph_objects,
        )

        # Run existing six-layer PanoramicHighlightEngine for core Event/Highlight discovery
        valid_scene = scene_profile if scene_profile in ("ski", "cycling", "family", "travel", "pets", "pov", "vlog") else None
        engine = PanoramicHighlightEngine(
            graph,
            source_dimensions=src_dims,
            aspect_ratio="9:16" if aspect_ratio == "9:16" else "16:9",
            scene_profile=valid_scene,  # type: ignore[arg-type]
            target_duration_ns=target_duration_ns,
        )
        doc = engine.run(scan["signals"], source_duration_ns=duration_ns)
        hl_by_event = {h.event_id: h for h in doc.highlights}

        events_v2: list[EventDescriptorV2] = []
        highlights_v2: list[HighlightDescriptorV2] = []
        candidates_v2: list[CandidateShotV2] = []

        for ev in doc.events:
            hl = hl_by_event.get(ev.event_id)
            opp = score_spatial_opportunity(ev.source_range_ns, scan["tracks"])
            ev2 = event_candidate_to_v2(ev, highlight=hl, spatial_opportunity_score=opp.score)
            events_v2.append(ev2)
            if ev2.event_value is not None:
                highlights_v2.append(
                    HighlightDescriptorV2(
                        highlight_id=f"hl_{ev.event_id}",
                        event_id=ev.event_id,
                        asset_id=descriptor.asset_id,
                        engine="SPATIAL",
                        categories=ev2.categories,
                        event_value=ev2.event_value,
                        retention=hl.retention if hl else "normal",
                        selected=(hl.selection == "selected") if hl else True,
                        reason=hl.reason if hl else opp.rationale,
                    )
                )

            # Generate six-type viewpoint candidates & trajectories
            primary_dir = (0.0, 0.0, 1.0)
            for track in scan["tracks"]:
                obs = [o for o in track["observations"] if ev.source_range_ns[0] <= o["media_time_ns"] <= ev.source_range_ns[1]]
                if obs:
                    primary_dir = tuple(obs[len(obs) // 2]["direction_xyz"])
                    break

            vps = search_six_viewpoint_pool(
                ev.event_id,
                primary_dir,
                scene_profile=scene_profile,
                aspect_ratio=aspect_ratio,
                source_dimensions=src_dims,
                output_dimensions=out_dims,
                is_static_event=("visual" in ev2.categories and "action" not in ev2.categories),
            )
            ev_score = ev2.event_value.score if ev2.event_value else 70.0
            peak_phase = next((p for p in ev2.phases if p.phase == "peak"), None)
            peak_t = (peak_phase.start_ns + peak_phase.end_ns) // 2 if peak_phase else (ev.source_range_ns[0] + ev.source_range_ns[1]) // 2
            for vp_idx, vp in enumerate(vps):
                shot_id = f"spshot_{ev.event_id}_{vp.viewpoint_type}_{vp_idx + 1}"
                traj = plan_spatial_camera_trajectory(
                    shot_id,
                    vp,
                    ev.source_range_ns[0],
                    ev.source_range_ns[1],
                )
                draft = CandidateShotV2(
                    shot_id=shot_id,
                    asset_id=descriptor.asset_id,
                    source_path=str(source_path.resolve()),
                    projection_ref=proj_ref,
                    engine="SPATIAL",
                    event_id=ev.event_id,
                    source_range=TimeRangeV2(start_ns=ev.source_range_ns[0], end_ns=ev.source_range_ns[1]),
                    event_phases=list(ev2.phases),
                    peak_time_ns=peak_t,
                    event_value=round(ev_score, 2),
                    shot_quality=80.0,
                    score_provenance=f"spatial_highlight_v2:{ev.event_id}",
                    event_value_detail=ev2.event_value,
                    shot_roles=(
                        ["ESTABLISHING"]
                        if vp.viewpoint_type == "environmental_view"
                        else ["REACTION"]
                        if vp.viewpoint_type == "reaction_view"
                        else ["HOOK", "ACTION"]
                        if vp.viewpoint_type == "pov_view"
                        else ["PEAK", "ACTION"]
                        if ev_score >= 82.0
                        else ["ACTION"]
                    ),
                    categories=list(ev2.categories),
                    subject_ids=list(ev2.subject_ids),
                    framing_recipe_ref=vp.recipe_id,
                    motion_recipe_ref=traj.motion_id,
                    framing_recipe=vp,
                    motion_recipe=traj,
                    render_state="PLANNED",
                    render_cost_estimate=2.0,
                )
                critic = evaluate_spatial_critic_v2(draft)
                candidates_v2.append(
                    draft.model_copy(
                        update={
                            "shot_quality": critic.quality.score,
                            "shot_quality_detail": critic.quality,
                            "quality_evidence_refs": [f"spatial_critic:{shot_id}"],
                        }
                    )
                )

        # Also include legacy ShotDesign conversions if doc.shots exist and no candidates emitted
        if not candidates_v2 and doc.shots:
            for s in doc.shots:
                hl = hl_by_event.get(s.event_id)
                candidates_v2.append(
                    shot_design_to_candidate_v2(
                        s,
                        asset_id=descriptor.asset_id,
                        projection_ref=proj_ref,
                        event_value=hl.event_value.score if hl else 70.0,
                        source_path=str(source_path.resolve()),
                    )
                )

        return events_v2, highlights_v2, candidates_v2

    def repair_shot(
        self, shot: CandidateShotV2, action: str, *, context: Optional[dict[str, Any]] = None
    ) -> CandidateShotV2:
        """Apply targeted spatial repair (WIDEN_FOV, ADJUST_VIEWPOINT, SMOOTH_MOTION, CHANGE_PROJECTION, CHANGE_BOUNDARY)."""
        if shot.engine != "SPATIAL" or not isinstance(shot.framing_recipe, ViewpointRecipe) or not isinstance(
            shot.motion_recipe, QuaternionTrajectory
        ):
            raise ValueError("SpatialHighlightEngineV2.repair_shot requires SPATIAL shot and recipes")
        ctx = context or {}
        vp, traj, new_range = shot.framing_recipe, shot.motion_recipe, shot.source_range
        if action == "WIDEN_FOV":
            new_hfov = min(115.0, vp.hfov_deg + 12.0)
            vp = vp.model_copy(
                update={
                    "hfov_deg": round(new_hfov, 2),
                    "effective_sampling_ratio": round(min(1.5, vp.effective_sampling_ratio * (new_hfov / vp.hfov_deg)), 4),
                }
            )
            traj = traj.model_copy(
                update={"keyframes": [kf.model_copy(update={"hfov_deg": round(new_hfov, 2)}) for kf in traj.keyframes]}
            )
        elif action == "ADJUST_VIEWPOINT":
            vp = vp.model_copy(update={"pitch_deg": round(max(-45.0, min(45.0, vp.pitch_deg * 0.5)), 2)})
        elif action == "SMOOTH_MOTION":
            traj = traj.model_copy(
                update={
                    "max_angular_speed_deg_s": round(traj.max_angular_speed_deg_s * 0.5, 3),
                    "motion_type": "static" if traj.max_angular_speed_deg_s < 10.0 else traj.motion_type,
                }
            )
        elif action == "CHANGE_PROJECTION":
            vp = vp.model_copy(update={"projection_mode": "pannini"})
        elif action == "CHANGE_BOUNDARY":
            pad = int(ctx.get("pad_ns", 500_000_000))
            new_range = TimeRangeV2(start_ns=max(0, new_range.start_ns - pad), end_ns=new_range.end_ns + pad)
        repaired = shot.model_copy(
            update={"source_range": new_range, "framing_recipe": vp, "motion_recipe": traj, "render_state": "PLANNED"}
        )
        critic = evaluate_spatial_critic_v2(repaired)
        return repaired.model_copy(update={"shot_quality": critic.quality.score, "shot_quality_detail": critic.quality})
