"""Shared low-level helpers for consumer JSON draft adapters.

Jianying and CapCut must not share a version matrix or assume format
compatibility.  They may share only primitive JSON/time helpers.
"""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from uep.interchange.model.project import (
    AudioMix,
    Keyframe,
    KeyframeCurve,
    SpeedMap,
    TimeRange,
    TimeValue,
    Timebase,
    Transform,
)

MICROSECONDS = Timebase(num=1_000_000)


def safe_json(text: str) -> Optional[dict]:
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def material_index(materials: Dict[str, Any]) -> Dict[str, dict]:
    index: Dict[str, dict] = {}
    for category, values in materials.items() if isinstance(materials, dict) else []:
        if not isinstance(values, list):
            continue
        for value in values:
            if isinstance(value, dict) and value.get("id"):
                entry = dict(value)
                entry["_category"] = category
                index[str(value["id"])] = entry
    return index


def microseconds(value: Any, default: int = 0) -> int:
    if isinstance(value, (int, float)):
        return int(round(value))
    if isinstance(value, str):
        try:
            return int(round(float(value)))
        except ValueError:
            return default
    return default


def time_range(start_us: int, duration_us: int) -> TimeRange:
    return TimeRange(
        start=TimeValue(value=max(0, int(start_us)), timebase=MICROSECONDS),
        duration=TimeValue(value=max(1, int(duration_us)), timebase=MICROSECONDS),
    )


def range_from_payload(value: Any, default_start: int = 0, default_duration: int = 1) -> Tuple[int, int]:
    if not isinstance(value, dict):
        return default_start, default_duration
    start = microseconds(value.get("start", value.get("offset", default_start)), default_start)
    duration = microseconds(value.get("duration", value.get("length", default_duration)), default_duration)
    return start, max(1, duration)


def speed_map(value: Any) -> SpeedMap:
    try:
        ratio = float(value)
    except (TypeError, ValueError):
        return SpeedMap()
    if ratio == 0:
        return SpeedMap()
    reverse = ratio < 0
    fraction = Fraction(str(abs(ratio))).limit_denominator(1000)
    if fraction.numerator <= 0:
        return SpeedMap()
    return SpeedMap(
        speed_num=fraction.numerator,
        speed_den=fraction.denominator,
        reverse=reverse,
    )


def transform_from_clip(clip: Any) -> Transform:
    if not isinstance(clip, dict):
        return Transform()
    transform = clip.get("transform", clip)
    if not isinstance(transform, dict):
        return Transform()
    return Transform(
        position_x=float(transform.get("x", transform.get("position_x", 0.0)) or 0.0),
        position_y=float(transform.get("y", transform.get("position_y", 0.0)) or 0.0),
        scale_x=float(transform.get("scale_x", transform.get("scale", 1.0)) or 1.0),
        scale_y=float(transform.get("scale_y", transform.get("scale", 1.0)) or 1.0),
        rotation_deg=float(transform.get("rotation", transform.get("rotate", 0.0)) or 0.0),
        anchor_x=float(transform.get("anchor_x", 0.0) or 0.0),
        anchor_y=float(transform.get("anchor_y", 0.0) or 0.0),
        opacity=float(transform.get("alpha", transform.get("opacity", 1.0)) or 1.0),
    )


def audio_mix(segment: Dict[str, Any]) -> AudioMix:
    return AudioMix(
        volume=float(segment.get("volume", 1.0) or 1.0),
        pan=float(segment.get("pan", 0.0) or 0.0),
        muted=not bool(segment.get("visible", True)),
        fade_in=TimeValue(value=microseconds(segment.get("fade_in")), timebase=MICROSECONDS)
        if segment.get("fade_in")
        else None,
        fade_out=TimeValue(value=microseconds(segment.get("fade_out")), timebase=MICROSECONDS)
        if segment.get("fade_out")
        else None,
    )


def keyframes_from_common(segment: Dict[str, Any]) -> List[KeyframeCurve]:
    curves: List[KeyframeCurve] = []
    common = segment.get("common_keyframes", [])
    if not isinstance(common, list):
        return curves
    for index, curve in enumerate(common):
        if not isinstance(curve, dict):
            continue
        property_name = str(curve.get("property_type", curve.get("property", f"curve_{index}")))
        points: List[Keyframe] = []
        values = curve.get("keyframe_list", curve.get("keyframes", []))
        for point in values if isinstance(values, list) else []:
            if not isinstance(point, dict):
                continue
            offset = microseconds(point.get("time_offset", point.get("time", 0)))
            raw_value = point.get("values", point.get("value", 0.0))
            if isinstance(raw_value, list) and len(raw_value) == 1:
                raw_value = raw_value[0]
            if isinstance(raw_value, (int, float)):
                points.append(Keyframe(time=TimeValue(value=offset, timebase=MICROSECONDS), value=float(raw_value)))
        if points:
            curves.append(KeyframeCurve(curve_id=f"curve_{index}", property=property_name, keyframes=sorted(points, key=lambda item: item.time.value)))
    return curves


def flatten_text_content(value: Any) -> str:
    if isinstance(value, str):
        parsed = safe_json(value)
        if parsed is not None:
            return flatten_text_content(parsed)
        return value
    if isinstance(value, dict):
        for key in ("text", "content", "title"):
            nested = value.get(key)
            if isinstance(nested, str):
                return nested
    return ""


def path_uri(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if "://" in value:
        return value
    # Windows UNC paths (\\server\share\file).
    if value.startswith("\\\\"):
        return "file://" + value.lstrip("\\").replace("\\", "/")
    # Windows drive paths are absolute but ``Path(...).as_uri()`` rejects them
    # on POSIX; preserve the drive letter in a file URI.
    if len(value) > 1 and value[1] == ":" and value[0].isalpha():
        return "file:///" + value.replace("\\", "/").lstrip("/")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = path.absolute()
    return path.as_uri()


def round_trip_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
