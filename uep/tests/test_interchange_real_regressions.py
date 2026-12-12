import gzip
import json
import zipfile
from pathlib import Path

import opentimelineio as otio

from uep.interchange.adapters.base import AdapterContext
from uep.interchange.adapters.capcut import CapCutAdapter
from uep.interchange.adapters.insta360 import Insta360Adapter
from uep.interchange.adapters.jianying import JianyingAdapter
from uep.interchange.adapters.json_draft import path_uri
from uep.interchange.adapters.otio_bridge import canonical_from_otio, otio_from_canonical
from uep.interchange.adapters.premiere import PremiereAdapter
from uep.interchange.adapters.resolve import ResolveAdapter
from uep.interchange.adapters.standard import FCPXMLAdapter
from uep.interchange.codecs import CodecContext, DecodedPayload, SourceData, default_codec_registry
from uep.interchange.forensics import scan_project
from uep.interchange.model.enums import GateStatus
from uep.interchange.model.project import (
    CanonicalProject,
    ClipItem,
    MediaAsset,
    MediaRepresentation,
    ProjectIdentity,
    TimeRange,
    TimeValue,
    Timebase,
    Timeline,
    Track,
)
from uep.interchange.validation import StructuralValidator

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures/interchange"

PRPROJ_WITH_TRACK_GROUPS = '''<?xml version="1.0" encoding="UTF-8"?>
<PremiereData Version="35">
  <Project ObjectID="1"><Name>Real Chain</Name><Children>
    <Sequence ObjectUID="seq-1"><Name>Seq</Name><Timebase>254016000000</Timebase>
      <TrackGroups><TrackGroup Index="0"><Second ObjectRef="76"/></TrackGroup></TrackGroups>
    </Sequence>
  </Children></Project>
  <EditTextColumn ObjectID="76"/>
  <AudioTrackGroup ObjectID="76"><TrackGroup><Tracks><Track Index="0" ObjectURef="track-1"/></Tracks></TrackGroup></AudioTrackGroup>
  <EditTextColumn ObjectID="88"/>
  <AudioClipTrack ObjectUID="track-1"><ClipTrack>
    <Track><Index>0</Index></Track>
    <ClipItems><TrackItems><TrackItem Index="0" ObjectRef="88"/></TrackItems></ClipItems>
  </ClipTrack></AudioClipTrack>
  <AudioClipTrackItem ObjectID="88"><ClipTrackItem>
    <TrackItem><Start>1000</Start><End>2000</End></TrackItem>
    <SubClip ObjectRef="89"/>
  </ClipTrackItem></AudioClipTrackItem>
  <SubClip ObjectID="89"><Name>Take.wav</Name><Clip ObjectRef="90"/></SubClip>
  <EditTextColumn ObjectID="90"/>
  <AudioClip ObjectID="90"><Clip><Source ObjectRef="91"/><InPoint>0</InPoint><OutPoint>1000</OutPoint></Clip></AudioClip>
  <AudioMediaSource ObjectID="91"><MediaSource><Media ObjectURef="media-1"/></MediaSource></AudioMediaSource>
  <Media ObjectUID="media-1"><FilePath>C:/media/Take.wav</FilePath></Media>
</PremiereData>
'''

BBC_FCPXML = '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.7"><resources>
<asset id="r1" src="file:///media/we're-here.mp4" start="0s" duration="10s" hasVideo="1" hasAudio="1" format="r2"/>
<format id="r2" name="FFVideoFormat720p25"/>
</resources><library><event name="Event"><project name="Project"><sequence format="r2"><spine>
<asset-clip name="we're here" ref="r1" start="0s" duration="5s" audioRole="dialogue"/>
</spine></sequence></project></event></library></fcpxml>
'''


def _payload_from_file(path: Path):
    source = SourceData.from_path(path)
    return source, default_codec_registry().decode(source, CodecContext())


def _decode(data: bytes, filename: str, path: Path):
    return DecodedPayload.from_source(
        "test",
        SourceData(
            path=path,
            data=data,
            filename=filename,
            sha256="0" * 64,
            size_bytes=len(data),
        ),
        data,
        container="text",
    )


def _project_with_media(media_duration_ns=10_000_000_000, clip_duration_ns=5_000_000_000):
    timebase = Timebase(num=24)
    media_range = TimeRange(
        start=TimeValue(value=0, timebase=timebase),
        duration=TimeValue.from_ns(media_duration_ns, timebase),
    )
    clip_range = TimeRange(
        start=TimeValue(value=0, timebase=timebase),
        duration=TimeValue.from_ns(clip_duration_ns, timebase),
    )
    asset = MediaAsset(
        asset_id="asset_1",
        uri="file:///media/source.mp4",
        media_type="mp4",
        duration_ns=media_duration_ns,
        width=1920,
        height=1080,
        frame_rate=timebase,
    )
    representation = MediaRepresentation(
        representation_id="representation_1",
        asset_id="asset_1",
        uri=asset.uri,
        duration_ns=media_duration_ns,
        width=1920,
        height=1080,
        frame_rate=timebase,
    )
    clip = ClipItem(
        clip_id="clip_1",
        name="Clip One",
        media_representation_id="representation_1",
        source_range=media_range,
        record_range=clip_range,
    )
    timeline = Timeline(
        timeline_id="timeline_1",
        name="Timeline",
        tracks=[Track(track_id="track_1", name="V1", items=[clip], index=0)],
        frame_rate=timebase,
    )
    return CanonicalProject(
        project_id="project_1",
        name="Project",
        source=ProjectIdentity(project_id="project_1", name="Project", source_application="premiere"),
        timelines=[timeline],
        media_assets=[asset],
        media_representations=[representation],
    )


def test_premiere_track_groups_objecturef_and_media_chain(tmp_path):
    path = tmp_path / "real_chain.prproj"
    path.write_bytes(gzip.compress(PRPROJ_WITH_TRACK_GROUPS.encode("utf-8")))
    _, payload = _payload_from_file(path)
    project = PremiereAdapter().parse(payload, AdapterContext(source_path=str(path)))

    clip = project.all_clips()[0]
    assert clip.name == "Take.wav"
    assert len(project.primary_timeline.tracks) == 1
    assert project.media_assets[0].uri.endswith("Take.wav")
    assert project.primary_timeline.frame_rate.num == 254_016_000_000


def test_resolve_drp_zip_seqcontainer_parses(tmp_path):
    drt = FIXTURES / "projects/resolve/19.0/windows/basic_cut/basic_cut.drt"
    drp = tmp_path / "basic_cut.drp"
    with zipfile.ZipFile(drp, "w") as archive:
        archive.writestr("SeqContainer/sequence.xml", drt.read_bytes())
        archive.writestr("project.xml", "<ResolveProject/>")
    payload = _payload_from_file(drp)[1]
    project = ResolveAdapter().parse(payload, AdapterContext(source_path=str(drp)))

    assert len(project.all_clips()) == 3
    assert project.source.native_format == "drp"


def test_fcpxml_fallback_and_xml_name_sanitization(tmp_path):
    path = tmp_path / "sample.fcpxml"
    path.write_text(BBC_FCPXML, encoding="utf-8")
    _, payload = _payload_from_file(path)
    project = FCPXMLAdapter().parse(payload, AdapterContext(source_path=str(path)))
    assert project.all_clips()[0].name == "we're here"

    generated = FCPXMLAdapter().serialize(project, AdapterContext(target_format="fcpxml"))
    assert b"we" in generated.data
    target_payload = _decode(generated.data, generated.filename, tmp_path / generated.filename)
    target = FCPXMLAdapter().parse(target_payload, AdapterContext())
    report = StructuralValidator().validate(project, target)
    assert report.status == GateStatus.PASS


def test_capcut_nested_platform_detection(tmp_path):
    path = tmp_path / "capcut_draft_content.json"
    path.write_text(
        json.dumps(
            {
                "id": "draft-1",
                "name": "CapCut",
                "duration": 1_000_000,
                "fps": 30,
                "platform": {"app_source": "cc", "app_version": "6.2.8", "os": "windows"},
                "tracks": [],
                "materials": {},
            }
        ),
        encoding="utf-8",
    )
    report = scan_project(path)

    assert report.detection.application == "capcut"
    assert report.detection.version == "6.2.8"
    assert CapCutAdapter().probe(_payload_from_file(path)[1]) is not None


def test_insta360_preserves_media_and_clip_duration(tmp_path):
    project = _project_with_media()
    generated = Insta360Adapter().serialize(project, AdapterContext(target_format="insprj"))
    payload = _decode(generated.data, generated.filename, tmp_path / generated.filename)
    target = Insta360Adapter().parse(payload, AdapterContext())

    assert target.media_assets[0].duration_ns == 10_000_000_000
    assert target.all_clips()[0].record_range.duration.to_ns() == 5_000_000_000


def test_otio_nested_stack_roundtrip():
    timeline = otio.schema.Timeline(name="Nested")
    track = otio.schema.Track(name="V1", kind=otio.schema.TrackKind.Video)
    stack = otio.schema.Stack(name="Stack")
    stack.append(
        otio.schema.Clip(
            name="Inner",
            source_range=otio.opentime.TimeRange(
                otio.opentime.RationalTime(0, 24),
                otio.opentime.RationalTime(10, 24),
            ),
        )
    )
    track.append(stack)
    timeline.tracks.append(track)

    project = canonical_from_otio(timeline)
    assert len(project.all_clips()) == 1
    rebuilt = otio_from_canonical(project)
    assert len(list(rebuilt.find_clips())) == 1


def test_jianying_segment_names_survive_material_deduplication(tmp_path):
    project = _project_with_media()
    clip = project.all_clips()[0]
    second = clip.model_copy(
        update={
            "clip_id": "clip_2",
            "name": "Clip Two",
            "record_range": TimeRange(
                start=TimeValue(value=120, timebase=Timebase(num=24)),
                duration=TimeValue(value=120, timebase=Timebase(num=24)),
            ),
        }
    )
    timeline = project.primary_timeline.model_copy(
        update={
            "tracks": [
                project.primary_timeline.tracks[0].model_copy(
                    update={"items": [clip, second]}
                )
            ]
        }
    )
    project = project.model_copy(update={"timelines": [timeline]})

    generated = JianyingAdapter().serialize(project, AdapterContext(target_format="draft_content"))
    payload = _decode(generated.data, generated.filename, tmp_path / generated.filename)
    target = JianyingAdapter().parse(payload, AdapterContext())

    assert [value.name for value in target.all_clips()] == ["Clip One", "Clip Two"]


def test_windows_path_uri_is_valid():
    assert path_uri("C:/Users/example/clip.mp4") == "file:///C:/Users/example/clip.mp4"
