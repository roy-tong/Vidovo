#!/usr/bin/env python3
"""Audit and fast-loop regression tool for the 20 real-world user-sim samples (S01-S20)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import av
import numpy as np
from PIL import Image

from uep.horizon import estimate_image_horizon_tilt_deg
from uep.perception import compute_frame_fingerprint, visual_similarity


def _video_duration_s(path: Path) -> float | None:
    if not path.is_file():
        return None
    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                return None
            v = container.streams.video[0]
            if v.duration is not None and v.time_base is not None:
                return round(float(v.duration * v.time_base), 3)
            if container.duration:
                return round(float(container.duration) / 1_000_000.0, 3)
    except av.AVError:
        return None
    return None


def audit_sample_dir(sample_dir: Path) -> dict:
    frames = sorted((sample_dir / "frames").glob("*.jpg"))
    tilts = []
    fingerprints = []
    for f in frames:
        rgb = np.asarray(Image.open(f).convert("RGB"))
        tilts.append(estimate_image_horizon_tilt_deg(rgb))
        fingerprints.append(compute_frame_fingerprint(rgb))
    max_sim = 0.0
    for i in range(len(fingerprints)):
        for j in range(i + 1, len(fingerprints)):
            max_sim = max(max_sim, visual_similarity(fingerprints[i], fingerprints[j]))
    worst_tilt = max(tilts, key=lambda item: item["abs_tilt_deg"], default={"abs_tilt_deg": 0.0, "status": "UNCHECKED"})

    review_path = sample_dir / "model-review.json"
    overall_fit = None
    if review_path.is_file():
        overall_fit = json.loads(review_path.read_text(encoding="utf-8")).get("payload", {}).get("overall_fit")

    return {
        "sample": sample_dir.name,
        "frame_count": len(frames),
        "native_reel_s": _video_duration_s(sample_dir / "highlight_reel-native.mp4"),
        "preview_reel_s": _video_duration_s(sample_dir / "preview_reel.mp4"),
        "max_visual_horizon_tilt_deg": worst_tilt["abs_tilt_deg"],
        "visual_horizon_status": worst_tilt["status"],
        "max_inter_shot_similarity": round(max_sim, 4),
        "has_visual_duplicate": max_sim >= 0.92,
        "model_review_fit": overall_fit,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit S01-S20 real user-sim samples for P0/P1 quality regressions.")
    parser.add_argument("samples_root", type=Path, help="Path to artifacts/user-sim-samples")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path")
    args = parser.parse_args()

    dirs = sorted(p for p in args.samples_root.iterdir() if p.is_dir() and p.name.startswith("S"))
    rows = [audit_sample_dir(d) for d in dirs]
    summary = {
        "sample_count": len(rows),
        "horizon_fail_count": sum(1 for r in rows if r["visual_horizon_status"] == "FAIL"),
        "visual_duplicate_count": sum(1 for r in rows if r["has_visual_duplicate"]),
        "short_native_reel_count": sum(1 for r in rows if r["native_reel_s"] is not None and r["native_reel_s"] < 3.0),
        "fit_distribution": {
            fit: sum(1 for r in rows if r["model_review_fit"] == fit)
            for fit in ("strong", "partial", "weak")
        },
        "samples": rows,
    }
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
