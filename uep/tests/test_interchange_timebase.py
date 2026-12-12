from fractions import Fraction

import pytest

from uep.interchange.model.timebase import (
    MICROSECONDS,
    NANOSECONDS,
    NTSC_29_97,
    PREMIERE_TICKS,
    TimeRange,
    TimeValue,
    Timebase,
)


def test_integer_frame_time_is_exact():
    timebase = Timebase(num=24)
    value = TimeValue(value=120, timebase=timebase)

    assert value.seconds == 5
    assert value.to_ns() == 5_000_000_000
    assert value.to_timebase(Timebase(num=1)).value == 5


def test_ntsc_timebase_converts_without_float_drift():
    value = TimeValue(value=30_000, timebase=NTSC_29_97)

    assert value.seconds == Fraction(1_001, 1)
    assert value.to_ns() == 1_001_000_000_000
    assert value.to_timebase(NTSC_29_97).value == 30_000


def test_microsecond_draft_time_converts_to_nanoseconds():
    value = TimeValue(value=2_500_000, timebase=MICROSECONDS)

    assert value.to_ns() == 2_500_000_000
    assert value.to_timebase(NANOSECONDS).value == 2_500_000_000


def test_premiere_tick_clock_is_rational():
    value = TimeValue(value=254_016_000_000, timebase=PREMIERE_TICKS)

    assert value.seconds == 1
    assert value.to_ns() == 1_000_000_000


def test_non_aligned_exact_conversion_raises():
    value = TimeValue(value=1, timebase=Timebase(num=24))

    with pytest.raises(ValueError):
        value.to_timebase(Timebase(num=25), rounding="exact")
    assert value.to_timebase(Timebase(num=25)).value == 1


def test_time_range_roundtrips_through_otio():
    timebase = Timebase(num=24)
    range_value = TimeRange(
        start=TimeValue(value=24, timebase=timebase),
        duration=TimeValue(value=120, timebase=timebase),
    )

    restored = TimeRange.from_otio(range_value.to_otio())

    assert restored.start.value == 24
    assert restored.duration.value == 120


def test_timebase_from_float_keeps_ntsc_rational():
    timebase = Timebase.from_rate(29.97002997002997)

    assert timebase.rate == Fraction(30_000, 1_001)
