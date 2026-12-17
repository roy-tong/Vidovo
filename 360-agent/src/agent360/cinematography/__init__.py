"""AI Spatial Cinematographer package (v1.17-v1.21: CAM-001 ~ CAM-004, presets, multicam, learn-edit)."""

from agent360.cinematography.candidate_selector import evaluate_and_rank_proposals
from agent360.cinematography.dialogue_multicam import (
    MulticamDialogueCut,
    SpeakerPosition,
    SpeakerTurn,
    plan_360_dialogue_multicam,
)
from agent360.cinematography.event_camera import (
    MotionIntent,
    PanoramicSceneStrategyName,
    SCENE_CINEMATOGRAPHY_POLICIES,
    VirtualCameraCandidate7,
    VirtualCameraRole7,
    generate_7_virtual_camera_candidates,
    plan_event_synchronized_camera,
    select_motion_curve,
)
from agent360.cinematography.fov_optimizer import optimize_fov_and_framing
from agent360.cinematography.freeview_recorder import (
    FreeViewSample,
    compile_freeview_recording,
)
from agent360.cinematography.learn_edit import (
    EditRhythmProfile,
    apply_rhythm_profile_to_brief,
    deconstruct_reference_shots,
    deconstruct_reference_video,
)
from agent360.cinematography.motion_presets import (
    CameraMotionPresetResult,
    build_motion_preset,
    override_preset_direction,
)
from agent360.cinematography.multi_angle import (
    PHYSICS_BOUNDARY_NOTE,
    CinematographyProposal,
    plan_multi_expression_proposals,
)
from agent360.cinematography.phase_camera import plan_phase_aware_camera_trajectory

__all__ = [
    "CameraMotionPresetResult",
    "CinematographyProposal",
    "EditRhythmProfile",
    "FreeViewSample",
    "MotionIntent",
    "MulticamDialogueCut",
    "PHYSICS_BOUNDARY_NOTE",
    "PanoramicSceneStrategyName",
    "SCENE_CINEMATOGRAPHY_POLICIES",
    "SpeakerPosition",
    "SpeakerTurn",
    "VirtualCameraCandidate7",
    "VirtualCameraRole7",
    "apply_rhythm_profile_to_brief",
    "build_motion_preset",
    "compile_freeview_recording",
    "deconstruct_reference_shots",
    "deconstruct_reference_video",
    "evaluate_and_rank_proposals",
    "generate_7_virtual_camera_candidates",
    "optimize_fov_and_framing",
    "override_preset_direction",
    "plan_360_dialogue_multicam",
    "plan_event_synchronized_camera",
    "plan_multi_expression_proposals",
    "plan_phase_aware_camera_trajectory",
    "select_motion_curve",
]
