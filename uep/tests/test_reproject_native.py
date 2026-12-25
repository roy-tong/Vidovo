from __future__ import annotations

import math
import os
import unittest
from unittest import mock

import numpy as np

from uep import reproject_native
from uep.reproject import clear_reprojection_caches, render_projection, render_perspective
from uep.spatial import quaternion_from_euler


class ReprojectNativeTest(unittest.TestCase):
    def setUp(self):
        reproject_native._reset_cache()
        clear_reprojection_caches()

    def tearDown(self):
        reproject_native._reset_cache()
        clear_reprojection_caches()

    def test_explicit_missing_library_uses_numpy_fallback(self):
        yy, xx = np.meshgrid(np.linspace(0, 1, 40), np.linspace(0, 1, 80))
        img = (np.stack((xx, yy, (xx + yy) / 2), axis=-1) * 255).astype(np.uint8)
        with mock.patch.dict(os.environ, {"UEP_NATIVE_LIBRARY": "/nonexistent/uep_native_lib.so"}):
            reproject_native._reset_cache()
            self.assertFalse(reproject_native.native_available())
            q = quaternion_from_euler(yaw_rad=0.4, pitch_rad=0.1)
            got = render_perspective(img, 96, 54, math.radians(90), q)
        self.assertEqual((54, 96, 3), got.shape)
        self.assertEqual(np.uint8, got.dtype)

    def test_native_matches_numpy_bitwise_across_projections(self):
        if not reproject_native.native_available():
            self.skipTest("optional native reproject library not built")
        yy, xx = np.meshgrid(np.arange(96, dtype=np.uint32), np.arange(160, dtype=np.uint32))
        img = np.stack(((xx * 7) % 256, (yy * 5) % 256, ((xx + yy) * 3) % 256), axis=-1).astype(np.uint8)
        lib_path = os.environ.get("UEP_NATIVE_LIBRARY")
        for proj, dist in (("rectilinear", 0.0), ("panini", 0.0), ("fisheye", 0.4), ("stereographic", 0.0)):
            for yaw in (-0.6, 0.0, 0.9):
                q = quaternion_from_euler(yaw_rad=yaw, pitch_rad=0.08, roll_rad=-0.03)
                env_py = {"UEP_REPROJECT_NATIVE": "0"}
                if lib_path:
                    env_py["UEP_NATIVE_LIBRARY"] = lib_path
                with mock.patch.dict(os.environ, env_py, clear=False):
                    reproject_native._reset_cache()
                    py = render_projection(img, 160, 90, math.radians(88), q, projection=proj, distortion=dist)
                env_rs = {"UEP_REPROJECT_NATIVE": "1"}
                if lib_path:
                    env_rs["UEP_NATIVE_LIBRARY"] = lib_path
                with mock.patch.dict(os.environ, env_rs, clear=False):
                    reproject_native._reset_cache()
                    native = render_projection(img, 160, 90, math.radians(88), q, projection=proj, distortion=dist)
                self.assertTrue(np.array_equal(py, native), f"{proj} yaw={yaw} differs")


if __name__ == "__main__":
    unittest.main()
