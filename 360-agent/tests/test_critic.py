import math

import numpy as np

from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler


def test_sharpness_metric_does_not_use_user_preference():
    from agent360.spatial.critic import compute_sharpness

    blurred = np.zeros((32, 32, 3), dtype=np.uint8)
    textured = np.indices((32, 32)).sum(axis=0).astype(np.uint8)
    textured = np.repeat((textured % 2 * 255)[..., None], 3, axis=2)

    assert compute_sharpness(textured) > compute_sharpness(blurred)


def test_motion_critic_detects_camera_jump():
    from agent360.spatial.critic import evaluate_camera_motion

    camera = VirtualCamera(
        camera_id="vcam_critic",
        keyframes=[
            VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5),
            VirtualCameraKeyframe(
                media_time_ns=100_000_000,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=math.pi).tolist(),
                hfov_rad=1.5,
            ),
        ],
    )
    report = evaluate_camera_motion(camera, max_angular_speed_rad_s=1.0)

    assert report["status"] == "FAIL"
    assert report["max_angular_speed_rad_s"] > 1.0
    assert "angular_speed" in report["issues"][0]
