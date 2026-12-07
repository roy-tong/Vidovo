from __future__ import annotations

import json
import math
from concurrent.futures import CancelledError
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


def _sample_frames(
    stream: SphericalStream,
    media_times_ns: List[int],
    start_ns: int = 0,
    end_ns: int | None = None,
):
    if start_ns:
        for media_time_ns in media_times_ns:
            yield media_time_ns, stream.read_frame(media_time_ns)
        return
    source_frames = stream.iter_frames(start_ns=start_ns, end_ns=end_ns)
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


def scan_spherical_observations(
    stream: SphericalStream,
    asset_id: str,
    sample_interval_ns: int = 200_000_000,
    start_ns: int = 0,
    end_ns: int | None = None,
    cancelled=None,
) -> dict:
    if sample_interval_ns <= 0:
        raise ValueError("sample interval must be positive")
    end_ns = stream.duration_ns if end_ns is None else min(end_ns, stream.duration_ns)
    if start_ns < 0 or end_ns <= start_ns:
        raise ValueError("observation range must be positive and non-empty")
    cancelled = cancelled or (lambda: False)
    observations = []
    first_sample_ns = (
        (start_ns + sample_interval_ns - 1) // sample_interval_ns * sample_interval_ns
    )
    media_times = list(range(first_sample_ns, end_ns, sample_interval_ns))
    for media_time_ns, frame in _sample_frames(stream, media_times, start_ns, end_ns):
        if cancelled():
            raise CancelledError("spherical observation scan cancelled")
        signature = _signature(frame.rgb, sample_interval_ns)
        observations.append(
            {
                "media_time_ns": media_time_ns,
                "sample_interval_ns": sample_interval_ns,
                "pts_ticks": frame.pts_ticks,
                "time_base": str(frame.time_base),
                "views": np.asarray(signature["views"]).tolist(),
            }
        )
    return {
        "schema": "uep.spherical-observations/1",
        "asset_id": asset_id,
        "source_duration_ns": stream.duration_ns,
        "sample_interval_ns": sample_interval_ns,
        "start_ns": start_ns,
        "end_ns": end_ns,
        "observation_count": len(observations),
        "observations": observations,
    }


def build_candidate_pool(
    asset_id: str,
    source_duration_ns: int,
    sample_interval_ns: int,
    observations,
) -> dict:
    if sample_interval_ns <= 0:
        raise ValueError("sample interval must be positive")
    fused_observations = []
    previous_views = None
    for source_observation in sorted(observations, key=lambda item: item["media_time_ns"]):
        observation = dict(source_observation)
        views = observation.get("views")
        if views is not None:
            observation["change_score"] = (
                float(np.mean(np.abs(np.asarray(views) - previous_views)))
                if previous_views is not None
                else 0.0
            )
            previous_views = np.asarray(views)
        else:
            observation["change_score"] = observation.get("change_score", 0.0)
        fused_observations.append(observation)
    scores = [observation["change_score"] for observation in fused_observations]
    median = float(np.median(scores)) if scores else 0.0
    mad = float(np.median(np.abs(np.asarray(scores) - median))) if scores else 0.0
    threshold = max(0.001, median + 3 * mad)
    candidates = []
    for index, candidate in enumerate(_candidates_from_scores(fused_observations, threshold)):
        candidates.append(
            {
                "candidate_id": f"candidate_{index + 1:04d}",
                "asset_id": asset_id,
                "source_range_ns": [
                    candidate["media_time_ns"],
                    min(candidate["end_ns"], source_duration_ns),
                ],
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
        "source_duration_ns": source_duration_ns,
        "sample_interval_ns": sample_interval_ns,
        "planned_temporal_coverage": 1.0,
        "coverage_semantics": "Every source time interval is included in the scan plan; frames may be skipped by the sampling interval.",
        "observation_count": len(fused_observations),
        "adaptive_change_threshold": threshold,
        "observations": fused_observations,
        "candidates": candidates,
        "selected_highlights": [],
        "selection_status": "NOT_STARTED",
    }


def scan_spherical_stream(
    stream: SphericalStream,
    asset_id: str,
    sample_interval_ns: int = 200_000_000,
) -> dict:
    observation_report = scan_spherical_observations(
        stream, asset_id, sample_interval_ns
    )
    return build_candidate_pool(
        asset_id,
        stream.duration_ns,
        sample_interval_ns,
        observation_report["observations"],
    )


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
