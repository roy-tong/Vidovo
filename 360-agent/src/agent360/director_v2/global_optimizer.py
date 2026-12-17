"""DIR-002: Cross-Asset Global Sequence Optimizer (Beam Search + 2-Opt Refinement).

Replaces pure per-slot greedy selection with global sequence optimization over ``UnifiedShotPool``
and ``CreativeBrief`` beats, jointly optimizing event value, shot quality, beat alignment,
shot-scale/asset diversity, subject continuity, cross-asset deduplication, and duration budget.
"""

from __future__ import annotations

from typing import Optional, Sequence

from agent360.director_v2.creative_director import CreativeBrief, NarrativeBeat, build_causal_creative_brief
from agent360.director_v2.event_graph import CrossAssetEventGraph
from agent360.director_v2.intent import EditIntentContractV2
from agent360.director_v2.planner import (
    DirectorSequencePlanV2,
    DirectorWeights,
    PACE_DURATION_RANGE_S,
    PlannedSequenceShot,
    _narrative_fit,
    _plan_audio_for_sequence,
    compute_phase_aware_trim_window,
)
from agent360.director_v2.shot_pool import UnifiedShotPool
from agent360.v2.contracts import CandidateShotV2, SequenceValueScore

# Walter Murch "Rule of Six" narrative weighting preset (BV1ga4y1p7C7):
# Emotion & Event Story (51%+23%) > Rhythm & Diversity (10%) > Spatial/2D/3D Continuity (7%+5%+4%)
MURCH_NARRATIVE_WEIGHTS = DirectorWeights(
    w_e=0.44,
    w_q=0.18,
    w_n=0.22,
    w_d=0.11,
    w_c=0.07,
    w_r=0.35,
    w_k=0.02,
)

_TIGHT_SCALES = frozenset({"CU", "ECU", "MCU", "DETAIL"})
_WIDE_SCALES = frozenset({"EWS", "WS", "FULL", "MS"})


def _beat_fit(shot: CandidateShotV2, beat: NarrativeBeat, intent: EditIntentContractV2, is_first: bool, is_last: bool) -> float:
    base = _narrative_fit(shot, beat.target_role)
    if beat.preferred_categories and (set(shot.categories) & set(beat.preferred_categories)):
        base = min(1.0, base + 0.15)
    if beat.preferred_subjects and (set(shot.subject_ids) & set(beat.preferred_subjects)):
        base = min(1.0, base + 0.15)
    # Two-short-one-long scale pairing (BV15T421v7eT): short cuts prefer tight detail/CU, long breathing cuts prefer wide WS/EWS
    if beat.preferred_duration_bucket == "short" and shot.shot_scale in _TIGHT_SCALES:
        base = min(1.0, base + 0.10)
    elif beat.preferred_duration_bucket == "long" and shot.shot_scale in _WIDE_SCALES:
        base = min(1.0, base + 0.10)
    if is_first and intent.opening_engine_hint is not None:
        base = min(1.0, base + 0.35) if shot.engine == intent.opening_engine_hint else max(0.0, base - 0.35)
    if is_last and not is_first and intent.closing_engine_hint is not None:
        base = min(1.0, base + 0.35) if shot.engine == intent.closing_engine_hint else max(0.0, base - 0.35)
    return base


def score_global_sequence(
    seq: Sequence[CandidateShotV2],
    beats: Sequence[NarrativeBeat],
    intent: EditIntentContractV2,
    *,
    event_graph: Optional[CrossAssetEventGraph] = None,
    weights: DirectorWeights = DirectorWeights(),
    edit_style_mode: str = "continuity",
) -> tuple[float, list[SequenceValueScore]]:
    """Evaluate a complete candidate shot sequence globally."""
    total = 0.0
    per_shot: list[SequenceValueScore] = []
    used_events: set[str] = set()
    used_assets: dict[str, int] = {}

    for idx, (shot, beat) in enumerate(zip(seq, beats)):
        e_norm = shot.event_value / 100.0
        q_norm = shot.shot_quality / 100.0
        n_fit = _beat_fit(shot, beat, intent, idx == 0, idx == len(beats) - 1)

        prev = seq[idx - 1] if idx > 0 else None
        scale_div = 0.90 if (prev is None or shot.shot_scale != prev.shot_scale) else 0.35
        # Polar scale contrast bonus (wide <-> tight) for heightened tension (BV1R54y1o7tG), strictly <= 1.0
        if prev is not None and (
            (prev.shot_scale in _WIDE_SCALES and shot.shot_scale in _TIGHT_SCALES)
            or (prev.shot_scale in _TIGHT_SCALES and shot.shot_scale in _WIDE_SCALES)
        ):
            scale_div = min(1.0, scale_div + (0.10 if edit_style_mode == "stylized_contrast" else 0.06))
        asset_div = 1.0 / (1.0 + used_assets.get(shot.asset_id, 0) * 0.5)
        d_gain = min(1.0, 0.5 * scale_div + 0.5 * asset_div)

        c_gain = 0.75
        if prev is not None:
            if set(prev.subject_ids) & set(shot.subject_ids):
                c_gain = 0.95
            elif beat.target_role in ("ESTABLISHING", "TRANSITION", "CLOSURE"):
                c_gain = 0.85

        dup_cluster = event_graph.duplicate_cluster_for(shot.event_id) if event_graph else {shot.event_id}
        is_dup = bool(dup_cluster & used_events)
        r_pen = 1.0 if is_dup else 0.0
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
        total += obj
        per_shot.append(
            SequenceValueScore(
                score=round(max(0.0, min(100.0, obj * 100.0)), 2),
                narrative_fit=round(n_fit, 4),
                diversity_gain=round(d_gain, 4),
                coherence_gain=round(c_gain, 4),
                redundancy_penalty=round(r_pen, 4),
                rationale=f"Beat={beat.beat_name} ({beat.target_role}/{shot.engine}), fit={n_fit:.2f}, div={d_gain:.2f}",
            )
        )
        used_events.update(dup_cluster)
        used_assets[shot.asset_id] = used_assets.get(shot.asset_id, 0) + 1

    # Global subject coverage bonus: reward covering user-requested subjects across the whole cut
    if intent.include_subjects:
        covered = set().union(*(set(s.subject_ids) for s in seq)) if seq else set()
        req = set(intent.include_subjects)
        total += 0.25 * (len(covered & req) / max(1, len(req)))

    return total, per_shot


def optimize_global_sequence(
    pool: UnifiedShotPool,
    intent: EditIntentContractV2,
    *,
    brief: Optional[CreativeBrief] = None,
    event_graph: Optional[CrossAssetEventGraph] = None,
    beat_times_ns: Sequence[int] = (),
    beam_width: int = 8,
    weights: DirectorWeights = DirectorWeights(),
) -> tuple[DirectorSequencePlanV2, CreativeBrief]:
    """DIR-002: Beam-search + 2-opt global sequence optimizer paired with CreativeBrief."""
    candidates = pool.filter_subjects(
        include_subjects=intent.include_subjects,
        exclude_subjects=intent.exclude_subjects,
    )
    active_brief = brief or build_causal_creative_brief(intent, candidates)
    if not candidates:
        return (
            DirectorSequencePlanV2(
                intent=intent,
                notes=["No eligible candidate shots matched intent filters."],
            ),
            active_brief,
        )

    beats = list(active_brief.beats)
    min_s, max_s = PACE_DURATION_RANGE_S[intent.pace]
    max_shot_ns = int(max_s * 1_000_000_000)
    target_ns = intent.target_duration_ns

    # Beam search across narrative beats
    # Each beam state: (cumulative_score, chosen_shots, used_shot_ids, used_event_ids)
    beam: list[tuple[float, list[CandidateShotV2], set[str], set[str]]] = [(0.0, [], set(), set())]
    for b_idx, beat in enumerate(beats):
        next_beam: list[tuple[float, list[CandidateShotV2], set[str], set[str]]] = []
        for _score, seq, used_ids, used_ev in beam:
            expanded = False
            for shot in candidates:
                if shot.shot_id in used_ids:
                    continue
                cluster = event_graph.duplicate_cluster_for(shot.event_id) if event_graph else {shot.event_id}
                if (cluster & used_ev) and (intent.deduplicate_strong or len(candidates) > len(beats)):
                    continue
                cand_seq = [*seq, shot]
                cand_score, _ = score_global_sequence(
                    cand_seq, beats[: b_idx + 1], intent, event_graph=event_graph, weights=weights
                )
                next_beam.append((cand_score, cand_seq, used_ids | {shot.shot_id}, used_ev | cluster))
                expanded = True
            if not expanded:
                next_beam.append((_score, seq, used_ids, used_ev))
        next_beam.sort(key=lambda item: item[0], reverse=True)
        beam = next_beam[: max(1, beam_width)]

    best_score, best_seq, _, _ = beam[0]
    active_beats = beats[: len(best_seq)]

    # 2-Opt pairwise swap refinement to escape greedy local optima
    improved = True
    while improved and len(best_seq) >= 2:
        improved = False
        for i in range(len(best_seq)):
            for j in range(i + 1, len(best_seq)):
                swapped = list(best_seq)
                swapped[i], swapped[j] = swapped[j], swapped[i]
                sc, _ = score_global_sequence(swapped, active_beats, intent, event_graph=event_graph, weights=weights)
                if sc > best_score + 1e-6:
                    best_score = sc
                    best_seq = swapped
                    improved = True

    final_score, seq_vals = score_global_sequence(best_seq, active_beats, intent, event_graph=event_graph, weights=weights)

    # Duration allocation proportional to CreativeBrief beat shares + phase-aware peak-preserving trim
    timed: list[tuple[CandidateShotV2, NarrativeBeat, int, int, SequenceValueScore]] = []
    remaining_budget = target_ns
    for idx, (shot, beat, seq_val) in enumerate(zip(best_seq, active_beats, seq_vals)):
        src_start, src_end = shot.source_range.start_ns, shot.source_range.end_ns
        src_dur = src_end - src_start
        if shot.has_dialogue:
            desired_dur = src_dur
        elif target_ns is not None:
            beat_dur = int(round(target_ns * beat.target_duration_share))
            desired_dur = min(src_dur, max(800_000_000, min(max_shot_ns, beat_dur)))
            if remaining_budget is not None:
                desired_dur = min(desired_dur, max(800_000_000, remaining_budget))
        else:
            desired_dur = min(src_dur, max_shot_ns)

        p_start, p_end = compute_phase_aware_trim_window(shot, desired_dur)
        if remaining_budget is not None:
            remaining_budget = max(0, remaining_budget - (p_end - p_start))
        timed.append((shot, beat, p_start, p_end, seq_val))

    audio_plans = _plan_audio_for_sequence(
        [(s, b.target_role, st, en) for s, b, st, en, _ in timed],
        beat_times_ns=beat_times_ns,
    )

    planned: list[PlannedSequenceShot] = []
    total_dur = 0
    deduped: list[str] = []
    for idx, ((shot, beat, p_start, p_end, seq_val), audio) in enumerate(zip(timed, audio_plans)):
        dur = p_end - p_start
        total_dur += dur
        if event_graph:
            for dup_eid in sorted(event_graph.duplicate_cluster_for(shot.event_id) - {shot.event_id}):
                if dup_eid not in deduped:
                    deduped.append(dup_eid)
        planned.append(
            PlannedSequenceShot(
                order_index=idx,
                shot_id=shot.shot_id,
                asset_id=shot.asset_id,
                event_id=shot.event_id,
                engine=shot.engine,
                assigned_role=beat.target_role,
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

    plan = DirectorSequencePlanV2(
        intent=intent,
        shots=planned,
        total_duration_ns=total_dur,
        objective_score=round(final_score, 4),
        spatial_shot_count=sum(1 for s in planned if s.engine == "SPATIAL"),
        planar_shot_count=sum(1 for s in planned if s.engine == "PLANAR"),
        deduplicated_event_ids=deduped,
        notes=[
            f"Global beam+2opt optimization ({active_brief.generator}): {active_brief.emotional_arc}",
        ],
    )
    return plan, active_brief
