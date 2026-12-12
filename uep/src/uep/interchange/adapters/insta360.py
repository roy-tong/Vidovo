"""Insta360 Studio project adapter.

``.insprj`` is the media-page edit project (view, keyframes, speed, stitch).
``.insproj`` is the project-page document.  They are different formats and are
not treated as interchangeable.  Reading is real; native writing is
experimental and never host-verified by this module.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional

from uep.interchange.adapters.base import (
    AdapterCapabilities,
    AdapterContext,
    AdapterProbe,
    GeneratedProject,
    NativeProjectAdapter,
)
from uep.interchange.adapters.json_draft import path_uri, speed_map
from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.errors import AdapterParseError, AdapterWriteUnavailable
from uep.interchange.model.enums import EvidenceLevel
from uep.interchange.model.project import (
    CameraTrajectory,
    CanonicalProject,
    ClipItem,
    MediaAsset,
    MediaRepresentation,
    OpaquePayload,
    ProjectIdentity,
    Provenance,
    SpeedMap,
    SpatialKeyframe,
    TimeRange,
    TimeValue,
    Timebase,
    Timeline,
    Track,
    VendorExtension,
)

_APP = "insta360"
_VERSION = "5.0"
_NANOSECONDS = Timebase(num=1_000_000_000)
_MICROSECONDS = Timebase(num=1_000_000)
_SECONDS = Timebase(num=1)
_INSV_EXTENSIONS = (".insprj", ".insproj")


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _time_scale(document: dict) -> str:
    unit = str(document.get("time_unit") or document.get("timebase") or "").lower()
    if unit in ("us", "microsecond", "microseconds", "ns/1000"):
        return "us"
    if unit in ("ms", "millisecond", "milliseconds"):
        return "ms"
    if unit in ("s", "second", "seconds"):
        return "s"
    duration = document.get("duration") or _as_dict(document.get("project")).get("duration")
    try:
        duration = float(duration)
    except (TypeError, ValueError):
        duration = 0.0
    if duration > 1_000_000:
        return "us"
    if duration > 1_000:
        return "ms"
    return "s"


def _to_ns(value: Any, scale: str) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if scale == "us":
        return int(round(number * 1_000))
    if scale == "ms":
        return int(round(number * 1_000_000))
    return int(round(number * 1_000_000_000))


def _fov_radians(value: Any, *, degrees: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return math.radians(90.0)
    if degrees or number > 3.2:
        number = math.radians(number)
    return max(0.01, min(3.13, number))


def _quaternion_from_payload(item: dict) -> List[float]:
    quaternion = item.get("quaternion_wxyz") or item.get("quaternion") or item.get("orientation")
    if isinstance(quaternion, list) and len(quaternion) == 4:
        return [float(value) for value in quaternion]
    from uep.spatial import quaternion_from_euler

    return quaternion_from_euler(
        yaw_rad=math.radians(float(item.get("yaw", 0.0) or 0.0)),
        pitch_rad=math.radians(float(item.get("pitch", 0.0) or 0.0)),
        roll_rad=math.radians(float(item.get("roll", 0.0) or 0.0)),
    ).tolist()


def _euler_from_quaternion(quaternion: List[float]) -> tuple[float, float, float]:
    """Inverse of ``uep.spatial.quaternion_from_euler`` (Ry(yaw) * Rx(pitch) * Rz(roll))."""
    from uep.spatial import quaternion_to_matrix

    matrix = quaternion_to_matrix(quaternion)
    sin_pitch = max(-1.0, min(1.0, float(-matrix[1, 2])))
    pitch = math.asin(sin_pitch)
    if abs(math.cos(pitch)) > 1e-6:
        yaw = math.atan2(float(matrix[0, 2]), float(matrix[2, 2]))
        roll = math.atan2(float(matrix[1, 0]), float(matrix[1, 1]))
    else:
        yaw = math.atan2(float(-matrix[2, 0]), float(matrix[0, 0]))
        roll = 0.0
    return math.degrees(yaw), math.degrees(pitch), math.degrees(roll)


class Insta360Parser:
    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        try:
            document = json.loads(payload.data.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise AdapterParseError(f"invalid Insta360 JSON project: {error}") from error
        if not isinstance(document, dict):
            raise AdapterParseError("Insta360 project must be a JSON object")
        name = str(
            document.get("name")
            or _as_dict(document.get("project")).get("name")
            or Path(payload.source_path).stem
        )
        version = str(document.get("version") or document.get("project_version") or _VERSION)
        identity = ProjectIdentity(
            project_id=str(document.get("project_id") or document.get("id") or f"insta360_{payload.original_sha256[:16]}"),
            name=name,
            source_application=_APP,
            source_version=version,
            platform=context.platform,
            native_format=Path(payload.source_path).suffix.lstrip(".") or "insprj",
            source_path=context.source_path or payload.source_path,
            sha256=payload.original_sha256,
            evidence=EvidenceLevel.OBSERVED,
        )
        raw = json.dumps(document, ensure_ascii=False, sort_keys=True).encode("utf-8")
        opaque = OpaquePayload.from_bytes(
            payload_id=f"insta360_project_{payload.original_sha256[:12]}",
            node_type="insta360_project",
            vendor="Insta360",
            data=raw,
            media_type="application/json",
            source_version=version,
            description="Original Insta360 project document preserved by reference",
        ).model_copy(update={"raw_data": raw})
        suffix = Path(payload.source_path).suffix.lower()
        if suffix == ".insproj" or "files" in document and "view" not in document:
            timeline = Timeline(
                timeline_id="insta360_project_page",
                name=name,
                tracks=[],
                frame_rate=Timebase(num=30),
                start=TimeValue.zero(_SECONDS),
                metadata={"project_page": True, "raw_keys": sorted(document.keys())},
            )
            return CanonicalProject(
                project_id=identity.project_id,
                name=identity.name,
                source=identity,
                timelines=[timeline],
                vendor_extensions=[
                    VendorExtension(
                        namespace="insta360",
                        vendor="Insta360",
                        document="insproj",
                        payload={"keys": sorted(document.keys()), "version": version},
                        opaque_payloads=[opaque],
                        source_version=version,
                        evidence=EvidenceLevel.OBSERVED,
                    )
                ],
                provenance=[
                    Provenance(
                        source_application=_APP,
                        source_version=version,
                        platform=context.platform,
                        source_path=context.source_path or payload.source_path,
                        adapter="insta360-insproj",
                        evidence=EvidenceLevel.OBSERVED,
                    )
                ],
            )
        media = _as_dict(document.get("media"))
        view = _as_dict(document.get("view") or document.get("camera") or document.get("pano"))
        scale = _time_scale(document)
        project_payload = _as_dict(document.get("project"))
        media_duration_ns = _to_ns(
            media.get("duration")
            or project_payload.get("duration")
            or document.get("duration")
            or 1,
            scale,
        )
        media_duration_ns = max(1, media_duration_ns)
        raw_clip_duration = project_payload.get("duration") or document.get("duration")
        if raw_clip_duration is not None:
            clip_duration_ns = max(1, _to_ns(raw_clip_duration, scale))
        else:
            clip_duration_ns = media_duration_ns
        keyframes: List[SpatialKeyframe] = []
        for item in _as_list(view.get("keyframes") or document.get("keyframes")):
            if not isinstance(item, dict):
                continue
            time_ns = int(item.get("time_ns") or 0)
            if not time_ns:
                time_ns = _to_ns(
                    item.get("time", item.get("time_offset", item.get("media_time", 0))),
                    scale,
                )
            keyframes.append(
                SpatialKeyframe(
                    media_time_ns=max(0, time_ns),
                    quaternion_wxyz=_quaternion_from_payload(item),
                    hfov_rad=_fov_radians(
                        item.get("fov_rad", item.get("fov", item.get("hfov", 90.0))),
                        degrees=item.get("fov_rad") is None,
                    ),
                )
            )
        trajectory = None
        if keyframes:
            trajectory = CameraTrajectory(
                trajectory_id=str(view.get("id") or "insta360_camera"),
                name=str(view.get("name") or "Insta360 Virtual Camera"),
                projection="equirectangular",
                coordinate_frame=str(view.get("coordinate_frame") or "stabilized_sphere"),
                keyframes=sorted(keyframes, key=lambda item: item.media_time_ns),
            )
        assets: List[MediaAsset] = []
        representations: List[MediaRepresentation] = []
        representation_id = None
        media_path = media.get("path") or media.get("file_path") or media.get("url")
        if isinstance(media_path, str) and media_path:
            uri = path_uri(media_path) or media_path
            asset_id = f"insta360_asset_{payload.original_sha256[:12]}"
            representation_id = f"insta360_representation_{payload.original_sha256[:12]}"
            assets.append(
                MediaAsset(
                    asset_id=asset_id,
                    uri=uri,
                    media_type=str(media.get("media_type") or Path(media_path).suffix.lstrip(".") or "mp4"),
                    duration_ns=media_duration_ns,
                    width=int(media["width"]) if media.get("width") else None,
                    height=int(media["height"]) if media.get("height") else None,
                    frame_rate=Timebase.from_rate(float(_as_dict(document.get("project")).get("fps", 30))),
                    original_paths=[media_path],
                    metadata={"projection": "equirectangular", "stitch": _as_dict(document.get("stitch"))},
                    provenance=Provenance(
                        source_application=_APP,
                        source_version=version,
                        platform=context.platform,
                        source_path=media_path,
                        adapter="insta360-insprj",
                        evidence=EvidenceLevel.OBSERVED,
                    ),
                )
            )
            representations.append(
                MediaRepresentation(
                    representation_id=representation_id,
                    asset_id=asset_id,
                    kind="spherical",
                    uri=uri,
                    duration_ns=media_duration_ns,
                    width=int(media["width"]) if media.get("width") else None,
                    height=int(media["height"]) if media.get("height") else None,
                    metadata={"projection": "equirectangular"},
                )
            )
        speed_payload = _as_dict(document.get("speed"))
        speed = speed_map(speed_payload.get("value", 1.0))
        clip = ClipItem(
            clip_id=f"insta360_clip_{payload.original_sha256[:12]}",
            name=str(document.get("clip_name") or name),
            media_representation_id=representation_id,
            source_range=TimeRange(
                start=TimeValue(value=0, timebase=_NANOSECONDS),
                duration=TimeValue(value=clip_duration_ns, timebase=_NANOSECONDS),
            ),
            record_range=TimeRange(
                start=TimeValue(value=0, timebase=_NANOSECONDS),
                duration=TimeValue(value=clip_duration_ns, timebase=_NANOSECONDS),
            ),
            speed=speed,
            metadata={
                "spherical": True,
                "projection": "equirectangular",
                "stitch": _as_dict(document.get("stitch")),
                "delivery_level": "E2" if trajectory else "E1",
            },
            provenance=Provenance(
                source_application=_APP,
                source_version=version,
                platform=context.platform,
                source_object_id=document.get("id"),
                adapter="insta360-insprj",
                evidence=EvidenceLevel.OBSERVED,
            ),
        )
        timeline = Timeline(
            timeline_id="insta360_timeline",
            name=name,
            tracks=[Track(track_id="insta360_v1", name="V1", kind="video", items=[clip], index=0)],
            frame_rate=Timebase.from_rate(float(_as_dict(document.get("project")).get("fps", 30))),
            start=TimeValue.zero(_NANOSECONDS),
            duration=TimeValue(value=clip_duration_ns, timebase=_NANOSECONDS),
            metadata={"projection": "equirectangular"},
        )
        return CanonicalProject(
            project_id=identity.project_id,
            name=identity.name,
            source=identity,
            timelines=[timeline],
            media_assets=assets,
            media_representations=representations,
            spatial_trajectories=[trajectory] if trajectory else [],
            vendor_extensions=[
                VendorExtension(
                    namespace="insta360",
                    vendor="Insta360",
                    document="insprj",
                    payload={
                        "version": version,
                        "keys": sorted(document.keys()),
                        "stitch": _as_dict(document.get("stitch")),
                        "speed": speed_payload,
                    },
                    opaque_payloads=[opaque],
                    source_version=version,
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
            provenance=[
                Provenance(
                    source_application=_APP,
                    source_version=version,
                    platform=context.platform,
                    source_path=context.source_path or payload.source_path,
                    adapter="insta360-insprj",
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
        )


class Insta360Adapter(NativeProjectAdapter):
    application = _APP
    display_name = "Insta360 Studio"
    default_format = "insprj"

    def __init__(self):
        self.parser = Insta360Parser()

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        name = str(payload.source_path).lower()
        if name.endswith(_INSV_EXTENSIONS):
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format="insproj" if name.endswith(".insproj") else "insprj",
                version=_VERSION,
                confidence=0.95,
                read_support=True,
                write_support=not name.endswith(".insproj"),
                warnings=["Insta360 .insprj and .insproj are different formats"],
            )
        text = payload.data[:65536].decode("utf-8", errors="replace")
        if '"uep.dji-panorama/1"' in text:
            return None
        if '"view"' in text and '"media"' in text:
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format="insprj",
                version=_VERSION,
                confidence=0.8,
                read_support=True,
                write_support=True,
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
        if target == "insproj":
            raise AdapterWriteUnavailable(
                ".insproj project-page writing is research-only and not implemented",
                details={"application": self.application},
            )
        if target not in ("insprj", "insta360", "native"):
            raise AdapterWriteUnavailable(
                f"Insta360 cannot compile target format {target}",
                details={"application": self.application, "target": target},
            )
        timeline = project.primary_timeline
        clip_count = len(timeline.clips()) if timeline else 0
        if clip_count == 0:
            raise AdapterWriteUnavailable(
                "Insta360 .insprj requires one spherical media clip; the source timeline is empty",
                details={"application": self.application, "clip_count": clip_count},
            )
        if clip_count > 1:
            raise AdapterWriteUnavailable(
                "Insta360 .insprj is a single-spherical-media edit project; "
                "multi-clip timelines must use OTIO, FCP7 XML or FCPXML",
                details={"application": self.application, "clip_count": clip_count},
            )
        document = self._document(project)
        return GeneratedProject(
            application=self.application,
            format="insprj",
            version=str(document["version"]),
            filename=f"{_safe_name(project.name)}.insprj",
            media_type="application/json",
            data=json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8"),
            warnings=[
                "Insta360 native project writing is experimental and UNCHECKED by the host",
                "E1 panoramic baking requires the Vidovo render pipeline and is not performed here",
            ],
            host_verification="UNCHECKED",
        )

    def _document(self, project: CanonicalProject) -> dict:
        timeline = project.primary_timeline
        clip = timeline.clips()[0] if timeline and timeline.clips() else None
        asset = project.asset_for_representation(clip.media_representation_id) if clip else None
        trajectory = project.spatial_trajectories[0] if project.spatial_trajectories else None
        keyframes = []
        for keyframe in trajectory.keyframes if trajectory else []:
            yaw, pitch, roll = _euler_from_quaternion(keyframe.quaternion_wxyz)
            keyframes.append(
                {
                    "time": keyframe.media_time_ns // 1000,
                    "yaw": yaw,
                    "pitch": pitch,
                    "roll": roll,
                    "fov": math.degrees(keyframe.hfov_rad),
                }
            )
        return {
            "version": "1.0",
            "project": {
                "name": project.name,
                "fps": float(timeline.frame_rate.rate) if timeline else 30.0,
                "duration": (clip.record_range.duration.to_ns() // 1000) if clip else 0,
            },
            "clip_name": clip.name if clip else project.name,
            "media": {
                "path": asset.uri if asset else "",
                "width": asset.width if asset else None,
                "height": asset.height if asset else None,
                "duration": (asset.duration_ns // 1000) if asset and asset.duration_ns else 0,
            },
            "view": {
                "id": trajectory.trajectory_id if trajectory else "camera",
                "name": trajectory.name if trajectory else "Virtual Camera",
                "keyframes": keyframes,
            },
            "stitch": (asset.metadata.get("stitch", {}) if asset else {}),
            "speed": {
                "mode": "constant",
                "value": (-clip.speed.ratio if clip.speed.reverse else clip.speed.ratio)
                if clip
                else 1.0,
            },
        }

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            application=self.application,
            display_name=self.display_name,
            formats=["insprj", "insproj", "otio_json", "fcp7_xml", "fcpxml"],
            versions=["5.x", "experimental"],
            reads=True,
            writes=True,
            native_read=True,
            native_write=False,
            host_bridge="Insta360 Studio import (UNCHECKED)",
            feature_support={
                "timeline.clips": "EXACT",
                "timeline.tracks": "EXACT",
                "timeline.transitions": "PRESERVED_OPAQUE",
                "effect.speed": "APPROXIMATED",
                "effect.transform": "PRESERVED_OPAQUE",
                "effect.keyframes": "PRESERVED_OPAQUE",
                "effect.effects": "PRESERVED_OPAQUE",
                "effect.audio": "PRESERVED_OPAQUE",
                "effect.color": "PRESERVED_OPAQUE",
                "effect.caption": "PRESERVED_OPAQUE",
                "spatial.camera": "EXACT",
                "spatial.reframe": "BAKED",
                "metadata.vendor": "PRESERVED_OPAQUE",
                "media.assets": "EXACT",
            },
            evidence=EvidenceLevel.OBSERVED,
            platforms=["macOS", "Windows"],
            status="EXPERIMENTAL",
            warnings=[
                ".insprj and .insproj are distinct formats",
                "native .insprj writing supports one spherical media clip; multi-clip timelines are BLOCKED",
                "native .insproj writing is research-only",
                "E2 native reframe depends on target host capabilities; E1 must be used when unsupported",
            ],
        )


def _safe_name(value: str) -> str:
    import re

    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return cleaned or "project"
