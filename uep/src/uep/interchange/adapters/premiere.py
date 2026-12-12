"""Adobe Premiere Pro adapter.

``.prproj`` is a GZIP-compressed UTF-8 XML object graph.  Reading is
deliberately experimental: the parser recovers sequences, tracks, clip
timings, media references, transforms, speed, effects and keyframes, while
unknown native nodes remain opaque payloads.  Native PRPROJ writing is only
available through an authorized Premiere UXP bridge.
"""

from __future__ import annotations

import hashlib
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

from uep.interchange.adapters.base import (
    AdapterCapabilities,
    AdapterContext,
    AdapterProbe,
    GeneratedProject,
    NativeProjectAdapter,
)
from uep.interchange.adapters.premiere_xml import (
    _OBJECT_REF_KEYS,
    build_time_range,
    child_text,
    decompress_prproj,
    extract_camera_trajectory,
    extract_crop,
    extract_effects,
    extract_keyframes,
    extract_speed,
    extract_transform,
    extract_transitions,
    float_attr,
    local_tag,
    media_path_from_element,
    object_index,
    parse_integer,
    peek_prproj_header,
    premiere_uri,
    resolve_reference,
    sequence_timebase,
    track_elements,
)
from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.errors import AdapterParseError, AdapterWriteUnavailable
from uep.interchange.model.enums import EvidenceLevel
from uep.interchange.model.project import (
    AudioMix,
    CameraTrajectory,
    CanonicalProject,
    ClipItem,
    ColorPipeline,
    MediaAsset,
    MediaRepresentation,
    ObjectIdentity,
    OpaquePayload,
    ProjectIdentity,
    Provenance,
    TimeValue,
    Timebase,
    Timeline,
    Track,
    VendorExtension,
)


class PrprojParser:
    """Read-only Premiere project parser with explicit evidence levels."""

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        data = decompress_prproj(payload.data)
        try:
            root = ET.fromstring(data)
        except ET.ParseError as error:
            raise AdapterParseError(f"invalid Premiere project XML: {error}") from error
        objects = object_index(root)
        version = root.attrib.get("Version") or child_text(root, ("Version",))
        platform = root.attrib.get("Platform") or child_text(root, ("Platform",))
        project_element = next(
            (element for element in root.iter() if local_tag(element.tag) in ("Project", "ProjectDocument")),
            root,
        )
        project_name = (
            child_text(project_element, ("Name", "ProjectName"))
            or child_text(root, ("Name", "ProjectName"))
            or Path(payload.source_path).stem
        )
        sequences = [
            element
            for element in root.iter()
            if local_tag(element.tag) in ("Sequence", "Timeline")
        ]
        if not sequences:
            sequences = [project_element]
        tracks: List[Track] = []
        assets: Dict[str, MediaAsset] = {}
        representations: Dict[str, MediaRepresentation] = {}
        opaque_payloads: List[OpaquePayload] = []
        trajectories: List[CameraTrajectory] = []
        object_identities: List[ObjectIdentity] = []
        timeline_id = "premiere_timeline"
        timeline_name = project_name
        timeline_rate = Timebase(num=24)
        timeline_duration_ns = 0
        for sequence_index, sequence in enumerate(sequences):
            values = [
                parse_integer(child_text(sequence, (name,))) or 0
                for name in ("Start", "End", "InPoint", "OutPoint", "Duration")
            ]
            group_frame_rate = None
            for group in root.iter():
                if local_tag(group.tag) in ("AudioTrackGroup", "VideoTrackGroup"):
                    group_frame_rate = parse_integer(
                        child_text(group, ("FrameRate", "Framerate"))
                    )
                    if group_frame_rate:
                        break
            timebase = sequence_timebase(
                sequence,
                [value for value in values if value],
                group_frame_rate=group_frame_rate,
            )
            timeline_rate = timebase
            timeline_name = child_text(sequence, ("Name", "SequenceName")) or project_name
            resolved_tracks = track_elements(sequence, objects)
            for track_index, track_element in enumerate(resolved_tracks):
                tag = local_tag(track_element.tag)
                media_type = child_text(track_element, ("MediaType", "TrackType")) or ""
                kind = "audio" if "Audio" in tag or "audio" in media_type.lower() else "video"
                track_id = (
                    track_element.attrib.get("ObjectID")
                    or f"premiere_track_{sequence_index}_{track_index}"
                )
                items: List[Any] = []
                clip_elements = [
                    child
                    for child in track_element.iter()
                    if local_tag(child.tag) in ("Clip", "ClipItem", "TrackItem")
                ]
                for clip_element in clip_elements:
                    clip = self._clip(
                        clip_element,
                        objects=objects,
                        timebase=timebase,
                        source_version=version,
                        assets=assets,
                        representations=representations,
                        opaque_payloads=opaque_payloads,
                        track_kind=kind,
                    )
                    items.append(clip)
                    object_identities.append(
                        ObjectIdentity(
                            uep_id=clip.clip_id,
                            object_type="clip",
                            source_application="premiere",
                            source_object_id=clip_element.attrib.get("ObjectID"),
                            provenance=clip.provenance,
                        )
                    )
                    timeline_duration_ns = max(timeline_duration_ns, clip.record_range.end.to_ns())
                tracks.append(
                    Track(
                        track_id=track_id,
                        name=child_text(track_element, ("Name",)) or f"{kind.title()} {track_index + 1}",
                        kind=kind,
                        items=items,
                        index=len(tracks),
                    )
                )
            trajectory = extract_camera_trajectory(sequence)
            if trajectory is not None:
                trajectories.append(trajectory)
        identity = ProjectIdentity(
            project_id=str(
                child_text(project_element, ("ProjectID", "ID"))
                or f"premiere_{payload.original_sha256[:16]}"
            ),
            name=project_name,
            source_application="premiere",
            source_version=version,
            platform=platform,
            native_format="prproj",
            source_path=context.source_path or payload.source_path,
            sha256=payload.original_sha256,
            evidence=EvidenceLevel.OBSERVED,
        )
        timeline = Timeline(
            timeline_id=timeline_id,
            name=timeline_name,
            tracks=tracks,
            frame_rate=timeline_rate,
            start=TimeValue.zero(timeline_rate),
            duration=TimeValue.from_ns(timeline_duration_ns, timeline_rate) if timeline_duration_ns else None,
            metadata={"native_format": "prproj", "sequence_count": len(sequences)},
        )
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
                    namespace="premiere",
                    vendor="Adobe",
                    document="prproj",
                    payload={"version": version, "sequence_count": len(sequences)},
                    opaque_payloads=opaque_payloads,
                    source_version=version,
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
            object_identities=object_identities,
            provenance=[
                Provenance(
                    source_application="premiere",
                    source_version=version,
                    platform=platform,
                    source_path=context.source_path or payload.source_path,
                    adapter="premiere-prproj",
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
        )

    def _clip(
        self,
        element: ET.Element,
        *,
        objects: Dict[str, List[ET.Element]],
        timebase: Timebase,
        source_version: Optional[str],
        assets: Dict[str, MediaAsset],
        representations: Dict[str, MediaRepresentation],
        opaque_payloads: List[OpaquePayload],
        track_kind: str,
    ) -> ClipItem:
        resolved_element = None
        if any(element.attrib.get(key) for key in _OBJECT_REF_KEYS):
            resolved_element = resolve_reference(
                element,
                objects,
                (
                    "AudioClipTrackItem",
                    "VideoClipTrackItem",
                    "AudioTrackItem",
                    "VideoTrackItem",
                    "Clip",
                    "ClipItem",
                    "TrackItem",
                ),
            )
        if resolved_element is not None:
            element = resolved_element
        start = parse_integer(child_text(element, ("Start", "TimelineStart", "RecordStart")), 0) or 0
        end = parse_integer(child_text(element, ("End", "TimelineEnd", "RecordEnd")))
        duration = parse_integer(child_text(element, ("Duration", "Length")))
        if end is None:
            end = start + (duration or 1)
        in_point = parse_integer(child_text(element, ("InPoint", "SourceIn", "In")))
        out_point = parse_integer(child_text(element, ("OutPoint", "SourceOut", "Out")))
        if in_point is None:
            in_point = 0
        if out_point is None:
            out_point = in_point + max(1, end - start)
        media_ref = resolve_reference(element, objects)
        media_path = media_path_from_element(media_ref, objects) if media_ref is not None else None
        if media_path is None:
            media_path = media_path_from_element(element, objects)
        representation_id = None
        if media_path:
            uri = premiere_uri(media_path)
            asset_id = f"asset_{hashlib.sha256(uri.encode('utf-8')).hexdigest()[:8]}"
            representation_id = f"representation_{asset_id}"
            if asset_id not in assets:
                assets[asset_id] = MediaAsset(
                    asset_id=asset_id,
                    uri=uri,
                    media_type=Path(media_path).suffix.lstrip(".") or "unknown",
                    original_paths=[media_path],
                    provenance=Provenance(
                        source_application="premiere",
                        source_version=source_version,
                        source_object_id=media_ref.attrib.get("ObjectID") if media_ref is not None else None,
                        source_path=media_path,
                        adapter="premiere-prproj",
                        evidence=EvidenceLevel.OBSERVED,
                    ),
                )
            if representation_id not in representations:
                representations[representation_id] = MediaRepresentation(
                    representation_id=representation_id,
                    asset_id=asset_id,
                    uri=uri,
                )
        effects, effect_opaque = extract_effects(element, source_version)
        opaque_payloads.extend(effect_opaque)
        name = child_text(element, ("Name", "ClipName"))
        if not name:
            subclip = resolve_reference(element, objects, ("SubClip",))
            if subclip is not None:
                name = child_text(subclip, ("Name",))
        return ClipItem(
            clip_id=element.attrib.get("ObjectID")
            or element.attrib.get("ObjectUID")
            or f"premiere_clip_{hashlib.sha256(f'{start}:{end}:{media_path}'.encode('utf-8')).hexdigest()[:8]}",
            name=name or "Untitled",
            media_representation_id=representation_id,
            source_range=build_time_range(in_point, out_point, timebase),
            record_range=build_time_range(start, end, timebase),
            speed=extract_speed(element),
            transform=extract_transform(element),
            crop=extract_crop(element),
            effects=effects,
            transitions=extract_transitions(element, timebase),
            keyframes=extract_keyframes(element, timebase),
            audio=AudioMix(volume=float_attr(element, ("Volume", "Level"), 1.0)),
            color=ColorPipeline(),
            metadata={
                "native_track_kind": track_kind,
                "native_tag": local_tag(element.tag),
            },
            provenance=Provenance(
                source_application="premiere",
                source_version=source_version,
                source_object_id=element.attrib.get("ObjectID"),
                adapter="premiere-prproj",
                evidence=EvidenceLevel.OBSERVED,
            ),
            opaque_payload_refs=[item.payload_id for item in effect_opaque],
        )


class PremiereUXPBridge:
    """Authorized Premiere UXP bridge.

    The bridge is an external process or plugin supplied by the user.  It reads
    a local project path and writes a native PRPROJ payload to stdout, or accepts
    a payload on stdin and writes the native project to the path in
    ``PREMIERE_UXP_OUTPUT``.  No Adobe SDK is bundled.
    """

    def __init__(self, command: List[str], *, timeout_seconds: int = 120):
        self.command = command
        self.timeout_seconds = timeout_seconds

    def probe(self) -> bool:
        return bool(self.command)

    def import_project(self, path: Path) -> bytes:
        completed = subprocess.run(
            [*self.command, "import", str(path)],
            check=False,
            capture_output=True,
            timeout=self.timeout_seconds,
        )
        if completed.returncode != 0:
            raise AdapterParseError(
                f"Premiere UXP bridge import failed: {completed.stderr.decode('utf-8', errors='replace')}"
            )
        return completed.stdout

    def export_project(self, data: bytes, output_path: Path) -> bytes:
        completed = subprocess.run(
            [*self.command, "export", str(output_path)],
            input=data,
            check=False,
            capture_output=True,
            timeout=self.timeout_seconds,
        )
        if completed.returncode != 0:
            raise AdapterWriteUnavailable(
                f"Premiere UXP bridge export failed: {completed.stderr.decode('utf-8', errors='replace')}"
            )
        return output_path.read_bytes()


class PremiereAdapter(NativeProjectAdapter):
    application = "premiere"
    display_name = "Adobe Premiere Pro"
    default_format = "fcp7_xml"

    def __init__(self):
        self.parser = PrprojParser()

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        name = str(payload.source_path).lower()
        header = peek_prproj_header(payload.data)
        if name.endswith(".prproj") or "<PremiereData" in header:
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format="prproj",
                version=None,
                confidence=0.95,
                read_support=True,
                write_support=True,
                warnings=["PRPROJ native parsing is experimental and read-only"],
            )
        return None

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        return self.parser.parse(payload, context)

    def serialize(self, project: CanonicalProject, context: AdapterContext) -> GeneratedProject:
        target = (context.target_format or self.default_format).lower()
        if target in ("prproj", "premiere", "native"):
            bridge = context.options.get("premiere_uxp_bridge")
            if bridge is None:
                raise AdapterWriteUnavailable(
                    "native PRPROJ writing requires an authorized Premiere UXP bridge",
                    details={"application": self.application, "target": target},
                )
            import tempfile

            with tempfile.TemporaryDirectory(prefix="uep-premiere-") as directory:
                output_path = Path(directory) / "project.prproj"
                data = (
                    bridge.export_project(project.canonical_json().encode("utf-8"), output_path)
                    if hasattr(bridge, "export_project")
                    else bridge(project, output_path)
                )
            return GeneratedProject(
                application=self.application,
                format="prproj",
                filename="project.prproj",
                media_type="application/x-premiere-project",
                data=bytes(data),
                warnings=["native PRPROJ was produced by a user-supplied UXP bridge; host verification is UNCHECKED"],
            )
        from uep.interchange.adapters.standard import FCP7XMLAdapter, FCPXMLAdapter, OTIOAdapter

        delegated = context.model_copy(update={"target_format": target})
        if target in ("fcp7_xml", "xml"):
            return FCP7XMLAdapter().serialize(project, delegated)
        if target == "fcpxml":
            return FCPXMLAdapter().serialize(project, delegated)
        if target in ("otio_json", "otio", "otioz"):
            return OTIOAdapter().serialize(project, delegated)
        raise AdapterWriteUnavailable(
            f"Premiere cannot compile target format {target}",
            details={"application": self.application, "target": target},
        )

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            application=self.application,
            display_name=self.display_name,
            formats=["prproj", "fcp7_xml", "fcpxml", "otio_json", "otioz"],
            read_formats=["prproj", "fcp7_xml", "fcpxml", "otio_json", "otioz"],
            exchange_write_formats=["fcp7_xml", "fcpxml", "otio_json", "otioz"],
            native_write_formats=["prproj"],
            versions=["26.x", "27.x", "experimental"],
            reads=True,
            writes=True,
            native_read=True,
            native_write=False,
            host_bridge="Adobe UXP (user supplied)",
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
            platforms=["macOS", "Windows"],
            status="EXPERIMENTAL",
            warnings=[
                "PRPROJ parsing is read-only and experimental",
                "effects, complex speed curves and multicam require target host verification",
                "native PRPROJ writing requires an authorized UXP bridge",
            ],
        )
