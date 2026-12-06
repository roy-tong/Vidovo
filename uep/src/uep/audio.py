from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import av
import numpy as np


def audio_energy_candidates(observations, window_ns: int = 200_000_000) -> list[dict]:
    scores = [observation["rms"] for observation in observations]
    if not scores:
        return []
    median = float(np.median(scores))
    mad = float(np.median(np.abs(np.asarray(scores) - median)))
    threshold = max(1e-6, median + 3 * mad)
    candidates = []
    for observation in observations:
        if observation["rms"] <= threshold:
            continue
        start_ns = observation["media_time_ns"]
        candidates.append(
            {
                "candidate_id": f"audio_{len(candidates) + 1:04d}",
                "source_range_ns": [start_ns, start_ns + window_ns],
                "event": {"type": "audio_peak", "description": "Unverified audio energy peak"},
                "signal_strength": observation["rms"],
                "confidence": None,
                "evidence_refs": [],
                "status": "UNVERIFIED",
            }
        )
    return candidates


def analyze_audio_file(source_path: Path, window_ns: int = 200_000_000) -> dict:
    windows = {}
    sample_count = 0
    with av.open(str(source_path)) as container:
        if not container.streams.audio:
            return {"schema": "uep.audio-analysis/1", "status": "UNAVAILABLE", "sample_count": 0, "observations": [], "candidates": []}
        audio = container.streams.audio[0]
        for frame in container.decode(audio=0):
            values = frame.to_ndarray()
            if np.issubdtype(values.dtype, np.integer):
                values = values.astype(np.float64) / np.iinfo(values.dtype).max
            else:
                values = values.astype(np.float64)
            sample_count += values.shape[-1]
            if frame.pts is not None and frame.time_base is not None:
                media_time_ns = round(Fraction(frame.pts) * Fraction(frame.time_base) * 1_000_000_000)
            else:
                media_time_ns = round(sample_count / audio.sample_rate * 1_000_000_000)
            window_index = media_time_ns // window_ns
            windows.setdefault(window_index, []).append(values.reshape(-1))
    observations = []
    for index, values in sorted(windows.items()):
        flattened = np.concatenate(values)
        observations.append(
            {
                "media_time_ns": index * window_ns,
                "rms": float(np.sqrt(np.mean(np.square(flattened)))) if flattened.size else 0.0,
            }
        )
    return {
        "schema": "uep.audio-analysis/1",
        "status": "AVAILABLE",
        "sample_count": sample_count,
        "observations": observations,
        "candidates": audio_energy_candidates(observations, window_ns),
    }
