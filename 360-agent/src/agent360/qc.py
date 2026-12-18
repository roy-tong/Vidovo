from __future__ import annotations

from pathlib import Path
from typing import Optional

from uep.diagnostics import probe_delivery_media, probe_media


def _check(check_id: str, status: str, detail: str) -> dict:
    return {"id": check_id, "status": status, "detail": detail}


def qc_report(
    path: Path,
    *,
    expected_duration_seconds: Optional[float] = None,
    require_audio: bool = False,
    require_color: bool = False,
) -> dict:
    """Deterministic delivery QC for a local MP4/MOV.

    This checks container/stream facts. It does not prove editorial acceptance,
    HDR correctness or platform acceptance; those remain separate gates.
    """
    path = Path(path)
    checks: list[dict] = []
    if not path.is_file() or path.stat().st_size <= 0:
        return {
            "schema": "org.ovolab.vidovo.delivery-qc/1",
            "source": str(path),
            "status": "FAIL",
            "checks": [_check("file", "FAIL", "file is missing or empty")],
            "gates": {"editorial": "UNCHECKED", "platform": "UNCHECKED"},
        }
    try:
        probe = probe_media(path)
    except ValueError:
        try:
            probe = probe_delivery_media(path)
        except Exception as exc:  # noqa: BLE001 - QC must report, not crash
            return {
                "schema": "org.ovolab.vidovo.delivery-qc/1",
                "source": str(path),
                "status": "FAIL",
                "checks": [_check("probe", "FAIL", f"{type(exc).__name__}: {exc}"[:300])],
                "gates": {"editorial": "UNCHECKED", "platform": "UNCHECKED"},
            }
    except Exception as exc:  # noqa: BLE001 - QC must report, not crash
        return {
            "schema": "org.ovolab.vidovo.delivery-qc/1",
            "source": str(path),
            "status": "FAIL",
            "checks": [_check("probe", "FAIL", f"{type(exc).__name__}: {exc}"[:300])],
            "gates": {"editorial": "UNCHECKED", "platform": "UNCHECKED"},
        }
    video = probe.get("video") or {}
    audio = probe.get("audio") or {}
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    frames = int(video.get("frame_count") or 0)
    duration_ns = int(video.get("duration_ns") or 0)
    checks.append(_check("video_stream", "PASS" if width > 0 and height > 0 else "FAIL", f"{width}x{height}"))
    checks.append(_check("frame_count", "PASS" if frames > 0 else "FAIL", str(frames)))
    checks.append(_check("duration", "PASS" if duration_ns > 0 else "FAIL", f"{duration_ns / 1e9:.3f}s"))
    audio_ok = bool(audio.get("present")) and int(audio.get("channels") or 0) > 0
    checks.append(
        _check(
            "audio",
            "PASS" if audio_ok else ("FAIL" if require_audio else "WARN"),
            f"present={bool(audio.get('present'))} channels={audio.get('channels')}"
            + (" (required)" if require_audio else ""),
        )
    )
    color_space = str(video.get("color_space") or "")
    color_primaries = str(video.get("color_primaries") or "")
    color_transfer = str(video.get("color_transfer") or "")
    color_ok = color_space not in ("", "UNSPECIFIED", "UNKNOWN") or (
        color_primaries not in ("", "UNSPECIFIED", "UNKNOWN")
        and color_transfer not in ("", "UNSPECIFIED", "UNKNOWN")
    )
    checks.append(
        _check(
            "color_tags",
            "PASS" if color_ok else ("FAIL" if require_color else "WARN"),
            f"space={color_space or 'unset'} primaries={color_primaries or 'unset'} transfer={color_transfer or 'unset'}"
            + (" (required)" if require_color else ""),
        )
    )
    if expected_duration_seconds is not None:
        actual = duration_ns / 1e9
        delta = abs(actual - float(expected_duration_seconds))
        checks.append(
            _check(
                "expected_duration",
                "PASS" if delta <= 0.5 else "FAIL",
                f"actual={actual:.3f}s expected={expected_duration_seconds:.3f}s delta={delta:.3f}s",
            )
        )
    status = "FAIL" if any(item["status"] == "FAIL" for item in checks) else (
        "PASS_WITH_GAP" if any(item["status"] == "WARN" for item in checks) else "PASS"
    )
    return {
        "schema": "org.ovolab.vidovo.delivery-qc/1",
        "source": str(path),
        "sha256": probe.get("sha256"),
        "status": status,
        "checks": checks,
        "video": video,
        "audio": audio,
        "gates": {"editorial": "UNCHECKED", "platform": "UNCHECKED"},
    }
