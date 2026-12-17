"""AI-006: Event Phase & Key-Action Recognition.

Detects accurate event phases (setup -> build_up -> peak -> outcome -> reaction -> tail)
and exact ``key_action_time_ns`` from real motion velocity/acceleration profiles, audio bursts,
and semantic cues — replacing fixed percentage splits so Director trimming preserves real climaxes.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

from agent360.understanding.audio_intel import AudioEvent
from agent360.v2.contracts import EventPhaseV2

MIN_PHASE_NS = 200_000_000  # 200 ms


def recognize_event_phases(
    start_ns: int,
    end_ns: int,
    *,
    motion_series: Sequence[tuple[int, float]] = (),
    audio_events: Sequence[AudioEvent] = (),
    key_action_hint_ns: Optional[int] = None,
) -> dict[str, Any]:
    """Segment [start_ns, end_ns] into causal phases anchored on observed peak energy/action."""
    if end_ns <= start_ns:
        raise ValueError("end_ns must be strictly greater than start_ns")
    dur = end_ns - start_ns
    if dur < 3 * MIN_PHASE_NS:
        mid = (start_ns + end_ns) // 2
        return {
            "key_action_time_ns": mid,
            "phases": [EventPhaseV2(phase="peak", start_ns=start_ns, end_ns=end_ns)],
            "evidence": ["short_event_single_peak"],
        }

    # Combine motion_series & audio burst energy to locate peak timestamp and half-max peak span
    evidence: list[str] = []
    in_window_motion = [
        (int(t), max(0.0, float(v)))
        for t, v in motion_series
        if start_ns <= int(t) <= end_ns
    ]
    in_window_motion.sort(key=lambda item: item[0])

    impact_audio = [
        a for a in audio_events
        if a.end_ns >= start_ns and a.start_ns <= end_ns and a.label in ("impact_action", "laughter_cheer", "applause")
    ]

    if key_action_hint_ns is not None and start_ns <= key_action_hint_ns <= end_ns:
        peak_t = int(key_action_hint_ns)
        evidence.append("explicit_key_action_hint")
    elif in_window_motion:
        peak_t, peak_val = max(in_window_motion, key=lambda item: item[1])
        evidence.append(f"motion_peak:{peak_val:.3f}@{peak_t}")
        # If an impact/cheer audio event occurs near peak, refine anchor slightly
        if impact_audio:
            strongest_a = max(impact_audio, key=lambda a: a.rms_db)
            a_mid = (max(start_ns, strongest_a.start_ns) + min(end_ns, strongest_a.end_ns)) // 2
            if abs(a_mid - peak_t) <= 1_000_000_000:
                peak_t = int(round(0.7 * peak_t + 0.3 * a_mid))
                evidence.append(f"audio_corroborated:{strongest_a.label}")
    elif impact_audio:
        strongest_a = max(impact_audio, key=lambda a: a.rms_db)
        peak_t = (max(start_ns, strongest_a.start_ns) + min(end_ns, strongest_a.end_ns)) // 2
        evidence.append(f"audio_peak:{strongest_a.label}")
    else:
        peak_t = (start_ns + end_ns) // 2
        evidence.append("fallback_midpoint_no_kinematics")

    # Determine peak phase window from half-maximum motion envelope when available
    if len(in_window_motion) >= 3:
        max_v = max(v for _, v in in_window_motion)
        half_v = max_v * 0.55
        above = [t for t, v in in_window_motion if v >= half_v and abs(t - peak_t) <= max(dur // 2, 1_500_000_000)]
        if above:
            pk_start = max(start_ns, min(above) - MIN_PHASE_NS // 2)
            pk_end = min(end_ns, max(above) + MIN_PHASE_NS // 2)
        else:
            pk_half = max(MIN_PHASE_NS, int(dur * 0.16))
            pk_start = max(start_ns, peak_t - pk_half)
            pk_end = min(end_ns, peak_t + pk_half)
    else:
        pk_half = max(MIN_PHASE_NS, int(dur * 0.16))
        pk_start = max(start_ns, peak_t - pk_half)
        pk_end = min(end_ns, peak_t + pk_half)

    if pk_end - pk_start < MIN_PHASE_NS:
        pk_start = max(start_ns, peak_t - MIN_PHASE_NS // 2)
        pk_end = min(end_ns, pk_start + MIN_PHASE_NS)
        if pk_end > end_ns:
            pk_end = end_ns
            pk_start = max(start_ns, pk_end - MIN_PHASE_NS)

    phases: list[EventPhaseV2] = []
    pre_span = pk_start - start_ns
    if pre_span >= 2 * MIN_PHASE_NS:
        split = start_ns + int(round(pre_span * 0.55))
        phases.append(EventPhaseV2(phase="setup", start_ns=start_ns, end_ns=split))
        phases.append(EventPhaseV2(phase="build_up", start_ns=split, end_ns=pk_start))
    elif pre_span >= MIN_PHASE_NS:
        phases.append(EventPhaseV2(phase="build_up", start_ns=start_ns, end_ns=pk_start))
    else:
        pk_start = start_ns

    phases.append(EventPhaseV2(phase="peak", start_ns=pk_start, end_ns=pk_end))

    post_span = end_ns - pk_end
    # Check if reaction audio (cheer/laughter/applause) follows peak
    post_reaction = [a for a in impact_audio if a.start_ns >= pk_end and a.label in ("laughter_cheer", "applause")]
    if post_span >= 3 * MIN_PHASE_NS:
        out_end = pk_end + int(round(post_span * 0.35))
        react_end = pk_end + int(round(post_span * 0.72))
        if post_reaction:
            react_end = min(end_ns - MIN_PHASE_NS, max(out_end + MIN_PHASE_NS, post_reaction[0].end_ns))
        phases.append(EventPhaseV2(phase="outcome", start_ns=pk_end, end_ns=out_end))
        phases.append(EventPhaseV2(phase="reaction", start_ns=out_end, end_ns=react_end))
        if end_ns - react_end >= MIN_PHASE_NS:
            phases.append(EventPhaseV2(phase="tail", start_ns=react_end, end_ns=end_ns))
        else:
            phases[-1] = EventPhaseV2(phase="reaction", start_ns=out_end, end_ns=end_ns)
    elif post_span >= 2 * MIN_PHASE_NS:
        split = pk_end + post_span // 2
        phases.append(EventPhaseV2(phase="outcome", start_ns=pk_end, end_ns=split))
        phases.append(EventPhaseV2(phase="reaction", start_ns=split, end_ns=end_ns))
    elif post_span >= MIN_PHASE_NS:
        phases.append(EventPhaseV2(phase="reaction", start_ns=pk_end, end_ns=end_ns))
    else:
        phases[-1] = EventPhaseV2(phase="peak", start_ns=phases[-1].start_ns, end_ns=end_ns)

    return {
        "key_action_time_ns": max(start_ns, min(end_ns, peak_t)),
        "phases": phases,
        "evidence": evidence,
    }
