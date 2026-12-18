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


def test_av_probed_rational_rate_uses_rounded_integer_ns_in_otio():
    from uep.project import Representation
    from uep.timeline import _rational_time

    time_base = TimeBase(num=667299, den=19999000)
    duration_ns = 5_972_624_681
    assert time_base.frame_to_ns(179) == duration_ns
    assert time_base.ns_to_frame_rounded(duration_ns) == 179
    with pytest.raises(ValueError, match="not frame-aligned"):
        time_base.ns_to_frame_exact(duration_ns)
    with pytest.raises(ValueError, match="not frame-aligned"):
        time_base.ns_to_frame_rounded(duration_ns + 5_000_000)

    representation = Representation(
        representation_id="representation_real_rate",
        asset_id="asset_real_rate",
        kind="rendered_shot",
        uri="file:///tmp/real-rate.mp4",
        sha256="0" * 64,
        duration_ns=duration_ns,
        width=1920,
        height=1080,
        frame_rate_num=19999000,
        frame_rate_den=667299,
    )
    rational = _rational_time(duration_ns, representation)
    assert rational.value == 179
