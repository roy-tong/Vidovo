"""AI Sequence Director: multi-shot narrative structure, cut rules, pacing and audio-aware sequencing."""

from __future__ import annotations

import math
from typing import Any, Literal, Optional, Sequence

from pydantic import Field

from agent360.editorial import EditorialModel
from agent360.spatial.planning import ShotCandidatePlan

# Section 5.4: recommended shot duration windows (seconds) by content profile.
PACING_RANGES_S: dict[str, tuple[float, float]] = {
    "fast_sports": (1.5, 4.0),
    "sports": (2.0, 5.0),
    "family": (3.0, 6.0),
    "close_up": (2.0, 5.0),
    "travel": (3.0, 8.0),
    "pov": (4.0, 10.0),
    "social": (2.0, 5.0),
    "pets": (2.0, 5.0),
    "performance": (2.5, 6.0),
}

# Section 5.2: preferred narrative role order per scene template.
NARRATIVE_TEMPLATES: dict[str, tuple[str, ...]] = {
    "sports_reel": ("establishing", "action", "detail", "reaction", "ending"),
    "family_memory": ("establishing", "action", "reaction", "ending"),
    "travel_log": ("establishing", "transition", "action", "detail", "ending"),
    "social_short": ("action", "detail", "reaction", "ending"),
}


class DirectedCut(EditorialModel):
    shot_id: str
    event_id: Optional[str] = None
    asset_id: str
    role: str
    scale: str
    viewpoint: Optional[str] = None
    camera_action: str
    source_range_ns: tuple[int, int]
    duration_s: float
    cut_rule: Literal[
        "opening_hook",
        "establishing_open",
        "cut_on_action",
        "cut_on_reaction",
        "wide_to_close",
        "rhythm_cut",
        "chronological_cut",
    ]
    direction_continuity: Literal["MATCHED", "JUMP_RISK", "NOT_APPLICABLE"] = "NOT_APPLICABLE"
    audio_bridge_ms: int = 0
    beat_snapped: bool = False


class SequencePlanDocument(EditorialModel):
    schema_: Literal["org.ovolab.vidovo.sequence-plan/1"] = Field(
        default="org.ovolab.vidovo.sequence-plan/1", alias="schema"
    )
    edit_goal: str
    scene: Optional[str] = None
    pacing_profile: str
    recommended_shot_duration_s: tuple[float, float]
    total_duration_s: float
    shot_count: int
    diversity_ratio: float
    duplicate_event_rate: float
    cuts: list[DirectedCut] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def _pacing_profile(scene: Optional[str], edit_goal: str, pace: Optional[str]) -> str:
    if pace == "fast" or edit_goal == "social_short":
        return "fast_sports"
    if edit_goal == "sports_reel":
        return "fast_sports" if pace != "slow" else "sports"
    if edit_goal == "pov_immersion" or scene == "pov":
        return "pov"
    if scene in PACING_RANGES_S:
        return scene
    return "sports"


def _snap_boundary_to_beat(
    boundary_ns: int,
    beat_times_ns: Sequence[int],
    *,
    min_ns: int,
    max_ns: int,
    tolerance_ns: int = 250_000_000,
) -> tuple[int, bool]:
    if not beat_times_ns:
        return boundary_ns, False
    nearest = min(beat_times_ns, key=lambda bt: abs(bt - boundary_ns))
    if abs(nearest - boundary_ns) <= tolerance_ns and min_ns <= nearest <= max_ns:
        return nearest, True
    return boundary_ns, False


def _shot_yaw_direction(plan: dict) -> Optional[float]:
    scene_dir = plan.get("scene_direction_xyz")
    if scene_dir and len(scene_dir) == 3:
        return math.atan2(float(scene_dir[0]), float(scene_dir[2]))
    return None


def _audio_bridge_for_cut(
    cut_time_ns: int,
    audio_cues: Sequence[dict[str, Any]],
    window_ns: int = 500_000_000,
) -> int:
    for cue in audio_cues:
        if cue.get("cue_type") not in ("speech_or_voice", "cheer_or_applause"):
            continue
        rng = cue.get("source_range_ns")
        if rng and rng[0] - window_ns <= cut_time_ns <= rng[1] + window_ns:
            # Suggest 300ms J-cut / L-cut audio bridge across voice or cheer boundary.
            return 300
    return 0


def expand_event_sub_ranges(
    candidate: dict,
    *,
    remaining_budget_ns: Optional[int],
    min_multi_shot_ns: int = 3_600_000_000,
) -> list[dict]:
    """Split a high-value multi-phase event into Establishing/Action/Reaction sub-shots when rich enough."""
    editorial = candidate.get("editorial")
    if not editorial:
        return [candidate]
    start_ns, end_ns = candidate.get("planned_source_range_ns", candidate["source_range_ns"])
    dur = end_ns - start_ns
    phases = editorial.get("phases") or {}
    if editorial.get("grade") != "S" or dur < min_multi_shot_ns:
        return [candidate]
    if remaining_budget_ns is not None and remaining_budget_ns < dur:
        return [candidate]

    peak = phases.get("peak")
    reaction = phases.get("reaction")
    prelude = phases.get("prelude")
    if not peak:
        return [candidate]

    sub_shots: list[dict] = []
    if prelude and prelude[1] - prelude[0] >= 1_000_000_000 and prelude[0] >= start_ns:
        sub_shots.append(
            {
                **candidate,
                "candidate_id": f"{candidate['candidate_id']}__est",
                "review_id": f"{candidate.get('review_id', candidate['candidate_id'])}__est",
                "source_range_ns": [prelude[0], prelude[1]],
                "planned_source_range_ns": [prelude[0], prelude[1]],
                "director_role_override": "establishing",
                "director_action_override": "Reveal" if editorial["scene"] == "travel" else "Static",
            }
        )
    action_start = prelude[1] if sub_shots else start_ns
    action_end = reaction[0] if (reaction and reaction[1] - reaction[0] >= 1_000_000_000 and reaction[1] <= end_ns) else end_ns
    if action_end <= action_start or not (action_start <= peak[0] < peak[1] <= action_end):
        return [candidate]
    sub_shots.append(
        {
            **candidate,
            "source_range_ns": [action_start, action_end],
            "planned_source_range_ns": [action_start, action_end],
            "director_role_override": "action",
        }
    )
    if reaction and reaction[1] - reaction[0] >= 1_000_000_000 and reaction[1] <= end_ns and reaction[0] >= action_end:
        sub_shots.append(
            {
                **candidate,
                "candidate_id": f"{candidate['candidate_id']}__react",
                "review_id": f"{candidate.get('review_id', candidate['candidate_id'])}__react",
                "source_range_ns": [reaction[0], reaction[1]],
                "planned_source_range_ns": [reaction[0], reaction[1]],
                "director_role_override": "reaction",
                "director_action_override": "Zoom" if editorial["scene"] in ("family", "social", "pets") else "Static",
            }
        )
    return sub_shots if len(sub_shots) > 1 else [candidate]


def apply_sequence_selection(
    candidates: list[dict],
    ordered: Sequence[ShotCandidatePlan],
) -> None:
    """Make the director's ordered selection authoritative for rendering and review."""
    ordered_by_id = {entry.plan.shot_id: entry for entry in ordered}
    for candidate in candidates:
        shot_id = candidate["plan"]["shot_id"]
        candidate["selected"] = shot_id in ordered_by_id
        if shot_id in ordered_by_id:
            candidate["plan"] = ordered_by_id[shot_id].plan.model_dump(mode="json", by_alias=True)


def rebuild_sequence_plan(
    candidates: Sequence[ShotCandidatePlan],
    *,
    edit_goal: str = "balanced",
    scene: Optional[str] = None,
    pace: Optional[str] = None,
    camera_action_pinned: bool = False,
) -> tuple[list[ShotCandidatePlan], SequencePlanDocument]:
    """Rebuild an ordered plan from an edited selection, keeping one selected shot per event group."""
    groups: dict[tuple[str, str], list[ShotCandidatePlan]] = {}
    for candidate in candidates:
        key = (candidate.plan.asset_id, candidate.plan.local_candidate_id)
        groups.setdefault(key, []).append(candidate)
    return direct_shot_sequence(
        list(groups.values()),
        edit_goal=edit_goal,
        scene=scene,
        pace=pace,
        camera_action_pinned=camera_action_pinned,
    )


def direct_shot_sequence(
    grouped_candidates: list[list[ShotCandidatePlan]],
    *,
    edit_goal: str = "balanced",
    scene: Optional[str] = None,
    pace: Optional[str] = None,
    beat_times_ns: Sequence[int] = (),
    audio_cues: Sequence[dict[str, Any]] = (),
    source_duration_ns: Optional[int] = None,
    camera_action_pinned: bool = False,
    excluded_shot_ids: frozenset[str] = frozenset(),
) -> tuple[list[ShotCandidatePlan], SequencePlanDocument]:
    """Order shots, diversify consecutive actions/scales, snap cuts to rhythm and emit SequencePlan."""
    profile = _pacing_profile(scene, edit_goal, pace)
    rec_min_s, rec_max_s = PACING_RANGES_S[profile]

    selected_entries: list[tuple[ShotCandidatePlan, list[ShotCandidatePlan]]] = []
    for group in grouped_candidates:
        chosen = next(
            (item for item in group if item.selected and item.plan.shot_id not in excluded_shot_ids),
            None,
        )
        if chosen is not None:
            selected_entries.append((chosen, group))

    asset_order = {
        asset_id: index
        for index, asset_id in enumerate(
            dict.fromkeys(entry[0].plan.asset_id for entry in selected_entries)
        )
    }
    selected_entries.sort(
        key=lambda entry: (asset_order[entry[0].plan.asset_id], entry[0].plan.source_range_ns)
    )

    # Diversity guard: avoid 3 consecutive shots with identical (camera_action, scale) if an alternative exists.
    if not camera_action_pinned and len(selected_entries) >= 3:
        for idx in range(2, len(selected_entries)):
            p0 = selected_entries[idx - 2][0].plan
            p1 = selected_entries[idx - 1][0].plan
            cur, group = selected_entries[idx]
            p2 = cur.plan
            sig = lambda p: (p.camera_action, p.editorial.scale if p.editorial else "medium_wide")
            if sig(p0) == sig(p1) == sig(p2):
                alt = next(
                    (
                        cand for cand in group
                        if cand.constraint_status == "SATISFIED"
                        and cand.budget_status == "INCLUDED"
                        and cand.plan.shot_id not in excluded_shot_ids
                        and sig(cand.plan) != sig(p2)
                    ),
                    None,
                )
                if alt is not None:
                    selected_entries[idx] = (alt, group)

    # Narrative ordering: social_short places highest-value hook first; others preserve time order
    # while annotating role alignment with Section 5.2 templates.
    if edit_goal == "social_short" and len(selected_entries) >= 2:
        hook_idx = max(
            range(len(selected_entries)),
            key=lambda i: (
                selected_entries[i][0].plan.viewpoint_utility.get("utility", 0.0),
                selected_entries[i][0].score,
            ),
        )
        if hook_idx != 0:
            hook = selected_entries.pop(hook_idx)
            selected_entries.insert(0, hook)

    ordered_selected: list[ShotCandidatePlan] = []
    cuts: list[DirectedCut] = []
    notes: list[str] = []
    seen_event_ids: list[str] = []

    for idx, (entry, _) in enumerate(selected_entries):
        plan = entry.plan
        start_ns, end_ns = plan.source_range_ns
        peak = plan.editorial.peak_range_ns if plan.editorial else None
        beat_snapped = False
        if beat_times_ns and idx > 0:
            min_end = peak[1] if peak else start_ns + 500_000_000
            max_end = source_duration_ns if source_duration_ns is not None else end_ns
            snapped_end, beat_snapped = _snap_boundary_to_beat(
                end_ns, beat_times_ns, min_ns=min_end, max_ns=max_end
            )
            if beat_snapped and snapped_end > start_ns:
                end_ns = snapped_end
                plan = plan.model_copy(update={"source_range_ns": (start_ns, end_ns)})
                entry = entry.model_copy(update={"plan": plan})

        role = plan.editorial.role if plan.editorial else "action"
        scale = plan.editorial.scale if plan.editorial else "medium_wide"
        viewpoint = plan.editorial.viewpoint if plan.editorial else None
        event_id = plan.editorial.event_id if plan.editorial else plan.local_candidate_id
        if event_id:
            seen_event_ids.append(event_id)

        if idx == 0:
            cut_rule: Any = "opening_hook" if edit_goal == "social_short" else (
                "establishing_open" if role == "establishing" else "chronological_cut"
            )
        elif role == "reaction":
            cut_rule = "cut_on_reaction"
        elif beat_snapped:
            cut_rule = "rhythm_cut"
        elif idx > 0 and cuts[-1].scale in ("extreme_wide", "wide") and scale in ("medium", "close_up", "detail"):
            cut_rule = "wide_to_close"
        elif role == "action":
            cut_rule = "cut_on_action"
        else:
            cut_rule = "chronological_cut"

        continuity: Literal["MATCHED", "JUMP_RISK", "NOT_APPLICABLE"] = "NOT_APPLICABLE"
        if idx > 0:
            prev_yaw = _shot_yaw_direction(ordered_selected[-1].plan.model_dump())
            curr_yaw = _shot_yaw_direction(plan.model_dump())
            if prev_yaw is not None and curr_yaw is not None:
                delta = abs((curr_yaw - prev_yaw + math.pi) % (2 * math.pi) - math.pi)
                continuity = "JUMP_RISK" if math.degrees(delta) > 120.0 else "MATCHED"

        bridge_ms = _audio_bridge_for_cut(end_ns, audio_cues) if audio_cues else 0
        dur_s = round((end_ns - start_ns) / 1_000_000_000, 3)
        if dur_s < rec_min_s:
            notes.append(f"{plan.shot_id} duration {dur_s}s is shorter than pacing floor {rec_min_s}s")
        elif dur_s > rec_max_s:
            notes.append(f"{plan.shot_id} duration {dur_s}s exceeds pacing ceiling {rec_max_s}s")

        ordered_selected.append(entry)
        cuts.append(
            DirectedCut(
                shot_id=plan.shot_id,
                event_id=event_id,
                asset_id=plan.asset_id,
                role=role,
                scale=scale,
                viewpoint=viewpoint,
                camera_action=plan.camera_action,
                source_range_ns=(start_ns, end_ns),
                duration_s=dur_s,
                cut_rule=cut_rule,
                direction_continuity=continuity,
                audio_bridge_ms=bridge_ms,
                beat_snapped=beat_snapped,
            )
        )

    unique_signatures = {(c.camera_action, c.scale) for c in cuts}
    diversity_ratio = round(len(unique_signatures) / len(cuts), 4) if cuts else 0.0
    duplicate_rate = (
        round((len(seen_event_ids) - len(set(seen_event_ids))) / len(seen_event_ids), 4)
        if seen_event_ids else 0.0
    )
    seq_plan = SequencePlanDocument(
        edit_goal=edit_goal,
        scene=scene,
        pacing_profile=profile,
        recommended_shot_duration_s=(rec_min_s, rec_max_s),
        total_duration_s=round(sum(c.duration_s for c in cuts), 3),
        shot_count=len(cuts),
        diversity_ratio=diversity_ratio,
        duplicate_event_rate=duplicate_rate,
        cuts=cuts,
        notes=notes,
    )
    return ordered_selected, seq_plan
