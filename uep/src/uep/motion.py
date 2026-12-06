from __future__ import annotations

from typing import List

import numpy as np

from uep.media import SensorStream
from uep.spatial import normalize_quaternion


def _window_scores(samples: List[dict], window_ns: int) -> List[dict]:
    windows = {}
    for sample in samples:
        index = sample["media_time_ns"] // window_ns
        window = windows.setdefault(index, {"scores": [], "poses": []})
        if sample.get("gyro"):
            window["scores"].append(float(np.linalg.norm(sample["gyro"])))
        if sample.get("accl"):
            window["scores"].append(float(np.linalg.norm(sample["accl"])))
        if sample.get("pose_quaternion_wxyz"):
            window["poses"].append(sample["pose_quaternion_wxyz"])
    result = []
    previous_pose = None
    for index, window in sorted(windows.items()):
        scores = window["scores"]
        if window["poses"]:
            first = normalize_quaternion(window["poses"][0])
            last = normalize_quaternion(window["poses"][-1])
            if previous_pose is not None:
                boundary_dot = min(1.0, abs(float(np.dot(previous_pose, first))))
                scores.append(2 * np.arccos(boundary_dot))
            dot = min(1.0, abs(float(np.dot(first, last))))
            scores.append(2 * np.arccos(dot))
            previous_pose = last
        result.append(
            {
                "start_ns": index * window_ns,
                "end_ns": (index + 1) * window_ns,
                "score": max(scores, default=0.0),
            }
        )
    return result


def _merge_windows(windows: List[dict], event_type: str) -> List[dict]:
    merged = []
    for window in windows:
        if not merged or window["start_ns"] > merged[-1]["end_ns"]:
            merged.append(window.copy())
        else:
            merged[-1]["end_ns"] = window["end_ns"]
            merged[-1]["score"] = max(merged[-1]["score"], window["score"])
    return [
        {
            "candidate_id": f"motion_{index + 1:04d}",
            "source_range_ns": [window["start_ns"], window["end_ns"]],
            "event": {"type": event_type, "description": "Adaptive sensor motion signal"},
            "signal_strength": window["score"],
            "confidence": None,
            "evidence_refs": [],
            "status": "UNVERIFIED",
        }
        for index, window in enumerate(merged)
    ]


def motion_candidates(sensor_stream: SensorStream, window_ns: int = 200_000_000) -> List[dict]:
    if window_ns <= 0:
        raise ValueError("motion window must be positive")
    samples = sensor_stream.read_range(-1_000_000_000_000_000, 1_000_000_000_000_000)
    scores = [window["score"] for window in _window_scores(samples, window_ns)]
    if not scores:
        return []
    lower, upper = np.percentile(scores, [25, 75])
    threshold = max(1e-9, lower + 0.5 * (upper - lower))
    active = [window for window in _window_scores(samples, window_ns) if window["score"] > threshold]
    return _merge_windows(active, "sensor_motion")


def merge_candidate_events(events: List[dict], gap_ns: int = 200_000_000) -> List[dict]:
    merged = []
    for event in sorted(events, key=lambda item: item["source_range_ns"][0]):
        if not merged or event["source_range_ns"][0] > merged[-1]["source_range_ns"][1] + gap_ns:
            merged.append(event.copy())
            continue
        previous = merged[-1]
        previous["source_range_ns"][1] = max(previous["source_range_ns"][1], event["source_range_ns"][1])
        previous["signal_strength"] = max(previous.get("signal_strength") or 0, event.get("signal_strength") or 0)
        previous["event"]["type"] = "+".join(sorted({previous["event"]["type"], event["event"]["type"]}))
        previous["evidence_refs"] = sorted(set(previous["evidence_refs"] + event["evidence_refs"]))
    return merged


def fuse_candidate_signals(groups: List[List[dict]], gap_ns: int = 200_000_000) -> List[dict]:
    sources = sorted(
        [candidate for group in groups for candidate in group],
        key=lambda item: (item["source_range_ns"][0], item["candidate_id"]),
    )
    merged = []
    for source in sources:
        signal = source["event"]["type"]
        if not merged or source["source_range_ns"][0] > merged[-1]["source_range_ns"][1] + gap_ns:
            merged.append(
                {
                    "candidate_id": f"candidate_{len(merged) + 1:04d}",
                    "source_range_ns": list(source["source_range_ns"]),
                    "event": {"type": "UNKNOWN", "description": "Unverified multi-signal candidate"},
                    "source_signals": [signal],
                    "source_candidate_ids": [source["candidate_id"]],
                    "evidence_refs": list(source.get("evidence_refs", [])),
                    "confidence": None,
                    "status": "UNVERIFIED",
                }
            )
            continue
        previous = merged[-1]
        previous["source_range_ns"][1] = max(previous["source_range_ns"][1], source["source_range_ns"][1])
        previous["source_signals"] = sorted(set(previous["source_signals"] + [signal]))
        previous["source_candidate_ids"] = sorted(set(previous["source_candidate_ids"] + [source["candidate_id"]]))
        previous["evidence_refs"] = sorted(set(previous["evidence_refs"] + source.get("evidence_refs", [])))
    return merged
