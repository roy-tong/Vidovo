from __future__ import annotations


def plan_segments(duration_ns: int, segment_ns: int, overlap_ns: int = 0) -> dict:
    """Plan bounded decode/analysis segments for long media.

    This is the scheduling primitive only; it does not decode or stitch media.
    """
    if duration_ns <= 0:
        raise ValueError("duration_ns must be positive")
    if segment_ns <= 0:
        raise ValueError("segment_ns must be positive")
    if overlap_ns < 0 or overlap_ns >= segment_ns:
        raise ValueError("overlap_ns must be >= 0 and smaller than segment_ns")
    segments = []
    start = 0
    while start < duration_ns:
        end = min(start + segment_ns, duration_ns)
        segments.append({"index": len(segments), "start_ns": start, "end_ns": end, "duration_ns": end - start})
        if end == duration_ns:
            break
        start = end - overlap_ns
    return {
        "schema": "org.ovolab.vidovo.media-segment-plan/1",
        "duration_ns": duration_ns,
        "segment_ns": segment_ns,
        "overlap_ns": overlap_ns,
        "segment_count": len(segments),
        "segments": segments,
        "note": "Decode, cache and resume are separate PERF/MEDIA steps.",
    }
