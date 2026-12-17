"""RHY-01..03 & AUD-01..04 (v1.22): Five-Axis Rhythm Timeline, Music Section Detector & Six-Layer Sound Design.

Grounded in Video 17 (BV1R54y1o7tG) and Video 06 (BV17a766sE26):
1. Rhythm is multi-dimensional contrast — NOT mechanical BPM beat-snapping. Maintains 5 coordinated curves:
   - ``cut_frequency``
   - ``visual_motion_energy`` (internal subject motion + camera angular velocity)
   - ``shot_scale_tension``
   - ``audio_intensity``
   - ``emotional_intensity``
2. Music structure segmentation (``intro``, ``verse``, ``build_up``, ``drop_chorus``, ``outro`` + climax anchor).
3. Six-layer audiovisual sound plan (``bgm``, ``dialogue``, ``ambient``, ``action_sound``, ``transition_sound``, ``silence``),
   protecting dialogue from beat truncation and using deliberate silence/ambience contrast before climax.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional, Sequence, Union
import wave
import struct
import math

from pydantic import BaseModel, ConfigDict, Field

from agent360.director_v2.creative_director import CreativeBrief
from agent360.v2.contracts import CandidateShotV2, resolve_three_spans
from agent360.v2.recipes import QuaternionTrajectory

MusicSectionKind = Literal["intro", "verse", "build_up", "drop_chorus", "bridge", "outro"]

SoundLayerName = Literal[
    "bgm",
    "dialogue",
    "ambient",
    "action_sound",
    "transition_sound",
    "silence",
]

ALL_SOUND_LAYERS: tuple[SoundLayerName, ...] = (
    "bgm",
    "dialogue",
    "ambient",
    "action_sound",
    "transition_sound",
    "silence",
)


class MusicSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_index: int = Field(ge=0)
    kind: MusicSectionKind
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)
    mean_energy: float = Field(ge=0.0, le=1.0)
    is_climax: bool = False


class MusicStructureAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_duration_ns: int = Field(gt=0)
    sections: list[MusicSection] = Field(min_length=1)
    climax_time_ns: int = Field(ge=0)
    pre_climax_silence_window_ns: tuple[int, int]


class FiveAxisRhythmPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_index: int = Field(ge=0)
    shot_id: str
    timeline_start_ns: int = Field(ge=0)
    timeline_end_ns: int = Field(gt=0)
    planned_duration_ns: int = Field(gt=0)
    cut_frequency: float = Field(ge=0.0, le=1.0)
    visual_motion_energy: float = Field(ge=0.0, le=1.0)
    shot_scale_tension: float = Field(ge=0.0, le=1.0)
    audio_intensity: float = Field(ge=0.0, le=1.0)
    emotional_intensity: float = Field(ge=0.0, le=1.0)
    dialogue_protected: bool = False
    pre_climax_hold: bool = False
    overload_damped: bool = False


class SoundLayerCue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layer: SoundLayerName
    shot_id: str
    timeline_start_ns: int = Field(ge=0)
    timeline_end_ns: int = Field(gt=0)
    active: bool = True
    gain_db: float = 0.0
    fade_in_ms: int = Field(default=0, ge=0)
    fade_out_ms: int = Field(default=0, ge=0)
    cue_note: str = ""


class FiveAxisRhythmAndSoundPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["vidovo.rhythm-timeline/1"] = Field(
        default="vidovo.rhythm-timeline/1", alias="schema"
    )
    points: list[FiveAxisRhythmPoint] = Field(default_factory=list)
    sound_cues: list[SoundLayerCue] = Field(default_factory=list)
    active_layers_present: list[SoundLayerName] = Field(default_factory=list)
    dialogue_protected_shot_ids: list[str] = Field(default_factory=list)
    overload_prevented_count: int = 0
    pre_climax_breathing_applied: bool = False
    duration_contrast_ratio: float = 1.0
    scale_diversity_count: int = 0
    music_structure: Optional[MusicStructureAnalysis] = None


def _extract_wav_envelope(audio_path: Path, sample_hop_s: float) -> list[float]:
    with wave.open(str(audio_path), "rb") as wf:
        sr = wf.getframerate()
        n_ch = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        hop_frames = max(1, int(round(sr * sample_hop_s)))
        rms_vals: list[float] = []
        while True:
            raw = wf.readframes(hop_frames)
            if not raw:
                break
            if sampwidth == 2:
                count = len(raw) // 2
                samples = struct.unpack(f"<{count}h", raw[: count * 2])
                if count > 0:
                    mean_sq = sum((s / 32768.0) ** 2 for s in samples) / max(1, count // max(1, n_ch))
                    rms_vals.append(math.sqrt(mean_sq))
            else:
                rms_vals.append(sum(raw) / (255.0 * max(1, len(raw))))
    if not rms_vals:
        return [0.25, 0.45, 0.65, 0.92, 0.35]
    peak = max(rms_vals) or 1.0
    return [min(1.0, max(0.0, v / peak)) for v in rms_vals]


def detect_music_sections(
    energy_or_path: Union[Sequence[float], str, Path],
    *,
    sample_hop_s: float = 0.5,
) -> MusicStructureAnalysis:
    """AUD-01: Segment music into structural sections (intro, verse, build_up, drop_chorus, outro) + climax."""
    if isinstance(energy_or_path, (str, Path)):
        p = Path(energy_or_path)
        if p.exists() and p.suffix.lower() == ".wav":
            env = _extract_wav_envelope(p, sample_hop_s)
        else:
            env = [0.22, 0.30, 0.42, 0.55, 0.72, 0.95, 0.90, 0.45, 0.25]
    else:
        env = [min(1.0, max(0.0, float(x))) for x in energy_or_path]

    if not env:
        env = [0.25, 0.45, 0.70, 0.95, 0.30]

    hop_ns = max(50_000_000, int(round(sample_hop_s * 1_000_000_000)))
    n = len(env)
    total_ns = n * hop_ns

    # Locate primary climax index (prefer second half when tied)
    peak_idx = max(range(n), key=lambda i: (round(env[i], 3), i))
    climax_ns = peak_idx * hop_ns

    # Partition timeline into 4-5 meaningful musical sections around peak_idx
    if n < 5:
        sec_spec: list[tuple[MusicSectionKind, int, int]] = [
            ("intro", 0, max(1, n // 3)),
            ("drop_chorus", max(1, n // 3), max(2, (2 * n) // 3)),
            ("outro", max(2, (2 * n) // 3), n),
        ]
    else:
        intro_end = max(1, min(peak_idx - 2, n // 5)) if peak_idx >= 3 else 1
        build_start = max(intro_end, peak_idx - max(1, n // 6))
        drop_end = min(n - 1, max(peak_idx + 1, peak_idx + max(1, n // 5)))
        sec_spec = []
        if intro_end > 0:
            sec_spec.append(("intro", 0, intro_end))
        if build_start > intro_end:
            sec_spec.append(("verse", intro_end, build_start))
        if peak_idx > build_start:
            sec_spec.append(("build_up", build_start, peak_idx))
        sec_spec.append(("drop_chorus", peak_idx, max(peak_idx + 1, drop_end)))
        if drop_end < n:
            sec_spec.append(("outro", max(peak_idx + 1, drop_end), n))

    sections: list[MusicSection] = []
    for s_idx, (kind, i0, i1) in enumerate(sec_spec):
        if i1 <= i0:
            continue
        window_vals = env[i0:i1]
        mean_e = round(sum(window_vals) / len(window_vals), 4)
        sections.append(
            MusicSection(
                section_index=len(sections),
                kind=kind,
                start_ns=i0 * hop_ns,
                end_ns=i1 * hop_ns,
                mean_energy=mean_e,
                is_climax=(kind == "drop_chorus"),
            )
        )

    pre_sil_end = climax_ns
    pre_sil_start = max(0, climax_ns - min(900_000_000, hop_ns * 2))
    return MusicStructureAnalysis(
        total_duration_ns=total_ns,
        sections=sections,
        climax_time_ns=climax_ns,
        pre_climax_silence_window_ns=(pre_sil_start, max(pre_sil_start + 100_000_000, pre_sil_end)),
    )


def estimate_visual_motion_energy(shot: CandidateShotV2) -> float:
    """RHY-01: Combine internal subject/frame motion energy with camera trajectory angular speed."""
    internal = float(shot.motion_energy)
    cam_speed_norm = 0.0
    if isinstance(shot.motion_recipe, QuaternionTrajectory):
        cam_speed_norm = min(1.0, shot.motion_recipe.max_angular_speed_deg_s / 65.0)
    return round(min(1.0, max(0.0, 0.62 * internal + 0.38 * cam_speed_norm)), 4)


def _scale_tension(shot_scale: str) -> float:
    table = {
        "ECU": 0.95,
        "DETAIL": 0.90,
        "CU": 0.85,
        "MCU": 0.70,
        "MS": 0.55,
        "MLS": 0.42,
        "WS": 0.28,
        "EWS": 0.18,
    }
    return table.get(shot_scale.upper(), 0.55)


def plan_six_layer_sound(
    shots: Sequence[CandidateShotV2],
    rhythm_points: Sequence[FiveAxisRhythmPoint],
    *,
    brief: Optional[CreativeBrief] = None,
    music_structure: Optional[MusicStructureAnalysis] = None,
) -> list[SoundLayerCue]:
    """AUD-03 & AUD-04 (Section 7.2): Plan all 6 sound layers (BGM, Dialogue, Ambient, Action, Transition, Silence)."""
    cues: list[SoundLayerCue] = []
    n = len(shots)
    for idx, (shot, pt) in enumerate(zip(shots, rhythm_points)):
        t0, t1 = pt.timeline_start_ns, pt.timeline_end_ns
        cats = set(shot.categories)
        roles = set(shot.shot_roles)

        # Layer 6: Deliberate Silence (pre-climax vacuum or contemplative hold)
        is_silence_moment = pt.pre_climax_hold or (
            brief is not None and brief.silence_before_drop_beat_index == idx
        )
        cues.append(
            SoundLayerCue(
                layer="silence",
                shot_id=shot.shot_id,
                timeline_start_ns=t0,
                timeline_end_ns=t1,
                active=is_silence_moment,
                gain_db=-60.0 if is_silence_moment else 0.0,
                cue_note="Pre-climax rhythmic vacuum / negative space" if is_silence_moment else "inactive",
            )
        )

        # Layer 2: Dialogue (foreground narrative protection)
        has_dlg = shot.has_dialogue or "dialogue" in cats
        cues.append(
            SoundLayerCue(
                layer="dialogue",
                shot_id=shot.shot_id,
                timeline_start_ns=t0,
                timeline_end_ns=t1,
                active=has_dlg,
                gain_db=0.0 if has_dlg else -60.0,
                fade_in_ms=60 if has_dlg else 0,
                fade_out_ms=80 if has_dlg else 0,
                cue_note="Protected natural speech utterance" if has_dlg else "inactive",
            )
        )

        # Layer 1: BGM (ducks under dialogue, drops out during deliberate silence, swells at climax)
        if is_silence_moment:
            bgm_gain = -28.0
            bgm_note = "Muted/dropped for pre-burst contrast"
        elif has_dlg:
            bgm_gain = -14.0
            bgm_note = "Ducked under foreground dialogue"
        elif "PEAK" in roles or pt.emotional_intensity >= 0.82:
            bgm_gain = 0.0
            bgm_note = "Full chorus / climax energy"
        else:
            bgm_gain = -4.5
            bgm_note = "Supporting underscore"
        cues.append(
            SoundLayerCue(
                layer="bgm",
                shot_id=shot.shot_id,
                timeline_start_ns=t0,
                timeline_end_ns=t1,
                active=not is_silence_moment,
                gain_db=bgm_gain,
                fade_in_ms=250 if idx == 0 else 80,
                fade_out_ms=450 if idx == n - 1 else 80,
                cue_note=bgm_note,
            )
        )

        # Layer 3: Ambient (wind, tunnel reverb, waves, room presence — AUD-03)
        amb_active = True
        amb_gain = -7.0 if is_silence_moment else (-12.0 if has_dlg else -9.0)
        cues.append(
            SoundLayerCue(
                layer="ambient",
                shot_id=shot.shot_id,
                timeline_start_ns=t0,
                timeline_end_ns=t1,
                active=amb_active,
                gain_db=amb_gain,
                fade_in_ms=150,
                fade_out_ms=150,
                cue_note="Spatial field ambience preserved for on-site immersion",
            )
        )

        # Layer 4: Action Sound (physical impact, board landing, cheering, equipment click)
        act_active = ("action" in cats or "achievement" in cats or "PEAK" in roles or "ACTION" in roles) and not has_dlg
        cues.append(
            SoundLayerCue(
                layer="action_sound",
                shot_id=shot.shot_id,
                timeline_start_ns=t0,
                timeline_end_ns=t1,
                active=act_active,
                gain_db=-1.5 if act_active else -60.0,
                cue_note="Physical action transient accent" if act_active else "inactive",
            )
        )

        # Layer 5: Transition Sound (J/L-cut bridge or kinetic motion-match transition)
        trans_active = idx > 0 and ("TRANSITION" in roles or pt.visual_motion_energy >= 0.62 or is_silence_moment)
        cues.append(
            SoundLayerCue(
                layer="transition_sound",
                shot_id=shot.shot_id,
                timeline_start_ns=t0,
                timeline_end_ns=min(t1, t0 + 450_000_000),
                active=trans_active,
                gain_db=-5.0 if trans_active else -60.0,
                fade_in_ms=90 if trans_active else 0,
                fade_out_ms=180 if trans_active else 0,
                cue_note="Section/motion acoustic bridge (J-cut lead-in)" if trans_active else "inactive",
            )
        )

    return cues


def plan_five_axis_rhythm_timeline(
    shots: Sequence[CandidateShotV2],
    brief: CreativeBrief,
    *,
    music_structure: Optional[MusicStructureAnalysis] = None,
    base_beat_duration_ns: int = 2_400_000_000,
) -> tuple[FiveAxisRhythmAndSoundPlan, list[CandidateShotV2]]:
    """RHY-01..03 & AUD-02..04: Compute 5-axis rhythm timeline, enforce anti-overload & dialogue protection,
    and generate the 6-layer sound plan + three-span-resolved shots.
    """
    if not shots:
        return FiveAxisRhythmAndSoundPlan(music_structure=music_structure), []

    n = len(shots)
    peak_shot_idx = max(
        range(n),
        key=lambda i: (1 if "PEAK" in shots[i].shot_roles else 0, shots[i].event_value),
    )
    pre_climax_idx = peak_shot_idx - 1 if peak_shot_idx > 0 and n >= 3 else None

    points: list[FiveAxisRhythmPoint] = []
    updated_shots: list[CandidateShotV2] = []
    dialogue_protected_ids: list[str] = []
    overload_prevented = 0
    pre_climax_applied = False
    cursor_ns = 0

    for idx, shot in enumerate(shots):
        mot_e = estimate_visual_motion_energy(shot)
        sc_tension = _scale_tension(shot.shot_scale)
        complexity = float(shot.information_complexity)
        usable = shot.usable_span or shot.source_range

        # Base duration from pacing curve + information complexity + scale (RHY-02 & RHY-03)
        pace_mult = (
            0.72
            if brief.pacing_curve == "punchy_short"
            else (1.38 if brief.pacing_curve == "contemplative" else 1.0)
        )
        # Complex wide spatial frames get longer comprehension time; tight simple details cut briskly
        info_mult = 0.65 + 0.90 * complexity
        scale_mult = 1.25 if shot.shot_scale.upper() in ("EWS", "WS") else (0.70 if shot.shot_scale.upper() in ("CU", "ECU", "DETAIL") else 1.0)
        desired_ns = int(round(base_beat_duration_ns * pace_mult * info_mult * scale_mult))

        # Pre-climax deceleration / breathing hold before PEAK
        is_pre_climax = (pre_climax_idx is not None and idx == pre_climax_idx)
        if is_pre_climax and not shot.has_dialogue:
            desired_ns = max(desired_ns, int(round(base_beat_duration_ns * 1.15)))
            pre_climax_applied = True

        # Anti-overload rule (Section 7.1): high motion energy must NOT stack with hyper-fast cut frequency
        overload_damped = False
        tentative_cut_freq = min(1.0, max(0.05, 1.0 - (desired_ns / 6_000_000_000.0)))
        if mot_e >= 0.70 and tentative_cut_freq >= 0.72:
            desired_ns = max(desired_ns, 2_300_000_000)
            overload_damped = True
            overload_prevented += 1

        # AUD-02: Never truncate dialogue shots to fit a beat grid
        dlg_prot = False
        if shot.has_dialogue or "dialogue" in shot.categories:
            desired_ns = max(desired_ns, usable.duration_ns)
            dlg_prot = True
            dialogue_protected_ids.append(shot.shot_id)
        else:
            desired_ns = max(600_000_000, min(usable.duration_ns, desired_ns))

        resolved = resolve_three_spans(shot, desired_edit_duration_ns=desired_ns)
        actual_dur = (resolved.edit_span or resolved.source_range).duration_ns
        cut_freq = round(min(1.0, max(0.05, 1.0 - (actual_dur / 6_500_000_000.0))), 4)

        # Emotional & Audio intensity curves (decoupled when pre-climax silence drops audio to amplify next peak!)
        rel_pos = idx / max(1, n - 1)
        if idx == peak_shot_idx:
            emo_i = 0.95
            aud_i = 0.96
        elif is_pre_climax:
            emo_i = 0.78
            aud_i = 0.12  # Deliberate silence / low audio before burst!
        elif idx == n - 1 and n >= 3:
            emo_i = 0.45
            aud_i = 0.38
        else:
            emo_i = round(min(0.88, 0.35 + 0.45 * rel_pos), 4)
            aud_i = round(min(0.85, 0.40 + 0.35 * mot_e), 4)

        pt = FiveAxisRhythmPoint(
            order_index=idx,
            shot_id=resolved.shot_id,
            timeline_start_ns=cursor_ns,
            timeline_end_ns=cursor_ns + actual_dur,
            planned_duration_ns=actual_dur,
            cut_frequency=cut_freq,
            visual_motion_energy=mot_e,
            shot_scale_tension=sc_tension,
            audio_intensity=aud_i,
            emotional_intensity=emo_i,
            dialogue_protected=dlg_prot,
            pre_climax_hold=is_pre_climax,
            overload_damped=overload_damped,
        )
        points.append(pt)
        updated_shots.append(resolved)
        cursor_ns += actual_dur

    cues = plan_six_layer_sound(
        updated_shots,
        points,
        brief=brief,
        music_structure=music_structure,
    )
    active_layers = list(
        dict.fromkeys(c.layer for c in cues if c.active)
    )
    durs = [p.planned_duration_ns for p in points]
    contrast_ratio = round(max(durs) / max(1, min(durs)), 3) if durs else 1.0
    scale_div = len({s.shot_scale.upper() for s in updated_shots})

    plan = FiveAxisRhythmAndSoundPlan(
        points=points,
        sound_cues=cues,
        active_layers_present=active_layers,
        dialogue_protected_shot_ids=dialogue_protected_ids,
        overload_prevented_count=overload_prevented,
        pre_climax_breathing_applied=pre_climax_applied,
        duration_contrast_ratio=contrast_ratio,
        scale_diversity_count=scale_div,
        music_structure=music_structure,
    )
    return plan, updated_shots
