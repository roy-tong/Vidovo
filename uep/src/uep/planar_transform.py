"""UEP Planar Transform Graph: 2D crop windows, transform trajectories and validation.

Owned strictly by UEP (no dependency on agent360).
"""

from __future__ import annotations

import math
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PlanarModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class PlanarTransformKeyframe(PlanarModel):
    """Normalized 2D crop/transform keyframe in [0, 1] source-image coordinates."""

    media_time_ns: int = Field(ge=0)
    cx: float = Field(ge=0.0, le=1.0, description="Crop window horizontal center (normalized)")
    cy: float = Field(ge=0.0, le=1.0, description="Crop window vertical center (normalized)")
    width: float = Field(gt=0.0, le=1.0, description="Crop window width fraction of source")
    height: float = Field(gt=0.0, le=1.0, description="Crop window height fraction of source")
    rotation_deg: float = Field(default=0.0, ge=-45.0, le=45.0)
    stabilization_dx: float = Field(default=0.0, ge=-0.25, le=0.25)
    stabilization_dy: float = Field(default=0.0, ge=-0.25, le=0.25)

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


class PlanarTransformGraph(PlanarModel):
    schema_: Literal["uep.planar-transform-graph/1"] = Field(
        default="uep.planar-transform-graph/1", alias="schema"
    )
    transform_id: str
    asset_id: str
    source_width: int = Field(gt=0)
    source_height: int = Field(gt=0)
    output_width: int = Field(gt=0)
    output_height: int = Field(gt=0)
    framing_mode: Literal[
        "ORIGINAL_FRAMING",
        "STATIC_CROP",
        "SUBJECT_FOLLOW_CROP",
        "MULTI_SUBJECT_CROP",
        "SCENE_AWARE_CROP",
        "LETTERBOX_FIT",
        "SPLIT_LAYOUT",
        "ADAPTIVE_CROP",
    ] = "ORIGINAL_FRAMING"
    motion_mode: Literal[
        "PRESERVE",
        "STATIC_CROP",
        "DIGITAL_PUSH_IN",
        "DIGITAL_PULL_OUT",
        "CROP_PAN",
        "CROP_FOLLOW",
        "STABILIZATION",
        "RETIME",
    ] = "PRESERVE"
    keyframes: list[PlanarTransformKeyframe] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_keyframes(self) -> "PlanarTransformGraph":
        times = [kf.media_time_ns for kf in self.keyframes]
        if times != sorted(times) or len(times) != len(set(times)):
            raise ValueError("planar transform keyframes must have strictly increasing media_time_ns")
        return self

    def at(self, media_time_ns: int) -> PlanarTransformKeyframe:
        if len(self.keyframes) == 1 or media_time_ns <= self.keyframes[0].media_time_ns:
            return self.keyframes[0]
        if media_time_ns >= self.keyframes[-1].media_time_ns:
            return self.keyframes[-1]
        for first, second in zip(self.keyframes, self.keyframes[1:]):
            if first.media_time_ns <= media_time_ns <= second.media_time_ns:
                span = second.media_time_ns - first.media_time_ns
                alpha = (media_time_ns - first.media_time_ns) / span if span > 0 else 0.0
                return PlanarTransformKeyframe(
                    media_time_ns=media_time_ns,
                    cx=first.cx + alpha * (second.cx - first.cx),
                    cy=first.cy + alpha * (second.cy - first.cy),
                    width=first.width + alpha * (second.width - first.width),
                    height=first.height + alpha * (second.height - first.height),
                    rotation_deg=first.rotation_deg + alpha * (second.rotation_deg - first.rotation_deg),
                    stabilization_dx=first.stabilization_dx + alpha * (second.stabilization_dx - first.stabilization_dx),
                    stabilization_dy=first.stabilization_dy + alpha * (second.stabilization_dy - first.stabilization_dy),
                )
        return self.keyframes[-1]

    def effective_resolution_ratio(self) -> float:
        """Minimum ratio of source cropped pixels to target output pixels across keyframes."""
        ratios = []
        for kf in self.keyframes:
            src_w = kf.width * self.source_width
            src_h = kf.height * self.source_height
            ratios.append(min(src_w / self.output_width, src_h / self.output_height))
        return min(ratios) if ratios else 0.0


def validate_planar_transform(
    graph: PlanarTransformGraph,
    *,
    max_pan_speed_norm_s: float = 0.65,
    max_zoom_speed_norm_s: float = 0.50,
    min_effective_resolution_ratio: float = 0.50,
) -> dict:
    """Validate 2D crop bounds, velocity/zoom limits and effective resolution."""
    errors: list[str] = []
    warnings: list[str] = []
    max_pan_speed = 0.0
    max_zoom_speed = 0.0
    out_of_bounds_count = 0

    for kf in graph.keyframes:
        if graph.framing_mode != "LETTERBOX_FIT" and not kf.in_bounds:
            out_of_bounds_count += 1
            errors.append(
                f"crop out of bounds at {kf.media_time_ns}ns: "
                f"[{kf.left:.3f}, {kf.right:.3f}] x [{kf.top:.3f}, {kf.bottom:.3f}]"
            )

    for first, second in zip(graph.keyframes, graph.keyframes[1:]):
        dt_s = (second.media_time_ns - first.media_time_ns) / 1_000_000_000.0
        if dt_s <= 0:
            continue
        pan_speed = math.hypot(second.cx - first.cx, second.cy - first.cy) / dt_s
        zoom_speed = max(abs(second.width - first.width), abs(second.height - first.height)) / dt_s
        max_pan_speed = max(max_pan_speed, pan_speed)
        max_zoom_speed = max(max_zoom_speed, zoom_speed)

    if max_pan_speed > max_pan_speed_norm_s:
        warnings.append(
            f"crop pan speed {max_pan_speed:.3f}/s exceeds limit {max_pan_speed_norm_s:.3f}/s"
        )
    if max_zoom_speed > max_zoom_speed_norm_s:
        warnings.append(
            f"crop zoom speed {max_zoom_speed:.3f}/s exceeds limit {max_zoom_speed_norm_s:.3f}/s"
        )

    eff_ratio = graph.effective_resolution_ratio()
    is_cropped = any(kf.width < 0.99 or kf.height < 0.99 for kf in graph.keyframes)
    if eff_ratio < min_effective_resolution_ratio:
        if is_cropped:
            errors.append(
                f"effective resolution ratio {eff_ratio:.3f} below floor {min_effective_resolution_ratio:.3f}"
            )
        else:
            warnings.append(
                f"full-frame source upscaled (effective resolution ratio {eff_ratio:.3f})"
            )

    status = "FAIL" if errors else ("PASS_WITH_GAP" if warnings else "PASS")
    return {
        "status": status,
        "out_of_bounds_count": out_of_bounds_count,
        "max_pan_speed_norm_s": round(max_pan_speed, 4),
        "max_zoom_speed_norm_s": round(max_zoom_speed, 4),
        "effective_resolution_ratio": round(eff_ratio, 4),
        "errors": errors,
        "warnings": warnings,
    }
