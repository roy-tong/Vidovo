"""Optional ctypes loader for the native bilinear LUT sampling kernel.

Pure NumPy remains the fallback whenever the shared library is absent or disabled.
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Optional

import numpy as np

_LIB_HANDLE = None
_LIB_FN = None
_LIB_TRIED = False


def _reset_cache() -> None:
    global _LIB_HANDLE, _LIB_FN, _LIB_TRIED
    _LIB_HANDLE = None
    _LIB_FN = None
    _LIB_TRIED = False


def _library_filename() -> str:
    if sys.platform == "darwin":
        return "libuep_reproject_native.dylib"
    if sys.platform.startswith("win"):
        return "uep_reproject_native.dll"
    return "libuep_reproject_native.so"


def _native_enabled() -> bool:
    return os.environ.get("UEP_REPROJECT_NATIVE", "auto").strip().lower() not in ("0", "false", "off", "python")


def _candidate_paths() -> list:
    explicit = os.environ.get("UEP_NATIVE_LIBRARY", "").strip()
    if explicit:
        return [Path(explicit).expanduser()]
    fname = _library_filename()
    here = Path(__file__).resolve()
    return [
        here.parent / "_native" / fname,
        here.parents[2] / "native" / "reproject" / "target" / "release" / fname,
    ]


def _load_function():
    global _LIB_HANDLE, _LIB_FN, _LIB_TRIED
    if _LIB_TRIED:
        return _LIB_FN
    _LIB_TRIED = True
    if not _native_enabled():
        return None
    for candidate in _candidate_paths():
        if not candidate.is_file():
            continue
        try:
            lib = ctypes.CDLL(str(candidate))
            fn = lib.uep_sample_bilinear_u8
            u8p = ctypes.POINTER(ctypes.c_uint8)
            i32p = ctypes.POINTER(ctypes.c_int32)
            f32p = ctypes.POINTER(ctypes.c_float)
            fn.restype = ctypes.c_int
            fn.argtypes = [
                u8p, u8p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                i32p, i32p, i32p, i32p, f32p, f32p,
            ]
            _LIB_HANDLE = lib
            _LIB_FN = fn
            return fn
        except (OSError, AttributeError):
            continue
    return None


def native_available() -> bool:
    return _load_function() is not None


def sample_bilinear_lut_u8(image: np.ndarray, lut) -> Optional[np.ndarray]:
    fn = _load_function()
    if fn is None:
        return None
    img = np.ascontiguousarray(image, dtype=np.uint8)
    if img.ndim != 3 or img.shape[2] != 3:
        return None
    x0, x1, y0, y1, fx, fy = [np.ascontiguousarray(a) for a in lut]
    out_h, out_w = int(x0.shape[0]), int(x0.shape[1])
    if fx.size != out_h * out_w or fy.size != out_h * out_w or x0.size != out_h * out_w:
        return None
    out = np.empty((out_h, out_w, 3), dtype=np.uint8)
    u8p = ctypes.POINTER(ctypes.c_uint8)
    i32p = ctypes.POINTER(ctypes.c_int32)
    f32p = ctypes.POINTER(ctypes.c_float)
    rc = fn(
        img.ctypes.data_as(u8p),
        out.ctypes.data_as(u8p),
        int(img.shape[1]),
        int(img.shape[0]),
        out_w,
        out_h,
        x0.ctypes.data_as(i32p),
        x1.ctypes.data_as(i32p),
        y0.ctypes.data_as(i32p),
        y1.ctypes.data_as(i32p),
        fx.ctypes.data_as(f32p),
        fy.ctypes.data_as(f32p),
    )
    if rc != 0:
        raise RuntimeError("native reproject sampling kernel failed with code %d" % rc)
    return out
