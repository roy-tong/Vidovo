from __future__ import annotations

from pathlib import Path
from typing import Optional

import opentimelineio as otio

from uep.project import Representation, ShotBinding, UEPProject
from uep.temporal import TimeBase

UEP_METADATA_KEY = "org.ovolab.uep"


def _rational_time(media_time_ns: int, representation: Representation) -> otio.opentime.RationalTime:
    time_base = TimeBase(num=representation.frame_rate_den, den=representation.frame_rate_num)
    frame = time_base.ns_to_frame_rounded(media_time_ns)
    rate = representation.frame_rate_num / representation.frame_rate_den
    return otio.opentime.RationalTime(frame, rate)


def _clip_for_shot(shot: ShotBinding, representation: Representation) -> otio.schema.Clip:
    start_ns, end_ns = shot.source_range_ns
    available_range = otio.opentime.TimeRange(
        start_time=otio.opentime.RationalTime(0, representation.frame_rate_num / representation.frame_rate_den),
        duration=_rational_time(representation.duration_ns, representation),
    )
    media_reference = otio.schema.ExternalReference(
        target_url=representation.uri,
        available_range=available_range,
    )
    clip = otio.schema.Clip(name=shot.shot_id, media_reference=media_reference)
    clip.source_range = otio.opentime.TimeRange(
        start_time=_rational_time(shot.handle_before_ns, representation),
        duration=_rational_time(end_ns - start_ns, representation),
    )
    clip.metadata[UEP_METADATA_KEY] = {
        "shot_id": shot.shot_id,
        "clip_instance_id": shot.clip_instance_id,
        "representation_id": shot.representation_id,
        "render_recipe_sha256": shot.render_recipe_sha256,
    }
    return clip


def build_timeline(project: UEPProject, output_path: Optional[Path] = None) -> otio.schema.Timeline:
    timeline = otio.schema.Timeline(name=project.manifest.name)
    timeline.metadata[UEP_METADATA_KEY] = {"project_id": project.manifest.project_id}
    track = otio.schema.Track(name="V1", kind=otio.schema.TrackKind.Video)
    representations = project.representations()
    for shot in project.shots():
        try:
            representation = representations[shot.representation_id]
        except KeyError as error:
            raise ValueError(f"missing representation {shot.representation_id}") from error
        track.append(_clip_for_shot(shot, representation))
    timeline.tracks.append(track)
    destination = output_path or project.path / "timelines" / "main.otio"
    destination.parent.mkdir(parents=True, exist_ok=True)
    otio.adapters.write_to_file(timeline, str(destination), adapter_name="otio_json")
    return timeline


def export_timeline(project: UEPProject, target: str, output_path: Path) -> None:
    timeline_path = project.path / "timelines" / "main.otio"
    if not timeline_path.exists():
        build_timeline(project)
    timeline = otio.adapters.read_from_file(str(timeline_path))
    adapters = {"resolve": "otio_json", "premiere": "fcp_xml", "final-cut": "fcpx_xml"}
    try:
        adapter = adapters[target]
    except KeyError as error:
        raise ValueError(f"unsupported export target: {target}") from error
    output_path.parent.mkdir(parents=True, exist_ok=True)
    otio.adapters.write_to_file(timeline, str(output_path), adapter_name=adapter)
