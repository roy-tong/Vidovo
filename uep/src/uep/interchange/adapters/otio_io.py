"""Canonical -> OTIO serialization and safe OTIO file I/O.

Split from ``otio_bridge.py`` to keep both modules concise and below the
repository size limit.  ``otio_bridge`` re-exports the public functions.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict

import opentimelineio as otio

from uep.interchange.codecs.base import DecodedPayload
from uep.interchange.errors import AdapterParseError, ResourceLimitError
from uep.interchange.model.project import (
    CanonicalProject,
    ClipItem,
    Effect,
    GapItem,
    NestedItem,
    TimeRange,
    TimeValue,
    Timebase,
    Track,
    TransitionItem,
)

UEP_METADATA_KEY = "org.ovolab.uep"
UEP_INTEROP_KEY = "org.ovolab.uep.interop"


def plain_metadata(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): plain_metadata(item) for key, item in value.items()}
    if value.__class__.__name__ == "AnyDictionary":
        return {str(key): plain_metadata(item) for key, item in value.items()}
    if value.__class__.__name__ in ("AnyVector", "SerializableCollection"):
        return [plain_metadata(item) for item in value]
    if hasattr(value, "items") and not isinstance(value, (str, bytes)):
        try:
            return {str(key): plain_metadata(item) for key, item in value.items()}
        except (TypeError, ValueError):
            return value
    if isinstance(value, (list, tuple)):
        return [plain_metadata(item) for item in value]
    return value


def _media_reference(project: CanonicalProject, clip: ClipItem):
    representations = project.representation_by_id()
    assets = project.media_by_id()
    representation = representations.get(clip.media_representation_id or "")
    if representation is None:
        return otio.schema.MissingReference()
    asset = assets.get(representation.asset_id)
    duration_ns = representation.duration_ns or (asset.duration_ns if asset else None)
    timebase = representation.frame_rate or (asset.frame_rate if asset else None) or Timebase(num=24)
    if not duration_ns or duration_ns <= 0:
        duration_ns = timebase.ticks_to_ns(1)
    available_range = TimeRange(
        start=TimeValue.zero(timebase),
        duration=TimeValue.from_ns(max(duration_ns, timebase.ticks_to_ns(1)), timebase),
    ).to_otio()
    metadata: Dict[str, Any] = {
        UEP_METADATA_KEY: {
            "asset_id": representation.asset_id,
            "representation_id": representation.representation_id,
            "sha256": representation.sha256,
            "width": representation.width,
            "height": representation.height,
            "media_type": asset.media_type if asset else None,
        }
    }
    # The FCP7/FCPXML adapters build XPath predicates from the URL; an
    # apostrophe in a real path breaks ElementTree.  Percent-encoding is a
    # valid URI representation and is decoded again by media relink.
    target_url = representation.uri.replace("'", "%27")
    return otio.schema.ExternalReference(
        target_url=target_url,
        available_range=available_range,
        metadata=metadata,
    )


def _otio_effect(effect: Effect):
    metadata = {
        UEP_METADATA_KEY: {
            "effect_id": effect.effect_id,
            "vendor": effect.vendor,
            "parameters": effect.parameters,
            "keyframes": [curve.model_dump(mode="json") for curve in effect.keyframes],
        }
    }
    return otio.schema.Effect(
        name=effect.name,
        effect_name=effect.effect_type,
        metadata=metadata,
    )


def _clip_to_otio(project: CanonicalProject, clip: ClipItem) -> otio.schema.Clip:
    metadata = dict(clip.metadata)
    uep_metadata = {
        "project_id": project.project_id,
        "clip_id": clip.clip_id,
        "media_representation_id": clip.media_representation_id,
        "speed": clip.speed.model_dump(mode="json"),
        "transform": clip.transform.model_dump(mode="json"),
        "crop": clip.crop.model_dump(mode="json"),
        "audio": clip.audio.model_dump(mode="json"),
        "color": clip.color.model_dump(mode="json"),
        "keyframes": [curve.model_dump(mode="json") for curve in clip.keyframes],
        "markers": [marker.model_dump(mode="json") for marker in clip.markers],
        "transitions": [transition.model_dump(mode="json") for transition in clip.transitions],
    }
    metadata[UEP_METADATA_KEY] = uep_metadata
    otio_clip = otio.schema.Clip(
        name=clip.name,
        media_reference=_media_reference(project, clip),
        source_range=clip.source_range.to_otio(),
        metadata=metadata,
    )
    if not clip.speed.is_identity():
        scalar = clip.speed.ratio
        if clip.speed.reverse:
            scalar = -scalar
        otio_clip.effects.append(otio.schema.LinearTimeWarp(time_scalar=scalar))
    for effect in clip.effects:
        otio_clip.effects.append(_otio_effect(effect))
    return otio_clip


def _track_to_otio(project: CanonicalProject, track: Track) -> otio.schema.Track:
    kind = {
        "video": otio.schema.TrackKind.Video,
        "audio": otio.schema.TrackKind.Audio,
        "subtitle": otio.schema.TrackKind.Video,
        "other": otio.schema.TrackKind.Video,
    }[track.kind]
    otio_track = otio.schema.Track(
        name=track.name,
        kind=kind,
        metadata={UEP_METADATA_KEY: {"track_id": track.track_id, "locked": track.locked}},
    )
    cursor_ns = 0
    for item in track.items:
        if isinstance(item, GapItem):
            gap_timebase = item.record_range.timebase
            otio_track.append(
                otio.schema.Gap(
                    source_range=TimeRange(
                        start=TimeValue.zero(gap_timebase),
                        duration=item.record_range.duration,
                    ).to_otio(),
                    name=item.name,
                )
            )
            cursor_ns = item.record_range.end.to_ns()
            continue
        if isinstance(item, TransitionItem):
            duration = item.transition.duration
            half = TimeValue(
                value=max(1, duration.value // 2), timebase=duration.timebase
            ).to_otio()
            otio_track.append(
                otio.schema.Transition(
                    name=item.transition.name,
                    transition_type=item.transition.transition_type,
                    in_offset=half,
                    out_offset=half,
                    metadata={UEP_METADATA_KEY: {"transition_id": item.transition.transition_id}},
                )
            )
            continue
        if isinstance(item, NestedItem):
            stack = otio.schema.Stack(
                name=item.name,
                source_range=item.record_range.to_otio(),
                metadata={UEP_METADATA_KEY: {"nested_id": item.nested_id}},
            )
            for nested_track in item.timeline.tracks:
                stack.append(_track_to_otio(project, nested_track))
            otio_track.append(stack)
            cursor_ns = item.record_range.end.to_ns()
            continue
        if isinstance(item, ClipItem):
            start_ns = item.record_range.start.to_ns()
            if start_ns > cursor_ns:
                gap_timebase = item.record_range.timebase
                otio_track.append(
                    otio.schema.Gap(
                        source_range=TimeRange.from_ns(0, start_ns - cursor_ns, gap_timebase).to_otio()
                    )
                )
            otio_track.append(_clip_to_otio(project, item))
            cursor_ns = item.record_range.end.to_ns()
    return otio_track


def otio_from_canonical(project: CanonicalProject) -> otio.schema.Timeline:
    timeline = otio.schema.Timeline(
        name=project.name,
        metadata={
            UEP_METADATA_KEY: {
                "project_id": project.project_id,
                "source": project.source.model_dump(mode="json"),
                "frame_rate": float(project.primary_timeline.frame_rate.rate)
                if project.primary_timeline
                else None,
                "feature_inventory": project.feature_inventory(),
                "spatial_delivery": plain_metadata(project.metadata.get("spatial_delivery")),
                "spatial_trajectories": [
                    trajectory.model_dump(mode="json")
                    for trajectory in project.spatial_trajectories
                ],
                "vendor_extensions": [
                    {
                        "namespace": extension.namespace,
                        "vendor": extension.vendor,
                        "document": extension.document,
                    }
                    for extension in project.vendor_extensions
                ],
            }
        },
    )
    for canonical_timeline in project.timelines:
        for track in canonical_timeline.tracks:
            timeline.tracks.append(_track_to_otio(project, track))
    return timeline


def _as_timeline(value):
    if isinstance(value, otio.schema.Timeline):
        return value
    if isinstance(value, otio.schema.SerializableCollection):
        for child in value:
            if isinstance(child, otio.schema.Timeline):
                return child
    raise AdapterParseError(
        f"adapter returned {type(value).__name__}, expected an OTIO Timeline"
    )


def _decode_utf8(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def read_otio_payload(payload: DecodedPayload, adapter_name: str):
    data = payload.data
    if adapter_name == "otio_json":
        try:
            return _as_timeline(
                otio.adapters.read_from_string(_decode_utf8(data), adapter_name="otio_json")
            )
        except Exception as error:  # noqa: BLE001 - OTIO boundary
            raise AdapterParseError(f"cannot parse OTIO JSON: {error}") from error
    if adapter_name in ("fcp_xml", "fcpx_xml"):
        try:
            return _as_timeline(
                otio.adapters.read_from_string(_decode_utf8(data), adapter_name=adapter_name)
            )
        except Exception as first_error:  # noqa: BLE001 - adapter fallback
            with tempfile.NamedTemporaryFile(suffix=".xml", delete=False) as stream:
                stream.write(data)
                temporary = Path(stream.name)
            try:
                return _as_timeline(
                    otio.adapters.read_from_file(str(temporary), adapter_name=adapter_name)
                )
            except Exception as error:  # noqa: BLE001 - OTIO boundary
                raise AdapterParseError(
                    f"cannot parse {adapter_name}: {error or first_error}"
                ) from error
            finally:
                temporary.unlink(missing_ok=True)
    if adapter_name == "otioz":
        # When CompressionCodecProvider decoded an .otioz ZIP, payload.data is
        # already the inner content.otio JSON rather than raw ZIP bytes.
        if not data.startswith(b"PK\x03\x04") and data.lstrip().startswith(b"{"):
            try:
                return _as_timeline(
                    otio.adapters.read_from_string(_decode_utf8(data), adapter_name="otio_json")
                )
            except Exception as error:  # noqa: BLE001 - OTIO boundary
                raise AdapterParseError(f"cannot parse decompressed OTIOZ JSON: {error}") from error
        with tempfile.NamedTemporaryFile(suffix=".otioz", delete=False) as stream:
            stream.write(data)
            temporary = Path(stream.name)
        try:
            return _as_timeline(
                otio.adapters.read_from_file(str(temporary), adapter_name="otioz")
            )
        except Exception as error:  # noqa: BLE001 - OTIO boundary
            raise AdapterParseError(f"cannot parse OTIOZ: {error}") from error
        finally:
            temporary.unlink(missing_ok=True)
    if adapter_name == "otiod":
        directory = Path(tempfile.mkdtemp(prefix="uep-otiod-"))
        resolved_root = directory.resolve()
        try:
            for entry in payload.entries:
                if entry.data is None:
                    continue
                clean_name = entry.name.replace("\\", "/")
                if clean_name.startswith("/") or ".." in clean_name.split("/") or (
                    len(clean_name) > 1 and clean_name[1] == ":"
                ):
                    raise ResourceLimitError(f"OTIOD entry escapes root: {entry.name}")
                target = (directory / clean_name).resolve()
                if not target.is_relative_to(resolved_root):
                    raise ResourceLimitError(f"OTIOD entry escapes root: {entry.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(entry.data)
            return _as_timeline(
                otio.adapters.read_from_file(str(directory), adapter_name="otiod")
            )
        except ResourceLimitError:
            raise
        except Exception as error:  # noqa: BLE001 - OTIO boundary
            raise AdapterParseError(f"cannot parse OTIOD: {error}") from error
        finally:
            shutil.rmtree(directory, ignore_errors=True)
    raise AdapterParseError(f"unsupported OTIO adapter: {adapter_name}")


def write_otio_timeline(timeline, adapter_name: str) -> bytes:
    if adapter_name == "otio_json":
        return otio.adapters.write_to_string(timeline, adapter_name="otio_json").encode("utf-8")
    if adapter_name in ("fcp_xml", "fcpx_xml"):
        return otio.adapters.write_to_string(timeline, adapter_name=adapter_name).encode("utf-8")
    if adapter_name == "otioz":
        directory = Path(tempfile.mkdtemp(prefix="uep-otioz-"))
        temporary = directory / "timeline.otioz"
        try:
            otio.adapters.write_to_file(timeline, str(temporary), adapter_name="otioz")
            return temporary.read_bytes()
        finally:
            shutil.rmtree(directory, ignore_errors=True)
    raise AdapterParseError(f"unsupported OTIO write adapter: {adapter_name}")
