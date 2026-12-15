#!/usr/bin/env python3
"""30-Second Zero-Camera Quickstart for OVO Lab · Vidovo (UEP).

Generates a synthetic 360° project, renders a dynamically reframed MP4, and
compiles editable DaVinci Resolve (.otio), Premiere Pro (.xml), and CapCut
(draft_content.json) handoff packages locally — no 360° camera or upload needed.

Note: Synthetic output proves local deterministic pipeline & structural/semantic
gates only. Live NLE host verification remains UNCHECKED without a host receipt.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(f"Command failed ({proc.returncode}): {' '.join(cmd)}\n")
        if proc.stdout:
            sys.stderr.write(proc.stdout + "\n")
        if proc.stderr:
            sys.stderr.write(proc.stderr + "\n")
        raise SystemExit(proc.returncode)
    return proc


def main() -> None:
    parser = argparse.ArgumentParser(description="Vidovo 30-second zero-camera quickstart")
    parser.add_argument(
        "--out",
        default="./vidovo-quickstart-out",
        help="Output directory for synthetic UEP project, MP4, Resolve OTIO, Premiere XML, and CapCut draft",
    )
    args = parser.parse_args()

    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    uep_dir = out_root / "uep_project"
    capcut_dir = out_root / "capcut_draft"

    uep_bin = str(Path(sys.executable).parent / "uep")
    if not Path(uep_bin).exists():
        uep_bin = "uep"

    print("[1/2] Generating synthetic 360° UEP project + MP4 + Resolve OTIO + Premiere XML...")
    synth = _run([uep_bin, "synthetic", str(uep_dir), "--targets", "resolve,premiere"])
    synth_data = json.loads(synth.stdout)

    print("[2/2] Converting UEP project to editable CapCut draft package...")
    conv = _run(
        [
            uep_bin,
            "project",
            "convert",
            str(uep_dir),
            "--target",
            "capcut",
            "--output",
            str(capcut_dir),
            "--allow-bake",
            "--allow-partial",
            "--force",
        ]
    )
    conv_data = json.loads(conv.stdout)

    gates = synth_data.get("proof", {}).get("gates", {})
    print("\n=== Vidovo 30-Second Quickstart Complete ===")
    print(f"Rendered MP4:      {synth_data.get('render')}")
    for exp in synth_data.get("exports", []):
        print(f"Export ({exp['target']:8s}): {exp['path']}")
    print(f"CapCut draft:      {capcut_dir / conv_data.get('project_file', 'draft_content.json')}")
    print(f"Proof bundle:      {capcut_dir / 'receipts' / 'proof_bundle.json'}")
    print(
        "UEP Gates:         "
        + ", ".join(f"{k}={v}" for k, v in gates.items())
    )
    print(
        f"CapCut Interop:    structural={conv_data.get('structural_status')}, "
        f"semantic={conv_data.get('semantic_status')}, "
        f"host={conv_data.get('host_status')} (open in CapCut to verify on your machine)"
    )


if __name__ == "__main__":
    main()
