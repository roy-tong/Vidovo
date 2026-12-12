"""Regression tests for real-world Resolve DRP, AAF (pyaaf2), and raw spherical E1 baking."""

from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path

import pytest

from uep.interchange.adapters.standard import AAFAdapter
from uep.interchange.pipeline import ConversionOptions, InteropEngine


def _make_resolve_20_drp(path: Path) -> Path:
    """Create a realistic Resolve 20.x .drp ZIP with C++ :: tags, Sm2TiTrack,
    IEEE-754 hex MediaFrameRate (60fps), 01:00:00:00 base offset, and unsorted clips."""
    fps60_hex = struct.pack("<d", 60.0).hex() + "0000000000000000"
    seq_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!--DbAppVer="20.3.1.0006" DbPrjVer="15"-->
<Sm2SequenceContainer DbId="seq-0001">
  <VideoTrackVec>
    <Element>
      <Sm2TiTrack DbId="trk-v1">
        <Type>0</Type>
        <UserDefinedName>V1</UserDefinedName>
        <Items>
          <Element>
            <Sm2TiVideoClip DbId="clip-v2">
              <Name>shot_b.mov</Name>
              <Start>216120</Start>
              <Duration>60</Duration>
              <In>10</In>
              <MediaFilePath>/media/shot_b.mov</MediaFilePath>
              <MediaFrameRate>{fps60_hex}</MediaFrameRate>
              <pLmVerTable>
                <ListMgt::LmVersionTable DbId="vt-1"><VerType>0</VerType></ListMgt::LmVersionTable>
              </pLmVerTable>
            </Sm2TiVideoClip>
          </Element>
          <Element>
            <Sm2TiVideoClip DbId="clip-v1">
              <Name>shot_a.mov</Name>
              <Start>216000</Start>
              <Duration>60</Duration>
              <In>0</In>
              <MediaFilePath>/media/shot_a.mov</MediaFilePath>
              <MediaFrameRate>{fps60_hex}</MediaFrameRate>
            </Sm2TiVideoClip>
          </Element>
        </Items>
      </Sm2TiTrack>
    </Element>
  </VideoTrackVec>
  <AudioTrackVec>
    <Element>
      <Sm2TiTrack DbId="trk-a1">
        <Type>1</Type>
        <Items>
          <Element>
            <Sm2TiAudioClip DbId="clip-a1">
              <Name>music.wav</Name>
              <Start>216000</Start>
              <Duration>180</Duration>
              <In>0</In>
              <MediaFilePath>/media/music.wav</MediaFilePath>
              <MediaFrameRate>{fps60_hex}</MediaFrameRate>
            </Sm2TiAudioClip>
          </Element>
        </Items>
      </Sm2TiTrack>
    </Element>
  </AudioTrackVec>
</Sm2SequenceContainer>
"""
    proj_xml = """<?xml version="1.0" encoding="UTF-8"?>
<SM_Project DbId="proj-1">
  <ProjectName>Resolve20_Sample</ProjectName>
  <ListMgt::LmPowerNodeList DbId="pn-1"/>
</SM_Project>
"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("project.xml", proj_xml)
        zf.writestr("SeqContainer/seq-0001.xml", seq_xml)
    return path


def test_resolve_20_drp_cpp_tags_hex_fps_and_unsorted_clips(tmp_path: Path):
    drp = _make_resolve_20_drp(tmp_path / "resolve20.drp")
    engine = InteropEngine()
    analysis = engine.analyze(drp)
    assert analysis.status == "ANALYZED", analysis.warnings
    project = analysis.project
    assert project is not None
    assert project.primary_timeline.frame_rate.num == 60
    assert project.primary_timeline.frame_rate.den == 1
    assert len(project.primary_timeline.tracks) == 2
    assert project.primary_timeline.tracks[0].kind == "video"
    assert project.primary_timeline.tracks[1].kind == "audio"
    # Video clips sorted with materialized 60-frame gap between shot_a (0..60) and shot_b (120..180)
    v_items = project.primary_timeline.tracks[0].items
    assert len(v_items) == 3
    assert v_items[0].name == "shot_a.mov"
    assert v_items[0].record_range.start.value == 0
    assert v_items[2].name == "shot_b.mov"
    assert v_items[2].record_range.start.value == 120

    for target in ("premiere", "resolve", "final-cut", "jianying", "capcut"):
        res = engine.convert(
            drp,
            tmp_path / f"out_{target}",
            ConversionOptions(target_application=target, allow_approximate=True, allow_bake=True),
        )
        assert res.validation is not None
        assert res.validation.structural.status.value == "PASS", (target, res.validation.structural.checks)
        assert res.validation.semantic.status.value == "PASS", (target, res.validation.semantic.checks)


def test_aaf_adapter_parses_real_aaf_via_aaf2(tmp_path: Path):
    aaf2 = pytest.importorskip("aaf2")
    assert AAFAdapter._available() is True

    aaf_path = tmp_path / "sample_edit.aaf"
    with aaf2.open(str(aaf_path), "w") as f:
        comp = f.create.CompositionMob("RealAAF_Edit")
        f.content.mobs.append(comp)
        mob_a = f.create.MasterMob("ClipA.mov")
        f.content.mobs.append(mob_a)
        mob_a_slot = mob_a.create_timeline_slot(24)
        mob_a_slot.segment = f.create.SourceClip(media_kind="Picture", length=100)

        mob_b = f.create.MasterMob("ClipB.mov")
        f.content.mobs.append(mob_b)
        mob_b_slot = mob_b.create_timeline_slot(24)
        mob_b_slot.segment = f.create.SourceClip(media_kind="Picture", length=100)

        v_slot = comp.create_timeline_slot(24)
        seq = f.create.Sequence(media_kind="Picture")
        seq.components.append(mob_a.create_source_clip(slot_id=mob_a_slot.slot_id, start=0, length=48))
        seq.components.append(f.create.Filler(media_kind="Picture", length=24))
        seq.components.append(mob_b.create_source_clip(slot_id=mob_b_slot.slot_id, start=12, length=36))
        v_slot.segment = seq

    engine = InteropEngine()
    analysis = engine.analyze(aaf_path)
    assert analysis.status == "ANALYZED", analysis.warnings
    assert analysis.source_adapter == "aaf"
    project = analysis.project
    assert project is not None
    assert len(project.primary_timeline.tracks) == 1
    assert len(project.all_clips()) == 2
    assert project.all_clips()[0].name == "ClipA.mov"
    assert project.all_clips()[1].record_range.start.value == 72

    for target in ("premiere", "resolve", "final-cut", "jianying", "capcut"):
        res = engine.convert(
            aaf_path,
            tmp_path / f"aaf_to_{target}",
            ConversionOptions(target_application=target, allow_approximate=True, allow_bake=True),
        )
        assert res.validation is not None
        assert res.validation.structural.status.value == "PASS", (target, res.validation.structural.checks)
        assert res.validation.semantic.status.value == "PASS", (target, res.validation.semantic.checks)


def test_raw_spherical_e1_bake_gracefully_unchecked_when_backend_missing(tmp_path: Path, monkeypatch):
    from uep.backends import BackendUnavailable
    from uep.interchange import spatial_stitch

    fake_insv = tmp_path / "camera.insv"
    fake_insv.write_bytes(b"fake-insv-bytes")

    def _missing():
        raise BackendUnavailable("insv backend absent in test")

    monkeypatch.setattr(spatial_stitch, "insv_studio_executable", _missing)

    insprj = tmp_path / "shot.insprj"
    insprj.write_text(
        json.dumps(
            {
                "version": "5.0.0",
                "project": {"name": "UncheckedRaw", "fps": 24, "duration_ms": 500},
                "media": {"path": str(fake_insv), "duration_ms": 500, "fps": 24, "projection": "equirectangular"},
                "view": {
                    "keyframes": [
                        {"time": 0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0, "fov": 90.0},
                        {"time": 500, "yaw": 15.0, "pitch": 0.0, "roll": 0.0, "fov": 85.0},
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    res = InteropEngine().convert(
        insprj,
        out,
        ConversionOptions(
            target_application="premiere",
            loss_policy="allow_bake",
            allow_approximate=True,
            allow_bake=True,
            bake_media=True,
        ),
    )
    req_path = out / "spatial" / "e1_bake_requests.json"
    assert req_path.is_file()
    reqs = json.loads(req_path.read_text(encoding="utf-8"))
    assert reqs[0]["status"] == "UNCHECKED"
    assert "unavailable" in reqs[0]["note"].lower()


def test_capcut_and_jianying_serialize_native_decoded_filesystem_paths(tmp_path: Path):
    """Live CapCut 9.9.0 triggers a relink modal when materials.*.path contains a file:// URI."""
    media_dir = tmp_path / "中文 目录"
    media_dir.mkdir()
    clip_file = media_dir / "shot 01.mp4"
    clip_file.write_bytes(b"fake-mp4")

    otio_src = tmp_path / "edit.otio"
    otio_src.write_text(
        json.dumps(
            {
                "OTIO_SCHEMA": "Timeline.1",
                "name": "NativePathCheck",
                "tracks": {
                    "OTIO_SCHEMA": "Stack.1",
                    "children": [
                        {
                            "OTIO_SCHEMA": "Track.1",
                            "name": "V1",
                            "kind": "Video",
                            "children": [
                                {
                                    "OTIO_SCHEMA": "Clip.1",
                                    "name": "Shot01",
                                    "media_reference": {
                                        "OTIO_SCHEMA": "ExternalReference.1",
                                        "target_url": clip_file.as_uri(),
                                    },
                                    "source_range": {
                                        "OTIO_SCHEMA": "TimeRange.1",
                                        "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": 0, "rate": 24},
                                        "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": 24, "rate": 24},
                                    },
                                }
                            ],
                        }
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    engine = InteropEngine()
    for target in ("capcut", "jianying"):
        out = tmp_path / f"out_{target}"
        res = engine.convert(
            otio_src,
            out,
            ConversionOptions(target_application=target, allow_approximate=True, allow_bake=True),
        )
        assert res.validation is not None
        assert res.validation.structural.status.value == "PASS"
        assert res.validation.semantic.status.value == "PASS"
        doc = json.loads((out / "draft_content.json").read_text(encoding="utf-8"))
        video_path = doc["materials"]["videos"][0]["path"]
        assert not video_path.startswith("file://")
        assert video_path == str(clip_file)

