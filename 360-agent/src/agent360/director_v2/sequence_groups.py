"""SEQ-01 & DIR-04 (v1.22): SequencePlan (Shot-Group Layer) & 10 Shot-Group Strategies.

Introduces an explicit editorial middle layer between ``CreativeBrief`` (narrative intent) and
``Shot Plan / Timeline`` (individual clips):
    CreativeBrief -> ShotGroupPlanList (SequencePlan) -> DirectorSequencePlanV2 -> Timeline

Grounded in Videos 05, 06, 10, 14: professional editors think in shot groups that express a complete
idea together (e.g. "wearing helmet [0.7s] -> pressing pedal [0.6s] -> riding off [3.0s]"), rather than
concatenating isolated top-K highlights. When required shot roles are missing in the candidate pool,
the planner gracefully switches to a footage-supported shot-group strategy instead of forcing a template.
"""

from __future__ import annotations

from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.director_v2.creative_director import CreativeBrief, NarrativeBeat
from agent360.director_v2.intent import EditIntentContractV2
from agent360.director_v2.planner import AudioCuePlan, DirectorSequencePlanV2, PlannedSequenceShot
from agent360.v2.contracts import (
    CandidateShotV2,
    EditorialCandidateRole,
    SequenceValueScore,
    ShotRoleV2,
    infer_editorial_roles,
    resolve_three_spans,
)

# Section 6.2: All 10 Shot-Group Strategies
ShotGroupStrategy = Literal[
    "detail_to_reveal",
    "wide_to_detail",
    "action_reaction",
    "cause_effect",
    "multiple_shorts_to_long",
    "build_silence_burst",
    "a_b_a",
    "motion_match",
    "motif_match",
    "contrast_cut",
]

ALL_SHOT_GROUP_STRATEGIES: tuple[ShotGroupStrategy, ...] = (
    "detail_to_reveal",
    "wide_to_detail",
    "action_reaction",
    "cause_effect",
    "multiple_shorts_to_long",
    "build_silence_burst",
    "a_b_a",
    "motion_match",
    "motif_match",
    "contrast_cut",
)

ShotGroupContinuity = Literal[
    "action_matched",
    "spatial_orienting",
    "emotional_payoff",
    "motion_vector_matched",
    "motif_parallel",
    "intentional_contrast",
]

ShotGroupRhythm = Literal[
    "short_short_long",
    "long_medium_short",
    "balanced_pair",
    "accelerating_burst",
    "symmetry_aba",
    "contrast_staccato",
]


# Blueprint definitions for the 10 strategies: (slots[(editorial_role, duration_weight, shot_role_v2)], rhythm, continuity, audio)
SHOT_GROUP_STRATEGY_BLUEPRINTS: dict[ShotGroupStrategy, dict[str, Any]] = {
    "detail_to_reveal": {
        "purpose": "reveal_action",
        "slots": [
            ("detail_shot", 0.18, "DETAIL"),
            ("action_shot", 0.16, "ACTION"),
            ("establishing_shot", 0.66, "ESTABLISHING"),
        ],
        "rhythm": "short_short_long",
        "continuity": "action_matched",
        "audio_strategy": "natural_sound",
    },
    "wide_to_detail": {
        "purpose": "establish_spatial_context",
        "slots": [
            ("establishing_shot", 0.50, "ESTABLISHING"),
            ("action_shot", 0.30, "CONTEXT"),
            ("detail_shot", 0.20, "DETAIL"),
        ],
        "rhythm": "long_medium_short",
        "continuity": "spatial_orienting",
        "audio_strategy": "ambient_then_focus",
    },
    "action_reaction": {
        "purpose": "emotional_resonance",
        "slots": [
            ("event_shot", 0.58, "PEAK"),
            ("reaction_shot", 0.42, "REACTION"),
        ],
        "rhythm": "balanced_pair",
        "continuity": "emotional_payoff",
        "audio_strategy": "action_impact_to_voice",
    },
    "cause_effect": {
        "purpose": "causal_completion",
        "slots": [
            ("action_shot", 0.30, "BUILD_UP"),
            ("event_shot", 0.42, "PEAK"),
            ("closing_shot", 0.28, "REACTION"),
        ],
        "rhythm": "accelerating_burst",
        "continuity": "action_matched",
        "audio_strategy": "causal_sfx_chain",
    },
    "multiple_shorts_to_long": {
        "purpose": "rhythmic_release",
        "slots": [
            ("detail_shot", 0.16, "BUILD_UP"),
            ("b_roll", 0.16, "TRANSITION"),
            ("action_shot", 0.18, "ACTION"),
            ("hero_shot", 0.50, "PEAK"),
        ],
        "rhythm": "short_short_long",
        "continuity": "action_matched",
        "audio_strategy": "beat_build_to_sustain",
    },
    "build_silence_burst": {
        "purpose": "climax_amplification",
        "slots": [
            ("action_shot", 0.30, "BUILD_UP"),
            ("atmosphere_shot", 0.18, "BREATHING"),
            ("event_shot", 0.52, "PEAK"),
        ],
        "rhythm": "accelerating_burst",
        "continuity": "emotional_payoff",
        "audio_strategy": "silence_before_drop",
    },
    "a_b_a": {
        "purpose": "contextual_enrichment",
        "slots": [
            ("interaction_shot", 0.38, "CONTEXT"),
            ("b_roll", 0.24, "B_ROLL"),
            ("reaction_shot", 0.38, "REACTION"),
        ],
        "rhythm": "symmetry_aba",
        "continuity": "spatial_orienting",
        "audio_strategy": "dialogue_over_broll",
    },
    "motion_match": {
        "purpose": "kinetic_flow",
        "slots": [
            ("action_shot", 0.48, "ACTION"),
            ("bridge_shot", 0.52, "TRANSITION"),
        ],
        "rhythm": "balanced_pair",
        "continuity": "motion_vector_matched",
        "audio_strategy": "whoosh_ambient_bridge",
    },
    "motif_match": {
        "purpose": "thematic_montage",
        "slots": [
            ("atmosphere_shot", 0.33, "ESTABLISHING"),
            ("hero_shot", 0.34, "PEAK"),
            ("closing_shot", 0.33, "CLOSURE"),
        ],
        "rhythm": "symmetry_aba",
        "continuity": "motif_parallel",
        "audio_strategy": "music_motif_continuous",
    },
    "contrast_cut": {
        "purpose": "visual_tension",
        "slots": [
            ("atmosphere_shot", 0.45, "BREATHING"),
            ("event_shot", 0.55, "PEAK"),
        ],
        "rhythm": "contrast_staccato",
        "continuity": "intentional_contrast",
        "audio_strategy": "dynamic_contrast",
    },
}


class ShotGroupSlot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot_index: int = Field(ge=0)
    editorial_role: EditorialCandidateRole
    narrative_shot_role: ShotRoleV2
    target_duration_ns: int = Field(gt=0)
    assigned_shot_id: Optional[str] = None
    silence_hold: bool = False


class ShotGroupPlan(BaseModel):
    """Section 6.2 SequencePlan representation for one cohesive multi-shot editorial unit."""

    model_config = ConfigDict(extra="forbid")

    group_id: str
    beat_index: int = Field(ge=0)
    purpose: str
    narrative_role: str
    strategy: ShotGroupStrategy
    requested_strategy: ShotGroupStrategy
    slots: list[ShotGroupSlot] = Field(min_length=1)
    rhythm: ShotGroupRhythm
    continuity: ShotGroupContinuity
    audio_strategy: str
    fallback_applied: bool = False
    fallback_reason: str = ""


class ShotGroupSequencePlan(BaseModel):
    """Full film-level SequencePlan composed of purposeful Shot Groups."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.shot-group-plan/1"] = Field(
        default="vidovo.shot-group-plan/1", alias="schema"
    )
    structure_strategy: str
    groups: list[ShotGroupPlan] = Field(default_factory=list)
    total_planned_duration_ns: int = 0
    unassigned_slot_count: int = 0
    notes: list[str] = Field(default_factory=list)


def _preferred_strategy_for_beat(
    beat: NarrativeBeat,
    brief: CreativeBrief,
    *,
    override_strategy: Optional[ShotGroupStrategy] = None,
) -> ShotGroupStrategy:
    if override_strategy is not None:
        return override_strategy
    if brief.rhythm_formula == "three_stage_silence_drop" and beat.target_role in ("PEAK", "BUILD_UP"):
        return "build_silence_burst"
    if brief.structure_strategy == "contrast":
        return "contrast_cut"
    if brief.structure_strategy == "accumulative" and beat.target_role == "PEAK":
        return "multiple_shorts_to_long"
    if brief.structure_strategy == "thematic":
        return "motif_match"
    mapping: dict[ShotRoleV2, ShotGroupStrategy] = {
        "HOOK": "detail_to_reveal" if brief.rhythm_formula == "two_short_one_long" else "contrast_cut",
        "ESTABLISHING": "wide_to_detail",
        "CONTEXT": "a_b_a",
        "BUILD_UP": "detail_to_reveal",
        "ACTION": "motion_match",
        "PEAK": "action_reaction" if brief.evidence_summary.get("has_emotion") else "cause_effect",
        "REACTION": "action_reaction",
        "DETAIL": "detail_to_reveal",
        "B_ROLL": "motion_match",
        "TRANSITION": "motion_match",
        "BREATHING": "contrast_cut",
        "CLOSURE": "motif_match",
    }
    return mapping.get(beat.target_role, "wide_to_detail")


def _pool_supports_strategy(
    strategy: ShotGroupStrategy,
    role_inventory: dict[EditorialCandidateRole, list[CandidateShotV2]],
    used_shot_ids: set[str],
) -> tuple[bool, list[EditorialCandidateRole]]:
    spec = SHOT_GROUP_STRATEGY_BLUEPRINTS[strategy]
    missing: list[EditorialCandidateRole] = []
    temp_used = set(used_shot_ids)
    for ed_role, _, _ in spec["slots"]:
        avail = [s for s in role_inventory.get(ed_role, []) if s.shot_id not in temp_used]
        if not avail:
            missing.append(ed_role)
        else:
            temp_used.add(avail[0].shot_id)
    return (len(missing) == 0, missing)


def _rank_candidate_for_slot(
    shot: CandidateShotV2,
    ed_role: EditorialCandidateRole,
    beat: NarrativeBeat,
) -> float:
    ev = shot.event_value
    sq = shot.shot_quality
    nv = shot.narrative_value if shot.narrative_value is not None else (
        0.5 * sq + 0.5 * (75.0 if ed_role in ("establishing_shot", "atmosphere_shot", "bridge_shot", "closing_shot", "detail_shot") else ev)
    )
    # Decoupled 3-value weighting by slot role (Section 3.1):
    # - Event/Action slots prioritize event_value + shot_quality
    # - Sunset/Atmosphere/Establishing/Detail/Bridge slots prioritize narrative_value + shot_quality even when event_value is low!
    if ed_role in ("event_shot", "action_shot"):
        base = 0.48 * ev + 0.32 * sq + 0.20 * nv
    elif ed_role in ("hero_shot",):
        base = 0.25 * ev + 0.50 * sq + 0.25 * nv
    else:
        base = 0.15 * ev + 0.42 * sq + 0.43 * nv

    cat_bonus = 6.0 if (set(shot.categories) & set(beat.preferred_categories)) else 0.0
    subj_bonus = 6.0 if (set(shot.subject_ids) & set(beat.preferred_subjects)) else 0.0
    return base + cat_bonus + subj_bonus


def plan_shot_groups(
    brief: CreativeBrief,
    candidates: Sequence[CandidateShotV2],
    *,
    intent: Optional[EditIntentContractV2] = None,
    preferred_strategy: Optional[ShotGroupStrategy] = None,
) -> ShotGroupSequencePlan:
    """SEQ-01 & DIR-04: Organize candidate shots into purposeful Shot Groups with graceful fallback."""
    if intent is not None and intent.target_duration_ns is not None:
        target_total_ns = intent.target_duration_ns
    else:
        cand_sum_ns = sum(max(0, c.source_range.end_ns - c.source_range.start_ns) for c in candidates)
        target_total_ns = max(4_000_000_000, cand_sum_ns) if cand_sum_ns > 0 else 30_000_000_000
    max_total_shots = intent.max_shots if intent is not None else max(3, len(candidates))

    enriched_pool = [
        c.model_copy(update={"editorial_roles": infer_editorial_roles(c)})
        for c in candidates
    ]
    role_inventory: dict[EditorialCandidateRole, list[CandidateShotV2]] = {}
    for c in enriched_pool:
        for r in c.editorial_roles:
            role_inventory.setdefault(r, []).append(c)

    used_shot_ids: set[str] = set()
    groups: list[ShotGroupPlan] = []
    notes: list[str] = []
    remaining_shot_budget = max(1, max_total_shots)

    # Short-clip restraint: if total clip <= 10s or max_shots <= 2, don't over-fragment into 3-4 shot groups
    compact_mode = (target_total_ns <= 10_000_000_000) or (max_total_shots <= 2)

    fallback_order: tuple[ShotGroupStrategy, ...] = (
        "action_reaction",
        "wide_to_detail",
        "contrast_cut",
        "motion_match",
        "cause_effect",
        "motif_match",
        "a_b_a",
        "detail_to_reveal",
        "build_silence_burst",
        "multiple_shorts_to_long",
    )

    for b_idx, beat in enumerate(brief.beats):
        if remaining_shot_budget <= 0 or len(used_shot_ids) >= len(enriched_pool):
            break
        req_strat = _preferred_strategy_for_beat(
            beat,
            brief,
            override_strategy=preferred_strategy if b_idx == 0 else None,
        )
        chosen_strat = req_strat
        fallback_applied = False
        fallback_reason = ""

        ok, missing_roles = _pool_supports_strategy(req_strat, role_inventory, used_shot_ids)
        if not ok:
            # Try alternative strategies whose required roles ARE genuinely present in the footage
            alt_found: Optional[ShotGroupStrategy] = None
            for cand_strat in fallback_order:
                if cand_strat == req_strat:
                    continue
                alt_ok, _ = _pool_supports_strategy(cand_strat, role_inventory, used_shot_ids)
                if alt_ok:
                    alt_found = cand_strat
                    break
            if alt_found is not None:
                chosen_strat = alt_found
                fallback_applied = True
                fallback_reason = (
                    f"Missing footage roles {missing_roles} for '{req_strat}'; "
                    f"switched to footage-supported '{alt_found}' instead of forcing mismatched clips."
                )
            else:
                fallback_applied = True
                fallback_reason = (
                    f"Missing roles {missing_roles} for '{req_strat}' and pool nearly exhausted; "
                    f"filled available best-fit slots without forcing unavailable roles."
                )
            notes.append(f"Group {b_idx} ({beat.beat_name}): {fallback_reason}")

        spec = SHOT_GROUP_STRATEGY_BLUEPRINTS[chosen_strat]
        beat_budget_ns = max(1_200_000_000, int(round(target_total_ns * beat.target_duration_share)))
        raw_slots: list[tuple[EditorialCandidateRole, float, ShotRoleV2]] = list(spec["slots"])
        if compact_mode and len(raw_slots) > min(2, remaining_shot_budget):
            raw_slots = raw_slots[: max(1, min(2, remaining_shot_budget))]
        elif len(raw_slots) > remaining_shot_budget:
            raw_slots = raw_slots[:remaining_shot_budget]

        weight_sum = sum(w for _, w, _ in raw_slots) or 1.0
        built_slots: list[ShotGroupSlot] = []
        for s_idx, (ed_role, weight, s_role_v2) in enumerate(raw_slots):
            slot_dur_ns = max(550_000_000, int(round(beat_budget_ns * (weight / weight_sum))))
            candidates_for_role = [
                s for s in role_inventory.get(ed_role, []) if s.shot_id not in used_shot_ids
            ]
            if not candidates_for_role:
                # Only happens when no full strategy fit remained; pick best remaining unused shot
                candidates_for_role = [s for s in enriched_pool if s.shot_id not in used_shot_ids]
            assigned_id: Optional[str] = None
            if candidates_for_role:
                best = max(candidates_for_role, key=lambda c: _rank_candidate_for_slot(c, ed_role, beat))
                assigned_id = best.shot_id
                used_shot_ids.add(best.shot_id)
                remaining_shot_budget -= 1
                # Protect spoken dialogue from sub-utterance truncation
                if best.has_dialogue:
                    usable = best.usable_span or best.source_range
                    slot_dur_ns = max(slot_dur_ns, usable.duration_ns)
            if assigned_id is not None:
                built_slots.append(
                    ShotGroupSlot(
                        slot_index=len(built_slots),
                        editorial_role=ed_role,
                        narrative_shot_role=s_role_v2,
                        target_duration_ns=slot_dur_ns,
                        assigned_shot_id=assigned_id,
                        silence_hold=(chosen_strat == "build_silence_burst" and s_role_v2 == "BREATHING"),
                    )
                )

        if built_slots:
            groups.append(
                ShotGroupPlan(
                    group_id=f"seqgrp_{b_idx:02d}_{chosen_strat}",
                    beat_index=beat.beat_index,
                    purpose=str(spec["purpose"]),
                    narrative_role=beat.beat_name,
                    strategy=chosen_strat,
                    requested_strategy=req_strat,
                    slots=built_slots,
                    rhythm=spec["rhythm"],
                    continuity=spec["continuity"],
                    audio_strategy=str(spec["audio_strategy"]),
                    fallback_applied=fallback_applied,
                    fallback_reason=fallback_reason,
                )
            )

    total_planned = sum(sl.target_duration_ns for g in groups for sl in g.slots)
    unassigned = sum(1 for g in groups for sl in g.slots if sl.assigned_shot_id is None)
    return ShotGroupSequencePlan(
        structure_strategy=brief.structure_strategy,
        groups=groups,
        total_planned_duration_ns=total_planned,
        unassigned_slot_count=unassigned,
        notes=notes,
    )


def compile_shot_groups_to_sequence_plan(
    group_plan: ShotGroupSequencePlan,
    candidates: Sequence[CandidateShotV2],
    intent: EditIntentContractV2,
) -> tuple[DirectorSequencePlanV2, list[CandidateShotV2]]:
    """Compile ``ShotGroupSequencePlan`` into an executable ``DirectorSequencePlanV2`` and resolved shots.

    Applies ``resolve_three_spans`` per slot so ``event_span``, ``usable_span``, and ``edit_span`` are
    cleanly decoupled according to the group's rhythmic slot duration.
    """
    by_id = {c.shot_id: c for c in candidates}
    planned_shots: list[PlannedSequenceShot] = []
    resolved_candidates: list[CandidateShotV2] = []
    total_dur = 0
    order_idx = 0

    for grp in group_plan.groups:
        for slot in grp.slots:
            if slot.assigned_shot_id is None or slot.assigned_shot_id not in by_id:
                continue
            raw_shot = by_id[slot.assigned_shot_id]
            resolved = resolve_three_spans(raw_shot, desired_edit_duration_ns=slot.target_duration_ns)
            ed_span = resolved.edit_span or resolved.source_range
            dur = ed_span.duration_ns
            total_dur += dur

            if resolved.has_dialogue:
                audio_role: Literal["dialogue", "ambient_action", "music_led"] = "dialogue"
                duck_db = -14.0
            elif slot.silence_hold or grp.audio_strategy in ("natural_sound", "action_impact_to_voice", "causal_sfx_chain", "silence_before_drop"):
                audio_role = "ambient_action"
                duck_db = -18.0 if slot.silence_hold else -6.0
            else:
                audio_role = "music_led"
                duck_db = 0.0

            nv = resolved.narrative_value if resolved.narrative_value is not None else resolved.shot_quality
            seq_score = SequenceValueScore(
                score=round(min(100.0, 0.35 * resolved.event_value + 0.35 * resolved.shot_quality + 0.30 * nv), 2),
                narrative_fit=0.92 if not grp.fallback_applied else 0.80,
                diversity_gain=0.85,
                coherence_gain=0.90,
                redundancy_penalty=0.0,
                rationale=f"{grp.group_id}:{grp.strategy}:{slot.editorial_role}",
            )
            planned_shots.append(
                PlannedSequenceShot(
                    order_index=order_idx,
                    shot_id=resolved.shot_id,
                    asset_id=resolved.asset_id,
                    event_id=resolved.event_id,
                    engine=resolved.engine,
                    assigned_role=slot.narrative_shot_role,
                    planned_start_ns=ed_span.start_ns,
                    planned_end_ns=ed_span.end_ns,
                    planned_duration_ns=dur,
                    event_value=resolved.event_value,
                    shot_quality=resolved.shot_quality,
                    calibrated_score=resolved.calibrated_score if resolved.calibrated_score is not None else resolved.shot_quality,
                    sequence_value=seq_score,
                    audio_plan=AudioCuePlan(
                        shot_id=resolved.shot_id,
                        primary_audio_role=audio_role,
                        music_ducking_db=duck_db,
                        j_cut_ms=180 if audio_role == "dialogue" and order_idx > 0 else 0,
                        l_cut_ms=150 if audio_role == "dialogue" else 0,
                        beat_snapped=(audio_role == "music_led"),
                    ),
                )
            )
            resolved_candidates.append(resolved)
            order_idx += 1

    obj_score = (
        round(sum(p.sequence_value.score for p in planned_shots) / len(planned_shots), 4)
        if planned_shots
        else 0.0
    )
    seq_plan = DirectorSequencePlanV2(
        intent=intent,
        shots=planned_shots,
        total_duration_ns=total_dur,
        objective_score=obj_score,
        spatial_shot_count=sum(1 for p in planned_shots if p.engine == "SPATIAL"),
        planar_shot_count=sum(1 for p in planned_shots if p.engine == "PLANAR"),
        deduplicated_event_ids=[],
        notes=[f"Compiled from {len(group_plan.groups)} shot groups ({group_plan.structure_strategy})."] + list(group_plan.notes),
    )
    return seq_plan, resolved_candidates
