#!/usr/bin/env python3
"""Executable harness for V2.1 external gates.

It never claims a gate passed. With no inputs it records BLOCKED_INPUT and the
exact command that would run once an authorized sample or host is provided.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from agent360.diagnostics import format_matrix_report


def _path_gate(env_name: str, label: str, command: str) -> dict:
    value = os.environ.get(env_name, "").strip()
    path = Path(value).expanduser() if value else None
    if path is None:
        return {
            "id": env_name,
            "label": label,
            "status": "BLOCKED_INPUT",
            "input_env": env_name,
            "path": None,
            "command": command,
            "reason": f"set {env_name} to an authorized local path",
        }
    if not path.exists():
        return {
            "id": env_name,
            "label": label,
            "status": "BLOCKED_INPUT",
            "input_env": env_name,
            "path": str(path),
            "command": command,
            "reason": "configured path does not exist",
        }
    return {
        "id": env_name,
        "label": label,
        "status": "READY_TO_RUN",
        "input_env": env_name,
        "path": str(path),
        "command": command,
        "reason": "input present; execution is a separate authorized step",
    }


def build_report() -> dict:
    gates = [
        _path_gate(
            "VIDOVO_REAL_10MIN",
            "10-minute real panoramic footage",
            "vidovo edit \"$VIDOVO_REAL_10MIN\" --allow-partial",
        ),
        _path_gate(
            "VIDOVO_REAL_1HOUR",
            "1-hour real panoramic footage",
            "vidovo edit \"$VIDOVO_REAL_1HOUR\" --allow-partial",
        ),
        _path_gate(
            "VIDOVO_GOPRO_SAMPLE",
            "GoPro MAX .360 real sample",
            "vidovo probe \"$VIDOVO_GOPRO_SAMPLE\"",
        ),
        _path_gate(
            "VIDOVO_PREMIERE_APP",
            "Premiere Pro host",
            "Open the generated project in Premiere, edit, save, reopen, then run vidovo project readback",
        ),
        _path_gate(
            "VIDOVO_RESOLVE_APP",
            "DaVinci Resolve host",
            "Open the generated project in Resolve, edit, save, reopen, then run vidovo project readback",
        ),
        _path_gate(
            "VIDOVO_REAL_GOLD_SET",
            "Two-reviewer real Gold Set directory",
            "vidovo highlight metrics DOCUMENT REFERENCES.json --require-real-gold --output calibration.json",
        ),
        _path_gate(
            "VIDOVO_GPU_REPORT",
            "GPU vs CPU comparison report",
            "Run the Windows/NVIDIA comparison protocol and store the report at this path",
        ),
        _path_gate(
            "VIDOVO_USER_TASK",
            "Real user task acceptance directory",
            "Run the user task protocol and store recordings, decisions and time-to-accepted-output",
        ),
        _path_gate(
            "VIDOVO_DISTRIBUTION_LICENSE",
            "FFmpeg / INSV Studio distribution licence evidence",
            "Record distribution licence evidence before any commercial release",
        ),
        _path_gate(
            "VIDOVO_MOBILE_AMD",
            "Mobile / AMD / 8K60 environment receipt",
            "Run the mobile or AMD/8K60 smoke test and store the receipt at this path",
        ),
    ]
    blocked = [item["id"] for item in gates if item["status"] != "READY_TO_RUN"]
    return {
        "schema": "org.ovolab.vidovo.external-gates/1",
        "status": "BLOCKED" if blocked else "READY_FOR_AUTHORIZED_RUN",
        "blocked_gates": blocked,
        "gates": gates,
        "format_matrix": format_matrix_report(),
        "note": "READY_TO_RUN is not PASS. A real receipt, host edit or user task is still required.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="V2.1 external gate harness")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    report = build_report()
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0 if report["status"] == "READY_FOR_AUTHORIZED_RUN" else 2


if __name__ == "__main__":
    raise SystemExit(main())
