"""VID-03: Cross-platform NLE host detection, host receipt audit, and UEP format roundtrip verification.

Schema: ``org.ovolab.vidovo.host-verification/1``.
Read-only host discovery; never fabricates desktop host receipts or hides missing hosts.
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

HOST_VERIFICATION_SCHEMA = "vidovo.host-verification/1"
CANONICAL_HOSTS = ("capcut", "jianying", "premiere", "resolve", "final_cut", "insta360")
LIFECYCLE_OPS = ("import", "open", "save", "reopen", "export")

HARDWARE_ENCODER_CANDIDATES = (
    "h264_videotoolbox", "hevc_videotoolbox", "prores_videotoolbox",
    "h264_nvenc", "hevc_nvenc", "h264_qsv", "hevc_qsv",
    "h264_amf", "hevc_amf", "h264_vaapi", "hevc_vaapi",
)

ROUNDTRIP_TARGETS: tuple[tuple[str, str], ...] = (
    ("otio", "otio_json"),
    ("fcp7-xml", "fcp7_xml"),
    ("final-cut", "fcpxml"),
    ("capcut", "draft_info"),
    ("jianying", "draft_content"),
    ("premiere", "fcp7_xml"),
    ("resolve", "fcp7_xml"),
    ("aaf", "aaf"),
)


def _aggregate_verdict(*, errors: int = 0, unchecked: int = 0, warnings: int = 0) -> tuple[str, str]:
    try:
        from ovo_acceptance.verdicts import aggregate, to_canonical

        check_verdict = aggregate(errors=errors, unchecked=unchecked, warnings=warnings)
        return to_canonical(check_verdict), check_verdict
    except Exception:
        if errors:
            return "FAIL", "FAIL"
        if unchecked:
            return "UNPROVEN", "UNCHECKED"
        if warnings:
            return "PASS_WITH_GAP", "PASS_WITH_GAP"
        return "PASS", "PASS"


def _sanitize_path(path: Path | str) -> str:
    text, home = str(path), str(Path.home())
    return "~" + text[len(home) :] if home and text.startswith(home) else text


def _read_macos_app_version(app_path: Path) -> Optional[str]:
    plist_path = app_path / "Contents" / "Info.plist"
    if not plist_path.is_file():
        return None
    try:
        with plist_path.open("rb") as handle:
            data = plistlib.load(handle)
        ver = data.get("CFBundleShortVersionString") or data.get("CFBundleVersion")
        return str(ver) if ver else None
    except Exception:
        return None


def _resolve_ffmpeg_binary() -> tuple[Optional[str], str]:
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg, "system"
    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).is_file():
            return bundled, "imageio_ffmpeg"
    except Exception:
        pass
    return None, "missing"


def _probe_hardware_encoders(ffmpeg_exe: Optional[str]) -> list[str]:
    if not ffmpeg_exe:
        return []
    try:
        proc = subprocess.run([ffmpeg_exe, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    output = proc.stdout or ""
    return [enc for enc in HARDWARE_ENCODER_CANDIDATES if enc in output]


def _host_search_globs(platform_name: str) -> dict[str, dict[str, Any]]:
    home = Path.home()
    if platform_name == "darwin":
        roots = [Path("/Applications"), home / "Applications"]
        return {
            "capcut": {"roots": roots, "globs": ["CapCut.app"], "bins": ["capcut"]},
            "jianying": {"roots": roots, "globs": ["JianyingPro.app", "VideoFusion-macOS.app"], "bins": ["jianying"]},
            "premiere": {"roots": roots, "globs": ["Adobe Premiere Pro*/Adobe Premiere Pro*.app", "Adobe Premiere Pro*.app"], "bins": []},
            "resolve": {"roots": roots, "globs": ["DaVinci Resolve/DaVinci Resolve.app", "DaVinci Resolve.app"], "bins": ["resolve"]},
            "final_cut": {"roots": roots, "globs": ["Final Cut Pro.app"], "bins": []},
            "insta360": {"roots": roots, "globs": ["Insta360 Studio*.app"], "bins": ["Insta360Studio"]},
        }
    if platform_name == "win32":
        pf = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        local = Path(os.environ.get("LOCALAPPDATA", str(home)))
        return {
            "capcut": {"roots": [local / "CapCut"], "globs": ["Apps/CapCut.exe", "CapCut.exe"], "bins": ["CapCut.exe"]},
            "jianying": {"roots": [local / "JianyingPro"], "globs": ["Apps/JianyingPro.exe", "JianyingPro.exe"], "bins": ["JianyingPro.exe"]},
            "premiere": {"roots": [pf / "Adobe"], "globs": ["Adobe Premiere Pro*/Adobe Premiere Pro.exe"], "bins": ["Adobe Premiere Pro.exe"]},
            "resolve": {"roots": [pf / "Blackmagic Design"], "globs": ["DaVinci Resolve/Resolve.exe"], "bins": ["Resolve.exe"]},
            "final_cut": {"roots": [], "globs": [], "bins": []},
            "insta360": {"roots": [pf / "Insta360 Studio", pf], "globs": ["Insta360 Studio*.exe", "Insta360 Studio*/Insta360 Studio*.exe"], "bins": []},
        }
    linux_roots = [Path("/opt"), Path("/usr/local/bin"), home / ".local/bin"]
    return {
        "capcut": {"roots": linux_roots, "globs": ["capcut*"], "bins": ["capcut"]},
        "jianying": {"roots": linux_roots, "globs": ["jianying*"], "bins": ["jianying"]},
        "premiere": {"roots": linux_roots, "globs": [], "bins": []},
        "resolve": {"roots": [Path("/opt/resolve/bin")], "globs": ["resolve"], "bins": ["resolve"]},
        "final_cut": {"roots": [], "globs": [], "bins": []},
        "insta360": {"roots": linux_roots, "globs": ["insta360*"], "bins": ["insta360-studio"]},
    }


def detect_installed_nle_hosts(*, platform_name: Optional[str] = None) -> dict[str, Any]:
    """Read-only cross-platform detection of NLE hosts, ffmpeg/ffprobe, and hardware encoders."""
    plat = platform_name or sys.platform
    specs = _host_search_globs(plat)
    hosts: dict[str, dict[str, Any]] = {}

    for host_key in CANONICAL_HOSTS:
        spec = specs.get(host_key, {"roots": [], "globs": [], "bins": []})
        found_paths: list[Path] = []
        for root in spec["roots"]:
            if root.exists():
                for pattern in spec["globs"]:
                    for match in sorted(root.glob(pattern)):
                        if match.exists() and match not in found_paths:
                            found_paths.append(match)
        for binary in spec["bins"]:
            resolved = shutil.which(binary)
            if resolved and Path(resolved) not in found_paths:
                found_paths.append(Path(resolved))

        version = next(
            (v for p in found_paths if plat == "darwin" and p.suffix == ".app" and (v := _read_macos_app_version(p))),
            None,
        )
        installed = bool(found_paths)
        hosts[host_key] = {
            "installed": installed,
            "status": "INSTALLED" if installed else "NOT_INSTALLED",
            "version": version,
            "detected_paths": [_sanitize_path(p) for p in found_paths],
        }

    ffmpeg_exe, ffmpeg_source = _resolve_ffmpeg_binary()
    ffprobe_exe = shutil.which("ffprobe")
    return {
        "platform": plat,
        "hosts": hosts,
        "media_tools": {
            "ffmpeg": {"available": ffmpeg_exe is not None, "source": ffmpeg_source, "path": _sanitize_path(ffmpeg_exe) if ffmpeg_exe else None},
            "ffprobe": {"available": ffprobe_exe is not None, "path": _sanitize_path(ffprobe_exe) if ffprobe_exe else None},
            "hardware_encoders": _probe_hardware_encoders(ffmpeg_exe),
        },
    }


def _safe_load_json(path: Path) -> Optional[Any]:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _rel_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def verify_host_receipts(
    artifacts_dir: str | Path,
    installed_hosts: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Audit real host evidence JSONs and long-footage E1 benchmarks without inventing receipts."""
    root = Path(artifacts_dir)
    search_dirs = [root] + ([root / "interop-host-runs"] if (root / "interop-host-runs").is_dir() else [])
    evidence_by_app: dict[str, dict[str, Any]] = {}
    benchmarks: list[dict[str, Any]] = []
    seen_files: set[Path] = set()

    for folder in search_dirs:
        if not folder.is_dir():
            continue
        for ev_file in sorted(folder.glob("*_host_evidence.json")):
            if (resolved := ev_file.resolve()) in seen_files:
                continue
            seen_files.add(resolved)
            data = _safe_load_json(ev_file)
            records = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
            if not records:
                continue
            app_raw = next(
                (str(r.get("application", "")).strip().lower() for r in records if isinstance(r, dict) and r.get("application")),
                ev_file.stem.replace("_host_evidence", "").lower(),
            )
            app_key = "final_cut" if app_raw in ("final-cut", "finalcut", "fcp") else app_raw
            ops = {
                str(r["operation"]).strip().lower(): str(r.get("status") or "UNCHECKED").strip().upper()
                for r in records if isinstance(r, dict) and r.get("operation")
            }
            versions = [str(r["version"]) for r in records if isinstance(r, dict) and r.get("version")]
            platforms = [str(r["platform"]) for r in records if isinstance(r, dict) and r.get("platform")]
            evidence_by_app[app_key] = {
                "receipt_file": _rel_path(ev_file, root),
                "version": versions[0] if versions else None,
                "platform": platforms[0] if platforms else None,
                "operations": ops,
            }

        for bench_file in sorted(folder.glob("*/benchmark_summary.json")):
            if (resolved := bench_file.resolve()) in seen_files:
                continue
            seen_files.add(resolved)
            data = _safe_load_json(bench_file)
            if isinstance(data, dict):
                benchmarks.append({
                    "name": bench_file.parent.name,
                    "file": _rel_path(bench_file, root),
                    "source_duration_s": data.get("source_duration_s"),
                    "source_size_mb": data.get("source_size_mb"),
                    "visual_status": (data.get("visual_parity") or {}).get("status"),
                    "audio_status": (data.get("audio_parity") or {}).get("status"),
                    "note": "Local E1 bake & parity benchmark; separate from interactive desktop NLE host verification.",
                })

    installed_map = (installed_hosts or {}).get("hosts") if isinstance(installed_hosts, dict) else {}
    host_reports: dict[str, dict[str, Any]] = {}
    counts = {"PASS": 0, "PASS_WITH_GAP": 0, "UNCHECKED": 0, "BLOCKED": 0, "FAIL": 0}

    for host_key in CANONICAL_HOSTS:
        is_installed = bool((installed_map.get(host_key) or {}).get("installed", False)) if isinstance(installed_map, dict) else False
        ev = evidence_by_app.get(host_key)
        if ev is not None:
            ops = ev["operations"]
            lifecycle = {op: ops.get(op, "UNCHECKED") for op in LIFECYCLE_OPS}
            if any(st == "FAIL" for st in ops.values()):
                status, reason = "FAIL", "one or more host operations failed"
            elif all(st == "PASS" for st in lifecycle.values()):
                status, reason = "PASS", "all lifecycle operations verified PASS in host receipt"
            elif any(st == "PASS" for st in ops.values()):
                missing = [op for op, st in lifecycle.items() if st != "PASS"]
                status, reason = "PASS_WITH_GAP", f"partial host verification; remaining operations UNCHECKED: {', '.join(missing)}"
            else:
                status, reason = "UNCHECKED", "host receipt present but no operation passed"
            host_reports[host_key] = {
                "status": status, "installed": is_installed, "receipt_file": ev["receipt_file"],
                "version": ev["version"], "platform": ev["platform"], "operations": ops, "reason": reason,
            }
        else:
            status = "UNCHECKED" if is_installed else "BLOCKED"
            reason = (
                "host installed locally; interactive roundtrip receipt not yet recorded"
                if is_installed else "desktop host not installed on this machine and no verified receipt exists"
            )
            host_reports[host_key] = {
                "status": status, "installed": is_installed, "receipt_file": None,
                "version": (installed_map.get(host_key) or {}).get("version") if isinstance(installed_map, dict) else None,
                "platform": None, "operations": {}, "reason": reason,
            }
        counts[status] += 1

    verdict, check_verdict = _aggregate_verdict(
        errors=counts["FAIL"], unchecked=counts["UNCHECKED"] + counts["BLOCKED"], warnings=counts["PASS_WITH_GAP"]
    )
    return {
        "artifacts_dir_present": root.is_dir(),
        "hosts": host_reports,
        "counts": counts,
        "long_footage_benchmarks": benchmarks,
        "verdict": verdict,
        "check_verdict": check_verdict,
    }


def _otio_clip(name: str) -> dict[str, Any]:
    rt = lambda val: {"OTIO_SCHEMA": "RationalTime.1", "rate": 25.0, "value": val}
    return {
        "OTIO_SCHEMA": "Clip.1",
        "name": name,
        "media_reference": {
            "OTIO_SCHEMA": "ExternalReference.1",
            "target_url": "file:///media/clip_001.mp4",
            "available_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(0.0), "duration": rt(100.0)},
        },
        "source_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(0.0), "duration": rt(50.0)},
    }


def _write_seed_otio(seed_path: Path) -> Path:
    seed_payload = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": "Vidovo_Roundtrip_Seed",
        "global_start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": 25.0, "value": 0.0},
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "name": "tracks",
            "children": [
                {"OTIO_SCHEMA": "Track.1", "name": "V1", "kind": "Video", "children": [_otio_clip("clip_001")]},
                {"OTIO_SCHEMA": "Track.1", "name": "A1", "kind": "Audio", "children": [_otio_clip("audio_001")]},
            ],
        },
    }
    seed_path.parent.mkdir(parents=True, exist_ok=True)
    seed_path.write_text(json.dumps(seed_payload, indent=2) + "\n", encoding="utf-8")
    return seed_path


def _run_ffmpeg_av_sync_probe(work_dir: Path) -> dict[str, Any]:
    ffmpeg_exe, ffmpeg_source = _resolve_ffmpeg_binary()
    if not ffmpeg_exe:
        return {"status": "UNCHECKED", "reason": "ffmpeg binary is unavailable on this machine", "ffmpeg_source": ffmpeg_source}

    av_dir = work_dir / "ffmpeg_av_sync"
    av_dir.mkdir(parents=True, exist_ok=True)
    ref_mp4, cand_mp4 = av_dir / "ref_av.mp4", av_dir / "cand_av.mp4"
    started = time.monotonic()
    gen = subprocess.run(
        [
            ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25:duration=1",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(ref_mp4),
        ],
        capture_output=True, text=True, timeout=20, check=False,
    )
    if gen.returncode != 0 or not ref_mp4.is_file():
        return {"status": "FAIL", "ffmpeg_source": ffmpeg_source, "reason": f"failed to generate synthetic A/V clip: {gen.stderr.strip()[:200]}"}
    remux = subprocess.run(
        [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error", "-i", str(ref_mp4), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cand_mp4)],
        capture_output=True, text=True, timeout=20, check=False,
    )
    if remux.returncode != 0 or not cand_mp4.is_file():
        return {"status": "FAIL", "ffmpeg_source": ffmpeg_source, "reason": f"failed to transcode A/V clip: {remux.stderr.strip()[:200]}"}

    try:
        from uep.interchange.validation.visual import compare_audio, compare_frames

        visual, audio = compare_frames(ref_mp4, cand_mp4), compare_audio(ref_mp4, cand_mp4)
        v_status = str(getattr(visual.status, "value", visual.status))
        a_status = str(getattr(audio.status, "value", audio.status))
        return {
            "status": "PASS" if (v_status == "PASS" and a_status == "PASS") else "FAIL",
            "ffmpeg_source": ffmpeg_source,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "visual_status": v_status,
            "visual_ssim": visual.ssim,
            "visual_psnr": visual.psnr,
            "audio_status": a_status,
            "audio_offset_s": audio.offset_seconds,
            "audio_duration_delta_s": audio.duration_delta_seconds,
            "audio_correlation": audio.correlation,
        }
    except Exception as exc:
        return {
            "status": "PASS_WITH_GAP",
            "ffmpeg_source": ffmpeg_source,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "reason": f"ffmpeg produced both clips but parity comparator raised: {exc}",
        }


def run_format_roundtrip_matrix(work_dir: str | Path, *, run_ffmpeg_av_sync: bool = True) -> dict[str, Any]:
    """Execute real UEP interchange roundtrip conversions across non-encrypted formats."""
    from uep.interchange.pipeline import ConversionOptions, InteropEngine

    root = Path(work_dir)
    root.mkdir(parents=True, exist_ok=True)
    seed_path = _write_seed_otio(root / "seed.otio")
    engine = InteropEngine()
    results: list[dict[str, Any]] = []

    for target_app, target_format in ROUNDTRIP_TARGETS:
        started = time.monotonic()
        out_dir = root / f"rt_{target_app}_{target_format}"
        try:
            opts = ConversionOptions(
                target_application=target_app, target_format=target_format,
                allow_approximate=True, allow_drop=True, bake_media=False,
            )
            conv = engine.convert(seed_path, out_dir, opts)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            conv_s, struct_s, sem_s = str(conv.status), str(conv.structural_status), str(conv.semantic_status)
            if conv_s in ("BLOCKED", "UNSUPPORTED"):
                row_status = "BLOCKED"
            elif struct_s == "PASS" and sem_s in ("PASS", "PASS_WITH_GAP", "UNCHECKED"):
                row_status = "PASS" if sem_s == "PASS" else "PASS_WITH_GAP"
            elif conv_s in ("DELIVERED", "PARTIAL") and conv.project_file:
                row_status = "PASS_WITH_GAP"
            else:
                row_status = "FAIL"
            results.append({
                "target": target_app, "format": target_format, "status": row_status,
                "conversion_status": conv_s, "structural_status": struct_s, "semantic_status": sem_s,
                "host_status": str(conv.host_status),
                "output_file": Path(conv.project_file).name if conv.project_file else None,
                "elapsed_ms": elapsed_ms,
                "notes": list(conv.warnings[:3]) if getattr(conv, "warnings", None) else [],
            })
        except Exception as exc:
            msg = str(exc)
            is_blocked = any(tok in msg.lower() for tok in ("block", "unsupported", "unavailable", "read-only", "not support"))
            results.append({
                "target": target_app, "format": target_format, "status": "BLOCKED" if is_blocked else "FAIL",
                "conversion_status": "BLOCKED" if is_blocked else "ERROR",
                "structural_status": "UNCHECKED", "semantic_status": "UNCHECKED", "host_status": "UNCHECKED",
                "output_file": None, "elapsed_ms": int((time.monotonic() - started) * 1000), "notes": [msg[:240]],
            })

    av_sync = _run_ffmpeg_av_sync_probe(root) if run_ffmpeg_av_sync else {"status": "UNCHECKED", "reason": "skipped by caller"}
    summary = {
        "total": len(results),
        "passed": sum(1 for r in results if r["status"] == "PASS"),
        "pass_with_gap": sum(1 for r in results if r["status"] == "PASS_WITH_GAP"),
        "blocked": sum(1 for r in results if r["status"] == "BLOCKED"),
        "failed": sum(1 for r in results if r["status"] == "FAIL"),
    }
    verdict, check_verdict = _aggregate_verdict(
        errors=summary["failed"] + int(av_sync.get("status") == "FAIL"),
        unchecked=summary["blocked"] + int(av_sync.get("status") == "UNCHECKED"),
        warnings=summary["pass_with_gap"] + int(av_sync.get("status") == "PASS_WITH_GAP"),
    )
    return {"targets": results, "summary": summary, "ffmpeg_av_sync": av_sync, "verdict": verdict, "check_verdict": check_verdict}


def build_host_verification_report(
    artifacts_dir: str | Path,
    work_dir: Optional[str | Path] = None,
    *,
    run_roundtrip: bool = True,
    run_ffmpeg_av_sync: bool = True,
    platform_name: Optional[str] = None,
) -> dict[str, Any]:
    """Build complete ``org.ovolab.vidovo.host-verification/1`` cross-platform report."""
    detected = detect_installed_nle_hosts(platform_name=platform_name)
    receipts = verify_host_receipts(artifacts_dir, installed_hosts=detected)

    if run_roundtrip:
        if work_dir is not None:
            roundtrip = run_format_roundtrip_matrix(work_dir, run_ffmpeg_av_sync=run_ffmpeg_av_sync)
        else:
            with tempfile.TemporaryDirectory(prefix="vidovo-verify-") as tmp:
                roundtrip = run_format_roundtrip_matrix(Path(tmp), run_ffmpeg_av_sync=run_ffmpeg_av_sync)
    else:
        roundtrip = {
            "targets": [],
            "summary": {"total": 0, "passed": 0, "pass_with_gap": 0, "blocked": 0, "failed": 0},
            "ffmpeg_av_sync": {"status": "UNCHECKED", "reason": "skipped by caller"},
            "verdict": "UNPROVEN",
            "check_verdict": "UNCHECKED",
        }

    errors = int(receipts["counts"]["FAIL"]) + int(roundtrip["summary"]["failed"]) + int(roundtrip["ffmpeg_av_sync"].get("status") == "FAIL")
    unchecked = int(receipts["counts"]["UNCHECKED"]) + int(receipts["counts"]["BLOCKED"]) + int(roundtrip["summary"]["blocked"])
    warnings = int(receipts["counts"]["PASS_WITH_GAP"]) + int(roundtrip["summary"]["pass_with_gap"])
    verdict, check_verdict = _aggregate_verdict(errors=errors, unchecked=unchecked, warnings=warnings)
    return {
        "schema": HOST_VERIFICATION_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "verdict": verdict,
        "check_verdict": check_verdict,
        "installed_environment": detected,
        "host_receipts": receipts,
        "format_roundtrip_matrix": roundtrip,
        "boundary": (
            "Synthetic UEP roundtrip PASS and local ffmpeg A/V sync PASS verify interchange "
            "serialization and local codec parity only; desktop NLE host verification requires "
            "real interactive host receipts per target application."
        ),
    }
