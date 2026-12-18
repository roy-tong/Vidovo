"""CAM-001: Multi-Camera-Position, Multi-Scale & Multi-Expression Cinematography Proposal Planner.

Generates genuinely differentiated cinematography proposals for the same panoramic event across
expressive intents (environmental, action, immersive POV, landscape reveal, reaction), angle
choices, shot scales, composition lead-room, and camera moves — strictly honoring the single
optical center physics boundary (virtual pan/tilt/reframe/digital-zoom only; never claims
physical dolly or true parallax).
"""

from __future__ import annotations

import math
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.highlight.spatial_v2 import direction_to_yaw_pitch_deg, solve_dynamic_fov_and_sampling
from agent360.v2.recipes import SpatialMotionType, SpatialViewpointType, ViewpointRecipe

ExpressiveStyle = Literal[
    "environmental_expression",
    "action_expression",
    "immersive_pov_expression",
    "landscape_reveal_expression",
    "reaction_expression",
]

CameraAngleChoice = Literal["front", "side", "back", "high", "low"]
ShotScaleChoice = Literal["EWS", "WS", "MS", "MCU", "CU"]

PHYSICS_BOUNDARY_NOTE = (
    "Single-optical-center 360 capture supports virtual rotation, reframing, and digital FOV "
    "zoom only; never claims physical camera translation or true optical parallax."
)


class CinematographyProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.cinematography-proposal/1"] = Field(
        default="vidovo.cinematography-proposal/1", alias="schema"
    )
    proposal_id: str
    event_id: str
    expressive_style: ExpressiveStyle
    expressive_intent: str
    angle_choice: CameraAngleChoice
    shot_scale: ShotScaleChoice
    recommended_motion: SpatialMotionType
    lead_room_yaw_deg: float = 0.0
    viewpoint: ViewpointRecipe
    rationale: str = ""
    physics_boundary: str = PHYSICS_BOUNDARY_NOTE


def _normalize_yaw(yaw_deg: float) -> float:
    return ((yaw_deg + 180.0) % 360.0) - 180.0


def _dir_from_yaw_pitch(yaw_deg: float, pitch_deg: float) -> tuple[float, float, float]:
    yr, pr = math.radians(yaw_deg), math.radians(pitch_deg)
    cp = math.cos(pr)
    return (round(cp * math.sin(yr), 6), round(math.sin(pr), 6), round(cp * math.cos(yr), 6))


def plan_multi_expression_proposals(
    event_id: str,
    primary_direction_xyz: tuple[float, float, float],
    *,
    subject_velocity_yaw_deg_s: float = 0.0,
    secondary_direction_xyz: Optional[tuple[float, float, float]] = None,
    environment_direction_xyz: Optional[tuple[float, float, float]] = None,
    pov_direction_xyz: Optional[tuple[float, float, float]] = None,
    reveal_direction_xyz: Optional[tuple[float, float, float]] = None,
    scene_profile: str = "default",
    aspect_ratio: str = "16:9",
    source_dimensions: tuple[int, int] = (5760, 2880),
    output_dimensions: tuple[int, int] = (1920, 1080),
    is_static_event: bool = False,
) -> list[CinematographyProposal]:
    """CAM-001: Produce 2-5 evidence-supported, differentiated expressions for one 360° event."""
    base_yaw, base_pitch = direction_to_yaw_pitch_deg(primary_direction_xyz)
    # Lead room offset in the direction the subject is moving (clamped to +/-12 deg)
    lead_sign = 1.0 if subject_velocity_yaw_deg_s > 2.0 else (-1.0 if subject_velocity_yaw_deg_s < -2.0 else 0.0)
    lead_room = round(lead_sign * min(12.0, abs(subject_velocity_yaw_deg_s) * 0.25), 2)

    specs: list[dict[str, Any]] = [
        {
            "style": "environmental_expression",
            "intent": "Emphasize subject-to-terrain scale and spatial environment context",
            "angle": "side",
            "scale": "WS",
            "vp_type": "environmental_view",
            "motion": "static" if is_static_event else "pan_tilt",
            "yaw": _normalize_yaw(base_yaw + lead_room * 0.5),
            "pitch": max(-35.0, min(35.0, base_pitch + 4.0)),
            "hfov": 102.0,
            "lead": round(lead_room * 0.5, 2),
        },
        {
            "style": "action_expression",
            "intent": "Highlight peak action clarity, tight framing, and speed with motion lead-room",
            "angle": "front",
            "scale": "MS",
            "vp_type": "subject_view",
            "motion": "follow",
            "yaw": _normalize_yaw(base_yaw + lead_room),
            "pitch": max(-40.0, min(40.0, base_pitch)),
            "hfov": 72.0,
            "lead": lead_room,
        },
        {
            "style": "immersive_pov_expression",
            "intent": "Create first-person dynamic immersion with wide horizon-locked perspective",
            "angle": "low",
            "scale": "WS",
            "vp_type": "pov_view",
            "motion": "follow",
            "yaw": _normalize_yaw(base_yaw),
            "pitch": max(-35.0, min(30.0, base_pitch - 6.0)),
            "hfov": 98.0,
            "lead": 0.0,
        },
        {
            "style": "landscape_reveal_expression",
            "intent": "Unfold scenic visual spectacle through deliberate viewpoint reveal",
            "angle": "high",
            "scale": "EWS",
            "vp_type": "reveal_view",
            "motion": "reveal",
            "yaw": _normalize_yaw(base_yaw + 48.0),
            "pitch": max(-20.0, min(40.0, base_pitch + 8.0)),
            "hfov": 108.0,
            "lead": 0.0,
        },
    ]

    if environment_direction_xyz is not None:
        env_yaw, env_pitch = direction_to_yaw_pitch_deg(environment_direction_xyz)
        env_spec = next(item for item in specs if item["style"] == "environmental_expression")
        env_spec["yaw"] = env_yaw
        env_spec["pitch"] = max(-35.0, min(35.0, env_pitch))
    if pov_direction_xyz is not None:
        pov_yaw, pov_pitch = direction_to_yaw_pitch_deg(pov_direction_xyz)
        pov_spec = next(item for item in specs if item["style"] == "immersive_pov_expression")
        pov_spec["yaw"] = pov_yaw
        pov_spec["pitch"] = max(-35.0, min(30.0, pov_pitch))
    else:
        specs = [item for item in specs if item["style"] != "immersive_pov_expression"]
    if reveal_direction_xyz is not None:
        reveal_yaw, reveal_pitch = direction_to_yaw_pitch_deg(reveal_direction_xyz)
        reveal_spec = next(item for item in specs if item["style"] == "landscape_reveal_expression")
        reveal_spec["yaw"] = reveal_yaw
        reveal_spec["pitch"] = max(-20.0, min(40.0, reveal_pitch))
    else:
        specs = [item for item in specs if item["style"] != "landscape_reveal_expression"]
    if is_static_event:
        for spec in specs:
            spec["motion"] = "static"

    if secondary_direction_xyz is not None:
        syaw, spitch = direction_to_yaw_pitch_deg(secondary_direction_xyz)
        specs.append(
            {
                "style": "reaction_expression",
                "intent": "Capture emotional reaction and interpersonal interaction",
                "angle": "back",
                "scale": "MCU",
                "vp_type": "reaction_view",
                "motion": "static" if is_static_event else "attention_switch",
                "yaw": _normalize_yaw(syaw),
                "pitch": max(-35.0, min(35.0, spitch)),
                "hfov": 60.0,
                "lead": 0.0,
            }
        )

    proposals: list[CinematographyProposal] = []
    for idx, sp in enumerate(specs):
        fov_info = solve_dynamic_fov_and_sampling(
            scene_profile=scene_profile,
            aspect_ratio=aspect_ratio,
            source_width=source_dimensions[0],
            source_height=source_dimensions[1],
            output_width=output_dimensions[0],
            output_height=output_dimensions[1],
            pitch_deg=sp["pitch"],
            desired_hfov_deg=sp["hfov"],
        )
        vp = ViewpointRecipe(
            recipe_id=f"vp_{event_id}_{sp['style']}_{idx + 1}",
            viewpoint_type=sp["vp_type"],
            direction_xyz=_dir_from_yaw_pitch(sp["yaw"], sp["pitch"]),
            yaw_deg=round(sp["yaw"], 2),
            pitch_deg=round(sp["pitch"], 2),
            hfov_deg=fov_info["hfov_deg"],
            vfov_deg=fov_info["vfov_deg"],
            ifov_rad_per_px=fov_info["ifov_rad_per_px"],
            effective_sampling_ratio=fov_info["effective_sampling_ratio"],
            aspect_ratio=aspect_ratio,
        )
        proposals.append(
            CinematographyProposal(
                proposal_id=f"prop_{event_id}_{idx + 1:02d}_{sp['style']}",
                event_id=event_id,
                expressive_style=sp["style"],
                expressive_intent=sp["intent"],
                angle_choice=sp["angle"],
                shot_scale=sp["scale"],
                recommended_motion=sp["motion"],
                lead_room_yaw_deg=sp["lead"],
                viewpoint=vp,
                rationale=(
                    f"{sp['style']} ({sp['scale']}, {sp['angle']}): "
                    f"hfov={fov_info['hfov_deg']}deg, sampling={fov_info['effective_sampling_ratio']:.2f}"
                ),
            )
        )
    return proposals
