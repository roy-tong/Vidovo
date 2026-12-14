"""Bounded, segment-aware media decoding for long panoramic sources.

`iter_segment_frames` streams decoded frames once and attributes each frame to a
bounded segment. It never loads the whole file into memory; overlap frames are
emitted once and recorded in the segment plan.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterator, Optional

import av

from agent360.media_plan import plan_segments


def probe_duration_ns(path: Path) -> int:
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise ValueError("source has no video stream")
        duration = container.duration
        if duration:
            return int(duration * 1000)
        stream = container.streams.video[0]
        if stream.duration and stream.time_base:
            return int(float(stream.duration * stream.time_base) * 1_000_000_000)
        raise ValueError("source duration is unknown")


def iter_segment_frames(
    path: Path,
    segment_ns: int,
    *,
    overlap_ns: int = 0,
    duration_ns: Optional[int] = None,
) -> Iterator[tuple[dict, object]]:
    """Yield ``(segment, frame)`` with strictly increasing decoded timestamps."""
    total_ns = duration_ns or probe_duration_ns(Path(path))
    plan = plan_segments(total_ns, segment_ns, overlap_ns)
    segments = plan["segments"]
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        start_ns = int(float((stream.start_time or 0) * (stream.time_base or 0)) * 1_000_000_000)
        index = 0
        last_ts_ns: Optional[int] = None
        for frame in container.decode(stream):
            if frame.pts is None or stream.time_base is None:
                continue
            ts_ns = int(float(frame.pts * stream.time_base) * 1_000_000_000) - start_ns
            if ts_ns < 0:
                continue
            if last_ts_ns is not None and ts_ns <= last_ts_ns:
                continue
            while index < len(segments) and ts_ns >= segments[index]["end_ns"]:
                index += 1
            if index >= len(segments):
                break
            if ts_ns < segments[index]["start_ns"]:
                continue
            last_ts_ns = ts_ns
            yield segments[index], frame


def segment_frame_counts(
    path: Path,
    segment_ns: int,
    *,
    overlap_ns: int = 0,
) -> dict:
    """Count decoded frames per segment without retaining frames."""
    counts: dict[int, int] = {}
    first_ts: Optional[int] = None
    last_ts: Optional[int] = None
    for segment, frame in iter_segment_frames(Path(path), segment_ns, overlap_ns=overlap_ns):
        counts[segment["index"]] = counts.get(segment["index"], 0) + 1
        ts_ns = int(float(frame.pts * frame.time_base) * 1_000_000_000)
        first_ts = ts_ns if first_ts is None else min(first_ts, ts_ns)
        last_ts = ts_ns if last_ts is None else max(last_ts, ts_ns)
    total = sum(counts.values())
    return {
        "schema": "org.ovolab.vidovo.segment-decode-report/1",
        "frame_count": total,
        "segment_frame_counts": [
            {"index": index, "frame_count": count}
            for index, count in sorted(counts.items())
        ],
        "first_timestamp_ns": first_ts,
        "last_timestamp_ns": last_ts,
        "note": "Counts come from a single streaming decode; they do not prove a real 1-hour run.",
    }
