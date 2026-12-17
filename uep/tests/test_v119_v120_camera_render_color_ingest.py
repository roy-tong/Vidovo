"""Tests for v1.19-v1.20 UEP upgrades: easing, hold anchors, direction_lock, projections, speed curves, motion blur, color & ingest priors."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from uep.color import (
    ColorDeliveryConfig,
    build_color_ffmpeg_args,
    check_nle_aspect_letterbox,
    recommend_nle_proxy_profile,
)
from uep.ingest import discover_media, extract_camera_highlight_markers
from uep.media import EquirectangularSphericalStream
from uep.project import RenderRecipe, model_sha256, sha256_file
from uep.reproject import direction_field, render_perspective, render_projection
from uep.spatial import (
    VirtualCamera,
    VirtualCameraKeyframe,
    compose_direction_lock_pose,
    evaluate_easing,
    insert_hold_anchors,
    quaternion_from_euler,
    rotate_vector,
)
from uep.stream_render import (
    SpeedCurve,
    SpeedRampPoint,
    check_native_slowmo_support,
    render_stream_shot,
)
from uep.synthetic import create_synthetic_video


def test_easing_modes_and_hold_anchors() -> None:
    assert evaluate_easing(0.0, "ease_in_out") == 0.0
    assert evaluate_easing(0.5, "ease_in_out") == pytest.approx(0.5)
    assert evaluate_easing(1.0, "ease_in_out") == 1.0
    # Smoothstep starts slower than linear
    assert evaluate_easing(0.2, "ease_in_out") < 0.2
    assert evaluate_easing(0.8, "ease_in_out") > 0.8
    # Hold stays at 0 until the exact end
    assert evaluate_easing(0.95, "hold") == 0.0
    assert evaluate_easing(1.0, "hold") == 1.0
    # Cubic bezier monotonic in [0, 1]
    b25 = evaluate_easing(0.25, "cubic_bezier", (0.42, 0.0), (0.58, 1.0))
    b75 = evaluate_easing(0.75, "cubic_bezier", (0.42, 0.0), (0.58, 1.0))
    assert 0.0 < b25 < 0.5 < b75 < 1.0

    q0 = quaternion_from_euler(yaw_rad=0.0).tolist()
    q1 = quaternion_from_euler(yaw_rad=math.radians(60.0)).tolist()
    kfs = [
        VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=q0, hfov_rad=math.radians(90.0), easing="ease_in_out"),
        VirtualCameraKeyframe(media_time_ns=3_000_000_000, quaternion_wxyz=q1, hfov_rad=math.radians(70.0)),
    ]
    anchored = insert_hold_anchors(kfs, hold_start_ns=500_000_000, hold_end_ns=500_000_000)
    assert len(anchored) == 4
    cam = VirtualCamera(camera_id="cam_hold", keyframes=anchored)
    # Within start hold window, pose equals initial pose
    p_start = cam.at(250_000_000)
    assert p_start.hfov_rad == pytest.approx(math.radians(90.0))
    # Within end hold window, pose equals final pose
    p_end = cam.at(2_800_000_000)
    assert p_end.hfov_rad == pytest.approx(math.radians(70.0))


def test_direction_lock_follows_body_yaw_with_level_horizon() -> None:
    base_q = quaternion_from_euler(yaw_rad=0.0, pitch_rad=math.radians(-5.0), roll_rad=math.radians(20.0))
    body_q = quaternion_from_euler(yaw_rad=math.radians(45.0), pitch_rad=math.radians(15.0), roll_rad=math.radians(30.0))
    locked = compose_direction_lock_pose(base_q, body_q)
    # Forward vector should have yaw ~45 deg and right vector horizontal (y ~= 0)
    fwd = rotate_vector(locked, [0.0, 0.0, 1.0])
    right = rotate_vector(locked, [1.0, 0.0, 0.0])
    yaw_deg = math.degrees(math.atan2(float(fwd[0]), float(fwd[2])))
    assert yaw_deg == pytest.approx(45.0, abs=1.0)
    assert abs(float(right[1])) < 1e-6

    cam = VirtualCamera(
        camera_id="helmet_pov",
        reference_frame="direction_lock",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=base_q.tolist(), hfov_rad=math.radians(100.0))],
    )
    pose = cam.at(0, body_orientation_wxyz=body_q)
    fwd2 = rotate_vector(pose.quaternion_wxyz, [0.0, 0.0, 1.0])
    assert math.degrees(math.atan2(float(fwd2[0]), float(fwd2[2]))) == pytest.approx(45.0, abs=1.0)


def test_multi_projection_family_renders_valid_rgb() -> None:
    erp = direction_field(256, 128)
    q = [1.0, 0.0, 0.0, 0.0]
    rect = render_perspective(erp, 96, 54, math.radians(100.0), q)
    panini = render_projection(erp, 96, 54, math.radians(115.0), q, projection="panini")
    fish = render_projection(erp, 96, 54, math.radians(130.0), q, projection="fisheye", distortion=0.7)
    stereo = render_projection(erp, 96, 54, math.radians(220.0), q, projection="stereographic")
    for img in (rect, panini, fish, stereo):
        assert img.shape == (54, 96, 3)
        assert img.dtype == np.uint8
    # Projections must be visually distinct from standard pinhole (especially at wide-angle edges)
    assert float(np.max(np.abs(panini.astype(float) - rect.astype(float)))) >= 4.0
    assert float(np.mean(np.abs(stereo.astype(float) - rect.astype(float)))) > 5.0


def test_speed_curve_native_slowmo_and_motion_blur_render(tmp_path: Path) -> None:
    # 120fps -> 30fps supports 0.25x natively; 30fps -> 30fps needs optical flow
    ok = check_native_slowmo_support(120.0, 30.0, 0.25)
    assert ok["native_supported"] is True and ok["needs_optical_flow"] is False
    warn = check_native_slowmo_support(30.0, 30.0, 0.25)
    assert warn["native_supported"] is False and warn["needs_optical_flow"] is True

    # Speed ramp integration: 0.5x doubles output frames
    curve = SpeedCurve.constant(0.5)
    offsets = curve.sample_output_to_source_offsets(1_000_000_000, 100_000_000)
    assert len(offsets) == 20

    # Render real synthetic spherical MP4 with panini + motion blur + speed ramp + Rec.709-A tags
    src_mp4 = tmp_path / "sphere.mp4"
    create_synthetic_video(src_mp4, width=128, height=64, frame_rate=10, duration_ns=1_000_000_000)
    stream = EquirectangularSphericalStream(src_mp4)
    cam = VirtualCamera(
        camera_id="cam_panini_mb",
        projection="panini",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=0.0).tolist(),
                hfov_rad=math.radians(105.0),
                easing="ease_in_out",
            ),
            VirtualCameraKeyframe(
                media_time_ns=500_000_000,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=math.radians(40.0)).tolist(),
                hfov_rad=math.radians(95.0),
            ),
        ],
    )
    recipe = RenderRecipe(
        recipe_id="rec_mb",
        asset_id="asset_1",
        asset_sha256=sha256_file(src_mp4),
        camera_id=cam.camera_id,
        virtual_camera_sha256=model_sha256(cam),
        source_range_ns=(0, 500_000_000),
        output_width=96,
        output_height=54,
        frame_rate_num=10,
        frame_rate_den=1,
        codec="libx264",
        backend="uep_stream",
        backend_version="1.20.0",
    )
    out_mp4 = tmp_path / "out_mb.mp4"
    result = render_stream_shot(
        stream,
        cam,
        recipe,
        out_mp4,
        speed_curve=SpeedCurve(points=[SpeedRampPoint(source_offset_ns=0, speed=1.0), SpeedRampPoint(source_offset_ns=250_000_000, speed=0.5)]),
        motion_blur_samples=3,
        color_config=ColorDeliveryConfig(delivery_mode="graded_direct", color_profile="rec709a_macos"),
    )
    assert result.output_path.is_file()
    assert result.frame_count > 5
    sidecar = json.loads(out_mp4.with_suffix(".mp4.json").read_text(encoding="utf-8"))
    assert sidecar["projection"] == "panini"
    assert sidecar["motion_blur_samples"] == 3
    assert sidecar["speed_retimed"] is True


def test_color_config_nle_aspect_guard_and_ingest_priors(tmp_path: Path) -> None:
    # 10-bit Log passthrough ignores LUT and sets yuv420p10le
    log_cfg = ColorDeliveryConfig(delivery_mode="log_passthrough", bit_depth=10, lut_cube_path="/tmp/dummy.cube")
    log_args = build_color_ffmpeg_args(log_cfg)
    assert log_args["pixel_format"] == "yuv420p10le"
    assert log_args["vf_filters"] == []
    assert log_args["warnings"]

    # Direct graded mode with LUT intensity 0.6 + macOS Rec.709-A
    lut_file = tmp_path / "dlogm.cube"
    lut_file.write_text("LUT_3D_SIZE 2\n0 0 0\n", encoding="utf-8")
    graded_args = build_color_ffmpeg_args(
        ColorDeliveryConfig(
            delivery_mode="graded_direct",
            color_profile="rec709a_macos",
            lut_cube_path=str(lut_file),
            lut_intensity=0.6,
        )
    )
    assert any("blend=all_expr=" in f for f in graded_args["vf_filters"])
    assert "-color_primaries" in graded_args["color_tags"]

    # 7680x3840 (2:1 ERP) inside 7680x4320 (16:9 8K) triggers black bar warning
    lb = check_nle_aspect_letterbox(7680, 3840, 7680, 4320)
    assert lb["has_letterbox_risk"] is True
    assert lb["bar_location"] == "top_bottom"
    assert lb["recommended_fill_scale"] == pytest.approx(1.125, abs=0.01)

    proxy_mac = recommend_nle_proxy_profile(7680, 3840, platform_name="darwin")
    assert proxy_mac["proxy_codec"] == "prores_422_lt" and proxy_mac["proxy_width"] == 1920
    proxy_win = recommend_nle_proxy_profile(7680, 3840, platform_name="win32")
    assert proxy_win["proxy_codec"] == "dnxhr_lb"

    # Insta360 LRV proxy pairing + camera highlight sidecar extraction
    media_dir = tmp_path / "shoot"
    media_dir.mkdir()
    insv = media_dir / "VID_20261216_120000_00_001.insv"
    lrv = media_dir / "LRV_20261216_120000_11_001.lrv"
    insv.write_bytes(b"fake-insv")
    lrv.write_bytes(b"fake-lrv")
    (media_dir / "VID_20261216_120000_00_001.highlights.json").write_text(
        json.dumps({"markers": [{"time_s": 12.5, "label": "jump_peak"}, {"time_s": 28.0, "label": "cheer"}]}),
        encoding="utf-8",
    )
    assets = discover_media(media_dir)
    assert len(assets) == 1
    assert "proxy" in assets[0].companion_uris
    markers = extract_camera_highlight_markers(insv)
    assert len(markers) == 2
    assert markers[0]["media_time_ns"] == 12_500_000_000
    assert markers[0]["label"] == "jump_peak"
