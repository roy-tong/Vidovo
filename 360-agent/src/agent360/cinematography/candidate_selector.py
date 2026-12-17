"""CAM-004: Multi-Candidate Preview Generation & Independent Aesthetic Critic Selection.

Implements ``Multi-Proposal -> Low-Res Preview -> Independent Critic Evaluation -> Optimal Selection``
so Vidovo evaluates multiple differentiated cinematography proposals per event rather than blindly
emitting a single shot per event.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from agent360.cinematography.multi_angle import CinematographyProposal
from agent360.cinematography.phase_camera import plan_phase_aware_camera_trajectory
from agent360.highlight.quality_metrics import camera_smoothness, framing_score, subject_visibility
from agent360.v2.contracts import EventPhaseV2


STYLE_INTENT_AFFINITY: dict[str, dict[str, float]] = {
    "sports": {
        "action_expression": 1.0,
        "immersive_pov_expression": 0.92,
        "environmental_expression": 0.78,
        "landscape_reveal_expression": 0.72,
        "reaction_expression": 0.80,
    },
    "travel": {
        "landscape_reveal_expression": 1.0,
        "environmental_expression": 0.95,
        "immersive_pov_expression": 0.82,
        "action_expression": 0.76,
        "reaction_expression": 0.80,
    },
    "family": {
        "reaction_expression": 1.0,
        "action_expression": 0.86,
        "environmental_expression": 0.84,
        "immersive_pov_expression": 0.74,
        "landscape_reveal_expression": 0.72,
    },
    "default": {
        "action_expression": 0.90,
        "environmental_expression": 0.88,
        "landscape_reveal_expression": 0.84,
        "immersive_pov_expression": 0.82,
        "reaction_expression": 0.85,
    },
}


def evaluate_and_rank_proposals(
    proposals: Sequence[CinematographyProposal],
    start_ns: int,
    end_ns: int,
    *,
    phases: Sequence[EventPhaseV2] = (),
    subject_track: Sequence[dict[str, Any]] = (),
    scene_profile: str = "default",
    aspect_ratio: str = "16:9",
    preferred_style: Optional[str] = None,
    preview_renderer: Optional[Callable[[CinematographyProposal, Any], Optional[str]]] = None,
    aesthetic_critic: Optional[Callable[[CinematographyProposal, Optional[str]], float]] = None,
) -> dict[str, Any]:
    """CAM-004: Build phase trajectories, optional low-res previews, and independently rank proposals."""
    affinity_map = STYLE_INTENT_AFFINITY.get(scene_profile, STYLE_INTENT_AFFINITY["default"])
    ranked: list[dict[str, Any]] = []

    for prop in proposals:
        traj = plan_phase_aware_camera_trajectory(
            prop.proposal_id,
            prop.viewpoint,
            start_ns,
            end_ns,
            phases=phases,
            subject_track=subject_track,
            motion_type=prop.recommended_motion,
        )
        kfs_dicts = [kf.model_dump(mode="json") for kf in traj.keyframes]
        smooth = camera_smoothness(kfs_dicts)
        frm = framing_score(kfs_dicts, tracks=subject_track or None, aspect_ratio=aspect_ratio)
        vis = subject_visibility(subject_track, kfs_dicts, aspect_ratio=aspect_ratio) if subject_track else None
        sampling = min(1.0, prop.viewpoint.effective_sampling_ratio)
        style_fit = 1.0 if (preferred_style and prop.expressive_style == preferred_style) else affinity_map.get(prop.expressive_style, 0.80)

        preview_path = preview_renderer(prop, traj) if preview_renderer is not None else None
        critic_aesthetic = (
            max(0.0, min(1.0, float(aesthetic_critic(prop, preview_path))))
            if aesthetic_critic is not None
            else None
        )

        # Independent composite score combining geometric verification + style alignment + optional critic
        vis_term = vis if vis is not None else 0.70
        base_score = 0.28 * frm + 0.24 * smooth + 0.24 * vis_term + 0.12 * sampling + 0.12 * style_fit
        total_score = (0.65 * base_score + 0.35 * critic_aesthetic) if critic_aesthetic is not None else base_score

        ranked.append(
            {
                "proposal_id": prop.proposal_id,
                "expressive_style": prop.expressive_style,
                "shot_scale": prop.shot_scale,
                "angle_choice": prop.angle_choice,
                "recommended_motion": prop.recommended_motion,
                "composite_score": round(total_score, 4),
                "scores": {
                    "framing": frm,
                    "smoothness": smooth,
                    "visibility": vis,
                    "sampling_quality": round(sampling, 4),
                    "style_alignment": round(style_fit, 4),
                    "critic_aesthetic": round(critic_aesthetic, 4) if critic_aesthetic is not None else None,
                },
                "preview_path": preview_path,
                "proposal": prop.model_dump(mode="json", by_alias=True),
                "trajectory": traj.model_dump(mode="json", by_alias=True),
            }
        )

    ranked.sort(key=lambda item: item["composite_score"], reverse=True)
    selected = ranked[0] if ranked else None
    return {
        "schema": "vidovo.proposal-ranking/1",
        "event_id": proposals[0].event_id if proposals else "",
        "scene_profile": scene_profile,
        "selected_proposal_id": selected["proposal_id"] if selected else None,
        "ranked_proposals": ranked,
        "boundary": (
            "Proposal ranking uses independent geometric framing/smoothness/visibility checks "
            "and optional critic feedback; human blind preference remains the final editorial bar."
        ),
    }
