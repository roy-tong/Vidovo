"""Planar Intelligence Engine (P1-P6): independent planar video understanding, highlighting, framing and critic."""

from agent360.planar.composition import (
    NativeCompositionAssessment,
    assess_native_composition,
    compute_safe_region,
    plan_planar_framing_candidates,
)
from agent360.planar.critic import (
    PLANAR_CRITIC_BASE_WEIGHTS,
    PlanarCriticIssue,
    PlanarCriticReport,
    PlanarRepairAction,
    evaluate_planar_shot_critic,
)
from agent360.planar.engine import PlanarHighlightDocument, PlanarHighlightEngine
from agent360.planar.highlight import (
    PLANAR_DURATION_WINDOWS_NS,
    PLANAR_EVENT_DIMENSIONS,
    PLANAR_SCENE_WEIGHTS,
    discover_planar_events,
    score_planar_event_value,
)
from agent360.planar.motion_analysis import (
    FrameMotionSample,
    PlanarMotionClass,
    analyze_planar_motion,
    summarize_native_camera_motion,
)
from agent360.planar.motion_directing import (
    CropOptimizerConfig,
    choose_planar_motion_mode,
    optimize_planar_crop_path,
)
from agent360.planar.render_backend import build_planar_video_filter, render_planar_plan
from agent360.planar.understanding import (
    PlanarRawShot,
    PlanarSubjectTrack,
    PlanarUnderstandingReport,
    TrackedObservation,
    detect_shot_boundaries,
    track_planar_subjects,
    understand_planar_asset,
)

__all__ = [
    "CropOptimizerConfig",
    "FrameMotionSample",
    "NativeCompositionAssessment",
    "PLANAR_CRITIC_BASE_WEIGHTS",
    "PLANAR_DURATION_WINDOWS_NS",
    "PLANAR_EVENT_DIMENSIONS",
    "PLANAR_SCENE_WEIGHTS",
    "PlanarCriticIssue",
    "PlanarCriticReport",
    "PlanarHighlightDocument",
    "PlanarHighlightEngine",
    "PlanarMotionClass",
    "PlanarRawShot",
    "PlanarRepairAction",
    "PlanarSubjectTrack",
    "PlanarUnderstandingReport",
    "TrackedObservation",
    "analyze_planar_motion",
    "assess_native_composition",
    "build_planar_video_filter",
    "choose_planar_motion_mode",
    "compute_safe_region",
    "detect_shot_boundaries",
    "discover_planar_events",
    "evaluate_planar_shot_critic",
    "optimize_planar_crop_path",
    "plan_planar_framing_candidates",
    "render_planar_plan",
    "score_planar_event_value",
    "summarize_native_camera_motion",
    "track_planar_subjects",
    "understand_planar_asset",
]
