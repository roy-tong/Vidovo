from __future__ import annotations
from dataclasses import MISSING as _LAZY_DEFAULT
import hashlib
import math
import re
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal, Optional, Sequence
import av
import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

def _file_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda : handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return f'sha256:{digest.hexdigest()}'

def _parse_rotation(video_stream) -> int:
    metadata = getattr(video_stream, 'metadata', None) or {}
    for key in ('rotate', 'rotation'):
        if key in metadata:
            try:
                return int(round(float(metadata[key]))) % 360
            except (TypeError, ValueError):
                pass
    for side in getattr(video_stream, 'side_data', None) or ():
        name = str(getattr(side, 'type', side)).upper()
        if 'DISPLAYMATRIX' in name:
            rot = getattr(side, 'rotation', None)
            if rot is not None:
                try:
                    return int(round(float(rot))) % 360
                except (TypeError, ValueError):
                    pass
    return 0

def probe_media_stream(path: Path) -> MediaProbeSummary:
    """L0: Probe container, codec, streams, dimensions, rotation, frame rate and duration."""
    path = path.resolve()
    if not path.is_file():
        return MediaProbeSummary(probe_error=f'file not found: {path}')
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        try:
            with Image.open(path) as img:
                (width, height) = img.size
                tags = {str(k): str(v)[:200] for (k, v) in (img.info or {}).items() if isinstance(v, (str, int, float))}
                return MediaProbeSummary(container=suffix.lstrip('.'), video_codec=str(img.format or suffix.lstrip('.')).lower(), width=width, height=height, display_width=width, display_height=height, frame_rate_num=1, frame_rate_den=1, duration_ns=0, stream_count=1, video_stream_count=1, video_stream_id=0, audio_stream_count=0, has_audio=False, pixel_format=img.mode, is_image=True, container_tags=tags)
        except Exception as exc:
            return MediaProbeSummary(container=suffix.lstrip('.'), is_image=True, probe_error=str(exc))
    try:
        with av.open(str(path)) as container:
            video_streams = list(container.streams.video)
            audio_streams = list(container.streams.audio)
            container_tags = {str(k): str(v) for (k, v) in (container.metadata or {}).items()}
            if not video_streams:
                return MediaProbeSummary(container=str(container.format.name if container.format else suffix.lstrip('.')), stream_count=len(container.streams), audio_stream_count=len(audio_streams), has_audio=bool(audio_streams), container_tags=container_tags, probe_error='no video stream found')
            video = video_streams[0]
            width = int(video.width or 0)
            height = int(video.height or 0)
            rotation = _parse_rotation(video)
            if rotation in (90, 270):
                (display_width, display_height) = (height, width)
            else:
                (display_width, display_height) = (width, height)
            avg_rate = video.average_rate or video.guessed_rate
            base_rate = getattr(video, 'base_rate', None)
            if avg_rate:
                fps = Fraction(avg_rate)
            elif base_rate:
                fps = Fraction(base_rate)
            else:
                fps = Fraction(0, 1)
            is_vfr = bool(avg_rate and base_rate and (abs(float(avg_rate) - float(base_rate)) / max(float(base_rate), 1e-06) > 0.05))
            if video.duration is not None and video.time_base is not None:
                duration_ns = max(0, round(Fraction(video.duration) * Fraction(video.time_base) * 1000000000))
            elif container.duration is not None:
                duration_ns = max(0, int(container.duration * 1000))
            else:
                duration_ns = 0
            stream_tags = {str(k): str(v) for (k, v) in (video.metadata or {}).items()}
            side_data_types = [str(getattr(item, 'type', item)) for item in getattr(video, 'side_data', None) or ()]
            codec_ctx = getattr(video, 'codec_context', None)
            color_space = str(getattr(codec_ctx, 'colorspace', '') or '') or None
            pixel_format = str(getattr(codec_ctx, 'pix_fmt', '') or '') or None
            return MediaProbeSummary(container=str(container.format.name if container.format else suffix.lstrip('.')), video_codec=str(codec_ctx.name) if codec_ctx else None, width=width, height=height, display_width=display_width, display_height=display_height, rotation_deg=rotation, frame_rate_num=fps.numerator, frame_rate_den=fps.denominator, duration_ns=duration_ns, stream_count=len(container.streams), video_stream_count=len(video_streams), video_stream_id=int(getattr(video, 'index', 0) or 0), audio_stream_count=len(audio_streams), has_audio=bool(audio_streams), is_vfr=is_vfr, color_space=color_space, pixel_format=pixel_format, is_image=False, container_tags=container_tags, stream_tags=stream_tags, side_data_types=side_data_types)
    except Exception as exc:
        return MediaProbeSummary(container=suffix.lstrip('.') or 'unknown', probe_error=str(exc))
