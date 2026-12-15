#!/usr/bin/env python3
"""VID-03 CLI: Detect local NLE hosts, audit real host receipts, and run UEP roundtrip matrix.

Outputs a machine-readable ``org.ovolab.vidovo.host-verification/1`` JSON payload
plus a concise human-readable summary. Never fabricates missing host receipts.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agent360.interop_verification import build_host_verification_report


def _format_summary(report: dict) -> str:
    env = report["installed_environment"]
    receipts = report["host_receipts"]
    rt = report["format_roundtrip_matrix"]
    media = env["media_tools"]

    lines = [
        f"=== Vidovo Host & Render Verification ({report['schema']}) ===",
        f"Platform: {env['platform']} | Aggregate Verdict: {report['verdict']} ({report['check_verdict']})",
        f"FFmpeg: {'AVAILABLE (' + media['ffmpeg']['source'] + ')' if media['ffmpeg']['available'] else 'MISSING'} | "
        f"FFprobe: {'AVAILABLE' if media['ffprobe']['available'] else 'MISSING'} | "
        f"HW Encoders: {', '.join(media['hardware_encoders']) or 'none'}",
        "",
        "Desktop NLE Hosts & Receipts:",
    ]
    for host_name, info in receipts["hosts"].items():
        installed_tag = "installed" if info["installed"] else "not-installed"
        ver = f" v{info['version']}" if info.get("version") else ""
        lines.append(
            f"  - {host_name:<10} [{info['status']:<13}] ({installed_tag}{ver}) — {info['reason']}"
        )

    if receipts["long_footage_benchmarks"]:
        lines.append("")
        lines.append("Long-Footage E1 Bake Benchmarks:")
        for bench in receipts["long_footage_benchmarks"]:
            lines.append(
                f"  - {bench['name']}: duration={bench.get('source_duration_s')}s, "
                f"visual={bench.get('visual_status')}, audio={bench.get('audio_status')}"
            )

    lines.append("")
    summary = rt["summary"]
    lines.append(
        f"UEP Format Roundtrip Matrix: total={summary['total']} "
        f"pass={summary['passed']} gap={summary['pass_with_gap']} "
        f"blocked={summary['blocked']} fail={summary['failed']}"
    )
    for row in rt["targets"]:
        lines.append(
            f"  - {row['target']:<10} ({row['format']:<13}) [{row['status']:<13}] "
            f"struct={row['structural_status']} sem={row['semantic_status']} ({row['elapsed_ms']}ms)"
        )

    av = rt["ffmpeg_av_sync"]
    lines.append("")
    lines.append(
        f"FFmpeg A/V Sync Probe: [{av.get('status')}] "
        + (
            f"visual={av.get('visual_status')} (ssim={av.get('visual_ssim')}) "
            f"audio={av.get('audio_status')} (offset={av.get('audio_offset_s')}s, corr={av.get('audio_correlation')})"
            if av.get("visual_status")
            else str(av.get("reason") or "")
        )
    )
    lines.append(f"Boundary: {report['boundary']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(
        description="Run Vidovo cross-platform NLE host and format roundtrip verification."
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=repo_root / "artifacts",
        help="Path to local artifacts/ directory containing host evidence receipts.",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Optional working directory for format roundtrip outputs (defaults to a temp dir).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the JSON verification report.",
    )
    parser.add_argument(
        "--skip-roundtrip",
        action="store_true",
        help="Skip UEP format roundtrip matrix execution.",
    )
    parser.add_argument(
        "--skip-ffmpeg-sync",
        action="store_true",
        help="Skip synthetic FFmpeg A/V sync verification.",
    )
    parser.add_argument(
        "--json-only",
        action="store_true",
        help="Print only the JSON report to stdout.",
    )
    args = parser.parse_args(argv)

    report = build_host_verification_report(
        args.artifacts_dir,
        work_dir=args.work_dir,
        run_roundtrip=not args.skip_roundtrip,
        run_ffmpeg_av_sync=not args.skip_ffmpeg_sync,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")

    if args.json_only:
        print(payload)
    else:
        print(_format_summary(report))
        print("")
        print(payload)
    return 1 if report["verdict"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
