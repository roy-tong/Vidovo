import math

import numpy as np

from uep.spatial import rotate_vector
from uep.viewpoints import follow_camera_for_track, quaternion_from_direction, viewpoint_candidates


def test_direction_to_quaternion_uses_rdf_axes():
    quaternion = quaternion_from_direction([1, 0, 0])

    np.testing.assert_allclose(rotate_vector(quaternion, [0, 0, 1]), [1, 0, 0], atol=1e-9)


def test_viewpoint_candidates_include_static_and_follow():
    report = {
        "tracks": [
            {
                "subject_id": "subject_01",
                "detection_count": 2,
                "observations": [
                    {"media_time_ns": 0, "direction_wxyz": [0, 0, 1], "observation_type": "DETECTION"},
                    {"media_time_ns": 1_000_000_000, "direction_wxyz": [1, 0, 0], "observation_type": "DETECTION"},
                ],
            }
        ]
    }

    candidates = viewpoint_candidates(report)

    assert [candidate["type"] for candidate in candidates] == ["static", "follow"]
    follow = candidates[1]["camera"]
    assert follow.camera_id == "vcam_follow_subject_01"
    assert len(follow.keyframes) == 2
    assert follow.keyframes[1].hfov_rad == math.pi / 2
    assert candidates[0]["status"] == "UNVERIFIED"
