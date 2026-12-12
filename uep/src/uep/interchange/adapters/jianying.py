"""Jianying (CapCut China) draft adapter.

Plain ``draft_content.json`` / ``draft_info.json`` drafts are parsed with
microsecond time, tracks, segments, materials, speed, transforms, keyframes,
audio and text.  A non-plain draft is ``BLOCKED`` until an authorized codec
provider is explicitly registered; the adapter never decrypts or bypasses
access controls.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from uep.interchange.adapters.base import (
    AdapterCapabilities,
    AdapterContext,
    AdapterProbe,
    GeneratedProject,
    NativeProjectAdapter,
)
from uep.interchange.adapters.json_draft import (
    MICROSECONDS,
    audio_mix,
    flatten_text_content,
    keyframes_from_common,
    material_index,
    microseconds,
    path_uri,
    range_from_payload,
    safe_json,
    speed_map,
    time_range,
    transform_from_clip,
)
from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.errors import AdapterBlocked, AdapterParseError, AdapterWriteUnavailable
from uep.interchange.model.enums import EvidenceLevel
from uep.interchange.model.project import (
    CameraTrajectory,
    CanonicalProject,
    ClipItem,
    Effect,
    GapItem,
    MediaAsset,
    MediaRepresentation,
    ObjectIdentity,
    OpaquePayload,
    ProjectIdentity,
    Provenance,
    SpatialKeyframe,
    TimeValue,
    Timebase,
    Timeline,
    Track,
    Transition,
    VendorExtension,
)

_APP = "jianying"
_VERSION = "11.4"
_DRAFT_NAMES = ("draft_content.json", "draft_info.json")


def _native_media_path(uri: str) -> str:
    if not uri:
        return ""
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        decoded = unquote(parsed.path)
        if len(decoded) >= 3 and decoded[0] == "/" and decoded[2] == ":":
            return decoded[1:]
        return decoded
    return uri


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _track_kind(value: str) -> str:
    lowered = value.lower()
    if "audio" in lowered:
        return "audio"
    if "text" in lowered or "subtitle" in lowered:
        return "subtitle"
    return "video"


def _opaque(
    node_type: str,
    raw: Any,
    index: int,
    source_version: Optional[str],
    application: str = _APP,
) -> OpaquePayload:
    data = json.dumps(raw, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return OpaquePayload.from_bytes(
        payload_id=f"{application}_{node_type}_{index}",
        node_type=node_type,
        vendor=application.title(),
        data=data,
        media_type="application/json",
        source_version=source_version,
        description=f"{application} native node preserved without a confirmed target mapping",
    ).model_copy(update={"raw_data": data})


class JianyingParser:
    def __init__(
        self,
        fallback_loader: Optional[Callable[[Path], bytes]] = None,
        *,
        application: str = _APP,
        version: str = _VERSION,
    ):
        self.fallback_loader = fallback_loader
        self.application = application
        self.version = version

    def load_document(self, payload: DecodedPayload) -> Optional[dict]:
        text = payload.data.decode("utf-8-sig", errors="replace")
        if not text.lstrip().startswith(("{", "[")):
            return None
        document = safe_json(text)
        if document is None:
            return None
        if isinstance(document.get("draft"), dict):
            document = document["draft"]
        content = document.get("draft_content")
        if isinstance(content, str):
            nested = safe_json(content)
            return nested or document
        if isinstance(content, dict):
            return content
        return document

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        document = self.load_document(payload)
        if document is None and self.fallback_loader is not None:
            try:
                fallback = self.fallback_loader(Path(payload.source_path))
                document = safe_json(fallback.decode("utf-8-sig", errors="replace"))
            except Exception as error:  # noqa: BLE001 - external loader boundary
                raise AdapterBlocked(
                    f"authorized fallback loader failed: {error}",
                    details={"application": self.application},
                ) from error
        if document is None:
            raise AdapterBlocked(
                "non-plain Jianying draft requires an authorized codec provider; "
                "export a plain draft or register a legal local codec",
                details={"application": self.application, "source": payload.source_path},
            )
        materials = _as_dict(document.get("materials"))
        material_map = material_index(materials)
        fps = float(document.get("fps") or document.get("frame_rate") or 30.0)
        version = str(document.get("version") or document.get("draft_version") or context.source_version or self.version)
        assets: Dict[str, MediaAsset] = {}
        representations: Dict[str, MediaRepresentation] = {}
        tracks: List[Track] = []
        opaque_payloads: List[OpaquePayload] = []
        object_identities: List[ObjectIdentity] = []
        duration_us = microseconds(document.get("duration"), 0)
        for track_index, track_payload in enumerate(_as_list(document.get("tracks"))):
            if not isinstance(track_payload, dict):
                continue
            kind = _track_kind(str(track_payload.get("type", track_payload.get("track_type", "video"))))
            track_id = str(track_payload.get("id") or f"jianying_track_{track_index}")
            items: List[Any] = []
            cursor_us = 0
            segments = [value for value in _as_list(track_payload.get("segments")) if isinstance(value, dict)]
            segments.sort(key=lambda value: range_from_payload(value.get("target_timerange"))[0])
            for segment_index, segment in enumerate(segments):
                target_start, target_duration = range_from_payload(segment.get("target_timerange"))
                source_start, source_duration = range_from_payload(
                    segment.get("source_timerange"), 0, target_duration
                )
                if target_start > cursor_us:
                    items.append(
                        GapItem(
                            record_range=time_range(cursor_us, target_start - cursor_us),
                            gap_id=f"jianying_gap_{track_index}_{segment_index}",
                        )
                    )
                material_id = str(segment.get("material_id") or "")
                material = material_map.get(material_id, {})
                representation_id = self._register_material(
                    material_id,
                    material,
                    assets,
                    representations,
                    source_version=version,
                    source_path=context.source_path or payload.source_path,
                )
                effects, transitions, effect_opaque = self._material_effects(
                    segment, material_map, version
                )
                opaque_payloads.extend(effect_opaque)
                clip_id = str(segment.get("id") or f"jianying_clip_{track_index}_{segment_index}")
                caption_text = ""
                if kind == "subtitle" or material.get("_category") in ("texts", "text"):
                    caption_text = flatten_text_content(material.get("content") or material.get("text"))
                clip = ClipItem(
                    clip_id=clip_id,
                    name=str(
                        segment.get("name")
                        or material.get("material_name")
                        or material.get("name")
                        or ("Text" if caption_text else "Clip")
                    ),
                    media_representation_id=representation_id,
                    source_range=time_range(source_start, source_duration),
                    record_range=time_range(target_start, target_duration),
                    enabled=bool(segment.get("visible", True)),
                    speed=speed_map(segment.get("speed", 1.0)),
                    transform=transform_from_clip(segment.get("clip")),
                    effects=effects,
                    transitions=transitions,
                    audio=audio_mix(segment),
                    keyframes=keyframes_from_common(segment),
                    metadata={
                        "native_track_type": kind,
                        "material_id": material_id,
                        "material_category": material.get("_category"),
                        "caption": caption_text or None,
                        "render_index": segment.get("render_index"),
                    },
                    provenance=Provenance(
                        source_application=self.application,
                        source_version=version,
                        platform=context.platform,
                        source_object_id=clip_id,
                        adapter=f"{self.application}-draft",
                        evidence=EvidenceLevel.OBSERVED,
                    ),
                    opaque_payload_refs=[payload.payload_id for payload in effect_opaque],
                )
                items.append(clip)
                cursor_us = target_start + target_duration
                duration_us = max(duration_us, cursor_us)
                object_identities.append(
                    ObjectIdentity(
                        uep_id=clip_id,
                        object_type="clip",
                        source_application=self.application,
                        source_object_id=clip_id,
                        provenance=clip.provenance,
                    )
                )
            tracks.append(
                Track(
                    track_id=track_id,
                    name=str(track_payload.get("name") or f"{kind.title()} {track_index + 1}"),
                    kind=kind,
                    items=items,
                    enabled=bool(track_payload.get("visible", True)),
                    index=track_index,
                    metadata={"native_type": track_payload.get("type")},
                )
            )
        timeline = Timeline(
            timeline_id=str(document.get("draft_id") or "jianying_timeline"),
            name=str(document.get("draft_name") or Path(payload.source_path).stem),
            tracks=tracks,
            frame_rate=Timebase.from_rate(fps),
            start=TimeValue.zero(Timebase.from_rate(fps)),
            duration=TimeValue(value=max(1, duration_us), timebase=MICROSECONDS),
            metadata={
                "canvas_config": _as_dict(document.get("canvas_config")),
                "fps": fps,
                "native_format": "draft_content",
            },
        )
        identity = ProjectIdentity(
            project_id=str(document.get("draft_id") or f"{self.application}_{payload.original_sha256[:16]}"),
            name=timeline.name,
            source_application=self.application,
            source_version=version,
            platform=context.platform,
            native_format="draft_content",
            source_path=context.source_path or payload.source_path,
            sha256=payload.original_sha256,
            evidence=EvidenceLevel.OBSERVED,
        )
        spatial = self._spatial(document, timeline.timeline_id)
        return CanonicalProject(
            project_id=identity.project_id,
            name=identity.name,
            source=identity,
            timelines=[timeline],
            media_assets=list(assets.values()),
            media_representations=list(representations.values()),
            spatial_trajectories=spatial,
            vendor_extensions=[
                VendorExtension(
                    namespace=self.application,
                    vendor=self.application.title(),
                    document="draft_content",
                    payload={
                        "version": version,
                        "track_count": len(tracks),
                        "material_categories": sorted(materials.keys()) if isinstance(materials, dict) else [],
                    },
                    opaque_payloads=opaque_payloads,
                    source_version=version,
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
            object_identities=object_identities,
            provenance=[
                Provenance(
                    source_application=self.application,
                    source_version=version,
                    platform=context.platform,
                    source_path=context.source_path or payload.source_path,
                    adapter=f"{self.application}-draft",
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
        )

    def _register_material(
        self,
        material_id: str,
        material: Dict[str, Any],
        assets: Dict[str, MediaAsset],
        representations: Dict[str, MediaRepresentation],
        *,
        source_version: Optional[str],
        source_path: Optional[str],
    ) -> Optional[str]:
        uri = path_uri(material.get("path") or material.get("file_path"))
        if uri is None or not material_id:
            return None
        asset_id = f"{self.application}_asset_{material_id}"
        representation_id = f"{self.application}_representation_{material_id}"
        duration_us = microseconds(material.get("duration"), 0)
        fps = material.get("fps")
        assets.setdefault(
            asset_id,
            MediaAsset(
                asset_id=asset_id,
                uri=uri,
                media_type=str(material.get("type") or Path(uri).suffix.lstrip(".") or "unknown"),
                duration_ns=duration_us * 1000 if duration_us else None,
                width=int(material["width"]) if material.get("width") else None,
                height=int(material["height"]) if material.get("height") else None,
                original_paths=[str(material.get("path") or "")],
                metadata={"fps": fps, "material_category": material.get("_category")},
                provenance=Provenance(
                    source_application=self.application,
                    source_version=source_version,
                    source_path=source_path,
                    source_object_id=material_id,
                    adapter=f"{self.application}-draft",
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
                duration_ns=duration_us * 1000 if duration_us else None,
                width=int(material["width"]) if material.get("width") else None,
                height=int(material["height"]) if material.get("height") else None,
                metadata={"fps": fps},
            ),
        )
        return representation_id

    def _material_effects(
        self,
        segment: Dict[str, Any],
        material_map: Dict[str, dict],
        source_version: Optional[str],
    ) -> Tuple[List[Effect], List[Transition], List[OpaquePayload]]:
        effects: List[Effect] = []
        transitions: List[Transition] = []
        opaque: List[OpaquePayload] = []
        for index, reference in enumerate(_as_list(segment.get("extra_material_refs"))):
            material = material_map.get(str(reference))
            if material is None:
                continue
            category = str(material.get("_category", ""))
            duration_us = microseconds(material.get("duration"), 500_000)
            if "transition" in category.lower() or str(material.get("type", "")).lower() == "transition":
                transitions.append(
                    Transition(
                        transition_id=str(material.get("id") or f"jianying_transition_{index}"),
                        name=str(material.get("name") or "Transition"),
                        transition_type=str(material.get("type") or "transition"),
                        duration=TimeValue(value=max(1, duration_us), timebase=MICROSECONDS),
                        parameters=dict(material),
                    )
                )
                continue
            payload = _opaque("effect", material, index, source_version, self.application)
            opaque.append(payload)
            effects.append(
                Effect(
                    effect_id=payload.payload_id,
                    name=str(material.get("name") or material.get("type") or "Effect"),
                    vendor=self.application.title(),
                    effect_type=category or "effect",
                    parameters=dict(material),
                    opaque_payload=payload,
                )
            )
        return effects, transitions, opaque

    def _spatial(self, document: Dict[str, Any], timeline_id: str) -> List[CameraTrajectory]:
        view = document.get("view") or document.get("camera") or document.get("pano")
        if not isinstance(view, dict):
            return []
        keyframe_payload = view.get("keyframes") or view.get("keyframe_list") or []
        keyframes: List[SpatialKeyframe] = []
        for item in _as_list(keyframe_payload):
            if not isinstance(item, dict):
                continue
            time_us = microseconds(item.get("time", item.get("time_offset", 0)))
            quaternion = item.get("quaternion_wxyz") or item.get("quaternion")
            if not isinstance(quaternion, list) or len(quaternion) != 4:
                from uep.spatial import quaternion_from_euler

                quaternion = quaternion_from_euler(
                    yaw_rad=math.radians(float(item.get("yaw", 0.0) or 0.0)),
                    pitch_rad=math.radians(float(item.get("pitch", 0.0) or 0.0)),
                    roll_rad=math.radians(float(item.get("roll", 0.0) or 0.0)),
                ).tolist()
            fov = float(item.get("fov", item.get("hfov", 90.0)) or 90.0)
            keyframes.append(
                SpatialKeyframe(
                    media_time_ns=time_us * 1000,
                    quaternion_wxyz=[float(value) for value in quaternion],
                    hfov_rad=max(0.01, min(3.13, fov if fov <= 3.13 else math.radians(fov))),
                )
            )
        if not keyframes:
            return []
        return [
            CameraTrajectory(
                trajectory_id=str(view.get("id") or f"{timeline_id}_camera"),
                name=str(view.get("name") or f"{self.application.title()} Virtual Camera"),
                projection="equirectangular",
                keyframes=sorted(keyframes, key=lambda item: item.media_time_ns),
            )
        ]


class JianyingAdapter(NativeProjectAdapter):
    application = _APP
    display_name = "Jianying Professional"
    default_format = "draft_content"

    def __init__(self, fallback_loader: Optional[Callable[[Path], bytes]] = None):
        self.parser = JianyingParser(fallback_loader)

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        name = str(payload.source_path).lower()
        text = payload.data.decode("utf-8-sig", errors="replace")
        lowered = text.lower()
        if any(
            marker in lowered
            for marker in (
                '"app_source": "capcut"',
                '"app_source":"capcut"',
                '"app_source": "cc"',
                '"app_source":"cc"',
            )
        ):
            return None
        if name.endswith(_DRAFT_NAMES) or (
            '"materials"' in text and '"tracks"' in text and ('"draft_id"' in text or '"draft_name"' in text)
        ):
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format="draft_content",
                version=_VERSION,
                confidence=0.95,
                read_support=True,
                write_support=True,
                warnings=["Jianying native draft generation is UNCHECKED until host verification"],
            )
        return None

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        return self.parser.parse(payload, context)

    def serialize(self, project: CanonicalProject, context: AdapterContext) -> GeneratedProject:
        target = (context.target_format or self.default_format).lower()
        if target in ("fcp7_xml", "xml"):
            from uep.interchange.adapters.standard import FCP7XMLAdapter

            return FCP7XMLAdapter().serialize(project, context.model_copy(update={"target_format": "fcp7_xml"}))
        if target == "fcpxml":
            from uep.interchange.adapters.standard import FCPXMLAdapter

            return FCPXMLAdapter().serialize(project, context)
        if target in ("otio", "otio_json", "otioz"):
            from uep.interchange.adapters.standard import OTIOAdapter

            otio_format = "otioz" if target == "otioz" else "otio_json"
            return OTIOAdapter().serialize(project, context.model_copy(update={"target_format": otio_format}))
        if target not in ("draft_content", "draft_info", "native", "jianying"):
            raise AdapterWriteUnavailable(
                f"Jianying cannot compile target format {target}",
                details={"application": self.application, "target": target},
            )
        document = self._document(project)
        draft_info = {
            "draft_id": document["draft_id"],
            "draft_name": document["draft_name"],
            "draft_version": document["version"],
            "draft_content": document,
        }
        return GeneratedProject(
            application=self.application,
            format="draft_content",
            version=str(document["version"]),
            filename="draft_content.json",
            media_type="application/json",
            data=json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8"),
            package_files={
                "draft_info.json": json.dumps(draft_info, ensure_ascii=False, indent=2).encode("utf-8")
            },
            warnings=[
                "native Jianying draft generation is UNCHECKED: the target application must open, save and reopen it",
                "media relink paths are written without a host receipt",
            ],
            host_verification="UNCHECKED",
        )

    def _document(self, project: CanonicalProject) -> dict:
        timeline = project.primary_timeline
        if timeline is None:
            raise AdapterWriteUnavailable("Jianying draft requires a timeline")
        canvas = _as_dict(timeline.metadata.get("canvas_config"))
        materials: Dict[str, List[dict]] = {
            "videos": [],
            "audios": [],
            "texts": [],
            "transitions": [],
            "effects": [],
        }
        tracks = []
        representation_by_id = project.representation_by_id()
        asset_by_id = project.media_by_id()
        for track_index, track in enumerate(timeline.tracks):
            segments = []
            for item in track.items:
                if not isinstance(item, ClipItem):
                    continue
                material_id = item.media_representation_id or f"{item.clip_id}_material"
                representation = representation_by_id.get(item.media_representation_id or "")
                asset = asset_by_id.get(representation.asset_id) if representation else None
                category = "audios" if track.kind == "audio" else ("texts" if track.kind == "subtitle" else "videos")
                if item.metadata.get("caption"):
                    category = "texts"
                if not any(value.get("id") == material_id for value in materials[category]):
                    raw_uri = representation.uri if representation else (asset.uri if asset else "")
                    material = {
                        "id": material_id,
                        "type": "audio" if category == "audios" else ("text" if category == "texts" else "video"),
                        "path": _native_media_path(raw_uri),
                        "duration": (representation.duration_ns // 1000) if representation and representation.duration_ns else 0,
                        "width": representation.width if representation else None,
                        "height": representation.height if representation else None,
                        "material_name": item.name,
                    }
                    if category == "texts":
                        material["content"] = json.dumps(
                            {"text": item.metadata.get("caption", item.name)}, ensure_ascii=False
                        )
                    materials[category].append(material)
                segment = {
                    "id": item.clip_id,
                    "name": item.name,
                    "material_id": material_id,
                    "target_timerange": {
                        "start": item.record_range.start.to_ns() // 1000,
                        "duration": item.record_range.duration.to_ns() // 1000,
                    },
                    "source_timerange": {
                        "start": item.source_range.start.to_ns() // 1000,
                        "duration": item.source_range.duration.to_ns() // 1000,
                    },
                    "speed": -item.speed.ratio if item.speed.reverse else item.speed.ratio,
                    "volume": item.audio.volume,
                    "visible": item.enabled,
                    "clip": {
                        "transform": {
                            "x": item.transform.position_x,
                            "y": item.transform.position_y,
                            "scale_x": item.transform.scale_x,
                            "scale_y": item.transform.scale_y,
                            "rotation": item.transform.rotation_deg,
                            "alpha": item.transform.opacity,
                        }
                    },
                    "common_keyframes": [
                        {
                            "property_type": curve.property,
                            "keyframe_list": [
                                {
                                    "time_offset": keyframe.time.to_ns() // 1000,
                                    "values": [keyframe.value]
                                    if isinstance(keyframe.value, (int, float))
                                    else keyframe.value,
                                }
                                for keyframe in curve.keyframes
                            ],
                        }
                        for curve in item.keyframes
                    ],
                    "extra_material_refs": [],
                }
                for transition in item.transitions:
                    transition_id = transition.transition_id
                    if not any(value.get("id") == transition_id for value in materials["transitions"]):
                        materials["transitions"].append(
                            {
                                "id": transition_id,
                                "type": "transition",
                                "name": transition.name,
                                "duration": transition.duration.to_ns() // 1000,
                            }
                        )
                    segment["extra_material_refs"].append(transition_id)
                for effect in item.effects:
                    effect_id = effect.effect_id
                    if not any(value.get("id") == effect_id for value in materials["effects"]):
                        extra_params = {
                            key: value
                            for key, value in effect.parameters.items()
                            if not key.startswith("_") and key not in ("id", "type", "name")
                        }
                        materials["effects"].append(
                            {
                                **extra_params,
                                "id": effect_id,
                                "type": effect.effect_type,
                                "name": effect.name,
                            }
                        )
                    segment["extra_material_refs"].append(effect_id)
                segments.append(segment)
            tracks.append(
                {
                    "id": track.track_id,
                    "type": "audio" if track.kind == "audio" else ("text" if track.kind == "subtitle" else "video"),
                    "name": track.name,
                    "segments": segments,
                }
            )
        duration_us = 0
        for track in timeline.tracks:
            for item in track.items:
                if isinstance(item, ClipItem):
                    duration_us = max(duration_us, item.record_range.end.to_ns() // 1000)
        return {
            "draft_id": project.project_id,
            "draft_name": project.name,
            "version": 360000,
            "duration": duration_us,
            "fps": float(timeline.frame_rate.rate),
            "canvas_config": {
                "width": int(canvas.get("width", 1920)),
                "height": int(canvas.get("height", 1080)),
                "ratio": canvas.get("ratio", "16:9"),
            },
            "materials": materials,
            "tracks": tracks,
        }

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            application=self.application,
            display_name=self.display_name,
            formats=["draft_content", "draft_info", "fcp7_xml", "fcpxml", "otio_json"],
            versions=["11.4", "11.5", "experimental"],
            reads=True,
            writes=True,
            native_read=True,
            native_write=False,
            host_bridge="Jianying host import (UNCHECKED)",
            feature_support={
                "timeline.clips": "EXACT",
                "timeline.tracks": "EXACT",
                "timeline.transitions": "APPROXIMATED",
                "effect.speed": "APPROXIMATED",
                "effect.transform": "APPROXIMATED",
                "effect.keyframes": "APPROXIMATED",
                "effect.effects": "PRESERVED_OPAQUE",
                "effect.audio": "APPROXIMATED",
                "effect.color": "PRESERVED_OPAQUE",
                "effect.caption": "APPROXIMATED",
                "spatial.camera": "BAKED",
                "metadata.vendor": "PRESERVED_OPAQUE",
                "media.assets": "EXACT",
            },
            evidence=EvidenceLevel.OBSERVED,
            platforms=["Windows", "macOS"],
            status="EXPERIMENTAL",
            warnings=[
                "non-plain drafts are BLOCKED without an authorized codec provider",
                "native draft generation is not host-verified",
                "Jianying and CapCut do not share a version matrix",
            ],
        )
