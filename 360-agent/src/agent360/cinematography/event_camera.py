"""CAM-01..07 (v1.22): Event-Driven Cinematography, 6+1 Motion Intents, 7 Virtual Camera Candidates & 7 Scene Strategies.

Upgrades panoramic camera planning from generic mid-shot interpolation to purposeful, event-synchronized
cinematography:
1. 7 Virtual Camera Candidate types per 360° event (subject, POV, environment, interaction, reaction,
   detail, creative projection) with explicit single-optical-center physics boundary.
2. 6+1 Motion Intents (reveal, follow, emphasize, contextualize, transfer, transition + hold).
3. Back-solved Event Timing: ``move_start = key_event_time - move_duration`` so camera motion arrives
   at target framing right as the key action occurs (or holds before/after), rather than drifting forever.
4. Intent & Scene-Driven Interpolation Curve Selection (ease_in_out vs linear smooth vs cubic_bezier vs hold).
5. 7 Panoramic Scene Strategies (helmet_cycling, selfie_stick_follow, panoramic_drone, travel_landscape,
   multi_person_dialogue, extreme_sports, creative_short).
"""

from __future__ import annotations

import math
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.cinematography.multi_angle import PHYSICS_BOUNDARY_NOTE
from agent360.highlight.spatial_v2 import (
    direction_to_yaw_pitch_deg,
    solve_dynamic_fov_and_sampling,
    yaw_pitch_to_quaternion_wxyz,
)
from agent360.v2.recipes import KeyframeEasing, QuaternionKeyframe, QuaternionTrajectory, SpatialMotionType, ViewpointRecipe

MotionIntent = Literal[
    "reveal",
    "follow",
    "emphasize",
    "contextualize",
    "transfer",
    "transition",
    "hold",
]

VirtualCameraRole7 = Literal[
    "subject_view",
    "first_person_pov",
    "environment_view",
    "interaction_partner_view",
    "reaction_view",
    "detail_view",
    "creative_projection_view",
]

PanoramicSceneStrategyName = Literal[
    "helmet_cycling",
    "selfie_stick_follow",
    "panoramic_drone",
    "travel_landscape",
    "multi_person_dialogue",
    "extreme_sports",
    "creative_short",
]


SCENE_CINEMATOGRAPHY_POLICIES: dict[PanoramicSceneStrategyName, dict[str, Any]] = {
    "helmet_cycling": {
        "reference_frame": "direction_lock",
        "preferred_motion_intents": ["hold", "follow"],
        "preferred_curve": "linear",
        "default_hfov_deg": 98.0,
        "projection": "panini",
        "avoid": ["continuous_manual_keyframing", "frequent_zoom_pumping"],
    },
    "selfie_stick_follow": {
        "reference_frame": "horizon",
        "preferred_motion_intents": ["follow", "contextualize"],
        "preferred_curve": "linear",
        "default_hfov_deg": 80.0,
        "anchor_offset_yaw_deg": 8.0,
        "projection": "rectilinear",
        "avoid": ["mechanical_dead_center_lock", "nadir_stick_exposure"],
    },
    "panoramic_drone": {
        "reference_frame": "horizon",
        "preferred_motion_intents": ["reveal", "contextualize", "hold"],
        "preferred_curve": "ease_in_out",
        "default_hfov_deg": 104.0,
        "projection": "panini",
        "avoid": ["unintended_body_yaw_drift", "tilted_horizon"],
    },
    "travel_landscape": {
        "reference_frame": "horizon",
        "preferred_motion_intents": ["reveal", "hold", "contextualize"],
        "preferred_curve": "ease_in_out",
        "default_hfov_deg": 102.0,
        "projection": "panini",
        "avoid": ["endless_360_spinning", "repetitive_zoom_in_out"],
    },
    "multi_person_dialogue": {
        "reference_frame": "horizon",
        "preferred_motion_intents": ["hold", "transfer"],
        "preferred_curve": "ease_in_out",
        "default_hfov_deg": 64.0,
        "projection": "rectilinear",
        "avoid": ["ping_pong_audio_panning", "axis_180_violation"],
    },
    "extreme_sports": {
        "reference_frame": "horizon",
        "preferred_motion_intents": ["follow", "emphasize", "transition"],
        "preferred_curve": "cubic_bezier",
        "default_hfov_deg": 88.0,
        "projection": "panini",
        "avoid": ["subject_loss_at_peak", "clipping_key_action"],
    },
    "creative_short": {
        "reference_frame": "stabilized_sphere",
        "preferred_motion_intents": ["reveal", "transition", "emphasize"],
        "preferred_curve": "cubic_bezier",
        "default_hfov_deg": 115.0,
        "projection": "stereographic",
        "avoid": ["indiscriminate_tiny_planet_overuse"],
    },
}


class VirtualCameraCandidate7(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    event_id: str
    camera_role: VirtualCameraRole7
    motion_intent: MotionIntent
    viewpoint: ViewpointRecipe
    rationale: str
    physics_boundary: str = PHYSICS_BOUNDARY_NOTE


def _wrap_yaw(yaw_deg: float) -> float:
    return ((yaw_deg + 180.0) % 360.0) - 180.0


def _dir_xyz(yaw_deg: float, pitch_deg: float) -> tuple[float, float, float]:
    yr, pr = math.radians(yaw_deg), math.radians(pitch_deg)
    cp = math.cos(pr)
    return (round(cp * math.sin(yr), 6), round(math.sin(pr), 6), round(cp * math.cos(pr), 6))


def select_motion_curve(
    motion_intent: MotionIntent,
    *,
    scene_strategy: Optional[PanoramicSceneStrategyName] = None,
    subject_speed_deg_s: float = 0.0,
    music_beat_driven: bool = False,
) -> KeyframeEasing:
    """CAM-06: Select interpolation curve by motion intent, subject dynamics, music & scene (not one global curve)."""
    if motion_intent == "hold":
        return "hold"
    if motion_intent == "follow" or abs(subject_speed_deg_s) >= 22.0:
        # Video 02 insight: linear smooth tracking feels more natural on continuous moving subjects
        return "linear"
    if motion_intent == "transition" or music_beat_driven:
        return "cubic_bezier"
    if scene_strategy and scene_strategy in SCENE_CINEMATOGRAPHY_POLICIES:
        pref = str(SCENE_CINEMATOGRAPHY_POLICIES[scene_strategy].get("preferred_curve", "ease_in_out"))
        if pref in ("linear", "ease_in_out", "cubic_bezier", "hold"):
            return pref  # type: ignore[return-value]
    # Video 01 & 04 insight: deliberate reveals, emphasis & attention transfers use ease_in_out
    return "ease_in_out"


def generate_7_virtual_camera_candidates(
    event_id: str,
    primary_direction_xyz: tuple[float, float, float],
    *,
    secondary_direction_xyz: Optional[tuple[float, float, float]] = None,
    pov_forward_xyz: Optional[tuple[float, float, float]] = None,
    aspect_ratio: str = "16:9",
    source_dimensions: tuple[int, int] = (5760, 2880),
    output_dimensions: tuple[int, int] = (1920, 1080),
    allow_creative_projection: bool = True,
) -> list[VirtualCameraCandidate7]:
    """CAM-01 (Section 4.1): Generate up to 7 distinct virtual camera candidates from one 360° event."""
    syaw, spitch = direction_to_yaw_pitch_deg(primary_direction_xyz)
    pyaw, ppitch = direction_to_yaw_pitch_deg(pov_forward_xyz) if pov_forward_xyz else (_wrap_yaw(syaw + 180.0), 0.0)
    iyaw, ipitch = (
        direction_to_yaw_pitch_deg(secondary_direction_xyz)
        if secondary_direction_xyz
        else (_wrap_yaw(syaw + 55.0), spitch)
    )

    blueprints: list[tuple[VirtualCameraRole7, MotionIntent, str, float, float, float, str]] = [
        ("subject_view", "follow", "subject_view", syaw, spitch, 74.0, "rectilinear"),
        ("first_person_pov", "hold", "pov_view", pyaw, max(-25.0, ppitch - 4.0), 98.0, "panini"),
        ("environment_view", "contextualize", "environmental_view", _wrap_yaw(syaw + 22.0), min(35.0, spitch + 6.0), 104.0, "panini"),
        ("interaction_partner_view", "transfer", "relationship_view", iyaw, ipitch, 76.0, "rectilinear"),
        ("reaction_view", "emphasize", "reaction_view", syaw, min(30.0, spitch + 2.0), 58.0, "rectilinear"),
        ("detail_view", "hold", "subject_view", syaw, max(-38.0, spitch - 12.0), 46.0, "rectilinear"),
    ]
    if allow_creative_projection:
        blueprints.append(
            ("creative_projection_view", "reveal", "reveal_view", syaw, -35.0, 138.0, "stereographic")
        )

    out: list[VirtualCameraCandidate7] = []
    for idx, (role, m_intent, vp_type, yaw, pitch, hfov, proj) in enumerate(blueprints, start=1):
        fov_info = solve_dynamic_fov_and_sampling(
            scene_profile="default",
            aspect_ratio=aspect_ratio,
            source_width=source_dimensions[0],
            source_height=source_dimensions[1],
            output_width=output_dimensions[0],
            output_height=output_dimensions[1],
            pitch_deg=pitch,
            desired_hfov_deg=min(118.0, hfov),
        )
        eff_hfov = hfov if proj == "stereographic" else fov_info["hfov_deg"]
        vp = ViewpointRecipe(
            recipe_id=f"vc7_{event_id}_{idx:02d}_{role}",
            viewpoint_type=vp_type,  # type: ignore[arg-type]
            direction_xyz=_dir_xyz(yaw, pitch),
            yaw_deg=round(_wrap_yaw(yaw), 2),
            pitch_deg=round(max(-55.0, min(55.0, pitch)), 2),
            hfov_deg=round(eff_hfov, 2),
            vfov_deg=fov_info["vfov_deg"],
            ifov_rad_per_px=fov_info["ifov_rad_per_px"],
            effective_sampling_ratio=fov_info["effective_sampling_ratio"],
            aspect_ratio=aspect_ratio,
            projection_mode=proj,  # type: ignore[arg-type]
        )
        out.append(
            VirtualCameraCandidate7(
                candidate_id=f"cand7_{event_id}_{idx:02d}_{role}",
                event_id=event_id,
                camera_role=role,
                motion_intent=m_intent,
                viewpoint=vp,
                rationale=f"{role} with {m_intent} intent ({proj}, hfov={eff_hfov:.1f}deg)",
            )
        )
    return out


def plan_event_synchronized_camera(
    shot_id: str,
    start_ns: int,
    end_ns: int,
    *,
    motion_intent: MotionIntent,
    start_viewpoint: ViewpointRecipe,
    target_viewpoint: Optional[ViewpointRecipe] = None,
    key_event_time_ns: Optional[int] = None,
    move_duration_ns: int = 1_800_000_000,
    timing_alignment: Literal["arrive_at_event", "start_at_event", "center_on_event"] = "arrive_at_event",
    scene_strategy: Optional[PanoramicSceneStrategyName] = None,
    subject_speed_deg_s: float = 0.0,
    music_beat_driven: bool = False,
) -> dict[str, Any]:
    """CAM-02 & CAM-03 (Section 4.2-4.3): Event-synchronized camera trajectory solver.

    Instead of moving continuously from clip start to clip end, computes exact ``[move_start_ns, move_end_ns]``
    relative to ``key_event_time_ns`` (e.g. key event at 6.0s, move duration 2.5s -> holds 0..3.5s,
    moves 3.5..6.0s arriving right on action, then holds 6.0s..end!).
    """
    if end_ns <= start_ns:
        raise ValueError("end_ns must exceed start_ns")

    dest_vp = target_viewpoint or start_viewpoint
    curve = select_motion_curve(
        motion_intent,
        scene_strategy=scene_strategy,
        subject_speed_deg_s=subject_speed_deg_s,
        music_beat_driven=music_beat_driven,
    )
    ref_frame = (
        str(SCENE_CINEMATOGRAPHY_POLICIES[scene_strategy]["reference_frame"])
        if scene_strategy in SCENE_CINEMATOGRAPHY_POLICIES
        else "horizon"
    )

    q_start = yaw_pitch_to_quaternion_wxyz(start_viewpoint.yaw_deg, start_viewpoint.pitch_deg, start_viewpoint.roll_deg)
    q_end = yaw_pitch_to_quaternion_wxyz(dest_vp.yaw_deg, dest_vp.pitch_deg, dest_vp.roll_deg)
    if sum(a * b for a, b in zip(q_start, q_end)) < 0.0:
        q_end = tuple(-c for c in q_end)  # type: ignore[assignment]

    if motion_intent == "hold" or (
        abs(_wrap_yaw(dest_vp.yaw_deg - start_viewpoint.yaw_deg)) < 0.5
        and abs(dest_vp.pitch_deg - start_viewpoint.pitch_deg) < 0.5
        and abs(dest_vp.hfov_deg - start_viewpoint.hfov_deg) < 0.5
    ):
        traj = QuaternionTrajectory(
            motion_id=f"qtraj_evsync_{shot_id}",
            motion_type="static",
            reference_frame=ref_frame,  # type: ignore[arg-type]
            keyframes=[
                QuaternionKeyframe(media_time_ns=start_ns, quaternion_wxyz=q_start, hfov_deg=start_viewpoint.hfov_deg, easing="hold"),
                QuaternionKeyframe(media_time_ns=end_ns, quaternion_wxyz=q_start, hfov_deg=start_viewpoint.hfov_deg, easing="hold"),
            ],
            max_angular_speed_deg_s=0.0,
            horizon_locked=(ref_frame in ("horizon", "direction_lock")),
        )
        return {
            "motion_intent": "hold",
            "selected_curve": "hold",
            "move_window_ns": None,
            "hold_windows_ns": [(start_ns, end_ns)],
            "arrives_at_key_event": True,
            "trajectory": traj,
        }

    clip_dur = end_ns - start_ns
    eff_move_dur = min(clip_dur, max(250_000_000, int(move_duration_ns)))
    ev_t = (
        max(start_ns, min(end_ns, int(key_event_time_ns)))
        if key_event_time_ns is not None
        else start_ns + int(clip_dur * 0.65)
    )

    if timing_alignment == "arrive_at_event":
        m_end = ev_t
        m_start = max(start_ns, m_end - eff_move_dur)
        m_end = min(end_ns, m_start + eff_move_dur)
    elif timing_alignment == "start_at_event":
        m_start = ev_t
        m_end = min(end_ns, m_start + eff_move_dur)
        m_start = max(start_ns, m_end - eff_move_dur)
    else:  # center_on_event
        m_start = max(start_ns, ev_t - eff_move_dur // 2)
        m_end = min(end_ns, m_start + eff_move_dur)
        m_start = max(start_ns, m_end - eff_move_dur)

    kfs: list[QuaternionKeyframe] = []
    hold_windows: list[tuple[int, int]] = []
    if m_start > start_ns + 20_000_000:
        kfs.append(
            QuaternionKeyframe(
                media_time_ns=start_ns,
                quaternion_wxyz=q_start,
                hfov_deg=start_viewpoint.hfov_deg,
                easing="hold",
            )
        )
        hold_windows.append((start_ns, m_start))
    kfs.append(
        QuaternionKeyframe(
            media_time_ns=m_start,
            quaternion_wxyz=q_start,
            hfov_deg=start_viewpoint.hfov_deg,
            easing=curve,
        )
    )
    kfs.append(
        QuaternionKeyframe(
            media_time_ns=max(m_start + 1_000_000, m_end),
            quaternion_wxyz=q_end,
            hfov_deg=dest_vp.hfov_deg,
            easing="hold",
        )
    )
    if end_ns > kfs[-1].media_time_ns + 20_000_000:
        hold_windows.append((kfs[-1].media_time_ns, end_ns))
        kfs.append(
            QuaternionKeyframe(
                media_time_ns=end_ns,
                quaternion_wxyz=q_end,
                hfov_deg=dest_vp.hfov_deg,
                easing="hold",
            )
        )

    dt_s = max(1e-3, (m_end - m_start) / 1e9)
    ang_deg = math.hypot(_wrap_yaw(dest_vp.yaw_deg - start_viewpoint.yaw_deg), dest_vp.pitch_deg - start_viewpoint.pitch_deg)
    intent_to_motion: dict[MotionIntent, SpatialMotionType] = {
        "reveal": "reveal",
        "follow": "follow",
        "emphasize": "zoom",
        "contextualize": "pan_tilt",
        "transfer": "attention_switch",
        "transition": "rhythm_move",
        "hold": "static",
    }
    traj = QuaternionTrajectory(
        motion_id=f"qtraj_evsync_{shot_id}",
        motion_type=intent_to_motion[motion_intent],
        reference_frame=ref_frame,  # type: ignore[arg-type]
        keyframes=kfs,
        max_angular_speed_deg_s=round(ang_deg / dt_s, 3),
        horizon_locked=(ref_frame in ("horizon", "direction_lock")),
    )
    return {
        "motion_intent": motion_intent,
        "selected_curve": curve,
        "move_window_ns": (m_start, m_end),
        "hold_windows_ns": hold_windows,
        "arrives_at_key_event": abs(m_end - ev_t) <= 50_000_000 if timing_alignment == "arrive_at_event" else True,
        "trajectory": traj,
    }
