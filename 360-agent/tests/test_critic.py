import math

import numpy as np
import pytest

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


def _perceptual_fixture(short=False):
    from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, SpatialGraph
    from agent360.spatial.planning import QualityConstraints, ShotIntent, build_shot_plan, compile_camera_trajectory

    graph = SpatialGraph(
        graph_id="graph_perceptual",
        graph_revision=1,
        asset_id="asset_perceptual",
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
        objects=[
            ObjectNode(
                object_id="person_001",
                tracks=[
                    ObjectTrack(
                        track_id="track_001",
                        observations=[
                            Observation(
                                observation_id="obs_0",
                                media_time_ns=0,
                                direction_xyz=[0, 0, 1],
                                observation_type="DETECTION",
                                status="OBSERVED",
                                provenance={"source": "fixture", "analysis_recipe_version": "v1"},
                            ),
                            Observation(
                                observation_id="obs_1",
                                media_time_ns=200_000_000 if short else 6_000_000_000,
                                direction_xyz=[1, 0, 0],
                                observation_type="DETECTION",
                                status="OBSERVED",
                                provenance={"source": "fixture", "analysis_recipe_version": "v1"},
                            ),
                        ],
                    )
                ],
            )
        ],
    )
    plan = build_shot_plan(
        graph,
        ShotIntent(
            target_subject="person_001",
            camera_action="Follow",
            quality_constraints=QualityConstraints(
                max_angular_speed_rad_s=0.5,
                min_subject_completeness=0.0,
            ),
        ),
    )
    camera = compile_camera_trajectory(plan, graph)
    return camera, plan, graph


def _textured_frame():
    indices = np.indices((32, 32)).sum(axis=0).astype(np.uint8)
    return np.repeat((indices % 2 * 255)[..., None], 3, axis=2)


def test_perceptual_qa_combines_objective_sharpness_motion_and_completeness():
    from agent360.spatial.critic import evaluate_perceptual_qa

    camera, plan, graph = _perceptual_fixture()
    report = evaluate_perceptual_qa([_textured_frame()], camera, plan, graph)

    assert report["status"] == "PASS"
    assert report["sharpness"]["status"] == "PASS"
    assert report["motion"]["status"] == "PASS"
    assert report["completeness"]["status"] == "PASS"
    assert report["sharpness"]["minimum"] > 0
    assert not report["delivery_blocking"]


def test_perceptual_sharpness_warning_is_not_deterministic_delivery_failure():
    from agent360.spatial.critic import evaluate_perceptual_qa

    camera, plan, graph = _perceptual_fixture()
    report = evaluate_perceptual_qa([np.zeros((32, 32, 3), dtype=np.uint8)], camera, plan, graph)

    assert report["status"] == "WARNING"
    assert report["sharpness"]["status"] == "WARNING"
    assert report["motion"]["status"] == "PASS"
    assert not report["delivery_blocking"]


def test_perceptual_motion_failure_blocks_delivery():
    from agent360.spatial.critic import evaluate_perceptual_qa

    camera, plan, graph = _perceptual_fixture(short=True)
    report = evaluate_perceptual_qa([_textured_frame()], camera, plan, graph)

    assert report["status"] == "FAIL"
    assert report["motion"]["status"] == "FAIL"
    assert report["delivery_blocking"]


def test_motion_critic_samples_actual_horizon_render_poses_not_keyframe_roll():
    from agent360.spatial.critic import evaluate_camera_motion

    camera = VirtualCamera(
        camera_id="vcam_render_pose_motion",
        reference_frame="horizon",
        keyframes=[
            VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5),
            VirtualCameraKeyframe(
                media_time_ns=1_000_000_000,
                quaternion_wxyz=quaternion_from_euler(roll_rad=math.pi).tolist(),
                hfov_rad=1.5,
            ),
        ],
    )

    report = evaluate_camera_motion(camera, max_angular_speed_rad_s=0.5)

    assert report["status"] == "PASS"
    assert report["max_angular_speed_rad_s"] == pytest.approx(0.0, abs=1e-9)
    assert report["sampled_pose_count"] > len(camera.keyframes)


def _horizon_probe_camera(static=False):
    first_direction = np.array([0.0001, math.sqrt(1 - 0.0001**2), 0.0])
    second_direction = np.array([
        0.01 * math.cos(2),
        math.sqrt(1 - 0.01**2),
        -0.01 * math.sin(2),
    ])
    if static:
        second_direction = first_direction

    def quaternion(direction):
        return quaternion_from_euler(
            yaw_rad=math.atan2(direction[0], direction[2]),
            pitch_rad=-math.asin(direction[1]),
            roll_rad=0,
        )

    return VirtualCamera(
        camera_id="vcam_near_pole_probe",
        reference_frame="horizon",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=quaternion(first_direction).tolist(),
                hfov_rad=1.5,
            ),
            VirtualCameraKeyframe(
                media_time_ns=100_000_000_000,
                quaternion_wxyz=quaternion(second_direction).tolist(),
                hfov_rad=1.5,
            ),
        ],
    )


def test_near_pole_reviewer_probe_cannot_fake_continuous_speed_pass():
    from agent360.spatial.critic import evaluate_camera_motion

    report = evaluate_camera_motion(_horizon_probe_camera(), max_angular_speed_rad_s=1.0)

    assert report["status"] == "FAIL"
    assert report["sampled_max_angular_speed_rad_s"] > 1.0
    assert not report["continuous_speed_certified"]
    assert report["continuous_speed_status"] == "CANNOT_CERTIFY_NEAR_POLE"
    assert any("cannot certify continuous angular speed near pole" in issue for issue in report["issues"])
    assert report["sampled_pose_count"] < 10_000


def test_static_near_pole_trajectory_is_continuous_speed_certified():
    from agent360.spatial.critic import evaluate_camera_motion

    report = evaluate_camera_motion(_horizon_probe_camera(static=True), max_angular_speed_rad_s=1.0)

    assert report["status"] == "PASS"
    assert report["sampled_max_angular_speed_rad_s"] == pytest.approx(0.0, abs=1e-9)
    assert report["continuous_speed_certified"]
    assert report["continuous_speed_status"] == "CERTIFIED"


def _direction_camera(directions, reference_frame="horizon", duration_ns=4_000_000_000):
    keyframes = []
    for index, direction in enumerate(directions):
        direction = np.asarray(direction, dtype=float)
        direction /= np.linalg.norm(direction)
        quaternion = quaternion_from_euler(
            yaw_rad=math.atan2(direction[0], direction[2]),
            pitch_rad=-math.asin(direction[1]),
            roll_rad=0,
        )
        keyframes.append(
            VirtualCameraKeyframe(
                media_time_ns=round(index * duration_ns / (len(directions) - 1)),
                quaternion_wxyz=quaternion.tolist(),
                hfov_rad=1.5,
            )
        )
    return VirtualCamera(
        camera_id="vcam_analytic_speed_boundary",
        reference_frame=reference_frame,
        keyframes=keyframes,
    )


def test_non_horizon_slerp_through_pole_uses_constant_keyframe_speed_bound():
    from agent360.spatial.critic import evaluate_camera_motion

    directions = [
        [0.0001, math.sqrt(1 - 0.0001**2), 0.0],
        [0.01 * math.cos(2), math.sqrt(1 - 0.01**2), -0.01 * math.sin(2)],
    ]
    camera = _direction_camera(directions, reference_frame="stabilized_sphere", duration_ns=100_000_000_000)

    report = evaluate_camera_motion(camera, max_angular_speed_rad_s=1.0)

    assert report["status"] == "PASS"
    assert report["continuous_speed_certified"]
    assert report["continuous_speed_status"] == "CERTIFIED"
    assert report["continuous_angular_speed_upper_bound_rad_s"] < 1.0
    assert report["sampled_max_angular_speed_rad_s"] < 1.0


def test_unlimited_horizon_near_pole_motion_passes_as_sampled_uncertified():
    from agent360.spatial.critic import evaluate_camera_motion

    report = evaluate_camera_motion(_horizon_probe_camera(), max_angular_speed_rad_s=float("inf"))

    assert report["status"] == "PASS"
    assert not report["continuous_speed_certified"]
    assert report["continuous_speed_status"] == "CANNOT_CERTIFY_NEAR_POLE"
    assert report["issues"] == []
    assert any("cannot certify continuous angular speed near pole" in note for note in report["certification_notes"])


def test_non_pole_seam_free_horizon_uses_analytic_constant_axis_bound():
    from agent360.spatial.critic import evaluate_camera_motion

    camera = _direction_camera([[0, 0, 1], [1, 0, 0]])
    report = evaluate_camera_motion(camera, max_angular_speed_rad_s=0.6)

    assert report["status"] == "PASS"
    assert report["continuous_speed_certified"]
    assert report["continuous_speed_status"] == "CERTIFIED"
    assert report["continuous_angular_speed_upper_bound_rad_s"] == pytest.approx(math.sqrt(2) * math.pi / 8)


def test_horizon_yaw_pi_seam_is_not_continuous_speed_certified():
    from agent360.spatial.critic import evaluate_camera_motion

    angle = math.radians(179)
    camera = _direction_camera(
        [
            [math.sin(angle), 0, math.cos(angle)],
            [-math.sin(angle), 0, math.cos(angle)],
        ],
        duration_ns=1_000_000_000,
    )
    report = evaluate_camera_motion(camera, max_angular_speed_rad_s=0.5)

    assert report["status"] == "FAIL"
    assert not report["continuous_speed_certified"]
    assert report["continuous_speed_status"] == "CANNOT_CERTIFY_YAW_SEAM"
    assert any("yaw seam" in issue for issue in report["issues"])


def test_horizon_pitch_path_uses_conservative_full_attitude_upper_bound():
    from agent360.spatial.critic import evaluate_camera_motion

    direction = np.asarray([1, 1, 0], dtype=float)
    direction /= np.linalg.norm(direction)
    camera = _direction_camera([[0, 0, 1], direction])

    report = evaluate_camera_motion(camera, max_angular_speed_rad_s=1.0)
    quaternion_angle = 2 * math.acos(min(1.0, abs(float(np.dot(
        camera.keyframes[0].quaternion_wxyz,
        camera.keyframes[1].quaternion_wxyz,
    )))))
    expected_upper = 2 * quaternion_angle / 4

    assert report["status"] == "PASS"
    assert report["continuous_speed_certified"]
    assert report["continuous_angular_speed_upper_bound_rad_s"] == pytest.approx(expected_upper)
    assert report["continuous_angular_speed_upper_bound_rad_s"] >= expected_upper - 1e-12


def test_nlerp_continuous_upper_bound_includes_midpoint_derivative_factor():
    from agent360.spatial.critic import evaluate_camera_motion

    theta = 0.02
    camera = VirtualCamera(
        camera_id="vcam_nlerp_bound",
        reference_frame="stabilized_sphere",
        keyframes=[
            VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5),
            VirtualCameraKeyframe(
                media_time_ns=1_000_000_000,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=theta).tolist(),
                hfov_rad=1.5,
            ),
        ],
    )
    expected_upper = 2 * math.tan(theta / 2)

    report = evaluate_camera_motion(camera, max_angular_speed_rad_s=theta * 1.00001)

    assert expected_upper > theta
    assert report["continuous_angular_speed_upper_bound_rad_s"] == pytest.approx(expected_upper)
    assert report["continuous_angular_speed_upper_bound_rad_s"] > theta
    assert report["status"] == "FAIL"
    assert report["continuous_speed_certified"]
