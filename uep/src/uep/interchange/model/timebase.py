"""Exact rational time for cross-application project translation.

Floating-point seconds are forbidden on this path.  Every value is an integer
tick count at an explicit rational timebase, so a 23.976 fps project, a
microsecond-based mobile draft and Premiere's 254016000000-tick clock can be
converted without cumulative drift.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Literal, Tuple, Union

from pydantic import Field, model_validator

from uep.interchange.model.base import InteropModel

Rounding = Literal["exact", "nearest", "floor", "ceil"]

_NANOSECONDS = 1_000_000_000


def _round_fraction(value: Fraction, rounding: Rounding) -> int:
    if rounding == "exact":
        if value.denominator != 1:
            raise ValueError(f"value {value} is not an integer tick count")
        return value.numerator
    if rounding == "floor":
        return value.numerator // value.denominator
    if rounding == "ceil":
        return -((-value.numerator) // value.denominator)
    if value.denominator == 1:
        return value.numerator
    return round(value)


class Timebase(InteropModel):
    """Ticks per second expressed as an exact rational number."""

    num: int = Field(gt=0)
    den: int = Field(default=1, gt=0)

    @property
    def rate(self) -> Fraction:
        return Fraction(self.num, self.den)

    @property
    def frame_duration_ns(self) -> Fraction:
        return Fraction(_NANOSECONDS) * self.den / self.num

    def ticks_to_ns(self, ticks: int) -> int:
        return round(Fraction(ticks) * self.den * _NANOSECONDS / self.num)

    def ns_to_ticks_exact(self, media_time_ns: int) -> int:
        value = Fraction(media_time_ns) * self.num / (self.den * _NANOSECONDS)
        if value.denominator != 1:
            raise ValueError(
                f"media time {media_time_ns} ns is not aligned to timebase {self.num}/{self.den}"
            )
        return value.numerator

    def ns_to_ticks(self, media_time_ns: int, rounding: Rounding = "nearest") -> int:
        value = Fraction(media_time_ns) * self.num / (self.den * _NANOSECONDS)
        return _round_fraction(value, rounding)

    def to_dict(self) -> dict:
        return {"num": self.num, "den": self.den}

    @classmethod
    def from_rate(cls, rate: float, max_denominator: int = 1_000_000) -> "Timebase":
        if rate <= 0:
            raise ValueError("rate must be positive")
        value = Fraction(str(rate)).limit_denominator(max_denominator)
        return cls(num=value.numerator, den=value.denominator)


NANOSECONDS = Timebase(num=_NANOSECONDS)
MICROSECONDS = Timebase(num=1_000_000)
MILLISECONDS = Timebase(num=1_000)
SECONDS = Timebase(num=1)
PAL_25 = Timebase(num=25)
FILM_24 = Timebase(num=24)
NTSC_29_97 = Timebase(num=30_000, den=1_001)
NTSC_23_976 = Timebase(num=24_000, den=1_001)
PREMIERE_TICKS = Timebase(num=254_016_000_000)


class TimeValue(InteropModel):
    """An integer tick count at a rational timebase."""

    value: int
    timebase: Timebase = Field(default_factory=lambda: Timebase(num=1))

    @property
    def seconds(self) -> Fraction:
        return Fraction(self.value) / self.timebase.rate

    def to_ns(self, rounding: Rounding = "nearest") -> int:
        nanoseconds = self.seconds * _NANOSECONDS
        return _round_fraction(nanoseconds, rounding)

    def to_timebase(self, target: Timebase, rounding: Rounding = "nearest") -> "TimeValue":
        ticks = self.seconds * target.rate
        return TimeValue(value=_round_fraction(ticks, rounding), timebase=target)

    def to_seconds_float(self) -> float:
        return float(self.seconds)

    def __add__(self, other: "TimeValue") -> "TimeValue":
        other = other.to_timebase(self.timebase, rounding="exact")
        return TimeValue(value=self.value + other.value, timebase=self.timebase)

    def __sub__(self, other: "TimeValue") -> "TimeValue":
        other = other.to_timebase(self.timebase, rounding="exact")
        return TimeValue(value=self.value - other.value, timebase=self.timebase)

    def __lt__(self, other: "TimeValue") -> bool:
        return self.seconds < other.seconds

    def __le__(self, other: "TimeValue") -> bool:
        return self.seconds <= other.seconds

    def __gt__(self, other: "TimeValue") -> bool:
        return self.seconds > other.seconds

    def __ge__(self, other: "TimeValue") -> bool:
        return self.seconds >= other.seconds

    @classmethod
    def zero(cls, timebase: Timebase = SECONDS) -> "TimeValue":
        return cls(value=0, timebase=timebase)

    @classmethod
    def from_ns(cls, media_time_ns: int, timebase: Timebase, rounding: Rounding = "nearest") -> "TimeValue":
        return cls(value=timebase.ns_to_ticks(media_time_ns, rounding), timebase=timebase)

    @classmethod
    def from_seconds(cls, seconds: Union[Fraction, float, int], timebase: Timebase, rounding: Rounding = "nearest") -> "TimeValue":
        value = seconds if isinstance(seconds, Fraction) else Fraction(str(seconds))
        return cls(value=_round_fraction(value * timebase.rate, rounding), timebase=timebase)

    @classmethod
    def from_otio(cls, value, fallback_rate: float = 24.0) -> "TimeValue":
        rate = float(getattr(value, "rate", fallback_rate) or fallback_rate)
        timebase = Timebase.from_rate(rate)
        return cls(value=int(round(float(value.value))), timebase=timebase)

    def to_otio(self):
        import opentimelineio as otio

        return otio.opentime.RationalTime(
            self.value,
            float(self.timebase.rate),
        )


class TimeRange(InteropModel):
    """A non-empty half-open range ``[start, start + duration)``."""

    start: TimeValue
    duration: TimeValue

    @model_validator(mode="after")
    def validate_range(self) -> "TimeRange":
        if self.start.timebase != self.duration.timebase:
            raise ValueError("time range start and duration must share a timebase")
        if self.duration.value <= 0:
            raise ValueError("time range duration must be positive")
        return self

    @property
    def end(self) -> TimeValue:
        return TimeValue(
            value=self.start.value + self.duration.value,
            timebase=self.start.timebase,
        )

    @property
    def timebase(self) -> Timebase:
        return self.start.timebase

    def to_ns(self) -> Tuple[int, int]:
        start = self.start.to_ns()
        return start, start + self.duration.to_ns()

    def to_timebase(self, target: Timebase, rounding: Rounding = "nearest") -> "TimeRange":
        start = self.start.to_timebase(target, rounding)
        duration = self.duration.to_timebase(target, rounding)
        if rounding != "exact" and duration.value <= 0:
            duration = TimeValue(value=1, timebase=target)
        return TimeRange(start=start, duration=duration)

    def to_otio(self):
        import opentimelineio as otio

        return otio.opentime.TimeRange(
            start_time=self.start.to_otio(),
            duration=self.duration.to_otio(),
        )

    @classmethod
    def from_ns(cls, start_ns: int, end_ns: int, timebase: Timebase) -> "TimeRange":
        if end_ns <= start_ns:
            raise ValueError("range end must be greater than start")
        start = TimeValue.from_ns(start_ns, timebase)
        duration = TimeValue.from_ns(end_ns - start_ns, timebase)
        if duration.value <= 0:
            duration = TimeValue(value=1, timebase=timebase)
        return cls(start=start, duration=duration)

    @classmethod
    def from_otio(cls, value) -> "TimeRange":
        start = TimeValue.from_otio(value.start_time)
        duration = TimeValue.from_otio(value.duration, fallback_rate=value.start_time.rate)
        if duration.timebase != start.timebase:
            duration = duration.to_timebase(start.timebase)
        return cls(start=start, duration=duration)
