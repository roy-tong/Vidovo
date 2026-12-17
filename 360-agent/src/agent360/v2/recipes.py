"""Typed render recipes enforcing strict separation between Spatial and Planar cinematography.

Spatial uses ViewpointRecipe + QuaternionTrajectory.
Planar uses CropRecipe + TransformTrajectory.
The two models can never be mixed inside a single shot plan.
"""

from __future__ import annotations

import math
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RecipeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


# --- Spatial (360 / Panoramic) Recipes ---


SpatialViewpointType = Literal[
    "subject_view",
    "pov_view",
    "reaction_view",
    "environmental_view",
    "relationship_view",
    "reveal_view",
]

SpatialMotionType = Literal[
    "static",
    "pan_tilt",
    "zoom",
    "follow",
    "reveal",
    "attention_switch",
    "counter_rotation",
    "rhythm_move",
    "little_planet_transition",
]


class ViewpointRecipe(RecipeModel):
    schema_: Literal["org.ovolab.vidovo.viewpoint-recipe/2"] = Field(
        default="org.ovolab.vidovo.viewpoint-recipe/2", alias="schema"
    )
    recipe_kind: Literal["spatial_viewpoint"] = "spatial_viewpoint"
    recipe_id: str
    viewpoint_type: SpatialViewpointType = "subject_view"
    direction_xyz: tuple[float, float, float] = (0.0, 0.0, 1.0)
    yaw_deg: float = 0.0
    pitch_deg: float = 0.0
    roll_deg: float = 0.0
    hfov_deg: float = Field(default=90.0, gt=15.0, lt=165.0)
    vfov_deg: float = Field(default=58.0, gt=10.0, lt=150.0)
    ifov_rad_per_px: Optional[float] = Field(default=None, gt=0.0)
    effective_sampling_ratio: float = Field(default=1.0, ge=0.0)
    aspect_ratio: str = "16:9"
    projection_mode: Literal["rectilinear", "stereographic", "pannini", "panini", "fisheye"] = "rectilinear"
    distortion: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator("direction_xyz")
    @classmethod
    def normalize_dir(cls, value: tuple[float, float, float]) -> tuple[float, float, float]:
        norm = math.hypot(*value)
        if norm < 1e-12:
            raise ValueError("direction_xyz must be non-zero")
        return (value[0] / norm, value[1] / norm, value[2] / norm)


KeyframeEasing = Literal["linear", "ease_in_out", "ease_in", "ease_out", "cubic_bezier", "hold"]


class QuaternionKeyframe(RecipeModel):
    media_time_ns: int = Field(ge=0)
    quaternion_wxyz: tuple[float, float, float, float] = (1.0, 0.0, 0.0, 0.0)
    hfov_deg: float = Field(default=90.0, gt=15.0, lt=165.0)
    easing: KeyframeEasing = "ease_in_out"

    @field_validator("quaternion_wxyz")
    @classmethod
    def normalize_quat(cls, value: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        norm = math.hypot(*value)
        if norm < 1e-12:
            raise ValueError("quaternion must be non-zero")
        return tuple(c / norm for c in value)  # type: ignore[return-value]


class QuaternionTrajectory(RecipeModel):
    schema_: Literal["org.ovolab.vidovo.quaternion-trajectory/2"] = Field(
        default="org.ovolab.vidovo.quaternion-trajectory/2", alias="schema"
    )
    motion_kind: Literal["quaternion_trajectory"] = "quaternion_trajectory"
    motion_id: str
    motion_type: SpatialMotionType = "follow"
    reference_frame: Literal["original_sphere", "stabilized_sphere", "horizon", "direction_lock"] = "horizon"
    keyframes: list[QuaternionKeyframe] = Field(min_length=1)
    max_angular_speed_deg_s: float = Field(default=0.0, ge=0.0)
    horizon_locked: bool = True

    @model_validator(mode="after")
    def validate_times(self) -> "QuaternionTrajectory":
        times = [kf.media_time_ns for kf in self.keyframes]
        if times != sorted(times) or len(times) != len(set(times)):
            raise ValueError("quaternion trajectory keyframes must have strictly increasing media_time_ns")
        return self


# --- Planar (Flat 2D) Recipes ---


PlanarCompositionType = Literal[
    "center",
    "rule_of_thirds",
    "lead_room_gaze",
    "motion_lead_room",
    "symmetry",
    "leading_lines",
    "relationship",
    "negative_space",
]

PlanarAspectStrategy = Literal[
    "ORIGINAL_FRAMING",
    "STATIC_CROP",
    "SUBJECT_FOLLOW_CROP",
    "MULTI_SUBJECT_CROP",
    "SCENE_AWARE_CROP",
    "LETTERBOX_FIT",
    "SPLIT_LAYOUT",
    "ADAPTIVE_CROP",
]

PlanarMotionType = Literal[
    "PRESERVE",
    "STATIC_CROP",
    "DIGITAL_PUSH_IN",
    "DIGITAL_PULL_OUT",
    "CROP_PAN",
    "CROP_FOLLOW",
    "STABILIZATION",
    "RETIME",
]


class CropBox(RecipeModel):
    """Normalized crop window in [0, 1] source coordinates."""

    cx: float = Field(default=0.5, ge=0.0, le=1.0)
    cy: float = Field(default=0.5, ge=0.0, le=1.0)
    width: float = Field(default=1.0, gt=0.0, le=1.0)
    height: float = Field(default=1.0, gt=0.0, le=1.0)
    rotation_deg: float = Field(default=0.0, ge=-45.0, le=45.0)

    @property
    def left(self) -> float:
        return self.cx - self.width / 2.0

    @property
    def right(self) -> float:
        return self.cx + self.width / 2.0

    @property
    def top(self) -> float:
        return self.cy - self.height / 2.0

    @property
    def bottom(self) -> float:
        return self.cy + self.height / 2.0

    @property
    def in_bounds(self) -> bool:
        eps = 1e-6
        return (
            self.left >= -eps
            and self.right <= 1.0 + eps
            and self.top >= -eps
            and self.bottom <= 1.0 + eps
        )


class CropRecipe(RecipeModel):
    schema_: Literal["org.ovolab.vidovo.crop-recipe/2"] = Field(
        default="org.ovolab.vidovo.crop-recipe/2", alias="schema"
    )
    recipe_kind: Literal["planar_crop"] = "planar_crop"
    recipe_id: str
    strategy: PlanarAspectStrategy = "ORIGINAL_FRAMING"
    composition_type: PlanarCompositionType = "rule_of_thirds"
    preserve_original_framing: bool = True
    crop: CropBox = Field(default_factory=CropBox)
    target_aspect_ratio: str = "16:9"
    effective_resolution_ratio: float = Field(default=1.0, ge=0.0)
    subject_safety_margin: float = Field(default=1.0, ge=0.0, le=1.0)
    letterbox_background: Optional[Literal["black", "blur", "edge_extend"]] = None
    split_panels: list[CropBox] = Field(default_factory=list)


class TransformKeyframe(RecipeModel):
    media_time_ns: int = Field(ge=0)
    cx: float = Field(ge=0.0, le=1.0)
    cy: float = Field(ge=0.0, le=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)
    rotation_deg: float = Field(default=0.0, ge=-45.0, le=45.0)
    speed_factor: float = Field(default=1.0, gt=0.1, le=8.0)


class TransformTrajectory(RecipeModel):
    schema_: Literal["org.ovolab.vidovo.transform-trajectory/2"] = Field(
        default="org.ovolab.vidovo.transform-trajectory/2", alias="schema"
    )
    motion_kind: Literal["transform_trajectory"] = "transform_trajectory"
    motion_id: str
    motion_type: PlanarMotionType = "PRESERVE"
    preserve_native_motion: bool = True
    stabilization_strength: float = Field(default=0.0, ge=0.0, le=1.0)
    keyframes: list[TransformKeyframe] = Field(min_length=1)
    max_pan_speed_norm_s: float = Field(default=0.0, ge=0.0)
    max_zoom_speed_norm_s: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def validate_times(self) -> "TransformTrajectory":
        times = [kf.media_time_ns for kf in self.keyframes]
        if times != sorted(times) or len(times) != len(set(times)):
            raise ValueError("transform trajectory keyframes must have strictly increasing media_time_ns")
        return self


FramingRecipeUnion = Annotated[
    Union[ViewpointRecipe, CropRecipe],
    Field(discriminator="recipe_kind"),
]

MotionRecipeUnion = Annotated[
    Union[QuaternionTrajectory, TransformTrajectory],
    Field(discriminator="motion_kind"),
]


class SpatialRenderPlanV2(RecipeModel):
    schema_: Literal["org.ovolab.vidovo.spatial-render-plan/2"] = Field(
        default="org.ovolab.vidovo.spatial-render-plan/2", alias="schema"
    )
    plan_kind: Literal["SPATIAL"] = "SPATIAL"
    shot_id: str
    asset_id: str
    source_range_ns: tuple[int, int]
    output_width: int = Field(gt=0)
    output_height: int = Field(gt=0)
    framing: ViewpointRecipe
    motion: QuaternionTrajectory


class PlanarRenderPlanV2(RecipeModel):
    schema_: Literal["org.ovolab.vidovo.planar-render-plan/2"] = Field(
        default="org.ovolab.vidovo.planar-render-plan/2", alias="schema"
    )
    plan_kind: Literal["PLANAR"] = "PLANAR"
    shot_id: str
    asset_id: str
    source_range_ns: tuple[int, int]
    output_width: int = Field(gt=0)
    output_height: int = Field(gt=0)
    framing: CropRecipe
    motion: TransformTrajectory


TypedRenderPlanV2 = Annotated[
    Union[SpatialRenderPlanV2, PlanarRenderPlanV2],
    Field(discriminator="plan_kind"),
]
