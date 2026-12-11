from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import List, Literal, Optional

import numpy as np
from pydantic import BaseModel, ConfigDict, Field


@dataclass(frozen=True)
class TimeBase:
    num: int
    den: int

    def __post_init__(self) -> None:
        if self.num <= 0 or self.den <= 0:
            raise ValueError("time base numerator and denominator must be positive")

    @property
    def frame_duration_ns(self) -> Fraction:
        return Fraction(self.num * 1_000_000_000, self.den)

    def frame_to_ns(self, frame: int) -> int:
        return round(frame * self.frame_duration_ns)

    def ns_to_frame_exact(self, media_time_ns: int) -> int:
        frame = Fraction(media_time_ns * self.den, self.num * 1_000_000_000)
        if frame.denominator != 1:
            raise ValueError(f"media time {media_time_ns} is not frame-aligned")
        return frame.numerator

    def ns_to_frame_rounded(self, media_time_ns: int) -> int:
        """Convert integer-ns frame timestamps for rational frame rates (e.g. 30000/1001)."""
        frame = Fraction(media_time_ns * self.den, self.num * 1_000_000_000)
        if frame.denominator == 1:
            return frame.numerator
        nearest = round(frame)
        if abs(self.frame_to_ns(nearest) - media_time_ns) <= 1:
            return nearest
        raise ValueError(f"media time {media_time_ns} is not frame-aligned")


class ClockAnchor(BaseModel):
    sensor_tick: int
    media_time_ns: int


class ClockAlignment(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_: Literal["uep.clock-alignment/1"] = Field(
        default="uep.clock-alignment/1", alias="schema"
    )
    source_clock: str
    target_clock: str = "media_time"
    model: Literal["affine"] = "affine"
    alpha: float = 1.0
    beta_ns: int = 0
    anchors: List[ClockAnchor] = Field(default_factory=list)
    residual_p95_ns: Optional[float] = None
    confidence: Optional[float] = None
    status: Literal["UNCHECKED", "ESTIMATED", "VERIFIED", "FAILED"] = "UNCHECKED"

    def to_media_ns(self, sensor_tick: int) -> int:
        return round(self.alpha * sensor_tick + self.beta_ns)

    @classmethod
    def fit_affine(cls, source_clock: str, anchors: List[ClockAnchor]) -> "ClockAlignment":
        if len(anchors) < 2:
            raise ValueError("affine clock fitting requires at least two anchors")
        x = np.array([anchor.sensor_tick for anchor in anchors], dtype=np.float64)
        y = np.array([anchor.media_time_ns for anchor in anchors], dtype=np.float64)
        if np.unique(x).size < 2:
            raise ValueError("clock anchors must contain distinct sensor ticks")
        alpha, beta = np.polyfit(x, y, 1)
        beta_ns = round(float(beta))
        residuals = y - (alpha * x + beta_ns)
        return cls(
            source_clock=source_clock,
            alpha=float(alpha),
            beta_ns=beta_ns,
            anchors=anchors,
            residual_p95_ns=float(np.percentile(np.abs(residuals), 95)),
            status="ESTIMATED",
        )


class TimeMap(BaseModel):
    schema_: Literal["uep.time-map/1"] = Field(default="uep.time-map/1", alias="schema")
    video: ClockAlignment
    audio: Optional[ClockAlignment] = None
    imu: Optional[ClockAlignment] = None
    status: Literal["UNCHECKED", "ESTIMATED", "VERIFIED", "FAILED"] = "UNCHECKED"


def fit_verified_affine(
    source_clock: str,
    anchors: List[ClockAnchor],
    max_residual_p95_ns: float,
) -> ClockAlignment:
    alignment = ClockAlignment.fit_affine(source_clock, anchors)
    if alignment.residual_p95_ns <= max_residual_p95_ns:
        return alignment.model_copy(update={"status": "VERIFIED", "confidence": 1.0})
    return alignment.model_copy(update={"status": "FAILED", "confidence": 0.0})
