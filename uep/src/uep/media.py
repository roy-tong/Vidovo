from __future__ import annotations

from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Iterator, List, Optional

import av
import numpy as np

from uep.temporal import ClockAlignment


@dataclass(frozen=True)
class VideoFrame:
    rgb: np.ndarray
    pts_ticks: Optional[int]
    time_base: Optional[Fraction]
    media_time_ns: int


class SensorStream(ABC):
    @property
    @abstractmethod
    def status(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def read_range(self, start_ns: int, end_ns: int) -> List[dict]:
        raise NotImplementedError


class EmptySensorStream(SensorStream):
    @property
    def status(self) -> str:
        return "UNAVAILABLE"

    @property
    def clock_alignment(self) -> ClockAlignment:
        return ClockAlignment(source_clock="unavailable")

    def read_range(self, start_ns: int, end_ns: int) -> List[dict]:
        return []


class MediaStream(ABC):
    source_path: Path
    width: int
    height: int
    frame_rate: Fraction
    duration_ns: int
    has_audio: bool

    @abstractmethod
    def read_frame(self, media_time_ns: int) -> VideoFrame:
        raise NotImplementedError

    @abstractmethod
    def iter_frames(
        self, start_ns: int = 0, end_ns: Optional[int] = None
    ) -> Iterator[VideoFrame]:
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        raise NotImplementedError


class SphericalStream(MediaStream):
    projection: str = "equirectangular"
    reference_frame: str = "original_sphere"
    sensor_stream: SensorStream


class EquirectangularSphericalStream(SphericalStream):
    def __init__(self, source_path: Path, sensor_stream: Optional[SensorStream] = None):
        self.source_path = source_path.resolve()
        self._closed = False
        with av.open(str(self.source_path)) as container:
            if not container.streams.video:
                raise ValueError(f"no video stream: {self.source_path}")
            video = container.streams.video[0]
            self.width = video.width
            self.height = video.height
            if self.width != self.height * 2:
                raise ValueError(
                    f"equirectangular input must have a 2:1 aspect ratio, got {self.width}x{self.height}"
                )
            self.frame_rate = Fraction(video.average_rate)
            self.time_base = Fraction(video.time_base)
            self.duration_ns = self._stream_duration_ns(container, video)
            self.has_audio = bool(container.streams.audio)
            self.audio_sample_rate = (
                container.streams.audio[0].sample_rate if self.has_audio else None
            )
            self.audio_channels = container.streams.audio[0].channels if self.has_audio else None
            first_frame = next(container.decode(video=0), None)
            if first_frame is None:
                raise ValueError(f"video contains no decodable frames: {self.source_path}")
            self.first_pts = first_frame.pts if first_frame.pts is not None else 0
        self.sensor_stream = sensor_stream or EmptySensorStream()
        self._frame_cache = OrderedDict()

    def __enter__(self) -> "EquirectangularSphericalStream":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def close(self) -> None:
        self._closed = True

    @staticmethod
    def _stream_duration_ns(container, video) -> int:
        if video.duration is not None and video.time_base is not None:
            return round(Fraction(video.duration) * Fraction(video.time_base) * 1_000_000_000)
        if container.duration is not None:
            return container.duration * 1000
        raise ValueError("video duration is unavailable")

    def _check_open(self) -> None:
        if self._closed:
            raise ValueError("media stream is closed")

    def _media_time_ns(self, pts: Optional[int]) -> int:
        if pts is None:
            raise ValueError("frame without PTS is not supported by the indexed stream")
        return round(Fraction(pts - self.first_pts) * self.time_base * 1_000_000_000)

    def _seek_target_pts(self, media_time_ns: int) -> int:
        offset = Fraction(media_time_ns, 1_000_000_000) / self.time_base
        return self.first_pts + int(offset)

    def clear_frame_cache(self) -> None:
        self._frame_cache.clear()

    def read_frame(self, media_time_ns: int) -> VideoFrame:
        self._check_open()
        if media_time_ns in self._frame_cache:
            frame = self._frame_cache.pop(media_time_ns)
            self._frame_cache[media_time_ns] = frame
            return frame
        frame = self._read_frame_uncached(media_time_ns)
        self._frame_cache[media_time_ns] = frame
        if len(self._frame_cache) > 8:
            self._frame_cache.popitem(last=False)
        return frame

    def _read_frame_uncached(self, media_time_ns: int) -> VideoFrame:
        if media_time_ns < 0:
            raise ValueError("media time must be non-negative")
        with av.open(str(self.source_path)) as container:
            video = container.streams.video[0]
            if media_time_ns:
                container.seek(self._seek_target_pts(media_time_ns), stream=video, backward=True)
            candidate = None
            first_after = None
            for decoded in container.decode(video=0):
                frame = self._convert_frame(decoded)
                if frame.media_time_ns > media_time_ns:
                    first_after = frame
                    break
                candidate = frame
            if candidate is not None:
                return candidate
            if first_after is not None:
                return first_after
        raise ValueError(f"no frame available at {media_time_ns} ns")

    def iter_frames(
        self,
        start_ns: int = 0,
        end_ns: Optional[int] = None,
        output_width: Optional[int] = None,
        output_height: Optional[int] = None,
    ) -> Iterator[VideoFrame]:
        self._check_open()
        if start_ns < 0 or (end_ns is not None and end_ns <= start_ns):
            raise ValueError("frame range must be positive and non-empty")
        if (output_width is None) != (output_height is None):
            raise ValueError("output_width and output_height must be supplied together")
        if output_width is not None and (output_width <= 0 or output_height <= 0):
            raise ValueError("output frame dimensions must be positive")
        with av.open(str(self.source_path)) as container:
            video = container.streams.video[0]
            if start_ns:
                container.seek(self._seek_target_pts(start_ns), stream=video, backward=True)
            for decoded in container.decode(video=0):
                frame = self._convert_frame(decoded, output_width, output_height)
                if frame.media_time_ns < start_ns:
                    continue
                if end_ns is not None and frame.media_time_ns >= end_ns:
                    break
                yield frame

    def _convert_frame(
        self,
        decoded,
        output_width: Optional[int] = None,
        output_height: Optional[int] = None,
    ) -> VideoFrame:
        if output_width is not None:
            decoded = decoded.reformat(width=output_width, height=output_height, format="rgb24")
        return VideoFrame(
            rgb=decoded.to_ndarray(format="rgb24"),
            pts_ticks=decoded.pts,
            time_base=Fraction(decoded.time_base),
            media_time_ns=self._media_time_ns(decoded.pts),
        )
