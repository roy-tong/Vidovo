"""Unified Media Clock: exact conversion between PTS ticks, nanoseconds, frame indices and OTIO."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

import opentimelineio as otio


@dataclass(frozen=True)
class MediaClock:
    """Deterministic time conversion clock supporting CFR and VFR PTS streams."""

    frame_rate: Fraction
    time_base: Fraction
    first_pts: int = 0
    is_vfr: bool = False

    @classmethod
    def from_rational(
        cls,
        fps_num: int,
        fps_den: int = 1,
        *,
        time_base_num: Optional[int] = None,
        time_base_den: Optional[int] = None,
        first_pts: int = 0,
        is_vfr: bool = False,
    ) -> "MediaClock":
        fps = Fraction(fps_num, fps_den)
        if fps <= 0:
            raise ValueError("frame rate must be positive")
        if time_base_num is not None and time_base_den is not None:
            tb = Fraction(time_base_num, time_base_den)
        else:
            tb = Fraction(fps_den, fps_num)
        if tb <= 0:
            raise ValueError("time base must be positive")
        return cls(frame_rate=fps, time_base=tb, first_pts=first_pts, is_vfr=is_vfr)

    @property
    def frame_duration_ns(self) -> Fraction:
        return Fraction(1_000_000_000, 1) / self.frame_rate

    def pts_to_ns(self, pts: int) -> int:
        return round(Fraction(pts - self.first_pts) * self.time_base * 1_000_000_000)

    def ns_to_pts(self, media_time_ns: int) -> int:
        if media_time_ns < 0:
            raise ValueError("media_time_ns must be non-negative")
        return self.first_pts + round(Fraction(media_time_ns, 1_000_000_000) / self.time_base)

    def frame_to_ns(self, frame_index: int) -> int:
        if frame_index < 0:
            raise ValueError("frame_index must be non-negative")
        return round(Fraction(frame_index, 1) * self.frame_duration_ns)

    def ns_to_frame(self, media_time_ns: int) -> int:
        if media_time_ns < 0:
            raise ValueError("media_time_ns must be non-negative")
        return int(round(Fraction(media_time_ns, 1) / self.frame_duration_ns))

    def to_otio_time(self, media_time_ns: int) -> otio.opentime.RationalTime:
        rate = float(self.frame_rate)
        value = float(Fraction(media_time_ns, 1_000_000_000) * self.frame_rate)
        return otio.opentime.RationalTime(value=value, rate=rate)

    def from_otio_time(self, rational: otio.opentime.RationalTime) -> int:
        if rational.rate <= 0:
            raise ValueError("OTIO RationalTime rate must be positive")
        seconds = rational.value / rational.rate
        return round(seconds * 1_000_000_000)

    def to_otio_range(self, start_ns: int, end_ns: int) -> otio.opentime.TimeRange:
        if end_ns <= start_ns:
            raise ValueError("end_ns must be strictly greater than start_ns")
        return otio.opentime.TimeRange(
            start_time=self.to_otio_time(start_ns),
            duration=self.to_otio_time(end_ns - start_ns),
        )

    def from_otio_range(self, time_range: otio.opentime.TimeRange) -> tuple[int, int]:
        start_ns = self.from_otio_time(time_range.start_time)
        duration_ns = self.from_otio_time(time_range.duration)
        return start_ns, start_ns + duration_ns
