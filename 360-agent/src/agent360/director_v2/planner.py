"""DIR-506, DIR-507, DIR-508: Narrative-First Sequence Planner, Pacing Optimizer & Audio Director.

Replaces rigid 'planar -> spatial -> planar' ordering with narrative-role optimization:
max_S sum(w_e*E_i + w_q*Q_i + w_n*N_i) + w_d*D(S) + w_c*C(S) - w_r*R(S) - w_k*K(S)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.director_v2.event_graph import CrossAssetEventGraph
from agent360.director_v2.intent import EditIntentContractV2
from agent360.director_v2.shot_pool import UnifiedShotPool
from agent360.v2.contracts import CandidateShotV2, SequenceValueScore, ShotRoleV2

# Narrative arc templates by goal/scene — any role may be filled by Spatial OR Planar shots!
NARRATIVE_ROLE_ARCS: dict[str, tuple[ShotRoleV2, ...]] = {
    "sports": ("HOOK", "ESTABLISHING", "BUILD_UP", "PEAK", "REACTION", "TRANSITION", "CLOSURE"),
    "family": ("HOOK", "ESTABLISHING", "ACTION", "REACTION", "DETAIL", "CLOSURE"),
    "travel": ("HOOK", "ESTABLISHING", "TRANSITION", "ACTION", "BREATHING", "CLOSURE"),
    "aerial": ("ESTABLISHING", "TRANSITION", "PEAK", "BREATHING", "CLOSURE"),
    "interview": ("HOOK", "CONTEXT", "B_ROLL", "PEAK", "REACTION", "CLOSURE"),
    "tutorial": ("HOOK", "CONTEXT", "ACTION", "DETAIL", "CLOSURE"),
    "default": ("HOOK", "ESTABLISHING", "BUILD_UP", "ACTION", "PEAK", "REACTION", "CLOSURE"),
}

# Section 9.2 per-shot duration guidelines (seconds)
PACE_DURATION_RANGE_S: dict[str, tuple[float, float]] = {
    "fast": (1.5, 4.0),
    "medium": (2.5, 6.0),
    "slow": (3.5, 8.5),
}


@dataclass(frozen=True)
class DirectorWeights:
    w_e: float = 0.32  # Event value
    w_q: float = 0.28  # Shot quality
    w_n: float = 0.22  # Narrative slot fit
    w_d: float = 0.12  # Diversity (scale, engine, asset, category)
    w_c: float = 0.10  # Coherence (continuity)
    w_r: float = 0.35  # Redundancy penalty
    w_k: float = 0.03  # Render cost penalty


class AudioCuePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shot_id: str
    primary_audio_role: Literal["dialogue", "ambient_action", "music_led"]
    music_ducking_db: float = 0.0
    j_cut_ms: int = 0
    l_cut_ms: int = 0
    beat_snapped: bool = False


class PlannedSequenceShot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_index: int
    shot_id: str
    asset_id: str
    event_id: str
    engine: Literal["SPATIAL", "PLANAR"]
    assigned_role: ShotRoleV2
    planned_start_ns: int
    planned_end_ns: int
    planned_duration_ns: int
    event_value: float
    shot_quality: float
    calibrated_score: float
    sequence_value: SequenceValueScore
    audio_plan: AudioCuePlan


class DirectorSequencePlanV2(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["org.ovolab.vidovo.director-sequence-plan/2"] = Field(
        default="org.ovolab.vidovo.director-sequence-plan/2", alias="schema"
    )
    intent: EditIntentContractV2
    shots: list[PlannedSequenceShot] = Field(default_factory=list)
    total_duration_ns: int = 0
    objective_score: float = 0.0
    spatial_shot_count: int = 0
    planar_shot_count: int = 0
    deduplicated_event_ids: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def _narrative_fit(shot: CandidateShotV2, target_role: ShotRoleV2) -> float:
    if target_role in shot.shot_roles:
        return 1.0
    # Compatible fallback roles
    compat: dict[ShotRoleV2, set[ShotRoleV2]] = {
        "HOOK": {"PEAK", "ACTION", "ESTABLISHING"},
        "ESTABLISHING": {"B_ROLL", "BREATHING", "CONTEXT"},
        "BUILD_UP": {"ACTION", "CONTEXT", "DETAIL"},
        "ACTION": {"PEAK", "BUILD_UP"},
        "PEAK": {"ACTION", "HOOK"},
        "REACTION": {"DETAIL", "CLOSURE"},
        "TRANSITION": {"ESTABLISHING", "B_ROLL", "BREATHING"},
        "BREATHING": {"ESTABLISHING", "CLOSURE", "B_ROLL"},
        "CLOSURE": {"ESTABLISHING", "REACTION", "BREATHING"},
        "CONTEXT": {"DETAIL", "B_ROLL"},
        "DETAIL": {"REACTION", "B_ROLL"},
        "B_ROLL": {"ESTABLISHING", "DETAIL"},
    }
    if set(shot.shot_roles) & compat.get(target_role, set()):
        return 0.65
    return 0.25


def compute_phase_aware_trim_window(
    shot: CandidateShotV2,
    desired_dur: int,
    *,
    motion_samples: Sequence[tuple[int, float]] = (),
) -> tuple[int, int]:
    """FIX-007 + v1.19: Trim a shot around its real peak phase & active action, cutting dead setup/tail pauses.

    Preserves the full ``peak`` phase (plus ``build_up`` lead-in and ``outcome``/``reaction`` tail
    when budget allows), strips pre/post-action dead pauses when motion samples are supplied,
    and falls back to midpoint only when no peak/phase evidence exists.
    """
    src_start = shot.source_range.start_ns
    src_end = shot.source_range.end_ns
    if motion_samples:
        from agent360.understanding.shot_selection import trim_dead_pauses_and_hesitation

        trimmed = trim_dead_pauses_and_hesitation(motion_samples, src_start, src_end)
        src_start = trimmed["trimmed_start_ns"]
        src_end = trimmed["trimmed_end_ns"]
    src_dur = src_end - src_start
    if desired_dur >= src_dur:
        return src_start, src_end

    # 1. Check explicit peak phase in event_phases
    peak_phase = next((p for p in shot.event_phases if p.phase == "peak"), None)
    if peak_phase is not None:
        pk_start = max(src_start, peak_phase.start_ns)
        pk_end = min(src_end, peak_phase.end_ns)
        pk_dur = max(1, pk_end - pk_start)
        if desired_dur >= pk_dur:
            # Allocate ~35% of slack to build_up lead-in and ~65% to reaction/outcome follow-through
            slack = desired_dur - pk_dur
            lead = int(round(slack * 0.35))
            p_start = max(src_start, pk_start - lead)
            p_end = p_start + desired_dur
            if p_end > src_end:
                p_end = src_end
                p_start = max(src_start, p_end - desired_dur)
            return p_start, p_end
        # Even when tighter than full peak phase, center on peak phase center
        anchor = (pk_start + pk_end) // 2
    elif shot.peak_time_ns is not None and src_start <= shot.peak_time_ns <= src_end:
        # Place anchor at ~40% into the trimmed window so approach + climax + follow-through stay intact
        p_start = max(src_start, shot.peak_time_ns - int(round(desired_dur * 0.40)))
        p_end = p_start + desired_dur
        if p_end > src_end:
            p_end = src_end
            p_start = max(src_start, p_end - desired_dur)
        return p_start, p_end
    else:
        anchor = (src_start + src_end) // 2

    p_start = max(src_start, anchor - desired_dur // 2)
    p_end = p_start + desired_dur
    if p_end > src_end:
        p_end = src_end
        p_start = max(src_start, p_end - desired_dur)
    return p_start, p_end


def _plan_audio_for_sequence(
    shots: Sequence[tuple[CandidateShotV2, ShotRoleV2, int, int]],
    *,
    beat_times_ns: Sequence[int] = (),
) -> list[AudioCuePlan]:
    """DIR-508: Dialogue/原声 priority with music ducking, J/L cut bridges & beat snapping."""
    plans: list[AudioCuePlan] = []
    for idx, (shot, role, start_ns, _end_ns) in enumerate(shots):
        if shot.has_dialogue or "CONTEXT" == role:
            audio_role: Literal["dialogue", "ambient_action", "music_led"] = "dialogue"
            duck_db = -14.0
            j_cut = 250 if idx > 0 else 0
            l_cut = 250 if idx < len(shots) - 1 else 0
        elif role in ("ACTION", "PEAK", "REACTION") and shot.audio_peak_db is not None:
            audio_role = "ambient_action"
            duck_db = -6.0
            j_cut = 150 if idx > 0 else 0
            l_cut = 150 if idx < len(shots) - 1 else 0
        else:
            audio_role = "music_led"
            duck_db = 0.0
            j_cut = 0
            l_cut = 0

        beat_snapped = any(abs(bt - start_ns) <= 250_000_000 for bt in beat_times_ns)
        plans.append(
            AudioCuePlan(
                shot_id=shot.shot_id,
                primary_audio_role=audio_role,
                music_ducking_db=duck_db,
                j_cut_ms=j_cut,
                l_cut_ms=l_cut,
                beat_snapped=beat_snapped,
            )
        )
    return plans


def plan_director_sequence(
    pool: UnifiedShotPool,
    intent: EditIntentContractV2,
    *,
    event_graph: Optional[CrossAssetEventGraph] = None,
    beat_times_ns: Sequence[int] = (),
    weights: DirectorWeights = DirectorWeights(),
) -> DirectorSequencePlanV2:
    """DIR-506 & DIR-507: Optimize unified narrative sequence across Spatial and Planar candidates."""
    candidates = pool.filter_subjects(
        include_subjects=intent.include_subjects,
        exclude_subjects=intent.exclude_subjects,
    )
    if not candidates:
        return DirectorSequencePlanV2(
            intent=intent,
            notes=["No eligible candidate shots matched intent subject filters."],
        )

    arc = NARRATIVE_ROLE_ARCS.get(intent.scene_profile, NARRATIVE_ROLE_ARCS["default"])
    min_s, max_s = PACE_DURATION_RANGE_S[intent.pace]
    min_shot_ns = int(min_s * 1_000_000_000)
    max_shot_ns = int(max_s * 1_000_000_000)
    target_ns = intent.target_duration_ns

    # Determine slot count from target duration & max_shots
    if target_ns is not None:
        ideal_s = (min_s + min(max_s, min_s + 1.5)) / 2.0
        avg_slot_ns = int(ideal_s * 1_000_000_000)
        desired_slots = max(1, min(intent.max_shots, max(1, round(target_ns / max(avg_slot_ns, 1)))))
    else:
        desired_slots = min(intent.max_shots, len(candidates))

    # Build role sequence for desired_slots by sampling/interpolating narrative arc
    slot_roles: list[ShotRoleV2] = []
    if desired_slots == 1:
        slot_roles = ["PEAK"]
    elif desired_slots <= len(arc):
        indices = [round(i * (len(arc) - 1) / (desired_slots - 1)) for i in range(desired_slots)]
        slot_roles = [arc[idx] for idx in indices]
    else:
        slot_roles = list(arc)
        while len(slot_roles) < desired_slots:
            slot_roles.insert(-1, "ACTION" if len(slot_roles) % 2 == 0 else "B_ROLL")

    selected: list[tuple[CandidateShotV2, ShotRoleV2, SequenceValueScore]] = []
    used_shot_ids: set[str] = set()
    used_event_ids: set[str] = set()
    deduped_events: list[str] = []
    used_assets: dict[str, int] = {}
    used_scales: list[str] = []
    used_engines: list[str] = []
    remaining_ns = target_ns
    total_objective = 0.0

    for slot_idx, role in enumerate(slot_roles):
        if remaining_ns is not None and remaining_ns < 800_000_000:
            break
        best_choice: Optional[tuple[float, CandidateShotV2, SequenceValueScore]] = None
        for shot in candidates:
            if shot.shot_id in used_shot_ids:
                continue
            # Check cross-asset duplicate clusters
            dup_cluster = event_graph.duplicate_cluster_for(shot.event_id) if event_graph else {shot.event_id}
            is_dup_event = bool(dup_cluster & used_event_ids)
            if is_dup_event and (intent.deduplicate_strong or len(candidates) > len(slot_roles)):
                continue

            e_norm = shot.event_value / 100.0
            q_norm = shot.shot_quality / 100.0
            n_fit = _narrative_fit(shot, role)
            # Honor explicit user opening/closing modality instruction when stated in prompt
            if slot_idx == 0 and intent.opening_engine_hint is not None:
                n_fit = min(1.0, n_fit + 0.35) if shot.engine == intent.opening_engine_hint else max(0.0, n_fit - 0.35)
            elif slot_idx == len(slot_roles) - 1 and intent.closing_engine_hint is not None and len(slot_roles) >= 3:
                n_fit = min(1.0, n_fit + 0.35) if shot.engine == intent.closing_engine_hint else max(0.0, n_fit - 0.35)

            # Diversity gain: reward varied shot scale, fresh asset, varied visual rhythm (not fixed ratio!)
            scale_div = 1.0 if (not used_scales or shot.shot_scale != used_scales[-1]) else 0.35
            asset_div = 1.0 / (1.0 + used_assets.get(shot.asset_id, 0) * 0.5)
            d_gain = 0.5 * scale_div + 0.5 * asset_div

            # Coherence gain: reward same subject continuity or smooth transition from previous shot
            c_gain = 0.75
            if selected:
                prev_shot = selected[-1][0]
                if set(prev_shot.subject_ids) & set(shot.subject_ids):
                    c_gain = 0.95
                elif role in ("ESTABLISHING", "TRANSITION", "CLOSURE"):
                    c_gain = 0.85

            r_pen = 1.0 if is_dup_event else (0.35 if shot.event_id in used_event_ids else 0.0)
            k_pen = min(1.0, shot.render_cost_estimate / 5.0)

            obj = (
                weights.w_e * e_norm
                + weights.w_q * q_norm
                + weights.w_n * n_fit
                + weights.w_d * d_gain
                + weights.w_c * c_gain
                - weights.w_r * r_pen
                - weights.w_k * k_pen
            )
            seq_val = SequenceValueScore(
                score=round(max(0.0, min(100.0, obj * 100.0)), 2),
                narrative_fit=round(n_fit, 4),
                diversity_gain=round(d_gain, 4),
                coherence_gain=round(c_gain, 4),
                redundancy_penalty=round(r_pen, 4),
                rationale=f"Role={role} ({shot.engine}), fit={n_fit:.2f}, div={d_gain:.2f}",
            )
            if best_choice is None or obj > best_choice[0]:
                best_choice = (obj, shot, seq_val)

        if best_choice is None:
            break
        obj, chosen, seq_val = best_choice
        selected.append((chosen, role, seq_val))
        used_shot_ids.add(chosen.shot_id)
        if event_graph:
            cluster = event_graph.duplicate_cluster_for(chosen.event_id)
            for dup_eid in sorted(cluster - {chosen.event_id}):
                if dup_eid not in deduped_events:
                    deduped_events.append(dup_eid)
            used_event_ids.update(cluster)
        else:
            used_event_ids.add(chosen.event_id)
        used_assets[chosen.asset_id] = used_assets.get(chosen.asset_id, 0) + 1
        used_scales.append(chosen.shot_scale)
        used_engines.append(chosen.engine)
        total_objective += obj

        # Track remaining duration budget using planned fair-share duration (not full max_shot_ns)
        if remaining_ns is not None:
            slots_remaining = max(1, len(slot_roles) - slot_idx)
            slot_budget = max(min_shot_ns, remaining_ns // slots_remaining)
            est_dur = min(chosen.source_range.duration_ns, slot_budget)
            remaining_ns = max(0, remaining_ns - max(800_000_000, est_dur))

    # DIR-507: Pacing & Duration Optimization (preserve dialogue/peak boundaries)
    timed_shots: list[tuple[CandidateShotV2, ShotRoleV2, int, int, SequenceValueScore]] = []
    remaining_budget = target_ns
    for idx, (shot, role, seq_val) in enumerate(selected):
        src_start = shot.source_range.start_ns
        src_end = shot.source_range.end_ns
        src_dur = src_end - src_start

        if shot.has_dialogue:
            # Never truncate spoken utterances artificially
            desired_dur = src_dur
        else:
            role_cap = int(min_shot_ns * 1.4) if role == "HOOK" else max_shot_ns
            desired_dur = min(src_dur, role_cap)
            if remaining_budget is not None:
                slots_left = max(1, len(selected) - idx)
                fair_share = max(800_000_000, remaining_budget // slots_left)
                desired_dur = min(src_dur, max(800_000_000, min(role_cap, fair_share)))

        # FIX-007: Phase-aware trim preserving real event peak/climax instead of blind midpoint
        if desired_dur < src_dur:
            p_start, p_end = compute_phase_aware_trim_window(shot, desired_dur)
        else:
            p_start, p_end = src_start, src_end

        if remaining_budget is not None:
            remaining_budget = max(0, remaining_budget - (p_end - p_start))
        timed_shots.append((shot, role, p_start, p_end, seq_val))

    audio_plans = _plan_audio_for_sequence(
        [(s, r, st, en) for s, r, st, en, _ in timed_shots],
        beat_times_ns=beat_times_ns,
    )

    planned: list[PlannedSequenceShot] = []
    total_dur = 0
    for idx, ((shot, role, p_start, p_end, seq_val), audio) in enumerate(zip(timed_shots, audio_plans)):
        dur = p_end - p_start
        total_dur += dur
        planned.append(
            PlannedSequenceShot(
                order_index=idx,
                shot_id=shot.shot_id,
                asset_id=shot.asset_id,
                event_id=shot.event_id,
                engine=shot.engine,
                assigned_role=role,
                planned_start_ns=p_start,
                planned_end_ns=p_end,
                planned_duration_ns=dur,
                event_value=shot.event_value,
                shot_quality=shot.shot_quality,
                calibrated_score=shot.calibrated_score if shot.calibrated_score is not None else shot.event_value,
                sequence_value=seq_val,
                audio_plan=audio,
            )
        )

    return DirectorSequencePlanV2(
        intent=intent,
        shots=planned,
        total_duration_ns=total_dur,
        objective_score=round(total_objective, 4),
        spatial_shot_count=sum(1 for s in planned if s.engine == "SPATIAL"),
        planar_shot_count=sum(1 for s in planned if s.engine == "PLANAR"),
        deduplicated_event_ids=deduped_events,
        notes=[
            "Sequenced strictly by narrative role and calibrated value, independent of projection type."
        ],
    )
