"""Compatibility adapters bridging legacy agent360.highlight / ShotPlanV2 and CandidateShotV2."""

from __future__ import annotations

from typing import Optional

from agent360.highlight.contracts import EventCandidate, Highlight, ShotDesign
from agent360.v2.contracts import (
    CandidateShotV2,
    EventDescriptorV2,
    EventPhaseV2,
    EventValueScore,
    HighlightCategoryV2,
    HighlightDescriptorV2,
    ShotQualityScore,
    ShotRoleV2,
    TimeRangeV2,
    grade_from_score,
)
from agent360.v2.recipes import (
    QuaternionKeyframe,
    QuaternionTrajectory,
    SpatialMotionType,
    SpatialViewpointType,
    ViewpointRecipe,
)

_CATEGORY_MAP: dict[str, HighlightCategoryV2] = {
    "action": "action",
    "achievement": "achievement",
    "emotion": "emotion",
    "interaction": "interaction",
    "scenery": "visual",
    "visual": "visual",
    "spatial": "spatial",
    "discovery": "discovery",
    "narrative": "narrative",
    "knowledge": "knowledge",
    "dialogue": "dialogue",
    "sensory": "sensory",
    "memory": "memory",
    "turning_point": "narrative",
}

_ANGLE_TO_VIEWPOINT: dict[str, SpatialViewpointType] = {
    "front_follow": "subject_view",
    "rear_follow": "subject_view",
    "side_follow": "subject_view",
    "pov": "pov_view",
    "reaction": "reaction_view",
    "environmental_wide": "environmental_view",
    "relationship": "relationship_view",
    "reveal": "reveal_view",
}

_MOVE_MAP: dict[str, SpatialMotionType] = {
    "static": "static",
    "follow": "follow",
    "pan": "pan_tilt",
    "tilt": "pan_tilt",
    "pan_tilt": "pan_tilt",
    "zoom_in": "zoom",
    "zoom_out": "zoom",
    "zoom": "zoom",
    "reveal": "reveal",
    "attention_switch": "attention_switch",
    "counter_rotation": "counter_rotation",
    "rhythm_move": "rhythm_move",
    "little_planet_transition": "little_planet_transition",
}


def map_highlight_category(raw: str) -> HighlightCategoryV2:
    return _CATEGORY_MAP.get(raw.strip().lower(), "action")


def event_candidate_to_v2(
    event: EventCandidate,
    *,
    highlight: Optional[Highlight] = None,
    spatial_opportunity_score: Optional[float] = None,
) -> EventDescriptorV2:
    categories: list[HighlightCategoryV2] = []
    for cat in event.categories:
        mapped = map_highlight_category(str(cat))
        if mapped not in categories:
            categories.append(mapped)
    ev_score = None
    if highlight is not None:
        ev_score = EventValueScore(
            score=highlight.event_value.score,
            grade=highlight.event_value.grade,
            dimensions=dict(highlight.event_value.dimensions),
            weights=dict(highlight.event_value.weights),
            scene_profile=str(event.scene_profile),
            rationale=highlight.event_value.rationale,
        )
    phase_map = {
        "setup": "setup",
        "build_up": "build_up",
        "peak": "peak",
        "result": "outcome",
        "outcome": "outcome",
        "reaction": "reaction",
        "tail": "tail",
    }
    phases = [
        EventPhaseV2(
            phase=phase_map.get(str(p.phase), "peak"),  # type: ignore[arg-type]
            start_ns=p.start_ns,
            end_ns=p.end_ns,
        )
        for p in event.phases
    ]
    return EventDescriptorV2(
        event_id=event.event_id,
        asset_id=event.asset_id,
        engine="SPATIAL",
        categories=categories or ["action"],
        scene_profile=str(event.scene_profile),
        source_range=TimeRangeV2(start_ns=event.source_range_ns[0], end_ns=event.source_range_ns[1]),
        phases=phases,
        subject_ids=[s.subject_id for s in event.subjects],
        description=event.description,
        confidence=event.confidence,
        evidence_refs=list(event.evidence_refs),
        event_value=ev_score,
        spatial_opportunity_score=spatial_opportunity_score,
    )


def shot_design_to_candidate_v2(
    shot: ShotDesign,
    *,
    asset_id: str,
    projection_ref: str,
    event_value: float,
    categories: Optional[list[HighlightCategoryV2]] = None,
    subject_ids: Optional[list[str]] = None,
    source_path: Optional[str] = None,
) -> CandidateShotV2:
    vp = shot.viewpoint
    vp_type = _ANGLE_TO_VIEWPOINT.get(str(vp.angle_class), "subject_view")
    framing = ViewpointRecipe(
        recipe_id=f"vp_{shot.shot_id}",
        viewpoint_type=vp_type,
        direction_xyz=vp.direction_xyz,
        yaw_deg=vp.yaw_deg,
        pitch_deg=vp.pitch_deg,
        roll_deg=vp.roll_deg,
        hfov_deg=vp.hfov_deg,
        vfov_deg=vp.vfov_deg,
        effective_sampling_ratio=vp.sampling_ratio,
    )

    path = shot.camera_path
    if path and path.keyframes:
        kfs = [
            QuaternionKeyframe(
                media_time_ns=kf.media_time_ns,
                quaternion_wxyz=kf.quaternion_wxyz,
                hfov_deg=kf.hfov_deg,
            )
            for kf in path.keyframes
        ]
        start_ns = path.keyframes[0].media_time_ns
        end_ns = max(start_ns + 1, path.keyframes[-1].media_time_ns)
        motion_type = _MOVE_MAP.get(str(path.camera_move), "follow")
        max_speed = path.max_angular_speed_deg_s
    else:
        kfs = [QuaternionKeyframe(media_time_ns=0, hfov_deg=vp.hfov_deg)]
        start_ns, end_ns = 0, 1_000_000_000
        motion_type = "static"
        max_speed = 0.0

    motion = QuaternionTrajectory(
        motion_id=f"qtraj_{shot.shot_id}",
        motion_type=motion_type,
        keyframes=kfs,
        max_angular_speed_deg_s=max_speed,
    )
    quality_score = shot.quality.score if shot.quality else 70.0
    roles: list[ShotRoleV2] = []
    if vp_type == "environmental_view":
        roles.append("ESTABLISHING")
    elif vp_type == "reaction_view":
        roles.append("REACTION")
    elif vp_type == "pov_view":
        roles.extend(["HOOK", "ACTION"])
    elif vp_type == "reveal_view":
        roles.extend(["TRANSITION", "PEAK"])
    else:
        roles.append("ACTION")
    if event_value >= 85.0 and "PEAK" not in roles:
        roles.append("PEAK")

    return CandidateShotV2(
        shot_id=shot.shot_id,
        asset_id=asset_id,
        source_path=source_path,
        projection_ref=projection_ref,
        engine="SPATIAL",
        event_id=shot.event_id,
        source_range=TimeRangeV2(start_ns=start_ns, end_ns=end_ns),
        event_value=round(event_value, 2),
        shot_quality=round(quality_score, 2),
        shot_quality_detail=ShotQualityScore(
            score=round(quality_score, 2),
            grade=grade_from_score(quality_score),
            dimensions=dict(shot.quality.dimensions) if shot.quality else {},
            rationale=shot.reason,
        ),
        shot_roles=roles,
        categories=categories or ["action"],
        subject_ids=subject_ids or [],
        shot_scale=str(vp.shot_scale),
        framing_recipe_ref=framing.recipe_id,
        motion_recipe_ref=motion.motion_id,
        framing_recipe=framing,
        motion_recipe=motion,
        risk_flags=list(vp.hazards),
        render_state="PLANNED",
        render_cost_estimate=2.0,
    )
