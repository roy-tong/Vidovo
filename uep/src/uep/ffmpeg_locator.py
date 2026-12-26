"""Resolve an ffmpeg binary without requiring a system-wide Homebrew install.

Priority:
1. ``VIDOVO_FFMPEG_BIN`` environment override (explicit user/CI binary)
2. System ``ffmpeg`` discovered on ``PATH``
3. Bundled static binary from ``imageio_ffmpeg.get_ffmpeg_exe()``
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Dict, Optional


def resolve_ffmpeg() -> Dict[str, str]:
    env_bin = os.environ.get("VIDOVO_FFMPEG_BIN", "").strip()
    if env_bin:
        candidate = Path(env_bin).expanduser()
        if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return {"executable": str(candidate.resolve()), "source": "env:VIDOVO_FFMPEG_BIN"}
        raise FileNotFoundError(
            f"VIDOVO_FFMPEG_BIN is set to '{env_bin}', which is not an executable file."
        )

    sys_bin = shutil.which("ffmpeg")
    if sys_bin:
        return {"executable": str(Path(sys_bin).resolve()), "source": "system_path"}

    try:
        import imageio_ffmpeg  # type: ignore
    except ImportError as exc:
        raise FileNotFoundError(
            "No ffmpeg found on PATH and imageio-ffmpeg is not installed. "
            "Install imageio-ffmpeg or set VIDOVO_FFMPEG_BIN."
        ) from exc

    bundled = imageio_ffmpeg.get_ffmpeg_exe()
    if not bundled or not Path(bundled).is_file():
        raise FileNotFoundError(
            "imageio_ffmpeg did not return a usable ffmpeg executable. "
            "Set VIDOVO_FFMPEG_BIN to a valid ffmpeg binary."
        )
    return {"executable": str(Path(bundled).resolve()), "source": "bundled:imageio_ffmpeg"}


def get_ffmpeg_exe() -> str:
    return resolve_ffmpeg()["executable"]


def get_ffprobe_exe() -> Optional[str]:
    env_bin = os.environ.get("VIDOVO_FFPROBE_BIN", "").strip()
    if env_bin:
        candidate = Path(env_bin).expanduser()
        if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return str(candidate.resolve())
    sys_bin = shutil.which("ffprobe")
    return str(Path(sys_bin).resolve()) if sys_bin else None
