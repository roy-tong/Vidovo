"""Bidirectional OTIO bridge for the canonical project IR.

OTIO is the timeline core, not the whole model.  Effects, keyframes, color,
audio and spatial data survive in UEP metadata while the timeline structure
round-trips through standard OTIO objects.
"""

from __future__ import annotations

import copy
import json
import tempfile
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import opentimelineio as otio

from uep.interchange.adapters.otio_io import (
    UEP_INTEROP_KEY,
    UEP_METADATA_KEY,
    otio_from_canonical,
    plain_metadata as _plain,
    read_otio_payload,
    write_otio_timeline,
)
from uep.interchange.model.enums import EvidenceLevel
from uep.interchange.model.project import (
    AudioMix,
    CameraTrajectory,
    CanonicalProject,
    ClipItem,
    ColorPipeline,
    Crop,
    Effect,
    GapItem,
    Keyframe,
    KeyframeCurve,
    Marker,
    MediaAsset,
    MediaRepresentation,
    NestedItem,
    ObjectIdentity,
    OpaquePayload,
    ProjectIdentity,
    Provenance,
    SpeedMap,
    SpeedSegment,
    TimeRemapPoint,
    Timeline,
    TimeRange,
    TimeValue,
    Timebase,
    Track,
    Transform,
    Transition,
    TransitionItem,
    VendorExtension,
)

def _sha(value: str) -> str:
    import hashlib

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _fraction(value: float, max_denominator: int = 1000) -> Tuple[int, int]:
    fraction = Fraction(str(value)).limit_denominator(max_denominator)
    return fraction.numerator, fraction.denominator


def _timebase_from_timeline(timeline) -> Timebase:
    metadata_rate = timeline.metadata.get(UEP_METADATA_KEY, {}).get("frame_rate")
    if isinstance(metadata_rate, (int, float)) and metadata_rate > 0:
        return Timebase.from_rate(float(metadata_rate))
    rates: Counter = Counter()
    for track in timeline.tracks:
        for item in track:
            if hasattr(item, "range_in_parent"):
                try:
                    rate = item.range_in_parent().start_time.rate
                except Exception:  # noqa: BLE001 - OTIO structural edge
                    continue
                rates[round(float(rate), 6)] += 1
    if rates:
        return Timebase.from_rate(rates.most_common(1)[0][0])
    return Timebase(num=24)


def _metadata_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if hasattr(value, "items"):
        try:
            return {str(key): _plain(item) for key, item in value.items()}
        except (TypeError, ValueError):
            return {}
    return {}


def _safe_model(model, value: Any, default):
    if not isinstance(value, dict):
        return default
    try:
        return model(**value)
    except (TypeError, ValueError):
        return default


def _media_for_reference(
    media_reference,
    *,
    source_application: str,
    source_version: Optional[str],
) -> Tuple[Optional[MediaAsset], Optional[MediaRepresentation], List[Provenance]]:
    if media_reference is None or isinstance(media_reference, otio.schema.MissingReference):
        return None, None, []
    target_url = getattr(media_reference, "target_url", None)
    if not target_url and not isinstance(media_reference, otio.schema.GeneratorReference):
        return None, None, []
    metadata = _metadata_dict(media_reference.metadata)
    uep_metadata = _metadata_dict(metadata.get(UEP_METADATA_KEY, {}))
    uri = target_url or f"generator://{getattr(media_reference, 'generator_kind', 'unknown')}"
    asset_id = uep_metadata.get("asset_id") or f"asset_{_sha(uri)[:16]}"
    representation_id = uep_metadata.get("representation_id") or f"representation_{_sha(uri)[:16]}"
    sha256 = uep_metadata.get("sha256")
    if sha256 is not None and not (isinstance(sha256, str) and len(sha256) == 64):
        sha256 = None
    available_range = getattr(media_reference, "available_range", None)
    duration_ns = None
    frame_rate = None
    if available_range is not None:
        duration_ns = max(0, TimeValue.from_otio(available_range.duration).to_ns())
        frame_rate = Timebase.from_rate(float(available_range.duration.rate))
    width = uep_metadata.get("width")
    height = uep_metadata.get("height")
    media_type = uep_metadata.get("media_type") or Path(uri).suffix.lstrip(".") or "unknown"
    provenance = Provenance(
        source_application=source_application,
        source_version=source_version,
        source_object_id=uep_metadata.get("asset_id"),
        source_path=uri,
        adapter=f"{source_application}-otio-bridge",
        evidence=EvidenceLevel.OBSERVED,
    )
    asset = MediaAsset(
        asset_id=str(asset_id),
        uri=uri,
        media_type=str(media_type),
        sha256=sha256,
        duration_ns=duration_ns,
        width=int(width) if width else None,
        height=int(height) if height else None,
        frame_rate=frame_rate,
        original_paths=[uri],
        provenance=provenance,
    )
    representation = MediaRepresentation(
        representation_id=str(representation_id),
        asset_id=str(asset_id),
        kind=str(uep_metadata.get("representation_kind", "original")),
        uri=uri,
        sha256=sha256,
        duration_ns=duration_ns,
        width=int(width) if width else None,
        height=int(height) if height else None,
        frame_rate=frame_rate,
        metadata=metadata,
    )
    return asset, representation, [provenance]


def _effects_from_otio(item, source_application: str, source_version: Optional[str]) -> Tuple[SpeedMap, List[Effect], List[OpaquePayload]]:
    speed = SpeedMap()
    effects: List[Effect] = []
    opaque: List[OpaquePayload] = []
    for index, effect in enumerate(getattr(item, "effects", []) or []):
        name = getattr(effect, "name", "") or effect.__class__.__name__
        effect_type = getattr(effect, "effect_name", None) or effect.__class__.__name__
        if isinstance(effect, otio.schema.LinearTimeWarp):
            num, den = _fraction(float(effect.time_scalar))
            speed = speed.model_copy(update={"speed_num": abs(num), "speed_den": den, "reverse": num < 0})
            continue
        if effect_type == "FreezeFrame":
            speed = speed.model_copy(update={"speed_num": 1, "speed_den": 1})
            continue
        data = json.dumps(
            {
                "name": name,
                "effect_name": effect_type,
                "metadata": _metadata_dict(effect.metadata),
            },
            sort_keys=True,
        ).encode("utf-8")
        payload = OpaquePayload.from_bytes(
            payload_id=f"effect_{index}_{_sha(name)[:8]}",
            node_type="otio_effect",
            vendor=source_application,
            data=data,
            media_type="application/json",
            source_version=source_version,
            description="OTIO effect preserved without a native mapping",
        ).model_copy(update={"raw_data": data})
        opaque.append(payload)
        effects.append(
            Effect(
                effect_id=payload.payload_id,
                name=name,
                vendor=source_application,
                effect_type=effect_type,
                parameters=_metadata_dict(effect.metadata),
                opaque_payload=payload,
            )
        )
    metadata = _metadata_dict(getattr(item, "metadata", {}))
    uep = _metadata_dict(metadata.get(UEP_METADATA_KEY, {}))
    if isinstance(uep.get("speed"), dict):
        speed_payload = uep["speed"]
        segments = []
        for value in speed_payload.get("segments", []) if isinstance(speed_payload.get("segments"), list) else []:
            try:
                segments.append(SpeedSegment(**value))
            except (TypeError, ValueError):
                continue
        remaps = []
        for value in speed_payload.get("time_remap", []) if isinstance(speed_payload.get("time_remap"), list) else []:
            try:
                remaps.append(TimeRemapPoint(**value))
            except (TypeError, ValueError):
                continue
        speed = SpeedMap(
            speed_num=int(speed_payload.get("speed_num", 1)),
            speed_den=int(speed_payload.get("speed_den", 1)),
            reverse=bool(speed_payload.get("reverse", False)),
            segments=segments,
            time_remap=remaps,
        )
    return speed, effects, opaque


def _transform_from_metadata(metadata: Dict[str, Any]) -> Transform:
    uep = _metadata_dict(metadata.get(UEP_METADATA_KEY, {}))
    return _safe_model(Transform, uep.get("transform"), Transform())


def _crop_from_metadata(metadata: Dict[str, Any]) -> Crop:
    uep = _metadata_dict(metadata.get(UEP_METADATA_KEY, {}))
    return _safe_model(Crop, uep.get("crop"), Crop())


def _keyframes_from_metadata(metadata: Dict[str, Any]) -> List[KeyframeCurve]:
    uep = _metadata_dict(metadata.get(UEP_METADATA_KEY, {}))
    values = uep.get("keyframes", [])
    curves: List[KeyframeCurve] = []
    for value in values if isinstance(values, list) else []:
        if isinstance(value, dict):
            try:
                curves.append(KeyframeCurve(**value))
            except (TypeError, ValueError):
                continue
    return curves


def _clip_from_otio(
    item,
    *,
    record_range: TimeRange,
    source_range: TimeRange,
    source_application: str,
    source_version: Optional[str],
    media_representation_id: Optional[str],
) -> Tuple[ClipItem, Optional[MediaAsset], Optional[MediaRepresentation], List[OpaquePayload]]:
    speed, effects, opaque = _effects_from_otio(item, source_application, source_version)
    metadata = _metadata_dict(item.metadata)
    uep = _metadata_dict(metadata.get(UEP_METADATA_KEY, {}))
    keyframes = _keyframes_from_metadata(metadata)
    audio = _safe_model(AudioMix, uep.get("audio"), AudioMix())
    color = _safe_model(ColorPipeline, uep.get("color"), ColorPipeline())
    markers: List[Marker] = []
    for value in uep.get("markers", []) if isinstance(uep.get("markers"), list) else []:
        try:
            markers.append(Marker(**value))
        except (TypeError, ValueError):
            continue
    transitions: List[Transition] = []
    for value in uep.get("transitions", []) if isinstance(uep.get("transitions"), list) else []:
        try:
            transitions.append(Transition(**value))
        except (TypeError, ValueError):
            continue
    provenance = Provenance(
        source_application=source_application,
        source_version=source_version,
        source_object_id=uep.get("clip_id") or item.name,
        source_path=source_application,
        adapter=f"{source_application}-otio-bridge",
        evidence=EvidenceLevel.OBSERVED,
    )
    clip = ClipItem(
        clip_id=str(uep.get("clip_id") or f"clip_{_sha(str(item.name) + str(record_range.start.value))[:16]}"),
        name=item.name or "Untitled",
        media_representation_id=media_representation_id,
        source_range=source_range,
        record_range=record_range,
        speed=speed,
        transform=_transform_from_metadata(metadata),
        crop=_crop_from_metadata(metadata),
        effects=effects,
        transitions=transitions,
        audio=audio,
        color=color,
        keyframes=keyframes,
        markers=markers,
        metadata=metadata,
        provenance=provenance,
        opaque_payload_refs=[payload.payload_id for payload in opaque],
    )
    return clip, None, None, opaque


def _track_from_otio(
    track,
    *,
    index: int,
    source_application: str,
    source_version: Optional[str],
    assets: Dict[str, MediaAsset],
    representations: Dict[str, MediaRepresentation],
    opaque_payloads: List[OpaquePayload],
    object_identities: List[ObjectIdentity],
) -> Track:
    track_metadata = _metadata_dict(track.metadata)
    track_uep = _metadata_dict(track_metadata.get(UEP_METADATA_KEY, {}))
    track_id = str(track_uep.get("track_id") or f"track_{index + 1}")
    kind = {
        otio.schema.TrackKind.Video: "video",
        otio.schema.TrackKind.Audio: "audio",
    }.get(track.kind, "other")
    items: List[Any] = []
    for item_index, item in enumerate(track):
        record_range = TimeRange.from_otio(item.range_in_parent())
        if isinstance(item, otio.schema.Transition):
            duration = TimeValue.from_otio(
                (item.in_offset + item.out_offset) if item.in_offset and item.out_offset else record_range.duration
            )
            transition = Transition(
                transition_id=f"transition_{index}_{item_index}",
                name=item.name or "Transition",
                transition_type=str(item.transition_type),
                duration=duration,
                parameters=_metadata_dict(item.metadata),
            )
            items.append(
                TransitionItem(
                    record_range=record_range,
                    transition=transition,
                )
            )
            continue
        if isinstance(item, otio.schema.Gap):
            items.append(
                GapItem(
                    record_range=record_range,
                    gap_id=f"gap_{index}_{item_index}",
                    name=item.name or "Gap",
                )
            )
            continue
        if isinstance(item, (otio.schema.Track, otio.schema.Stack)):
            # OTIO objects are parented; cloning avoids "child already has a
            # parent" when a Stack is reduced to a canonical nested Timeline.
            if isinstance(item, otio.schema.Track):
                nested_tracks = [copy.deepcopy(item)]
            elif len(item) > 0 and all(isinstance(child, otio.schema.Track) for child in item):
                nested_tracks = [copy.deepcopy(child) for child in item]
            else:
                nested_track = otio.schema.Track(
                    name=item.name or "Nested", kind=otio.schema.TrackKind.Video
                )
                for child in item:
                    nested_track.append(copy.deepcopy(child))
                nested_tracks = [nested_track]
            nested = _timeline_from_otio(
                otio.schema.Timeline(
                    name=item.name or "Nested", tracks=nested_tracks
                ),
                source_application=source_application,
                source_version=source_version,
                assets=assets,
                representations=representations,
                opaque_payloads=opaque_payloads,
                object_identities=object_identities,
            )
            items.append(
                NestedItem(
                    record_range=record_range,
                    nested_id=f"nested_{index}_{item_index}",
                    name=item.name or "Nested Timeline",
                    timeline=nested,
                )
            )
            continue
        if not isinstance(item, otio.schema.Clip):
            continue
        source_range = (
            TimeRange.from_otio(item.source_range)
            if item.source_range is not None
            else record_range
        )
        asset, representation, _ = _media_for_reference(
            item.media_reference,
            source_application=source_application,
            source_version=source_version,
        )
        representation_id = None
        if asset is not None and representation is not None:
            assets.setdefault(asset.asset_id, asset)
            representations.setdefault(representation.representation_id, representation)
            representation_id = representation.representation_id
        clip, _, _, opaque = _clip_from_otio(
            item,
            record_range=record_range,
            source_range=source_range,
            source_application=source_application,
            source_version=source_version,
            media_representation_id=representation_id,
        )
        opaque_payloads.extend(opaque)
        items.append(clip)
        object_identities.append(
            ObjectIdentity(
                uep_id=clip.clip_id,
                object_type="clip",
                source_application=source_application,
                source_object_id=_metadata_dict(item.metadata).get("ObjectID"),
                provenance=clip.provenance,
            )
        )
    return Track(
        track_id=track_id,
        name=track.name or f"Track {index + 1}",
        kind=kind,
        items=items,
        enabled=not track_metadata.get("uep.disabled", False),
        locked=bool(track_metadata.get("uep.locked", False)),
        index=index,
        metadata=track_metadata,
    )


def _timeline_from_otio(
    timeline,
    *,
    source_application: str,
    source_version: Optional[str],
    assets: Dict[str, MediaAsset],
    representations: Dict[str, MediaRepresentation],
    opaque_payloads: List[OpaquePayload],
    object_identities: List[ObjectIdentity],
) -> Timeline:
    frame_rate = _timebase_from_timeline(timeline)
    metadata = _metadata_dict(timeline.metadata)
    uep = _metadata_dict(metadata.get(UEP_METADATA_KEY, {}))
    tracks = [
        _track_from_otio(
            track,
            index=index,
            source_application=source_application,
            source_version=source_version,
            assets=assets,
            representations=representations,
            opaque_payloads=opaque_payloads,
            object_identities=object_identities,
        )
        for index, track in enumerate(timeline.tracks)
    ]
    duration_ns = 0
    for track in tracks:
        for item in track.items:
            duration_ns = max(duration_ns, item.record_range.end.to_ns())
    return Timeline(
        timeline_id=str(uep.get("timeline_id") or f"timeline_{_sha(timeline.name or 'timeline')[:12]}"),
        name=timeline.name or "Timeline",
        tracks=tracks,
        frame_rate=frame_rate,
        start=TimeValue.zero(frame_rate),
        duration=TimeValue.from_ns(duration_ns, frame_rate) if duration_ns else None,
        metadata=metadata,
    )


def canonical_from_otio(
    timeline,
    *,
    source_application: str = "otio",
    source_version: Optional[str] = None,
    platform: Optional[str] = None,
    source_path: Optional[str] = None,
    source_sha256: Optional[str] = None,
) -> CanonicalProject:
    assets: Dict[str, MediaAsset] = {}
    representations: Dict[str, MediaRepresentation] = {}
    opaque_payloads: List[OpaquePayload] = []
    object_identities: List[ObjectIdentity] = []
    canonical_timeline = _timeline_from_otio(
        timeline,
        source_application=source_application,
        source_version=source_version,
        assets=assets,
        representations=representations,
        opaque_payloads=opaque_payloads,
        object_identities=object_identities,
    )
    timeline_metadata = _metadata_dict(timeline.metadata)
    spatial_payload = _metadata_dict(timeline_metadata.get(UEP_METADATA_KEY, {})).get(
        "spatial_trajectories", []
    )
    spatial: List[CameraTrajectory] = []
    for value in spatial_payload if isinstance(spatial_payload, list) else []:
        try:
            spatial.append(CameraTrajectory(**value))
        except (TypeError, ValueError):
            continue
    identity = ProjectIdentity(
        project_id=str(
            _metadata_dict(timeline.metadata).get(UEP_METADATA_KEY, {}).get("project_id")
            or f"project_{_sha(timeline.name or 'project')[:16]}"
        ),
        name=timeline.name or "Imported Project",
        source_application=source_application,
        source_version=source_version,
        platform=platform,
        native_format=source_application,
        source_path=source_path,
        sha256=source_sha256,
        evidence=EvidenceLevel.OBSERVED,
    )
    return CanonicalProject(
        project_id=identity.project_id,
        name=identity.name,
        source=identity,
        timelines=[canonical_timeline],
        media_assets=list(assets.values()),
        media_representations=list(representations.values()),
        spatial_trajectories=spatial,
        vendor_extensions=[
            VendorExtension(
                namespace="otio",
                vendor="OpenTimelineIO",
                document="timeline",
                payload=_metadata_dict(timeline.metadata),
                source_version=source_version,
                evidence=EvidenceLevel.OBSERVED,
            )
        ],
        object_identities=object_identities,
        provenance=[
            Provenance(
                source_application=source_application,
                source_version=source_version,
                platform=platform,
                source_path=source_path,
                adapter="otio-bridge",
                evidence=EvidenceLevel.OBSERVED,
            )
        ],
        metadata=_metadata_dict(timeline.metadata),
    )



def canonical_provenance(
    source_application: str,
    source_version: Optional[str],
    platform: Optional[str],
    source_path: Optional[str],
) -> Provenance:
    return Provenance(
        source_application=source_application,
        source_version=source_version,
        platform=platform,
        source_path=source_path,
        adapter="otio-bridge",
        evidence=EvidenceLevel.OBSERVED,
    )

__all__ = [
    "UEP_INTEROP_KEY",
    "UEP_METADATA_KEY",
    "canonical_from_otio",
    "canonical_provenance",
    "otio_from_canonical",
    "read_otio_payload",
    "write_otio_timeline",
]
