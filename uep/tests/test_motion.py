import math

from uep.motion import merge_candidate_events, motion_candidates
from uep.sensors import TelemetrySensorStream


def test_gyro_motion_event_is_unverified_and_time_bounded():
    samples = []
    for index in range(20):
        samples.append(
            {
                "timestamp_ms": index * 100,
                "gyro": (0, 0, 0) if index < 10 else (100, 0, 0),
                "accl": None,
                "magn": None,
            }
        )
    stream = TelemetrySensorStream.from_samples(samples)

    candidates = motion_candidates(stream)

    assert candidates
    assert candidates[0]["source_range_ns"] == [1_000_000_000, 2_000_000_000]
    assert candidates[0]["status"] == "UNVERIFIED"
    assert candidates[0]["confidence"] is None


def test_quaternion_motion_and_visual_candidates_are_merged():
    stream = TelemetrySensorStream.from_samples(
        [
            {"timestamp_ms": 0, "gyro": None, "accl": None, "magn": None, "pose_quaternion_wxyz": [1, 0, 0, 0]},
            {
                "timestamp_ms": 100,
                "gyro": None,
                "accl": None,
                "magn": None,
                "pose_quaternion_wxyz": [1, 0, 0, 0],
            },
            {
                "timestamp_ms": 300,
                "gyro": None,
                "accl": None,
                "magn": None,
                "pose_quaternion_wxyz": [math.sqrt(0.5), 0, math.sqrt(0.5), 0],
            },
        ]
    )
    motion = motion_candidates(stream)
    visual = [
        {
            "candidate_id": "visual_0001",
            "source_range_ns": [100_000_000, 300_000_000],
            "event": {"type": "visual_change"},
            "signal_strength": 0.5,
            "confidence": None,
            "evidence_refs": ["visual.jpg"],
            "status": "UNVERIFIED",
        }
    ]

    merged = merge_candidate_events([*motion, *visual])

    assert len(merged) == 1
    assert merged[0]["event"]["type"] == "sensor_motion+visual_change"
    assert merged[0]["evidence_refs"] == ["visual.jpg"]
