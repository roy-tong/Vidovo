from fractions import Fraction

import pytest

from uep.temporal import ClockAlignment, ClockAnchor, TimeBase


def test_rational_timebase_avoids_per_frame_accumulation():
    time_base = TimeBase(num=1001, den=30000)

    assert time_base.frame_duration_ns == Fraction(1001 * 1_000_000_000, 30000)
    assert time_base.frame_to_ns(1) == 33_366_667
    assert time_base.frame_to_ns(30000) == 1_001_000_000_000
    assert time_base.ns_to_frame_exact(1_001_000_000_000) == 30000


def test_non_integral_frame_position_is_rejected_for_exact_conversion():
    time_base = TimeBase(num=1001, den=30000)

    with pytest.raises(ValueError, match="not frame-aligned"):
        time_base.ns_to_frame_exact(33_366_667)


def test_clock_alignment_defaults_to_unchecked():
    alignment = ClockAlignment(source_clock="imu_raw", target_clock="media_time")

    assert alignment.status == "UNCHECKED"
    assert alignment.confidence is None
    assert alignment.residual_p95_ns is None


def test_affine_clock_fit_recovers_drift_and_offset():
    alignment = ClockAlignment.fit_affine(
        source_clock="imu_raw_us",
        anchors=[
            ClockAnchor(sensor_tick=0, media_time_ns=5_000_000),
            ClockAnchor(sensor_tick=1_000_000, media_time_ns=1_005_100_000),
            ClockAnchor(sensor_tick=2_000_000, media_time_ns=2_005_200_000),
        ],
    )

    assert alignment.alpha == pytest.approx(1000.1)
    assert alignment.beta_ns == 5_000_000
    assert alignment.to_media_ns(1_500_000) == 1_505_150_000
    assert alignment.residual_p95_ns == pytest.approx(0, abs=1)
    assert alignment.status == "ESTIMATED"


def test_nonlinear_clock_error_is_not_verified_as_affine():
    from uep.temporal import fit_verified_affine

    alignment = fit_verified_affine(
        "imu_raw_ns",
        [ClockAnchor(sensor_tick=index, media_time_ns=index + index * index * 10) for index in range(5)],
        max_residual_p95_ns=2,
    )

    assert alignment.status == "FAILED"
    assert alignment.residual_p95_ns > 2


def test_time_map_keeps_audio_optional():
    from uep.temporal import TimeMap

    time_map = TimeMap(video=ClockAlignment(source_clock="video_pts"))

    assert time_map.audio is None
    assert time_map.imu is None
    assert time_map.status == "UNCHECKED"
