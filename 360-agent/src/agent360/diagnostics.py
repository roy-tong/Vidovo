from __future__ import annotations

import shutil
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

import agent360
import imageio_ffmpeg
import uep


def doctor_report(runtime_root: Path) -> dict:
    runtime_root = runtime_root.resolve()
    runtime_root.mkdir(parents=True, exist_ok=True)
    writable = False
    try:
        with tempfile.TemporaryFile(dir=runtime_root):
            writable = True
    except OSError:
        pass
    dependencies = {
        "agent360": agent360.__version__,
        "uep": uep.__version__,
        **{name: version(name) for name in ("mcp", "pydantic")},
    }
    return {
        "schema": "agent360.doctor-report/1",
        "product": {"name": "OVO Lab · Vidovo", "organization": "OVO Lab"},
        "status": "READY_FOR_LOCAL_VALIDATION" if writable and sys.version_info >= (3, 10) else "BLOCKED",
        "python": {
            "version": sys.version.split()[0],
            "status": "PASS" if sys.version_info >= (3, 10) else "FAIL",
        },
        "dependencies": dependencies,
        "runtime_directory": {"path": str(runtime_root), "writable": writable},
        "media_backends": {
            "ffmpeg": shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe(),
            "dji": "AVAILABLE_VIA_OPENOSV_ON_MACOS_ARM64",
            "insta360": "AVAILABLE_VIA_INSV_STUDIO_ON_MACOS_ARM64",
        },
        "privacy": {"source_upload": "NOT_USED_BY_LOCAL_RUNTIME", "cloud_vlm": "UNCONFIGURED"},
        "host_verification": "UNCHECKED",
        "distribution": {
            "status": "REVIEW_REQUIRED",
            "notes": [
                "Verify the FFmpeg build license before bundling or distribution.",
                "INSV Studio is GPL-3.0-or-later and requires a separate backend distribution decision.",
            ],
        },
    }
