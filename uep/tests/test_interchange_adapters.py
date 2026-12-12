import json
from pathlib import Path

import pytest

from uep.interchange.adapters import AdapterContext, default_adapter_registry
from uep.interchange.adapters.dji import DJIAdapter
from uep.interchange.adapters.insta360 import Insta360Adapter
from uep.interchange.adapters.jianying import JianyingAdapter
from uep.interchange.adapters.otio_bridge import canonical_from_otio, otio_from_canonical
from uep.interchange.adapters.premiere import PremiereAdapter
from uep.interchange.adapters.resolve import ResolveAdapter
from uep.interchange.adapters.standard import FCP7XMLAdapter, FCPXMLAdapter, OTIOAdapter
from uep.interchange.codecs import CodecContext, SourceData, default_codec_registry

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures/interchange"
MANIFEST = json.loads((FIXTURES / "manifests/samples.json").read_text(encoding="utf-8"))
SAMPLES = {sample["sample_id"]: sample for sample in MANIFEST["samples"]}


def _payload(sample_id: str):
    sample = SAMPLES[sample_id]
    path = FIXTURES / sample["path"]
    source = SourceData.from_path(path)
    return path, default_codec_registry().decode(source, CodecContext())


def _project(sample_id: str):
    path, payload = _payload(sample_id)
    adapter = default_adapter_registry().select(payload)
    return path, adapter, adapter.parse(payload, AdapterContext(source_path=str(path)))


def test_premiere_prproj_reads_tracks_clips_transform_effects_and_keyframes():
    _, adapter, project = _project("premiere-26.3-windows-basic-cut")

    assert adapter.application == "premiere"
    assert len(project.primary_timeline.tracks) == 2
    assert len(project.all_clips()) == 3
    first = project.all_clips()[0]
    assert first.name == "Shot A"
    assert first.transform.position_x == 10.0
    assert first.transform.position_y == -5.0
    assert len(first.keyframes) == 1
    assert first.effects[0].name == "Lumetri Color"
    assert first.effects[0].opaque_payload is not None
    assert b"Lumetri Color" in first.effects[0].opaque_payload.raw_data
    assert b"Temperature" in first.effects[0].opaque_payload.raw_data
    assert adapter.capabilities().status == "EXPERIMENTAL"
    assert adapter.capabilities().native_write is False


def test_resolve_drt_reads_video_and_audio_tracks():
    _, adapter, project = _project("resolve-19.0-windows-basic-cut")

    assert adapter.application == "resolve"
    assert [track.kind for track in project.primary_timeline.tracks] == ["video", "audio"]
    assert len(project.all_clips()) == 3
    assert project.source.source_version == "19.0"


def test_jianying_reads_transform_speed_keyframes_text_and_transition():
    _, adapter, project = _project("jianying-11.4-windows-basic-cut")

    assert adapter.application == "jianying"
    assert len(project.primary_timeline.tracks) == 3
    clips = project.all_clips()
    assert clips[0].transform.position_x == 10.0
    assert len(clips[0].keyframes) == 1
    assert clips[1].transitions[0].name == "Cross Dissolve"
    assert any(clip.metadata.get("caption") for clip in clips)
    assert adapter.capabilities().native_write is False


def test_capcut_is_an_independent_adapter():
    _, adapter, project = _project("capcut-5.0-windows-basic-cut")

    assert adapter.application == "capcut"
    assert project.name == "CapCut Basic Cut"
    assert adapter.capabilities().versions != JianyingAdapter().capabilities().versions


def test_insta360_reads_camera_trajectory_and_spherical_media():
    _, adapter, project = _project("insta360-5.0-windows-basic-move")

    assert adapter.application == "insta360"
    assert len(project.spatial_trajectories) == 1
    trajectory = project.spatial_trajectories[0]
    assert len(trajectory.keyframes) == 2
    assert trajectory.keyframes[1].media_time_ns == 2_500_000_000
    assert project.media_assets[0].media_type == "mp4"
    assert project.media_representations[0].kind == "spherical"


@pytest.mark.parametrize(
    "sample_id,application,clips",
    [
        ("fcp7-legacy-basic-cut", "fcp7-xml", 2),
        ("fcpxml-1.10-basic-cut", "final-cut", 2),
        ("otio-0.18-basic-cut", "otio", 2),
    ],
)
def test_standard_adapters_read_fixture(sample_id, application, clips):
    _, adapter, project = _project(sample_id)

    assert adapter.application == application
    assert len(project.all_clips()) == clips


def test_standard_adapters_serialize_and_reparse():
    project = _project("premiere-26.3-windows-basic-cut")[2]

    for adapter in (FCP7XMLAdapter(), FCPXMLAdapter(), OTIOAdapter()):
        generated = adapter.serialize(project, AdapterContext(target_format=adapter.default_format))
        source = SourceData(
            path=Path(generated.filename),
            data=generated.data,
            filename=generated.filename,
            sha256="0" * 64,
            size_bytes=len(generated.data),
        )
        payload = __import__("uep.interchange.codecs.base", fromlist=["DecodedPayload"]).DecodedPayload.from_source(
            "test", source, generated.data, container="generated"
        )
        reparsed = adapter.parse(payload, AdapterContext())
        assert len(reparsed.all_clips()) == len(project.all_clips())


def test_native_document_exposes_premiere_object_graph():
    path, payload = _payload("premiere-26.3-windows-basic-cut")
    adapter = default_adapter_registry().select(payload)

    document = adapter.native_document(payload, AdapterContext(source_path=str(path)))

    assert document.schema_ == "uep.native-project-document/1"
    assert document.application == "premiere"
    assert document.root_id
    assert len(document.objects) > 5
    assert document.references
    assert any(reference.relation == "references" for reference in document.references)


def test_dji_adapter_exposes_panoramic_handoff_and_research_report():
    with __import__("tempfile").TemporaryDirectory() as directory:
        dji_path = Path(directory) / "sample.dji"
        dji_path.write_text('{"dji": "mimo"}', encoding="utf-8")
        source = SourceData.from_path(dji_path)
        payload = default_codec_registry().decode(source)
        adapter = DJIAdapter()
        probe = adapter.probe(payload)
        assert probe is not None
        assert probe.read_support is False
        assert adapter.capabilities().status == "EXPERIMENTAL"
        assert "dji_panorama" in adapter.capabilities().formats
        report = adapter.research(payload)
        assert report["schema"] == "uep.dji-research/1"
        assert report["next_steps"]


def test_adapter_capability_matrix_contains_spatial_support():
    capabilities = {value.application: value for value in default_adapter_registry().capabilities()}

    assert capabilities["insta360"].feature_support["spatial.camera"] == "EXACT"
    assert capabilities["premiere"].feature_support["spatial.camera"] == "BAKED"
    assert capabilities["jianying"].feature_support["effect.keyframes"] == "APPROXIMATED"
