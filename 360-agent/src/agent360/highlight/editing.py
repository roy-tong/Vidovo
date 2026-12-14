"""Highlight editing: scene-aware durations, four-stage structure, dedupe and pacing."""

from __future__ import annotations

from typing import Optional, Sequence

from agent360.highlight.contracts import (
    EditCut,
    EditPlan,
    EventCandidate,
    Highlight,
    PhaseAllocation,
    ShotDesign,
)
from agent360.highlight.taxonomy import (
    edit_goal_duration_multiplier,
    MIN_PHASE_NS,
    EventPhase,
    HighlightCategory,
    canonical_scene,
    phase_ratios,
    recommended_duration_ns,
)


def _default_max_shots(target_duration_ns: Optional[int]) -> int:
    if target_duration_ns is None:
        return 8
    seconds = target_duration_ns / 1_000_000_000
    if seconds <= 30:
        return 7
    if seconds <= 60:
        return 10
    return 12


def _event_window(event: EventCandidate, duration_ns: int) -> tuple[int, int]:
    start_ns, end_ns = event.source_range_ns
    if end_ns - start_ns <= duration_ns:
        return start_ns, end_ns
    peak = next((phase for phase in event.phases if phase.phase == "peak"), event.phases[0])
    peak_center = (peak.start_ns + peak.end_ns) // 2
    start_ns = peak_center - int(duration_ns * 0.40)
    start_ns = max(event.source_range_ns[0], min(event.source_range_ns[1] - duration_ns, start_ns))
    return start_ns, start_ns + duration_ns


def _phase_structure(
    event: EventCandidate,
    start_ns: int,
    end_ns: int,
) -> list[PhaseAllocation]:
    duration_ns = end_ns - start_ns
    if duration_ns < 5 * MIN_PHASE_NS:
        return [PhaseAllocation(phase="peak", start_ns=start_ns, end_ns=end_ns, ratio=1.0)]
    ratios = phase_ratios(event.categories[0])
    allocations: list[PhaseAllocation] = []
    cursor = start_ns
    phases = [phase for phase in ("prelude", "build_up", "peak", "reaction", "resolution")]
    for index, phase in enumerate(phases):
        if index == len(phases) - 1:
            phase_end = end_ns
        else:
            phase_duration = max(MIN_PHASE_NS, int(round(duration_ns * ratios[phase])))
            phase_end = min(end_ns, cursor + phase_duration)
        if phase_end <= cursor:
            phase_end = min(end_ns, cursor + MIN_PHASE_NS)
        allocations.append(
            PhaseAllocation(
                phase=phase,  # type: ignore[arg-type]
                start_ns=cursor,
                end_ns=phase_end,
                ratio=round((phase_end - cursor) / duration_ns, 6),
            )
        )
        cursor = phase_end
        if cursor >= end_ns:
            break
    if allocations[-1].end_ns != end_ns:
        allocations[-1] = allocations[-1].model_copy(
            update={
                "end_ns": end_ns,
                "ratio": round((end_ns - allocations[-1].start_ns) / duration_ns, 6),
            }
        )
    return allocations


def _role_for(
    event: EventCandidate,
    *,
    index: int,
    total: int,
    cut_start_ns: int,
    cut_end_ns: int,
) -> str:
    peak = next((phase for phase in event.phases if phase.phase == "peak"), None)
    if index == 0:
        return "opening"
    if index == total - 1:
        return "closing"
    if peak and cut_start_ns <= peak.start_ns < cut_end_ns:
        return "peak"
    if any(category in ("emotion", "interaction") for category in event.categories):
        return "reaction"
    return "build"


def _best_shot(
    event: EventCandidate,
    shots_by_event: dict[str, list[ShotDesign]],
) -> Optional[ShotDesign]:
    candidates = [
        shot for shot in shots_by_event.get(event.event_id, [])
        if shot.status != "REJECTED"
    ]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda shot: (
            shot.quality.score if shot.quality else 0.0,
            shot.camera_path.status == "PASS" if shot.camera_path else False,
            shot.viewpoint.utility,
        ),
    )


def _trim_cut(event: EventCandidate, duration_ns: int) -> tuple[int, int, bool]:
    start_ns, end_ns = _event_window(event, duration_ns)
    return start_ns, end_ns, end_ns - start_ns != duration_ns


def plan_edit(
    highlights: Sequence[Highlight],
    shots: Sequence[ShotDesign],
    events: Sequence[EventCandidate],
    *,
    target_duration_ns: Optional[int] = None,
    max_shots: Optional[int] = None,
    edit_goal: str = "balanced",
) -> EditPlan:
    """Assemble selected events into a narrative sequence without padding weak material."""
    event_by_id = {event.event_id: event for event in events}
    shots_by_event: dict[str, list[ShotDesign]] = {}
    for shot in shots:
        shots_by_event.setdefault(shot.event_id, []).append(shot)

    selected_highlights = [highlight for highlight in highlights if highlight.selection == "selected"]
    entries: list[tuple[Highlight, EventCandidate, ShotDesign]] = []
    for highlight in selected_highlights:
        event = event_by_id.get(highlight.event_id)
        if event is None:
            continue
        shot = _best_shot(event, shots_by_event)
        if shot is None:
            continue
        entries.append((highlight, event, shot))

    if edit_goal in ("social_short", "highlight_reel"):
        entries.sort(key=lambda item: (-item[0].event_value.score, item[1].source_range_ns[0]))
    else:
        entries.sort(key=lambda item: (item[1].source_range_ns[0], -item[0].event_value.score))

    limit = max_shots or _default_max_shots(target_duration_ns)
    cuts: list[EditCut] = []
    used_ns = 0
    categories: list[HighlightCategory] = []
    for highlight, event, shot in entries:
        if len(cuts) >= limit:
            break
        category = event.categories[0]
        if len(categories) >= 2 and categories[-1] == categories[-2] == category:
            continue
        peak = next((phase for phase in event.phases if phase.phase == "peak"), event.phases[0])
        peak_duration_ns = peak.end_ns - peak.start_ns
        duration_ns = recommended_duration_ns(
            category,
            peak_duration_ns=peak_duration_ns,
            scene=canonical_scene(event.scene_profile),
        )
        duration_ns = int(round(duration_ns * edit_goal_duration_multiplier(edit_goal)))
        duration_ns = min(duration_ns, event.source_range_ns[1] - event.source_range_ns[0])
        if target_duration_ns is not None:
            remaining_ns = target_duration_ns - used_ns
            if remaining_ns < 1_000_000_000:
                break
            duration_ns = min(duration_ns, remaining_ns)
        start_ns, end_ns, _ = _trim_cut(event, duration_ns)
        if not (start_ns <= peak.start_ns < peak.end_ns <= end_ns):
            # Re-center once; if the peak still cannot fit, skip this shot.
            peak_center = (peak.start_ns + peak.end_ns) // 2
            start_ns = max(event.source_range_ns[0], peak_center - int(duration_ns * 0.40))
            end_ns = min(event.source_range_ns[1], start_ns + duration_ns)
            start_ns = max(event.source_range_ns[0], end_ns - duration_ns)
            if not (start_ns <= peak.start_ns < peak.end_ns <= end_ns):
                continue
        actual_duration_ns = end_ns - start_ns
        if actual_duration_ns <= 0:
            continue
        role = _role_for(
            event,
            index=len(cuts),
            total=len(entries),
            cut_start_ns=start_ns,
            cut_end_ns=end_ns,
        )
        cuts.append(
            EditCut(
                shot_id=shot.shot_id,
                event_id=event.event_id,
                start_ns=start_ns,
                end_ns=end_ns,
                duration_ns=actual_duration_ns,
                role=role,  # type: ignore[arg-type]
                phase_structure=_phase_structure(event, start_ns, end_ns),
                transition="cut",
            )
        )
        used_ns += actual_duration_ns
        categories.append(category)
        if target_duration_ns is not None and used_ns >= target_duration_ns:
            break

    unique_categories = len(set(categories))
    diversity_ratio = unique_categories / len(cuts) if cuts else 0.0
    notes: list[str] = []
    if target_duration_ns is not None:
        if used_ns < target_duration_ns:
            notes.append(
                "Quality floor not met; output is shorter than the requested target instead of padding weak shots."
            )
        elif used_ns > target_duration_ns:
            notes.append("Final cut was trimmed to the requested target duration.")
    if not cuts:
        status = "EMPTY"
    elif target_duration_ns is None:
        status = "SATISFIED"
    elif used_ns < target_duration_ns:
        status = "SHORTER_THAN_TARGET"
    elif any(cut.duration_ns < recommended_duration_ns(
        next(event.categories[0] for event in events if event.event_id == cut.event_id),
        scene=next(event.scene_profile for event in events if event.event_id == cut.event_id),
    ) for cut in cuts):
        status = "TRIMMED"
    else:
        status = "SATISFIED"
    if diversity_ratio < 0.5 and len(cuts) >= 3:
        notes.append("Low category diversity; avoid repeating the same highlight type consecutively.")
    return EditPlan(
        target_duration_ns=target_duration_ns,
        total_duration_ns=used_ns,
        cuts=cuts,
        shot_count=len(cuts),
        diversity_ratio=round(diversity_ratio, 6),
        status=status,  # type: ignore[arg-type]
        notes=notes,
    )


def phase_for_time(cut: EditCut, media_time_ns: int) -> EventPhase:
    for phase in cut.phase_structure:
        if phase.start_ns <= media_time_ns < phase.end_ns:
            return phase.phase
    return cut.phase_structure[-1].phase


def cut_overlaps(left: EditCut, right: EditCut) -> bool:
    return left.start_ns < right.end_ns and right.start_ns < left.end_ns
