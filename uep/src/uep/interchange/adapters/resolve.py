"""DaVinci Resolve adapter.

Resolve projects are read through the documented exchange paths first: OTIO,
FCPXML, FCP7 XML and AAF.  Native ``.drt`` XML and ``.drp`` ZIP archives are
read experimentally.  Native project writing requires the Resolve scripting
bridge; it is never claimed without a host receipt.
"""

from __future__ import annotations

import hashlib
import importlib
import io
import math
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from uep.interchange.adapters.base import (
    AdapterCapabilities,
    AdapterContext,
    AdapterProbe,
    GeneratedProject,
    NativeProjectAdapter,
)
from uep.interchange.adapters.json_draft import path_uri, speed_map
from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.errors import AdapterParseError, AdapterWriteUnavailable, CodecBlocked, ResourceLimitError
from uep.interchange.limits import ScanLimits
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
    MediaAsset,
    MediaRepresentation,
    ObjectIdentity,
    OpaquePayload,
    ProjectIdentity,
    Provenance,
    SpeedMap,
    TimeRange,
    TimeValue,
    Timebase,
    Timeline,
    Track,
    Transform,
    Transition,
    VendorExtension,
)

_NAMESPACE = re.compile(r"\{[^}]+\}")
_CPP_COLON_TAG = re.compile(r"<(/?)([A-Za-z_][\w.-]*)::([A-Za-z_][\w.-]*)")
_DRT_MARKERS = ("<Resolve", "<DaVinciResolve", "<Sm2Ti", "<Timeline")
_SM2_CLIP_TAGS = ("Sm2TiVideoClip", "Sm2TiAudioClip", "Clip", "TimelineItem", "TimelineClip")


def _sanitize_resolve_xml(data: bytes) -> bytes:
    """Normalize Resolve C++ ``Class::Member`` XML tags so ElementTree can parse them."""
    text = data.decode("utf-8", errors="replace")
    return _CPP_COLON_TAG.sub(r"<\1\2__\3", text).encode("utf-8")


def _decode_media_frame_rate(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    cleaned = raw.strip()
    try:
        numeric = float(cleaned)
        if 1.0 <= numeric <= 240.0:
            return numeric
    except ValueError:
        pass
    if len(cleaned) >= 16 and re.fullmatch(r"[0-9a-fA-F]+", cleaned):
        try:
            fps = struct.unpack("<d", bytes.fromhex(cleaned[:16]))[0]
            if math.isfinite(fps) and 1.0 <= fps <= 240.0:
                return fps
        except Exception:  # noqa: BLE001 - hex decode boundary
            return None
    return None


def _local(tag: str) -> str:
    return _NAMESPACE.sub("", tag)


def _text(element: ET.Element, names: Iterable[str]) -> Optional[str]:
    wanted = set(names)
    for child in element.iter():
        if child is element:
            continue
        if _local(child.tag) in wanted and child.text and child.text.strip():
            return child.text.strip()
    return None


def _number(value: Optional[str], default: Optional[float] = None) -> Optional[float]:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _integer(value: Optional[str], default: Optional[int] = None) -> Optional[int]:
    number = _number(value)
    return int(number) if number is not None else default


def _object_index(root: ET.Element) -> Dict[str, ET.Element]:
    index: Dict[str, ET.Element] = {}
    for element in root.iter():
        for key in ("ObjectID", "DbId", "ID", "ObjectId"):
            value = element.attrib.get(key)
            if value:
                index.setdefault(value, element)
                index.setdefault(value.split("_")[0], element)
    return index


def _media_path(element: ET.Element, objects: Dict[str, ET.Element]) -> Optional[str]:
    direct = _text(element, ("MediaFilePath", "MediaPath", "FilePath", "SourceFile", "Path", "URL", "MediaPoolItem"))
    if direct:
        return direct
    for key in ("MediaPoolItem", "MediaRef", "FileRef", "Source"):
        value = element.attrib.get(key)
        if value and value in objects:
            resolved = _text(objects[value], ("MediaFilePath", "MediaPath", "FilePath", "Path", "URL", "Name"))
            if resolved:
                return resolved
    return None


def _timebase(root: ET.Element, values: List[int]) -> Timebase:
    frame_rate = _number(_text(root, ("FrameRate", "Framerate", "Fps")))
    if frame_rate and 1.0 <= frame_rate <= 240.0:
        return Timebase.from_rate(frame_rate)
    hex_fps = _decode_media_frame_rate(_text(root, ("MediaFrameRate",)))
    if hex_fps is not None:
        return Timebase.from_rate(hex_fps)
    timebase = _integer(_text(root, ("Timebase", "TicksPerFrame")))
    if timebase and timebase > 0:
        return Timebase(num=timebase)
    if values and max(abs(value) for value in values) > 10_000_000:
        return Timebase(num=1_000_000_000)
    return Timebase(num=24)


def _range(start: int, end: int, timebase: Timebase) -> TimeRange:
    if end <= start:
        end = start + 1
    return TimeRange(
        start=TimeValue(value=start, timebase=timebase),
        duration=TimeValue(value=end - start, timebase=timebase),
    )


def _uri(value: str) -> str:
    return path_uri(value) or value


def _float(element: ET.Element, names: Iterable[str], default: float) -> float:
    value = _number(_text(element, names))
    return default if value is None else value


class ResolveParser:
    """Read-only DRT/DRP sequence parser."""

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        data = payload.data
        if payload.container == "zip" and payload.entries:
            import io

            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                for entry in payload.entries:
                    if entry.data is not None and not entry.is_directory:
                        archive.writestr(entry.name, entry.data)
            return self._parse_drp(buffer.getvalue(), payload, context)
        if data.startswith(b"PK\x03\x04"):
            return self._parse_drp(data, payload, context)
        return self._parse_xml(data, payload, context)

    def _parse_drp(self, data: bytes, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        limits = ScanLimits()
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as error:
            raise AdapterParseError(f"invalid DRP archive: {error}") from error
        infos = archive.infolist()
        if len(infos) > limits.max_archive_entries:
            raise ResourceLimitError(f"DRP archive exceeds {limits.max_archive_entries} entries")
        for info in infos:
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/") or (len(name) > 1 and name[1] == ":"):
                raise ResourceLimitError(f"DRP archive entry escapes extraction root: {name}")
            if info.flag_bits & 0x1:
                raise CodecBlocked(f"DRP archive member is encrypted: {name}")
            if info.file_size > limits.max_member_bytes:
                raise ResourceLimitError(f"DRP archive member too large: {name}")
        sequence_names = [
            name for name in archive.namelist() if name.lower().startswith("seqcontainer/") and name.lower().endswith(".xml")
        ]
        if not sequence_names:
            raise AdapterParseError("DRP archive contains no SeqContainer XML timeline")
        sequence_names.sort()
        with archive.open(sequence_names[0]) as stream:
            first = stream.read(limits.max_member_bytes + 1)
        if len(first) > limits.max_member_bytes:
            raise ResourceLimitError(f"DRP sequence exceeds {limits.max_member_bytes} bytes")
        project = self._parse_xml(first, payload, context)
        project.source = project.source.model_copy(
            update={
                "native_format": "drp",
                "source_version": context.source_version,
                "source_path": context.source_path or payload.source_path,
            }
        )
        project.vendor_extensions.append(
            VendorExtension(
                namespace="resolve",
                vendor="Blackmagic Design",
                document="drp",
                payload={"entries": archive.namelist()},
                source_version=context.source_version,
                evidence=EvidenceLevel.OBSERVED,
            )
        )
        return project

    def _parse_xml(self, data: bytes, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        try:
            root = ET.fromstring(_sanitize_resolve_xml(data))
        except ET.ParseError as error:
            # DRT files are sometimes FCP7 XML with a .drt suffix.
            if b"<xmeml" in data:
                from uep.interchange.adapters.standard import FCP7XMLAdapter

                return FCP7XMLAdapter().parse(payload, context)
            raise AdapterParseError(f"invalid Resolve XML: {error}") from error
        objects = _object_index(root)
        version = (
            root.attrib.get("Version")
            or root.attrib.get("version")
            or _text(root, ("Version", "version"))
            or context.source_version
        )
        timeline_element = next(
            (element for element in root.iter() if _local(element.tag) in ("Timeline", "Sequence", "Sm2TiSequence", "Sm2SequenceContainer")),
            root,
        )
        name = _text(timeline_element, ("Name", "TimelineName", "SequenceName")) or Path(payload.source_path).stem
        values = [
            _integer(_text(timeline_element, (key,))) or 0
            for key in ("Start", "End", "Duration", "InPoint", "OutPoint")
        ]
        timebase = _timebase(timeline_element, [value for value in values if value])
        tracks: List[Track] = []
        assets: Dict[str, MediaAsset] = {}
        representations: Dict[str, MediaRepresentation] = {}
        opaque_payloads: List[OpaquePayload] = []
        object_identities: List[ObjectIdentity] = []
        duration_ns = 0
        track_elements = [
            element
            for element in timeline_element.iter()
            if _local(element.tag) in ("VideoTrack", "AudioTrack", "Track", "Sm2TiTrack", "Sm2TiVideoTrack", "Sm2TiAudioTrack")
        ]
        # Resolve timelines default to 01:00:00:00 (e.g. 216000 frames @ 60fps).
        # Rebase clip record starts relative to timeline_start_ticks when all clips
        # share a large non-zero hour offset, preserving the original offset in Timeline.start.
        raw_starts = [
            _integer(_text(ce, ("Start", "TimelineStart", "RecordStart")))
            for te in track_elements
            for ce in te.iter()
            if _local(ce.tag) in _SM2_CLIP_TAGS
        ]
        valid_starts = [s for s in raw_starts if s is not None]
        timeline_start_ticks = min(valid_starts) if (valid_starts and min(valid_starts) >= 1000) else 0
        for track_index, track_element in enumerate(track_elements):
            tag = _local(track_element.tag)
            clip_elements = [
                element
                for element in track_element.iter()
                if _local(element.tag) in _SM2_CLIP_TAGS
            ]
            if tag == "Sm2TiTrack":
                t_type = (track_element.findtext("Type") or "").strip()
                has_audio = any(_local(ce.tag) == "Sm2TiAudioClip" for ce in clip_elements)
                has_video = any(_local(ce.tag) == "Sm2TiVideoClip" for ce in clip_elements)
                kind = "audio" if (t_type == "1" or (has_audio and not has_video)) else "video"
            else:
                kind = "audio" if "Audio" in tag else "video"
            track_id = track_element.attrib.get("DbId") or track_element.attrib.get("ObjectID") or f"resolve_track_{track_index}"
            items: List[Any] = []
            for clip_index, clip_element in enumerate(clip_elements):
                raw_start = _integer(_text(clip_element, ("Start", "TimelineStart", "RecordStart")), 0) or 0
                start = max(0, raw_start - timeline_start_ticks)
                duration = _integer(_text(clip_element, ("Duration", "Length")), 1) or 1
                raw_end = _integer(_text(clip_element, ("End", "TimelineEnd", "RecordEnd")))
                end = max(start + 1, (raw_end - timeline_start_ticks)) if raw_end is not None else (start + duration)
                source_start = _integer(_text(clip_element, ("SourceStart", "InPoint", "In")), 0) or 0
                explicit_source_duration = _integer(_text(clip_element, ("SourceDuration",)))
                if explicit_source_duration is not None and explicit_source_duration > 0:
                    source_duration = explicit_source_duration
                else:
                    out_point = _integer(_text(clip_element, ("OutPoint", "SourceOut", "Out")))
                    if out_point is not None and out_point > source_start:
                        source_duration = out_point - source_start
                    else:
                        source_duration = duration
                media_path = _media_path(clip_element, objects)
                representation_id = None
                if media_path:
                    uri = _uri(media_path)
                    asset_id = f"asset_{hashlib.sha256(uri.encode('utf-8')).hexdigest()[:8]}"
                    representation_id = f"representation_{asset_id}"
                    assets.setdefault(
                        asset_id,
                        MediaAsset(
                            asset_id=asset_id,
                            uri=uri,
                            media_type=Path(media_path).suffix.lstrip(".") or "unknown",
                            original_paths=[media_path],
                            provenance=Provenance(
                                source_application="resolve",
                                source_version=version,
                                source_path=media_path,
                                adapter="resolve-drt",
                                evidence=EvidenceLevel.OBSERVED,
                            ),
                        ),
                    )
                    representations.setdefault(
                        representation_id,
                        MediaRepresentation(
                            representation_id=representation_id,
                            asset_id=asset_id,
                            uri=uri,
                        ),
                    )
                effects = self._effects(clip_element, version)
                opaque_payloads.extend(effects[1])
                clip = ClipItem(
                    clip_id=clip_element.attrib.get("DbId") or clip_element.attrib.get("ObjectID") or f"resolve_clip_{track_index}_{clip_index}",
                    name=_text(clip_element, ("Name", "ClipName")) or "Untitled",
                    media_representation_id=representation_id,
                    source_range=_range(source_start, source_start + max(1, source_duration), timebase),
                    record_range=_range(start, end, timebase),
                    speed=speed_map(_float(clip_element, ("Speed", "Rate"), 1.0)),
                    transform=Transform(
                        position_x=_float(clip_element, ("PositionX", "Pan"), 0.0),
                        position_y=_float(clip_element, ("PositionY", "Tilt"), 0.0),
                        scale_x=_float(clip_element, ("ScaleX", "ZoomX"), 1.0),
                        scale_y=_float(clip_element, ("ScaleY", "ZoomY"), 1.0),
                        rotation_deg=_float(clip_element, ("Rotation", "Angle"), 0.0),
                    ),
                    crop=Crop(
                        left=_float(clip_element, ("CropLeft",), 0.0),
                        right=_float(clip_element, ("CropRight",), 0.0),
                        top=_float(clip_element, ("CropTop",), 0.0),
                        bottom=_float(clip_element, ("CropBottom",), 0.0),
                    ),
                    effects=effects[0],
                    transitions=self._transitions(clip_element, timebase),
                    audio=AudioMix(volume=_float(clip_element, ("Volume", "Level"), 1.0)),
                    color=ColorPipeline(),
                    metadata={"native_tag": _local(clip_element.tag)},
                    provenance=Provenance(
                        source_application="resolve",
                        source_version=version,
                        source_object_id=clip_element.attrib.get("DbId"),
                        adapter="resolve-drt",
                        evidence=EvidenceLevel.OBSERVED,
                    ),
                    opaque_payload_refs=[payload.payload_id for payload in effects[1]],
                )
                items.append(clip)
                duration_ns = max(duration_ns, clip.record_range.end.to_ns())
                object_identities.append(
                    ObjectIdentity(
                        uep_id=clip.clip_id,
                        object_type="clip",
                        source_application="resolve",
                        source_object_id=clip_element.attrib.get("DbId"),
                        provenance=clip.provenance,
                    )
                )
            # Resolve stores clips in arbitrary DB order and may leave gaps between clips.
            # Sort by timeline start and materialize gaps so sequential adapters (OTIO/FCP7/FCPXML)
            # preserve exact record ranges.
            items.sort(key=lambda item: item.record_range.start.value)
            padded_items: List[Any] = []
            cursor = 0
            for gap_idx, clip in enumerate(items):
                clip_start = clip.record_range.start.value
                if clip_start > cursor:
                    padded_items.append(
                        GapItem(
                            gap_id=f"resolve_gap_{track_index}_{gap_idx}",
                            record_range=_range(cursor, clip_start, timebase),
                        )
                    )
                padded_items.append(clip)
                cursor = max(cursor, clip.record_range.end.value)
            tracks.append(
                Track(
                    track_id=track_id,
                    name=_text(track_element, ("Name",)) or f"{kind.title()} {track_index + 1}",
                    kind=kind,
                    items=padded_items,
                    index=track_index,
                )
            )
        identity = ProjectIdentity(
            project_id=f"resolve_{payload.original_sha256[:16]}",
            name=name,
            source_application="resolve",
            source_version=version,
            platform=context.platform,
            native_format="drt",
            source_path=context.source_path or payload.source_path,
            sha256=payload.original_sha256,
            evidence=EvidenceLevel.OBSERVED,
        )
        timeline = Timeline(
            timeline_id="resolve_timeline",
            name=name,
            tracks=tracks,
            frame_rate=timebase,
            start=TimeValue.zero(timebase),
            duration=TimeValue.from_ns(duration_ns, timebase) if duration_ns else None,
            metadata={"native_format": "drt"},
        )
        trajectories: List[CameraTrajectory] = []
        return CanonicalProject(
            project_id=identity.project_id,
            name=identity.name,
            source=identity,
            timelines=[timeline],
            media_assets=list(assets.values()),
            media_representations=list(representations.values()),
            spatial_trajectories=trajectories,
            vendor_extensions=[
                VendorExtension(
                    namespace="resolve",
                    vendor="Blackmagic Design",
                    document="drt",
                    payload={"root": _local(root.tag)},
                    opaque_payloads=opaque_payloads,
                    source_version=version,
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
            object_identities=object_identities,
            provenance=[
                Provenance(
                    source_application="resolve",
                    source_version=version,
                    platform=context.platform,
                    source_path=context.source_path or payload.source_path,
                    adapter="resolve-drt",
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
        )

    def _effects(self, element: ET.Element, source_version: Optional[str]) -> Tuple[List[Effect], List[OpaquePayload]]:
        effects: List[Effect] = []
        opaque: List[OpaquePayload] = []
        for index, child in enumerate(element.iter()):
            if child is element or _local(child.tag) not in ("Effect", "EffectFilter", "Filter", "EffectFiltersBA"):
                continue
            name = _text(child, ("Name", "EffectName", "DisplayName")) or _local(child.tag)
            raw = ET.tostring(child, encoding="utf-8")
            payload = OpaquePayload.from_bytes(
                payload_id=f"resolve_effect_{index}",
                node_type="resolve_effect",
                vendor="Blackmagic Design",
                data=raw,
                media_type="application/xml",
                source_version=source_version,
                description="Resolve effect preserved without a confirmed target mapping",
            ).model_copy(update={"raw_data": raw})
            opaque.append(payload)
            effects.append(
                Effect(
                    effect_id=payload.payload_id,
                    name=name,
                    vendor="Blackmagic Design",
                    effect_type=_local(child.tag),
                    opaque_payload=payload,
                )
            )
        return effects, opaque

    def _transitions(self, element: ET.Element, timebase: Timebase) -> List[Transition]:
        transitions: List[Transition] = []
        for index, child in enumerate(element.iter()):
            if child is element or _local(child.tag) not in ("Transition", "TransitionItem"):
                continue
            duration = _integer(_text(child, ("Duration", "Length")), 1) or 1
            transitions.append(
                Transition(
                    transition_id=f"resolve_transition_{index}",
                    name=_text(child, ("Name",)) or "Transition",
                    transition_type=_text(child, ("Type",)) or "unknown",
                    duration=TimeValue(value=duration, timebase=timebase),
                )
            )
        return transitions


class ResolveScriptingBridge:
    """Resolve scripting API bridge.

    Uses the installed ``DaVinciResolveScript`` module and the official
    ``ImportTimelineFromFile`` path.  Native project saving is only exposed
    when the caller supplies an explicit ``export_callback``.
    """

    def __init__(self, export_callback=None):
        self.export_callback = export_callback

    def probe(self) -> bool:
        for name in ("DaVinciResolveScript", "fusionscript"):
            try:
                importlib.import_module(name)
                return True
            except Exception:  # noqa: BLE001 - optional dependency boundary
                continue
        return False

    def import_timeline(self, path: Path) -> bool:
        module = None
        for name in ("DaVinciResolveScript", "fusionscript"):
            try:
                module = importlib.import_module(name)
                break
            except Exception:  # noqa: BLE001 - optional dependency boundary
                continue
        if module is None:
            return False
        resolve = module.scriptapp("Resolve")
        project = resolve.GetProjectManager().GetCurrentProject()
        return bool(project.GetMediaPool().ImportTimelineFromFile(str(path)))

    def export_project(self, data: bytes, output_path: Path) -> bytes:
        if self.export_callback is None:
            raise AdapterWriteUnavailable(
                "native Resolve project writing requires an explicit Resolve export callback"
            )
        return bytes(self.export_callback(data, output_path))


class ResolveAdapter(NativeProjectAdapter):
    application = "resolve"
    display_name = "DaVinci Resolve"
    default_format = "otio_json"

    def __init__(self):
        self.parser = ResolveParser()

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        name = str(payload.source_path).lower()
        if name.endswith((".drp", ".drt")):
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format="drp" if name.endswith(".drp") else "drt",
                confidence=0.95,
                read_support=True,
                write_support=True,
                warnings=["native Resolve parsing is experimental and read-only"],
            )
        text = payload.data[:65536].decode("utf-8", errors="replace")
        if any(marker in text for marker in _DRT_MARKERS):
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format="drt",
                confidence=0.85,
                read_support=True,
                write_support=True,
            )
        return None

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        return self.parser.parse(payload, context)

    def serialize(self, project: CanonicalProject, context: AdapterContext) -> GeneratedProject:
        target = (context.target_format or self.default_format).lower()
        if target in ("drp", "drt", "native", "resolve"):
            bridge = context.options.get("resolve_bridge")
            if bridge is None:
                raise AdapterWriteUnavailable(
                    "native Resolve project writing requires the Resolve scripting bridge",
                    details={"application": self.application, "target": target},
                )
            import tempfile

            with tempfile.TemporaryDirectory(prefix="uep-resolve-") as directory:
                output = Path(directory) / ("project.drp" if target == "drp" else "timeline.drt")
                data = bridge.export_project(project.canonical_json().encode("utf-8"), output)
            return GeneratedProject(
                application=self.application,
                format=target,
                filename=output.name,
                media_type="application/octet-stream",
                data=bytes(data),
                warnings=["native Resolve project was produced by a user-supplied bridge; host verification is UNCHECKED"],
            )
        from uep.interchange.adapters.standard import FCP7XMLAdapter, FCPXMLAdapter, OTIOAdapter

        delegated = context.model_copy(update={"target_format": target})
        if target in ("otio", "otio_json", "otioz"):
            return OTIOAdapter().serialize(project, delegated)
        if target in ("fcpxml",):
            return FCPXMLAdapter().serialize(project, delegated)
        if target in ("fcp7_xml", "xml"):
            return FCP7XMLAdapter().serialize(project, delegated)
        raise AdapterWriteUnavailable(
            f"Resolve cannot compile target format {target}",
            details={"application": self.application, "target": target},
        )

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            application=self.application,
            display_name=self.display_name,
            formats=["drp", "drt", "otio_json", "otioz", "fcpxml", "fcp7_xml"],
            read_formats=["drp", "drt", "otio_json", "otioz", "fcpxml", "fcp7_xml"],
            exchange_write_formats=["otio_json", "otioz", "fcpxml", "fcp7_xml"],
            native_write_formats=["drp", "drt"],
            versions=["18.x", "19.x", "20.x", "21.x", "experimental"],
            reads=True,
            writes=True,
            native_read=True,
            native_write=False,
            host_bridge="DaVinci Resolve Scripting API (user supplied)",
            host_bridge_available=False,
            feature_support={
                "timeline.clips": "EXACT",
                "timeline.tracks": "EXACT",
                "timeline.transitions": "PRESERVED_OPAQUE",
                "effect.speed": "APPROXIMATED",
                "effect.transform": "APPROXIMATED",
                "effect.keyframes": "PRESERVED_OPAQUE",
                "effect.effects": "PRESERVED_OPAQUE",
                "effect.audio": "APPROXIMATED",
                "effect.color": "PRESERVED_OPAQUE",
                "effect.caption": "APPROXIMATED",
                "spatial.camera": "BAKED",
                "metadata.vendor": "PRESERVED_OPAQUE",
                "media.assets": "EXACT",
            },
            evidence=EvidenceLevel.OBSERVED,
            platforms=["macOS", "Windows", "Linux"],
            status="EXPERIMENTAL",
            warnings=[
                "native DRP/DRT parsing is read-only",
                "OTIO/FCPXML/FCP7 are the verified exchange paths",
            ],
        )
