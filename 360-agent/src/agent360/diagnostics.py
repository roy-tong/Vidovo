from __future__ import annotations

import os
import shutil
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

import agent360
import imageio_ffmpeg
import uep
from uep.backends import BackendUnavailable, insv_studio_executable, osvtool_executable


def _backend_diagnostic(resolver) -> dict:
    try:
        executable = resolver()
    except BackendUnavailable as error:
        return {"status": "UNAVAILABLE", "path": None, "error": str(error)}
    if not executable.is_file() or not os.access(executable, os.X_OK):
        return {
            "status": "UNAVAILABLE",
            "path": str(executable),
            "error": "resolved backend is not an executable file",
        }
    return {"status": "AVAILABLE", "path": str(executable), "error": None}


def doctor_report(runtime_root: Path) -> dict:
    from agent360.vlm_editorial import OpenAICompatibleVLMProvider

    runtime_root = runtime_root.resolve()
    runtime_root.mkdir(parents=True, exist_ok=True)
    writable = False
    try:
        with tempfile.TemporaryFile(dir=runtime_root):
            writable = True
    except OSError:
        pass
    vlm = OpenAICompatibleVLMProvider()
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
            "dji": _backend_diagnostic(osvtool_executable),
            "insta360": _backend_diagnostic(insv_studio_executable),
        },
        "privacy": {
            "source_upload": "NOT_USED_BY_LOCAL_RUNTIME",
            "cloud_vlm": "CONFIGURED_UNVERIFIED" if vlm.configured else "UNCONFIGURED",
            "cloud_vlm_provider": vlm.name,
            "cloud_vlm_model": vlm.model,
            "cloud_vlm_authorization": "PER_TASK_CONSENT_REQUIRED",
            "cloud_vlm_last_send": "NOT_RECORDED_BY_DOCTOR",
        },
        "host_verification": "UNCHECKED",
        "distribution": {
            "status": "REVIEW_REQUIRED",
            "notes": [
                "Verify the FFmpeg build license before bundling or distribution.",
                "INSV Studio is GPL-3.0-or-later and requires a separate backend distribution decision.",
            ],
        },
    }
