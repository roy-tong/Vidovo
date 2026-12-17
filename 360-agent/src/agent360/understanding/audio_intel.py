"""AI-003: Pluggable ASR, Spectral Audio Event Recognition & Searchable Audio Index.

Extracts dialogue utterances (via pluggable Faster-Whisper / Whisper CLI / OpenAI ASR or honest
local speech-activity VAD fallback) and recognizes audio events (speech, cheer/laughter, applause,
impact/action burst, music, quiet ambient) using PyAV + NumPy spectral/temporal analysis.
"""

from __future__ import annotations

import importlib.util
import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import av
import numpy as np

from agent360.v2.perception import ASRProvider, UtteranceSegment

AudioEventLabel = Literal[
    "speech",
    "laughter_cheer",
    "applause",
    "impact_action",
    "music",
    "ambient_quiet",
]


@dataclass(frozen=True)
class AudioEvent:
    event_id: str
    label: AudioEventLabel
    start_ns: int
    end_ns: int
    confidence: float
    rms_db: float
    spectral_centroid_hz: float
    zero_crossing_rate: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "label": self.label,
            "start_ns": self.start_ns,
            "end_ns": self.end_ns,
            "confidence": round(self.confidence, 4),
            "rms_db": round(self.rms_db, 2),
            "spectral_centroid_hz": round(self.spectral_centroid_hz, 1),
            "zero_crossing_rate": round(self.zero_crossing_rate, 4),
        }


def _decode_mono_audio(media_path: Path, *, max_seconds: float = 180.0) -> tuple[np.ndarray, int]:
    """Decode audio stream to float32 mono waveform using PyAV."""
    samples_list: list[np.ndarray] = []
    sample_rate = 16000
    with av.open(str(media_path)) as container:
        if not container.streams.audio:
            return np.zeros(0, dtype=np.float32), sample_rate
        stream = container.streams.audio[0]
        sample_rate = int(stream.rate or 16000)
        resampler = av.AudioResampler(format="flt", layout="mono", rate=sample_rate)
        max_samples = int(max_seconds * sample_rate)
        collected = 0
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                arr = out.to_ndarray().reshape(-1).astype(np.float32)
                samples_list.append(arr)
                collected += len(arr)
                if collected >= max_samples:
                    break
            if collected >= max_samples:
                break
    if not samples_list:
        return np.zeros(0, dtype=np.float32), sample_rate
    return np.concatenate(samples_list), sample_rate


def detect_audio_events(
    media_path: Path,
    *,
    window_s: float = 0.5,
    max_seconds: float = 180.0,
) -> list[AudioEvent]:
    """Classify audio windows into semantic audio events via spectral & energy features."""
    wave, sr = _decode_mono_audio(media_path, max_seconds=max_seconds)
    if wave.size == 0 or sr <= 0:
        return []
    win = max(256, int(window_s * sr))
    n_wins = max(1, wave.size // win)
    raw_windows: list[tuple[int, int, AudioEventLabel, float, float, float, float]] = []

    for idx in range(n_wins):
        seg = wave[idx * win : (idx + 1) * win]
        if seg.size < 64:
            continue
        start_ns = int(round((idx * win / sr) * 1e9))
        end_ns = int(round(((idx + 1) * win / sr) * 1e9))
        rms = float(np.sqrt(np.mean(seg * seg)))
        rms_db = 20.0 * math.log10(max(rms, 1e-6))
        peak = float(np.max(np.abs(seg)))
        crest = peak / max(rms, 1e-6)
        zcr = float(np.mean(np.abs(np.diff(np.signbit(seg).astype(np.float32)))))
        spec = np.abs(np.fft.rfft(seg * np.hanning(seg.size)))
        freqs = np.fft.rfftfreq(seg.size, d=1.0 / sr)
        spec_sum = float(np.sum(spec)) or 1e-9
        centroid = float(np.sum(freqs * spec) / spec_sum)
        # Spectral flatness (geometric / arithmetic mean) distinguishes noise/applause vs tonal speech/music
        geo_mean = float(np.exp(np.mean(np.log(np.maximum(spec, 1e-9)))))
        arith_mean = float(np.mean(spec)) or 1e-9
        flatness = geo_mean / arith_mean

        if rms_db < -38.0:
            label: AudioEventLabel = "ambient_quiet"
            conf = 0.85
        elif crest >= 6.5 and rms_db >= -18.0:
            label = "impact_action"
            conf = min(0.92, 0.55 + (crest - 6.0) * 0.06)
        elif flatness >= 0.42 and centroid >= 1800.0 and rms_db >= -24.0:
            label = "applause"
            conf = 0.72
        elif 900.0 <= centroid <= 3200.0 and rms_db >= -16.0 and zcr >= 0.10:
            label = "laughter_cheer"
            conf = 0.70
        elif 220.0 <= centroid <= 2200.0 and flatness < 0.30 and 0.03 <= zcr <= 0.18:
            label = "speech"
            conf = 0.76
        else:
            label = "music"
            conf = 0.65
        raw_windows.append((start_ns, end_ns, label, conf, rms_db, centroid, zcr))

    # Merge contiguous windows of identical label
    merged: list[AudioEvent] = []
    for start_ns, end_ns, label, conf, rms_db, centroid, zcr in raw_windows:
        if merged and merged[-1].label == label and start_ns <= merged[-1].end_ns + 50_000_000:
            prev = merged[-1]
            merged[-1] = AudioEvent(
                event_id=prev.event_id,
                label=label,
                start_ns=prev.start_ns,
                end_ns=end_ns,
                confidence=round((prev.confidence + conf) * 0.5, 4),
                rms_db=round(max(prev.rms_db, rms_db), 2),
                spectral_centroid_hz=round((prev.spectral_centroid_hz + centroid) * 0.5, 1),
                zero_crossing_rate=round((prev.zero_crossing_rate + zcr) * 0.5, 4),
            )
        else:
            merged.append(
                AudioEvent(
                    event_id=f"aud_ev_{len(merged) + 1:04d}",
                    label=label,
                    start_ns=start_ns,
                    end_ns=end_ns,
                    confidence=round(conf, 4),
                    rms_db=round(rms_db, 2),
                    spectral_centroid_hz=round(centroid, 1),
                    zero_crossing_rate=round(zcr, 4),
                )
            )
    return merged


class LocalVADActivityProvider:
    """Zero-dependency speech-activity detector (honestly emits speech-activity markers, never fake text)."""

    provider_name = "local_vad_speech_activity_v1"

    def transcribe(self, media_path: Path) -> list[UtteranceSegment]:
        events = detect_audio_events(media_path)
        utterances: list[UtteranceSegment] = []
        for idx, ev in enumerate(ev for ev in events if ev.label in ("speech", "laughter_cheer")):
            utterances.append(
                UtteranceSegment(
                    utterance_id=f"vad_utt_{idx + 1:04d}",
                    start_ns=ev.start_ns,
                    end_ns=ev.end_ns,
                    text=f"[{ev.label}_detected_asr_model_not_installed]",
                    speaker_id="speaker_0",
                    confidence=ev.confidence,
                )
            )
        return utterances


class FasterWhisperASRProvider:
    """Optional faster-whisper local ASR backend; degrades cleanly when not installed."""

    provider_name = "faster_whisper"

    def __init__(self, model_size: str = "base", device: str = "cpu") -> None:
        self.model_size = model_size
        self.device = device
        self._available = importlib.util.find_spec("faster_whisper") is not None
        self._model: Any = None

    @property
    def available(self) -> bool:
        return self._available

    def transcribe(self, media_path: Path) -> list[UtteranceSegment]:
        if not self._available:
            return []
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]

        if self._model is None:
            self._model = WhisperModel(self.model_size, device=self.device)
        segments, _info = self._model.transcribe(str(media_path))
        out: list[UtteranceSegment] = []
        for idx, seg in enumerate(segments):
            text = str(getattr(seg, "text", "")).strip()
            if not text:
                continue
            out.append(
                UtteranceSegment(
                    utterance_id=f"fw_utt_{idx + 1:04d}",
                    start_ns=max(0, int(round(float(seg.start) * 1e9))),
                    end_ns=max(1, int(round(float(seg.end) * 1e9))),
                    text=text,
                    speaker_id="speaker_0",
                    confidence=0.85,
                )
            )
        return out


class WhisperCLIASRProvider:
    """Optional whisper CLI backend if ``whisper`` binary is installed locally."""

    provider_name = "whisper_cli"

    def __init__(self, model_name: str = "base") -> None:
        self.model_name = model_name
        self._bin = shutil.which("whisper")

    @property
    def available(self) -> bool:
        return self._bin is not None

    def transcribe(self, media_path: Path) -> list[UtteranceSegment]:
        if not self._bin:
            return []
        out_dir = media_path.parent / ".vidovo_asr_tmp"
        out_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [self._bin, str(media_path), "--model", self.model_name, "--output_format", "json", "--output_dir", str(out_dir)],
            check=True,
            capture_output=True,
        )
        json_path = out_dir / f"{media_path.stem}.json"
        if not json_path.is_file():
            return []
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        out: list[UtteranceSegment] = []
        for idx, seg in enumerate(payload.get("segments") or []):
            text = str(seg.get("text") or "").strip()
            if not text:
                continue
            out.append(
                UtteranceSegment(
                    utterance_id=f"wcli_utt_{idx + 1:04d}",
                    start_ns=max(0, int(round(float(seg.get("start", 0.0)) * 1e9))),
                    end_ns=max(1, int(round(float(seg.get("end", 0.1)) * 1e9))),
                    text=text,
                    speaker_id="speaker_0",
                    confidence=0.82,
                )
            )
        return out


def resolve_asr_provider(preferred: Optional[str] = None) -> ASRProvider:
    """Select best available ASR provider (faster_whisper -> whisper_cli -> honest LocalVADActivityProvider)."""
    if preferred == "faster_whisper":
        p = FasterWhisperASRProvider()
        return p if p.available else LocalVADActivityProvider()
    if preferred == "whisper_cli":
        p2 = WhisperCLIASRProvider()
        return p2 if p2.available else LocalVADActivityProvider()
    if preferred == "local_vad":
        return LocalVADActivityProvider()
    fw = FasterWhisperASRProvider()
    if fw.available:
        return fw
    wc = WhisperCLIASRProvider()
    if wc.available:
        return wc
    return LocalVADActivityProvider()


class SearchableAudioIndex:
    """AI-003: Searchable index over utterances and audio events for dialogue/sound retrieval."""

    def __init__(
        self,
        utterances: Sequence[UtteranceSegment] = (),
        audio_events: Sequence[AudioEvent] = (),
    ) -> None:
        self.utterances = list(utterances)
        self.audio_events = list(audio_events)

    def search_dialogue(self, query: str) -> list[UtteranceSegment]:
        tokens = [t.strip().lower() for t in query.split() if t.strip()]
        if not tokens:
            return list(self.utterances)
        return [
            u
            for u in self.utterances
            if any(tok in u.text.lower() for tok in tokens)
        ]

    def search_events(
        self,
        *,
        labels: Optional[Sequence[AudioEventLabel]] = None,
        min_confidence: float = 0.0,
        start_ns: Optional[int] = None,
        end_ns: Optional[int] = None,
    ) -> list[AudioEvent]:
        wanted = set(labels) if labels else None
        out: list[AudioEvent] = []
        for ev in self.audio_events:
            if wanted and ev.label not in wanted:
                continue
            if ev.confidence < min_confidence:
                continue
            if start_ns is not None and ev.end_ns < start_ns:
                continue
            if end_ns is not None and ev.start_ns > end_ns:
                continue
            out.append(ev)
        return out
