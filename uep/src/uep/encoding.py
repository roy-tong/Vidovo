from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from uep.ffmpeg_locator import get_ffmpeg_exe


SUPPORTED_VIDEO_CODECS = frozenset({"h264_videotoolbox", "libx264"})


def default_video_codec(platform_name: Optional[str] = None) -> str:
    platform_name = platform_name or sys.platform
    codec = os.environ.get("VIDOVO_VIDEO_CODEC") or (
        "h264_videotoolbox" if platform_name == "darwin" else "libx264"
    )
    if codec not in SUPPORTED_VIDEO_CODECS:
        raise ValueError(
            "VIDOVO_VIDEO_CODEC must be one of: "
            + ", ".join(sorted(SUPPORTED_VIDEO_CODECS))
        )
    return codec


def video_encoder_arguments(codec: str, preset: Optional[str] = None) -> List[str]:
    if codec == "h264_videotoolbox":
        return ["-c:v", codec, "-b:v", "8M"]
    if codec == "libx264":
        return ["-c:v", codec, "-preset", preset or "medium", "-crf", "18"]
    raise ValueError(f"unsupported video codec: {codec}")


def ffmpeg_identity() -> dict[str, str]:
    executable = Path(get_ffmpeg_exe()).resolve()
    version_output = subprocess.run(
        [str(executable), "-version"], check=True, capture_output=True, text=True
    ).stdout
    digest = hashlib.sha256()
    with executable.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "ffmpeg_executable": str(executable),
        "ffmpeg_version": version_output.splitlines()[0],
        "ffmpeg_sha256": digest.hexdigest(),
    }
