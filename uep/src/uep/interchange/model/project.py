"""Canonical project IR.

Design rules frozen by the interop ADR:

* OTIO is the timeline core; this model adds media, editing semantics, spatial
  trajectories, vendor payloads, provenance and object identity.
* Time is integer ticks at an explicit rational timebase.  No float seconds.
* Unknown native data is preserved as an opaque payload, never silently
  discarded and never silently treated as understood.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import Field, model_validator

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import EvidenceLevel, MappingStatus
from uep.interchange.model.timebase import TimeRange, TimeValue, Timebase


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class Provenance(InteropModel):
    """Where one canonical object came from and how strongly it is known."""

    source_application: str = "unknown"
    source_version: Optional[str] = None
    platform: Optional[str] = None
    source_object_id: Optional[str] = None
    source_path: Optional[str] = None
    adapter: Optional[str] = None
    evidence: EvidenceLevel = EvidenceLevel.UNKNOWN
    notes: List[str] = Field(default_factory=list)


class OpaquePayload(InteropModel):
    """Unknown native data preserved by reference.

    ``raw_payload_ref`` points at a sidecar file inside the interop package.
    The engine never claims to understand a payload with ``support_status``
    other than EXACT/APPROXIMATED.
    """

    payload_id: str
    node_type: str
    vendor: str
    effect_id: Optional[str] = None
    support_status: MappingStatus = MappingStatus.UNKNOWN
    raw_payload_ref: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    media_type: str = "application/octet-stream"
    source_version: Optional[str] = None
    size_bytes: int = Field(ge=0)
    description: Optional[str] = None
    raw_data: Optional[bytes] = Field(default=None, exclude=True)

    @classmethod
    def from_bytes(
        cls,
        payload_id: str,
        node_type: str,
        vendor: str,
        data: bytes,
        *,
        raw_payload_ref: Optional[str] = None,
        media_type: str = "application/octet-stream",
        source_version: Optional[str] = None,
        description: Optional[str] = None,
    ) -> "OpaquePayload":
        return cls(
            payload_id=payload_id,
            node_type=node_type,
            vendor=vendor,
            raw_payload_ref=raw_payload_ref or f"opaque/{payload_id}.bin",
            sha256=hashlib.sha256(data).hexdigest(),
            media_type=media_type,
            source_version=source_version,
            size_bytes=len(data),
            description=description,
        )


class MediaAsset(InteropModel):
    """A source media asset independent of any one application's Media ID."""

    asset_id: str
    uri: str
    media_type: str = "unknown"
    sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    size_bytes: Optional[int] = Field(default=None, ge=0)
    duration_ns: Optional[int] = Field(default=None, ge=0)
    width: Optional[int] = Field(default=None, gt=0)
    height: Optional[int] = Field(default=None, gt=0)
    frame_rate: Optional[Timebase] = None
    audio_channels: Optional[int] = Field(default=None, ge=0)
    audio_sample_rate: Optional[int] = Field(default=None, gt=0)
    proxy_of: Optional[str] = None
    original_paths: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    provenance: Optional[Provenance] = None


class MediaRepresentation(InteropModel):
    """A concrete representation of an asset (original, proxy, rendered shot)."""

    representation_id: str
    asset_id: str
    kind: Literal["original", "proxy", "spherical", "rendered_shot", "unknown"] = "original"
    uri: str
    sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    duration_ns: Optional[int] = Field(default=None, ge=0)
    width: Optional[int] = Field(default=None, gt=0)
    height: Optional[int] = Field(default=None, gt=0)
    frame_rate: Optional[Timebase] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class Transform(InteropModel):
    position_x: float = 0.0
    position_y: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    rotation_deg: float = 0.0
    anchor_x: float = 0.0
    anchor_y: float = 0.0
    opacity: float = 1.0

    def is_identity(self) -> bool:
        return (
            self.position_x == 0.0
            and self.position_y == 0.0
            and self.scale_x == 1.0
            and self.scale_y == 1.0
            and self.rotation_deg == 0.0
            and self.anchor_x == 0.0
            and self.anchor_y == 0.0
            and self.opacity == 1.0
        )


class Crop(InteropModel):
    left: float = 0.0
    right: float = 0.0
    top: float = 0.0
    bottom: float = 0.0

    def is_identity(self) -> bool:
        return self.left == 0.0 and self.right == 0.0 and self.top == 0.0 and self.bottom == 0.0


class SpeedSegment(InteropModel):
    record_range_ns: tuple[int, int]
    speed_num: int = Field(gt=0)
    speed_den: int = Field(default=1, gt=0)
    reverse: bool = False

    @property
    def ratio(self) -> float:
        return self.speed_num / self.speed_den


class TimeRemapPoint(InteropModel):
    record_time: TimeValue
    source_time: TimeValue


class SpeedMap(InteropModel):
    """Constant speed plus optional variable-speed curve."""

    speed_num: int = Field(default=1, gt=0)
    speed_den: int = Field(default=1, gt=0)
    reverse: bool = False
    preserve_pitch: bool = True
    segments: List[SpeedSegment] = Field(default_factory=list)
    time_remap: List[TimeRemapPoint] = Field(default_factory=list)

    @property
    def ratio(self) -> float:
        return self.speed_num / self.speed_den

    def is_identity(self) -> bool:
        return (
            self.speed_num == 1
            and self.speed_den == 1
            and not self.reverse
            and not self.segments
            and not self.time_remap
        )


class Keyframe(InteropModel):
    time: TimeValue
    value: Union[float, List[float]]
    interpolation: Literal["linear", "bezier", "hold", "constant"] = "linear"
    in_handle: Optional[List[float]] = None
    out_handle: Optional[List[float]] = None


class KeyframeCurve(InteropModel):
    curve_id: Optional[str] = None
    property: str
    keyframes: List[Keyframe] = Field(default_factory=list)
    extrapolation: Literal["constant", "linear", "loop"] = "constant"

    @model_validator(mode="after")
    def validate_keyframes(self) -> "KeyframeCurve":
        times = [keyframe.time.to_ns() for keyframe in self.keyframes]
        if times != sorted(times):
            raise ValueError("keyframe curve times must be non-decreasing")
        return self


class Effect(InteropModel):
    effect_id: str
    name: str
    vendor: str = "unknown"
    effect_type: str = "unknown"
    parameters: Dict[str, Any] = Field(default_factory=dict)
    keyframes: List[KeyframeCurve] = Field(default_factory=list)
    enabled: bool = True
    opaque_payload: Optional[OpaquePayload] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class Transition(InteropModel):
    transition_id: str
    name: str
    transition_type: str = "unknown"
    duration: TimeValue
    alignment: Literal["center", "start", "end"] = "center"
    parameters: Dict[str, Any] = Field(default_factory=dict)
    opaque_payload: Optional[OpaquePayload] = None


class AudioMix(InteropModel):
    volume: float = 1.0
    pan: float = 0.0
    muted: bool = False
    fade_in: Optional[TimeValue] = None
    fade_out: Optional[TimeValue] = None
    keyframes: List[KeyframeCurve] = Field(default_factory=list)

    def is_identity(self) -> bool:
        return (
            self.volume == 1.0
            and self.pan == 0.0
            and not self.muted
            and self.fade_in is None
            and self.fade_out is None
            and not self.keyframes
        )


class ColorPipeline(InteropModel):
    lut_path: Optional[str] = None
    cdl: Optional[Dict[str, Any]] = None
    primaries: Optional[str] = None
    transfer: Optional[str] = None
    matrix: Optional[str] = None
    keyframes: List[KeyframeCurve] = Field(default_factory=list)

    def is_identity(self) -> bool:
        return (
            self.lut_path is None
            and self.cdl is None
            and self.primaries is None
            and self.transfer is None
            and self.matrix is None
            and not self.keyframes
        )


class Caption(InteropModel):
    caption_id: str
    text: str
    start: TimeValue
    duration: TimeValue
    language: Optional[str] = None
    style: Dict[str, Any] = Field(default_factory=dict)


class Marker(InteropModel):
    marker_id: str
    name: str
    time: TimeValue
    duration: Optional[TimeValue] = None
    color: Optional[str] = None
    note: Optional[str] = None


class _ItemBase(InteropModel):
    record_range: TimeRange


class ClipItem(_ItemBase):
    item_type: Literal["clip"] = "clip"
    clip_id: str
    name: str
    media_representation_id: Optional[str] = None
    source_range: TimeRange
    enabled: bool = True
    speed: SpeedMap = Field(default_factory=SpeedMap)
    transform: Transform = Field(default_factory=Transform)
    crop: Crop = Field(default_factory=Crop)
    effects: List[Effect] = Field(default_factory=list)
    transitions: List[Transition] = Field(default_factory=list)
    audio: AudioMix = Field(default_factory=AudioMix)
    color: ColorPipeline = Field(default_factory=ColorPipeline)
    keyframes: List[KeyframeCurve] = Field(default_factory=list)
    markers: List[Marker] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    provenance: Optional[Provenance] = None
    opaque_payload_refs: List[str] = Field(default_factory=list)


class GapItem(_ItemBase):
    item_type: Literal["gap"] = "gap"
    gap_id: str
    name: str = "Gap"


class TransitionItem(_ItemBase):
    item_type: Literal["transition"] = "transition"
    transition: Transition


class NestedItem(_ItemBase):
    item_type: Literal["nested"] = "nested"
    nested_id: str
    name: str = "Nested Timeline"
    timeline: "Timeline"


TrackItem = Annotated[
    Union[ClipItem, GapItem, TransitionItem, NestedItem],
    Field(discriminator="item_type"),
]


class Track(InteropModel):
    track_id: str
    name: str
    kind: Literal["video", "audio", "subtitle", "other"] = "video"
    items: List[TrackItem] = Field(default_factory=list)
    enabled: bool = True
    locked: bool = False
    index: int = Field(default=0, ge=0)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    def clips(self) -> List[ClipItem]:
        return [item for item in self.items if isinstance(item, ClipItem)]


class Timeline(InteropModel):
    timeline_id: str
    name: str
    tracks: List[Track] = Field(default_factory=list)
    frame_rate: Timebase = Field(default_factory=Timebase)
    start: TimeValue = Field(default_factory=TimeValue.zero)
    duration: Optional[TimeValue] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_tracks(self) -> "Timeline":
        track_ids = [track.track_id for track in self.tracks]
        if len(track_ids) != len(set(track_ids)):
            raise ValueError("timeline track ids must be unique")
        return self

    def clips(self) -> List[ClipItem]:
        clips: List[ClipItem] = []
        for track in self.tracks:
            for item in track.items:
                if isinstance(item, ClipItem):
                    clips.append(item)
                elif isinstance(item, NestedItem):
                    clips.extend(item.timeline.clips())
        return clips

    def all_items(self) -> List[TrackItem]:
        items: List[TrackItem] = []
        for track in self.tracks:
            for item in track.items:
                items.append(item)
                if isinstance(item, NestedItem):
                    items.extend(item.timeline.all_items())
        return items


class SpatialKeyframe(InteropModel):
    media_time_ns: int = Field(ge=0)
    quaternion_wxyz: List[float] = Field(min_length=4, max_length=4)
    hfov_rad: float = Field(gt=0, lt=3.141592653589793)
    position: Optional[List[float]] = Field(default=None, min_length=3, max_length=3)
    interpolation: Literal["slerp", "linear", "hold"] = "slerp"

    @model_validator(mode="after")
    def normalize_quaternion(self) -> "SpatialKeyframe":
        norm = sum(component * component for component in self.quaternion_wxyz) ** 0.5
        if norm == 0:
            raise ValueError("camera quaternion must be non-zero")
        self.quaternion_wxyz = [component / norm for component in self.quaternion_wxyz]
        return self


class CameraTrajectory(InteropModel):
    trajectory_id: str
    name: str = "Virtual Camera"
    projection: Literal["equirectangular", "rectilinear", "unknown"] = "equirectangular"
    coordinate_frame: str = "stabilized_sphere"
    keyframes: List[SpatialKeyframe] = Field(default_factory=list)
    provenance: Optional[Provenance] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_keyframes(self) -> "CameraTrajectory":
        times = [keyframe.media_time_ns for keyframe in self.keyframes]
        if times != sorted(times) or len(times) != len(set(times)):
            raise ValueError("camera trajectory keyframes must have strictly increasing times")
        return self


class VendorExtension(InteropModel):
    namespace: str
    vendor: str
    document: str
    payload: Dict[str, Any] = Field(default_factory=dict)
    opaque_payloads: List[OpaquePayload] = Field(default_factory=list)
    source_version: Optional[str] = None
    evidence: EvidenceLevel = EvidenceLevel.UNKNOWN


class ObjectIdentity(InteropModel):
    """Permanent identity mapping between native objects and UEP objects.

    Names and paths are not identity.  Reused media, renamed clips and repeated
    references require a stable mapping table.
    """

    uep_id: str
    object_type: str
    source_application: Optional[str] = None
    source_object_id: Optional[str] = None
    target_application: Optional[str] = None
    target_object_id: Optional[str] = None
    provenance: Optional[Provenance] = None


class ProjectIdentity(InteropModel):
    project_id: str
    name: str
    source_application: str = "unknown"
    source_version: Optional[str] = None
    platform: Optional[str] = None
    native_format: Optional[str] = None
    source_path: Optional[str] = None
    sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    evidence: EvidenceLevel = EvidenceLevel.UNKNOWN


class CanonicalProject(InteropModel):
    schema_: Literal["uep.canonical-project/1"] = Field(
        default="uep.canonical-project/1", alias="schema"
    )
    project_id: str
    name: str
    source: ProjectIdentity
    timelines: List[Timeline] = Field(default_factory=list)
    media_assets: List[MediaAsset] = Field(default_factory=list)
    media_representations: List[MediaRepresentation] = Field(default_factory=list)
    spatial_trajectories: List[CameraTrajectory] = Field(default_factory=list)
    vendor_extensions: List[VendorExtension] = Field(default_factory=list)
    object_identities: List[ObjectIdentity] = Field(default_factory=list)
    provenance: List[Provenance] = Field(default_factory=list)
    revision: int = Field(default=1, ge=1)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_ids(self) -> "CanonicalProject":
        timeline_ids = [timeline.timeline_id for timeline in self.timelines]
        asset_ids = [asset.asset_id for asset in self.media_assets]
        representation_ids = [value.representation_id for value in self.media_representations]
        trajectory_ids = [value.trajectory_id for value in self.spatial_trajectories]
        for label, values in (
            ("timeline", timeline_ids),
            ("asset", asset_ids),
            ("representation", representation_ids),
            ("trajectory", trajectory_ids),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"{label} ids must be unique")
        return self

    # -- Convenience queries -------------------------------------------------

    @property
    def primary_timeline(self) -> Optional[Timeline]:
        return self.timelines[0] if self.timelines else None

    def timeline_by_id(self, timeline_id: str) -> Timeline:
        for timeline in self.timelines:
            if timeline.timeline_id == timeline_id:
                return timeline
        raise KeyError(f"unknown timeline: {timeline_id}")

    def all_clips(self) -> List[ClipItem]:
        return [clip for timeline in self.timelines for clip in timeline.clips()]

    def all_items(self) -> List[TrackItem]:
        items: List[TrackItem] = []
        for timeline in self.timelines:
            items.extend(timeline.all_items())
        return items

    def media_by_id(self) -> Dict[str, MediaAsset]:
        return {asset.asset_id: asset for asset in self.media_assets}

    def representation_by_id(self) -> Dict[str, MediaRepresentation]:
        return {value.representation_id: value for value in self.media_representations}

    def asset_for_representation(self, representation_id: str) -> Optional[MediaAsset]:
        representation = self.representation_by_id().get(representation_id)
        if representation is None:
            return None
        return self.media_by_id().get(representation.asset_id)

    def feature_inventory(self) -> Dict[str, int]:
        """Count how much of each editing feature the project contains."""

        clips = self.all_clips()
        tracks = [track for timeline in self.timelines for track in timeline.tracks]
        transitions = [
            item
            for item in self.all_items()
            if isinstance(item, (TransitionItem,))
        ]
        captions = []
        for item in self.all_items():
            if not isinstance(item, ClipItem):
                continue
            metadata = item.metadata or {}
            values = metadata.get("captions") or []
            captions.extend(values)
            if metadata.get("caption"):
                captions.append(metadata["caption"])
        return {
            "timeline.tracks": len(tracks),
            "timeline.clips": len(clips),
            "timeline.transitions": sum(len(clip.transitions) for clip in clips) + len(transitions),
            "effect.speed": sum(0 if clip.speed.is_identity() else 1 for clip in clips),
            "effect.transform": sum(0 if clip.transform.is_identity() else 1 for clip in clips),
            "effect.crop": sum(0 if clip.crop.is_identity() else 1 for clip in clips),
            "effect.keyframes": sum(len(clip.keyframes) + len(clip.effects) for clip in clips),
            "effect.effects": sum(len(clip.effects) for clip in clips),
            "effect.audio": sum(0 if clip.audio.is_identity() else 1 for clip in clips),
            "effect.color": sum(0 if clip.color.is_identity() else 1 for clip in clips),
            "effect.caption": len(captions),
            "effect.markers": sum(len(clip.markers) for clip in clips),
            "effect.multicam": sum(1 for clip in clips if clip.metadata.get("multicam")),
            "spatial.camera": len(self.spatial_trajectories),
            "metadata.vendor": len(self.vendor_extensions),
            "media.assets": len(self.media_assets),
        }

    def validate_references(self) -> List[str]:
        """Return dangling-reference diagnostics; never silently flatten."""

        issues: List[str] = []
        representations = self.representation_by_id()
        assets = self.media_by_id()
        for representation in self.media_representations:
            if representation.asset_id not in assets:
                issues.append(
                    f"representation {representation.representation_id} references missing asset {representation.asset_id}"
                )
        for clip in self.all_clips():
            if clip.media_representation_id and clip.media_representation_id not in representations:
                issues.append(
                    f"clip {clip.clip_id} references missing representation {clip.media_representation_id}"
                )
        return issues

    def canonical_json(self) -> str:
        return json.dumps(
            self.model_dump(mode="json", by_alias=True),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    def sha256(self) -> str:
        return _sha256_text(self.canonical_json())

    def with_revision(self, revision: int) -> "CanonicalProject":
        return self.model_copy(update={"revision": revision})


NestedItem.model_rebuild()
Timeline.model_rebuild()
CanonicalProject.model_rebuild()
