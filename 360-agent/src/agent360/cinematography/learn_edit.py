"""Reference Film Deconstruction & Edit Rhythm Learning (`vidovo learn-edit`, v1.21 P2).

Inspired by BV1uZ421E72h (professional "拉片" workflow):
Automatically segments a reference video into shots, extracts pacing/duration curves,
motion-energy variation, silence-before-drop pauses, and rhythm formulas
(e.g. ``two_short_one_long``, ``ramp_out_release``), and stores a local ``EditRhythmProfile``
that guides ``CreativeBrief`` beat timing on the user's own footage without copying content.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import av
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from agent360.director_v2.creative_director import CreativeBrief, NarrativeBeat


RhythmPatternLabel = Literal[
    "two_short_one_long",
    "ramp_out_release",
    "fast_montage",
    "contemplative_slow",
    "balanced_wave",
]


class DeconstructedShotSegment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shot_index: int
    start_s: float
    end_s: float
    duration_s: float
    motion_energy: float = Field(ge=0.0, le=1.0)
    luminance_mean: float = Field(ge=0.0, le=1.0)
    duration_bucket: Literal["short", "medium", "long"]


class EditRhythmProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    profile_name: str
    source_reference: str
    created_at: str
    total_duration_s: float
    shot_count: int
    median_shot_duration_s: float
    short_shot_ratio: float
    long_shot_ratio: float
    detected_pattern: RhythmPatternLabel
    duration_sequence_s: list[float] = Field(default_factory=list)
    energy_sequence: list[float] = Field(default_factory=list)
    segments: list[DeconstructedShotSegment] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def _safe_profile_name(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", name.strip()).strip("_")
    if not cleaned:
        raise ValueError("profile name must contain alphanumeric characters")
    return cleaned


def _classify_pattern(durations: Sequence[float]) -> RhythmPatternLabel:
    if not durations:
        return "balanced_wave"
    median_d = float(np.median(durations))
    short_ratio = sum(1 for d in durations if d <= 1.2) / len(durations)
    long_ratio = sum(1 for d in durations if d >= 3.2) / len(durations)

    # Check more specific ascending ramp-out release first (e.g. 0.4 -> 0.55 -> 0.75 -> 2.5s)
    if len(durations) >= 4:
        for i in range(len(durations) - 3):
            a, b, c, d = durations[i : i + 4]
            if a < b < c and d >= c * 1.6:
                return "ramp_out_release"

    # Check two-short-one-long (or multi-short-one-long) pattern
    for i in range(len(durations) - 2):
        if durations[i] <= 1.25 and durations[i + 1] <= 1.25 and durations[i + 2] >= max(2.0, durations[i + 1] * 1.8):
            return "two_short_one_long"

    if short_ratio >= 0.65 or median_d <= 1.1:
        return "fast_montage"
    if long_ratio >= 0.55 or median_d >= 3.5:
        return "contemplative_slow"
    return "balanced_wave"


def deconstruct_reference_shots(
    durations_s: Sequence[float],
    *,
    motion_energies: Optional[Sequence[float]] = None,
    luminances: Optional[Sequence[float]] = None,
    profile_name: str = "reference_rhythm",
    source_reference: str = "synthetic_shots",
) -> EditRhythmProfile:
    """Build an EditRhythmProfile directly from segmented shot durations and energies."""
    clean_durs = [max(0.1, round(float(d), 3)) for d in durations_s if float(d) > 0]
    if not clean_durs:
        raise ValueError("at least one positive shot duration is required")
    energies = (
        [min(1.0, max(0.0, float(e))) for e in motion_energies]
        if motion_energies and len(motion_energies) == len(clean_durs)
        else [0.75 if d <= 1.2 else (0.25 if d >= 3.0 else 0.5) for d in clean_durs]
    )
    lums = (
        [min(1.0, max(0.0, float(v))) for v in luminances]
        if luminances and len(luminances) == len(clean_durs)
        else [0.5] * len(clean_durs)
    )
    segs: list[DeconstructedShotSegment] = []
    cursor = 0.0
    for idx, (d, eng, lum) in enumerate(zip(clean_durs, energies, lums)):
        bucket: Literal["short", "medium", "long"] = (
            "short" if d <= 1.2 else ("long" if d >= 3.0 else "medium")
        )
        segs.append(
            DeconstructedShotSegment(
                shot_index=idx,
                start_s=round(cursor, 3),
                end_s=round(cursor + d, 3),
                duration_s=d,
                motion_energy=round(eng, 4),
                luminance_mean=round(lum, 4),
                duration_bucket=bucket,
            )
        )
        cursor += d

    pattern = _classify_pattern(clean_durs)
    return EditRhythmProfile(
        profile_name=_safe_profile_name(profile_name),
        source_reference=source_reference,
        created_at=datetime.now(timezone.utc).isoformat(),
        total_duration_s=round(cursor, 3),
        shot_count=len(segs),
        median_shot_duration_s=round(float(np.median(clean_durs)), 3),
        short_shot_ratio=round(sum(1 for d in clean_durs if d <= 1.2) / len(clean_durs), 3),
        long_shot_ratio=round(sum(1 for d in clean_durs if d >= 3.0) / len(clean_durs), 3),
        detected_pattern=pattern,
        duration_sequence_s=clean_durs,
        energy_sequence=[round(e, 4) for e in energies],
        segments=segs,
        notes=[f"Deconstructed {len(segs)} shots; dominant rhythm pattern='{pattern}'."],
    )


def deconstruct_reference_video(
    video_path: Path,
    *,
    profile_name: str = "reference_rhythm",
    cut_threshold: float = 0.24,
    sample_fps: float = 5.0,
    min_shot_s: float = 0.35,
) -> EditRhythmProfile:
    """Deconstruct a local reference MP4/MOV video into an EditRhythmProfile via PyAV cut detection."""
    video_path = Path(video_path).resolve()
    if not video_path.is_file():
        raise FileNotFoundError(video_path)

    prev_small: Optional[np.ndarray] = None
    cut_times: list[float] = [0.0]
    seg_diffs: list[list[float]] = [[]]
    seg_lums: list[list[float]] = [[]]
    last_time = 0.0
    step_s = 1.0 / max(1.0, sample_fps)
    next_sample_t = 0.0

    with av.open(str(video_path)) as container:
        if not container.streams.video:
            raise ValueError(f"reference file has no video stream: {video_path}")
        stream = container.streams.video[0]
        tb = float(stream.time_base) if stream.time_base else (1.0 / 30.0)
        for frame in container.decode(stream):
            t_s = float(frame.pts * tb) if frame.pts is not None else last_time + (1.0 / 30.0)
            last_time = max(last_time, t_s)
            if t_s + 1e-6 < next_sample_t:
                continue
            next_sample_t = t_s + step_s
            rgb = frame.to_ndarray(format="rgb24")
            # Downsample quickly to 32x18 grid for fast deterministic cut & energy measurement
            ys = np.linspace(0, rgb.shape[0] - 1, 18).astype(int)
            xs = np.linspace(0, rgb.shape[1] - 1, 32).astype(int)
            small = rgb[np.ix_(ys, xs)].astype(np.float32) / 255.0
            lum = float(np.mean(small))
            if prev_small is not None:
                mad = float(np.mean(np.abs(small - prev_small)))
                if mad >= cut_threshold and (t_s - cut_times[-1]) >= min_shot_s:
                    cut_times.append(t_s)
                    seg_diffs.append([])
                    seg_lums.append([])
                else:
                    seg_diffs[-1].append(min(1.0, mad * 4.0))
            seg_lums[-1].append(lum)
            prev_small = small

    total_end = max(last_time + step_s, cut_times[-1] + min_shot_s)
    cut_times.append(total_end)
    durations = [max(0.1, cut_times[i + 1] - cut_times[i]) for i in range(len(cut_times) - 1)]
    energies = [float(np.mean(d)) if d else 0.15 for d in seg_diffs]
    lums = [float(np.mean(l)) if l else 0.5 for l in seg_lums]
    return deconstruct_reference_shots(
        durations,
        motion_energies=energies,
        luminances=lums,
        profile_name=profile_name,
        source_reference=str(video_path),
    )


def save_edit_profile(profile: EditRhythmProfile, store_dir: Path) -> Path:
    store_dir = Path(store_dir).resolve()
    store_dir.mkdir(parents=True, exist_ok=True)
    path = store_dir / f"{_safe_profile_name(profile.profile_name)}.json"
    path.write_text(json.dumps(profile.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def load_edit_profile(name_or_path: str, store_dir: Optional[Path] = None) -> EditRhythmProfile:
    p = Path(name_or_path).expanduser()
    if p.is_file():
        return EditRhythmProfile.model_validate_json(p.read_text(encoding="utf-8"))
    if store_dir is not None:
        cand = Path(store_dir).resolve() / f"{_safe_profile_name(name_or_path)}.json"
        if cand.is_file():
            return EditRhythmProfile.model_validate_json(cand.read_text(encoding="utf-8"))
    raise FileNotFoundError(f"EditRhythmProfile not found: {name_or_path}")


def list_edit_profiles(store_dir: Path) -> list[str]:
    store_dir = Path(store_dir).resolve()
    if not store_dir.is_dir():
        return []
    return sorted(p.stem for p in store_dir.glob("*.json"))


def apply_rhythm_profile_to_brief(
    profile: EditRhythmProfile,
    brief: CreativeBrief,
) -> CreativeBrief:
    """Adapt a CreativeBrief's beat duration shares and pacing curve to mirror a learned EditRhythmProfile."""
    if not brief.beats or not profile.duration_sequence_s:
        return brief

    n_beats = len(brief.beats)
    ref_durs = profile.duration_sequence_s
    # Resample reference duration pattern onto the brief's beats
    sampled_durs = [
        ref_durs[min(len(ref_durs) - 1, int(round(i * (len(ref_durs) - 1) / max(1, n_beats - 1))))]
        for i in range(n_beats)
    ]
    total = sum(sampled_durs) or 1.0
    updated_beats: list[NarrativeBeat] = []
    for beat, ref_d in zip(brief.beats, sampled_durs):
        share = max(0.05, min(0.85, round(ref_d / total, 4)))
        energy = (
            "peak" if ref_d <= 1.2 else ("release" if ref_d >= 3.2 else beat.desired_energy)
        )
        updated_beats.append(
            beat.model_copy(
                update={
                    "target_duration_share": share,
                    "desired_energy": energy,
                }
            )
        )
    norm_sum = sum(b.target_duration_share for b in updated_beats) or 1.0
    updated_beats = [
        b.model_copy(update={"target_duration_share": round(b.target_duration_share / norm_sum, 4)})
        for b in updated_beats
    ]
    pacing_map: dict[RhythmPatternLabel, Literal["accelerating", "wave", "contemplative", "punchy_short"]] = {
        "two_short_one_long": "wave",
        "ramp_out_release": "accelerating",
        "fast_montage": "punchy_short",
        "contemplative_slow": "contemplative",
        "balanced_wave": "wave",
    }
    return brief.model_copy(
        update={
            "pacing_curve": pacing_map.get(profile.detected_pattern, brief.pacing_curve),
            "beats": updated_beats,
            "rationale": (
                f"{brief.rationale} | Rhythm adapted from EditRhythmProfile '{profile.profile_name}' "
                f"(pattern={profile.detected_pattern}, median={profile.median_shot_duration_s}s)."
            ).strip(),
        }
    )
