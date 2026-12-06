import math

import pytest

from uep.spatial import quaternion_from_euler


def test_imu_normalization_reports_rate_units_and_missing_channels():
    from uep.telemetry import normalize_imu_samples

    report = normalize_imu_samples([
        {"timestamp_ms": 0, "gyro": [0, 0, 0], "accl": [0, 0, 9.8]},
        {"timestamp_ms": 10, "gyro": [0, 0, 1], "accl": None},
    ])

    assert report["sample_rate_hz"] == 100
    assert report["gyro_unit"] == "rad/s"
    assert report["accl_unit"] == "m/s^2"
    assert report["missing_accl"] == 1
    assert report["status"] == "DEGRADED"


def test_motion_features_are_candidates_not_semantic_events():
    from uep.telemetry import extract_motion_features

    features = extract_motion_features([
        {"media_time_ns": 0, "gyro": [0, 0, 0], "accl": [0, 0, 9.8]},
        {"media_time_ns": 100_000_000, "gyro": [0, 0, 2], "accl": [0, 0, 30]},
    ])

    assert features[0]["event"]["type"] == "sensor_motion"
    assert features[0]["status"] == "UNVERIFIED"
    assert features[0]["features"]["gyro_norm"] == 2
    assert features[0]["features"]["angular_acceleration"] == 20
    assert features[0]["features"]["impact"] is True


def test_imu_coordinate_transform_uses_explicit_quaternion():
    from uep.telemetry import normalize_imu_samples

    report = normalize_imu_samples(
        [{"timestamp_ms": 0, "gyro": [0, 0, 1], "accl": [0, 0, 9.8]}],
        sensor_from_body=quaternion_from_euler(yaw_rad=math.pi / 2),
    )

    assert report["samples"][0]["gyro"] == pytest.approx([1, 0, 0], abs=1e-9)
    assert report["coordinate_frame"] == "body"
