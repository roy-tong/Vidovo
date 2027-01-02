import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROBE_DIR = REPO_ROOT / "examples" / "premiere-fcp7-probe"
SCRIPT_PATH = PROBE_DIR / "build_probe.py"
TEMPLATE_XML = PROBE_DIR / "sequence.xml"
TEMPLATE_MANIFEST = PROBE_DIR / "manifest.json"


def _load_module():
    spec = importlib.util.spec_from_file_location("premiere_fcp7_probe_builder", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ffmpeg_available() -> bool:
    if shutil.which("ffmpeg"):
        return True
    try:
        import imageio_ffmpeg

        return bool(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        return False


def _path_from_file_uri(uri: str) -> Path:
    parsed = urlparse(uri)
    assert parsed.scheme == "file", f"expected file:// URI, got {uri}"
    return Path(unquote(parsed.path))


def _assert_clips_match_manifest(xml_bytes: bytes, manifest: dict) -> None:
    root = ET.fromstring(xml_bytes)
    assert root.tag == "xmeml"
    assert root.attrib["version"] == manifest["timeline"]["xmeml_version"] == "4"
    seq = root.find(".//sequence")
    assert seq is not None
    assert seq.findtext("name") == manifest["timeline"]["name"]
    assert seq.findtext("duration") == str(manifest["timeline"]["duration_frames"])
    rate = seq.find("./rate")
    assert rate is not None
    assert rate.findtext("timebase") == str(manifest["timeline"]["frame_rate_num"])
    assert rate.findtext("ntsc") == manifest["timeline"]["ntsc"]

    v_clips = seq.findall("./media/video/track/clipitem")
    assert [c.findtext("name") for c in v_clips] == manifest["expected_cut_order"]
    assert len(v_clips) == len(manifest["clips"])
    for node, exp in zip(v_clips, manifest["clips"]):
        assert node.findtext("start") == str(exp["timeline_start_frames"])
        assert node.findtext("end") == str(exp["timeline_end_frames"])
        sin = int(node.findtext("in"))
        sout = int(node.findtext("out"))
        file_dur = int(node.findtext("./file/duration"))
        assert (sin, sout) == (exp["source_in_frames"], exp["source_out_frames"])
        assert file_dur == exp["media_duration_frames"]
        assert sin - 0 == exp["handle_before_frames"]
        assert file_dur - sout == exp["handle_after_frames"]
        assert node.findtext("./file/pathurl") == exp["pathurl"]

    a_clips = seq.findall("./media/audio/track/clipitem")
    assert len(a_clips) == 1
    audio_exp = manifest["audio_clip"]
    assert a_clips[0].findtext("name") == audio_exp["name"]
    assert a_clips[0].findtext("./file/pathurl") == audio_exp["pathurl"]


def test_checked_in_template_matches_manifest_and_regenerates(tmp_path):
    xml_bytes = TEMPLATE_XML.read_bytes()
    manifest = json.loads(TEMPLATE_MANIFEST.read_text(encoding="utf-8"))

    assert hashlib.sha256(xml_bytes).hexdigest() == manifest["xml_sha256"]
    assert manifest["canonical_xml_sha256"] == manifest["xml_sha256"]
    assert manifest["premiere_gui_roundtrip"] == "UNCHECKED"
    assert manifest["timeline"]["frame_rate_num"] == 30
    assert manifest["timeline"]["frame_rate_den"] == 1
    assert len(manifest["xml_sha256"]) == 64
    _assert_clips_match_manifest(xml_bytes, manifest)

    expected_local = [m["media_file"] for m in manifest["clips"]] + [manifest["audio_clip"]["media_file"]]
    assert manifest["media_files"] == expected_local

    out_dir = tmp_path / "regen-template"
    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--export-template", "--output", str(out_dir)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert (out_dir / "sequence.xml").read_bytes() == xml_bytes
    assert (out_dir / "manifest.json").read_bytes() == TEMPLATE_MANIFEST.read_bytes()


@pytest.mark.skipif(not _ffmpeg_available(), reason="ffmpeg binary unavailable")
def test_generator_uep_and_template_engines_rebind_local_pathurls(tmp_path):
    from uep.interchange.pipeline import InteropEngine

    mod = _load_module()
    media_dir = tmp_path / "媒体 clips & Roy's"
    out_uep = tmp_path / "pkg-uep"
    out_tpl = tmp_path / "pkg-template"

    r_uep = mod.run_probe(out_uep, media_dir=media_dir, engine="uep")
    assert r_uep["premiere_gui_roundtrip"] == "UNCHECKED"
    r_tpl = mod.run_probe(out_tpl, media_dir=media_dir, engine="template")

    xml_uep = (out_uep / "sequence.xml").read_bytes()
    xml_tpl = (out_tpl / "sequence.xml").read_bytes()
    assert xml_uep == xml_tpl, "UEP serializer and standalone template must emit identical XML"

    local_manifest = json.loads((out_uep / "manifest.json").read_text(encoding="utf-8"))
    assert local_manifest["xml_sha256"] == hashlib.sha256(xml_uep).hexdigest()
    assert local_manifest["canonical_xml_sha256"] == hashlib.sha256(TEMPLATE_XML.read_bytes()).hexdigest()
    assert local_manifest["premiere_gui_roundtrip"] == "UNCHECKED"
    _assert_clips_match_manifest(xml_uep, local_manifest)

    root = ET.fromstring(xml_uep)
    pathurls = [p.text for p in root.findall(".//pathurl")]
    assert len(pathurls) == 4
    for purl, filename in zip(pathurls, local_manifest["media_files"]):
        assert purl.startswith("file://")
        assert "probe-media" not in purl
        decoded = _path_from_file_uri(purl)
        assert decoded == (media_dir.resolve() / filename)
        assert decoded.is_file()

    for mp4_name in ("probe_alpha.mp4", "probe_beta.mp4", "probe_gamma.mp4"):
        assert (media_dir / mp4_name).stat().st_size < 200_000

    # UEP's own parser reads back the local XML with exact source ranges.
    analysis = InteropEngine().analyze(out_uep / "sequence.xml")
    assert analysis.status == "ANALYZED"
    assert analysis.project is not None
    clips = analysis.project.all_clips()
    assert [c.name for c in clips] == ["shot_alpha", "shot_beta", "shot_gamma", "music_bed"]
    assert [(c.source_range.start.value, c.source_range.duration.value) for c in clips[:3]] == [
        (0, 30),
        (15, 36),
        (24, 36),
    ]


@pytest.mark.skipif(not _ffmpeg_available(), reason="ffmpeg binary unavailable")
def test_generator_cli_refuses_overwrite_and_standalone_without_site_packages(tmp_path):
    media_dir = tmp_path / "shared-media"
    first = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--output", str(tmp_path / "run1"), "--media-dir", str(media_dir), "--engine", "uep"],
        capture_output=True,
        text=True,
    )
    assert first.returncode == 0, first.stderr
    xml1 = (tmp_path / "run1" / "sequence.xml").read_bytes()

    # Non-empty output dir refused without --force.
    second = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--output", str(tmp_path / "run1"), "--media-dir", str(media_dir)],
        capture_output=True,
        text=True,
    )
    assert second.returncode == 1
    assert "--force" in second.stderr

    # --force preserves unrelated user files and existing media bytes.
    user_file = tmp_path / "run1" / "KEEP_ME.txt"
    user_file.write_text("do not touch", encoding="utf-8")
    media_before = {p.name: p.read_bytes() for p in media_dir.iterdir()}
    third = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--output", str(tmp_path / "run1"), "--media-dir", str(media_dir), "--force"],
        capture_output=True,
        text=True,
    )
    assert third.returncode == 0, third.stderr
    assert user_file.read_text(encoding="utf-8") == "do not touch"
    assert {p.name: p.read_bytes() for p in media_dir.iterdir()} == media_before

    # -S disables site-packages, so 'uep' and 'imageio_ffmpeg' cannot be imported:
    # standalone stdlib template mode must still work with explicit --ffmpeg.
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        import imageio_ffmpeg

        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
    media_dir2 = tmp_path / "standalone media"
    standalone = subprocess.run(
        [
            sys.executable,
            "-S",
            str(SCRIPT_PATH),
            "--output",
            str(tmp_path / "standalone-out"),
            "--media-dir",
            str(media_dir2),
            "--ffmpeg",
            ffmpeg_bin,
        ],
        cwd="/",
        capture_output=True,
        text=True,
    )
    assert standalone.returncode == 0, standalone.stderr
    payload = json.loads(standalone.stdout)
    assert payload["engine"] == "template"
    assert (tmp_path / "standalone-out" / "sequence.xml").read_bytes() != xml1  # different media_dir
    root = ET.fromstring((tmp_path / "standalone-out" / "sequence.xml").read_bytes())
    for purl in (p.text for p in root.findall(".//pathurl")):
        assert _path_from_file_uri(purl).is_file()


@pytest.mark.parametrize(
    "num,den,timebase,ntsc",
    [
        (30, 1, "30", "FALSE"),
        (30000, 1001, "30", "TRUE"),
        (60000, 1001, "60", "TRUE"),
        (24000, 1001, "24", "TRUE"),
        (24, 1, "24", "FALSE"),
        (25, 1, "25", "FALSE"),
    ],
)
def test_timebase_ntsc_behavior_matches_documented_rule(num, den, timebase, ntsc):
    mod = _load_module()
    xml_bytes = mod.serialize_with_uep(Path("/probe-media"), fps_num=num, fps_den=den)
    root = ET.fromstring(xml_bytes)
    seq = root.find(".//sequence")
    assert seq is not None
    assert seq.findtext("./rate/timebase") == timebase
    assert seq.findtext("./rate/ntsc") == ntsc
    clip = seq.find("./media/video/track/clipitem")
    assert clip is not None
    clip_rates = clip.findall("./rate")
    assert len(clip_rates) == 2  # documented OTIO fcp_xml double-rate quirk
    for rate in clip_rates:
        assert rate.findtext("timebase") == timebase
        assert rate.findtext("ntsc") == ntsc
