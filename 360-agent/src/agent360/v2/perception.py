"""Shared perception & model provider infrastructure (no engine cinematography policies).

Shared across Spatial and Planar engines:
- Low-cost video proxy frame sampling
- Audio energy, speech/cheer burst and beat cues
- Subject/person identity feature extraction & cross-asset linking
- Pluggable ASR, OCR, Object Detection and VLM provider interfaces
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, Sequence

import av
import numpy as np

from uep.audio import analyze_audio_file


@dataclass(frozen=True)
class SampledFrame:
    frame_index: int
    media_time_ns: int
    rgb: np.ndarray  # H x W x 3 float32 [0..255]
    source_width: int
    source_height: int


@dataclass(frozen=True)
class DetectedSubjectBox:
    subject_id: str
    label: str
    x: float  # normalized left [0, 1]
    y: float  # normalized top [0, 1]
    w: float  # normalized width (0, 1]
    h: float  # normalized height (0, 1]
    confidence: float
    appearance_embedding: tuple[float, ...] = ()


@dataclass(frozen=True)
class UtteranceSegment:
    utterance_id: str
    start_ns: int
    end_ns: int
    text: str
    speaker_id: str = "speaker_0"
    confidence: float = 0.5


@dataclass(frozen=True)
class OCRRegion:
    media_time_ns: int
    text: str
    x: float
    y: float
    w: float
    h: float
    confidence: float = 0.5


class ASRProvider(Protocol):
    provider_name: str

    def transcribe(self, media_path: Path) -> list[UtteranceSegment]: ...


class OCRProvider(Protocol):
    provider_name: str

    def detect_text(self, frame: SampledFrame) -> list[OCRRegion]: ...


class SubjectDetectorProvider(Protocol):
    provider_name: str

    def detect(self, frame: SampledFrame) -> list[DetectedSubjectBox]: ...


class NullASRProvider:
    provider_name = "null_asr"

    def transcribe(self, media_path: Path) -> list[UtteranceSegment]:
        return []


class NullOCRProvider:
    provider_name = "null_ocr"

    def detect_text(self, frame: SampledFrame) -> list[OCRRegion]:
        return []


class DeterministicSaliencyDetector:
    """Zero-network deterministic subject/saliency region detector using color/gradient contrast."""

    provider_name = "deterministic_saliency_v1"

    def detect(self, frame: SampledFrame) -> list[DetectedSubjectBox]:
        rgb = frame.rgb
        h, w, _ = rgb.shape
        if h < 8 or w < 8:
            return []
        gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        gx = np.abs(np.diff(gray, axis=1, append=gray[:, -1:]))
        gy = np.abs(np.diff(gray, axis=0, append=gray[-1:, :]))
        edge_energy = gx + gy
        # Also measure color deviation from frame border background
        border = np.concatenate([rgb[0, :, :], rgb[-1, :, :], rgb[:, 0, :], rgb[:, -1, :]], axis=0)
        bg_color = np.median(border, axis=0)
        color_dist = np.linalg.norm(rgb - bg_color, axis=2)
        saliency = 0.6 * edge_energy + 0.4 * color_dist

        mean_val = float(np.mean(saliency))
        std_val = float(np.std(saliency))
        if std_val < 2.0:
            return []

        thresh = mean_val + 1.2 * std_val
        mask = saliency >= thresh
        ys, xs = np.where(mask)
        if len(xs) < max(4, int(h * w * 0.005)):
            return []

        x0 = max(0.0, float(np.percentile(xs, 5)) / w)
        x1 = min(1.0, float(np.percentile(xs, 95)) / w)
        y0 = max(0.0, float(np.percentile(ys, 5)) / h)
        y1 = min(1.0, float(np.percentile(ys, 95)) / h)
        bw = max(0.08, x1 - x0)
        bh = max(0.08, y1 - y0)
        x0 = min(x0, 1.0 - bw)
        y0 = min(y0, 1.0 - bh)

        # Build compact 6-dim RGB mean/std appearance signature for cross-frame/cross-asset matching
        crop = rgb[int(y0 * h) : max(int(y0 * h) + 1, int((y0 + bh) * h)), int(x0 * w) : max(int(x0 * w) + 1, int((x0 + bw) * w))]
        emb = tuple(
            round(float(v) / 255.0, 4)
            for v in (
                *np.mean(crop, axis=(0, 1)),
                *np.std(crop, axis=(0, 1)),
            )
        )
        conf = min(0.95, round(0.45 + min(0.50, (float(np.mean(saliency[mask])) - mean_val) / max(std_val * 4.0, 1.0)), 4))
        return [
            DetectedSubjectBox(
                subject_id="subj_primary",
                label="salient_subject",
                x=round(x0, 4),
                y=round(y0, 4),
                w=round(bw, 4),
                h=round(bh, 4),
                confidence=conf,
                appearance_embedding=emb,
            )
        ]


def _default_detector() -> SubjectDetectorProvider:
    try:
        from agent360.understanding.detectors import DEFAULT_DETECTOR_REGISTRY

        return DEFAULT_DETECTOR_REGISTRY.resolve("multi_region_saliency")
    except Exception:
        return DeterministicSaliencyDetector()


def _default_asr() -> ASRProvider:
    try:
        from agent360.understanding.audio_intel import resolve_asr_provider

        return resolve_asr_provider()
    except Exception:
        return NullASRProvider()


@dataclass
class SharedPerceptionBundle:
    asr: ASRProvider = field(default_factory=_default_asr)
    ocr: OCRProvider = field(default_factory=NullOCRProvider)
    detector: SubjectDetectorProvider = field(default_factory=_default_detector)


def sample_video_frames(
    path: Path,
    *,
    interval_ns: int = 250_000_000,
    target_width: int = 160,
    max_frames: int = 240,
) -> list[SampledFrame]:
    """Shared low-cost video frame sampler preserving accurate media timestamps."""
    path = path.resolve()
    frames: list[SampledFrame] = []
    with av.open(str(path)) as container:
        if not container.streams.video:
            return []
        video = container.streams.video[0]
        video.thread_type = "AUTO"
        src_w, src_h = int(video.width), int(video.height)
        target_h = max(16, int(round(target_width * src_h / max(src_w, 1))))
        fps = float(video.average_rate) if video.average_rate else 30.0
        step = max(1, int(round(interval_ns * fps / 1_000_000_000.0)))
        first_pts = None
        tb = float(video.time_base) if video.time_base else (1.0 / fps)
        for index, raw in enumerate(container.decode(video)):
            if first_pts is None:
                first_pts = raw.pts if raw.pts is not None else 0
            if index % step != 0:
                continue
            if raw.pts is not None:
                media_ns = max(0, int(round((raw.pts - first_pts) * tb * 1_000_000_000.0)))
            else:
                media_ns = int(round(index * 1_000_000_000.0 / fps))
            rgb = raw.reformat(width=target_width, height=target_h, format="rgb24").to_ndarray().astype(np.float32)
            frames.append(
                SampledFrame(
                    frame_index=index,
                    media_time_ns=media_ns,
                    rgb=rgb,
                    source_width=src_w,
                    source_height=src_h,
                )
            )
            if len(frames) >= max_frames:
                break
    return frames


def extract_shared_audio_features(path: Path) -> dict[str, Any]:
    """Shared audio cue extraction wrapper (energy peaks, availability, duration)."""
    try:
        report = analyze_audio_file(path)
        return {
            "status": report.get("status", "UNAVAILABLE"),
            "candidates": list(report.get("candidates") or []),
            "peak_times_ns": [
                int((c["source_range_ns"][0] + c["source_range_ns"][1]) // 2)
                for c in (report.get("candidates") or [])
                if c.get("source_range_ns")
            ],
        }
    except Exception:
        return {"status": "UNAVAILABLE", "candidates": [], "peak_times_ns": []}


def match_subject_identity(
    embedding_a: Sequence[float],
    embedding_b: Sequence[float],
    *,
    threshold: float = 0.85,
) -> tuple[bool, float]:
    """Cosine similarity for cross-asset subject identity association."""
    if not embedding_a or not embedding_b or len(embedding_a) != len(embedding_b):
        return False, 0.0
    a = np.asarray(embedding_a, dtype=np.float64)
    b = np.asarray(embedding_b, dtype=np.float64)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom < 1e-12:
        return False, 0.0
    sim = float(np.dot(a, b) / denom)
    return sim >= threshold, round(sim, 4)


def compute_audio_fingerprint(path: Path) -> Optional[str]:
    """Compact deterministic audio energy fingerprint for cross-asset event linking."""
    try:
        with av.open(str(path)) as container:
            if not container.streams.audio:
                return None
            audio = container.streams.audio[0]
            energies: list[int] = []
            for idx, frame in enumerate(container.decode(audio)):
                arr = frame.to_ndarray().astype(np.float32)
                rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
                energies.append(min(9, int(rms * 20)))
                if idx >= 120:
                    break
            if not energies:
                return None
            sig = "".join(str(v) for v in energies)
            return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:24]
    except Exception:
        return None
