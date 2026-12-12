"""Media fingerprints for relink and content-based matching."""

from __future__ import annotations

import hashlib
from fractions import Fraction
from pathlib import Path
from typing import Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.timebase import Timebase


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _quick_hash(path: Path, sample_bytes: int = 64 * 1024) -> str:
    digest = hashlib.sha256()
    size = path.stat().st_size
    with path.open("rb") as stream:
        digest.update(stream.read(sample_bytes))
        if size > sample_bytes:
            stream.seek(max(0, size - sample_bytes))
            digest.update(stream.read(sample_bytes))
    return digest.hexdigest()


class MediaFingerprint(InteropModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    quick_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)
    duration_ns: Optional[int] = Field(default=None, ge=0)
    width: Optional[int] = Field(default=None, gt=0)
    height: Optional[int] = Field(default=None, gt=0)
    frame_rate: Optional[Timebase] = None
    audio_channels: Optional[int] = Field(default=None, ge=0)
    audio_sample_rate: Optional[int] = Field(default=None, gt=0)
    probe_error: Optional[str] = None


def fingerprint_media(path: Path, *, quick: bool = False) -> MediaFingerprint:
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    sha256 = _sha256_file(path) if not quick else _quick_hash(path)
    duration_ns = None
    width = None
    height = None
    frame_rate = None
    audio_channels = None
    audio_sample_rate = None
    probe_error = None
    try:
        import av

        with av.open(str(path)) as container:
            if container.duration is not None:
                duration_ns = int(container.duration * 1000)
            if container.streams.video:
                video = container.streams.video[0]
                width = video.width
                height = video.height
                if video.average_rate is not None:
                    frame_rate = Timebase.from_rate(float(video.average_rate))
                if duration_ns is None and video.duration is not None:
                    duration_ns = int(Fraction(video.duration) * Fraction(video.time_base) * 1_000_000_000)
            if container.streams.audio:
                audio = container.streams.audio[0]
                audio_channels = audio.channels
                audio_sample_rate = audio.sample_rate
    except Exception as error:  # noqa: BLE001 - optional media probe
        probe_error = str(error)
    return MediaFingerprint(
        path=str(path),
        sha256=sha256,
        quick_hash=_quick_hash(path),
        size_bytes=path.stat().st_size,
        duration_ns=duration_ns,
        width=width,
        height=height,
        frame_rate=frame_rate,
        audio_channels=audio_channels,
        audio_sample_rate=audio_sample_rate,
        probe_error=probe_error,
    )
