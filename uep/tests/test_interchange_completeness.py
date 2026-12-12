"""Completeness & regression tests for media policies, E1/E2 baking, REA tooling,
three-way merge, video/audio parity, authorization & host bridges, and CLI isolation.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import sqlite3
import struct
import threading
import time
import wave
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image
from typer.testing import CliRunner

from uep.cli import app as uep_cli_app
from uep.interchange.codecs import (
    Authorization,
    AuthorizedCodecPlugin,
    AuthorizedLocalCodecProvider,
    CodecContext,
    CodecRegistry,
    CompressionCodecProvider,
    PlainCodecProvider,
    SourceData,
)
from uep.interchange.forensics.rea import (
    capture_snapshot,
    diff_files,
    diff_snapshots,
    extract_object_graph,
    extract_schema,
    inspect_container,
    watch_project_changes,
)
from uep.interchange.model.enums import EvidenceLevel, GateStatus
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
from uep.interchange.pipeline import ConversionOptions, InteropEngine
from uep.interchange.translation import TranslationOptions, TranslationPlanner
from uep.interchange.validation import (
    HostEvidence,
    HostValidator,
    ProjectDiffer,
    RoundtripValidator,
    ThreeWayMerger,
    compare_audio,
    compare_frames,
    compare_videos,
)
from uep.interchange.adapters import AdapterContext, default_adapter_registry


def _make_equirect_png(path: Path, width: int = 640, height: int = 320) -> Path:
    y = np.linspace(0, 255, height, dtype=np.uint8)[:, None]
    x = np.linspace(0, 255, width, dtype=np.uint8)[None, :]
    img = np.stack([np.broadcast_to(x, (height, width)), np.broadcast_to(y, (height, width)), np.full((height, width), 128, dtype=np.uint8)], axis=-1)
    Image.fromarray(img, mode="RGB").save(path)
    return path


def _make_wav(path: Path, *, duration_s: float = 0.5, rate: int = 16000, freq: float = 440.0, sample_width: int = 2, silent: bool = False) -> Path:
    n = int(duration_s * rate)
    t = np.arange(n, dtype=np.float64) / rate
    signal = np.zeros(n, dtype=np.float64) if silent else 0.5 * np.sin(2 * math.pi * freq * t)
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(sample_width)
        stream.setframerate(rate)
        if sample_width == 2:
            stream.writeframes((signal * 32767.0).astype("<i2").tobytes())
        elif sample_width == 3:
            ints = (signal * 8388607.0).astype(np.int32)
            raw = bytearray()
            for val in ints:
                packed = struct.pack("<i", int(val))
                raw.extend(packed[:3])
            stream.writeframes(bytes(raw))
    return path


def _three_clip_project(names=("Clip A", "Clip B", "Clip C"), durations=(48, 48, 48)) -> CanonicalProject:
    tb = Timebase(num=24)
    assets = []
    reps = []
    clips = []
    cursor = 0
    for idx, (name, dur) in enumerate(zip(names, durations), start=1):
        aid = f"asset_{idx}"
        rid = f"rep_{idx}"
        uri = f"file:///media/{name.lower().replace(' ', '_')}.mp4"
        assets.append(MediaAsset(asset_id=aid, uri=uri, original_paths=[uri], duration_ns=10_000_000_000))
        reps.append(MediaRepresentation(representation_id=rid, asset_id=aid, uri=uri, duration_ns=10_000_000_000))
        clips.append(
            ClipItem(
                clip_id=f"clip_{idx}",
                name=name,
                media_representation_id=rid,
                source_range=TimeRange(start=TimeValue(value=0, timebase=tb), duration=TimeValue(value=dur, timebase=tb)),
                record_range=TimeRange(start=TimeValue(value=cursor, timebase=tb), duration=TimeValue(value=dur, timebase=tb)),
            )
        )
        cursor += dur
    return CanonicalProject(
        project_id="proj_three",
        name="Three Clips",
        source=ProjectIdentity(project_id="proj_three", name="Three Clips", source_application="otio"),
        timelines=[Timeline(timeline_id="tl_1", name="Three Clips", tracks=[Track(track_id="t1", name="V1", kind="video", items=clips)], frame_rate=tb)],
        media_assets=assets,
        media_representations=reps,
    )


# ---------------------------------------------------------------------------
# 1. Media policies (relink BEFORE compile, copy, reference)
# ---------------------------------------------------------------------------


def test_media_policy_relink_updates_compiled_project_paths(tmp_path):
    import opentimelineio as otio

    media_root = tmp_path / "vault"
    media_root.mkdir()
    real_media = media_root / "moved_shot.mp4"
    real_media.write_bytes(b"real-video-payload-123456")
    digest = hashlib.sha256(b"real-video-payload-123456").hexdigest()

    otio_src = tmp_path / "source.otio"
    tl = otio.schema.Timeline(name="Relink Test")
    track = otio.schema.Track(name="V1", kind=otio.schema.TrackKind.Video)
    sr = otio.opentime.TimeRange(otio.opentime.RationalTime(0, 24), otio.opentime.RationalTime(48, 24))
    ref = otio.schema.ExternalReference(
        target_url="file:///old/missing/moved_shot.mp4",
        available_range=sr,
        metadata={"org.ovolab.uep": {"sha256": digest}},
    )
    track.append(otio.schema.Clip(name="Shot 1", source_range=sr, media_reference=ref))
    tl.tracks.append(track)
    otio.adapters.write_to_file(tl, str(otio_src), adapter_name="otio_json")

    out_relink = tmp_path / "pkg_relink"
    res_relink = InteropEngine().convert(
        otio_src,
        out_relink,
        ConversionOptions(
            target_application="otio",
            target_format="otio_json",
            media_policy="relink",
            search_roots=[str(media_root)],
            allow_approximate=True,
        ),
    )
    assert res_relink.status == "PARTIAL"
    assert res_relink.artifact_status == "GENERATED"
    assert res_relink.host_status == "UNCHECKED"
    assert res_relink.acceptance_status == "PARTIAL"
    assert res_relink.receipt is not None and res_relink.receipt.media_relink == GateStatus.PASS
    relinked_text = (out_relink / res_relink.project_file).read_text(encoding="utf-8")
    assert real_media.resolve().as_uri() in relinked_text

    out_copy = tmp_path / "pkg_copy"
    res_copy = InteropEngine().convert(
        otio_src,
        out_copy,
        ConversionOptions(
            target_application="otio",
            target_format="otio_json",
            media_policy="copy",
            search_roots=[str(media_root)],
            allow_approximate=True,
        ),
    )
    assert res_copy.status == "PARTIAL"
    assert res_copy.artifact_status == "GENERATED"
    copied_assets = list((out_copy / "media" / "assets").glob("*moved_shot.mp4"))
    assert len(copied_assets) == 1
    copied_text = (out_copy / res_copy.project_file).read_text(encoding="utf-8")
    assert copied_assets[0].resolve().as_uri() in copied_text
    assert any(item.artifact_type == "copied_media" for item in res_copy.manifest.artifacts)

    out_ref = tmp_path / "pkg_ref"
    res_ref = InteropEngine().convert(
        otio_src,
        out_ref,
        ConversionOptions(
            target_application="otio",
            target_format="otio_json",
            media_policy="reference",
            search_roots=[str(media_root)],
            allow_approximate=True,
        ),
    )
    assert res_ref.status == "PARTIAL"
    assert res_ref.artifact_status == "GENERATED"
    ref_text = (out_ref / res_ref.project_file).read_text(encoding="utf-8")
    assert "file:///old/missing/moved_shot.mp4" in ref_text
    assert not (out_ref / "media" / "assets").exists()


# ---------------------------------------------------------------------------
# 2. Real E1 planar MP4 baking & E2 reframe compilation
# ---------------------------------------------------------------------------


def test_real_e1_planar_bake_renders_mp4_and_preserves_spherical_metadata(tmp_path):
    sphere_png = _make_equirect_png(tmp_path / "sphere.png", width=640, height=320)

    insprj = tmp_path / "real_e1.insprj"
    insprj.write_text(
        json.dumps(
            {
                "version": "1.0",
                "time_unit": "us",
                "project": {"name": "E1 Bake Real", "fps": 24, "duration": 1_000_000},
                "media": {"path": str(sphere_png), "duration": 2_000_000, "width": 640, "height": 320},
                "view": {
                    "id": "cam_e1",
                    "keyframes": [
                        {"time": 0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0, "fov": 90.0},
                        {"time": 1_000_000, "yaw": 30.0, "pitch": -5.0, "roll": 0.0, "fov": 80.0},
                    ],
                },
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "e1_pkg"
    result = InteropEngine().convert(
        insprj,
        out_dir,
        ConversionOptions(
            target_application="premiere",
            target_format="fcp7_xml",
            allow_approximate=True,
            allow_bake=True,
            bake_media=True,
            bake_width=320,
            bake_height=180,
            compile_e2_reframe=True,
        ),
    )
    assert result.status == "PARTIAL", result.warnings
    assert result.artifact_status == "GENERATED"
    assert result.host_status == "UNCHECKED"
    assert result.spatial_delivery is not None
    assert result.spatial_delivery.level.value == "E1"
    assert result.spatial_delivery.baked_count == 1
    assert len(result.e1_bake_requests) == 1
    assert result.e1_bake_requests[0].status == "PASS"
    assert result.e1_bake_requests[0].frame_count == 24

    baked_mp4 = out_dir / "media" / "baked" / "e1_0000.mp4"
    assert baked_mp4.is_file() and baked_mp4.stat().st_size > 1000
    assert (out_dir / "spatial" / "delivery_plan.json").is_file()
    assert (out_dir / "spatial" / "e1_bake_requests.json").is_file()
    assert (out_dir / "spatial" / "e2_reframe.json").is_file()
    xml_text = (out_dir / result.project_file).read_text(encoding="utf-8")
    assert "e1_0000.mp4" in xml_text
    assert any(item.artifact_type == "baked_media" for item in result.manifest.artifacts)
    assert any(item.artifact_type == "opaque_payload" for item in result.manifest.artifacts)

    # Video frame-by-frame parity against itself must PASS with finite JSON PSNR.
    vid_cmp = compare_videos(baked_mp4, baked_mp4)
    assert vid_cmp.status == GateStatus.PASS
    assert vid_cmp.frames_compared == 24
    assert vid_cmp.exact_match is True
    assert vid_cmp.black_frames_detected == 0
    json.dumps(vid_cmp.model_dump(mode="json", by_alias=True), allow_nan=False)


# ---------------------------------------------------------------------------
# 3. Authorization & HostBridge pass-through in InteropEngine.convert()
# ---------------------------------------------------------------------------


class _TestEncryptedPlugin(AuthorizedCodecPlugin):
    name = "authorized-test-convert"
    application = "jianying"
    versions = ["11.4"]
    platforms = ["macOS"]

    def probe(self, source: SourceData, context: CodecContext) -> bool:
        return source.data.startswith(b"Salted__")

    def decode(self, source: SourceData, context: CodecContext) -> bytes:
        return json.dumps(
            {
                "draft_id": "enc_1",
                "draft_name": "Encrypted Convert",
                "fps": 24,
                "materials": {"videos": [{"id": "v1", "path": "/tmp/a.mp4", "duration": 2_000_000}]},
                "tracks": [
                    {
                        "id": "t1",
                        "type": "video",
                        "segments": [
                            {"id": "s1", "material_id": "v1", "target_timerange": {"start": 0, "duration": 2_000_000}}
                        ],
                    }
                ],
            }
        ).encode("utf-8")


def test_convert_passes_authorization_and_host_bridge(tmp_path):
    enc = tmp_path / "draft_content.json"
    enc.write_bytes(b"Salted__" + b"\x05" * 48)
    registry = CodecRegistry(
        [AuthorizedLocalCodecProvider([_TestEncryptedPlugin()]), CompressionCodecProvider(), PlainCodecProvider()]
    )
    engine = InteropEngine(codecs=registry)

    blocked = engine.convert(
        enc,
        tmp_path / "blocked_out",
        ConversionOptions(target_application="otio", target_format="otio_json", allow_approximate=True),
    )
    assert blocked.status == "BLOCKED"

    auth = Authorization(provider="authorized-test-convert", granted=True, subject="reviewer")
    ok = engine.convert(
        enc,
        tmp_path / "auth_out",
        ConversionOptions(target_application="otio", target_format="otio_json", allow_approximate=True),
        authorization=auth,
    )
    assert ok.status in ("DELIVERED", "PARTIAL"), ok.warnings

    # Verify adapter_options passes host bridge for native PRPROJ export
    captured = {}

    class _FakeUXPBridge:
        def export_project(self, data: bytes, output_path: Path) -> bytes:
            captured["size"] = len(data)
            return gzip.compress(b'<PremiereData Version="3"><Project><Name>Bridged</Name></Project></PremiereData>')

    bridged = engine.convert(
        enc,
        tmp_path / "prproj_out",
        ConversionOptions(target_application="premiere", target_format="prproj", allow_approximate=True),
        authorization=auth,
        adapter_options={"premiere_uxp_bridge": _FakeUXPBridge()},
    )
    assert bridged.status in ("DELIVERED", "PARTIAL"), bridged.warnings
    assert bridged.project_file == "project.prproj"
    assert captured.get("size", 0) > 0


# ---------------------------------------------------------------------------
# 4. Identity-matched ProjectDiffer, RoundtripValidator host check, ThreeWayMerger
# ---------------------------------------------------------------------------


def test_project_differ_deleting_first_clip_does_not_shift_remaining_clips():
    source = _three_clip_project()
    # Delete Clip A; keep Clip B and Clip C untouched.
    kept = source.primary_timeline.tracks[0].items[1:]
    target = source.model_copy(
        update={
            "timelines": [
                source.primary_timeline.model_copy(
                    update={"tracks": [source.primary_timeline.tracks[0].model_copy(update={"items": kept})]}
                )
            ]
        }
    )
    diff = ProjectDiffer().diff(source, target)
    assert len(diff.operations) == 1
    assert diff.operations[0].type == "clip_removed"
    assert diff.operations[0].object_id == "clip_1"


def test_roundtrip_validator_rejects_wrong_application_host_evidence():
    project = _three_clip_project()
    adapters = default_adapter_registry()
    plan = TranslationPlanner().plan(
        project,
        adapters.get("otio"),
        adapters.get("resolve"),
        options=TranslationOptions(allow_approximate=True),
        context=AdapterContext(target_format="otio_json"),
    )
    wrong_host = HostValidator(
        [HostEvidence(application="premiere", operation=op, status=GateStatus.PASS) for op in HostValidator.REQUIRED_OPERATIONS]
    )
    report = RoundtripValidator().validate(project, project, plan, host=wrong_host, media_status=GateStatus.PASS)
    assert report.host == GateStatus.FAIL


def test_three_way_merger_merges_non_conflicting_and_flags_conflicts(tmp_path):
    base = _three_clip_project()
    tb = Timebase(num=24)

    # Ours trims Clip A to 36 frames
    ours_clips = list(base.primary_timeline.tracks[0].items)
    ours_clips[0] = ours_clips[0].model_copy(
        update={"source_range": TimeRange(start=TimeValue(value=0, timebase=tb), duration=TimeValue(value=36, timebase=tb))}
    )
    ours = base.model_copy(
        update={
            "project_id": "proj_ours",
            "timelines": [base.primary_timeline.model_copy(update={"tracks": [base.primary_timeline.tracks[0].model_copy(update={"items": ours_clips})]})],
        }
    )

    # Theirs trims Clip B to 24 frames (non-conflicting with Clip A)
    theirs_clips = list(base.primary_timeline.tracks[0].items)
    theirs_clips[1] = theirs_clips[1].model_copy(
        update={"source_range": TimeRange(start=TimeValue(value=0, timebase=tb), duration=TimeValue(value=24, timebase=tb))}
    )
    theirs = base.model_copy(
        update={
            "project_id": "proj_theirs",
            "timelines": [base.primary_timeline.model_copy(update={"tracks": [base.primary_timeline.tracks[0].model_copy(update={"items": theirs_clips})]})],
        }
    )

    merged = ThreeWayMerger().merge(base, ours, theirs, strategy="manual")
    assert merged.status == "MERGED"
    assert merged.merged_project is not None
    result_clips = merged.merged_project.all_clips()
    assert result_clips[0].source_range.duration.value == 36
    assert result_clips[1].source_range.duration.value == 24

    # Now create a conflict on Clip A (theirs trims Clip A to 12 frames)
    conflict_clips = list(base.primary_timeline.tracks[0].items)
    conflict_clips[0] = conflict_clips[0].model_copy(
        update={"source_range": TimeRange(start=TimeValue(value=0, timebase=tb), duration=TimeValue(value=12, timebase=tb))}
    )
    theirs_conflict = base.model_copy(
        update={
            "project_id": "proj_conflict",
            "timelines": [base.primary_timeline.model_copy(update={"tracks": [base.primary_timeline.tracks[0].model_copy(update={"items": conflict_clips})]})],
        }
    )

    manual_res = ThreeWayMerger().merge(base, ours, theirs_conflict, strategy="manual")
    assert manual_res.status == "CONFLICT"
    assert manual_res.merged_project is None
    assert any(c.object_id == "clip_1" and c.field == "source_range" for c in manual_res.conflicts)

    prefer_theirs = ThreeWayMerger().merge(base, ours, theirs_conflict, strategy="prefer_theirs")
    assert prefer_theirs.status == "MERGED"
    assert prefer_theirs.merged_project.all_clips()[0].source_range.duration.value == 12


# ---------------------------------------------------------------------------
# 5. Visual & audio parity fixes (strict JSON PSNR, duration mismatch, 24-bit WAV)
# ---------------------------------------------------------------------------


def test_visual_strict_json_and_audio_duration_and_24bit_wav(tmp_path):
    img = tmp_path / "frame.png"
    Image.fromarray(np.full((32, 32, 3), 120, dtype=np.uint8)).save(img)
    cmp = compare_frames(img, img)
    assert cmp.status == GateStatus.PASS
    assert cmp.exact_match is True
    assert math.isfinite(cmp.psnr)
    json.dumps(cmp.model_dump(mode="json", by_alias=True), allow_nan=False)

    wav_long = _make_wav(tmp_path / "long.wav", duration_s=1.0, sample_width=2)
    wav_short = _make_wav(tmp_path / "short.wav", duration_s=0.2, sample_width=2)
    trunc = compare_audio(wav_long, wav_short)
    assert trunc.status == GateStatus.FAIL
    assert "duration differs" in trunc.message

    wav_24 = _make_wav(tmp_path / "pcm24.wav", duration_s=0.5, sample_width=3)
    cmp_24 = compare_audio(wav_24, wav_24)
    assert cmp_24.status == GateStatus.PASS

    silent_a = _make_wav(tmp_path / "silent_a.wav", duration_s=0.5, silent=True)
    silent_b = _make_wav(tmp_path / "silent_b.wav", duration_s=0.5, silent=True)
    assert compare_audio(silent_a, silent_b).status == GateStatus.PASS


# ---------------------------------------------------------------------------
# 6. L1 REA reverse-engineering toolkit (diff, container, graph, schema, watch)
# ---------------------------------------------------------------------------


def test_rea_toolkit_json_xml_gzip_sqlite_zip_graph_schema_watch(tmp_path):
    # JSON diff with volatile UUID/timestamp filtering
    j1 = tmp_path / "a.json"
    j2 = tmp_path / "b.json"
    j1.write_text(json.dumps({"id": "11111111-1111-1111-1111-111111111111", "tm_draft_modified": 100, "fps": 24, "clips": [{"id": "c1", "material_id": "m1"}]}), encoding="utf-8")
    j2.write_text(json.dumps({"id": "22222222-2222-2222-2222-222222222222", "tm_draft_modified": 200, "fps": 30, "clips": [{"id": "c1", "material_id": "m1"}]}), encoding="utf-8")
    j_diff = diff_files(j1, j2, ignore_volatile=True)
    assert j_diff.mode == "json"
    assert len(j_diff.changes) == 1 and j_diff.changes[0].path == "fps"
    assert "tm_draft_modified" in j_diff.filtered_volatile_paths
    assert "id" in j_diff.filtered_volatile_paths

    # GZIP-XML diff (like PRPROJ)
    gz1 = tmp_path / "p1.prproj"
    gz2 = tmp_path / "p2.prproj"
    gz1.write_bytes(gzip.compress(b'<PremiereData Version="3"><Clip ObjectID="1"><Name>A</Name></Clip></PremiereData>'))
    gz2.write_bytes(gzip.compress(b'<PremiereData Version="3"><Clip ObjectID="1"><Name>B</Name></Clip></PremiereData>'))
    x_diff = diff_files(gz1, gz2)
    assert x_diff.mode == "xml"
    assert any(c.after == "B" for c in x_diff.changes)

    # SQLite diff
    db1 = tmp_path / "d1.sqlite"
    db2 = tmp_path / "d2.sqlite"
    for p, val in ((db1, "v1"), (db2, "v2")):
        with sqlite3.connect(p) as conn:
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
            conn.execute("INSERT INTO items VALUES (1, ?)", (val,))
    s_diff = diff_files(db1, db2)
    assert s_diff.mode == "sqlite"
    assert not s_diff.identical

    # ZIP diff & container inspect
    z1, z2 = tmp_path / "z1.zip", tmp_path / "z2.zip"
    with zipfile.ZipFile(z1, "w") as zf:
        zf.writestr("project.xml", b"<root/>")
    with zipfile.ZipFile(z2, "w") as zf:
        zf.writestr("project.xml", b"<root/>")
        zf.writestr("extra.json", b"{}")
    assert diff_files(z1, z2).mode == "zip"
    assert inspect_container(z2).container == "zip"
    assert inspect_container(db1).container == "sqlite"

    # Object reference graph with dangling ref
    xml_graph_file = tmp_path / "refs.xml"
    xml_graph_file.write_text(
        '<Root><Node ObjectID="10"/><Link ObjectID="11" ObjectRef="10"/><Broken ObjectID="12" ObjectRef="999"/></Root>',
        encoding="utf-8",
    )
    graph = extract_object_graph(xml_graph_file)
    assert graph.node_count == 3
    assert graph.dangling_references == ["999"]

    # Multi-sample schema extractor evidence levels:
    # Duplicate samples or missing host receipt/version cannot become CONFIRMED.
    schema_single = extract_schema([j1])
    assert schema_single.evidence == EvidenceLevel.OBSERVED
    schema_dupe = extract_schema(
        [j1, j1], host_confirmed=True, application_version="26.1", host_receipt_id="hr-1"
    )
    assert schema_dupe.evidence == EvidenceLevel.OBSERVED
    schema_no_receipt = extract_schema([j1, j2], host_confirmed=True)
    assert schema_no_receipt.evidence == EvidenceLevel.OBSERVED
    schema_multi = extract_schema(
        [j1, j2], host_confirmed=True, application_version="26.1", host_receipt_id="hr-1"
    )
    assert schema_multi.evidence == EvidenceLevel.CONFIRMED

    # Snapshot + watch delta
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir()
    target_file = watch_dir / "draft.json"
    target_file.write_text('{"step": 1}', encoding="utf-8")
    snap_before = capture_snapshot(watch_dir)

    def _mutate():
        time.sleep(0.08)
        target_file.write_text('{"step": 2}', encoding="utf-8")

    worker = threading.Thread(target=_mutate)
    worker.start()
    events = watch_project_changes(watch_dir, duration_seconds=0.4, poll_interval_seconds=0.04, max_events=1)
    worker.join()
    assert len(events) == 1
    assert "draft.json" in events[0].modified
    snap_after = capture_snapshot(watch_dir)
    delta = diff_snapshots(snap_before, snap_after)
    assert delta.modified == ["draft.json"]

    # CLI rea diff and merge
    runner = CliRunner()
    cli_diff = runner.invoke(uep_cli_app, ["project", "rea", "diff", str(j1), str(j2)])
    assert cli_diff.exit_code == 0, cli_diff.stdout
    assert json.loads(cli_diff.stdout)["schema"] == "uep.rea-diff/1"


# ---------------------------------------------------------------------------
# 7. Gap-only tracks + bare path vs file:// URI normalization (Resolve OTIO)
# ---------------------------------------------------------------------------


def test_gap_only_tracks_and_bare_paths_pass_structural_and_semantic_validation(tmp_path):
    import opentimelineio as otio

    tl = otio.schema.Timeline(name="Resolve Effects Export")
    sr = otio.opentime.TimeRange(otio.opentime.RationalTime(0, 24), otio.opentime.RationalTime(48, 24))
    v1 = otio.schema.Track(name="Video 1", kind=otio.schema.TrackKind.Video)
    v1.append(
        otio.schema.Clip(
            name="Shot_1.png",
            source_range=sr,
            media_reference=otio.schema.ExternalReference(target_url="/Users/example/media/Shot_1.png", available_range=sr),
        )
    )
    v_gap_only = otio.schema.Track(name="Video 2", kind=otio.schema.TrackKind.Video)
    v_gap_only.append(otio.schema.Gap(source_range=sr))
    a_gap_only = otio.schema.Track(name="Audio 1", kind=otio.schema.TrackKind.Audio)
    a_gap_only.append(otio.schema.Gap(source_range=sr))
    tl.tracks.extend([v1, v_gap_only, a_gap_only])

    src_otio = tmp_path / "resolve_gaps.otio"
    otio.adapters.write_to_file(tl, str(src_otio), adapter_name="otio_json")

    engine = InteropEngine()
    for target, fmt in (("premiere", "fcp7_xml"), ("final-cut", "fcpxml"), ("jianying", "draft_content"), ("capcut", "draft_content")):
        res = engine.convert(
            src_otio,
            tmp_path / f"out_{target}",
            ConversionOptions(target_application=target, target_format=fmt, allow_approximate=True, allow_bake=True),
        )
        assert res.receipt is not None
        assert res.receipt.structural_validation == GateStatus.PASS, (target, res.validation.structural.checks if res.validation else None)
        assert res.receipt.semantic_validation == GateStatus.PASS, (target, res.validation.semantic.results if res.validation else None)


# ---------------------------------------------------------------------------
# 8. Explicit nested-timeline flattening (--flatten-nested) vs strict BLOCKED
# ---------------------------------------------------------------------------


def test_nested_timeline_blocks_by_default_and_flattens_when_explicitly_enabled(tmp_path):
    import opentimelineio as otio

    tl = otio.schema.Timeline(name="Nested Compound")
    v1 = otio.schema.Track(name="V1", kind=otio.schema.TrackKind.Video)
    stack = otio.schema.Stack(name="Compound_1")
    nv = otio.schema.Track(name="NV1", kind=otio.schema.TrackKind.Video)
    na = otio.schema.Track(name="NA1", kind=otio.schema.TrackKind.Audio)
    sr = otio.opentime.TimeRange(otio.opentime.RationalTime(0, 24), otio.opentime.RationalTime(48, 24))
    nv.append(otio.schema.Clip(name="InnerVideo", source_range=sr, media_reference=otio.schema.ExternalReference(target_url="file:///tmp/iv.mp4", available_range=sr)))
    na.append(otio.schema.Clip(name="InnerAudio", source_range=sr, media_reference=otio.schema.ExternalReference(target_url="file:///tmp/ia.wav", available_range=sr)))
    stack.extend([nv, na])
    v1.append(stack)
    tl.tracks.append(v1)

    nested_otio = tmp_path / "nested.otio"
    otio.adapters.write_to_file(tl, str(nested_otio), adapter_name="otio_json")

    engine = InteropEngine()
    blocked = engine.convert(
        nested_otio,
        tmp_path / "blocked_fcp7",
        ConversionOptions(target_application="premiere", target_format="fcp7_xml", allow_approximate=True),
    )
    assert blocked.status == "BLOCKED"

    flattened = engine.convert(
        nested_otio,
        tmp_path / "flat_fcp7",
        ConversionOptions(
            target_application="premiere",
            target_format="fcp7_xml",
            allow_approximate=True,
            flatten_nested=True,
        ),
    )
    assert flattened.status in ("DELIVERED", "PARTIAL"), flattened.warnings
    assert flattened.receipt is not None
    assert flattened.receipt.structural_validation == GateStatus.PASS
    assert flattened.receipt.semantic_validation == GateStatus.PASS
    assert flattened.target_project is not None
    assert len(flattened.target_project.all_clips()) == 2
    assert any("flattened" in w.lower() for w in flattened.warnings)
    assert any(item.artifact_type == "opaque_payload" for item in flattened.manifest.artifacts)


# ---------------------------------------------------------------------------
# 9. Real E1 planar MP4 baking from an equirectangular MP4 video stream
# ---------------------------------------------------------------------------


def test_real_e1_planar_bake_from_equirectangular_mp4_video(tmp_path):
    import imageio_ffmpeg
    import subprocess

    sphere_mp4 = tmp_path / "sphere_input.mp4"
    width, height, fps, n_frames = 320, 160, 12, 12
    y = np.linspace(0, 255, height, dtype=np.uint8)[:, None]
    x = np.linspace(0, 255, width, dtype=np.uint8)[None, :]
    base = np.stack(
        [np.broadcast_to(x, (height, width)), np.broadcast_to(y, (height, width)), np.full((height, width), 100, dtype=np.uint8)],
        axis=-1,
    )
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s:v", f"{width}x{height}", "-r", str(fps), "-i", "-",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(sphere_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    for i in range(n_frames):
        frame = np.roll(base, i * 4, axis=1)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    assert proc.wait() == 0, proc.stderr.read().decode("utf-8", errors="replace")

    insprj = tmp_path / "video_e1.insprj"
    insprj.write_text(
        json.dumps(
            {
                "version": "1.0",
                "time_unit": "us",
                "project": {"name": "E1 Video", "fps": fps, "duration": 1_000_000},
                "media": {"path": str(sphere_mp4), "duration": 1_000_000, "width": width, "height": height},
                "view": {
                    "id": "cam_vid",
                    "keyframes": [
                        {"time": 0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0, "fov": 90.0},
                        {"time": 1_000_000, "yaw": 40.0, "pitch": -10.0, "roll": 0.0, "fov": 75.0},
                    ],
                },
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "video_e1_pkg"
    res = InteropEngine().convert(
        insprj,
        out_dir,
        ConversionOptions(
            target_application="resolve",
            target_format="otio_json",
            allow_approximate=True,
            allow_bake=True,
            bake_media=True,
            bake_width=320,
            bake_height=180,
        ),
    )
    assert res.status == "PARTIAL", res.warnings
    assert res.artifact_status == "GENERATED"
    assert res.spatial_delivery is not None and res.spatial_delivery.baked_count == 1
    baked_mp4 = out_dir / "media" / "baked" / "e1_0000.mp4"
    assert baked_mp4.is_file() and baked_mp4.stat().st_size > 1000
    assert compare_videos(baked_mp4, baked_mp4).status == GateStatus.PASS
