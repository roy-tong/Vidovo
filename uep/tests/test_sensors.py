from uep.sensors import TelemetrySensorStream


def test_sensor_stream_preserves_raw_time_and_unchecked_clock_status():
    stream = TelemetrySensorStream.from_samples(
        [
            {"timestamp_ms": -1.5, "gyro": (1, 2, 3), "accl": (4, 5, 6), "magn": None},
            {"timestamp_ms": 1.5, "gyro": (7, 8, 9), "accl": (10, 11, 12), "magn": None},
        ]
    )

    samples = stream.read_range(-2_000_000, 1_000_000)

    assert stream.status == "AVAILABLE"
    assert len(samples) == 1
    assert samples[0]["media_time_ns"] == -1_500_000
    assert samples[0]["gyro"] == [1, 2, 3]
    assert samples[0]["clock_status"] == "UNCHECKED"
    assert stream.read_range(0, 2_000_000)[0]["media_time_ns"] == 1_500_000
