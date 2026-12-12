"""XML graph extraction helpers for Adobe Premiere Pro (``.prproj``) files.

Separated from ``premiere.py`` to keep each module focused and well under the
repository size budget.
"""

from __future__ import annotations

import gzip
import io
import math
import re
import xml.etree.ElementTree as ET
from typing import Dict, Iterable, List, Optional, Tuple

from uep.interchange.adapters.json_draft import path_uri, speed_map
from uep.interchange.errors import AdapterParseError, ResourceLimitError
from uep.interchange.limits import ScanLimits
from uep.interchange.model.project import (
    CameraTrajectory,
    Crop,
    Effect,
    Keyframe,
    KeyframeCurve,
    OpaquePayload,
    SpeedMap,
    SpatialKeyframe,
    TimeRange,
    TimeValue,
    Timebase,
    Transform,
    Transition,
)

_NAMESPACE = re.compile(r"\{[^}]+\}")
_OBJECT_REF_KEYS = ("ObjectRef", "ObjectURef")
_TRACK_TAGS = (
    "VideoClipTrack",
    "AudioClipTrack",
    "VideoTrack",
    "AudioTrack",
    "Track",
    "ClipTrack",
)
_TICKS_PER_SECOND = 254_016_000_000


def local_tag(tag: str) -> str:
    return _NAMESPACE.sub("", tag)


def child_text(element: ET.Element, names: Iterable[str]) -> Optional[str]:
    wanted = set(names)
    for child in element.iter():
        if child is element:
            continue
        if local_tag(child.tag) in wanted and child.text and child.text.strip():
            return child.text.strip()
    return None


def direct_child_text(element: ET.Element, names: Iterable[str]) -> Optional[str]:
    wanted = set(names)
    for child in list(element):
        if local_tag(child.tag) in wanted and child.text and child.text.strip():
            return child.text.strip()
    return None


def parse_number(value: Optional[str], default: Optional[float] = None) -> Optional[float]:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_integer(value: Optional[str], default: Optional[int] = None) -> Optional[int]:
    number = parse_number(value)
    return int(number) if number is not None else default


def decompress_prproj(data: bytes, limits: Optional[ScanLimits] = None) -> bytes:
    if data.startswith(b"\x1f\x8b"):
        active_limits = limits or ScanLimits()
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                decoded = stream.read(active_limits.max_uncompressed_bytes + 1)
        except (OSError, EOFError) as error:
            raise AdapterParseError(f"invalid Premiere gzip payload: {error}") from error
        if len(decoded) > active_limits.max_uncompressed_bytes:
            raise ResourceLimitError(
                f"Premiere gzip payload exceeds {active_limits.max_uncompressed_bytes} bytes"
            )
        return decoded
    return data


def peek_prproj_header(data: bytes, max_bytes: int = 65536) -> str:
    if data.startswith(b"\x1f\x8b"):
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                sample = stream.read(max_bytes)
        except (OSError, EOFError):
            return ""
        return sample.decode("utf-8", errors="replace")
    return data[:max_bytes].decode("utf-8", errors="replace")


def object_index(root: ET.Element) -> Dict[str, List[ET.Element]]:
    """Index native IDs to candidates.

    Premiere IDs are not globally unique: an EditTextColumn and a TrackGroup
    can share the same numeric ObjectID.  Resolution therefore needs a tag
    preference, not a single ``dict`` value.
    """

    index: Dict[str, List[ET.Element]] = {}
    for element in root.iter():
        for key in ("ObjectID", "ObjectUID", "ID"):
            value = element.attrib.get(key)
            if not value:
                continue
            candidates = index.setdefault(value, [])
            if element not in candidates:
                candidates.append(element)
            prefix = value.split("_")[0]
            if prefix != value:
                prefix_candidates = index.setdefault(prefix, [])
                if element not in prefix_candidates:
                    prefix_candidates.append(element)
    return index


def pick_candidate(
    candidates: Optional[List[ET.Element]], preferred_tags: tuple[str, ...] = ()
) -> Optional[ET.Element]:
    if not candidates:
        return None
    if preferred_tags:
        for tag in preferred_tags:
            for candidate in candidates:
                if local_tag(candidate.tag) == tag:
                    return candidate
        return None
    return candidates[0]


def track_elements(sequence: ET.Element, objects: Dict[str, List[ET.Element]]) -> List[ET.Element]:
    """Resolve Premiere track groups before falling back to descendants.

    Real PRPROJ sequences reference ``VideoTrackGroup``/``AudioTrackGroup``
    objects through ``TrackGroup/Second`` refs; the track objects live outside
    the sequence element.
    """

    groups: List[ET.Element] = []
    for child in sequence.iter():
        if local_tag(child.tag) != "TrackGroup":
            continue
        second = next((item for item in child if local_tag(item.tag) == "Second"), None)
        reference = second.attrib.get("ObjectRef") if second is not None else None
        group = pick_candidate(objects.get(reference), ("AudioTrackGroup", "VideoTrackGroup")) if reference else None
        if group is not None:
            groups.append(group)
    tracks: List[ET.Element] = []
    seen: set[str] = set()
    for group in groups:
        for track_ref in group.iter():
            if local_tag(track_ref.tag) != "Track":
                continue
            reference = track_ref.attrib.get("ObjectRef") or track_ref.attrib.get("ObjectURef")
            track = pick_candidate(objects.get(reference), _TRACK_TAGS) if reference else None
            if track is None or local_tag(track.tag) not in _TRACK_TAGS:
                continue
            track_id = (
                track.attrib.get("ObjectID")
                or track.attrib.get("ObjectUID")
                or reference
                or str(id(track))
            )
            if track_id in seen:
                continue
            seen.add(track_id)
            tracks.append(track)
    if tracks:
        return tracks
    return [element for element in sequence.iter() if local_tag(element.tag) in _TRACK_TAGS]


def resolve_reference(
    element: ET.Element,
    objects: Dict[str, List[ET.Element]],
    preferred_tags: tuple[str, ...] = (),
) -> Optional[ET.Element]:
    for key in _OBJECT_REF_KEYS:
        value = element.attrib.get(key)
        if value:
            resolved = pick_candidate(objects.get(value), preferred_tags)
            if resolved is not None:
                return resolved
            resolved = pick_candidate(objects.get(value.split("_")[0]), preferred_tags)
            if resolved is not None:
                return resolved
    for child in element.iter():
        if child is element:
            continue
        for key in ("ObjectRef", "ObjectURef"):
            value = child.attrib.get(key)
            if value:
                resolved = pick_candidate(objects.get(value), preferred_tags)
                if resolved is not None:
                    return resolved
                resolved = pick_candidate(objects.get(value.split("_")[0]), preferred_tags)
                if resolved is not None:
                    return resolved
        if local_tag(child.tag) in _OBJECT_REF_KEYS and child.text:
            value = child.text.strip()
            resolved = pick_candidate(objects.get(value), preferred_tags)
            if resolved is not None:
                return resolved
            resolved = pick_candidate(objects.get(value.split("_")[0]), preferred_tags)
            if resolved is not None:
                return resolved
    return None


def media_path_from_element(
    element: ET.Element,
    objects: Optional[Dict[str, List[ET.Element]]] = None,
    depth: int = 0,
) -> Optional[str]:
    direct = child_text(
        element,
        (
            "FilePath",
            "MediaPath",
            "ActualMediaFilePath",
            "FullPath",
            "Path",
            "URL",
            "OriginalPath",
        ),
    )
    if direct or objects is None or depth > 8:
        return direct
    for key in ("SubClip", "Clip", "Source", "Media", "MediaRef", "File"):
        value = element.attrib.get(key)
        if not value:
            continue
        resolved = pick_candidate(
            objects.get(value),
            ("SubClip", "Clip", "Source", "Media", "MediaRef", "File"),
        ) or pick_candidate(
            objects.get(value.split("_")[0]),
            ("SubClip", "Clip", "Source", "Media", "MediaRef", "File"),
        )
        if resolved is not None:
            found = media_path_from_element(resolved, objects, depth + 1)
            if found:
                return found
    for child in element:
        resolved = resolve_reference(
            child,
            objects,
            (
                "SubClip",
                "AudioClip",
                "VideoClip",
                "AudioMediaSource",
                "VideoMediaSource",
                "Clip",
                "Source",
                "Media",
                "MediaRef",
                "File",
            ),
        )
        if resolved is not None:
            found = media_path_from_element(resolved, objects, depth + 1)
            if found:
                return found
    return None


def sequence_timebase(
    sequence: ET.Element, values: List[int], group_frame_rate: Optional[int] = None
) -> Timebase:
    timebase = parse_integer(direct_child_text(sequence, ("Timebase", "TicksPerFrame")))
    if timebase and timebase > 0:
        return Timebase(num=timebase)
    # Premiere stores clip ranges in 254016000000 ticks/second.  A track
    # group's FrameRate field is not a frame rate and must not win here.
    if (
        values and max(abs(value) for value in values) > 1_000_000_000
    ) or (group_frame_rate and group_frame_rate > 1_000_000_000):
        return Timebase(num=_TICKS_PER_SECOND)
    frame_rate = parse_number(direct_child_text(sequence, ("FrameRate", "Framerate")))
    if frame_rate and 0 < frame_rate < 1_000:
        return Timebase.from_rate(frame_rate)
    return Timebase(num=24)


def build_time_range(start: int, end: int, timebase: Timebase) -> TimeRange:
    if end <= start:
        end = start + 1
    return TimeRange(
        start=TimeValue(value=start, timebase=timebase),
        duration=TimeValue(value=end - start, timebase=timebase),
    )


def premiere_uri(value: str) -> str:
    return path_uri(value) or value


def float_attr(element: ET.Element, names: Iterable[str], default: float) -> float:
    value = child_text(element, names)
    number = parse_number(value)
    return default if number is None else number


def extract_transform(element: ET.Element) -> Transform:
    return Transform(
        position_x=float_attr(element, ("PositionX", "PosX", "X"), 0.0),
        position_y=float_attr(element, ("PositionY", "PosY", "Y"), 0.0),
        scale_x=float_attr(element, ("ScaleX", "Scale"), 1.0),
        scale_y=float_attr(element, ("ScaleY", "Scale"), 1.0),
        rotation_deg=float_attr(element, ("Rotation", "Rotate", "Angle"), 0.0),
        anchor_x=float_attr(element, ("AnchorX",), 0.0),
        anchor_y=float_attr(element, ("AnchorY",), 0.0),
        opacity=float_attr(element, ("Opacity",), 1.0),
    )


def extract_crop(element: ET.Element) -> Crop:
    return Crop(
        left=float_attr(element, ("CropLeft", "Left"), 0.0),
        right=float_attr(element, ("CropRight", "Right"), 0.0),
        top=float_attr(element, ("CropTop", "Top"), 0.0),
        bottom=float_attr(element, ("CropBottom", "Bottom"), 0.0),
    )


def extract_speed(element: ET.Element) -> SpeedMap:
    value = parse_number(child_text(element, ("Speed", "TimeScale", "Rate")))
    if value is None:
        return SpeedMap()
    return speed_map(value)


def extract_effects(element: ET.Element, source_version: Optional[str]) -> Tuple[List[Effect], List[OpaquePayload]]:
    effects: List[Effect] = []
    opaque: List[OpaquePayload] = []
    for index, child in enumerate(element.iter()):
        if child is element or local_tag(child.tag) not in ("Effect", "VideoEffect", "AudioEffect", "Component"):
            continue
        name = child_text(child, ("Name", "DisplayName", "EffectName")) or local_tag(child.tag)
        effect_id = child.attrib.get("ObjectID") or f"effect_{index}"
        parameters = {
            local_tag(item.tag): (item.text or "").strip()
            for item in child.iter()
            if item is not child and item.text and item.text.strip()
        }
        raw = ET.tostring(child, encoding="utf-8")
        payload = OpaquePayload.from_bytes(
            payload_id=effect_id,
            node_type="premiere_effect",
            vendor="Adobe",
            data=raw,
            media_type="application/xml",
            source_version=source_version,
            description="Premiere effect preserved without a confirmed target mapping",
        ).model_copy(update={"raw_data": raw})
        opaque.append(payload)
        effects.append(
            Effect(
                effect_id=effect_id,
                name=name,
                vendor="Adobe",
                effect_type=local_tag(child.tag),
                parameters=parameters,
                opaque_payload=payload,
            )
        )
    return effects, opaque


def extract_keyframes(element: ET.Element, timebase: Timebase) -> List[KeyframeCurve]:
    curves: Dict[str, List[Keyframe]] = {}
    for child in element.iter():
        if child is element or local_tag(child.tag) not in ("Keyframe", "KeyFrame"):
            continue
        property_name = child_text(child, ("Property", "Name", "PropertyName")) or "value"
        time = parse_integer(child_text(child, ("Time", "TimeOffset", "Position"))) or 0
        value = parse_number(child_text(child, ("Value", "Scalar")))
        if value is None:
            continue
        curves.setdefault(property_name, []).append(
            Keyframe(time=TimeValue(value=time, timebase=timebase), value=value)
        )
    return [
        KeyframeCurve(curve_id=f"curve_{index}", property=name, keyframes=sorted(values, key=lambda item: item.time.value))
        for index, (name, values) in enumerate(curves.items())
    ]


def extract_transitions(element: ET.Element, timebase: Timebase) -> List[Transition]:
    transitions: List[Transition] = []
    for index, child in enumerate(element.iter()):
        if child is element or local_tag(child.tag) not in ("Transition", "TransitionItem"):
            continue
        duration = parse_integer(child_text(child, ("Duration", "Length")), 1) or 1
        transitions.append(
            Transition(
                transition_id=child.attrib.get("ObjectID") or f"transition_{index}",
                name=child_text(child, ("Name", "DisplayName")) or "Transition",
                transition_type=child_text(child, ("Type", "TransitionType")) or "unknown",
                duration=TimeValue(value=duration, timebase=timebase),
            )
        )
    return transitions


def extract_camera_trajectory(element: ET.Element) -> Optional[CameraTrajectory]:
    keyframes: List[SpatialKeyframe] = []
    for child in element.iter():
        if local_tag(child.tag) not in ("CameraKeyframe", "PanoramaKeyframe", "SpatialKeyframe"):
            continue
        time_ns = parse_integer(child_text(child, ("Time", "MediaTime", "TimeNs")))
        yaw = parse_number(child_text(child, ("Yaw", "YawDegrees")))
        pitch = parse_number(child_text(child, ("Pitch", "PitchDegrees")))
        roll = parse_number(child_text(child, ("Roll", "RollDegrees")))
        fov = parse_number(child_text(child, ("Fov", "FOV", "HFov")))
        quaternion_text = child_text(child, ("Quaternion", "QuaternionWXYZ"))
        if quaternion_text:
            try:
                quaternion = [float(value) for value in quaternion_text.replace(",", " ").split()]
            except ValueError:
                quaternion = []
        else:
            from uep.spatial import quaternion_from_euler

            quaternion = quaternion_from_euler(
                yaw_rad=math.radians(yaw or 0.0),
                pitch_rad=math.radians(pitch or 0.0),
                roll_rad=math.radians(roll or 0.0),
            ).tolist()
        if len(quaternion) != 4 or time_ns is None or fov is None:
            continue
        keyframes.append(
            SpatialKeyframe(
                media_time_ns=max(0, time_ns),
                quaternion_wxyz=quaternion,
                hfov_rad=max(0.01, min(3.13, math.radians(fov) if fov > 3.2 else fov)),
            )
        )
    if not keyframes:
        return None
    return CameraTrajectory(
        trajectory_id=element.attrib.get("ObjectID", "premiere_camera"),
        name="Premiere Virtual Camera",
        projection="equirectangular",
        keyframes=sorted(keyframes, key=lambda item: item.media_time_ns),
    )
