"""Independent Blender perspective reference regression for UEP spherical reprojection (V3-01).

Compares ``uep.reproject.render_projection`` + ``uep.spatial.quaternion_from_euler``
against pre-rendered Blender Cycles/EEVEE perspective camera ground-truth images
from a synthetic 3D gallery scene (no Blender runtime or FFmpeg binary required).
"""
from __future__ import annotations

import json
import math
import struct
import zlib
from pathlib import Path

import numpy as np
import pytest

from uep.reproject import render_projection
from uep.spatial import quaternion_from_euler

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "benchmark" / "gallery_v3_01"


def _paeth_predictor(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    p = a + b - c
    pa = np.abs(p - a)
    pb = np.abs(p - b)
    pc = np.abs(p - c)
    return np.where((pa <= pb) & (pa <= pc), a, np.where(pb <= pc, b, c))


def _read_rgb_png(path: Path) -> np.ndarray:
    """Decode an 8-bit non-interlaced RGB PNG into an (H, W, 3) uint8 array (pure stdlib + numpy)."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"not a PNG file: {path}")
    pos = 8
    width = height = bit_depth = color_type = 0
    idat_chunks: list[bytes] = []
    while pos < len(data):
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk)
            if bit_depth != 8 or color_type != 2 or interlace != 0:
                raise ValueError(f"unsupported PNG format in {path}: bd={bit_depth} ct={color_type} inter={interlace}")
        elif ctype == b"IDAT":
            idat_chunks.append(chunk)
        elif ctype == b"IEND":
            break
    raw = zlib.decompress(b"".join(idat_chunks))
    bpp = 3
    stride = width * bpp
    buf = np.frombuffer(raw, dtype=np.uint8).reshape(height, stride + 1)
    out = np.zeros((height, stride), dtype=np.uint8)
    prev = np.zeros(stride, dtype=np.int16)
    for y in range(height):
        ftype = int(buf[y, 0])
        scan = buf[y, 1:].astype(np.int16)
        if ftype == 0:
            recon = scan
        elif ftype == 1:
            recon = scan.copy()
            for i in range(bpp, stride):
                recon[i] = (recon[i] + recon[i - bpp]) & 0xFF
        elif ftype == 2:
            recon = (scan + prev) & 0xFF
        elif ftype == 3:
            recon = scan.copy()
            for i in range(stride):
                left = recon[i - bpp] if i >= bpp else 0
                recon[i] = (recon[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            recon = scan.copy()
            for i in range(stride):
                a = recon[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                recon[i] = (recon[i] + pr) & 0xFF
        else:
            raise ValueError(f"unknown PNG filter type {ftype}")
        out[y] = recon.astype(np.uint8)
        prev = recon
    return out.reshape(height, width, 3)


def _orange_pillar_and_blue_sphere_row225(img: np.ndarray) -> tuple[int, int, int]:
    """Locate the orange pillar [left_x, right_x] and occluded blue sphere pixel count on row 225."""
    r, g, b = img[225].astype(np.float64).T
    orange_xs = np.where((r > 115) & (r > 1.8 * g) & (r > 2.25 * b))[0]
    assert orange_xs.size > 0, "orange pillar not detected on row 225"
    runs = np.split(orange_xs, np.where(np.diff(orange_xs) != 1)[0] + 1)
    longest = max(runs, key=len)
    blue_count = int(((b > 90) & (b > 1.6 * g) & (b > 2.0 * r)).sum())
    return int(longest[0]), int(longest[-1]), blue_count


@pytest.mark.skipif(not (FIXTURE_DIR / "Panorama.png").is_file(), reason="gallery_v3_01 fixture not present")
def test_uep_reprojection_matches_blender_perspective_reference_v3_01():
    pano = _read_rgb_png(FIXTURE_DIR / "Panorama.png")
    assert pano.shape == (1536, 3072, 3)
    baseline = json.loads((FIXTURE_DIR / "measurements.json").read_text(encoding="utf-8"))

    for yaw_deg in (0, 90, 180):
        rendered = render_projection(
            pano,
            800,
            450,
            math.radians(86.0),
            quaternion_from_euler(math.radians(yaw_deg)),
        )
        assert rendered.shape == (450, 800, 3)
        ref = _read_rgb_png(FIXTURE_DIR / f"direct_{yaw_deg:03d}.png")
        assert ref.shape == (450, 800, 3)
        mae = float(np.abs(rendered.astype(np.float64) - ref.astype(np.float64)).mean())
        assert mae <= 5.0, f"yaw {yaw_deg}° MAE {mae:.3f} exceeded 5.0"
        assert abs(mae - float(baseline[str(yaw_deg)]["mae"])) <= 0.25

        if yaw_deg == 180:
            uep_l, uep_r, uep_blue = _orange_pillar_and_blue_sphere_row225(rendered)
            ref_l, ref_r, ref_blue = _orange_pillar_and_blue_sphere_row225(ref)
            assert abs(uep_l - ref_l) <= 2, f"left edge mismatch: UEP={uep_l} vs Blender={ref_l}"
            assert abs(uep_r - ref_r) <= 2, f"right edge mismatch: UEP={uep_r} vs Blender={ref_r}"
            assert uep_blue == 0 and ref_blue == 0

    # Physical 1m camera shift exposes the occluded blue sphere behind the orange pillar
    shifted = _read_rgb_png(FIXTURE_DIR / "shifted_1m.png")
    _sh_l, _sh_r, sh_blue = _orange_pillar_and_blue_sphere_row225(shifted)
    assert sh_blue >= 50, f"expected shifted camera to reveal occluded blue sphere, got {sh_blue} px"

    # Negative test: intentionally reversed yaw (-90° vs +90° reference) must fail MAE check
    wrong_yaw = render_projection(
        pano,
        800,
        450,
        math.radians(86.0),
        quaternion_from_euler(math.radians(-90.0)),
    )
    ref_90 = _read_rgb_png(FIXTURE_DIR / "direct_090.png")
    wrong_mae = float(np.abs(wrong_yaw.astype(np.float64) - ref_90.astype(np.float64)).mean())
    assert wrong_mae > 15.0, f"reversed yaw negative test unexpectedly matched (MAE={wrong_mae:.3f})"
