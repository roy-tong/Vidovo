"""Tests for UEP P0-P2 upgrades: 29.97fps alignment, IMU horizon lock, salient perception, proxy/highres & GoPro .360."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from uep.horizon import (
    apply_horizon_leveling,
    estimate_image_horizon_tilt_deg,
    level_quaternion_from_pose,
)
from uep.ingest import SourceAsset, discover_media
from uep.perception import (
    SalientMotionDetector,
    compute_frame_fingerprint,
    detect_spherical_subjects_v2,
    visual_similarity,
)
from uep.raw_workflow import build_proxy_sphere, render_highres_sphere_segment
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler
from uep.synthetic import create_synthetic_video
from uep.temporal import TimeBase


def test_rational_29_97fps_frame_alignment_roundtrip():
    tb = TimeBase(num=1001, den=30000)
    for frame in (0, 1, 2, 10, 29, 30, 100, 1000):
        t_ns = tb.frame_to_ns(frame)
        assert tb.ns_to_frame_rounded(t_ns) == frame
    # Non-frame-aligned timestamp must still raise ValueError.
    with pytest.raises(ValueError, match="not frame-aligned"):
        tb.ns_to_frame_rounded(tb.frame_to_ns(5) + 5_000_000)


def test_imu_horizon_leveling_from_pose_and_accel_gyro():
    # Camera rolled by 45 degrees.
    tilted_pose = quaternion_from_euler(yaw_rad=0.2, pitch_rad=0.0, roll_rad=math.radians(45.0))
    q_level = level_quaternion_from_pose(tilted_pose)
    corr_deg = math.degrees(2.0 * math.acos(min(1.0, abs(float(q_level[0])))))
    assert 44.0 <= corr_deg <= 46.0

    cam = VirtualCamera(
        camera_id="v_test",
        aspect_ratio=(16, 9),
        keyframes=[
            VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.4),
            VirtualCameraKeyframe(media_time_ns=1_000_000_000, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.4),
        ],
    )
    samples = [
        {"media_time_ns": 0, "pose_quaternion_wxyz": tilted_pose.tolist()},
        {"media_time_ns": 1_000_000_000, "pose_quaternion_wxyz": tilted_pose.tolist()},
    ]
    leveled, receipt = apply_horizon_leveling(cam, samples)
    assert receipt["status"] == "APPLIED"
    assert receipt["max_correction_deg"] > 40.0
    assert leveled.keyframes[0].quaternion_wxyz != cam.keyframes[0].quaternion_wxyz

    # Also test accel+gyro complementary path (tilted gravity vector 35 deg).
    rad = math.radians(35.0)
    imu_samples = [
        {"media_time_ns": i * 100_000_000, "accl": [math.sin(rad), math.cos(rad), 0.0], "gyro": [0.0, 0.0, 0.0]}
        for i in range(11)
    ]
    _, imu_receipt = apply_horizon_leveling(cam, imu_samples)
    assert imu_receipt["status"] == "APPLIED"
    assert 33.0 <= imu_receipt["max_correction_deg"] <= 37.0


def test_visual_horizon_tilt_detector_catches_tilted_sky_boundary():
    h, w = 180, 320
    # Level horizon: top blue sky, bottom green grass.
    level_img = np.zeros((h, w, 3), dtype=np.uint8)
    level_img[: h // 2, :] = [90, 160, 240]
    level_img[h // 2 :, :] = [60, 140, 50]
    res_level = estimate_image_horizon_tilt_deg(level_img)
    assert res_level["status"] == "PASS"
    assert res_level["abs_tilt_deg"] < 3.0

    # Tilted 35-deg horizon line.
    yy, xx = np.mgrid[0:h, 0:w]
    tilted_sky = (yy - h / 2.0) < math.tan(math.radians(35.0)) * (xx - w / 2.0)
    tilted_img = np.zeros((h, w, 3), dtype=np.uint8)
    tilted_img[tilted_sky] = [90, 160, 240]
    tilted_img[~tilted_sky] = [60, 140, 50]
    res_tilted = estimate_image_horizon_tilt_deg(tilted_img)
    assert res_tilted["status"] == "FAIL"
    assert 30.0 <= res_tilted["abs_tilt_deg"] <= 40.0


def test_salient_detector_suppresses_sky_and_finds_moving_foreground():
    h, w = 108, 192
    # Pure blue sky + bright white cloud -> should produce 0 detections (no longer chases clouds!).
    sky_view = np.zeros((h, w, 3), dtype=np.uint8)
    sky_view[:70, :] = [100, 170, 245]
    sky_view[10:40, 40:120] = [250, 250, 250]  # bright white cloud
    sky_view[70:, :] = [70, 80, 70]  # flat ground
    detector = SalientMotionDetector()
    assert detector.detect_view(sky_view, sky_view) == []

    # Add a textured moving subject in lower/middle ground.
    prev_view = sky_view.copy()
    curr_view = sky_view.copy()
    curr_view[55:85, 80:110] = [210, 60, 40]
    curr_view[60:80, 85:105:2] = [30, 30, 30]
    dets = detector.detect_view(curr_view, prev_view)
    assert len(dets) >= 1
    assert dets[0]["label"] == "salient_foreground"

    # Visual fingerprint similarity.
    fp_a = compute_frame_fingerprint(sky_view)
    fp_b = compute_frame_fingerprint(curr_view)
    fp_same = compute_frame_fingerprint(sky_view.copy())
    assert visual_similarity(fp_a, fp_same) > 0.999
    assert visual_similarity(fp_a, fp_b) < 0.999


def test_gopro_360_discovery_and_two_stage_proxy_and_highres_segment(tmp_path):
    gopro_file = tmp_path / "GS010001.360"
    gopro_file.write_bytes(b"placeholder")
    assets = discover_media(tmp_path)
    assert any(a.brand == "gopro" and a.source_format == "360" for a in assets)

    # Verify two-stage proxy + targeted highres segment on a synthetic stitched MP4.
    src = tmp_path / "sphere.mp4"
    create_synthetic_video(src, width=320, height=160, frame_rate=10, duration_ns=2_000_000_000, cut_frame_index=5)
    asset = SourceAsset(
        asset_id="sphere", brand="generic", source_format="mp4",
        source_uris=[src.as_uri()], size_bytes=src.stat().st_size,
    )
    proxy_receipt = build_proxy_sphere(asset, tmp_path / "proxy", proxy_fps=2.0, width=160)
    assert proxy_receipt["status"] == "PASS"
    assert Path(proxy_receipt["proxy_sphere"]).is_file()
    assert proxy_receipt["frame_count"] == 4

    hi_receipt = render_highres_sphere_segment(
        asset, tmp_path / "hi", start_ns=500_000_000, end_ns=1_500_000_000, width=320, frame_rate=10.0,
    )
    assert hi_receipt["status"] == "PASS"
    assert Path(hi_receipt["segment_sphere"]).is_file()
    assert hi_receipt["dimensions"] == [320, 160]
