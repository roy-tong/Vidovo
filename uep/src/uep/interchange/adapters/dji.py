"""DJI Mimo / DJI Studio panoramic handoff adapter.

DJI does not publish a project-file specification.  This adapter therefore
implements a documented **media + spatial metadata handoff** (``uep.dji-panorama/1``)
that can be produced from and parsed into the canonical model:

- Insta360 ``.insprj`` -> DJI handoff: spherical media, camera quaternion/FOV
  keyframes, speed and stitch metadata;
- DJI handoff -> Insta360 ``.insprj``: the same spatial facts are compiled back.

It does **not** claim to write a native DJI Studio/Mimo project.  Native import
requires an official DJI SDK or a real host bridge and must be verified in the
DJI application.  A non-panoramic source is blocked for the DJI target.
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
from uep.interchange.errors import AdapterUnavailable, AdapterWriteUnavailable
from uep.interchange.forensics.container import inspect_container
from uep.interchange.forensics.entropy import probe_encoding, shannon_entropy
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

_APP = "dji"
_VERSION = "1.0"
_MICROSECONDS = Timebase(num=1_000_000)
_NANOSECONDS = Timebase(num=1_000_000_000)
_HANDOFF_SCHEMA = "uep.dji-panorama/1"


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _is_handoff(document: dict) -> bool:
    if document.get("schema") == _HANDOFF_SCHEMA:
        return True
    return bool(document.get("panorama") is True and "view" in document and "media" in document)


def _fov_radians(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return math.radians(90.0)
    if number > 3.2:
        number = math.radians(number)
    return max(0.01, min(3.13, number))


def _quaternion(item: dict) -> List[float]:
    quaternion = item.get("quaternion_wxyz") or item.get("quaternion") or item.get("orientation")
    if isinstance(quaternion, list) and len(quaternion) == 4:
        return [float(value) for value in quaternion]
    from uep.spatial import quaternion_from_euler

    return quaternion_from_euler(
        yaw_rad=math.radians(float(item.get("yaw", 0.0) or 0.0)),
        pitch_rad=math.radians(float(item.get("pitch", 0.0) or 0.0)),
        roll_rad=math.radians(float(item.get("roll", 0.0) or 0.0)),
    ).tolist()


class DJIPanoramaParser:
    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        try:
            document = json.loads(payload.data.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise AdapterUnavailable(
                "DJI panoramic handoff must be a JSON document; a native DJI project format is not public",
                details={"application": _APP, "source": payload.source_path},
            ) from error
        if not isinstance(document, dict) or not _is_handoff(document):
            raise AdapterUnavailable(
                "DJI project format is research-only; only a uep.dji-panorama/1 handoff is readable",
                details={"application": _APP, "source": payload.source_path},
            )
        project_payload = _as_dict(document.get("project"))
        media = _as_dict(document.get("media"))
        view = _as_dict(document.get("view"))
        name = str(project_payload.get("name") or document.get("name") or Path(payload.source_path).stem)
        fps = float(project_payload.get("fps") or document.get("fps") or 30.0)
        duration_us = int(project_payload.get("duration") or document.get("duration") or 1)
        duration_ns = max(1, duration_us * 1000)
        media_path = media.get("path") or media.get("file_path") or media.get("url")
        assets: List[MediaAsset] = []
        representations: List[MediaRepresentation] = []
        representation_id = None
        if isinstance(media_path, str) and media_path:
            uri = path_uri(media_path) or media_path
            asset_id = f"dji_asset_{payload.original_sha256[:12]}"
            representation_id = f"dji_representation_{payload.original_sha256[:12]}"
            media_duration_ns = int(media.get("duration") or duration_us) * 1000
            assets.append(
                MediaAsset(
                    asset_id=asset_id,
                    uri=uri,
                    media_type=str(media.get("media_type") or Path(media_path).suffix.lstrip(".") or "osv"),
                    duration_ns=max(1, media_duration_ns),
                    width=int(media["width"]) if media.get("width") else None,
                    height=int(media["height"]) if media.get("height") else None,
                    frame_rate=Timebase.from_rate(fps),
                    original_paths=[media_path],
                    metadata={"projection": "equirectangular", "stitch": _as_dict(document.get("stitch"))},
                    provenance=Provenance(
                        source_application=_APP,
                        source_version=str(document.get("version") or _VERSION),
                        source_path=media_path,
                        adapter="dji-panorama-handoff",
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
                    duration_ns=max(1, media_duration_ns),
                    width=int(media["width"]) if media.get("width") else None,
                    height=int(media["height"]) if media.get("height") else None,
                    metadata={"projection": "equirectangular"},
                )
            )
        keyframes: List[SpatialKeyframe] = []
        for item in _as_list(view.get("keyframes")):
            if not isinstance(item, dict):
                continue
            time_us = int(item.get("time", item.get("time_offset", 0)) or 0)
            keyframes.append(
                SpatialKeyframe(
                    media_time_ns=max(0, time_us * 1000),
                    quaternion_wxyz=_quaternion(item),
                    hfov_rad=_fov_radians(item.get("fov", item.get("hfov", 90.0))),
                )
            )
        trajectory = None
        if keyframes:
            trajectory = CameraTrajectory(
                trajectory_id=str(view.get("id") or "dji_camera"),
                name=str(view.get("name") or "DJI Virtual Camera"),
                projection="equirectangular",
                coordinate_frame="stabilized_sphere",
                keyframes=sorted(keyframes, key=lambda value: value.media_time_ns),
            )
        speed_payload = _as_dict(document.get("speed"))
        speed = speed_map(speed_payload.get("value", 1.0))
        source_start_us = max(0, int(project_payload.get("in_point") or document.get("in_point") or 0))
        source_start_ns = source_start_us * 1000
        clip = ClipItem(
            clip_id=f"dji_clip_{payload.original_sha256[:12]}",
            name=str(document.get("clip_name") or name),
            media_representation_id=representation_id,
            source_range=TimeRange(
                start=TimeValue(value=source_start_ns, timebase=_NANOSECONDS),
                duration=TimeValue(value=duration_ns, timebase=_NANOSECONDS),
            ),
            record_range=TimeRange(
                start=TimeValue(value=0, timebase=_NANOSECONDS),
                duration=TimeValue(value=duration_ns, timebase=_NANOSECONDS),
            ),
            speed=speed,
            metadata={
                "spherical": True,
                "projection": "equirectangular",
                "stitch": _as_dict(document.get("stitch")),
                "delivery_level": "E2" if trajectory else "E1",
                "handoff_schema": _HANDOFF_SCHEMA,
            },
            provenance=Provenance(
                source_application=_APP,
                source_version=str(document.get("version") or _VERSION),
                source_object_id=document.get("id"),
                adapter="dji-panorama-handoff",
                evidence=EvidenceLevel.OBSERVED,
            ),
        )
        timeline = Timeline(
            timeline_id="dji_timeline",
            name=name,
            tracks=[Track(track_id="dji_v1", name="V1", kind="video", items=[clip], index=0)],
            frame_rate=Timebase.from_rate(fps),
            start=TimeValue.zero(_NANOSECONDS),
            duration=TimeValue(value=duration_ns, timebase=_NANOSECONDS),
            metadata={"projection": "equirectangular"},
        )
        identity = ProjectIdentity(
            project_id=str(document.get("id") or f"dji_{payload.original_sha256[:16]}"),
            name=name,
            source_application=_APP,
            source_version=str(document.get("version") or _VERSION),
            platform=context.platform,
            native_format="dji_panorama",
            source_path=context.source_path or payload.source_path,
            sha256=payload.original_sha256,
            evidence=EvidenceLevel.OBSERVED,
        )
        raw = json.dumps(document, ensure_ascii=False, sort_keys=True).encode("utf-8")
        opaque = OpaquePayload.from_bytes(
            payload_id=f"dji_handoff_{payload.original_sha256[:12]}",
            node_type="dji_panorama_handoff",
            vendor="DJI",
            data=raw,
            media_type="application/json",
            source_version=identity.source_version,
            description="DJI panoramic handoff document preserved by reference",
        ).model_copy(update={"raw_data": raw})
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
                    namespace="dji",
                    vendor="DJI",
                    document="dji_panorama",
                    payload={"schema": _HANDOFF_SCHEMA, "version": identity.source_version},
                    opaque_payloads=[opaque],
                    source_version=identity.source_version,
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
            provenance=[
                Provenance(
                    source_application=_APP,
                    source_version=identity.source_version,
                    platform=context.platform,
                    source_path=context.source_path or payload.source_path,
                    adapter="dji-panorama-handoff",
                    evidence=EvidenceLevel.OBSERVED,
                )
            ],
        )


class DJIAdapter(NativeProjectAdapter):
    application = _APP
    display_name = "DJI Mimo / DJI Studio"
    default_format = "dji_panorama"

    def __init__(self):
        self.parser = DJIPanoramaParser()

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        name = str(payload.source_path).lower()
        text = payload.data.decode("utf-8-sig", errors="replace")
        try:
            document = json.loads(text)
        except (json.JSONDecodeError, TypeError):
            document = None
        if isinstance(document, dict) and _is_handoff(document):
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format="dji_panorama",
                version=str(document.get("version") or _VERSION),
                confidence=0.95,
                read_support=True,
                write_support=True,
                warnings=["DJI native project format is not public; this is a media + spatial metadata handoff"],
            )
        head = text[:65536].lower()
        if name.endswith((".dji", ".mimo")) or ("dji" in head and "mimo" in head):
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format="research",
                confidence=0.6,
                read_support=False,
                write_support=False,
                warnings=["DJI project format is research-only; no native parser or writer is claimed"],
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
        if target not in ("dji_panorama", "dji", "native"):
            raise AdapterWriteUnavailable(
                f"DJI cannot compile target format {target}",
                details={"application": self.application, "target": target},
            )
        if not project.spatial_trajectories and not any(
            representation.kind == "spherical" for representation in project.media_representations
        ):
            raise AdapterWriteUnavailable(
                "DJI panoramic handoff requires a spherical source with a camera trajectory; "
                "flat video timelines cannot be represented as a DJI 360 project",
                details={"application": self.application},
            )
        timeline = project.primary_timeline
        clip_count = len(timeline.clips()) if timeline else 0
        if clip_count == 0:
            raise AdapterWriteUnavailable(
                "DJI panoramic handoff requires one spherical media clip; the source timeline is empty",
                details={"application": self.application, "clip_count": clip_count},
            )
        if clip_count > 1:
            raise AdapterWriteUnavailable(
                "DJI panoramic handoff represents one spherical media clip; "
                "multi-clip timelines must use OTIO, FCP7 XML or FCPXML",
                details={"application": self.application, "clip_count": clip_count},
            )
        document = self._document(project)
        return GeneratedProject(
            application=self.application,
            format="dji_panorama",
            version=_VERSION,
            filename="dji_panorama.json",
            media_type="application/json",
            data=json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8"),
            warnings=[
                "DJI native project format is not public; this is a media + spatial metadata handoff, not a DJI Studio/Mimo native project",
                "host import is UNCHECKED; import the spherical media and metadata in DJI Studio and record a host receipt",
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
            keyframes.append(
                {
                    "time": keyframe.media_time_ns // 1000,
                    "quaternion_wxyz": list(keyframe.quaternion_wxyz),
                    "fov": math.degrees(keyframe.hfov_rad),
                }
            )
        return {
            "schema": _HANDOFF_SCHEMA,
            "version": _VERSION,
            "id": project.project_id,
            "clip_name": clip.name if clip else project.name,
            "project": {
                "name": project.name,
                "fps": float(timeline.frame_rate.rate) if timeline else 30.0,
                "in_point": (clip.source_range.start.to_ns() // 1000) if clip else 0,
                "duration": (clip.record_range.duration.to_ns() // 1000) if clip else 0,
            },
            "media": {
                "path": asset.uri if asset else "",
                "width": asset.width if asset else None,
                "height": asset.height if asset else None,
                "duration": (asset.duration_ns // 1000) if asset and asset.duration_ns else 0,
                "media_type": asset.media_type if asset else "osv",
            },
            "projection": "equirectangular",
            "view": {
                "id": trajectory.trajectory_id if trajectory else "dji_camera",
                "name": trajectory.name if trajectory else "DJI Virtual Camera",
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

    def research(self, payload: DecodedPayload) -> dict:
        inspection = inspect_container(payload.data)
        encoding = probe_encoding(payload.data)
        report = {
            "schema": "uep.dji-research/1",
            "source": payload.source_path,
            "sha256": payload.original_sha256,
            "size_bytes": len(payload.data),
            "container": inspection.container,
            "compression": inspection.compression,
            "format": inspection.format,
            "encoding": encoding.encoding,
            "entropy": shannon_entropy(payload.data[:65536]),
            "archive_entries": inspection.entries,
            "warnings": inspection.warnings,
            "next_steps": [
                "create an empty project and save",
                "import one 360 clip and save",
                "add a cut, a transition and a speed change, saving after each step",
                "record byte-level and JSON/XML diffs per save",
                "confirm whether a public exchange or SDK path exists before writing",
            ],
            "evidence": "INFERRED",
        }
        if encoding.encoding in ("utf-8", "utf-16", "utf-16-le", "utf-16-be"):
            try:
                document = json.loads(payload.data.decode(encoding.encoding))
                report["top_level_keys"] = sorted(document.keys()) if isinstance(document, dict) else []
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass
        return report

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            application=self.application,
            display_name=self.display_name,
            formats=["dji_panorama", "fcp7_xml", "fcpxml", "otio_json", "otioz", "research"],
            versions=[_VERSION],
            reads=True,
            writes=True,
            native_read=False,
            native_write=False,
            host_bridge="DJI Studio/Mimo import (UNCHECKED)",
            feature_support={
                "timeline.clips": "PRESERVED_OPAQUE",
                "timeline.tracks": "PRESERVED_OPAQUE",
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
            platforms=["iOS", "Android", "macOS", "Windows"],
            status="EXPERIMENTAL",
            warnings=[
                "DJI has no public project-file specification; this adapter implements a documented panoramic handoff, not a native DJI project",
                "native DJI Studio/Mimo import remains host-unverified",
            ],
        )
