from fractions import Fraction

from uep.interchange.adapters.otio_bridge import canonical_from_otio, otio_from_canonical
from uep.interchange.model.project import (
    AudioMix,
    CanonicalProject,
    ClipItem,
    ColorPipeline,
    Effect,
    Keyframe,
    KeyframeCurve,
    MediaAsset,
    MediaRepresentation,
    ObjectIdentity,
    OpaquePayload,
    ProjectIdentity,
    Provenance,
    SpeedMap,
    TimeRange,
    TimeValue,
    Timebase,
    Timeline,
    Track,
    Transform,
)


def _project() -> CanonicalProject:
    timebase = Timebase(num=24)
    source_range = TimeRange(
        start=TimeValue(value=0, timebase=timebase),
        duration=TimeValue(value=120, timebase=timebase),
    )
    asset = MediaAsset(
        asset_id="asset_1",
        uri="file:///fixtures/media/shot_a.mp4",
        media_type="mp4",
        sha256="a" * 64,
        duration_ns=10_000_000_000,
        width=1920,
        height=1080,
        frame_rate=timebase,
        provenance=Provenance(source_application="premiere"),
    )
    representation = MediaRepresentation(
        representation_id="representation_1",
        asset_id="asset_1",
        uri=asset.uri,
        sha256=asset.sha256,
        duration_ns=asset.duration_ns,
        width=1920,
        height=1080,
        frame_rate=timebase,
    )
    clip = ClipItem(
        clip_id="clip_1",
        name="Shot A",
        media_representation_id="representation_1",
        source_range=source_range,
        record_range=source_range,
        speed=SpeedMap(speed_num=2, speed_den=1),
        transform=Transform(position_x=10, position_y=-5, scale_x=1.2, rotation_deg=3),
        audio=AudioMix(volume=0.8),
        color=ColorPipeline(lut_path="/fixtures/luts/look.cube"),
        keyframes=[
            KeyframeCurve(
                property="PositionX",
                keyframes=[
                    Keyframe(time=TimeValue(value=0, timebase=timebase), value=10),
                    Keyframe(time=TimeValue(value=120, timebase=timebase), value=30),
                ],
            )
        ],
        effects=[
            Effect(
                effect_id="effect_1",
                name="Lumetri Color",
                vendor="Adobe",
                effect_type="color",
                parameters={"temperature": 6500},
                opaque_payload=OpaquePayload.from_bytes(
                    payload_id="effect_1",
                    node_type="premiere_effect",
                    vendor="Adobe",
                    data=b"<Effect/>",
                ),
            )
        ],
        provenance=Provenance(source_application="premiere", source_version="33"),
    )
    track = Track(track_id="track_1", name="V1", kind="video", items=[clip])
    timeline = Timeline(
        timeline_id="timeline_1",
        name="Basic Cut",
        tracks=[track],
        frame_rate=timebase,
    )
    return CanonicalProject(
        project_id="project_1",
        name="Basic Cut",
        source=ProjectIdentity(
            project_id="project_1",
            name="Basic Cut",
            source_application="premiere",
            source_version="33",
        ),
        timelines=[timeline],
        media_assets=[asset],
        media_representations=[representation],
        object_identities=[
            ObjectIdentity(uep_id="clip_1", object_type="clip", source_application="premiere")
        ],
        provenance=[Provenance(source_application="premiere")],
    )


def test_feature_inventory_counts_editing_semantics():
    inventory = _project().feature_inventory()

    assert inventory["timeline.clips"] == 1
    assert inventory["timeline.tracks"] == 1
    assert inventory["effect.speed"] == 1
    assert inventory["effect.transform"] == 1
    assert inventory["effect.keyframes"] == 2
    assert inventory["effect.effects"] == 1
    assert inventory["effect.audio"] == 1
    assert inventory["effect.color"] == 1
    assert inventory["media.assets"] == 1


def test_reference_validation_reports_dangling_representation():
    project = _project()
    clip = project.all_clips()[0].model_copy(
        update={"media_representation_id": "missing_representation"}
    )
    timeline = project.primary_timeline.model_copy(
        update={
            "tracks": [
                project.primary_timeline.tracks[0].model_copy(update={"items": [clip]})
            ]
        }
    )
    broken = project.model_copy(update={"timelines": [timeline]})

    issues = broken.validate_references()

    assert any("missing representation" in issue for issue in issues)


def test_otio_roundtrip_preserves_uep_semantics():
    project = _project()

    otio_timeline = otio_from_canonical(project)
    restored = canonical_from_otio(otio_timeline, source_application="premiere")

    clip = restored.all_clips()[0]
    assert clip.name == "Shot A"
    assert clip.speed.ratio == 2.0
    assert clip.transform.position_x == 10.0
    assert clip.transform.rotation_deg == 3.0
    assert clip.audio.volume == 0.8
    assert clip.color.lut_path == "/fixtures/luts/look.cube"
    assert len(clip.keyframes) == 1
    assert len(clip.effects) == 1
    assert restored.media_assets[0].uri.endswith("shot_a.mp4")


def test_opaque_payload_keeps_raw_bytes_out_of_json():
    payload = OpaquePayload.from_bytes(
        payload_id="opaque_1",
        node_type="vendor_effect",
        vendor="vendor_a",
        data=b"binary-payload",
        media_type="application/octet-stream",
    )

    assert payload.sha256
    assert payload.raw_data is None
    dumped = payload.model_dump(mode="json")
    assert "raw_data" not in dumped
    assert dumped["support_status"] == "UNKNOWN"
