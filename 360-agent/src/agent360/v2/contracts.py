"""Core V2.0 contracts: 4-layer highlight hierarchy, 3 independent scores, CandidateShotV2."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent360.v2.recipes import (
    CropRecipe,
    FramingRecipeUnion,
    MotionRecipeUnion,
    QuaternionTrajectory,
    TransformTrajectory,
    ViewpointRecipe,
)

EngineKind = Literal["SPATIAL", "PLANAR"]

# Section 5.3: 12 highlight categories
HighlightCategoryV2 = Literal[
    "action",
    "achievement",
    "emotion",
    "interaction",
    "visual",
    "spatial",
    "discovery",
    "narrative",
    "knowledge",
    "dialogue",
    "sensory",
    "memory",
]

ALL_HIGHLIGHT_CATEGORIES_V2: tuple[HighlightCategoryV2, ...] = (
    "action",
    "achievement",
    "emotion",
    "interaction",
    "visual",
    "spatial",
    "discovery",
    "narrative",
    "knowledge",
    "dialogue",
    "sensory",
    "memory",
)

# Section 10.1: 12 narrative shot roles
ShotRoleV2 = Literal[
    "HOOK",
    "ESTABLISHING",
    "CONTEXT",
    "BUILD_UP",
    "ACTION",
    "PEAK",
    "REACTION",
    "DETAIL",
    "B_ROLL",
    "TRANSITION",
    "BREATHING",
    "CLOSURE",
]

ALL_SHOT_ROLES_V2: tuple[ShotRoleV2, ...] = (
    "HOOK",
    "ESTABLISHING",
    "CONTEXT",
    "BUILD_UP",
    "ACTION",
    "PEAK",
    "REACTION",
    "DETAIL",
    "B_ROLL",
    "TRANSITION",
    "BREATHING",
    "CLOSURE",
)

RenderStateV2 = Literal["PLANNED", "PREVIEW_READY", "RENDERED", "FAILED"]
ScoreGrade = Literal["S", "A", "B", "C"]


class V2Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class TimeRangeV2(V2Model):
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)

    @model_validator(mode="after")
    def check_order(self) -> "TimeRangeV2":
        if self.end_ns <= self.start_ns:
            raise ValueError("end_ns must be strictly greater than start_ns")
        return self

    @property
    def duration_ns(self) -> int:
        return self.end_ns - self.start_ns


class EventValueScore(V2Model):
    """Independent Event Value score (content, action, emotion, information)."""

    score: float = Field(ge=0.0, le=100.0)
    grade: ScoreGrade
    dimensions: dict[str, float] = Field(default_factory=dict)
    weights: dict[str, float] = Field(default_factory=dict)
    scene_profile: str = "default"
    rationale: str = ""


class ShotQualityScore(V2Model):
    """Independent Shot Quality score (composition, motion, clarity, legibility)."""

    score: float = Field(ge=0.0, le=100.0)
    grade: ScoreGrade
    dimensions: dict[str, float] = Field(default_factory=dict)
    applicable_dimensions: list[str] = Field(default_factory=list)
    rationale: str = ""


class SequenceValueScore(V2Model):
    """Independent Sequence Value score (narrative contribution, pacing, diversity)."""

    score: float = Field(ge=0.0, le=100.0)
    narrative_fit: float = Field(default=0.0, ge=0.0, le=1.0)
    diversity_gain: float = Field(default=0.0, ge=0.0, le=1.0)
    coherence_gain: float = Field(default=0.0, ge=0.0, le=1.0)
    redundancy_penalty: float = Field(default=0.0, ge=0.0, le=1.0)
    rationale: str = ""


class EventPhaseV2(V2Model):
    phase: Literal["setup", "build_up", "peak", "outcome", "reaction", "tail"]
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)

    @model_validator(mode="after")
    def check_order(self) -> "EventPhaseV2":
        if self.end_ns <= self.start_ns:
            raise ValueError("phase end_ns must exceed start_ns")
        return self


class EventDescriptorV2(V2Model):
    """Layer 1: Unified Event semantic descriptor across Spatial and Planar engines."""

    schema_: Literal["org.ovolab.vidovo.event-descriptor/2"] = Field(
        default="org.ovolab.vidovo.event-descriptor/2", alias="schema"
    )
    event_id: str
    asset_id: str
    engine: EngineKind
    categories: list[HighlightCategoryV2] = Field(min_length=1)
    scene_profile: str = "default"
    source_range: TimeRangeV2
    phases: list[EventPhaseV2] = Field(default_factory=list)
    subject_ids: list[str] = Field(default_factory=list)
    description: str = ""
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    evidence_refs: list[str] = Field(default_factory=list)
    event_value: Optional[EventValueScore] = None
    spatial_opportunity_score: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    utterance_text: Optional[str] = None
    capture_timestamp_ns: Optional[int] = None


class HighlightDescriptorV2(V2Model):
    """Layer 2: Highlight judgment separating event worthiness from shot quality."""

    schema_: Literal["org.ovolab.vidovo.highlight-descriptor/2"] = Field(
        default="org.ovolab.vidovo.highlight-descriptor/2", alias="schema"
    )
    highlight_id: str
    event_id: str
    asset_id: str
    engine: EngineKind
    categories: list[HighlightCategoryV2] = Field(min_length=1)
    event_value: EventValueScore
    retention: Literal["strong", "normal", "general"] = "normal"
    selected: bool = True
    reason: str = ""


class CandidateShotV2(V2Model):
    """Layer 3: Unified Candidate Shot interface between Spatial/Planar engines and Director."""

    schema_: Literal["org.ovolab.vidovo.candidate-shot/2"] = Field(
        default="org.ovolab.vidovo.candidate-shot/2", alias="schema"
    )
    shot_id: str
    asset_id: str
    source_path: Optional[str] = None
    projection_ref: str
    engine: EngineKind
    event_id: str
    source_range: TimeRangeV2
    handle_before_ns: int = Field(default=0, ge=0)
    handle_after_ns: int = Field(default=0, ge=0)
    event_value: float = Field(ge=0.0, le=100.0)
    shot_quality: float = Field(ge=0.0, le=100.0)
    calibrated_score: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    score_calibration_version: str = "1.0"
    event_value_detail: Optional[EventValueScore] = None
    shot_quality_detail: Optional[ShotQualityScore] = None
    sequence_value: Optional[SequenceValueScore] = None
    shot_roles: list[ShotRoleV2] = Field(default_factory=list)
    categories: list[HighlightCategoryV2] = Field(default_factory=list)
    subject_ids: list[str] = Field(default_factory=list)
    shot_scale: str = "MS"
    framing_recipe_ref: str
    motion_recipe_ref: str
    framing_recipe: Optional[FramingRecipeUnion] = None
    motion_recipe: Optional[MotionRecipeUnion] = None
    quality_evidence_refs: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    render_state: RenderStateV2 = "PLANNED"
    rendered_output_path: Optional[str] = None
    render_cost_estimate: float = Field(default=1.0, ge=0.0)
    has_dialogue: bool = False
    audio_peak_db: Optional[float] = None

    @model_validator(mode="after")
    def enforce_engine_recipe_separation(self) -> "CandidateShotV2":
        if self.engine == "SPATIAL":
            if self.framing_recipe is not None and not isinstance(self.framing_recipe, ViewpointRecipe):
                raise ValueError("SPATIAL candidate shot must use ViewpointRecipe, never CropRecipe")
            if self.motion_recipe is not None and not isinstance(self.motion_recipe, QuaternionTrajectory):
                raise ValueError("SPATIAL candidate shot must use QuaternionTrajectory, never TransformTrajectory")
        elif self.engine == "PLANAR":
            if self.framing_recipe is not None and not isinstance(self.framing_recipe, CropRecipe):
                raise ValueError("PLANAR candidate shot must use CropRecipe, never ViewpointRecipe")
            if self.motion_recipe is not None and not isinstance(self.motion_recipe, TransformTrajectory):
                raise ValueError("PLANAR candidate shot must use TransformTrajectory, never QuaternionTrajectory")
        return self


def grade_from_score(score: float) -> ScoreGrade:
    if score >= 85.0:
        return "S"
    if score >= 70.0:
        return "A"
    if score >= 55.0:
        return "B"
    return "C"
