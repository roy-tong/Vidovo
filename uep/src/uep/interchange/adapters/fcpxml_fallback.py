"""Minimal FCPXML fallback parser.

The OTIO FCPXML adapter is authoritative for complete timelines, but real
FCPXML 1.7–1.11 files often omit sequence duration/offset attributes or use
sparse asset-clip spines that the adapter rejects.  This fallback reads the
documented XML structure directly and never claims more than it preserves.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from typing import Dict, List, Optional

from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.model.enums import EvidenceLevel
from uep.interchange.model.project import (
    CanonicalProject,
    ClipItem,
    GapItem,
    MediaAsset,
    MediaRepresentation,
    ObjectIdentity,
    ProjectIdentity,
    Provenance,
    TimeRange,
    TimeValue,
    Timebase,
    Timeline,
    Track,
    Transition,
    TransitionItem,
    VendorExtension,
)

_NAMESPACE = re.compile(r"\{[^}]+\}")


def _local(tag: str) -> str:
    return _NAMESPACE.sub("", tag)


def _text(element: ET.Element, name: str, default: Optional[str] = None) -> Optional[str]:
    value = element.attrib.get(name)
    return value if value is not None else default


def _seconds(value: Optional[str]) -> Optional[Fraction]:
    if not value:
        return None
    text = value.strip()
    if text.endswith("s"):
        text = text[:-1]
    if "/" in text:
        numerator, denominator = text.split("/", 1)
        try:
            den_int = int(denominator)
            if den_int == 0:
                return None
            return Fraction(int(numerator), den_int)
        except ValueError:
            return None
    try:
        return Fraction(text)
    except ValueError:
        return None


def _time(value: Optional[str], rate: Timebase) -> Optional[TimeValue]:
    seconds = _seconds(value)
    if seconds is None:
        return None
    return TimeValue.from_seconds(seconds, rate)


def _frame_rate(value: Optional[str], fallback: Timebase = Timebase(num=25)) -> Timebase:
    if not value:
        return fallback
    seconds = _seconds(value)
    if seconds and seconds > 0:
        return Timebase(num=seconds.denominator, den=seconds.numerator)
    match = re.search(r"(\d+)p(\d+)", value)
    if match:
        return Timebase(num=int(match.group(2)), den=1)
    return fallback


def _asset_map(root: ET.Element) -> tuple[Dict[str, ET.Element], Dict[str, ET.Element]]:
    assets: Dict[str, ET.Element] = {}
    formats: Dict[str, ET.Element] = {}
    for element in root.iter():
        if _local(element.tag) == "asset":
            asset_id = element.attrib.get("id")
            if asset_id:
                assets[asset_id] = element
        elif _local(element.tag) == "format":
            format_id = element.attrib.get("id")
            if format_id:
                formats[format_id] = element
    return assets, formats


def _project_name(root: ET.Element, payload: DecodedPayload) -> str:
    for element in root.iter():
        if _local(element.tag) in ("project", "event"):
            name = element.attrib.get("name")
            if name:
                return name
    return payload.source_path.rsplit("/", 1)[-1].rsplit(".", 1)[0]


def _media(
    resource: Optional[ET.Element],
    assets: Dict[str, MediaAsset],
    representations: Dict[str, MediaRepresentation],
    rate: Timebase,
    source_version: Optional[str],
) -> Optional[str]:
    if resource is None:
        return None
    source = resource.attrib.get("src")
    if not source:
        for child in resource:
            if _local(child.tag) == "media-rep" and child.attrib.get("src"):
                source = child.attrib.get("src")
                break
    if not source:
        return None
    asset_id = f"fcpxml_asset_{hashlib.sha256(source.encode('utf-8')).hexdigest()[:12]}"
    representation_id = f"fcpxml_representation_{asset_id[-12:]}"
    duration = _seconds(resource.attrib.get("duration"))
    duration_ns = int(duration * 1_000_000_000) if duration else None
    if asset_id not in assets:
        assets[asset_id] = MediaAsset(
            asset_id=asset_id,
            uri=source,
            media_type=source.rsplit(".", 1)[-1] if "." in source else "unknown",
            duration_ns=duration_ns,
            width=int(resource.attrib["width"]) if resource.attrib.get("width") else None,
            height=int(resource.attrib["height"]) if resource.attrib.get("height") else None,
            frame_rate=rate,
            original_paths=[source],
            provenance=Provenance(
                source_application="final-cut",
                source_version=source_version,
                source_path=source,
                adapter="fcpxml-fallback",
                evidence=EvidenceLevel.OBSERVED,
            ),
        )
    if representation_id not in representations:
        representations[representation_id] = MediaRepresentation(
            representation_id=representation_id,
            asset_id=asset_id,
            uri=source,
            duration_ns=duration_ns,
            width=int(resource.attrib["width"]) if resource.attrib.get("width") else None,
            height=int(resource.attrib["height"]) if resource.attrib.get("height") else None,
            frame_rate=rate,
        )
    return representation_id


def parse_fcpxml(payload: DecodedPayload, source_version: Optional[str] = None) -> CanonicalProject:
    try:
        root = ET.fromstring(payload.data)
    except ET.ParseError as error:
        raise ValueError(f"invalid FCPXML: {error}") from error
    assets_xml, formats = _asset_map(root)
    sequence = next((element for element in root.iter() if _local(element.tag) == "sequence"), None)
    if sequence is None:
        raise ValueError("FCPXML has no sequence")
    format_ref = sequence.attrib.get("format")
    format_element = formats.get(format_ref or "")
    rate = _frame_rate(format_element.attrib.get("frameDuration") if format_element is not None else None)
    timeline_name = _project_name(root, payload)
    assets: Dict[str, MediaAsset] = {}
    representations: Dict[str, MediaRepresentation] = {}
    items: List[object] = []
    identities: List[ObjectIdentity] = []
    cursor = 0
    spine = next((element for element in sequence.iter() if _local(element.tag) == "spine"), sequence)
    for index, element in enumerate(list(spine)):
        tag = _local(element.tag)
        offset = _time(element.attrib.get("offset"), rate) or TimeValue(value=cursor, timebase=rate)
        duration = _time(element.attrib.get("duration"), rate)
        if duration is None:
            resource = assets_xml.get(element.attrib.get("ref", ""))
            duration = _time(resource.attrib.get("duration") if resource is not None else None, rate)
        if duration is None or duration.value <= 0:
            continue
        record_range = TimeRange(start=offset, duration=duration)
        if tag == "gap":
            items.append(
                GapItem(
                    record_range=record_range,
                    gap_id=element.attrib.get("id") or f"fcpxml_gap_{index}",
                    name=element.attrib.get("name", "Gap"),
                )
            )
            cursor = offset.value + duration.value
            continue
        if tag == "transition":
            items.append(
                TransitionItem(
                    record_range=record_range,
                    transition=Transition(
                        transition_id=element.attrib.get("id") or f"fcpxml_transition_{index}",
                        name=element.attrib.get("name", "Transition"),
                        transition_type=element.attrib.get("transitionType", "cross-dissolve"),
                        duration=duration,
                    ),
                )
            )
            cursor = offset.value + duration.value
            continue
        resource = assets_xml.get(element.attrib.get("ref", ""))
        representation_id = _media(resource, assets, representations, rate, source_version)
        source_start = _time(element.attrib.get("start"), rate) or TimeValue.zero(rate)
        clip_id = element.attrib.get("id") or f"fcpxml_clip_{index}"
        clip = ClipItem(
            clip_id=clip_id,
            name=element.attrib.get("name") or tag.replace("-", " ").title(),
            media_representation_id=representation_id,
            source_range=TimeRange(start=source_start, duration=duration),
            record_range=record_range,
            metadata={"native_tag": tag, "audio_role": element.attrib.get("audioRole")},
            provenance=Provenance(
                source_application="final-cut",
                source_version=source_version,
                source_object_id=clip_id,
                adapter="fcpxml-fallback",
                evidence=EvidenceLevel.OBSERVED,
            ),
        )
        items.append(clip)
        identities.append(
            ObjectIdentity(
                uep_id=clip_id,
                object_type="clip",
                source_application="final-cut",
                source_object_id=clip_id,
                provenance=clip.provenance,
            )
        )
        cursor = offset.value + duration.value
    duration_ns = max((item.record_range.end.to_ns() for item in items), default=0)
    timeline = Timeline(
        timeline_id="fcpxml_timeline",
        name=timeline_name,
        tracks=[
            Track(
                track_id="fcpxml_track_1",
                name="V1",
                kind="video",
                items=items,
                index=0,
            )
        ],
        frame_rate=rate,
        start=TimeValue.zero(rate),
        duration=TimeValue.from_ns(duration_ns, rate) if duration_ns else None,
        metadata={"native_format": "fcpxml", "fallback_parser": True},
    )
    identity = ProjectIdentity(
        project_id=f"fcpxml_{payload.original_sha256[:16]}",
        name=timeline_name,
        source_application="final-cut",
        source_version=source_version,
        native_format="fcpxml",
        source_path=payload.source_path,
        sha256=payload.original_sha256,
        evidence=EvidenceLevel.OBSERVED,
    )
    return CanonicalProject(
        project_id=identity.project_id,
        name=identity.name,
        source=identity,
        timelines=[timeline],
        media_assets=list(assets.values()),
        media_representations=list(representations.values()),
        vendor_extensions=[
            VendorExtension(
                namespace="final-cut",
                vendor="Apple",
                document="fcpxml",
                payload={"version": root.attrib.get("version"), "fallback_parser": True},
                source_version=root.attrib.get("version"),
                evidence=EvidenceLevel.OBSERVED,
            )
        ],
        object_identities=identities,
        provenance=[
            Provenance(
                source_application="final-cut",
                source_version=source_version,
                source_path=payload.source_path,
                adapter="fcpxml-fallback",
                evidence=EvidenceLevel.OBSERVED,
            )
        ],
    )
