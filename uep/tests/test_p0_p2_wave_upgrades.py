"""Tests for P0/P2 UEP upgrades: 0-180 deg spherical visual horizon leveling & DJI .SRT/EXIF telemetry."""

from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path

import numpy as np

from uep.horizon import (
    apply_spherical_visual_horizon_leveling,
    estimate_image_horizon_tilt_deg,
    estimate_spherical_horizon_quaternion,
)
from uep.reproject import render_perspective
from uep.sensors import (
    extract_media_physical_metadata,
    estimate_solar_lighting_window,
    parse_dji_srt_telemetry,
)
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler


def _tilted_erp(width: int = 400, height: int = 200, tilt_deg: float = 52.0) -> np.ndarray:
    v = (np.arange(height, dtype=np.float64) + 0.5) / height
    u = (np.arange(width, dtype=np.float64) + 0.5) / width
    lat = (v - 0.5) * math.pi  # -Y is sky/top in uep.reproject optical convention
    lon = (u - 0.5) * (2.0 * math.pi)
    cos_l = np.cos(lat)[:, None]
    sin_l = np.sin(lat)[:, None]
    dx = cos_l * np.sin(lon)[None, :]
    dy = np.broadcast_to(sin_l, (height, width))
    th = math.radians(tilt_deg)
    # Tilted sky vector rotated from canonical sky (0, -1, 0) by tilt_deg
    dot_sky = dx * math.sin(th) + dy * (-math.cos(th))
    rgb = np.zeros((height, width, 3), dtype=np.uint8)
    rgb[dot_sky >= 0.0] = (68, 145, 238)
    rgb[dot_sky < 0.0] = (58, 128, 54)
    return rgb


def test_spherical_visual_horizon_levels_steep_tilted_mount() -> None:
    erp = _tilted_erp(400, 200, tilt_deg=56.0)
    est = estimate_spherical_horizon_quaternion(erp)
    assert est["schema"] == "uep.spherical-horizon/1"
    assert est["status"] == "ESTIMATED"
    assert abs(est["tilt_deg"] - 56.0) <= 5.0
    assert est["confidence"] >= 0.5

    cam = VirtualCamera(
        camera_id="cam_test",
        reference_frame="horizon",
        aspect_ratio=(16, 9),
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=quaternion_from_euler(0.0, 0.0, 0.0).tolist(),
                hfov_rad=math.radians(90.0),
            )
        ],
    )
    raw_view = render_perspective(erp, 240, 135, math.radians(90.0), cam.keyframes[0].quaternion_wxyz)
    raw_tilt = estimate_image_horizon_tilt_deg(raw_view)
    assert raw_tilt["abs_tilt_deg"] >= 35.0
    assert raw_tilt["status"] == "FAIL"

    leveled_cam, receipt = apply_spherical_visual_horizon_leveling(cam, erp)
    assert receipt["applied"] is True
    leveled_view = render_perspective(erp, 240, 135, math.radians(90.0), leveled_cam.keyframes[0].quaternion_wxyz)
    leveled_tilt = estimate_image_horizon_tilt_deg(leveled_view)
    assert leveled_tilt["abs_tilt_deg"] <= 5.0
    assert leveled_tilt["status"] == "PASS"


def test_dji_srt_telemetry_and_solar_lighting_window(tmp_path: Path) -> None:
    srt = tmp_path / "DJI_0001.SRT"
    srt.write_text(
        "1\n"
        "00:00:00,000 --> 00:00:01,000\n"
        "2026-06-21 10:55:00.000\n"
        "[iso : 100] [shutter : 1/240.0] [fnum : 280] [ct : 5500] [focal_len : 240] "
        "[latitude: 30.2500] [longitude: 120.1500] [rel_alt: 45.0 abs_alt: 65.0] "
        "[gb_yaw: 12.0] [gb_pitch: -25.0] [gb_roll: 0.0]\n\n"
        "2\n"
        "00:00:01,000 --> 00:00:02,000\n"
        "2026-06-21 10:55:01.000\n"
        "[iso : 100] [shutter : 1/240.0] [fnum : 280] [ct : 5500] [focal_len : 240] "
        "[latitude: 30.2501] [longitude: 120.1500] [rel_alt: 40.0 abs_alt: 60.0] "
        "[gb_yaw: 12.0] [gb_pitch: -30.0] [gb_roll: 0.0]\n",
        encoding="utf-8",
    )
    parsed = parse_dji_srt_telemetry(srt)
    assert parsed["sample_count"] == 2
    assert parsed["max_rel_alt_m"] == 45.0
    assert parsed["min_rel_alt_m"] == 40.0
    assert "aerial_dive" in parsed["maneuvers"]
    assert "high_speed_cruise" in parsed["maneuvers"]
    assert parsed["provenance"] == "MEASURED"

    meta = extract_media_physical_metadata(srt)
    assert meta["schema"] == "uep.physical-metadata/1"
    assert meta["device_kind"] == "drone_telemetry"
    assert meta["lighting"] is not None

    # HangZhou sunset golden hour check (~18:55 CST = 10:55 UTC in June)
    solar = estimate_solar_lighting_window(datetime(2026, 6, 21, 10, 55, tzinfo=timezone.utc), 30.25, 120.15)
    assert solar["lighting_window"] == "golden_hour"
    assert solar["provenance"] == "MEASURED"
