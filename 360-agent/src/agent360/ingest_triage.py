"""Pre-Edit Dirty-Footage Triage Gate (`vidovo triage` / MCP `triage_footage`).

Deterministic single-pass asset inspection that grades footage (A / B / C / REJECT)
BEFORE spending VLM/planning/render budget:
- Black / blank frame segments
- Flash / flicker spikes
- Severe defocus / motion blur
- Overexposure & underexposure clipping
- SAR/DAR pixel aspect distortion
- Audio absence / silence / clipping risk
- Cross-file perceptual dHash duplicate NG detection
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import av
import numpy as np

INGEST_TRIAGE_SCHEMA = "vidovo.ingest-triage/1"

TriageGrade = Literal["A", "B", "C", "REJECT"]

SUPPORTED_MEDIA_SUFFIXES = frozenset({".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm", ".360", ".insv", ".osv"})


def _compute_dhash64(rgb: np.ndarray) -> int:
    """Compute a deterministic 64-bit difference hash (9x8 grayscale grid) in pure NumPy."""
    h, w = rgb.shape[:2]
    ys = np.linspace(0, max(0, h - 1), 8).astype(int)
    xs = np.linspace(0, max(0, w - 1), 9).astype(int)
    patch = rgb[np.ix_(ys, xs)].astype(np.float32)
    gray = 0.2126 * patch[..., 0] + 0.7152 * patch[..., 1] + 0.0722 * patch[..., 2]
    diff = gray[:, 1:] > gray[:, :-1]
    bits = 0
    for val in diff.reshape(-1):
        bits = (bits << 1) | (1 if bool(val) else 0)
    return bits


def _hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _inspect_audio_health(media_path: Path, max_seconds: float = 45.0) -> dict[str, Any]:
    try:
        with av.open(str(media_path)) as container:
            if not container.streams.audio:
                return {"has_audio": False, "status": "NO_AUDIO", "rms_db": None, "peak_linear": 0.0, "clipping_ratio": 0.0}
            stream = container.streams.audio[0]
            sr = int(stream.rate or 16000)
            resampler = av.AudioResampler(format="flt", layout="mono", rate=sr)
            max_samples = int(max_seconds * sr)
            chunks: list[np.ndarray] = []
            collected = 0
            for frame in container.decode(stream):
                for out in resampler.resample(frame):
                    arr = out.to_ndarray().reshape(-1).astype(np.float32)
                    chunks.append(arr)
                    collected += len(arr)
                    if collected >= max_samples:
                        break
                if collected >= max_samples:
                    break
            if not chunks:
                return {"has_audio": True, "status": "SILENT", "rms_db": -96.0, "peak_linear": 0.0, "clipping_ratio": 0.0}
            wave = np.concatenate(chunks)
            rms = float(np.sqrt(np.mean(wave * wave)))
            rms_db = round(20.0 * math.log10(max(rms, 1e-6)), 2)
            peak = round(float(np.max(np.abs(wave))), 4)
            clip_ratio = round(float(np.mean(np.abs(wave) >= 0.96)), 5)
            if rms_db < -48.0:
                status = "SILENT"
            elif clip_ratio >= 0.005 or peak >= 0.985:
                status = "CLIPPING"
            else:
                status = "OK"
            return {
                "has_audio": True,
                "status": status,
                "rms_db": rms_db,
                "peak_linear": peak,
                "clipping_ratio": clip_ratio,
            }
    except Exception as exc:  # noqa: BLE001
        return {"has_audio": False, "status": "ERROR", "error": str(exc), "rms_db": None, "peak_linear": 0.0, "clipping_ratio": 0.0}


def triage_single_asset(media_path: Path, *, max_samples: int = 16) -> dict[str, Any]:
    """Run single-pass visual + container + audio triage on one media file."""
    path = Path(media_path).expanduser().resolve()
    defects: list[str] = []
    recommendations: list[str] = []
    bad_segments_ns: list[dict[str, Any]] = []
    dhash64: Optional[int] = None

    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                return {
                    "path": str(path),
                    "filename": path.name,
                    "grade": "REJECT",
                    "defects": ["no_video_stream"],
                    "recommendations": ["reject"],
                    "bad_segments_ns": [],
                    "audio": _inspect_audio_health(path),
                }
            vstream = container.streams.video[0]
            width = int(vstream.width or 0)
            height = int(vstream.height or 0)
            fps = float(vstream.average_rate or 25.0)
            duration_s = float(container.duration) / float(av.time_base) if container.duration else 0.0
            sar = vstream.sample_aspect_ratio
            sar_ratio = float(sar.numerator / sar.denominator) if (sar and sar.denominator) else 1.0
            if abs(sar_ratio - 1.0) > 0.12:
                defects.append("pixel_aspect_distortion")
                recommendations.append("normalize_sar")

            total_frames = int(vstream.frames or 0)
            step = max(1, total_frames // max(1, max_samples)) if total_frames >= max_samples else 1
            lumas: list[float] = []
            sharps: list[float] = []
            overs: list[float] = []
            unders: list[float] = []
            times_ns: list[int] = []
            black_flags: list[bool] = []
            mid_rgb: Optional[np.ndarray] = None

            sampled_rgbs: list[tuple[int, np.ndarray]] = []
            for idx, frame in enumerate(container.decode(vstream)):
                if idx % step != 0:
                    continue
                t_s = float(frame.time) if frame.time is not None else float(idx) / max(1.0, fps)
                t_ns = max(0, int(round(t_s * 1_000_000_000)))
                rgb = frame.reformat(width=min(320, max(32, width or 320)), height=min(180, max(18, height or 180)), format="rgb24").to_ndarray()
                sampled_rgbs.append((t_ns, rgb))
                if len(sampled_rgbs) >= max_samples:
                    break

            if not sampled_rgbs:
                return {
                    "path": str(path),
                    "filename": path.name,
                    "grade": "REJECT",
                    "defects": ["unreadable_frames"],
                    "recommendations": ["reject"],
                    "bad_segments_ns": [],
                    "audio": _inspect_audio_health(path),
                }

            mid_rgb = sampled_rgbs[len(sampled_rgbs) // 2][1]
            dhash64 = _compute_dhash64(mid_rgb)

            for t_ns, rgb in sampled_rgbs:
                arr = rgb.astype(np.float32)
                luma = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) * (100.0 / 255.0)
                m_ire = float(np.mean(luma))
                max_ire = float(np.max(luma))
                is_black = m_ire < 2.0 and max_ire < 6.0
                over_r = float(np.mean(luma >= 98.0))
                under_r = float(np.mean(luma <= 2.0))
                lap = (
                    -4.0 * luma[1:-1, 1:-1]
                    + luma[:-2, 1:-1]
                    + luma[2:, 1:-1]
                    + luma[1:-1, :-2]
                    + luma[1:-1, 2:]
                )
                sharp = float(np.var(lap))
                times_ns.append(t_ns)
                lumas.append(m_ire)
                sharps.append(sharp)
                overs.append(over_r)
                unders.append(under_r)
                black_flags.append(is_black)
                if is_black:
                    bad_segments_ns.append({"reason": "black_frame", "time_ns": t_ns})

            n = len(lumas)
            black_ratio = sum(1 for b in black_flags if b) / n
            mean_sharp = sum(sharps) / n
            mean_over = sum(overs) / n
            mean_under = sum(unders) / n
            flicker_count = 0
            for i in range(1, n - 1):
                if abs(lumas[i] - lumas[i - 1]) > 42.0 and abs(lumas[i] - lumas[i + 1]) > 42.0:
                    flicker_count += 1
                    bad_segments_ns.append({"reason": "flicker_spike", "time_ns": times_ns[i]})

            if black_ratio >= 0.75:
                defects.append("mostly_black_footage")
                recommendations.append("reject")
            elif black_ratio > 0.0:
                defects.append("contains_black_frames")
                recommendations.append("trim_bad_segments")
            if flicker_count > 0:
                defects.append("flicker_detected")
                recommendations.append("trim_bad_segments")
            if mean_sharp < 1.2 and black_ratio < 0.75:
                defects.append("severe_blur_or_defocus")
                recommendations.append("reject")
            elif mean_sharp < 5.0 and black_ratio < 0.75:
                defects.append("soft_focus")
            if mean_over > 0.45:
                defects.append("overexposed")
                recommendations.append("exposure_compensate")
            if mean_under > 0.75 and black_ratio < 0.75:
                defects.append("underexposed")
                recommendations.append("exposure_compensate")
    except Exception as exc:  # noqa: BLE001
        return {
            "path": str(path),
            "filename": path.name,
            "grade": "REJECT",
            "defects": ["corrupt_container", str(exc)],
            "recommendations": ["reject"],
            "bad_segments_ns": [],
            "audio": {"has_audio": False, "status": "ERROR"},
        }

    audio = _inspect_audio_health(path)
    if audio["status"] == "CLIPPING":
        defects.append("audio_clipping")
        recommendations.append("denoise_and_limit_audio")
    elif audio["status"] in ("NO_AUDIO", "SILENT"):
        defects.append("audio_silent_or_missing")
        recommendations.append("add_bgm_bed")

    if "mostly_black_footage" in defects or "severe_blur_or_defocus" in defects:
        grade: TriageGrade = "REJECT"
    elif any(d in defects for d in ("overexposed", "underexposed", "pixel_aspect_distortion", "flicker_detected")):
        grade = "C"
    elif any(d in defects for d in ("contains_black_frames", "soft_focus", "audio_clipping")):
        grade = "B"
    else:
        grade = "A"
        recommendations.append("keep")

    return {
        "path": str(path),
        "filename": path.name,
        "width": width,
        "height": height,
        "duration_s": round(duration_s, 3),
        "sar_ratio": round(sar_ratio, 4),
        "mean_luma_ire": round(sum(lumas) / max(1, len(lumas)), 2),
        "mean_sharpness_var": round(mean_sharp, 2),
        "black_frame_ratio": round(black_ratio, 4),
        "overexposed_ratio": round(mean_over, 4),
        "underexposed_ratio": round(mean_under, 4),
        "dhash64": f"{dhash64:016x}" if dhash64 is not None else None,
        "audio": audio,
        "grade": grade,
        "defects": defects,
        "recommendations": list(dict.fromkeys(recommendations)),
        "bad_segments_ns": bad_segments_ns,
    }


def triage_footage(
    source: str | Path,
    *,
    duplicate_hamming_threshold: int = 6,
    max_samples_per_file: int = 16,
) -> dict[str, Any]:
    """Triage a single media file or directory of clips, flagging dirty footage and duplicate NGs."""
    target = Path(source).expanduser().resolve()
    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = sorted(
            p for p in target.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_MEDIA_SUFFIXES
        )
    else:
        raise FileNotFoundError(f"source path not found: {target}")

    assets = [triage_single_asset(f, max_samples=max_samples_per_file) for f in files]

    # Cross-file perceptual duplicate NG detection (keep sharper / higher-grade take).
    grade_rank = {"A": 3, "B": 2, "C": 1, "REJECT": 0}
    duplicate_groups: list[dict[str, Any]] = []
    seen_dup: set[int] = set()
    for i in range(len(assets)):
        if i in seen_dup or not assets[i].get("dhash64"):
            continue
        hi = int(assets[i]["dhash64"], 16)
        group = [i]
        for j in range(i + 1, len(assets)):
            if j in seen_dup or not assets[j].get("dhash64"):
                continue
            hj = int(assets[j]["dhash64"], 16)
            if _hamming_distance(hi, hj) <= duplicate_hamming_threshold:
                group.append(j)
        if len(group) > 1:
            group.sort(
                key=lambda idx: (
                    grade_rank.get(assets[idx]["grade"], 0),
                    float(assets[idx].get("mean_sharpness_var", 0.0)),
                ),
                reverse=True,
            )
            keeper = group[0]
            dropped = group[1:]
            for idx in dropped:
                seen_dup.add(idx)
                assets[idx]["defects"].append("duplicate_ng_take")
                assets[idx]["duplicate_of"] = assets[keeper]["filename"]
                if "reject_duplicate" not in assets[idx]["recommendations"]:
                    assets[idx]["recommendations"].append("reject_duplicate")
                if assets[idx]["grade"] in ("A", "B"):
                    assets[idx]["grade"] = "C"
            duplicate_groups.append(
                {
                    "kept": assets[keeper]["filename"],
                    "duplicates": [assets[idx]["filename"] for idx in dropped],
                }
            )

    counts = {"A": 0, "B": 0, "C": 0, "REJECT": 0}
    for a in assets:
        counts[a["grade"]] = counts.get(a["grade"], 0) + 1

    return {
        "schema": INGEST_TRIAGE_SCHEMA,
        "source": str(target),
        "total_assets": len(assets),
        "grade_counts": counts,
        "duplicate_groups": duplicate_groups,
        "usable_paths": [a["path"] for a in assets if a["grade"] != "REJECT" and "duplicate_ng_take" not in a["defects"]],
        "rejected_paths": [a["path"] for a in assets if a["grade"] == "REJECT" or "duplicate_ng_take" in a["defects"]],
        "assets": assets,
    }
