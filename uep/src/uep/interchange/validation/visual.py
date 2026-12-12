"""Visual and audio parity checks.

Pixel differences are expected between renderers and color pipelines.  The
threshold is explicit and must be frozen per host; this module reports the
measurement and never declares a pass without one.
"""

from __future__ import annotations

import math
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import List, Optional

import numpy as np
from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import GateStatus

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
AUDIO_CONTAINER_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".m4a", ".aac", ".mp3", ".flac", ".ogg"}


class VisualComparison(InteropModel):
    schema_: str = Field(default="uep.visual-comparison/1", alias="schema")
    status: GateStatus = GateStatus.UNCHECKED
    reference: str
    candidate: str
    width: int = 0
    height: int = 0
    mae: Optional[float] = None
    psnr: Optional[float] = None
    ssim: Optional[float] = None
    exact_match: bool = False
    frames_compared: int = 1
    reference_frame_count: Optional[int] = None
    candidate_frame_count: Optional[int] = None
    black_frames_detected: int = 0
    worst_frame_index: Optional[int] = None
    threshold_mae: float = 20.0
    threshold_ssim: float = 0.9
    message: str = ""


class AudioComparison(InteropModel):
    schema_: str = Field(default="uep.audio-comparison/1", alias="schema")
    status: GateStatus = GateStatus.UNCHECKED
    reference: str
    candidate: str
    reference_duration_seconds: Optional[float] = None
    candidate_duration_seconds: Optional[float] = None
    duration_delta_seconds: Optional[float] = None
    offset_seconds: Optional[float] = None
    correlation: Optional[float] = None
    threshold_offset_seconds: float = 0.05
    threshold_correlation: float = 0.9
    threshold_duration_seconds: float = 0.1
    message: str = ""


def _global_ssim(reference: np.ndarray, candidate: np.ndarray) -> float:
    reference_gray = reference.mean(axis=2)
    candidate_gray = candidate.mean(axis=2)
    mu_reference = float(reference_gray.mean())
    mu_candidate = float(candidate_gray.mean())
    var_reference = float(reference_gray.var())
    var_candidate = float(candidate_gray.var())
    covariance = float(
        ((reference_gray - mu_reference) * (candidate_gray - mu_candidate)).mean()
    )
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    numerator = (2 * mu_reference * mu_candidate + c1) * (2 * covariance + c2)
    denominator = (mu_reference**2 + mu_candidate**2 + c1) * (
        var_reference + var_candidate + c2
    )
    return numerator / denominator if denominator else 0.0


def _frame_metrics(reference_array: np.ndarray, candidate_array: np.ndarray) -> tuple[float, float, float, bool]:
    difference = np.abs(reference_array - candidate_array)
    mae = float(difference.mean())
    mse = float((difference**2).mean())
    exact = mse == 0.0
    # Finite ceiling keeps serialized JSON strictly RFC 8259 compliant.
    psnr = 100.0 if exact else min(100.0, 20.0 * math.log10(255.0 / math.sqrt(mse)))
    ssim = _global_ssim(reference_array, candidate_array)
    return mae, psnr, ssim, exact


def compare_frames(
    reference_path: Path,
    candidate_path: Path,
    *,
    threshold_mae: float = 20.0,
    threshold_ssim: float = 0.9,
) -> VisualComparison:
    if (
        reference_path.suffix.lower() in VIDEO_EXTENSIONS
        and candidate_path.suffix.lower() in VIDEO_EXTENSIONS
    ):
        return compare_videos(
            reference_path,
            candidate_path,
            threshold_mae=threshold_mae,
            threshold_ssim=threshold_ssim,
        )
    from PIL import Image

    comparison = VisualComparison(
        reference=str(reference_path),
        candidate=str(candidate_path),
        threshold_mae=threshold_mae,
        threshold_ssim=threshold_ssim,
    )
    reference = Image.open(reference_path).convert("RGB")
    candidate = Image.open(candidate_path).convert("RGB")
    comparison.width, comparison.height = reference.size
    if reference.size != candidate.size:
        comparison.status = GateStatus.FAIL
        comparison.message = f"frame size differs: {reference.size} vs {candidate.size}"
        return comparison
    reference_array = np.asarray(reference, dtype=np.float64)
    candidate_array = np.asarray(candidate, dtype=np.float64)
    mae, psnr, ssim, exact = _frame_metrics(reference_array, candidate_array)
    comparison.mae = mae
    comparison.psnr = psnr
    comparison.ssim = ssim
    comparison.exact_match = exact
    comparison.status = (
        GateStatus.PASS if mae <= threshold_mae and ssim >= threshold_ssim else GateStatus.FAIL
    )
    comparison.message = f"mae={mae:.3f} psnr={psnr:.3f} ssim={ssim:.5f}"
    return comparison


def _decode_video_frames(path: Path, max_frames: int) -> tuple[List[np.ndarray], int]:
    import av

    frames: List[np.ndarray] = []
    total = 0
    with av.open(str(path)) as container:
        stream = next((item for item in container.streams if item.type == "video"), None)
        if stream is None:
            return [], 0
        for frame in container.decode(stream):
            total += 1
            if len(frames) < max_frames:
                frames.append(frame.to_ndarray(format="rgb24").astype(np.float64))
    return frames, total


def compare_videos(
    reference_path: Path,
    candidate_path: Path,
    *,
    threshold_mae: float = 20.0,
    threshold_ssim: float = 0.9,
    max_frame_delta: int = 1,
    max_frames: int = 300,
    black_frame_luma: float = 2.0,
) -> VisualComparison:
    """Decode two rendered videos frame-by-frame and measure MAE/PSNR/SSIM."""

    comparison = VisualComparison(
        reference=str(reference_path),
        candidate=str(candidate_path),
        threshold_mae=threshold_mae,
        threshold_ssim=threshold_ssim,
    )
    ref_frames, ref_total = _decode_video_frames(reference_path, max_frames)
    cand_frames, cand_total = _decode_video_frames(candidate_path, max_frames)
    comparison.reference_frame_count = ref_total
    comparison.candidate_frame_count = cand_total
    if not ref_frames or not cand_frames:
        comparison.status = GateStatus.FAIL
        comparison.frames_compared = 0
        comparison.message = f"missing video stream or zero frames (ref={ref_total}, cand={cand_total})"
        return comparison
    if ref_frames[0].shape != cand_frames[0].shape:
        comparison.status = GateStatus.FAIL
        comparison.frames_compared = 0
        comparison.message = f"video dimensions differ: {ref_frames[0].shape} vs {cand_frames[0].shape}"
        return comparison
    comparison.height, comparison.width = int(ref_frames[0].shape[0]), int(ref_frames[0].shape[1])
    paired = min(len(ref_frames), len(cand_frames))
    maes: List[float] = []
    psnrs: List[float] = []
    ssims: List[float] = []
    all_exact = True
    black_unexpected = 0
    worst_idx = 0
    worst_mae = -1.0
    for idx in range(paired):
        mae, psnr, ssim, exact = _frame_metrics(ref_frames[idx], cand_frames[idx])
        maes.append(mae)
        psnrs.append(psnr)
        ssims.append(ssim)
        all_exact = all_exact and exact
        if mae > worst_mae:
            worst_mae = mae
            worst_idx = idx
        if ref_frames[idx].mean() > black_frame_luma * 4 and cand_frames[idx].mean() <= black_frame_luma:
            black_unexpected += 1
    mean_mae = float(np.mean(maes))
    mean_psnr = float(np.mean(psnrs))
    min_ssim = float(np.min(ssims))
    comparison.frames_compared = paired
    comparison.mae = mean_mae
    comparison.psnr = mean_psnr
    comparison.ssim = min_ssim
    comparison.exact_match = all_exact and ref_total == cand_total
    comparison.black_frames_detected = black_unexpected
    comparison.worst_frame_index = worst_idx
    frame_delta_ok = abs(ref_total - cand_total) <= max_frame_delta
    passed = (
        frame_delta_ok
        and black_unexpected == 0
        and mean_mae <= threshold_mae
        and min_ssim >= threshold_ssim
    )
    comparison.status = GateStatus.PASS if passed else GateStatus.FAIL
    comparison.message = (
        f"frames={paired} (ref={ref_total}, cand={cand_total}) "
        f"mean_mae={mean_mae:.3f} mean_psnr={mean_psnr:.3f} min_ssim={min_ssim:.5f} "
        f"black_frames={black_unexpected}"
    )
    return comparison


def _extract_wav_with_ffmpeg(path: Path, destination: Path) -> Path:
    import imageio_ffmpeg

    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "48000",
        "-c:a",
        "pcm_s16le",
        str(destination),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode != 0 or not destination.is_file():
        raise ValueError(f"audio extraction failed for {path.name}: {completed.stderr.strip()}")
    return destination


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    if path.suffix.lower() in AUDIO_CONTAINER_EXTENSIONS:
        with tempfile.TemporaryDirectory(prefix="uep-audio-cmp-") as directory:
            extracted = _extract_wav_with_ffmpeg(path, Path(directory) / "audio.wav")
            return _read_wav(extracted)
    with wave.open(str(path), "rb") as stream:
        channels = stream.getnchannels()
        sample_width = stream.getsampwidth()
        rate = stream.getframerate()
        frames = stream.readframes(stream.getnframes())
    if sample_width == 1:
        data = np.frombuffer(frames, dtype=np.uint8).astype(np.float64) - 128.0
    elif sample_width == 2:
        data = np.frombuffer(frames, dtype="<i2").astype(np.float64)
    elif sample_width == 3:
        raw = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3)
        signed = (
            raw[:, 0].astype(np.int32)
            | (raw[:, 1].astype(np.int32) << 8)
            | (raw[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(signed >= 0x800000, signed - 0x1000000, signed)
        data = signed.astype(np.float64)
    elif sample_width == 4:
        data = np.frombuffer(frames, dtype="<i4").astype(np.float64)
    else:
        raise ValueError(f"unsupported WAV sample width: {sample_width}")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def _audio_lag_seconds(reference: np.ndarray, candidate: np.ndarray, rate: int) -> float:
    """FFT cross-correlation on a bounded window (30 s) for long media."""

    length = min(len(reference), len(candidate), rate * 30)
    if length < 2:
        return 0.0
    left = reference[:length] - reference[:length].mean()
    right = candidate[:length] - candidate[:length].mean()
    size = 1 << ((len(left) + len(right) - 1).bit_length())
    correlation = np.fft.irfft(
        np.fft.rfft(left, size) * np.conj(np.fft.rfft(right, size)), size
    )
    lag = int(np.argmax(correlation))
    if lag >= len(left):
        lag -= size
    return lag / rate


def compare_audio(
    reference_path: Path,
    candidate_path: Path,
    *,
    threshold_offset_seconds: float = 0.05,
    threshold_correlation: float = 0.9,
    threshold_duration_seconds: float = 0.1,
) -> AudioComparison:
    comparison = AudioComparison(
        reference=str(reference_path),
        candidate=str(candidate_path),
        threshold_offset_seconds=threshold_offset_seconds,
        threshold_correlation=threshold_correlation,
        threshold_duration_seconds=threshold_duration_seconds,
    )
    reference, reference_rate = _read_wav(reference_path)
    candidate, candidate_rate = _read_wav(candidate_path)
    if reference_rate != candidate_rate:
        comparison.status = GateStatus.FAIL
        comparison.message = f"sample rate differs: {reference_rate} vs {candidate_rate}"
        return comparison
    comparison.reference_duration_seconds = len(reference) / reference_rate
    comparison.candidate_duration_seconds = len(candidate) / candidate_rate
    comparison.duration_delta_seconds = abs(
        comparison.reference_duration_seconds - comparison.candidate_duration_seconds
    )
    if comparison.duration_delta_seconds > threshold_duration_seconds:
        comparison.status = GateStatus.FAIL
        comparison.message = (
            f"audio duration differs: {comparison.reference_duration_seconds:.3f}s vs "
            f"{comparison.candidate_duration_seconds:.3f}s "
            f"(delta={comparison.duration_delta_seconds:.3f}s > {threshold_duration_seconds:.3f}s)"
        )
        return comparison
    window = min(len(reference), len(candidate), reference_rate * 30)
    if window < 2:
        comparison.status = GateStatus.FAIL
        comparison.message = "audio stream is too short to compare"
        return comparison
    ref_silent = reference[:window].std() == 0
    cand_silent = candidate[:window].std() == 0
    if ref_silent and cand_silent:
        comparison.correlation = 1.0
        comparison.offset_seconds = 0.0
        comparison.status = GateStatus.PASS
        comparison.message = "both audio tracks are identically silent within duration threshold"
        return comparison
    if ref_silent or cand_silent:
        comparison.status = GateStatus.FAIL
        comparison.message = "one audio track is silent"
        return comparison
    correlation = float(np.corrcoef(reference[:window], candidate[:window])[0, 1])
    comparison.correlation = correlation
    comparison.offset_seconds = _audio_lag_seconds(reference, candidate, reference_rate)
    comparison.status = (
        GateStatus.PASS
        if abs(comparison.offset_seconds) <= threshold_offset_seconds
        and correlation >= threshold_correlation
        else GateStatus.FAIL
    )
    comparison.message = (
        f"offset={comparison.offset_seconds:.4f}s correlation={correlation:.5f} "
        f"duration_delta={comparison.duration_delta_seconds:.4f}s"
    )
    return comparison


class VisualParityValidator:
    def compare_frames(self, reference_path: Path, candidate_path: Path, **kwargs) -> VisualComparison:
        return compare_frames(reference_path, candidate_path, **kwargs)

    def compare_videos(self, reference_path: Path, candidate_path: Path, **kwargs) -> VisualComparison:
        return compare_videos(reference_path, candidate_path, **kwargs)

    def compare_audio(self, reference_path: Path, candidate_path: Path, **kwargs) -> AudioComparison:
        return compare_audio(reference_path, candidate_path, **kwargs)
