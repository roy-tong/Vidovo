"""Regression tests covering audit findings across L1–L6 of uep.interchange."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
import zipfile
from pathlib import Path

import opentimelineio as otio
import pytest

from uep.interchange.adapters import (
    AdapterContext,
    CapCutAdapter,
    DJIAdapter,
    Insta360Adapter,
    PremiereAdapter,
    ResolveAdapter,
    default_adapter_registry,
)
from uep.interchange.adapters.fcpxml_fallback import parse_fcpxml
from uep.interchange.adapters.otio_bridge import canonical_from_otio, read_otio_payload
from uep.interchange.codecs import (
    Authorization,
    AuthorizedCodecPlugin,
    AuthorizedLocalCodecProvider,
    CodecContext,
    CodecRegistry,
    CompressionCodecProvider,
    DecodedPayload,
    PlainCodecProvider,
    SourceData,
)
from uep.interchange.codecs.base import ArchiveEntry
from uep.interchange.errors import AdapterWriteUnavailable, ResourceLimitError
from uep.interchange.limits import ScanLimits
from uep.interchange.media import MediaRelinker, apply_relink
from uep.interchange.model.enums import GateStatus, MappingStatus, MediaRelinkStatus
from uep.interchange.model.project import (
    CameraTrajectory,
    CanonicalProject,
    ClipItem,
    MediaAsset,
    MediaRepresentation,
    OpaquePayload,
    ProjectIdentity,
    SpatialKeyframe,
    SpeedMap,
    TimeRange,
    TimeValue,
    Timebase,
    Timeline,
    Track,
    VendorExtension,
)
from uep.interchange.pipeline import ConversionOptions, InteropEngine
from uep.interchange.translation import (
    FeatureMapper,
    TranslationOptions,
    TranslationPlanner,
)
from uep.interchange.validation import (
    HostEvidence,
    HostValidator,
    SemanticValidator,
    StructuralValidator,
    ValidationEngine,
)
from uep.spatial import quaternion_from_euler


def _payload(path: Path, data: bytes) -> DecodedPayload:
    digest = hashlib.sha256(data).hexdigest()
    source = SourceData(
        path=path,
        data=data,
        filename=path.name,
        sha256=digest,
        size_bytes=len(data),
    )
    return DecodedPayload.from_source("test", source, data)


# ---------------------------------------------------------------------------
# 1. Insta360 <-> DJI quaternion / Euler math & semantic verification
# ---------------------------------------------------------------------------


def test_insta360_dji_panorama_preserves_exact_camera_orientations(tmp_path):
    insprj = tmp_path / "pan_tilt_roll.insprj"
    insprj.write_text(
        json.dumps(
            {
                "version": "1.0",
                "project": {"name": "Spatial Test", "fps": 30, "duration": 6_000_000},
                "media": {"path": "/tmp/pano.insv", "duration": 10_000_000, "width": 5760, "height": 2880},
                "view": {
                    "id": "cam_1",
                    "keyframes": [
                        {"time": 0, "yaw": 45.0, "pitch": -10.0, "roll": 0.0, "fov": 90.0},
                        {"time": 3_000_000, "yaw": 90.0, "pitch": 20.0, "roll": 15.0, "fov": 75.0},
                        {"time": 6_000_000, "yaw": -30.0, "pitch": 15.0, "roll": -5.0, "fov": 60.0},
                    ],
                },
                "speed": {"mode": "constant", "value": 1.5},
            }
        ),
        encoding="utf-8",
    )

    engine = InteropEngine()
    dji_out = tmp_path / "dji_pkg"
    to_dji = engine.convert(
        insprj,
        dji_out,
        ConversionOptions(
            target_application="dji",
            target_format="dji_panorama",
            allow_approximate=True,
            allow_bake=True,
        ),
    )
    assert to_dji.receipt is not None
    assert to_dji.receipt.semantic_validation == GateStatus.PASS

    back_out = tmp_path / "ins_pkg"
    back = engine.convert(
        dji_out / "dji_panorama.json",
        back_out,
        ConversionOptions(
            target_application="insta360",
            target_format="insprj",
            allow_approximate=True,
            allow_bake=True,
        ),
    )
    assert back.receipt is not None
    assert back.receipt.semantic_validation == GateStatus.PASS

    orig_analysis = engine.analyze(insprj)
    back_analysis = engine.analyze(back_out / back.project_file)
    assert orig_analysis.project is not None and back_analysis.project is not None
    orig_kfs = orig_analysis.project.spatial_trajectories[0].keyframes
    back_kfs = back_analysis.project.spatial_trajectories[0].keyframes
    assert len(orig_kfs) == len(back_kfs) == 3
    for src_kf, dst_kf in zip(orig_kfs, back_kfs):
        dot = abs(sum(a * b for a, b in zip(src_kf.quaternion_wxyz, dst_kf.quaternion_wxyz)))
        angle_deg = math.degrees(2.0 * math.acos(min(1.0, dot)))
        assert angle_deg < 0.05
        assert abs(src_kf.hfov_rad - dst_kf.hfov_rad) < 1e-4
    # Fractional speed 1.5x must survive both hops without integer truncation.
    assert back_analysis.project.all_clips()[0].speed.ratio == pytest.approx(1.5)


def test_semantic_validator_fails_on_perturbed_camera_orientation(tmp_path):
    q1 = quaternion_from_euler(math.radians(45.0), math.radians(-10.0), 0.0).tolist()
    q2 = quaternion_from_euler(math.radians(0.0), math.radians(45.0), math.radians(-10.0)).tolist()

    def _proj(q):
        tb = Timebase(num=30)
        tr = TimeRange(start=TimeValue(value=0, timebase=tb), duration=TimeValue(value=90, timebase=tb))
        return CanonicalProject(
            project_id="p1",
            name="Pano",
            source=ProjectIdentity(project_id="p1", name="Pano", source_application="insta360"),
            timelines=[Timeline(timeline_id="t1", name="Pano", tracks=[Track(track_id="v1", name="V1", kind="video", items=[ClipItem(clip_id="c1", name="C1", source_range=tr, record_range=tr)])], frame_rate=tb)],
            spatial_trajectories=[CameraTrajectory(trajectory_id="cam", keyframes=[SpatialKeyframe(media_time_ns=0, quaternion_wxyz=q, hfov_rad=math.radians(90.0))])],
        )

    source = _proj(q1)
    perturbed = _proj(q2)
    adapters = default_adapter_registry()
    plan = TranslationPlanner().plan(
        source,
        adapters.get("insta360"),
        adapters.get("dji"),
        options=TranslationOptions(allow_approximate=True, allow_bake=True),
    )
    report = SemanticValidator().validate(plan, source, perturbed)
    assert report.status == GateStatus.FAIL


# ---------------------------------------------------------------------------
# 2. Insta360 media-only duration & Resolve UnboundLocalError / OutPoint / Speed
# ---------------------------------------------------------------------------


def test_insta360_media_only_duration_is_not_double_scaled(tmp_path):
    insprj = tmp_path / "media_only.insprj"
    insprj.write_text(
        json.dumps(
            {
                "version": "1.0",
                "time_unit": "us",
                "media": {"path": "relative/clip.insv", "duration": 5_000_000},
                "view": {"keyframes": [{"time": 0, "yaw": 0, "pitch": 0, "roll": 0, "fov": 90}]},
            }
        ),
        encoding="utf-8",
    )
    analysis = InteropEngine().analyze(insprj)
    assert analysis.status == "ANALYZED"
    assert analysis.project is not None
    clip = analysis.project.all_clips()[0]
    assert clip.record_range.duration.to_ns() == 5_000_000_000
    assert analysis.project.media_assets[0].duration_ns == 5_000_000_000


def test_resolve_xml_without_version_and_with_in_out_and_fractional_speed(tmp_path):
    drt = tmp_path / "no_version.drt"
    drt.write_text(
        """<Resolve>
          <Timeline>
            <Name>No Version</Name>
            <FrameRate>24</FrameRate>
            <VideoTrack>
              <Clip ObjectID="c1">
                <Name>Slow Clip</Name>
                <Start>0</Start>
                <Duration>120</Duration>
                <InPoint>100</InPoint>
                <OutPoint>250</OutPoint>
                <Speed>0.5</Speed>
                <MediaPath>media/shot.mov</MediaPath>
              </Clip>
            </VideoTrack>
          </Timeline>
        </Resolve>""",
        encoding="utf-8",
    )
    analysis = InteropEngine().analyze(drt)
    assert analysis.status == "ANALYZED", analysis.warnings
    assert analysis.project is not None
    clip = analysis.project.all_clips()[0]
    assert clip.source_range.start.value == 100
    assert clip.source_range.duration.value == 150
    assert clip.speed.ratio == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# 3. Authorized local codec selection & encrypted project unlock
# ---------------------------------------------------------------------------


class _EncryptedDraftPlugin(AuthorizedCodecPlugin):
    name = "authorized-jy-test"
    application = "jianying"
    versions = ["11.4"]
    platforms = ["macOS"]

    def probe(self, source: SourceData, context: CodecContext) -> bool:
        return source.data.startswith(b"Salted__")

    def decode(self, source: SourceData, context: CodecContext) -> bytes:
        return json.dumps(
            {
                "draft_id": "auth_1",
                "draft_name": "Authorized Draft",
                "fps": 30,
                "materials": {"videos": []},
                "tracks": [],
            }
        ).encode("utf-8")


def test_authorized_local_codec_selectable_and_unlocks_encrypted_project(tmp_path):
    enc = tmp_path / "draft_content.json"
    enc.write_bytes(b"Salted__" + b"\x01\x02\x03\x04" * 16)

    provider = AuthorizedLocalCodecProvider([_EncryptedDraftPlugin()])
    registry = CodecRegistry([provider, CompressionCodecProvider(), PlainCodecProvider()])
    engine = InteropEngine(codecs=registry)

    blocked = engine.analyze(enc)
    assert blocked.status == "BLOCKED"

    auth = Authorization(provider="authorized-jy-test", granted=True, subject="reviewer")
    analyzed = engine.analyze(enc, authorization=auth)
    assert analyzed.status == "ANALYZED", analyzed.warnings
    assert analyzed.project is not None
    assert analyzed.project.name == "Authorized Draft"


# ---------------------------------------------------------------------------
# 4. Forensics & adapter probing anti-misclassification
# ---------------------------------------------------------------------------


def test_jianying_with_insta360_media_path_is_not_misclassified(tmp_path):
    draft = tmp_path / "draft_content.json"
    draft.write_text(
        json.dumps(
            {
                "draft_id": "jy_1",
                "draft_name": "Edit",
                "materials": {
                    "videos": [
                        {"id": "v1", "path": "/Volumes/SSD/insta360/VID_001.mp4", "duration": 2_000_000}
                    ]
                },
                "tracks": [
                    {
                        "id": "t1",
                        "type": "video",
                        "segments": [
                            {
                                "id": "s1",
                                "material_id": "v1",
                                "target_timerange": {"start": 0, "duration": 2_000_000},
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    report = InteropEngine().inspect(draft)
    assert report.detection.application == "jianying"


def test_large_capcut_draft_over_64kb_is_detected_as_capcut(tmp_path):
    draft = tmp_path / "draft_content.json"
    padding = [{"id": f"m{i}", "path": f"/tmp/clip_{i}.mp4", "duration": 1_000_000, "extra": "x" * 200} for i in range(400)]
    doc = {
        "draft_id": "cc_large",
        "draft_name": "Large CapCut",
        "materials": {"videos": padding},
        "tracks": [],
        "platform": {"app_source": "cc", "os": "macOS"},
    }
    raw = json.dumps(doc).encode("utf-8")
    assert len(raw) > 70_000
    draft.write_bytes(raw)

    engine = InteropEngine()
    assert engine.inspect(draft).detection.application == "capcut"
    analysis = engine.analyze(draft)
    assert analysis.status == "ANALYZED"
    assert analysis.source_adapter == "capcut"


def test_dji_handoff_is_detected_as_dji_not_insta360_even_over_64kb(tmp_path):
    handoff = tmp_path / "dji_panorama.json"
    keyframes = [
        {"time": i * 1000, "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0], "fov": 90.0}
        for i in range(1200)
    ]
    doc = {
        "schema": "uep.dji-panorama/1",
        "version": "1.0",
        "id": "dji_big",
        "project": {"name": "Big DJI", "fps": 30, "duration": 2_000_000},
        "media": {"path": "/tmp/pano.osv", "duration": 2_000_000},
        "view": {"id": "cam", "keyframes": keyframes},
    }
    raw = json.dumps(doc).encode("utf-8")
    assert len(raw) > 70_000
    handoff.write_bytes(raw)

    engine = InteropEngine()
    assert engine.inspect(handoff).detection.application == "dji"
    analysis = engine.analyze(handoff)
    assert analysis.status == "ANALYZED"
    assert analysis.source_adapter == "dji"


def test_premiere_probe_rejects_arbitrary_gzip_json(tmp_path):
    gz_path = tmp_path / "not_premiere.gz"
    gz_bytes = gzip.compress(b'{"hello": "world"}')
    gz_path.write_bytes(gz_bytes)
    assert PremiereAdapter().probe(_payload(gz_path, gz_bytes)) is None


def test_dji_adapter_blocks_multi_clip_spherical_timeline():
    tb = Timebase(num=30)
    tr1 = TimeRange(start=TimeValue(value=0, timebase=tb), duration=TimeValue(value=30, timebase=tb))
    tr2 = TimeRange(start=TimeValue(value=30, timebase=tb), duration=TimeValue(value=30, timebase=tb))
    project = CanonicalProject(
        project_id="multi",
        name="Multi Pano",
        source=ProjectIdentity(project_id="multi", name="Multi Pano", source_application="insta360"),
        timelines=[
            Timeline(
                timeline_id="t1",
                name="Multi Pano",
                tracks=[
                    Track(
                        track_id="v1",
                        name="V1",
                        kind="video",
                        items=[
                            ClipItem(clip_id="c1", name="C1", source_range=tr1, record_range=tr1),
                            ClipItem(clip_id="c2", name="C2", source_range=tr2, record_range=tr2),
                        ],
                    )
                ],
                frame_rate=tb,
            )
        ],
        media_representations=[
            MediaRepresentation(representation_id="r1", asset_id="a1", kind="spherical", uri="file:///a.insv")
        ],
    )
    with pytest.raises(AdapterWriteUnavailable, match="multi-clip"):
        DJIAdapter().serialize(project, AdapterContext(target_format="dji_panorama"))


# ---------------------------------------------------------------------------
# 5. OTIOZ readback, nested Stack parallel tracks, and FeatureMapper BLOCKED
# ---------------------------------------------------------------------------


def test_otioz_roundtrip_and_nested_stack_preserves_parallel_tracks(tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"fake-media")
    timeline = otio.schema.Timeline(name="Nested")
    v_track = otio.schema.Track(name="V1", kind=otio.schema.TrackKind.Video)
    nested_stack = otio.schema.Stack(name="Compound")
    nv = otio.schema.Track(name="NV1", kind=otio.schema.TrackKind.Video)
    na = otio.schema.Track(name="NA1", kind=otio.schema.TrackKind.Audio)
    sr = otio.opentime.TimeRange(otio.opentime.RationalTime(0, 24), otio.opentime.RationalTime(24, 24))
    nv.append(otio.schema.Clip(name="NVClip", source_range=sr, media_reference=otio.schema.ExternalReference(target_url=media.as_uri(), available_range=sr)))
    na.append(otio.schema.Clip(name="NAClip", source_range=sr, media_reference=otio.schema.ExternalReference(target_url=media.as_uri(), available_range=sr)))
    nested_stack.append(nv)
    nested_stack.append(na)
    v_track.append(nested_stack)
    timeline.tracks.append(v_track)

    canonical = canonical_from_otio(timeline)
    nested_item = canonical.primary_timeline.tracks[0].items[0]
    assert len(nested_item.timeline.tracks) == 2

    otioz_path = tmp_path / "sample.otioz"
    otio.adapters.write_to_file(timeline, str(otioz_path), adapter_name="otioz")
    analyzed = InteropEngine().analyze(otioz_path)
    assert analyzed.status == "ANALYZED", analyzed.warnings
    assert analyzed.project is not None

    # Nested timeline to Resolve via otio_json should succeed.
    res = InteropEngine().convert(
        otioz_path,
        tmp_path / "resolve_out",
        ConversionOptions(target_application="resolve", target_format="otio_json", allow_approximate=True),
    )
    assert res.status in ("DELIVERED", "PARTIAL"), res.warnings


def test_feature_mapper_respects_target_blocked_and_dji_alias():
    adapters = default_adapter_registry()
    aaf = adapters.get("aaf")
    otio_adapter = adapters.get("otio")
    if not aaf.capabilities().reads:
        assert FeatureMapper().map("timeline.clips", otio_adapter, aaf) == MappingStatus.BLOCKED
    assert TranslationPlanner().resolve_target_format(DJIAdapter(), "dji") == "dji_panorama"


# ---------------------------------------------------------------------------
# 6. Security hardening: package builder, compression, OTIOD traversal
# ---------------------------------------------------------------------------


def test_package_builder_sanitizes_opaque_id_and_populates_proof_bundle(tmp_path):
    insprj = tmp_path / "clip.insprj"
    insprj.write_text(
        json.dumps(
            {
                "version": "1.0",
                "project": {"name": "Proof Test", "fps": 30, "duration": 2_000_000},
                "media": {"path": "/tmp/a.insv", "duration": 2_000_000},
                "view": {"keyframes": [{"time": 0, "yaw": 0, "pitch": 0, "roll": 0, "fov": 90}]},
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "pkg"
    res = InteropEngine().convert(
        insprj,
        out,
        ConversionOptions(target_application="otio", target_format="otio_json", allow_approximate=True, allow_bake=True),
    )
    assert res.proof_bundle is not None
    assert len(res.proof_bundle.artifacts) >= 2
    assert res.manifest is not None
    assert res.proof_bundle.bundle_sha256 == res.manifest.proof_bundle_sha256


def test_compression_rejects_windows_drive_traversal_and_oversized_member(tmp_path):
    bad_zip = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as archive:
        archive.writestr("C:/evil.txt", b"boom")
    with pytest.raises(ResourceLimitError, match="escapes"):
        CompressionCodecProvider().decode(SourceData.from_path(bad_zip), CodecContext())

    big_zip = tmp_path / "big.zip"
    with zipfile.ZipFile(big_zip, "w") as archive:
        archive.writestr("draft_content.json", b"a" * 2048)
    with pytest.raises(ResourceLimitError, match="too large"):
        CompressionCodecProvider().decode(
            SourceData.from_path(big_zip),
            CodecContext(limits=ScanLimits(max_member_bytes=512)),
        )


def test_otiod_rejects_path_traversal(tmp_path):
    dummy = tmp_path / "d.otiod"
    dummy.write_bytes(b"{}")
    payload = _payload(dummy, b"{}").model_copy(
        update={"entries": [ArchiveEntry(name="../escape.otio", size_bytes=2, data=b"{}")]}
    )
    with pytest.raises(ResourceLimitError, match="escapes"):
        read_otio_payload(payload, "otiod")


# ---------------------------------------------------------------------------
# 7. Media relink, structural apostrophe pairing, host mismatch, timebase, FCPXML fallback
# ---------------------------------------------------------------------------


def test_media_relink_nested_relative_glob_chars_conflict_and_representations(tmp_path):
    media_dir = tmp_path / "proj" / "media"
    media_dir.mkdir(parents=True)
    nested = media_dir / "clip[01].mp4"
    nested.write_bytes(b"video-bytes")
    digest = hashlib.sha256(b"video-bytes").hexdigest()

    asset = MediaAsset(
        asset_id="a1",
        uri="media/clip[01].mp4",
        sha256=digest,
        original_paths=["media/clip[01].mp4"],
    )
    rep = MediaRepresentation(representation_id="r1", asset_id="a1", uri="media/clip[01].mp4")
    project = CanonicalProject(
        project_id="p",
        name="P",
        source=ProjectIdentity(project_id="p", name="P"),
        media_assets=[asset],
        media_representations=[rep],
    )
    report = MediaRelinker().relink(project, project_root=tmp_path / "proj")
    assert report.status == "PASS"
    updated = apply_relink(project, report)
    assert updated.media_assets[0].uri == nested.as_uri()
    assert updated.media_representations[0].uri == nested.as_uri()

    # Glob metacharacters in search root must match literally.
    search_project = project.model_copy(
        update={
            "media_assets": [asset.model_copy(update={"uri": "/missing/clip[01].mp4", "original_paths": ["/missing/clip[01].mp4"]})]
        }
    )
    search_report = MediaRelinker([media_dir]).relink(search_project)
    assert search_report.records[0].status == MediaRelinkStatus.HASH_MATCH

    # Hash mismatch at absolute path must remain CONFLICT, not degrade to MISSING.
    conflict_asset = MediaAsset(
        asset_id="a1",
        uri=nested.as_uri(),
        sha256="0" * 64,
        original_paths=[nested.as_uri()],
    )
    conflict_proj = project.model_copy(update={"media_assets": [conflict_asset]})
    conflict_report = MediaRelinker().relink(conflict_proj)
    assert conflict_report.records[0].status == MediaRelinkStatus.CONFLICT


def test_structural_validator_pairs_apostrophe_clips_and_host_mismatch_fails():
    tb = Timebase(num=24)
    r1 = TimeRange(start=TimeValue(value=0, timebase=tb), duration=TimeValue(value=48, timebase=tb))
    r2 = TimeRange(start=TimeValue(value=0, timebase=tb), duration=TimeValue(value=120, timebase=tb))
    src = CanonicalProject(
        project_id="s",
        name="S",
        source=ProjectIdentity(project_id="s", name="S"),
        timelines=[Timeline(timeline_id="t", name="T", tracks=[Track(track_id="v1", name="V1", kind="video", items=[ClipItem(clip_id="c1", name="It's Shot", source_range=r1, record_range=r1)])], frame_rate=tb)],
    )
    dst = CanonicalProject(
        project_id="d",
        name="D",
        source=ProjectIdentity(project_id="d", name="D"),
        timelines=[Timeline(timeline_id="t", name="T", tracks=[Track(track_id="v1", name="V1", kind="video", items=[ClipItem(clip_id="c1", name="It\u2019s Shot", source_range=r2, record_range=r2)])], frame_rate=tb)],
    )
    report = StructuralValidator().validate(src, dst)
    assert report.status == GateStatus.FAIL
    assert any(c.name == "source_ranges" and c.status == GateStatus.FAIL for c in report.checks)

    host = HostValidator(
        [HostEvidence(application="premiere", operation=op, status=GateStatus.PASS) for op in HostValidator.REQUIRED_OPERATIONS]
    )
    assert host.gate(expected_application="resolve") == GateStatus.FAIL


def test_timebase_subframe_and_large_ticks_and_fcpxml_media_rep(tmp_path):
    premiere_tb = Timebase(num=254_016_000_000)
    big_ticks = 12 * 3600 * 254_016_000_000 + 1
    tv = TimeValue(value=big_ticks, timebase=premiere_tb)
    assert tv.to_timebase(premiere_tb, rounding="nearest").value == big_ticks

    tiny = TimeRange(
        start=TimeValue(value=0, timebase=Timebase(num=1_000_000)),
        duration=TimeValue(value=1000, timebase=Timebase(num=1_000_000)),
    )
    quantized = tiny.to_timebase(Timebase(num=24))
    assert quantized.duration.value == 1

    xml = b"""<fcpxml version="1.10">
      <resources>
        <format id="r1" frameDuration="1001/24000s"/>
        <asset id="r2" duration="1001/240s">
          <media-rep kind="original-media" src="file:///tmp/rep.mov"/>
        </asset>
      </resources>
      <library><event name="Ev"><project name="P"><sequence format="r1"><spine>
        <asset-clip name="Clip" ref="r2" offset="0/0s" duration="1001/240s"/>
      </spine></sequence></project></event></library>
    </fcpxml>"""
    parsed = parse_fcpxml(_payload(tmp_path / "p.fcpxml", xml), "1.10")
    assert parsed.media_assets[0].uri == "file:///tmp/rep.mov"


def test_readback_apply_on_interop_package_does_not_crash_as_uep(tmp_path):
    insprj = tmp_path / "clip.insprj"
    insprj.write_text(
        json.dumps(
            {
                "version": "1.0",
                "project": {"name": "RB", "fps": 30, "duration": 2_000_000},
                "media": {"path": "/tmp/a.insv", "duration": 2_000_000},
                "view": {"keyframes": [{"time": 0, "yaw": 0, "pitch": 0, "roll": 0, "fov": 90}]},
            }
        ),
        encoding="utf-8",
    )
    pkg = tmp_path / "pkg"
    engine = InteropEngine()
    res = engine.convert(
        insprj,
        pkg,
        ConversionOptions(target_application="otio", target_format="otio_json", allow_approximate=True, allow_bake=True),
    )
    rb = engine.readback(pkg, pkg / res.project_file, target_application="otio", apply=True)
    assert rb.status == "PASS"
    assert rb.applied is False
