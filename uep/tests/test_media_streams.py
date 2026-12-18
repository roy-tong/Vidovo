from fractions import Fraction

import av
import numpy as np

from uep.media import EquirectangularSphericalStream, EmptySensorStream
from uep.synthetic import create_synthetic_video


def test_real_spherical_video_preserves_pts_and_decodes_changing_frames(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=2_000_000_000)

    with EquirectangularSphericalStream(source) as stream:
        assert stream.width == 128
        assert stream.height == 64
        assert stream.has_audio
        assert stream.frame_rate == Fraction(4, 1)
        first = stream.read_frame(0)
        later = stream.read_frame(1_000_000_000)
        assert first.media_time_ns == 0
        assert first.pts_ticks is not None
        assert first.time_base is not None
        assert not np.array_equal(first.rgb, later.rgb)
        assert [frame.media_time_ns for frame in stream.iter_frames()] == [
            0,
            250_000_000,
            500_000_000,
            750_000_000,
            1_000_000_000,
            1_250_000_000,
            1_500_000_000,
            1_750_000_000,
        ]


def test_missing_sensor_data_is_explicit(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=1_000_000_000)

    with EquirectangularSphericalStream(source) as stream:
        sensors = stream.sensor_stream

    assert isinstance(sensors, EmptySensorStream)
    assert sensors.status == "UNAVAILABLE"
    assert sensors.clock_alignment.status == "UNCHECKED"
    assert sensors.read_range(0, 1_000_000_000) == []


def test_repeated_frame_read_uses_cache_without_reopening(monkeypatch, tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    stream = EquirectangularSphericalStream(source)
    calls = 0
    original_open = av.open

    def counted_open(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original_open(*args, **kwargs)

    monkeypatch.setattr(av, "open", counted_open)
    first = stream.read_frame(400_000_000)
    second = stream.read_frame(400_000_000)

    assert calls == 1
    np.testing.assert_array_equal(first.rgb, second.rgb)
    stream.clear_frame_cache()
    stream.read_frame(400_000_000)
    assert calls == 2


def test_iter_frames_can_reformat_in_decoder_without_changing_media_time(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=1_000_000_000)

    with EquirectangularSphericalStream(source) as stream:
        frames = list(stream.iter_frames(output_width=64, output_height=32))

    assert len(frames) == 4
    assert [frame.media_time_ns for frame in frames] == [0, 250_000_000, 500_000_000, 750_000_000]
    assert all(frame.rgb.shape == (32, 64, 3) for frame in frames)
    assert all(frame.pts_ticks is not None for frame in frames)
