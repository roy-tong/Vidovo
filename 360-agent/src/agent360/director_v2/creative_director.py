"""DIR-001: Creative Brief & Dynamic Causal Narrative Planner (Director V3).

Moves beyond fixed scene templates by generating a structured ``CreativeBrief`` (theme,
emotional arc, pacing curve, perspective strategy, audio strategy, causal story beats) from
either a pluggable LLM Director Provider OR real event-causal analysis — while keeping the
deterministic constraint/duration engine underneath for reliable execution.
"""

from __future__ import annotations

from typing import Any, Literal, Optional, Protocol, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.director_v2.intent import EditIntentContractV2
from agent360.v2.contracts import CandidateShotV2, ShotRoleV2


AudioVisualBlock = Literal[
    "music_aesthetic",
    "daily_capture_music",
    "narration_visual",
    "text_data_visual",
    "ambient_sfx_visual",
]

RhythmFormula = Literal[
    "standard",
    "two_short_one_long",
    "ramp_out_release",
    "polar_scale_contrast",
    "accumulative_montage",
    "three_stage_silence_drop",
]

EditStyleMode = Literal["continuity", "stylized_contrast"]

# Section 5.3 (v1.22 DIR-03): All 8 Narrative Structure Strategies
NarrativeStructureStrategy = Literal[
    "chronological",
    "three_act",
    "highlight_first",
    "emotional_arc",
    "contrast",
    "accumulative",
    "thematic",
    "immersive",
]


class CreativeBriefConstraints(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preserve_real_events: bool = True
    preserve_important_dialogue: bool = True
    avoid_excessive_camera_motion: bool = True
    avoid_generic_template: bool = True


class CreativeBriefStyleProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    narrative: str = "experience_based"
    pacing: str = "natural"
    soundtrack: str = "gentle"


class NarrativeBeat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    beat_index: int = Field(ge=0)
    beat_name: str
    target_role: ShotRoleV2
    causal_reason: str
    desired_energy: Literal["low", "rising", "peak", "release"]
    preferred_categories: list[str] = Field(default_factory=list)
    preferred_subjects: list[str] = Field(default_factory=list)
    target_duration_share: float = Field(default=0.2, gt=0.0, le=1.0)
    act_index: int = Field(default=1, ge=1, le=4)
    audio_visual_block: AudioVisualBlock = "music_aesthetic"
    preferred_duration_bucket: Literal["short", "medium", "long"] = "medium"
    visual_expansion_shots: int = Field(default=1, ge=1, le=6)


class CreativeBrief(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.creative-brief/1"] = Field(default="vidovo.creative-brief/1", alias="schema")
    theme: str
    emotional_arc: str
    pacing_curve: Literal["accelerating", "wave", "contemplative", "punchy_short"]
    perspective_strategy: str
    audio_strategy: Literal["dialogue_led", "ambient_action_led", "music_driven_with_ducking"]
    rhythm_formula: RhythmFormula = "standard"
    edit_style_mode: EditStyleMode = "continuity"
    structure_strategy: NarrativeStructureStrategy = "emotional_arc"
    subject_domain: str = "general"
    audience: str = "general"
    emotional_stages: list[str] = Field(default_factory=list)
    priorities: list[str] = Field(default_factory=list)
    constraints: CreativeBriefConstraints = Field(default_factory=CreativeBriefConstraints)
    style_profile: CreativeBriefStyleProfile = Field(default_factory=CreativeBriefStyleProfile)
    evidence_summary: dict[str, Any] = Field(default_factory=dict)
    multi_act_structure: bool = False
    cold_open_hook: bool = False
    silence_before_drop_beat_index: Optional[int] = None
    beats: list[NarrativeBeat] = Field(min_length=1)
    generator: Literal["llm_director", "causal_dynamic_planner"] = "causal_dynamic_planner"
    rationale: str = ""


class CreativeBriefLLMProvider(Protocol):
    name: str

    def generate_brief(
        self,
        intent: EditIntentContractV2,
        candidates: Sequence[CandidateShotV2],
    ) -> CreativeBrief: ...


def _select_narrative_structure(
    intent: EditIntentContractV2,
    *,
    target_s: float,
    has_action: bool,
    has_emotion: bool,
    has_dialogue: bool,
    has_scenery: bool,
    explicit_structure: Optional[NarrativeStructureStrategy] = None,
) -> NarrativeStructureStrategy:
    """DIR-03 (Section 5.3): Choose among 8 narrative structures with short-clip restraint."""
    if explicit_structure is not None:
        return explicit_structure
    prompt_low = (intent.task_prompt or "").lower()
    # Short-clip restraint rule: <=12s clips present one strong moment cleanly without forcing Three-Act
    if target_s <= 12.0:
        return "immersive" if (has_scenery and not has_action) else "highlight_first"
    if any(k in prompt_low for k in ("年度", "年终", "合集", "thematic", "annual", "year")):
        return "thematic"
    if any(k in prompt_low for k in ("反差", "对比", "转折", "contrast")):
        return "contrast"
    if any(k in prompt_low for k in ("高燃", "混剪", "递进", "montage", "accumulative")):
        return "accumulative"
    if any(k in prompt_low for k in ("沉浸", "第一视角", "pov", "immersive", "风光")):
        return "immersive"
    if any(k in prompt_low for k in ("按时间", "全程记录", "chronological", "比赛记录")):
        return "chronological"
    if intent.aspect_ratio == "9:16" or intent.goal in ("coolest_shots", "social_vertical") or target_s <= 30.0:
        return "highlight_first"
    if has_dialogue or any(k in prompt_low for k in ("体验", "探店", "三幕", "story", "vlog")):
        return "three_act"
    if has_emotion or intent.scene_profile in ("family", "travel"):
        return "emotional_arc"
    return "chronological"


def build_causal_creative_brief(
    intent: EditIntentContractV2,
    candidates: Sequence[CandidateShotV2],
    *,
    llm_provider: Optional[CreativeBriefLLMProvider] = None,
    rhythm_formula: Optional[RhythmFormula] = None,
    edit_style_mode: EditStyleMode = "continuity",
    enable_cold_open: Optional[bool] = None,
    structure_strategy: Optional[NarrativeStructureStrategy] = None,
) -> CreativeBrief:
    """DIR-001 (v1.22 upgraded): Build an evidence-backed CreativeBrief supporting all 8 narrative
    structures, short-clip restraint, multi-act pacing, rhythm formulas, and rich director constraints.
    """
    if llm_provider is not None:
        brief = llm_provider.generate_brief(intent, candidates)
        return brief.model_copy(update={"generator": "llm_director"})

    if not candidates:
        return CreativeBrief(
            theme=intent.task_prompt or "Highlight reel",
            emotional_arc="single_moment",
            pacing_curve="punchy_short",
            perspective_strategy="subject_clarity",
            audio_strategy="music_driven_with_ducking",
            beats=[
                NarrativeBeat(
                    beat_index=0,
                    beat_name="Core Highlight",
                    target_role="PEAK",
                    causal_reason="Fallback single beat when candidate pool is empty",
                    desired_energy="peak",
                    target_duration_share=1.0,
                )
            ],
            rationale="Empty candidate pool fallback.",
        )

    # Inspect actual footage evidence (dialogue, emotion/reaction, scenery, action peaks, subjects)
    has_dialogue = any(c.has_dialogue or "dialogue" in c.categories for c in candidates)
    has_emotion = any("emotion" in c.categories or "interaction" in c.categories for c in candidates)
    has_scenery = any("visual" in c.categories or "spatial" in c.categories for c in candidates)
    has_action = any("action" in c.categories or "achievement" in c.categories for c in candidates)
    has_both_engines = len({c.engine for c in candidates}) >= 2

    # Choose audio & pacing strategy from real footage properties + intent
    if has_dialogue:
        audio_strat: Literal["dialogue_led", "ambient_action_led", "music_driven_with_ducking"] = "dialogue_led"
    elif has_action and any(c.audio_peak_db is not None for c in candidates):
        audio_strat = "ambient_action_led"
    else:
        audio_strat = "music_driven_with_ducking"

    if intent.pace == "fast" or intent.aspect_ratio == "9:16":
        pacing_curve: Literal["accelerating", "wave", "contemplative", "punchy_short"] = "punchy_short"
    elif intent.pace == "slow" or (has_scenery and not has_action):
        pacing_curve = "contemplative"
    elif has_action and has_emotion:
        pacing_curve = "wave"
    else:
        pacing_curve = "accelerating"

    # Dynamically construct causal story beats based on what ACTUALLY happened in the footage!
    beats: list[NarrativeBeat] = []
    # Beat 0: Attention grabber / opening anchor
    if pacing_curve == "punchy_short" or intent.goal in ("coolest_shots", "social_vertical"):
        beats.append(
            NarrativeBeat(
                beat_index=0,
                beat_name="Immediate Visual Hook",
                target_role="HOOK",
                causal_reason="Open with strongest visual or kinetic promise to retain viewer attention",
                desired_energy="peak",
                preferred_categories=["action", "visual"] if has_action else ["visual", "emotion"],
                preferred_subjects=list(intent.include_subjects),
                target_duration_share=0.18,
            )
        )
    elif has_scenery:
        beats.append(
            NarrativeBeat(
                beat_index=0,
                beat_name="Spatial World Establishing",
                target_role="ESTABLISHING",
                causal_reason="Ground the viewer in location and scale before introducing the main event",
                desired_energy="low",
                preferred_categories=["visual", "spatial"],
                target_duration_share=0.20,
            )
        )
    else:
        beats.append(
            NarrativeBeat(
                beat_index=0,
                beat_name="Context Anchor",
                target_role="CONTEXT" if has_dialogue else "HOOK",
                causal_reason="Establish speaker or primary subject context immediately",
                desired_energy="rising",
                preferred_categories=["dialogue", "knowledge"] if has_dialogue else ["action", "emotion"],
                preferred_subjects=list(intent.include_subjects),
                target_duration_share=0.20,
            )
        )

    # Middle causal escalation beats driven by actual available footage categories
    if has_dialogue and beats[-1].target_role != "CONTEXT":
        beats.append(
            NarrativeBeat(
                beat_index=len(beats),
                beat_name="Meaning & Narrative Context",
                target_role="CONTEXT",
                causal_reason="Deliver spoken explanation or narrative motivation before the climax",
                desired_energy="rising",
                preferred_categories=["dialogue", "knowledge"],
                target_duration_share=0.20,
            )
        )

    if has_action:
        beats.append(
            NarrativeBeat(
                beat_index=len(beats),
                beat_name="Kinetic Escalation",
                target_role="BUILD_UP",
                causal_reason="Build momentum and spatial anticipation leading into the primary peak",
                desired_energy="rising",
                preferred_categories=["action", "spatial"],
                preferred_subjects=list(intent.include_subjects),
                target_duration_share=0.18,
            )
        )
        beats.append(
            NarrativeBeat(
                beat_index=len(beats),
                beat_name="Climax Peak",
                target_role="PEAK",
                causal_reason="Deliver the highest-value action or achievement turning point",
                desired_energy="peak",
                preferred_categories=["action", "achievement", "discovery"],
                preferred_subjects=list(intent.include_subjects),
                target_duration_share=0.24,
            )
        )
    elif has_emotion:
        beats.append(
            NarrativeBeat(
                beat_index=len(beats),
                beat_name="Emotional Heart",
                target_role="PEAK",
                causal_reason="Center the edit around the warmest human interaction or expression",
                desired_energy="peak",
                preferred_categories=["emotion", "interaction", "memory"],
                preferred_subjects=list(intent.include_subjects),
                target_duration_share=0.30,
            )
        )
    else:
        beats.append(
            NarrativeBeat(
                beat_index=len(beats),
                beat_name="Visual Spectacle",
                target_role="PEAK",
                causal_reason="Showcase the standout scenic reveal or visual composition",
                desired_energy="peak",
                preferred_categories=["visual", "discovery", "spatial"],
                target_duration_share=0.32,
            )
        )

    if has_emotion and beats[-1].beat_name != "Emotional Heart":
        beats.append(
            NarrativeBeat(
                beat_index=len(beats),
                beat_name="Human Reaction Payoff",
                target_role="REACTION",
                causal_reason="Follow peak action with human emotion/celebration so the climax feels earned",
                desired_energy="release",
                preferred_categories=["emotion", "interaction"],
                preferred_subjects=list(intent.include_subjects),
                target_duration_share=0.16,
            )
        )

    # Closing beat
    beats.append(
        NarrativeBeat(
            beat_index=len(beats),
            beat_name="Resonant Closure",
            target_role="CLOSURE" if has_scenery else "REACTION",
            causal_reason="Resolve visual rhythm and leave a memorable closing impression",
            desired_energy="release",
            preferred_categories=["visual", "emotion", "memory"],
            target_duration_share=0.18,
        )
    )

    # Cap beat count to max_shots and re-normalize shares
    max_beats = max(1, min(intent.max_shots, len(candidates), len(beats)))
    if max_beats == 1:
        selected_beats = [next((b for b in beats if b.target_role == "PEAK"), beats[0])]
    elif max_beats < len(beats):
        peak_idx = next((i for i, b in enumerate(beats) if b.target_role == "PEAK"), None)
        indices = sorted({round(i * (len(beats) - 1) / (max_beats - 1)) for i in range(max_beats)})
        if peak_idx is not None and peak_idx not in indices:
            # Replace the closest non-endpoint beat index with PEAK so the climax is never dropped
            replaceable = [idx for idx in indices if idx not in (0, len(beats) - 1)]
            if replaceable:
                closest = min(replaceable, key=lambda x: abs(x - peak_idx))
                indices = sorted((set(indices) - {closest}) | {peak_idx})
        selected_beats = [beats[i] for i in indices]
    else:
        selected_beats = beats

    total_share = sum(b.target_duration_share for b in selected_beats) or 1.0
    normalized_beats = [
        b.model_copy(
            update={
                "beat_index": idx,
                "target_duration_share": round(b.target_duration_share / total_share, 4),
            }
        )
        for idx, b in enumerate(selected_beats)
    ]

    # Select 8-way narrative structure, rhythm formula & anti-monotony multi-act layout
    if intent.target_duration_ns is not None:
        target_s = intent.target_duration_ns / 1_000_000_000.0
    else:
        total_cand_ns = sum(max(0, c.source_range.end_ns - c.source_range.start_ns) for c in candidates)
        target_s = max(6.0, total_cand_ns / 1_000_000_000.0) if total_cand_ns > 0 else 30.0
    chosen_structure = _select_narrative_structure(
        intent,
        target_s=target_s,
        has_action=has_action,
        has_emotion=has_emotion,
        has_dialogue=has_dialogue,
        has_scenery=has_scenery,
        explicit_structure=structure_strategy,
    )
    # Short-clip restraint: never force multi-act on <=12s clips!
    multi_act = (target_s > 12.0) and (
        target_s >= 90.0 or chosen_structure in ("three_act", "thematic", "emotional_arc") or len(normalized_beats) >= 5
    )
    cold_open = (
        enable_cold_open
        if enable_cold_open is not None
        else (
            chosen_structure == "highlight_first"
            or normalized_beats[0].target_role == "HOOK"
            or intent.goal in ("coolest_shots", "social_vertical")
        )
    )
    chosen_formula: RhythmFormula = rhythm_formula or (
        "accumulative_montage"
        if chosen_structure == "accumulative"
        else (
            "polar_scale_contrast"
            if chosen_structure == "contrast"
            else (
                "two_short_one_long"
                if pacing_curve in ("wave", "punchy_short") and len(normalized_beats) >= 3
                else ("three_stage_silence_drop" if has_action and pacing_curve == "accelerating" else "standard")
            )
        )
    )

    # Enrich each beat with act_index (Three-Act 25%/50%/25%), audio-visual block, duration bucket & visual expansion
    enriched_beats: list[NarrativeBeat] = []
    silence_idx: Optional[int] = None
    n = len(normalized_beats)
    for idx, b in enumerate(normalized_beats):
        # Three-Act assignment: first ~25% Act 1, middle ~50% Act 2, last ~25% Act 3
        rel = idx / max(1, n - 1) if n > 1 else 0.5
        act_idx = 1 if rel < 0.28 else (3 if rel > 0.72 else 2)

        # Assign one of the 5 audio-visual building blocks (BV1X5411m7YN)
        if b.target_role == "CONTEXT" or "dialogue" in b.preferred_categories:
            av_block: AudioVisualBlock = "narration_visual"
        elif b.target_role in ("PEAK", "BUILD_UP") and has_action:
            av_block = "ambient_sfx_visual"
        elif b.target_role in ("ESTABLISHING", "CLOSURE"):
            av_block = "music_aesthetic"
        else:
            av_block = "daily_capture_music"

        # Duration bucket & visual expansion (S-tier PEAK/ACTION expand to 3-4 shots; transitions stay 1)
        if chosen_formula == "two_short_one_long":
            dur_bucket: Literal["short", "medium", "long"] = "long" if ((idx + 1) % 3 == 0 or idx == n - 1) else "short"
        elif chosen_formula == "ramp_out_release":
            dur_bucket = "long" if idx == n - 1 else "short"
        else:
            dur_bucket = "long" if b.target_role in ("ESTABLISHING", "CLOSURE") else ("short" if b.desired_energy == "peak" else "medium")

        expansion = 3 if b.target_role == "PEAK" else (2 if b.target_role in ("ACTION", "BUILD_UP") else 1)
        if chosen_formula == "three_stage_silence_drop" and b.target_role == "BUILD_UP" and silence_idx is None:
            silence_idx = idx

        enriched_beats.append(
            b.model_copy(
                update={
                    "act_index": act_idx,
                    "audio_visual_block": av_block,
                    "preferred_duration_bucket": dur_bucket,
                    "visual_expansion_shots": expansion,
                }
            )
        )

    # Apply duration share shaping for two_short_one_long / ramp_out_release
    if chosen_formula == "two_short_one_long" and len(enriched_beats) >= 3:
        raw_w = [2.2 if b.preferred_duration_bucket == "long" else 0.85 for b in enriched_beats]
        w_sum = sum(raw_w)
        enriched_beats = [
            b.model_copy(update={"target_duration_share": round(w / w_sum, 4)})
            for b, w in zip(enriched_beats, raw_w)
        ]
    elif chosen_formula == "ramp_out_release" and len(enriched_beats) >= 3:
        raw_w = [0.6 + 0.18 * i for i in range(len(enriched_beats) - 1)] + [2.4]
        w_sum = sum(raw_w)
        enriched_beats = [
            b.model_copy(update={"target_duration_share": round(w / w_sum, 4)})
            for b, w in zip(enriched_beats, raw_w)
        ]

    perspective = (
        "Cross-camera narrative fusion (blending panoramic reframe and planar intimacy by beat need)"
        if has_both_engines
        else "Dynamic scale contrast (wide establishing -> tight climax -> breathing closure)"
    )
    unique_subjects = sorted({s for c in candidates for s in c.subject_ids})
    evidence_summary = {
        "candidate_count": len(candidates),
        "detected_subjects": unique_subjects,
        "has_action": has_action,
        "has_emotion": has_emotion,
        "has_dialogue": has_dialogue,
        "has_scenery": has_scenery,
        "engines_present": sorted({c.engine for c in candidates}),
    }
    emotional_stages = (
        ["anticipation", "joy", "warmth", "calm"]
        if has_emotion and not has_action
        else (
            ["tension", "acceleration", "explosion", "release"]
            if has_action
            else ["wonder", "immersion", "resonance"]
        )
    )
    priorities = (
        ["personal_significance", "authentic_interaction", "visual_quality"]
        if has_emotion
        else (["peak_action_clarity", "kinetic_rhythm", "spatial_immersion"] if has_action else ["visual_quality", "spatial_scale", "atmosphere"])
    )
    return CreativeBrief(
        theme=intent.task_prompt or f"{intent.scene_profile} visual story",
        emotional_arc=" -> ".join(b.beat_name for b in enriched_beats),
        pacing_curve=pacing_curve,
        perspective_strategy=perspective,
        audio_strategy=audio_strat,
        rhythm_formula=chosen_formula,
        edit_style_mode="stylized_contrast" if chosen_structure == "contrast" else edit_style_mode,
        structure_strategy=chosen_structure,
        subject_domain=intent.scene_profile,
        audience="self_and_family" if intent.scene_profile == "family" else "social_and_community",
        emotional_stages=emotional_stages,
        priorities=priorities,
        constraints=CreativeBriefConstraints(
            preserve_real_events=True,
            preserve_important_dialogue=has_dialogue,
            avoid_excessive_camera_motion=(chosen_structure in ("immersive", "emotional_arc")),
            avoid_generic_template=True,
        ),
        style_profile=CreativeBriefStyleProfile(
            narrative=chosen_structure,
            pacing=pacing_curve,
            soundtrack="energetic_percussive" if pacing_curve == "punchy_short" else ("gentle_ambient" if pacing_curve == "contemplative" else "dynamic_arc"),
        ),
        evidence_summary=evidence_summary,
        multi_act_structure=multi_act,
        cold_open_hook=cold_open,
        silence_before_drop_beat_index=silence_idx,
        beats=enriched_beats,
        generator="causal_dynamic_planner",
        rationale=(
            f"Constructed {len(enriched_beats)} causal beats (structure={chosen_structure}, formula={chosen_formula}, "
            f"style={edit_style_mode}, multi_act={multi_act}, cold_open={cold_open}; "
            f"action={has_action}, emotion={has_emotion}, dialogue={has_dialogue}, scenery={has_scenery})."
        ),
    )


def plan_multi_intent_variants(
    candidates: Sequence[CandidateShotV2],
    *,
    base_duration_ns: int = 45_000_000_000,
) -> dict[str, CreativeBrief]:
    """DIR-07 (Section 5.1): Produce 5 genuinely differentiated CreativeBriefs from the exact same footage."""
    variants_spec: list[tuple[str, EditIntentContractV2, NarrativeStructureStrategy, RhythmFormula, EditStyleMode]] = [
        (
            "high_energy_sports",
            EditIntentContractV2(
                task_prompt="高燃运动混剪：突出速度、突破与冲击力",
                scene_profile="sports",
                goal="coolest_shots",
                target_duration_ns=min(base_duration_ns, 30_000_000_000),
                pace="fast",
                max_shots=6,
            ),
            "accumulative",
            "three_stage_silence_drop",
            "stylized_contrast",
        ),
        (
            "travel_cinematic",
            EditIntentContractV2(
                task_prompt="电影感旅拍大片：展现空间尺度与风景呼吸感",
                scene_profile="travel",
                goal="story_reel",
                target_duration_ns=base_duration_ns,
                pace="slow",
                max_shots=5,
            ),
            "immersive",
            "two_short_one_long",
            "continuity",
        ),
        (
            "family_memory",
            EditIntentContractV2(
                task_prompt="温馨家庭回忆：保留自然互动、对话与笑容",
                scene_profile="family",
                goal="subject_focus",
                target_duration_ns=max(base_duration_ns, 60_000_000_000),
                pace="medium",
                max_shots=6,
            ),
            "emotional_arc",
            "standard",
            "continuity",
        ),
        (
            "playful_vlog",
            EditIntentContractV2(
                task_prompt="趣味反差体验 Vlog：有悬念、有对比、节奏轻快",
                scene_profile="default",
                goal="social_vertical",
                aspect_ratio="9:16",
                target_duration_ns=min(base_duration_ns, 35_000_000_000),
                pace="fast",
                max_shots=5,
            ),
            "contrast",
            "polar_scale_contrast",
            "stylized_contrast",
        ),
        (
            "authentic_record",
            EditIntentContractV2(
                task_prompt="按时间顺序真实完整记录全程关键节点",
                scene_profile="default",
                goal="highlights_all",
                target_duration_ns=max(base_duration_ns, 90_000_000_000),
                pace="medium",
                max_shots=7,
            ),
            "chronological",
            "ramp_out_release",
            "continuity",
        ),
    ]
    result: dict[str, CreativeBrief] = {}
    for key, v_intent, struct, formula, style in variants_spec:
        result[key] = build_causal_creative_brief(
            v_intent,
            candidates,
            rhythm_formula=formula,
            edit_style_mode=style,
            structure_strategy=struct,
        )
    return result
