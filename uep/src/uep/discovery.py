from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw

from uep.media import SphericalStream
from uep.reproject import render_perspective
from uep.spatial import quaternion_from_euler


def _directions() -> Dict[str, np.ndarray]:
    return {
        "front": np.array([1.0, 0, 0, 0]),
        "right": quaternion_from_euler(yaw_rad=math.pi / 2),
        "back": quaternion_from_euler(yaw_rad=math.pi),
        "left": quaternion_from_euler(yaw_rad=-math.pi / 2),
        "up": quaternion_from_euler(pitch_rad=math.pi / 2),
        "down": quaternion_from_euler(pitch_rad=-math.pi / 2),
    }


def _signature(rgb: np.ndarray, sample_interval_ns: int) -> dict:
    views = _directions()
    values = []
    for quaternion in views.values():
        perspective = render_perspective(rgb, 64, 32, math.pi / 2, quaternion)
        values.append(perspective.astype(np.float64).mean(axis=(0, 1)) / 255)
    return {"views": values}


def _candidates_from_scores(observations: List[dict], threshold: float) -> List[dict]:
    candidates = []
    active = None
    for observation in observations:
        if observation["change_score"] > threshold and active is None:
            active = observation.copy()
        if active is not None:
            active["end_ns"] = observation["media_time_ns"] + observation["sample_interval_ns"]
        if observation["change_score"] <= threshold and active is not None:
            candidates.append(active)
            active = None
    if active is not None:
        candidates.append(active)
    return candidates


def _sample_frames(stream: SphericalStream, media_times_ns: List[int]):
    source_frames = stream.iter_frames()
    current = None
    following = next(source_frames, None)
    try:
        for media_time_ns in media_times_ns:
            while following is not None and following.media_time_ns <= media_time_ns:
                current = following
                following = next(source_frames, None)
            frame = current if current is not None else following
            if frame is None:
                break
            yield media_time_ns, frame
    finally:
        source_frames.close()


def scan_spherical_stream(
    stream: SphericalStream,
    asset_id: str,
    sample_interval_ns: int = 200_000_000,
) -> dict:
    if sample_interval_ns <= 0:
        raise ValueError("sample interval must be positive")
    observations = []
    previous = None
    media_times = list(range(0, stream.duration_ns, sample_interval_ns))
    for media_time_ns, frame in _sample_frames(stream, media_times):
        signature = _signature(frame.rgb, sample_interval_ns)
        change_score = (
            float(np.mean(np.abs(np.asarray(signature["views"]) - np.asarray(previous["views"]))))
            if previous is not None
            else 0.0
        )
        observations.append(
            {
                "media_time_ns": media_time_ns,
                "sample_interval_ns": sample_interval_ns,
                "pts_ticks": frame.pts_ticks,
                "time_base": str(frame.time_base),
                "change_score": change_score,
            }
        )
        previous = signature
    scores = [observation["change_score"] for observation in observations]
    median = float(np.median(scores)) if scores else 0.0
    mad = float(np.median(np.abs(np.asarray(scores) - median))) if scores else 0.0
    threshold = max(0.001, median + 3 * mad)
    candidates = []
    for index, candidate in enumerate(_candidates_from_scores(observations, threshold)):
        candidates.append(
            {
                "candidate_id": f"candidate_{index + 1:04d}",
                "asset_id": asset_id,
                "source_range_ns": [candidate["media_time_ns"], candidate["end_ns"]],
                "event": {"type": "visual_change", "description": "Low-cost multi-direction visual change signal"},
                "subjects": [],
                "viewpoint": None,
                "motion": None,
                "signal_strength": candidate["change_score"],
                "confidence": None,
                "evidence_refs": [],
                "status": "UNVERIFIED",
            }
        )
    return {
        "schema": "uep.candidate-pool/1",
        "asset_id": asset_id,
        "source_duration_ns": stream.duration_ns,
        "sample_interval_ns": sample_interval_ns,
        "planned_temporal_coverage": 1.0,
        "coverage_semantics": "Every source time interval is included in the scan plan; frames may be skipped by the sampling interval.",
        "observation_count": len(observations),
        "adaptive_change_threshold": threshold,
        "observations": observations,
        "candidates": candidates,
        "selected_highlights": [],
        "selection_status": "NOT_STARTED",
    }


def _write_contact_sheet(stream: SphericalStream, candidate: dict, output_path: Path) -> None:
    start, end = candidate["source_range_ns"]
    times = sorted(set((start, (start + end) // 2, max(start, end - 1))))
    directions = _directions()
    tile_width, tile_height = 320, 180
    sheet = Image.new("RGB", (tile_width * len(times), tile_height + 24), "black")
    for column, media_time_ns in enumerate(times):
        frame = stream.read_frame(media_time_ns)
        view = render_perspective(frame.rgb, tile_width, tile_height, math.pi / 2, directions["front"])
        sheet.paste(Image.fromarray(view), (column * tile_width, 24))
        ImageDraw.Draw(sheet).text((column * tile_width + 6, 6), f"{media_time_ns / 1e9:.3f}s", fill="white")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output_path)


def write_candidate_pool(
    stream: SphericalStream,
    asset_id: str,
    output_directory: Path,
    sample_interval_ns: int = 200_000_000,
) -> dict:
    report = scan_spherical_stream(stream, asset_id, sample_interval_ns)
    output_directory.mkdir(parents=True, exist_ok=True)
    for candidate in report["candidates"]:
        preview = output_directory / f"{candidate['candidate_id']}.jpg"
        _write_contact_sheet(stream, candidate, preview)
        candidate["evidence_refs"] = [preview.name]
    (output_directory / "candidate_pool.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report
