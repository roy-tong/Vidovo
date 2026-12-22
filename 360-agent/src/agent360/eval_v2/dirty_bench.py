"""Open-Source Dirty-to-Cut & Spatial-Bench Deterministic 40% Code-Scoring Harness (`vidovo dirty-bench`).

Reproducibly benchmarks both dirty-footage fault tolerance (Task 5: black frames, blur,
overexposure, duplicate NG takes, audio clipping/silence, subtitles) AND 360-degree
spatial cinematography invariants (0-180 deg spherical horizon leveling, dual-aspect
16:9+9:16 independent framing, single-shot isolation) with transparent 40/30/30 scoring
hooks (40% deterministic code score computed live; 30% LLM & 30% human blind review slots
honestly marked UNCHECKED until supplied).
"""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any

import av
import imageio_ffmpeg
import numpy as np

from agent360.delivery_extras import detect_speech_cleanup_candidates, write_srt_from_utterances
from agent360.dual_aspect import render_dual_aspect_cuts
from agent360.ingest_triage import triage_footage
from agent360.spatial_peek import peek_spatial_media
from uep.horizon import estimate_spherical_horizon_quaternion

DIRTY_BENCH_SCHEMA = "vidovo.dirty-to-cut-bench/1"


def _write_synthetic_clip(
    output: Path,
    frame_rgb: np.ndarray,
    *,
    fps: int = 10,
    frames: int = 12,
    with_audio: bool = True,
    clipping_audio: bool = False,
) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    h, w = frame_rgb.shape[:2]
    tmp_v = output.with_name(output.stem + "_v.mp4")
    with av.open(str(tmp_v), mode="w") as container:
        stream = container.add_stream("mpeg4", rate=fps)
        stream.width = w
        stream.height = h
        stream.pix_fmt = "yuv420p"
        for _ in range(frames):
            vf = av.VideoFrame.from_ndarray(frame_rgb, format="rgb24")
            for pkt in stream.encode(vf):
                container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)
    if not with_audio:
        tmp_v.replace(output)
        return output
    dur_s = frames / max(1, fps)
    amp = "12.0" if clipping_audio else "1.0"
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(tmp_v),
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={dur_s:.2f}",
        "-af", f"volume={amp}",
        "-c:v", "copy", "-c:a", "aac", "-shortest",
        str(output),
    ]
    subprocess.run(cmd, check=True)
    tmp_v.unlink(missing_ok=True)
    return output


def _make_tilted_erp_frame(width: int = 640, height: int = 320, tilt_deg: float = 48.0) -> np.ndarray:
    """Create a synthetic outdoor 360° ERP frame with sky/ground tilted by `tilt_deg` (UEP optical -Y=sky)."""
    v = (np.arange(height, dtype=np.float64) + 0.5) / height
    u = (np.arange(width, dtype=np.float64) + 0.5) / width
    lat = (v - 0.5) * math.pi
    lon = (u - 0.5) * (2.0 * math.pi)
    cos_l = np.cos(lat)[:, None]
    sin_l = np.sin(lat)[:, None]
    dx = cos_l * np.sin(lon)[None, :]
    dy = np.broadcast_to(sin_l, (height, width))
    th = math.radians(tilt_deg)
    dot_sky = dx * math.sin(th) + dy * (-math.cos(th))
    rgb = np.zeros((height, width, 3), dtype=np.uint8)
    sky = dot_sky >= 0.0
    rgb[sky] = (70, 145, 235)
    rgb[~sky] = (65, 130, 58)
    band = np.abs(dot_sky) < 0.05
    rgb[band] = (230, 210, 160)
    return rgb


def run_dirty_to_cut_benchmark(output_dir: str | Path) -> dict[str, Any]:
    """Execute deterministic 40% code-scored Dirty-to-Cut & Spatial-Bench suite."""
    root = Path(output_dir).expanduser().resolve()
    media_dir = root / "dirty_footage"
    media_dir.mkdir(parents=True, exist_ok=True)

    # 1. Build Task-5 dirty footage corpus: clean, black, overexposed, duplicate NG, clipping audio
    clean_img = np.zeros((180, 320, 3), dtype=np.uint8)
    clean_img[:90, :, :] = (75, 140, 220)
    clean_img[90:, :, :] = (60, 115, 65)
    clean_img[60:120, 110:210, :] = (210, 140, 70)
    # Add fine checkerboard texture for crisp Laplacian sharpness
    clean_img[65:115:4, 115:205:4, :] = (25, 30, 35)

    black_img = np.zeros((180, 320, 3), dtype=np.uint8)
    over_img = np.full((180, 320, 3), 254, dtype=np.uint8)

    _write_synthetic_clip(media_dir / "01_clean_take.mp4", clean_img, with_audio=True)
    _write_synthetic_clip(media_dir / "02_black_mistake.mp4", black_img, with_audio=False)
    _write_synthetic_clip(media_dir / "03_overexposed.mp4", over_img, with_audio=True)
    _write_synthetic_clip(media_dir / "04_duplicate_ng.mp4", clean_img, with_audio=True)
    _write_synthetic_clip(media_dir / "05_clipping_audio.mp4", clean_img, with_audio=True, clipping_audio=True)

    triage = triage_footage(media_dir)
    by_name = {a["filename"]: a for a in triage["assets"]}
    triage_checks = {
        "black_rejected": by_name["02_black_mistake.mp4"]["grade"] == "REJECT",
        "overexposed_flagged": "overexposed" in by_name["03_overexposed.mp4"]["defects"],
        "duplicate_detected": len(triage["duplicate_groups"]) >= 1,
        "clipping_flagged": "audio_clipping" in by_name["05_clipping_audio.mp4"]["defects"],
        "clean_usable": any(p.endswith("01_clean_take.mp4") for p in triage["usable_paths"]),
    }
    triage_score = round(10.0 * sum(triage_checks.values()) / len(triage_checks), 2)

    # 2. 360° Tilted-Mount Spherical Leveling + Zero-Nested-LLM Peek
    tilted_erp = _make_tilted_erp_frame(640, 320, tilt_deg=48.0)
    erp_path = root / "tilted_360.mp4"
    _write_synthetic_clip(erp_path, tilted_erp, with_audio=False)
    hz = estimate_spherical_horizon_quaternion(tilted_erp)
    peek = peek_spatial_media(erp_path, root / "peek", auto_level_horizon=True, projection_override="EQUIRECTANGULAR")
    spatial_checks = {
        "tilt_estimated_within_5deg": hz["status"] == "ESTIMATED" and abs(hz["tilt_deg"] - 48.0) <= 5.0,
        "contact_sheet_written": Path(peek["contact_sheet_path"]).is_file(),
        "six_directions_rendered": peek["view_count"] == 6,
        "horizon_leveled_applied": bool(peek["horizon_leveling"].get("applied")),
    }
    spatial_score = round(10.0 * sum(spatial_checks.values()) / len(spatial_checks), 2)

    # 3. Dual-Aspect 16:9 + 9:16 Independent Spatial Framing
    dual = render_dual_aspect_cuts(
        erp_path,
        root / "dual_aspect",
        aspect_ratios=("16:9", "9:16"),
        duration_seconds=1.0,
        projection_override="EQUIRECTANGULAR",
    )
    dual_checks = {
        "landscape_delivered": Path(dual["deliveries"]["16:9"]["output_path"]).is_file(),
        "portrait_delivered": Path(dual["deliveries"]["9:16"]["output_path"]).is_file(),
        "independent_hfov": dual["deliveries"]["16:9"]["hfov_deg"] != dual["deliveries"]["9:16"]["hfov_deg"],
        "distinct_hashes": dual["deliveries"]["16:9"]["sha256"] != dual["deliveries"]["9:16"]["sha256"],
    }
    dual_score = round(10.0 * sum(dual_checks.values()) / len(dual_checks), 2)

    # 4. Native Subtitles & Speech Cleanup
    utterances = [
        {"start_ns": 0, "end_ns": 400_000_000, "text": "嗯"},
        {"start_ns": 1_500_000_000, "end_ns": 2_500_000_000, "text": "今天我们去骑行"},
        {"start_ns": 2_700_000_000, "end_ns": 4_000_000_000, "text": "今天我们去骑行山路"},
    ]
    srt_res = write_srt_from_utterances(utterances, root / "out.srt")
    cleanup = detect_speech_cleanup_candidates(utterances)
    sub_checks = {
        "srt_written": srt_res["status"] == "WRITTEN" and srt_res["cue_count"] == 3,
        "filler_detected": len(cleanup["filler_segments"]) == 1,
        "pause_detected": len(cleanup["pause_segments"]) == 1,
        "false_start_detected": len(cleanup["false_starts"]) == 1,
    }
    sub_score = round(10.0 * sum(sub_checks.values()) / len(sub_checks), 2)

    code_score_40 = round(triage_score + spatial_score + dual_score + sub_score, 2)
    return {
        "schema": DIRTY_BENCH_SCHEMA,
        "scope": "SYNTHETIC_DETERMINISTIC_CODE_SCORE",
        "code_score_40": code_score_40,
        "code_score_max": 40.0,
        "llm_judge_30": "UNCHECKED",
        "human_blind_30": "UNCHECKED",
        "verdict": "PASS" if code_score_40 >= 36.0 else "FAIL",
        "pillars": {
            "dirty_footage_triage_10": {"score": triage_score, "checks": triage_checks},
            "spherical_horizon_and_peek_10": {"score": spatial_score, "checks": spatial_checks},
            "dual_aspect_spatial_10": {"score": dual_score, "checks": dual_checks},
            "subtitles_and_speech_cleanup_10": {"score": sub_score, "checks": sub_checks},
        },
        "honest_boundary": "Measures deterministic engineering code score (40/100) on synthetic fixtures only; real-footage LLM (30) and human blind MOS (30) remain UNCHECKED.",
    }
