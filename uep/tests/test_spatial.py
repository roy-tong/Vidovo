import math

import numpy as np
import pytest

from uep.spatial import (
    FrameGraph,
    VirtualCamera,
    VirtualCameraKeyframe,
    quaternion_from_euler,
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
