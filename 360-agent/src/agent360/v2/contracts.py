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

# Section 3.2 (v1.22): 11 non-mutually-exclusive Editorial Candidate Roles
EditorialCandidateRole = Literal[
    "event_shot",
    "hero_shot",
    "establishing_shot",
    "detail_shot",
    "reaction_shot",
    "interaction_shot",
    "action_shot",
    "b_roll",
    "bridge_shot",
    "atmosphere_shot",
    "closing_shot",
]

ALL_EDITORIAL_CANDIDATE_ROLES: tuple[EditorialCandidateRole, ...] = (
    "event_shot",
    "hero_shot",
    "establishing_shot",
    "detail_shot",
    "reaction_shot",
    "interaction_shot",
    "action_shot",
    "b_roll",
    "bridge_shot",
    "atmosphere_shot",
    "closing_shot",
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


FieldProvenance = Literal["MEASURED", "MODEL_INFERRED", "USER_DECLARED", "DEFAULTED", "UNKNOWN"]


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
    event_phases: list[EventPhaseV2] = Field(default_factory=list)
    peak_time_ns: Optional[int] = Field(default=None, ge=0)
    event_value: float = Field(ge=0.0, le=100.0)
    shot_quality: float = Field(ge=0.0, le=100.0)
    calibrated_score: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    score_calibration_version: str = "1.0"
    score_provenance: Optional[str] = None
    six_dim_value: Optional[dict[str, float]] = None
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
    # VID-171: where each quality-bearing field came from. DEFAULTED and
    # UNKNOWN entries are engineering placeholders; the Film Critic must not
    # read them as observed evidence about the footage.
    field_provenance: dict[str, FieldProvenance] = Field(default_factory=dict)
    render_state: RenderStateV2 = "PLANNED"
    rendered_output_path: Optional[str] = None
    render_cost_estimate: float = Field(default=1.0, ge=0.0)
    has_dialogue: bool = False
    audio_peak_db: Optional[float] = None
    # v1.22 SEL-01..04: Three-Span decoupling (Event / Usable / Edit) & 3 decoupled values + 11 editorial roles
    event_span: Optional[TimeRangeV2] = None
    usable_span: Optional[TimeRangeV2] = None
    edit_span: Optional[TimeRangeV2] = None
    narrative_value: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    editorial_roles: list[EditorialCandidateRole] = Field(default_factory=list)
    information_complexity: float = Field(default=0.5, ge=0.0, le=1.0)
    motion_energy: float = Field(default=0.35, ge=0.0, le=1.0)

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
        # Validate monotonic nesting when explicit spans are supplied: edit_span <= usable_span <= event_span
        ev = self.event_span
        us = self.usable_span
        ed = self.edit_span
        if ev is not None and us is not None:
            if us.start_ns < ev.start_ns or us.end_ns > ev.end_ns:
                raise ValueError("usable_span must lie within event_span")
        if us is not None and ed is not None:
            if ed.start_ns < us.start_ns or ed.end_ns > us.end_ns:
                raise ValueError("edit_span must lie within usable_span")
        elif ev is not None and ed is not None:
            if ed.start_ns < ev.start_ns or ed.end_ns > ev.end_ns:
                raise ValueError("edit_span must lie within event_span")
        return self


def infer_editorial_roles(shot: CandidateShotV2) -> list[EditorialCandidateRole]:
    """SEL-02: Derive non-mutually-exclusive 11 Editorial Candidate Roles from event, visual & role cues."""
    roles: list[EditorialCandidateRole] = list(shot.editorial_roles)
    cats = set(shot.categories)
    s_roles = set(shot.shot_roles)
    scale = shot.shot_scale.upper()

    if shot.event_value >= 72.0 or "PEAK" in s_roles:
        roles.append("event_shot")
    if shot.shot_quality >= 82.0 and ("visual" in cats or "HOOK" in s_roles or scale in ("EWS", "WS")):
        roles.append("hero_shot")
    if "ESTABLISHING" in s_roles or (scale in ("EWS", "WS") and ("visual" in cats or "spatial" in cats)):
        roles.append("establishing_shot")
    if "DETAIL" in s_roles or scale in ("CU", "ECU", "DETAIL"):
        roles.append("detail_shot")
    if "REACTION" in s_roles or "emotion" in cats:
        roles.append("reaction_shot")
    if "interaction" in cats or len(shot.subject_ids) >= 2:
        roles.append("interaction_shot")
    if "ACTION" in s_roles or "action" in cats:
        roles.append("action_shot")
    if "B_ROLL" in s_roles or not shot.subject_ids:
        roles.append("b_roll")
    if "TRANSITION" in s_roles or (not shot.subject_ids and shot.motion_energy <= 0.45):
        roles.append("bridge_shot")
    if "BREATHING" in s_roles or "sensory" in cats or ("visual" in cats and not shot.subject_ids):
        roles.append("atmosphere_shot")
    if "CLOSURE" in s_roles or "memory" in cats:
        roles.append("closing_shot")
    if not roles:
        roles.append("b_roll")
    return list(dict.fromkeys(roles))


def resolve_three_spans(
    shot: CandidateShotV2,
    *,
    desired_edit_duration_ns: Optional[int] = None,
    usable_trim_range_ns: Optional[tuple[int, int]] = None,
) -> CandidateShotV2:
    """SEL-04: Decouple Event Span, Usable Span, and Edit Span on a candidate shot.

    - ``event_span``: full event window (defaults to ``source_range``).
    - ``usable_span``: editorially clean window stripped of setup/hesitation pauses.
    - ``edit_span``: actual slice allocated to this specific edit target duration.
    """
    ev_span = shot.event_span or shot.source_range
    if usable_trim_range_ns is not None:
        u0 = max(ev_span.start_ns, usable_trim_range_ns[0])
        u1 = min(ev_span.end_ns, usable_trim_range_ns[1])
        us_span = TimeRangeV2(start_ns=u0, end_ns=max(u0 + 1, u1))
    elif shot.usable_span is not None:
        us_span = shot.usable_span
    else:
        # Exclude setup/tail if phases exist, else full event_span
        active_phases = [p for p in shot.event_phases if p.phase in ("build_up", "peak", "outcome", "reaction")]
        if active_phases:
            u0 = max(ev_span.start_ns, min(p.start_ns for p in active_phases))
            u1 = min(ev_span.end_ns, max(p.end_ns for p in active_phases))
            us_span = TimeRangeV2(start_ns=u0, end_ns=max(u0 + 1, u1))
        else:
            us_span = ev_span

    if desired_edit_duration_ns is None or desired_edit_duration_ns >= us_span.duration_ns:
        ed_span = us_span
    else:
        dur = max(1, int(desired_edit_duration_ns))
        peak_ph = next((p for p in shot.event_phases if p.phase == "peak"), None)
        if peak_ph is not None:
            anchor = max(us_span.start_ns, min(us_span.end_ns, (peak_ph.start_ns + peak_ph.end_ns) // 2))
        elif shot.peak_time_ns is not None and us_span.start_ns <= shot.peak_time_ns <= us_span.end_ns:
            anchor = shot.peak_time_ns
        else:
            anchor = (us_span.start_ns + us_span.end_ns) // 2
        e0 = max(us_span.start_ns, anchor - int(round(dur * 0.40)))
        e1 = min(us_span.end_ns, e0 + dur)
        e0 = max(us_span.start_ns, e1 - dur)
        ed_span = TimeRangeV2(start_ns=e0, end_ns=max(e0 + 1, e1))

    return shot.model_copy(
        update={
            "event_span": ev_span,
            "usable_span": us_span,
            "edit_span": ed_span,
            "editorial_roles": infer_editorial_roles(shot),
        }
    )


def grade_from_score(score: float) -> ScoreGrade:
    if score >= 85.0:
        return "S"
    if score >= 70.0:
        return "A"
    if score >= 55.0:
        return "B"
    return "C"
