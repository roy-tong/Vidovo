"""Native SRT subtitles, speech cleanup markers, UEP subtitle track wiring, and Top-3 cover frame extraction."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Optional, Sequence

import av
import numpy as np
from PIL import Image

COVER_CANDIDATES_SCHEMA = "vidovo.cover-candidates/1"
SPEECH_CLEANUP_SCHEMA = "vidovo.speech-cleanup/1"

_FILLER_TOKENS = frozenset(
    {
        "嗯",
        "啊",
        "呃",
        "额",
        "那个",
        "就是",
        "然后",
        "对吧",
        "um",
        "uh",
        "erm",
        "hmm",
        "like",
        "you know",
    }
)


def _format_srt_ts(ns: int) -> str:
    ms_total = max(0, int(round(ns / 1_000_000)))
    hours = ms_total // 3_600_000
    ms_total %= 3_600_000
    minutes = ms_total // 60_000
    ms_total %= 60_000
    seconds = ms_total // 1_000
    millis = ms_total % 1_000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _utterance_fields(item: Any) -> tuple[int, int, str, str]:
    if isinstance(item, dict):
        return (
            int(item.get("start_ns", 0)),
            int(item.get("end_ns", 0)),
            str(item.get("text", "")).strip(),
            str(item.get("speaker_id", "speaker_0")),
        )
    return (
        int(getattr(item, "start_ns", 0)),
        int(getattr(item, "end_ns", 0)),
        str(getattr(item, "text", "")).strip(),
        str(getattr(item, "speaker_id", "speaker_0")),
    )


def write_srt_from_utterances(
    utterances: Sequence[Any],
    output_srt_path: str | Path,
    *,
    max_chars_per_line: int = 24,
) -> dict[str, Any]:
    """Write a standard UTF-8 .srt sidecar from timestamped utterances."""
    out = Path(output_srt_path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    blocks: list[str] = []
    cue_count = 0
    for item in utterances:
        start_ns, end_ns, text, _speaker = _utterance_fields(item)
        if not text or end_ns <= start_ns or text.startswith("[") and text.endswith("_not_installed]"):
            continue
        cue_count += 1
        wrapped = text
        if len(text) > max_chars_per_line and "\n" not in text:
            mid = len(text) // 2
            wrapped = text[:mid].strip() + "\n" + text[mid:].strip()
        blocks.append(f"{cue_count}\n{_format_srt_ts(start_ns)} --> {_format_srt_ts(end_ns)}\n{wrapped}\n")
    out.write_text("\n".join(blocks), encoding="utf-8")
    return {
        "srt_path": str(out),
        "cue_count": cue_count,
        "status": "WRITTEN" if cue_count > 0 else "EMPTY",
    }


def detect_speech_cleanup_candidates(
    utterances: Sequence[Any],
    *,
    long_pause_s: float = 0.85,
) -> dict[str, Any]:
    """Identify filler words, long silence pauses, and repeated false-start takes for transcript-driven cleanup."""
    items = [_utterance_fields(u) for u in utterances]
    items.sort(key=lambda x: x[0])

    filler_segments: list[dict[str, Any]] = []
    pause_segments: list[dict[str, Any]] = []
    false_starts: list[dict[str, Any]] = []

    prev_end: Optional[int] = None
    prev_norm: str = ""
    prev_range: Optional[tuple[int, int]] = None

    for start_ns, end_ns, text, speaker in items:
        if prev_end is not None and (start_ns - prev_end) >= int(long_pause_s * 1e9):
            pause_segments.append(
                {
                    "kind": "long_pause",
                    "start_ns": prev_end,
                    "end_ns": start_ns,
                    "duration_s": round((start_ns - prev_end) / 1e9, 3),
                }
            )
        norm = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text.lower()).strip()
        tokens = norm.split()
        if norm in _FILLER_TOKENS or (tokens and all(t in _FILLER_TOKENS for t in tokens)):
            filler_segments.append(
                {
                    "kind": "filler",
                    "start_ns": start_ns,
                    "end_ns": end_ns,
                    "text": text,
                    "speaker_id": speaker,
                }
            )
        elif prev_norm and norm and len(prev_norm) >= 4:
            # Adjacent repeated prefix indicates a false start / NG retake
            prefix_len = min(len(prev_norm), len(norm))
            shared = 0
            for c1, c2 in zip(prev_norm, norm):
                if c1 == c2:
                    shared += 1
                else:
                    break
            if shared >= max(4, int(0.65 * prefix_len)) and prev_range is not None:
                false_starts.append(
                    {
                        "kind": "false_start_retake",
                        "drop_start_ns": prev_range[0],
                        "drop_end_ns": prev_range[1],
                        "superseded_by_start_ns": start_ns,
                        "dropped_text": prev_norm,
                        "kept_text": norm,
                    }
                )
        prev_end = max(prev_end or 0, end_ns)
        prev_norm = norm
        prev_range = (start_ns, end_ns)

    return {
        "schema": SPEECH_CLEANUP_SCHEMA,
        "utterance_count": len(items),
        "filler_segments": filler_segments,
        "pause_segments": pause_segments,
        "false_starts": false_starts,
        "total_removable_segments": len(filler_segments) + len(pause_segments) + len(false_starts),
    }


def build_uep_subtitle_track(utterances: Sequence[Any], *, safe_bottom_margin_pct: float = 15.0) -> dict[str, Any]:
    """Build a canonical UEP subtitle track structure ready for CapCut/Premiere/Resolve interchange."""
    cues: list[dict[str, Any]] = []
    for idx, item in enumerate(utterances):
        start_ns, end_ns, text, speaker = _utterance_fields(item)
        if not text or end_ns <= start_ns or (text.startswith("[") and text.endswith("_not_installed]")):
            continue
        cues.append(
            {
                "cue_id": f"sub_{idx + 1:04d}",
                "start_ns": start_ns,
                "end_ns": end_ns,
                "text": text,
                "speaker_id": speaker,
                "safe_zone": {"bottom_margin_pct": safe_bottom_margin_pct, "align": "bottom_center"},
            }
        )
    return {
        "kind": "subtitle",
        "name": "Vidovo Subtitles",
        "cues": cues,
    }


def _crop_to_aspect(img: Image.Image, aspect: str) -> Image.Image:
    w, h = img.size
    if aspect == "9:16":
        target_ar = 9.0 / 16.0
    elif aspect == "1:1":
        target_ar = 1.0
    else:
        target_ar = 16.0 / 9.0
    cur_ar = w / max(1, h)
    if abs(cur_ar - target_ar) < 0.03:
        return img
    if cur_ar > target_ar:
        new_w = max(2, int(round(h * target_ar)))
        left = (w - new_w) // 2
        return img.crop((left, 0, left + new_w, h))
    new_h = max(2, int(round(w / target_ar)))
    top = (h - new_h) // 2
    return img.crop((0, top, w, top + new_h))


def extract_cover_candidates(
    video_path: str | Path,
    output_dir: str | Path,
    *,
    top_k: int = 3,
    aspect_ratios: Sequence[str] = ("16:9", "9:16"),
    max_scan_frames: int = 24,
) -> dict[str, Any]:
    """Extract Top-K sharp, well-exposed, high-contrast cover frames from a rendered MP4."""
    src = Path(video_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"video file not found: {src}")
    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)

    scored: list[tuple[float, float, np.ndarray, dict[str, float]]] = []
    with av.open(str(src)) as container:
        if not container.streams.video:
            return {"schema": COVER_CANDIDATES_SCHEMA, "video_path": str(src), "covers": []}
        vstream = container.streams.video[0]
        total = int(vstream.frames or 0)
        fps = float(vstream.average_rate or 25.0)
        step = max(1, total // max(1, max_scan_frames)) if total >= max_scan_frames else 1
        for idx, frame in enumerate(container.decode(vstream)):
            if idx % step != 0:
                continue
            rgb = frame.to_ndarray(format="rgb24")
            t_s = float(frame.time) if frame.time is not None else float(idx) / max(1.0, fps)
            small = rgb[:: max(1, rgb.shape[0] // 180), :: max(1, rgb.shape[1] // 320)].astype(np.float32)
            luma = (0.2126 * small[..., 0] + 0.7152 * small[..., 1] + 0.0722 * small[..., 2]) * (100.0 / 255.0)
            mean_ire = float(np.mean(luma))
            if mean_ire < 5.0 or mean_ire > 95.0:
                continue
            lap = (
                -4.0 * luma[1:-1, 1:-1]
                + luma[:-2, 1:-1]
                + luma[2:, 1:-1]
                + luma[1:-1, :-2]
                + luma[1:-1, 2:]
            )
            sharp = float(np.var(lap))
            contrast = float(np.std(luma))
            over_r = float(np.mean(luma >= 98.0))
            under_r = float(np.mean(luma <= 2.0))
            exposure_fit = max(0.0, 1.0 - abs(mean_ire - 54.0) / 50.0)
            score = (
                min(45.0, math.log1p(max(0.0, sharp)) * 9.0)
                + min(25.0, contrast * 0.9)
                + 25.0 * exposure_fit
                - 30.0 * over_r
                - 30.0 * under_r
            )
            scored.append(
                (
                    round(score, 2),
                    round(t_s, 3),
                    rgb,
                    {
                        "mean_luma_ire": round(mean_ire, 2),
                        "sharpness_var": round(sharp, 2),
                        "contrast_ire": round(contrast, 2),
                    },
                )
            )
            if len(scored) >= max_scan_frames:
                break

    scored.sort(key=lambda item: item[0], reverse=True)
    # Pick top-K temporally separated frames (>= 0.4s apart when possible)
    picked: list[tuple[float, float, np.ndarray, dict[str, float]]] = []
    for cand in scored:
        if len(picked) >= top_k:
            break
        if all(abs(cand[1] - p[1]) >= 0.4 for p in picked):
            picked.append(cand)
    if len(picked) < top_k:
        for cand in scored:
            if len(picked) >= top_k:
                break
            if cand not in picked:
                picked.append(cand)

    covers: list[dict[str, Any]] = []
    for rank, (score, t_s, rgb, metrics) in enumerate(picked, start=1):
        base_img = Image.fromarray(rgb)
        files: dict[str, str] = {}
        for ar in aspect_ratios:
            cropped = _crop_to_aspect(base_img, ar)
            ar_tag = ar.replace(":", "x")
            fp = out / f"cover_{rank:02d}_{ar_tag}.jpg"
            cropped.save(fp, format="JPEG", quality=92)
            files[ar] = str(fp)
        covers.append(
            {
                "rank": rank,
                "score": score,
                "time_seconds": t_s,
                "files": files,
                "metrics": metrics,
            }
        )

    return {
        "schema": COVER_CANDIDATES_SCHEMA,
        "video_path": str(src),
        "cover_count": len(covers),
        "covers": covers,
    }
