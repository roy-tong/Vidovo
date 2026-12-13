"""Pydantic contracts for the panoramic highlight engine."""

from __future__ import annotations

import math
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from agent360.highlight.taxonomy import (
    AngleClass,
    CameraMove,
    EditGoal,
    EventPhase,
    HighlightCategory,
    SceneProfile,
    ShotScale,
)

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
TimeRange = tuple[Annotated[int, Field(ge=0)], Annotated[int, Field(gt=0)]]
Direction = tuple[float, float, float]
EvidenceStatus = Literal["OBSERVED", "INFERRED", "UNKNOWN", "CONFLICTED", "HUMAN_VERIFIED"]
SignalKind = Literal[
    "visual_change",
    "motion_peak",
    "audio_peak",
    "pose_change",
    "scene_change",
    "imu",
    "semantic",
]
EventValueDimension = Literal[
    "goal_relevance",
    "event_importance",
    "action_emotion_intensity",
    "narrative_completeness",
    "rarity_novelty",
    "subject_environment",
    "evidence_confidence",
]
ShotQualityDimension = Literal[
    "subject_visibility",
    "action_legibility",
    "composition",
    "motion_naturalness",
    "temporal_completeness",
    "sampling_quality",
    "occlusion_distortion",
    "scene_style_match",
]

EVENT_VALUE_DIMENSIONS: tuple[EventValueDimension, ...] = (
    "goal_relevance",
    "event_importance",
    "action_emotion_intensity",
    "narrative_completeness",
    "rarity_novelty",
    "subject_environment",
    "evidence_confidence",
)
SHOT_QUALITY_DIMENSIONS: tuple[ShotQualityDimension, ...] = (
    "subject_visibility",
    "action_legibility",
    "composition",
    "motion_naturalness",
    "temporal_completeness",
    "sampling_quality",
    "occlusion_distortion",
    "scene_style_match",
)
EVENT_VALUE_WEIGHTS: dict[EventValueDimension, float] = {
    "goal_relevance": 20.0,
    "event_importance": 20.0,
    "action_emotion_intensity": 15.0,
    "narrative_completeness": 15.0,
    "rarity_novelty": 10.0,
    "subject_environment": 10.0,
    "evidence_confidence": 10.0,
}
SHOT_QUALITY_WEIGHTS: dict[ShotQualityDimension, float] = {
    "subject_visibility": 20.0,
    "action_legibility": 15.0,
    "composition": 15.0,
    "motion_naturalness": 15.0,
    "temporal_completeness": 10.0,
    "sampling_quality": 10.0,
    "occlusion_distortion": 10.0,
    "scene_style_match": 5.0,
}


class HighlightModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class SubjectRef(HighlightModel):
    subject_id: NonBlank
    role: Literal["primary", "secondary", "target_environment", "event_object"] = "primary"
    track_id: Optional[NonBlank] = None
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class SignalEvidence(HighlightModel):
    signal_id: NonBlank
    kind: SignalKind
    source_range_ns: TimeRange
    strength: float = Field(default=0.0, ge=0.0)
    event_type: Optional[str] = None
    description: str = ""
    status: EvidenceStatus = "INFERRED"

    @model_validator(mode="after")
    def check_range(self) -> "SignalEvidence":
        if self.source_range_ns[1] <= self.source_range_ns[0]:
            raise ValueError("signal range must be non-empty")
        return self


class EventPhaseRange(HighlightModel):
    phase: EventPhase
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)

    @model_validator(mode="after")
    def check_range(self) -> "EventPhaseRange":
        if self.end_ns <= self.start_ns:
            raise ValueError("phase range must be non-empty")
        return self


class EventCandidate(HighlightModel):
    event_id: NonBlank
    asset_id: NonBlank
    categories: list[HighlightCategory] = Field(min_length=1)
    scene_profile: SceneProfile
    source_range_ns: TimeRange
    phases: list[EventPhaseRange] = Field(min_length=1)
    subjects: list[SubjectRef] = Field(default_factory=list)
    description: str = ""
    signals: list[SignalEvidence] = Field(default_factory=list)
    value_hints: dict[EventValueDimension, float] = Field(default_factory=dict)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    status: EvidenceStatus = "INFERRED"
    renderability: Literal["UNKNOWN", "VIABLE", "LIMITED", "UNUSABLE"] = "UNKNOWN"
    evidence_refs: list[NonBlank] = Field(default_factory=list)

    @field_validator("categories")
    @classmethod
    def unique_categories(cls, value: list[HighlightCategory]) -> list[HighlightCategory]:
        if len(set(value)) != len(value):
            raise ValueError("highlight categories must be unique")
        return value

    @model_validator(mode="after")
    def check_event_structure(self) -> "EventCandidate":
        start_ns, end_ns = self.source_range_ns
        if start_ns >= end_ns:
            raise ValueError("event range must be non-empty")
        if any(key not in EVENT_VALUE_DIMENSIONS for key in self.value_hints):
            raise ValueError("value hints require known event value dimensions")
        if any(not 0.0 <= value <= 5.0 for value in self.value_hints.values()):
            raise ValueError("value hints must be in [0, 5]")
        seen: set[str] = set()
        previous_end = start_ns
        for phase in self.phases:
            if phase.phase in seen:
                raise ValueError("event phases must be unique")
            seen.add(phase.phase)
            if phase.start_ns < previous_end or phase.end_ns > end_ns:
                raise ValueError("event phases must be ordered, disjoint and inside the event")
            previous_end = phase.end_ns
        return self


class EventValue(HighlightModel):
    dimensions: dict[EventValueDimension, float]
    weights: dict[EventValueDimension, float]
    score: float = Field(ge=0.0, le=100.0)
    grade: Literal["S", "A", "B", "C"]
    retention: Literal["strong", "normal", "general"]
    rationale: str

    @model_validator(mode="after")
    def check_dimensions(self) -> "EventValue":
        if set(self.dimensions) != set(EVENT_VALUE_DIMENSIONS):
            raise ValueError("event value requires all seven dimensions")
        if any(not 0.0 <= value <= 5.0 for value in self.dimensions.values()):
            raise ValueError("event value dimensions must be in [0, 5]")
        if abs(sum(self.weights.values()) - 1.0) > 1e-6:
            raise ValueError("event value weights must sum to 1")
        return self


class Highlight(HighlightModel):
    highlight_id: NonBlank
    event_id: NonBlank
    categories: list[HighlightCategory] = Field(min_length=1)
    event_value: EventValue
    user_relevance: float = Field(ge=0.0, le=1.0)
    retention: Literal["strong", "normal", "general"]
    selection: Literal["candidate", "selected", "rejected"]
    reason: str


class ViewpointSpec(HighlightModel):
    viewpoint_id: NonBlank
    event_id: NonBlank
    scheme: Literal["best_moment", "natural", "cinematic"]
    direction_xyz: Direction
    yaw_deg: float
    pitch_deg: float
    roll_deg: float = 0.0
    hfov_deg: float = Field(gt=0.0, lt=180.0)
    vfov_deg: float = Field(gt=0.0, lt=180.0)
    angle_class: AngleClass
    shot_scale: ShotScale
    subject_visibility: float = Field(ge=0.0, le=1.0)
    composition_score: float = Field(ge=0.0, le=1.0)
    action_readability: float = Field(ge=0.0, le=1.0)
    environment_context: float = Field(ge=0.0, le=1.0)
    sampling_ratio: float = Field(ge=0.0)
    spherical_safety: float = Field(ge=0.0, le=1.0)
    utility: float = Field(ge=0.0, le=1.0)
    hazards: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)

    @field_validator("direction_xyz")
    @classmethod
    def normalize_direction(cls, value: Direction) -> Direction:
        magnitude = math.hypot(*value)
        if not math.isfinite(magnitude) or magnitude < 1e-12:
            raise ValueError("viewpoint direction must be a finite non-zero vector")
        return tuple(component / magnitude for component in value)


class CameraKeyframe(HighlightModel):
    media_time_ns: int = Field(ge=0)
    yaw_deg: float
    pitch_deg: float
    roll_deg: float = 0.0
    hfov_deg: float = Field(gt=0.0, lt=180.0)
    phase: EventPhase
    quaternion_wxyz: tuple[float, float, float, float] = (1.0, 0.0, 0.0, 0.0)

    @field_validator("quaternion_wxyz")
    @classmethod
    def normalize_quaternion(cls, value: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        magnitude = math.hypot(*value)
        if not math.isfinite(magnitude) or magnitude < 1e-12:
            raise ValueError("camera keyframe quaternion must be finite and non-zero")
        return tuple(component / magnitude for component in value)  # type: ignore[return-value]


class CameraPath(HighlightModel):
    path_id: NonBlank
    event_id: NonBlank
    viewpoint_id: NonBlank
    move: CameraMove
    keyframes: list[CameraKeyframe] = Field(min_length=2)
    phase_moves: dict[EventPhase, CameraMove]
    max_angular_speed_deg_s: float = Field(ge=0.0)
    max_angular_acceleration_deg_s2: float = Field(ge=0.0)
    max_angular_jerk_deg_s3: float = Field(ge=0.0)
    max_fov_speed_deg_s: float = Field(ge=0.0)
    horizon_error_deg: float = Field(ge=0.0)
    peak_stability_deg_s: float = Field(ge=0.0)
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"]
    issues: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_keyframes(self) -> "CameraPath":
        times = [keyframe.media_time_ns for keyframe in self.keyframes]
        if times != sorted(times) or len(set(times)) != len(times):
            raise ValueError("camera keyframes must have strictly increasing times")
        return self


class ShotQuality(HighlightModel):
    dimensions: dict[ShotQualityDimension, float]
    score: float = Field(ge=0.0, le=100.0)
    grade: Literal["preferred", "acceptable", "needs_alternative"]
    issues: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_dimensions(self) -> "ShotQuality":
        if set(self.dimensions) != set(SHOT_QUALITY_DIMENSIONS):
            raise ValueError("shot quality requires all eight dimensions")
        if any(not 0.0 <= value <= 1.0 for value in self.dimensions.values()):
            raise ValueError("shot quality dimensions must be in [0, 1]")
        return self


class ShotDesign(HighlightModel):
    shot_id: NonBlank
    event_id: NonBlank
    scheme: Literal["best_moment", "natural", "cinematic"]
    viewpoint: ViewpointSpec
    camera_path: Optional[CameraPath] = None
    quality: Optional[ShotQuality] = None
    status: Literal["CANDIDATE", "SELECTED", "REJECTED", "REWORK_REQUIRED"] = "CANDIDATE"
    reason: str = ""


class PhaseAllocation(HighlightModel):
    phase: EventPhase
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)
    ratio: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def check_range(self) -> "PhaseAllocation":
        if self.end_ns <= self.start_ns:
            raise ValueError("phase allocation must be non-empty")
        return self


class EditCut(HighlightModel):
    shot_id: NonBlank
    event_id: NonBlank
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)
    duration_ns: int = Field(gt=0)
    role: Literal["opening", "build", "peak", "reaction", "closing", "transition"]
    phase_structure: list[PhaseAllocation] = Field(min_length=1)
    transition: Literal["cut", "dissolve"] = "cut"

    @model_validator(mode="after")
    def check_range(self) -> "EditCut":
        if self.end_ns - self.start_ns != self.duration_ns:
            raise ValueError("cut duration must match its range")
        return self


class EditPlan(HighlightModel):
    plan_id: NonBlank = "highlight_edit"
    target_duration_ns: Optional[int] = Field(default=None, gt=0)
    total_duration_ns: int = Field(ge=0)
    cuts: list[EditCut] = Field(default_factory=list)
    shot_count: int = Field(ge=0)
    diversity_ratio: float = Field(ge=0.0, le=1.0)
    status: Literal["SATISFIED", "SHORTER_THAN_TARGET", "TRIMMED", "EMPTY"]
    notes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_plan(self) -> "EditPlan":
        if self.shot_count != len(self.cuts):
            raise ValueError("shot_count must match cuts")
        if self.total_duration_ns != sum(cut.duration_ns for cut in self.cuts):
            raise ValueError("total duration must match cuts")
        return self


class CriticCheck(HighlightModel):
    name: NonBlank
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"]
    value: Optional[float] = None
    limit: Optional[float] = None
    detail: str = ""


class ShotCritic(HighlightModel):
    shot_id: NonBlank
    event_id: NonBlank
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"]
    checks: list[CriticCheck] = Field(default_factory=list)
    rework_route: Literal[
        "NONE",
        "ADJUST_VIEWPOINT",
        "SMOOTH_MOTION",
        "WIDEN_FOV",
        "RETIME",
        "REBUILD_SHOT",
    ] = "NONE"
    reasons: list[str] = Field(default_factory=list)


class HighlightCritic(HighlightModel):
    status: Literal["PASS", "PASS_WITH_GAP", "FAIL"]
    shot_reports: list[ShotCritic] = Field(default_factory=list)
    duplicate_events: list[str] = Field(default_factory=list)
    unresolved_shot_ids: list[str] = Field(default_factory=list)
    rework_receipts: list[dict] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class HighlightDocument(HighlightModel):
    schema_: Literal["org.ovolab.vidovo.panoramic-highlight/1"] = Field(
        default="org.ovolab.vidovo.panoramic-highlight/1", alias="schema"
    )
    document_id: NonBlank
    asset_id: NonBlank
    source_duration_ns: int = Field(gt=0)
    scene_profile: SceneProfile
    edit_goal: EditGoal = "balanced"
    target_duration_ns: Optional[int] = Field(default=None, gt=0)
    events: list[EventCandidate] = Field(default_factory=list)
    highlights: list[Highlight] = Field(default_factory=list)
    shots: list[ShotDesign] = Field(default_factory=list)
    edit_plan: EditPlan
    critic: HighlightCritic
    status: Literal["PLANNED", "PARTIAL", "BLOCKED", "UNCHECKED"] = "PLANNED"
    provenance: str = "vidovo:panoramic-highlight-v1"
    limitations: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_unique_ids(self) -> "HighlightDocument":
        if len({event.event_id for event in self.events}) != len(self.events):
            raise ValueError("event IDs must be unique")
        if len({highlight.highlight_id for highlight in self.highlights}) != len(self.highlights):
            raise ValueError("highlight IDs must be unique")
        if len({shot.shot_id for shot in self.shots}) != len(self.shots):
            raise ValueError("shot IDs must be unique")
        event_ids = {event.event_id for event in self.events}
        if any(highlight.event_id not in event_ids for highlight in self.highlights):
            raise ValueError("highlight refers to an unknown event")
        if any(shot.event_id not in event_ids for shot in self.shots):
            raise ValueError("shot refers to an unknown event")
        return self
