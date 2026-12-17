"""CAM-002: Joint Dynamic FOV, Composition, Visibility & Sampling Quality Optimizer.

Optimizes virtual camera ``(yaw_deg, pitch_deg, hfov_deg)`` per aspect ratio under simultaneous
constraints:
1. Effective ERP sampling ratio >= ``min_sampling_ratio``
2. Rectilinear edge-distortion limit (``hfov_deg <= max_rectilinear_hfov``)
3. True rectangular frustum subject visibility & coverage (FIX-005 projection)
4. Compositional lead-room in motion direction without edge clipping!
"""

from __future__ import annotations

import math
from typing import Any, Optional, Sequence

from agent360.highlight.quality_metrics import project_direction_to_viewport
from agent360.highlight.spatial_v2 import direction_to_yaw_pitch_deg, solve_dynamic_fov_and_sampling


NADIR_SAFE_MIN_PITCH_DEG = -42.0


def optimize_fov_and_framing(
    subject_observations: Sequence[dict[str, Any]],
    *,
    aspect_ratio: str = "16:9",
    scene_profile: str = "default",
    source_dimensions: tuple[int, int] = (5760, 2880),
    output_dimensions: tuple[int, int] = (1920, 1080),
    desired_hfov_deg: float = 82.0,
    min_sampling_ratio: float = 0.72,
    max_rectilinear_hfov: float = 112.0,
    target_coverage: float = 0.95,
    lead_room_deg: float = 0.0,
    subject_is_human: bool = False,
    allow_nadir: bool = False,
) -> dict[str, Any]:
    """CAM-002 (v1.19 upgraded): Jointly optimize framing angle and FOV for clarity, visibility,
    composition, and wide-angle (>90 deg) human edge-distortion protection.
    """
    if not subject_observations:
        fov = solve_dynamic_fov_and_sampling(
            scene_profile=scene_profile,
            aspect_ratio=aspect_ratio,
            source_width=source_dimensions[0],
            source_height=source_dimensions[1],
            output_width=output_dimensions[0],
            output_height=output_dimensions[1],
            desired_hfov_deg=desired_hfov_deg,
            min_sampling_ratio=min_sampling_ratio,
        )
        return {
            "yaw_deg": 0.0,
            "pitch_deg": 0.0,
            "hfov_deg": min(max_rectilinear_hfov, fov["hfov_deg"]),
            "vfov_deg": fov["vfov_deg"],
            "effective_sampling_ratio": fov["effective_sampling_ratio"],
            "mean_subject_coverage": None,
            "min_subject_coverage": None,
            "wide_face_centered": False,
            "edge_distortion_risk": False,
            "constraints_satisfied": True,
            "status": "NO_SUBJECT_OBSERVATIONS",
        }

    # Compute spherical centroid direction of observations
    sx = sy = sz = 0.0
    for ob in subject_observations:
        d = ob.get("direction_xyz")
        if d and len(d) == 3:
            sx += float(d[0])
            sy += float(d[1])
            sz += float(d[2])
        else:
            yr = math.radians(float(ob.get("yaw_deg", 0.0)))
            pr = math.radians(float(ob.get("pitch_deg", 0.0)))
            sx += math.cos(pr) * math.sin(yr)
            sy += math.sin(pr)
            sz += math.cos(pr) * math.cos(yr)
    mag = math.hypot(sx, sy, sz) or 1.0
    centroid = (sx / mag, sy / mag, sz / mag)
    base_yaw, base_pitch = direction_to_yaw_pitch_deg(centroid)
    # Wide-angle (>90 deg) human distortion guard: clamp horizontal offset near center (BV1QpYP6UEj4)
    effective_lead = max(-15.0, min(15.0, lead_room_deg))
    wide_face_centered = False
    if subject_is_human and desired_hfov_deg > 90.0 and abs(effective_lead) > 4.0:
        effective_lead = math.copysign(4.0, effective_lead)
        wide_face_centered = True
    target_yaw = ((base_yaw + effective_lead + 180.0) % 360.0) - 180.0
    min_pitch = -55.0 if allow_nadir else NADIR_SAFE_MIN_PITCH_DEG
    nadir_guarded = (not allow_nadir) and (base_pitch < NADIR_SAFE_MIN_PITCH_DEG)
    target_pitch = max(min_pitch, min(55.0, base_pitch))

    # Search candidate HFOV values starting from desired_hfov_deg respecting sampling & coverage
    base_fov = solve_dynamic_fov_and_sampling(
        scene_profile=scene_profile,
        aspect_ratio=aspect_ratio,
        source_width=source_dimensions[0],
        source_height=source_dimensions[1],
        output_width=output_dimensions[0],
        output_height=output_dimensions[1],
        pitch_deg=target_pitch,
        desired_hfov_deg=desired_hfov_deg,
        min_sampling_ratio=min_sampling_ratio,
    )
    hfov_start = max(40.0, min(max_rectilinear_hfov, base_fov["hfov_deg"]))

    best: Optional[dict[str, Any]] = None
    for step in range(0, 10):
        cand_hfov = min(max_rectilinear_hfov, hfov_start + step * 6.0)
        fov_info = solve_dynamic_fov_and_sampling(
            scene_profile=scene_profile,
            aspect_ratio=aspect_ratio,
            source_width=source_dimensions[0],
            source_height=source_dimensions[1],
            output_width=output_dimensions[0],
            output_height=output_dimensions[1],
            pitch_deg=target_pitch,
            desired_hfov_deg=cand_hfov,
            min_sampling_ratio=min_sampling_ratio,
        )
        # Keep cand_hfov capped at max_rectilinear_hfov
        actual_hfov = min(max_rectilinear_hfov, fov_info["hfov_deg"])

        covs: list[float] = []
        clipped = 0
        for ob in subject_observations:
            d = ob.get("direction_xyz")
            if not d:
                yr = math.radians(float(ob.get("yaw_deg", 0.0)))
                pr = math.radians(float(ob.get("pitch_deg", 0.0)))
                d = (math.cos(pr) * math.sin(yr), math.sin(pr), math.cos(pr) * math.cos(yr))
            proj = project_direction_to_viewport(
                d,
                yaw_deg=target_yaw,
                pitch_deg=target_pitch,
                hfov_deg=actual_hfov,
                aspect_ratio=aspect_ratio,
                angular_radius_rad=float(ob.get("angular_radius_rad", 0.08) or 0.08),
            )
            covs.append(float(proj["coverage_ratio"]))
            clipped += int(bool(proj["edge_clipped"]))

        mean_cov = sum(covs) / len(covs)
        min_cov = min(covs)
        sampling_ok = fov_info["effective_sampling_ratio"] >= min_sampling_ratio
        cov_ok = mean_cov >= target_coverage and clipped == 0
        # Joint objective balances coverage, sampling clarity, and proximity to desired artistic FOV
        fov_pen = abs(actual_hfov - desired_hfov_deg) / 80.0
        joint_score = 0.50 * mean_cov + 0.30 * min(1.0, fov_info["effective_sampling_ratio"]) + 0.20 * max(0.0, 1.0 - fov_pen)

        edge_distortion_risk = bool(
            subject_is_human
            and actual_hfov > 90.0
            and abs(((base_yaw - target_yaw + 180.0) % 360.0) - 180.0) > actual_hfov * 0.30
        )
        candidate = {
            "yaw_deg": round(target_yaw, 2),
            "pitch_deg": round(target_pitch, 2),
            "hfov_deg": round(actual_hfov, 2),
            "vfov_deg": fov_info["vfov_deg"],
            "effective_sampling_ratio": fov_info["effective_sampling_ratio"],
            "mean_subject_coverage": round(mean_cov, 4),
            "min_subject_coverage": round(min_cov, 4),
            "edge_clipped_observations": clipped,
            "wide_face_centered": wide_face_centered,
            "nadir_guarded": nadir_guarded,
            "edge_distortion_risk": edge_distortion_risk,
            "recommended_projection": "panini" if (subject_is_human and actual_hfov >= 100.0) else "rectilinear",
            "joint_score": round(joint_score, 4),
            "constraints_satisfied": bool(sampling_ok and cov_ok and not edge_distortion_risk),
            "status": "OPTIMAL" if (sampling_ok and cov_ok and not edge_distortion_risk) else "BEST_EFFORT",
        }
        if best is None or candidate["joint_score"] > best["joint_score"]:
            best = candidate
        if sampling_ok and cov_ok:
            return candidate
    assert best is not None
    return best
