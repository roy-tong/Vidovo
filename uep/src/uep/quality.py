from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from typing import Optional

import av
import numpy as np


FPS_RELATIVE_TOLERANCE = 1e-6


def _fps_matches(actual: Fraction, expected: Fraction) -> bool:
    if expected <= 0:
        raise ValueError("expected fps must be positive")
    return float(abs(actual - expected) / expected) <= FPS_RELATIVE_TOLERANCE


def validate_mp4_output(
    output_path: Path,
    expected_width: int,
    expected_height: int,
    expected_fps: Fraction,
    expected_frames: int,
    expected_has_audio: bool,
    expected_recipe_sha256: Optional[str] = None,
    expected_output_sha256: Optional[str] = None,
) -> dict:
    reasons = []
    frame_count = 0
    black_frames = 0
    with av.open(str(output_path)) as container:
        if not container.streams.video:
            raise ValueError("output has no video stream")
        video = container.streams.video[0]
        if video.width != expected_width or video.height != expected_height:
            reasons.append(f"resolution mismatch: {video.width}x{video.height}")
        fps = Fraction(video.average_rate)
        fps_relative_delta = float(abs(fps - expected_fps) / expected_fps)
        if not _fps_matches(fps, expected_fps):
            reasons.append(f"fps mismatch: {fps} != {expected_fps}")
        has_audio = bool(container.streams.audio)
        if has_audio != expected_has_audio:
            reasons.append(f"audio presence mismatch: {has_audio}")
        for frame in container.decode(video=0):
            frame_count += 1
            rgb = frame.to_ndarray(format="rgb24")
            if float(np.mean(rgb)) < 1.0:
                black_frames += 1
        video_duration_ns = (
            round(Fraction(video.duration) * Fraction(video.time_base) * 1_000_000_000)
            if video.duration is not None
            else round(frame_count / expected_fps * 1_000_000_000)
        )
        audio_duration_ns = None
        if has_audio and container.streams.audio[0].duration is not None:
            audio = container.streams.audio[0]
            audio_duration_ns = round(Fraction(audio.duration) * Fraction(audio.time_base) * 1_000_000_000)
    if frame_count != expected_frames:
        reasons.append(f"frame count mismatch: {frame_count} != {expected_frames}")
    if black_frames:
        reasons.append(f"unexpected black frames: {black_frames}")
    tolerance_ns = round(1_000_000_000 / expected_fps)
    av_delta = abs(video_duration_ns - audio_duration_ns) if audio_duration_ns is not None else None
    if av_delta is not None and av_delta > tolerance_ns:
        reasons.append(f"audio/video duration delta exceeds one frame: {av_delta}")
    sidecar_path = output_path.with_suffix(output_path.suffix + ".json")
    if expected_recipe_sha256 is not None or expected_output_sha256 is not None:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        actual_recipe_hash = sidecar.get("package_render_recipe_sha256", sidecar.get("render_recipe_sha256"))
        if expected_recipe_sha256 is not None and actual_recipe_hash != expected_recipe_sha256:
            reasons.append("render recipe hash mismatch")
        if expected_output_sha256 is not None and sidecar.get("output_sha256") != expected_output_sha256:
            reasons.append("output hash mismatch")
    return {
        "schema": "uep.deterministic-quality-report/1",
        "status": "PASS" if not reasons else "FAIL",
        "reasons": reasons,
        "frame_count": frame_count,
        "width": expected_width,
        "height": expected_height,
        "fps": str(expected_fps),
        "actual_fps": str(fps),
        "fps_relative_delta": fps_relative_delta,
        "fps_relative_tolerance": FPS_RELATIVE_TOLERANCE,
        "unexpected_black_frames": black_frames,
        "video_duration_ns": video_duration_ns,
        "audio_duration_ns": audio_duration_ns,
        "av_duration_delta_ns": av_delta,
        "av_sync_tolerance_ns": tolerance_ns,
    }
