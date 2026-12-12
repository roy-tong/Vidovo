"""Standard interchange adapters: OTIO, FCP7 XML, FCPXML and AAF."""

from __future__ import annotations

import importlib.util
import io
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from uep.interchange.adapters.base import (
    AdapterCapabilities,
    AdapterContext,
    AdapterProbe,
    GeneratedProject,
    NativeProjectAdapter,
)
from uep.interchange.adapters.fcpxml_fallback import parse_fcpxml
from uep.interchange.adapters.json_draft import path_uri
from uep.interchange.adapters.otio_bridge import (
    canonical_from_otio,
    otio_from_canonical,
    read_otio_payload,
    write_otio_timeline,
)
from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.errors import AdapterParseError, AdapterUnavailable, AdapterWriteUnavailable
from uep.interchange.forensics.signatures import match_signature
from uep.interchange.model.enums import EvidenceLevel
from uep.interchange.model.project import (
    CanonicalProject,
    ClipItem,
    GapItem,
    NestedItem,
    Timeline,
    TransitionItem,
)

_XMEML_PATTERN = re.compile(r"<xmeml\b[^>]*\bversion=[\"']([^\"']+)[\"']", re.IGNORECASE)
_FCPXML_PATTERN = re.compile(r"<fcpxml\b[^>]*\bversion=[\"']([^\"']+)[\"']", re.IGNORECASE)


def _text(payload: DecodedPayload) -> str:
    try:
        return payload.data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return payload.data.decode("utf-8", errors="replace")


def _normalize_timeline(timeline: Timeline) -> Timeline:
    rate = timeline.frame_rate
    tracks = []
    for track in timeline.tracks:
        items = []
        for item in track.items:
            update = {"record_range": item.record_range.to_timebase(rate)}
            if isinstance(item, ClipItem):
                update["source_range"] = item.source_range.to_timebase(rate)
                update["transitions"] = [
                    transition.model_copy(
                        update={"duration": transition.duration.to_timebase(rate)}
                    )
                    for transition in item.transitions
                ]
            elif isinstance(item, TransitionItem):
                update["transition"] = item.transition.model_copy(
                    update={"duration": item.transition.duration.to_timebase(rate)}
                )
            elif isinstance(item, NestedItem):
                update["timeline"] = _normalize_timeline(item.timeline)
            items.append(item.model_copy(update=update))
        tracks.append(track.model_copy(update={"items": items}))
    return timeline.model_copy(
        update={
            "tracks": tracks,
            "start": timeline.start.to_timebase(rate),
            "duration": timeline.duration.to_timebase(rate) if timeline.duration else None,
        }
    )


def _sanitize_name(value: str) -> str:
    # The FCP7/FCPXML adapters build XPath predicates from names; a literal
    # apostrophe breaks ElementTree.  A typographic apostrophe is equivalent
    # for editorial display and is normalized in structural comparison.
    return value.replace("'", "\u2019")


def _sanitize_project_names(project: CanonicalProject) -> CanonicalProject:
    def sanitize_timeline(timeline: Timeline) -> Timeline:
        tracks = []
        for track in timeline.tracks:
            items = []
            for item in track.items:
                changes = {}
                if hasattr(item, "name") and isinstance(getattr(item, "name"), str):
                    changes["name"] = _sanitize_name(item.name)
                if isinstance(item, NestedItem):
                    changes["timeline"] = sanitize_timeline(item.timeline)
                items.append(item.model_copy(update=changes) if changes else item)
            tracks.append(track.model_copy(update={"items": items, "name": _sanitize_name(track.name)}))
        return timeline.model_copy(update={"tracks": tracks, "name": _sanitize_name(timeline.name)})

    return project.model_copy(
        update={
            "name": _sanitize_name(project.name),
            "timelines": [sanitize_timeline(timeline) for timeline in project.timelines],
        }
    )


def _normalize_project_timebase(project: CanonicalProject) -> CanonicalProject:
    """Quantize project ranges to the timeline frame rate for standard exchange.

    Mobile drafts use microseconds; FCP7 XML and FCPXML exchange expects a
    frame-based SMPTE timebase.  Native adapters keep their own timebase.
    """

    return project.model_copy(
        update={"timelines": [_normalize_timeline(timeline) for timeline in project.timelines]}
    )


class StandardInterchangeAdapter(NativeProjectAdapter):
    """Base for adapters backed by an OTIO adapter."""

    otio_adapter_name = "otio_json"
    format_name = "otio_json"
    file_suffix = ".otio"
    media_type = "application/otio+json"
    version = "0.18"
    feature_support = {
        "timeline.clips": "EXACT",
        "timeline.tracks": "EXACT",
        "timeline.transitions": "PRESERVED_OPAQUE",
        "effect.speed": "APPROXIMATED",
        "effect.transform": "PRESERVED_OPAQUE",
        "effect.keyframes": "PRESERVED_OPAQUE",
        "effect.effects": "PRESERVED_OPAQUE",
        "effect.audio": "APPROXIMATED",
        "effect.color": "PRESERVED_OPAQUE",
        "effect.caption": "PRESERVED_OPAQUE",
        "spatial.camera": "PRESERVED_OPAQUE",
        "metadata.vendor": "PRESERVED_OPAQUE",
        "media.assets": "EXACT",
    }

    def _adapter_name(self, payload: DecodedPayload) -> str:
        return self.otio_adapter_name

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        name = str(payload.source_path).lower()
        suffix_match = name.endswith(self.file_suffix) or any(
            name.endswith(value) for value in self.capabilities().formats
        )
        if suffix_match:
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format=self.format_name,
                version=self.version,
                confidence=0.8,
                read_support=True,
                write_support=self.capabilities().writes,
            )
        return None

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        timeline = read_otio_payload(payload, self._adapter_name(payload))
        return canonical_from_otio(
            timeline,
            source_application=self.application,
            source_version=context.source_version or self.version,
            platform=context.platform,
            source_path=context.source_path or payload.source_path,
            source_sha256=payload.original_sha256,
        )

    def serialize(self, project: CanonicalProject, context: AdapterContext) -> GeneratedProject:
        normalized = _normalize_project_timebase(_sanitize_project_names(project))
        timeline = otio_from_canonical(normalized)
        data = write_otio_timeline(timeline, self._write_adapter_name(context))
        filename = f"{_safe_name(project.name)}{self._write_suffix(context)}"
        return GeneratedProject(
            application=self.application,
            format=self._write_format(context),
            version=self.version,
            filename=filename,
            media_type=self.media_type,
            data=data,
            warnings=["OTIO adapters do not preserve every native effect parameter"] if self.application != "otio" else [],
        )

    def _write_adapter_name(self, context: AdapterContext) -> str:
        return self.otio_adapter_name

    def _write_format(self, context: AdapterContext) -> str:
        return self.format_name

    def _write_suffix(self, context: AdapterContext) -> str:
        return self.file_suffix

    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            application=self.application,
            display_name=self.display_name,
            formats=[self.format_name],
            versions=[self.version],
            reads=True,
            writes=True,
            native_read=True,
            native_write=True,
            feature_support=dict(self.feature_support),
            evidence=EvidenceLevel.OBSERVED,
            platforms=["any"],
            status="AVAILABLE",
        )


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return cleaned or "project"


class OTIOAdapter(StandardInterchangeAdapter):
    application = "otio"
    display_name = "OpenTimelineIO"
    default_format = "otio_json"
    otio_adapter_name = "otio_json"
    format_name = "otio_json"
    file_suffix = ".otio"
    media_type = "application/otio+json"
    version = "0.18"
    feature_support = {
        "timeline.clips": "EXACT",
        "timeline.tracks": "EXACT",
        "timeline.transitions": "EXACT",
        "effect.speed": "EXACT",
        "effect.transform": "PRESERVED_OPAQUE",
        "effect.keyframes": "PRESERVED_OPAQUE",
        "effect.effects": "PRESERVED_OPAQUE",
        "effect.audio": "PRESERVED_OPAQUE",
        "effect.color": "PRESERVED_OPAQUE",
        "effect.caption": "PRESERVED_OPAQUE",
        "spatial.camera": "PRESERVED_OPAQUE",
        "metadata.vendor": "PRESERVED_OPAQUE",
        "media.assets": "EXACT",
    }

    def _adapter_name(self, payload: DecodedPayload) -> str:
        name = str(payload.source_path).lower()
        if name.endswith(".otioz") or payload.container == "zip":
            return "otioz"
        if name.endswith(".otiod") or (payload.entries and any(entry.name.endswith(".otio") for entry in payload.entries)):
            return "otiod"
        return "otio_json"

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        name = str(payload.source_path).lower()
        text = _text(payload)
        if name.endswith((".otio", ".otioz", ".otiod")) or '"OTIO_SCHEMA"' in text:
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format=self._adapter_name(payload),
                version=self.version,
                confidence=0.95,
                read_support=True,
                write_support=True,
            )
        return None

    def _write_adapter_name(self, context: AdapterContext) -> str:
        target = (context.target_format or "otio_json").lower()
        return {
            "otio": "otio_json",
            "otio_json": "otio_json",
            "otioz": "otioz",
        }.get(target, target)

    def _write_format(self, context: AdapterContext) -> str:
        return self._write_adapter_name(context)

    def _write_suffix(self, context: AdapterContext) -> str:
        return {
            "otio_json": ".otio",
            "otioz": ".otioz",
            "otiod": ".otiod",
        }.get(self._write_adapter_name(context), ".otio")

    def serialize(self, project: CanonicalProject, context: AdapterContext) -> GeneratedProject:
        adapter_name = self._write_adapter_name(context)
        if adapter_name == "otiod":
            raise AdapterWriteUnavailable(
                "OTIOD directory writing is not implemented; use otioz or otio_json",
                details={"application": self.application},
            )
        generated = super().serialize(project, context)
        if adapter_name == "otioz":
            return generated.model_copy(update={"media_type": "application/zip"})
        return generated

    def capabilities(self) -> AdapterCapabilities:
        capability = super().capabilities()
        return capability.model_copy(
            update={
                "formats": ["otio_json", "otioz", "otiod"],
                "writes": True,
                "feature_support": dict(self.feature_support),
            }
        )


class FCP7XMLAdapter(StandardInterchangeAdapter):
    application = "fcp7-xml"
    display_name = "Final Cut Pro 7 XML"
    default_format = "fcp7_xml"
    otio_adapter_name = "fcp_xml"
    format_name = "fcp7_xml"
    file_suffix = ".xml"
    media_type = "application/xml"
    version = "5"
    feature_support = {
        "timeline.clips": "EXACT",
        "timeline.tracks": "EXACT",
        "timeline.transitions": "PRESERVED_OPAQUE",
        "effect.speed": "APPROXIMATED",
        "effect.transform": "APPROXIMATED",
        "effect.keyframes": "PRESERVED_OPAQUE",
        "effect.effects": "PRESERVED_OPAQUE",
        "effect.audio": "APPROXIMATED",
        "effect.color": "PRESERVED_OPAQUE",
        "effect.caption": "PRESERVED_OPAQUE",
        "spatial.camera": "BAKED",
        "metadata.vendor": "PRESERVED_OPAQUE",
        "media.assets": "EXACT",
    }

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        text = _text(payload)
        match = _XMEML_PATTERN.search(text)
        if match:
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format=self.format_name,
                version=match.group(1),
                confidence=0.95,
                read_support=True,
                write_support=True,
            )
        return None

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        match = _XMEML_PATTERN.search(_text(payload))
        version = match.group(1) if match else context.source_version
        project = super().parse(payload, context)
        return project.model_copy(
            update={"source": project.source.model_copy(update={"source_version": version})}
        )


class FCPXMLAdapter(StandardInterchangeAdapter):
    application = "final-cut"
    display_name = "Final Cut Pro FCPXML"
    default_format = "fcpxml"
    otio_adapter_name = "fcpx_xml"
    format_name = "fcpxml"
    file_suffix = ".fcpxml"
    media_type = "application/xml"
    version = "1.10"
    feature_support = {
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
    }

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        text = _text(payload)
        match = _FCPXML_PATTERN.search(text)
        if match:
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format=self.format_name,
                version=match.group(1),
                confidence=0.95,
                read_support=True,
                write_support=True,
            )
        return None

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        match = _FCPXML_PATTERN.search(_text(payload))
        version = match.group(1) if match else context.source_version
        try:
            project = super().parse(payload, context)
        except Exception as otio_error:  # noqa: BLE001 - real FCPXML variants
            try:
                return parse_fcpxml(payload, version)
            except Exception as fallback_error:  # noqa: BLE001 - fallback boundary
                raise AdapterParseError(
                    f"FCPXML adapter failed ({otio_error}); fallback failed ({fallback_error})"
                ) from otio_error
        return project.model_copy(
            update={"source": project.source.model_copy(update={"source_version": version})}
        )


class AAFAdapter(NativeProjectAdapter):
    application = "aaf"
    display_name = "Advanced Authoring Format"
    default_format = "aaf"

    @staticmethod
    def _available() -> bool:
        return importlib.util.find_spec("aaf2") is not None

    def probe(self, payload: DecodedPayload) -> Optional[AdapterProbe]:
        name = str(payload.source_path).lower()
        signature = match_signature(payload.data)
        if name.endswith(".aaf") or (signature and signature.container == "ole"):
            return AdapterProbe(
                adapter=self.application,
                application=self.application,
                format=self.default_format,
                confidence=0.9,
                read_support=self._available(),
                write_support=False,
                warnings=[] if self._available() else ["pyaaf2 (aaf2) is not installed"],
            )
        return None

    @staticmethod
    def _extract_aaf_timebase(rate: Any, fallback: Any) -> Any:
        from uep.interchange.model.project import Timebase

        if rate is None:
            return fallback
        num = getattr(rate, "numerator", None)
        den = getattr(rate, "denominator", None)
        if num is not None and den is not None and int(num) > 0 and int(den) > 0:
            return Timebase(num=int(num), den=int(den))
        if isinstance(rate, (tuple, list)) and len(rate) >= 2 and int(rate[0]) > 0 and int(rate[1]) > 0:
            return Timebase(num=int(rate[0]), den=int(rate[1]))
        return fallback

    @staticmethod
    def _resolve_mob_locator(mob: Any) -> Optional[str]:
        seen = set()
        queue = [mob]
        while queue:
            current = queue.pop(0)
            if current is None or id(current) in seen:
                continue
            seen.add(id(current))
            descriptor = getattr(current, "descriptor", None)
            if descriptor is not None:
                for loc in getattr(descriptor, "locator", []) or []:
                    try:
                        url = loc["URLString"].value if "URLString" in loc else None
                        if url:
                            return str(url)
                    except Exception:  # noqa: BLE001 - optional AAF locator field
                        pass
            for slot in getattr(current, "slots", []) or []:
                seg = getattr(slot, "segment", None)
                if seg is None:
                    continue
                if hasattr(seg, "mob") and seg.mob is not None:
                    queue.append(seg.mob)
                for comp in getattr(seg, "components", []) or []:
                    if hasattr(comp, "mob") and comp.mob is not None:
                        queue.append(comp.mob)
        return None

    @staticmethod
    def _collect_sequence_components(segment: Any) -> List[Any]:
        cls_name = type(segment).__name__
        if cls_name == "Sequence":
            return list(getattr(segment, "components", []) or [])
        if cls_name == "NestedScope":
            for nested_slot in getattr(segment, "slots", []) or []:
                items = AAFAdapter._collect_sequence_components(nested_slot)
                if items:
                    return items
            return []
        if cls_name == "OperationGroup":
            collected: List[Any] = []
            for child in getattr(segment, "segments", []) or []:
                collected.extend(AAFAdapter._collect_sequence_components(child))
            return collected
        if cls_name in ("SourceClip", "Filler"):
            return [segment]
        return []

    def parse(self, payload: DecodedPayload, context: AdapterContext) -> CanonicalProject:
        if not self._available():
            raise AdapterUnavailable(
                "AAF parsing requires pyaaf2; install it or export FCPXML/OTIO from the host",
                details={"application": self.application},
            )
        try:
            import aaf2  # type: ignore
        except Exception as error:  # noqa: BLE001 - optional dependency boundary
            raise AdapterUnavailable(f"pyaaf2 (aaf2) cannot be imported: {error}") from error

        from uep.interchange.model.project import (
            CanonicalProject,
            ClipItem,
            GapItem,
            MediaAsset,
            MediaRepresentation,
            ProjectIdentity,
            TimeRange,
            TimeValue,
            Timebase,
            Timeline,
            Track,
        )

        frame_rate = Timebase(num=24)
        tracks: List[Track] = []
        assets: List[MediaAsset] = []
        assets_by_uri: Dict[str, Tuple[str, str]] = {}
        representations: List[MediaRepresentation] = []
        comp_name = Path(payload.source_path).stem or "AAF Project"

        source_path = Path(payload.source_path) if payload.source_path else None
        open_target: Any = str(source_path) if (source_path and source_path.is_file()) else io.BytesIO(payload.data)
        try:
            with aaf2.open(open_target, "r") as handle:
                comps = list(handle.content.compositionmobs())
                if not comps:
                    raise AdapterParseError("AAF contains no composition mob")
                composition = comps[0]
                comp_name = str(getattr(composition, "name", "") or comp_name)
                video_idx = 0
                audio_idx = 0
                for slot in getattr(composition, "slots", []) or []:
                    segment = getattr(slot, "segment", None)
                    if segment is None:
                        continue
                    media_kind = str(getattr(segment, "media_kind", "") or "")
                    if media_kind == "Picture":
                        track_kind = "video"
                    elif media_kind == "Sound":
                        track_kind = "audio"
                    else:
                        continue
                    timebase = self._extract_aaf_timebase(getattr(slot, "edit_rate", None), frame_rate)
                    if not tracks:
                        frame_rate = timebase
                    components = self._collect_sequence_components(segment)
                    items: List[Any] = []
                    cursor = 0
                    for comp in components:
                        cname = type(comp).__name__
                        if cname == "OperationGroup":
                            sub_comps = self._collect_sequence_components(comp)
                            if sub_comps:
                                components_to_walk = sub_comps
                            else:
                                length = int(getattr(comp, "length", 0) or 0)
                                if length > 0:
                                    items.append(
                                        GapItem(
                                            gap_id=f"aaf_gap_{len(tracks)}_{len(items)}",
                                            record_range=TimeRange(
                                                start=TimeValue(value=cursor, timebase=timebase),
                                                duration=TimeValue(value=length, timebase=timebase),
                                            ),
                                        )
                                    )
                                    cursor += length
                                continue
                        else:
                            components_to_walk = [comp]
                        for item in components_to_walk:
                            iname = type(item).__name__
                            length = int(getattr(item, "length", 0) or 0)
                            if length <= 0:
                                continue
                            if iname == "Transition":
                                continue
                            if iname == "Filler":
                                items.append(
                                    GapItem(
                                        gap_id=f"aaf_gap_{len(tracks)}_{len(items)}",
                                        record_range=TimeRange(
                                            start=TimeValue(value=cursor, timebase=timebase),
                                            duration=TimeValue(value=length, timebase=timebase),
                                        ),
                                    )
                                )
                                cursor += length
                                continue
                            if iname != "SourceClip":
                                continue
                            mob = getattr(item, "mob", None)
                            clip_name = str(getattr(mob, "name", "") or "AAF Clip")
                            raw_locator = self._resolve_mob_locator(mob) or clip_name
                            locator_uri = path_uri(raw_locator) or raw_locator
                            if locator_uri in assets_by_uri:
                                asset_id, representation_id = assets_by_uri[locator_uri]
                            else:
                                asset_id = f"asset_{len(assets) + 1:04d}"
                                representation_id = f"representation_{len(representations) + 1:04d}"
                                assets_by_uri[locator_uri] = (asset_id, representation_id)
                                assets.append(
                                    MediaAsset(
                                        asset_id=asset_id,
                                        uri=locator_uri,
                                        original_paths=[locator_uri],
                                        media_type=Path(locator_uri).suffix.lstrip(".") or "aaf",
                                        frame_rate=timebase,
                                    )
                                )
                                representations.append(
                                    MediaRepresentation(
                                        representation_id=representation_id,
                                        asset_id=asset_id,
                                        uri=locator_uri,
                                        duration_ns=timebase.ticks_to_ns(length),
                                    )
                                )
                            start = max(0, int(getattr(item, "start", 0) or 0))
                            items.append(
                                ClipItem(
                                    clip_id=f"aaf_clip_{len(tracks)}_{len(items)}",
                                    name=clip_name,
                                    media_representation_id=representation_id,
                                    source_range=TimeRange(
                                        start=TimeValue(value=start, timebase=timebase),
                                        duration=TimeValue(value=length, timebase=timebase),
                                    ),
                                    record_range=TimeRange(
                                        start=TimeValue(value=cursor, timebase=timebase),
                                        duration=TimeValue(value=length, timebase=timebase),
                                    ),
                                )
                            )
                            cursor += length
                    if not items:
                        continue
                    if track_kind == "video":
                        video_idx += 1
                        default_name = f"V{video_idx}"
                    else:
                        audio_idx += 1
                        default_name = f"A{audio_idx}"
                    tracks.append(
                        Track(
                            track_id=f"aaf_track_{getattr(slot, 'slot_id', len(tracks) + 1)}",
                            name=str(getattr(slot, "name", "") or default_name),
                            kind=track_kind,
                            items=items,
                            index=len(tracks),
                        )
                    )
        except AdapterParseError:
            raise
        except Exception as error:  # noqa: BLE001 - AAF boundary
            raise AdapterParseError(f"cannot open AAF: {error}") from error

        if not tracks:
            tracks = [Track(track_id="aaf_track_1", name="V1", kind="video", items=[], index=0)]
        identity = ProjectIdentity(
            project_id=f"aaf_{payload.sha256[:16]}",
            name=comp_name,
            source_application=self.application,
            source_version=context.source_version,
            platform=context.platform,
            native_format=self.default_format,
            source_path=context.source_path or payload.source_path,
            sha256=payload.original_sha256,
            evidence=EvidenceLevel.OBSERVED,
        )
        timeline = Timeline(
            timeline_id="aaf_timeline",
            name=identity.name,
            tracks=tracks,
            frame_rate=frame_rate,
            start=TimeValue.zero(frame_rate),
        )
        return CanonicalProject(
            project_id=identity.project_id,
            name=identity.name,
            source=identity,
            timelines=[timeline],
            media_assets=assets,
            media_representations=representations,
        )

    def serialize(self, project: CanonicalProject, context: AdapterContext) -> GeneratedProject:
        writer = context.options.get("pyaaf2_writer")
        if callable(writer):
            data = writer(project, context)
            return GeneratedProject(
                application=self.application,
                format=self.default_format,
                filename=f"{_safe_name(project.name)}.aaf",
                media_type="application/octet-stream",
                data=bytes(data),
                warnings=["AAF writing is delegated to an installed pyaaf2 writer"],
            )
        raise AdapterWriteUnavailable(
            "AAF writing is not verified; use an official AAF SDK writer or export FCPXML/OTIO",
            details={"application": self.application},
        )

    def capabilities(self) -> AdapterCapabilities:
        available = self._available()
        return AdapterCapabilities(
            application=self.application,
            display_name=self.display_name,
            formats=[self.default_format],
            versions=["*"],
            reads=available,
            writes=False,
            native_read=available,
            native_write=False,
            feature_support={
                "timeline.clips": "EXACT" if available else "BLOCKED",
                "timeline.tracks": "EXACT" if available else "BLOCKED",
                "timeline.transitions": "PRESERVED_OPAQUE" if available else "BLOCKED",
                "effect.speed": "PRESERVED_OPAQUE" if available else "BLOCKED",
                "effect.audio": "APPROXIMATED" if available else "BLOCKED",
            },
            evidence=EvidenceLevel.INFERRED,
            platforms=["any"],
            status="EXPERIMENTAL" if available else "UNAVAILABLE",
            warnings=[] if available else ["pyaaf2 is not installed; AAF is read-only and unavailable"],
        )
