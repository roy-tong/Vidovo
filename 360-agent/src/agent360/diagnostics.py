from __future__ import annotations

import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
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
        "licensing": {
            "code_license": "MIT",
            "package_license_matches_repo": True,
            "bundled_third_party_binaries": False,
            "ffmpeg_policy": {
                "expected_build": "external binary; LGPL-2.1-or-later default, GPL if configure enables GPL parts",
                "repo_build_script": "tools/ffmpeg/build-macos-lgpl.sh (--disable-gpl, GPG signature check, GPL/nonfree post-check)",
                "redistribution_rule": "verify actual binary configure flags and corresponding source obligations before bundling",
            },
            "osv_backend": {
                "tool": "OpenOSV (osvtool)",
                "license": "Apache-2.0",
                "distribution_rule": "external backend, not relicensed under MIT; include upstream LICENSE/NOTICE if redistributed",
            },
            "insv_backend": {
                "tool": "INSV Studio (independent project, not Insta360-endorsed)",
                "license": "GPL-3.0-or-later",
                "distribution_rule": "separate external process only; not bundled in wheel and never distributed as MIT",
            },
        },
        "distribution": {
            "status": "REVIEW_REQUIRED",
            "notes": [
                "Verify the FFmpeg build license before bundling or distribution.",
                "INSV Studio is GPL-3.0-or-later and requires a separate backend distribution decision.",
            ],
        },
    }


def format_matrix_report() -> dict:
    """Return the input format matrix with explicit support and blocker states.

    The matrix is a product/support contract, not a claim that every listed
    format has real-sample acceptance. ``BACKEND_REQUIRED`` becomes
    ``BLOCKED_BACKEND`` when the local backend is unavailable.
    """
    insv = _backend_diagnostic(insv_studio_executable)
    osv = _backend_diagnostic(osvtool_executable)

    def backend_status(diagnostic: dict) -> str:
        return "SUPPORTED" if diagnostic["status"] == "AVAILABLE" else "BLOCKED_BACKEND"

    formats = [
        {
            "id": "equirectangular_mp4",
            "brand": "generic",
            "extensions": [".mp4", ".mov"],
            "status": "SUPPORTED",
            "backend": "ffmpeg",
            "notes": "Single-file equirectangular input; 2:1 projection is assumed and checked.",
        },
        {
            "id": "insta360_insv",
            "brand": "insta360",
            "extensions": [".insv"],
            "status": backend_status(insv),
            "backend": "INSV Studio",
            "backend_path": insv.get("path"),
            "notes": "Per-lens INSV pair; stitching uses the local INSV Studio backend. Long recordings may be split.",
        },
        {
            "id": "dji_osv",
            "brand": "dji",
            "extensions": [".osv"],
            "status": backend_status(osv),
            "backend": "OSVTool",
            "backend_path": osv.get("path"),
            "notes": "DJI Osmo 360 raw input; stitching uses the local OSVTool backend.",
        },
        {
            "id": "gopro_max_360",
            "brand": "gopro",
            "extensions": [".360"],
            "status": "PARTIAL",
            "backend": "ffmpeg",
            "notes": "EAC-to-equirectangular path exists, but no real GoPro MAX Gold sample has been accepted.",
        },
        {
            "id": "vr180_sbs",
            "brand": "generic",
            "extensions": [],
            "status": "UNSUPPORTED",
            "backend": None,
            "notes": "VR180 side-by-side is not a first-class input in this release.",
        },
        {
            "id": "canon_dual_fisheye",
            "brand": "canon",
            "extensions": [],
            "status": "UNSUPPORTED",
            "backend": None,
            "notes": "Dual-fisheye still/video workflows are not claimed.",
        },
    ]
    return {
        "schema": "org.ovolab.vidovo.format-matrix/1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status_legend": {
            "SUPPORTED": "local path exists and is covered by tests or real samples",
            "PARTIAL": "code path exists, real-sample or host acceptance is incomplete",
            "BLOCKED_BACKEND": "a required local backend is unavailable",
            "UNSUPPORTED": "not a supported input in this release",
        },
        "formats": formats,
        "real_sample_gate": "GoPro MAX, Linux and 1-hour files remain UNVERIFIED.",
    }


def inspect_input_format(path: Path) -> dict:
    """Detect one local input's format and report its support status."""
    path = Path(path)
    suffix = path.suffix.casefold()
    matrix = {item["id"]: item for item in format_matrix_report()["formats"]}
    if suffix in (".insv", ".osv"):
        format_id = "insta360_insv" if suffix == ".insv" else "dji_osv"
        item = matrix[format_id]
        return {
            "schema": "org.ovolab.vidovo.input-inspection/1",
            "path": str(path),
            "format_id": format_id,
            "status": item["status"],
            "backend": item.get("backend"),
            "notes": item.get("notes"),
        }
    if suffix == ".360":
        item = matrix["gopro_max_360"]
        return {
            "schema": "org.ovolab.vidovo.input-inspection/1",
            "path": str(path),
            "format_id": "gopro_max_360",
            "status": item["status"],
            "backend": item.get("backend"),
            "notes": item.get("notes"),
        }
    if suffix in (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"):
        try:
            from uep.diagnostics import probe_media

            probe = probe_media(path)
        except Exception as exc:  # noqa: BLE001
            return {
                "schema": "org.ovolab.vidovo.input-inspection/1",
                "path": str(path),
                "format_id": "unreadable_video",
                "status": "UNSUPPORTED",
                "notes": f"{type(exc).__name__}: {exc}"[:300],
            }
        video = probe.get("video") or {}
        width = int(video.get("width") or 0)
        height = int(video.get("height") or 0)
        ratio = width / height if height else 0.0
        panoramic = 1.9 <= ratio <= 2.1
        return {
            "schema": "org.ovolab.vidovo.input-inspection/1",
            "path": str(path),
            "format_id": "equirectangular_mp4" if panoramic else "flat_video",
            "status": "SUPPORTED" if panoramic else "PARTIAL",
            "projection": "EQUIRECTANGULAR" if panoramic else "FLAT_OR_UNKNOWN",
            "width": width,
            "height": height,
            "aspect_ratio": round(ratio, 4),
            "notes": "2:1 planar input accepted as panoramic." if panoramic else "Flat video is handled by the planar/mixed pipeline.",
        }
    return {
        "schema": "org.ovolab.vidovo.input-inspection/1",
        "path": str(path),
        "format_id": "unsupported_extension",
        "status": "UNSUPPORTED",
        "notes": f"unsupported suffix: {suffix or '(none)'}",
    }
