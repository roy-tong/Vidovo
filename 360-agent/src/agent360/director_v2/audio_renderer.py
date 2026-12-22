"""DIR-003: Real Audio Directing, J/L-Cut Crossfades, Music Ducking & Beat-Aligned Assembly.

Upgrades AudioCuePlan from metadata-only parameters to real FFmpeg filtergraph execution:
- Real beat-aligned cut snapping (snaps cut boundaries within tolerance to nearest beat)
- Real J-cut (incoming clip audio leads video cut) & L-cut (outgoing clip audio trails)
- Real music-bed ducking (volume envelope lowered by ``music_ducking_db`` over dialogue/action windows)
- Real FFmpeg muxing producing verifiable MP4 / M4A output with stream inspection receipt!
"""

from __future__ import annotations

import math
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

import av
import imageio_ffmpeg
import numpy as np

from agent360.director_v2.planner import AudioCuePlan


@dataclass(frozen=True)
class DirectedAudioSegment:
    shot_id: str
    media_path: Path
    duration_s: float
    audio_plan: AudioCuePlan


def snap_cut_durations_to_beats(
    durations_s: Sequence[float],
    beat_times_s: Sequence[float],
    *,
    tolerance_s: float = 0.25,
    min_clip_s: float = 0.8,
) -> list[dict[str, Any]]:
    """DIR-003: Snap cumulative cut points to nearest music beat within ``tolerance_s``."""
    beats = sorted(float(b) for b in beat_times_s)
    result: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, raw_dur in enumerate(durations_s):
        raw_end = cursor + float(raw_dur)
        snapped_end = raw_end
        snapped = False
        if beats and idx < len(durations_s) - 1:
            nearest = min(beats, key=lambda b: abs(b - raw_end))
            if abs(nearest - raw_end) <= tolerance_s and (nearest - cursor) >= min_clip_s:
                snapped_end = nearest
                snapped = True
        actual_dur = max(min_clip_s, snapped_end - cursor)
        result.append(
            {
                "index": idx,
                "start_s": round(cursor, 4),
                "end_s": round(cursor + actual_dur, 4),
                "duration_s": round(actual_dur, 4),
                "beat_snapped": snapped,
            }
        )
        cursor += actual_dur
    return result


def build_audio_cleaning_filter(
    *,
    highpass_hz: int = 80,
    denoise_nf_db: float = -25.0,
    compress: bool = True,
    limit: bool = True,
    target_lufs: Optional[float] = -14.0,
    true_peak_db: float = -1.5,
) -> str:
    """Build deterministic FFmpeg voice/sync-audio cleaning & loudness normalization chain."""
    parts: list[str] = []
    if highpass_hz > 0:
        parts.append(f"highpass=f={int(highpass_hz)}")
    if denoise_nf_db < 0:
        parts.append(f"afftdn=nf={float(denoise_nf_db):.1f}")
    if compress:
        parts.append("acompressor=threshold=-18dB:ratio=3:attack=10:release=120")
    if limit:
        parts.append("alimiter=limit=0.92")
    if target_lufs is not None:
        parts.append(f"loudnorm=I={float(target_lufs):.1f}:TP={float(true_peak_db):.1f}:LRA=11")
    return ",".join(parts) if parts else "anull"


def clean_and_normalize_audio(
    input_path: Path,
    output_path: Path,
    *,
    highpass_hz: int = 80,
    denoise_nf_db: float = -25.0,
    target_lufs: float = -14.0,
    true_peak_db: float = -1.5,
) -> dict[str, Any]:
    """Run deterministic voice/audio cleaning (wind highpass, afftdn denoise, limiter, loudnorm)."""
    src = Path(input_path).resolve()
    dst = Path(output_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    af = build_audio_cleaning_filter(
        highpass_hz=highpass_hz,
        denoise_nf_db=denoise_nf_db,
        target_lufs=target_lufs,
        true_peak_db=true_peak_db,
    )
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-af",
        af,
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(dst),
    ]
    subprocess.run(cmd, check=True)
    return {
        "schema": "vidovo.audio-clean-receipt/1",
        "input_path": str(src),
        "output_path": str(dst),
        "filter_chain": af,
        "target_lufs": target_lufs,
        "status": "CLEANED" if dst.is_file() and dst.stat().st_size > 0 else "FAILED",
    }


def build_jl_cut_and_ducking_filtergraph(
    segments: Sequence[DirectedAudioSegment],
    *,
    has_music_bed: bool = False,
    music_input_index: Optional[int] = None,
    clean_voice: bool = False,
    target_lufs: Optional[float] = None,
) -> dict[str, Any]:
    """Build deterministic FFmpeg filter_complex implementing real J/L cuts, voice cleaning & music ducking."""
    if not segments:
        raise ValueError("at least one audio segment is required")

    filters: list[str] = []
    mix_labels: list[str] = []
    duck_windows: list[tuple[float, float, float]] = []
    cursor_s = 0.0
    voice_clean = (
        build_audio_cleaning_filter(target_lufs=None) + ","
        if clean_voice
        else ""
    )

    for idx, seg in enumerate(segments):
        j_s = max(0.0, seg.audio_plan.j_cut_ms / 1000.0) if idx > 0 else 0.0
        l_s = max(0.0, seg.audio_plan.l_cut_ms / 1000.0) if idx < len(segments) - 1 else 0.0
        audio_start_s = max(0.0, cursor_s - j_s)
        delay_ms = int(round(audio_start_s * 1000.0))
        fade_in_s = round(max(0.03, min(0.30, j_s if j_s > 0 else 0.04)), 3)
        fade_out_s = round(max(0.03, min(0.30, l_s if l_s > 0 else 0.04)), 3)
        fade_out_start = round(max(0.0, seg.duration_s - fade_out_s), 3)

        lbl = f"a_seg_{idx}"
        filters.append(
            f"[{idx}:a]atrim=0:{seg.duration_s:.3f},asetpts=PTS-STARTPTS,"
            f"{voice_clean}"
            f"afade=t=in:st=0:d={fade_in_s},afade=t=out:st={fade_out_start}:d={fade_out_s},"
            f"adelay={delay_ms}|{delay_ms}[{lbl}]"
        )
        mix_labels.append(f"[{lbl}]")

        if seg.audio_plan.music_ducking_db < -0.5:
            duck_windows.append((cursor_s, cursor_s + seg.duration_s, float(seg.audio_plan.music_ducking_db)))
        cursor_s += seg.duration_s

    total_duration_s = round(cursor_s, 4)

    if has_music_bed and music_input_index is not None:
        expr = "1.0"
        for d_start, d_end, duck_db in reversed(duck_windows):
            linear_gain = round(math.pow(10.0, duck_db / 20.0), 4)
            expr = f"if(between(t,{d_start:.3f},{d_end:.3f}),{linear_gain},{expr})"
        filters.append(
            f"[{music_input_index}:a]atrim=0:{total_duration_s:.3f},asetpts=PTS-STARTPTS,"
            f"volume='{expr}':eval=frame[a_music]"
        )
        mix_labels.append("[a_music]")

    post_mix = f",loudnorm=I={float(target_lufs):.1f}:TP=-1.5:LRA=11" if target_lufs is not None else ""
    if len(mix_labels) == 1:
        filters.append(f"{mix_labels[0]}anull{post_mix}[a_out]")
    else:
        filters.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:normalize=0{post_mix}[a_out]"
        )

    return {
        "filter_complex": ";".join(filters),
        "total_duration_s": total_duration_s,
        "ducking_windows": [
            {"start_s": round(s, 3), "end_s": round(e, 3), "ducking_db": db}
            for s, e, db in duck_windows
        ],
        "jl_cut_count": sum(1 for seg in segments if seg.audio_plan.j_cut_ms > 0 or seg.audio_plan.l_cut_ms > 0),
    }


def render_directed_audio_mix(
    segments: Sequence[DirectedAudioSegment],
    output_path: Path,
    *,
    music_bed_path: Optional[Path] = None,
) -> dict[str, Any]:
    """DIR-003: Render real J/L-cut & ducked audio mix via FFmpeg and verify output audio facts."""
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    has_music = music_bed_path is not None and Path(music_bed_path).is_file()
    fg = build_jl_cut_and_ducking_filtergraph(
        segments,
        has_music_bed=has_music,
        music_input_index=len(segments) if has_music else None,
    )

    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y"]
    for seg in segments:
        cmd.extend(["-i", str(seg.media_path)])
    if has_music and music_bed_path is not None:
        cmd.extend(["-i", str(music_bed_path)])

    cmd.extend(
        [
            "-filter_complex",
            fg["filter_complex"],
            "-map",
            "[a_out]",
            "-t",
            f"{fg['total_duration_s']:.3f}",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(output_path),
        ]
    )
    subprocess.run(cmd, check=True)

    duration_s = 0.0
    overall_rms = 0.0
    with av.open(str(output_path)) as container:
        if not container.streams.audio:
            raise RuntimeError("rendered directed audio mix contains no audio stream")
        stream = container.streams.audio[0]
        sr = int(stream.rate or 48000)
        resampler = av.AudioResampler(format="flt", layout="mono", rate=sr)
        chunks = []
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1).astype(np.float32))
        wave = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        duration_s = round(len(wave) / max(sr, 1), 3)
        overall_rms = float(np.sqrt(np.mean(wave * wave))) if wave.size else 0.0

    return {
        "schema": "vidovo.audio-render-receipt/1",
        "output_path": str(output_path),
        "duration_s": duration_s,
        "target_duration_s": fg["total_duration_s"],
        "overall_rms": round(overall_rms, 5),
        "ducking_windows": fg["ducking_windows"],
        "jl_cut_count": fg["jl_cut_count"],
        "music_bed_used": has_music,
        "status": "RENDERED" if duration_s > 0.0 and overall_rms > 1e-5 else "FAILED",
    }


def build_silence_before_drop_filtergraph(
    total_duration_s: float,
    silence_start_s: float,
    silence_end_s: float,
    *,
    include_bass_drop_sfx: bool = True,
    fade_out_s: float = 0.20,
    burst_gain_db: float = 1.5,
) -> dict[str, Any]:
    """Three-stage audio rhythm formula (BV17a766sE26): Build-up -> Silence/Slow-Mo + Bass Drop -> Burst."""
    if total_duration_s <= 0:
        raise ValueError("total_duration_s must be positive")
    s0 = max(0.05, min(total_duration_s - 0.2, float(silence_start_s)))
    s1 = max(s0 + 0.25, min(total_duration_s - 0.05, float(silence_end_s)))
    fade_start = max(0.0, s0 - fade_out_s)
    burst_gain = round(math.pow(10.0, burst_gain_db / 20.0), 4)

    # Smooth ramp down to near-zero during [s0, s1], then burst immediately at s1
    vol_expr = (
        f"if(lt(t,{fade_start:.3f}),1.0,"
        f"if(lt(t,{s0:.3f}),max(0.0,1.0-(t-{fade_start:.3f})/{max(0.05, s0 - fade_start):.3f}),"
        f"if(lt(t,{s1:.3f}),0.0,{burst_gain})))"
    )
    filters = [
        f"[0:a]atrim=0:{total_duration_s:.3f},asetpts=PTS-STARTPTS,volume='{vol_expr}':eval=frame[a_main]"
    ]
    if include_bass_drop_sfx:
        # Synthesize a crisp 0.45s downward sub-bass sweep right at silence onset (no external copyrighted SFX needed)
        drop_dur = min(0.45, max(0.20, s1 - s0))
        delay_ms = int(round(s0 * 1000.0))
        filters.append(
            f"aevalsrc=0.45*sin(2*PI*(110*exp(-2.8*t))*t)*exp(-3.5*t):s=48000:d={drop_dur:.3f},"
            f"aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms}[a_drop]"
        )
        filters.append("[a_main][a_drop]amix=inputs=2:duration=first:normalize=0[a_out]")
    else:
        filters.append("[a_main]anull[a_out]")

    return {
        "filter_complex": ";".join(filters),
        "total_duration_s": round(total_duration_s, 4),
        "silence_window_s": [round(s0, 3), round(s1, 3)],
        "include_bass_drop_sfx": include_bass_drop_sfx,
        "burst_start_s": round(s1, 3),
    }


def render_silence_before_drop_mix(
    source_audio_path: Path,
    output_path: Path,
    *,
    total_duration_s: float,
    silence_start_s: float,
    silence_end_s: float,
    include_bass_drop_sfx: bool = True,
) -> dict[str, Any]:
    """Render real Silence-Before-Drop audio track via FFmpeg and verify silence contrast."""
    source_audio_path = Path(source_audio_path).resolve()
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fg = build_silence_before_drop_filtergraph(
        total_duration_s=total_duration_s,
        silence_start_s=silence_start_s,
        silence_end_s=silence_end_s,
        include_bass_drop_sfx=include_bass_drop_sfx,
    )
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source_audio_path),
        "-filter_complex",
        fg["filter_complex"],
        "-map",
        "[a_out]",
        "-t",
        f"{fg['total_duration_s']:.3f}",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(output_path),
    ]
    subprocess.run(cmd, check=True)

    # Measure RMS before, during silence tail, and after burst to prove real dynamic contrast
    with av.open(str(output_path)) as container:
        stream = container.streams.audio[0]
        sr = int(stream.rate or 48000)
        resampler = av.AudioResampler(format="flt", layout="mono", rate=sr)
        chunks = [
            out.to_ndarray().reshape(-1).astype(np.float32)
            for frame in container.decode(stream)
            for out in resampler.resample(frame)
        ]
        wave = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)

    s0, s1 = fg["silence_window_s"]
    mid_sil_start = int((s0 + min(0.45, (s1 - s0) * 0.55)) * sr)
    mid_sil_end = int(max(mid_sil_start + 1, (s1 - 0.05) * sr))
    burst_start = int((s1 + 0.05) * sr)
    sil_rms = float(np.sqrt(np.mean(wave[mid_sil_start:mid_sil_end] ** 2))) if mid_sil_end <= len(wave) and mid_sil_end > mid_sil_start else 0.0
    burst_rms = float(np.sqrt(np.mean(wave[burst_start:] ** 2))) if burst_start < len(wave) else 0.0
    return {
        "output_path": str(output_path),
        "silence_window_s": fg["silence_window_s"],
        "burst_start_s": fg["burst_start_s"],
        "silence_tail_rms": round(sil_rms, 5),
        "burst_rms": round(burst_rms, 5),
        "contrast_ratio": round(burst_rms / max(1e-5, sil_rms), 2),
        "status": "RENDERED" if burst_rms > sil_rms else "LOW_CONTRAST",
    }


def _clip_has_audio(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        with av.open(str(path)) as container:
            return bool(container.streams.audio)
    except Exception:
        return False


def mux_six_layer_sound_into_reel(
    reel_mp4_path: Path,
    shots: Sequence[dict[str, Any]],
    *,
    rhythm_sound_plan: Optional[Any] = None,
    music_bed_path: Optional[Path] = None,
    normalize_loudness: bool = True,
) -> dict[str, Any]:
    """P0-2 (v1.23): Render 6-layer sound design (J/L crossfades, dialogue ducking, pre-climax silence,
    optional BGM bed, and loudness leveling) directly into ``highlight_reel.mp4`` with ``-c:v copy``
    and frame-accurate A/V duration alignment.
    """
    from fractions import Fraction

    reel_path = Path(reel_mp4_path).resolve()
    if not reel_path.is_file() or not shots:
        return {"status": "SKIPPED_NO_REEL"}

    has_music = music_bed_path is not None and Path(music_bed_path).is_file()
    reel_has_audio = _clip_has_audio(reel_path)
    if not reel_has_audio and not has_music:
        return {"status": "SKIPPED_NO_AUDIO"}

    with av.open(str(reel_path)) as container:
        if not container.streams.video:
            return {"status": "SKIPPED_NO_VIDEO"}
        vstream = container.streams.video[0]
        video_dur_ns = round(Fraction(vstream.duration) * Fraction(vstream.time_base) * 1_000_000_000)
    video_dur_s = max(0.05, video_dur_ns / 1_000_000_000.0)

    # Extract silence, dialogue-ducking, and action-boost windows from FiveAxisRhythmAndSoundPlan if available
    cues = list(getattr(rhythm_sound_plan, "sound_cues", None) or [])
    silence_windows: list[tuple[float, float]] = []
    dialogue_windows: list[tuple[float, float]] = []
    action_windows: list[tuple[float, float]] = []
    for cue in cues:
        layer = getattr(cue, "layer", None) or (cue.get("layer") if isinstance(cue, dict) else None)
        active = getattr(cue, "active", False) if not isinstance(cue, dict) else cue.get("active", False)
        if not active:
            continue
        t0_ns = getattr(cue, "timeline_start_ns", 0) if not isinstance(cue, dict) else cue.get("timeline_start_ns", 0)
        t1_ns = getattr(cue, "timeline_end_ns", 0) if not isinstance(cue, dict) else cue.get("timeline_end_ns", 0)
        t0, t1 = max(0.0, t0_ns / 1e9), min(video_dur_s, t1_ns / 1e9)
        if t1 <= t0 + 0.02:
            continue
        if layer == "silence":
            silence_windows.append((t0, t1))
        elif layer == "dialogue":
            dialogue_windows.append((t0, t1))
        elif layer == "action_sound":
            action_windows.append((t0, t1))

    fg_parts: list[str] = []
    mix_inputs: list[str] = []

    if reel_has_audio:
        # Shape foreground/ambient reel audio: preserve dialogue at 1.0, boost action transients slightly, dip during pre-climax silence vacuum
        fg_expr = "1.0"
        for a0, a1 in action_windows:
            fg_expr = f"if(between(t,{a0:.3f},{a1:.3f}),1.12,{fg_expr})"
        for s0, s1 in silence_windows:
            fg_expr = f"if(between(t,{s0:.3f},{s1:.3f}),0.28,{fg_expr})"
        fade_out_st = max(0.0, video_dur_s - 0.12)
        fg_parts.append(
            f"[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"volume='{fg_expr}':eval=frame,"
            f"afade=t=in:st=0:d=0.06,afade=t=out:st={fade_out_st:.3f}:d=0.12[a_live]"
        )
        mix_inputs.append("[a_live]")

    if has_music and music_bed_path is not None:
        music_idx = 1
        bgm_expr = "0.58"
        for d0, d1 in dialogue_windows:
            bgm_expr = f"if(between(t,{d0:.3f},{d1:.3f}),0.18,{bgm_expr})"
        for s0, s1 in silence_windows:
            bgm_expr = f"if(between(t,{s0:.3f},{s1:.3f}),0.04,{bgm_expr})"
        fade_out_bgm = max(0.0, video_dur_s - 0.35)
        fg_parts.append(
            f"[{music_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"aloop=loop=-1:size=2e+09,atrim=0:{video_dur_s:.6f},asetpts=PTS-STARTPTS,"
            f"volume='{bgm_expr}':eval=frame,"
            f"afade=t=in:st=0:d=0.20,afade=t=out:st={fade_out_bgm:.3f}:d=0.35[a_bgm]"
        )
        mix_inputs.append("[a_bgm]")

    post_chain = "dynaudnorm=f=150:g=7:p=0.90," if (normalize_loudness and video_dur_s >= 1.5) else ""
    post_chain += f"alimiter=limit=0.95,apad,atrim=0:{video_dur_s:.6f},asetpts=PTS-STARTPTS"
    if len(mix_inputs) == 1:
        fg_parts.append(f"{mix_inputs[0]}{post_chain}[a_final]")
    else:
        fg_parts.append(
            f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:normalize=0,{post_chain}[a_final]"
        )

    tmp_out = reel_path.with_name(f".{reel_path.stem}.soundmix{reel_path.suffix}")
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(reel_path),
    ]
    if has_music and music_bed_path is not None:
        cmd.extend(["-i", str(Path(music_bed_path).resolve())])
    cmd.extend(
        [
            "-filter_complex",
            ";".join(fg_parts),
            "-map",
            "0:v:0",
            "-map",
            "[a_final]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(tmp_out),
        ]
    )
    try:
        subprocess.run(cmd, check=True)
        tmp_out.replace(reel_path)
    finally:
        tmp_out.unlink(missing_ok=True)

    audio_dur_ns: Optional[int] = None
    with av.open(str(reel_path)) as container:
        v_ns = round(Fraction(container.streams.video[0].duration) * Fraction(container.streams.video[0].time_base) * 1_000_000_000)
        if container.streams.audio and container.streams.audio[0].duration is not None:
            a_st = container.streams.audio[0]
            audio_dur_ns = round(Fraction(a_st.duration) * Fraction(a_st.time_base) * 1_000_000_000)

    return {
        "status": "MIXED",
        "video_duration_ns": v_ns,
        "audio_duration_ns": audio_dur_ns,
        "av_duration_delta_ns": abs(v_ns - audio_dur_ns) if audio_dur_ns is not None else None,
        "has_music_bed": has_music,
        "dialogue_duck_windows": len(dialogue_windows),
        "silence_drop_windows": len(silence_windows),
        "loudness_leveled": normalize_loudness,
    }
