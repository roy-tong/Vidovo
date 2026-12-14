import math

import numpy as np
import pytest

from uep.spatial import (
    FrameGraph,
    VirtualCamera,
    VirtualCameraKeyframe,
    quaternion_from_euler,
    quaternion_multiply,
    rotate_vector,
    slerp,
)


def test_hamilton_wxyz_rotation_uses_rdf_optical_axes():
    yaw_90 = quaternion_from_euler(yaw_rad=math.pi / 2)

    np.testing.assert_allclose(rotate_vector(yaw_90, [0, 0, 1]), [1, 0, 0], atol=1e-9)
    np.testing.assert_allclose(rotate_vector(yaw_90, [1, 0, 0]), [0, 0, -1], atol=1e-9)


def test_slerp_handles_q_and_negative_q_as_same_orientation():
    q = quaternion_from_euler(yaw_rad=0.4, pitch_rad=-0.2)

    result = slerp(q, -q, 0.5)

    np.testing.assert_allclose(result, q, atol=1e-9)


def test_frame_graph_composes_parent_from_child_transforms():
    graph = FrameGraph()
    graph.add_transform("world", "rig", [1, 0, 0, 0])
    graph.add_transform("rig", "stabilized_sphere", quaternion_from_euler(yaw_rad=math.pi / 2))

    np.testing.assert_allclose(
        graph.rotate("world", "stabilized_sphere", [0, 0, 1]),
        [1, 0, 0],
        atol=1e-9,
    )
    np.testing.assert_allclose(
        graph.rotate("stabilized_sphere", "world", [1, 0, 0]),
        [0, 0, 1],
        atol=1e-9,
    )


def test_virtual_camera_interpolates_orientation_and_fov():
    camera = VirtualCamera(
        camera_id="vcam_001",
        reference_frame="stabilized_sphere",
        keyframes=[
            VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=math.pi / 2),
            VirtualCameraKeyframe(
                media_time_ns=4_000_000_000,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=math.pi / 2).tolist(),
                hfov_rad=math.radians(70),
            ),
        ],
    )

    pose = camera.at(2_000_000_000)

    assert pose.hfov_rad == pytest.approx(math.radians(80))
    np.testing.assert_allclose(rotate_vector(pose.quaternion_wxyz, [0, 0, 1]), [2**-0.5, 0, 2**-0.5], atol=1e-9)



def test_coordinate_spec_uses_y_up_and_named_frames():
    from uep.spatial import CoordinateFrameGraph

    graph = CoordinateFrameGraph()
    graph.add_frame("camera_optical", "camera_optical")
    graph.add_frame("horizon", "horizon")

    assert graph.role_of("camera_optical") == "camera_optical"
    assert graph.role_of("horizon") == "horizon"
    assert CoordinateFrameGraph.optical_up_axis() == [0, 1, 0]


def test_coordinate_frame_rejects_unknown_role():
    from uep.spatial import CoordinateFrameGraph

    with pytest.raises(ValueError, match="unknown coordinate frame role"):
        CoordinateFrameGraph().add_frame("world", "world")


def _zero_roll_quaternion(direction):
    direction = np.asarray(direction, dtype=float)
    direction /= np.linalg.norm(direction)
    return quaternion_from_euler(
        yaw_rad=math.atan2(direction[0], direction[2]),
        pitch_rad=-math.asin(direction[1]),
        roll_rad=0,
    )


def _rolled_horizon_camera(first_direction, second_direction):
    first = quaternion_multiply(
        _zero_roll_quaternion(first_direction),
        quaternion_from_euler(roll_rad=0.35),
    )
    second = quaternion_multiply(
        _zero_roll_quaternion(second_direction),
        quaternion_from_euler(roll_rad=-0.25),
    )
    return VirtualCamera(
        camera_id="vcam_horizon_render_poses",
        reference_frame="horizon",
        keyframes=[
            VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=first.tolist(), hfov_rad=1.5),
            VirtualCameraKeyframe(
                media_time_ns=1_000_000_000,
                quaternion_wxyz=second.tolist(),
                hfov_rad=1.5,
            ),
        ],
    )


@pytest.mark.parametrize(
    ("first_direction", "second_direction"),
    [
        ([0.3, 0.2, 0.9], [-0.4, 0.5, 0.8]),
        ([0.001, math.sqrt(1 - 0.001**2), 0], [-0.001, math.sqrt(1 - 0.001**2), 0]),
    ],
)
def test_horizon_camera_returns_zero_roll_forward_continuous_render_poses(
    first_direction,
    second_direction,
):
    camera = _rolled_horizon_camera(first_direction, second_direction)
    times = [0, 100_000_000, 250_000_000, 500_000_000, 750_000_000, 900_000_000, 1_000_000_000]
    forwards = []

    for media_time_ns in times:
        fraction = media_time_ns / 1_000_000_000
        pose = camera.at(media_time_ns)
        forward = rotate_vector(pose.quaternion_wxyz, [0, 0, 1])
        right = rotate_vector(pose.quaternion_wxyz, [1, 0, 0])
        expected = rotate_vector(
            slerp(
                camera.keyframes[0].quaternion_wxyz,
                camera.keyframes[1].quaternion_wxyz,
                fraction,
            ),
            [0, 0, 1],
        )
        assert np.isfinite(pose.quaternion_wxyz).all()
        assert right[1] == pytest.approx(0.0, abs=1e-9)
        np.testing.assert_allclose(forward, expected, atol=1e-9)
        forwards.append(forward)

    for first, second in zip(forwards, forwards[1:]):
        assert np.dot(first, second) > 0.9


def test_roll_virtual_camera_keeps_roll_in_stabilized_reference_frame():
    from uep.spatial import roll_virtual_camera

    camera = VirtualCamera(
        camera_id="camera",
        reference_frame="horizon",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=[1.0, 0.0, 0.0, 0.0],
                hfov_rad=math.radians(75),
            )
        ],
    )

    rolled = roll_virtual_camera(camera, 30.0)

    assert rolled.reference_frame == "stabilized_sphere"
    assert rolled.keyframes[0].quaternion_wxyz == pytest.approx(
        [math.cos(math.radians(15)), 0.0, 0.0, math.sin(math.radians(15))]
    )
