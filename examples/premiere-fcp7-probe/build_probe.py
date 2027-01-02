#!/usr/bin/env python3
"""Deterministic Premiere FCP7 XML round-trip probe generator for Vidovo / UEP.

Runs with stock Python 3 (template + ffmpeg mode) or uses UEP's real Premiere
serializer when `uep` is installed (`--engine uep` or default `--engine auto`).
Never overwrites an existing non-empty output directory or existing media files
unless explicitly authorized (--force replaces only sequence.xml/manifest.json;
existing media files are reused unless --regenerate-media is passed).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

PACKAGE_DIR = Path(__file__).resolve().parent
PROBE_NAME = "Vidovo_Premiere_FCP7_Probe"
PROBE_SCHEMA = "vidovo.premiere-fcp7-probe/1"
CANONICAL_MEDIA_DIR = PurePosixPath("/probe-media")
FPS_NUM = 30
FPS_DEN = 1
WIDTH = 320
HEIGHT = 180
MEDIA_DURATION_FRAMES = 90  # 3.0 s at 30 fps

# (clip_id, clip_name, media_file, source_in_frames, duration_frames, hue_deg)
CLIP_SPECS: Tuple[Tuple[str, str, str, int, int, int], ...] = (
    ("clip_alpha", "shot_alpha", "probe_alpha.mp4", 0, 30, 0),
    ("clip_beta", "shot_beta", "probe_beta.mp4", 15, 36, 90),
    ("clip_gamma", "shot_gamma", "probe_gamma.mp4", 24, 36, 210),
)
AUDIO_SPEC: Tuple[str, str, str, int, int] = (
    "clip_bed",
    "music_bed",
    "probe_bed.m4a",
    0,
    102,
)
MEDIA_FILENAMES: Tuple[str, ...] = tuple(spec[2] for spec in CLIP_SPECS) + (AUDIO_SPEC[2],)


def media_uri(media_dir: Path, filename: str) -> str:
    return (media_dir.resolve() / filename).as_uri()


def canonical_pathurls() -> List[str]:
    return [
        (CANONICAL_MEDIA_DIR / filename).as_uri()
        for filename in MEDIA_FILENAMES
    ]


def expected_clip_records(media_dir: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    timeline_cursor = 0
    for index, (clip_id, name, media_file, src_in, dur, _) in enumerate(CLIP_SPECS):
        src_out = src_in + dur
        records.append(
            {
                "name": name,
                "track": "V1",
                "clipitem_id": f"clipitem-{index + 1}",
                "media_file": media_file,
                "pathurl": media_uri(media_dir, media_file),
                "timeline_start_frames": timeline_cursor,
                "timeline_end_frames": timeline_cursor + dur,
                "source_in_frames": src_in,
                "source_out_frames": src_out,
                "source_in_seconds": round(src_in / FPS_NUM, 6),
                "source_out_seconds": round(src_out / FPS_NUM, 6),
                "duration_frames": dur,
                "duration_seconds": round(dur / FPS_NUM, 6),
                "media_duration_frames": MEDIA_DURATION_FRAMES,
                "handle_before_frames": src_in,
                "handle_after_frames": MEDIA_DURATION_FRAMES - src_out,
                "handle_before_seconds": round(src_in / FPS_NUM, 6),
                "handle_after_seconds": round((MEDIA_DURATION_FRAMES - src_out) / FPS_NUM, 6),
            }
        )
        timeline_cursor += dur
    return records


def expected_audio_record(media_dir: Path) -> Dict[str, Any]:
    _, name, media_file, src_in, dur = AUDIO_SPEC
    return {
        "name": name,
        "track": "A1",
        "clipitem_id": f"clipitem-{len(CLIP_SPECS) + 1}",
        "media_file": media_file,
        "pathurl": media_uri(media_dir, media_file),
        "timeline_start_frames": 0,
        "timeline_end_frames": dur,
        "source_in_frames": src_in,
        "source_out_frames": src_in + dur,
        "source_in_seconds": round(src_in / FPS_NUM, 6),
        "source_out_seconds": round((src_in + dur) / FPS_NUM, 6),
        "duration_frames": dur,
        "duration_seconds": round(dur / FPS_NUM, 6),
        "media_duration_frames": dur,
        "handle_before_frames": src_in,
        "handle_after_frames": dur - (src_in + dur),
    }


def build_manifest(media_dir: Path, xml_bytes: bytes, canonical: bool = False) -> Dict[str, Any]:
    template_file = PACKAGE_DIR / "sequence.xml"
    if canonical:
        canonical_xml_sha = hashlib.sha256(xml_bytes).hexdigest()
    elif template_file.is_file():
        canonical_xml_sha = hashlib.sha256(template_file.read_bytes()).hexdigest()
    else:
        canonical_xml_sha = hashlib.sha256(canonical_xml_bytes()).hexdigest()
    return {
        "schema": PROBE_SCHEMA,
        "package_name": "vidovo-premiere-fcp7-probe",
        "generator": "examples/premiere-fcp7-probe/build_probe.py",
        "xml_file": "sequence.xml",
        "xml_sha256": hashlib.sha256(xml_bytes).hexdigest(),
        "canonical_xml_sha256": canonical_xml_sha,
        "canonical_xml_note": (
            "Checked-in sequence.xml uses placeholder file:///probe-media/... <pathurl>s; "
            "run build_probe.py to write a sequence.xml whose <pathurl>s point to your local media files."
            if canonical
            else None
        ),
        "premiere_gui_roundtrip": "UNCHECKED",
        "davinci_resolve_gui_roundtrip": "UNCHECKED",
        "capcut_reference": {
            "host": "CapCut 9.9.0 on macOS (separate project, not this probe)",
            "result": "PASS 7/7 on a 24-frame minimal project; host status of this Premiere probe remains UNCHECKED",
        },
        "timeline": {
            "name": PROBE_NAME,
            "sequence_id": "sequence-1",
            "xmeml_version": "4",
            "width": WIDTH,
            "height": HEIGHT,
            "frame_rate_num": FPS_NUM,
            "frame_rate_den": FPS_DEN,
            "timebase": FPS_NUM,
            "ntsc": "FALSE",
            "duration_frames": 102,
            "duration_seconds": 3.4,
        },
        "handle_definition": (
            "FCP7 XML has no <handle> tag: handles are spare source media inside the linked <file> "
            "before <in> and after <out>. With media timecode starting at frame 0, "
            "handle_before_frames = source_in_frames and handle_after_frames = media_duration_frames - source_out_frames. "
            "For E1 360 baking UEP clamps pre-roll with min(handle_ns, start_ns) (spatial_delivery.py) so a cut at "
            "recording start gets 0 pre-roll frames, same as shot_alpha here."
        ),
        "expected_cut_order": [spec[1] for spec in CLIP_SPECS],
        "clips": expected_clip_records(media_dir),
        "audio_clip": expected_audio_record(media_dir),
        "media_files": list(MEDIA_FILENAMES),
        "writer_behavior_verified": {
            "chain": "PremiereAdapter -> FCP7XMLAdapter (standard.py) -> OTIO fcp_xml (otio-fcp-adapter)",
            "xmeml_version": "4 (hardcoded by otio-fcp-adapter write_to_string, even though FCP7XMLAdapter.version metadata is '5')",
            "pathurl": "ExternalReference.target_url verbatim = representation.uri with apostrophes percent-encoded; an absolute file:// URI baked at generation time",
            "rate": "<timebase> = int(math.ceil(fps)), <ntsc> = 'FALSE' if ceil(fps) == fps else 'TRUE' (30000/1001 -> 30/TRUE, 30/1 -> 30/FALSE)",
            "clipitem_quirks": [
                "two identical <rate> children inside each <clipitem> (OTIO _build_clip_item and _build_item_timings both append one)",
                "<video><format/> emitted empty by OTIO for Resolve compatibility (its issue 839 comment)",
                "<enabled> omitted on clipitem (Premiere defaults to enabled; UEP parser also reads missing enabled as enabled)",
            ],
        },
    }


def build_source_project(media_dir: Path, fps_num: int = FPS_NUM, fps_den: int = FPS_DEN):
    """Build the deterministic UEP CanonicalProject for the probe timeline."""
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

    tb = Timebase(num=fps_num, den=fps_den)

    def tr(start: int, dur: int) -> TimeRange:
        return TimeRange(
            start=TimeValue(value=start, timebase=tb),
            duration=TimeValue(value=dur, timebase=tb),
        )

    assets: List[Any] = []
    reps: List[Any] = []
    v_items: List[Any] = []
    scale = fps_num / fps_den / FPS_NUM
    for clip_id, name, media_file, src_in, dur, _ in CLIP_SPECS:
        uri = media_uri(media_dir, media_file)
        asset_id = clip_id.replace("clip_", "asset_")
        rep_id = clip_id.replace("clip_", "rep_")
        assets.append(
            MediaAsset(
                asset_id=asset_id,
                uri=uri,
                media_type="mp4",
                duration_ns=3_000_000_000,
                width=WIDTH,
                height=HEIGHT,
                frame_rate=tb,
            )
        )
        reps.append(
            MediaRepresentation(
                representation_id=rep_id,
                asset_id=asset_id,
                uri=uri,
                duration_ns=3_000_000_000,
                width=WIDTH,
                height=HEIGHT,
                frame_rate=tb,
            )
        )
        scaled_in = int(round(src_in * scale))
        scaled_dur = int(round(dur * scale))
        rec_start = sum(int(round(c[4] * scale)) for c in CLIP_SPECS[: len(v_items)])
        v_items.append(
            ClipItem(
                clip_id=clip_id,
                name=name,
                media_representation_id=rep_id,
                source_range=tr(scaled_in, scaled_dur),
                record_range=tr(rec_start, scaled_dur),
            )
        )
    audio_uri = media_uri(media_dir, AUDIO_SPEC[2])
    total_dur = sum(int(round(c[4] * scale)) for c in CLIP_SPECS)
    assets.append(
        MediaAsset(
            asset_id="asset_bed",
            uri=audio_uri,
            media_type="m4a",
            duration_ns=3_400_000_000,
            frame_rate=tb,
        )
    )
    reps.append(
        MediaRepresentation(
            representation_id="rep_bed",
            asset_id="asset_bed",
            uri=audio_uri,
            duration_ns=3_400_000_000,
            frame_rate=tb,
        )
    )
    a_item = ClipItem(
        clip_id=AUDIO_SPEC[0],
        name=AUDIO_SPEC[1],
        media_representation_id="rep_bed",
        source_range=tr(AUDIO_SPEC[3], total_dur),
        record_range=tr(0, total_dur),
    )
    tl = Timeline(
        timeline_id="tl1",
        name=PROBE_NAME,
        frame_rate=tb,
        start=TimeValue(value=0, timebase=tb),
        duration=TimeValue(value=total_dur, timebase=tb),
        tracks=[
            Track(track_id="v1", name="V1", kind="video", items=v_items, index=0),
            Track(track_id="a1", name="A1", kind="audio", items=[a_item], index=1),
        ],
    )
    return CanonicalProject(
        project_id="premiere_fcp7_probe",
        name=PROBE_NAME,
        source=ProjectIdentity(
            project_id="premiere_fcp7_probe",
            name=PROBE_NAME,
            source_application="vidovo-uep",
        ),
        timelines=[tl],
        media_assets=assets,
        media_representations=reps,
    )


def serialize_with_uep(media_dir: Path, fps_num: int = FPS_NUM, fps_den: int = FPS_DEN) -> bytes:
    from uep.interchange.adapters.base import AdapterContext
    from uep.interchange.adapters.premiere import PremiereAdapter

    project = build_source_project(media_dir, fps_num=fps_num, fps_den=fps_den)
    generated = PremiereAdapter().serialize(
        project,
        AdapterContext(target_application="premiere", target_format="fcp7_xml"),
    )
    return bytes(generated.data)


def canonical_xml_bytes() -> bytes:
    return serialize_with_uep(Path(str(CANONICAL_MEDIA_DIR)))


def _uep_available() -> bool:
    try:
        spec = importlib.util.find_spec("uep.interchange.adapters.premiere")
    except (ImportError, ModuleNotFoundError, ValueError):
        return False
    return spec is not None and spec.origin is not None


def rebind_template_pathurls(template_bytes: bytes, media_dir: Path) -> bytes:
    text = template_bytes.decode("utf-8")
    expected_canonical = canonical_pathurls()
    matches = list(re.finditer(r"<pathurl>(.*?)</pathurl>", text, flags=re.DOTALL))
    if [m.group(1) for m in matches] != expected_canonical:
        raise RuntimeError(
            "sequence.xml template <pathurl> entries do not match canonical placeholders; "
            "regenerate the template with --export-template"
        )
    local_uris = [xml_escape(media_uri(media_dir, name)) for name in MEDIA_FILENAMES]
    cursor = 0
    out: List[str] = []
    for match, uri in zip(matches, local_uris):
        out.append(text[cursor : match.start(1)])
        out.append(uri)
        cursor = match.end(1)
    out.append(text[cursor:])
    return "".join(out).encode("utf-8")


def render_sequence_xml(media_dir: Path, engine: str = "auto") -> Tuple[bytes, str]:
    if engine not in ("auto", "uep", "template"):
        raise ValueError(f"unsupported engine: {engine}")
    if engine == "uep":
        if not _uep_available():
            raise RuntimeError("--engine uep requested but package 'uep' is not installed")
        return serialize_with_uep(media_dir), "uep"
    if engine == "auto" and _uep_available():
        try:
            return serialize_with_uep(media_dir), "uep"
        except ImportError:
            pass
    template_bytes = (PACKAGE_DIR / "sequence.xml").read_bytes()
    return rebind_template_pathurls(template_bytes, media_dir), "template"


def verify_probe_xml(xml_bytes: bytes, media_dir: Path) -> None:
    """Fail loudly if generated XML does not match manifest cuts, handles and paths."""
    root = ET.fromstring(xml_bytes)
    seq = root.find(".//sequence")
    if seq is None:
        raise RuntimeError("generated XML has no <sequence>")
    rate = seq.find("./rate")
    if rate is None or rate.findtext("timebase") != str(FPS_NUM) or rate.findtext("ntsc") != "FALSE":
        raise RuntimeError("sequence <rate> is not timebase=30, ntsc=FALSE")
    if seq.findtext("duration") != "102":
        raise RuntimeError("sequence <duration> is not 102 frames")

    v_clips = seq.findall("./media/video/track/clipitem")
    names = [c.findtext("name") for c in v_clips]
    expected_names = [spec[1] for spec in CLIP_SPECS]
    if names != expected_names:
        raise RuntimeError(f"cut order mismatch: got {names}, expected {expected_names}")

    expected_records = expected_clip_records(media_dir)
    for node, exp in zip(v_clips, expected_records):
        start = int(node.findtext("start") or "-1")
        end = int(node.findtext("end") or "-1")
        sin = int(node.findtext("in") or "-1")
        sout = int(node.findtext("out") or "-1")
        file_dur = int(node.findtext("./file/duration") or "-1")
        purl = node.findtext("./file/pathurl") or ""
        if (start, end) != (exp["timeline_start_frames"], exp["timeline_end_frames"]):
            raise RuntimeError(f"{exp['name']}: timeline range {start}-{end} mismatch")
        if (sin, sout) != (exp["source_in_frames"], exp["source_out_frames"]):
            raise RuntimeError(f"{exp['name']}: source range {sin}-{sout} mismatch")
        if purl != exp["pathurl"]:
            raise RuntimeError(f"{exp['name']}: pathurl {purl!r} != {exp['pathurl']!r}")
        if (sin - 0) != exp["handle_before_frames"] or (file_dur - sout) != exp["handle_after_frames"]:
            raise RuntimeError(f"{exp['name']}: handle mismatch")

    a_clips = seq.findall("./media/audio/track/clipitem")
    if len(a_clips) != 1 or a_clips[0].findtext("name") != AUDIO_SPEC[1]:
        raise RuntimeError("A1 audio track bed clip missing or misordered")
    if a_clips[0].findtext("./file/pathurl") != expected_audio_record(media_dir)["pathurl"]:
        raise RuntimeError("A1 audio pathurl mismatch")


def resolve_ffmpeg(explicit: Optional[str]) -> Optional[str]:
    if explicit:
        path = shutil.which(explicit) or (explicit if Path(explicit).is_file() else None)
        if path is None:
            raise RuntimeError(f"ffmpeg binary not found: {explicit}")
        return str(path)
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def ffmpeg_commands(ffmpeg_bin: str, media_dir: Path) -> List[Tuple[Path, List[str]]]:
    commands: List[Tuple[Path, List[str]]] = []
    for _, _, media_file, _, _, hue in CLIP_SPECS:
        dest = media_dir / media_file
        commands.append(
            (
                dest,
                [
                    ffmpeg_bin,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    f"testsrc2=s={WIDTH}x{HEIGHT}:r={FPS_NUM}:d=3",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=48000:cl=stereo",
                    "-t",
                    "3",
                    "-vf",
                    f"hue=h={hue},format=yuv420p",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "28",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "32k",
                    "-movflags",
                    "+faststart",
                    str(dest),
                ],
            )
        )
    bed_dest = media_dir / AUDIO_SPEC[2]
    commands.append(
        (
            bed_dest,
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=330:sample_rate=48000:duration=3.4",
                "-af",
                "volume=0.15",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                str(bed_dest),
            ],
        )
    )
    return commands


def ensure_media(media_dir: Path, ffmpeg_bin: Optional[str], no_media: bool, regenerate: bool) -> List[Path]:
    media_dir.mkdir(parents=True, exist_ok=True)
    if no_media:
        return sorted(p for p in media_dir.iterdir() if p.name in MEDIA_FILENAMES and p.is_file())
    pending = [(dest, cmd) for dest, cmd in ffmpeg_commands(ffmpeg_bin or "", media_dir) if regenerate or not dest.is_file()]
    if pending and not ffmpeg_bin:
        raise RuntimeError(
            "ffmpeg is required to synthesize the tiny probe media files (or place them in --media-dir first, "
            "or pass --no-media to emit XML only). Install ffmpeg or pass --ffmpeg /path/to/ffmpeg."
        )
    for dest, cmd in pending:
        subprocess.run(cmd, check=True)
    return [dest for dest in sorted(media_dir.iterdir()) if dest.name in MEDIA_FILENAMES]


def run_probe(
    output_dir: Path,
    media_dir: Optional[Path] = None,
    *,
    force: bool = False,
    no_media: bool = False,
    regenerate_media: bool = False,
    ffmpeg: Optional[str] = None,
    engine: str = "auto",
    export_template: bool = False,
) -> Dict[str, Any]:
    output_dir = output_dir.resolve()
    media_target = (media_dir or (output_dir / "media")).resolve()
    if output_dir.exists() and any(output_dir.iterdir()) and not force and not export_template:
        raise RuntimeError(
            f"output directory is not empty: {output_dir}; choose a fresh directory or pass --force "
            "(only sequence.xml and manifest.json are replaced; existing media files are kept)"
        )
    if export_template:
        canonical_dir = Path(str(CANONICAL_MEDIA_DIR))
        xml_bytes = canonical_xml_bytes()
        verify_probe_xml(xml_bytes, canonical_dir)
        manifest = build_manifest(canonical_dir, xml_bytes, canonical=True)
        manifest["canonical_xml_note"] = "Checked-in canonical sequence.xml and manifest.json written by --export-template."
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "sequence.xml").write_bytes(xml_bytes)
        (output_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return {"output": str(output_dir), "xml_file": "sequence.xml", "engine": "canonical", "xml_sha256": manifest["xml_sha256"]}

    xml_bytes, used_engine = render_sequence_xml(media_target, engine=engine)
    verify_probe_xml(xml_bytes, media_target)
    missing_media = [
        dest
        for dest, _ in ffmpeg_commands("ffmpeg", media_target)
        if regenerate_media or not dest.is_file()
    ]
    ffmpeg_bin = resolve_ffmpeg(ffmpeg) if (not no_media and missing_media) else None
    if missing_media and not no_media and not ffmpeg_bin:
        raise RuntimeError(
            "ffmpeg is required to synthesize the tiny probe media files (or place them in --media-dir first, "
            "or pass --no-media to emit XML only). Install ffmpeg or pass --ffmpeg /path/to/ffmpeg."
        )
    media_target.mkdir(parents=True, exist_ok=True)
    media_files = ensure_media(media_target, ffmpeg_bin, no_media, regenerate_media)
    manifest = build_manifest(media_target, xml_bytes, canonical=False)
    manifest.pop("canonical_xml_note")
    manifest["engine"] = used_engine
    manifest["media_dir"] = str(media_target)
    manifest["media_present"] = [p.name for p in media_files]
    manifest["local_xml_sha256_note"] = "xml_sha256 is the SHA-256 of the local sequence.xml in this directory (with local <pathurl>s)."

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "sequence.xml").write_bytes(xml_bytes)
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return {
        "output": str(output_dir),
        "xml_file": str(output_dir / "sequence.xml"),
        "manifest_file": str(output_dir / "manifest.json"),
        "media_dir": str(media_target),
        "engine": used_engine,
        "media_files": [p.name for p in media_files],
        "xml_sha256": manifest["xml_sha256"],
        "premiere_gui_roundtrip": "UNCHECKED",
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path.cwd() / "vidovo-premiere-probe-out",
        help="Fresh output directory (default: ./vidovo-premiere-probe-out). Refuses non-empty dir without --force.",
    )
    parser.add_argument(
        "--media-dir",
        type=Path,
        default=None,
        help="Directory holding/generating the probe MP4s and M4A. Default: <output>/media. XML <pathurl> points here.",
    )
    parser.add_argument("--ffmpeg", default=None, help="Path to ffmpeg binary (default: PATH ffmpeg, then imageio-ffmpeg).")
    parser.add_argument("--engine", choices=["auto", "uep", "template"], default="auto", help="XML writer engine.")
    parser.add_argument("--no-media", action="store_true", help="Do not synthesize media; still write XML and manifest.")
    parser.add_argument("--regenerate-media", action="store_true", help="Regenerate media files even if present.")
    parser.add_argument("--force", action="store_true", help="Allow non-empty output dir (replaces sequence.xml and manifest.json only).")
    parser.add_argument("--export-template", action="store_true", help="Write canonical sequence.xml and manifest.json with /probe-media placeholders.")
    args = parser.parse_args(argv)

    try:
        result = run_probe(
            args.output,
            args.media_dir,
            force=args.force,
            no_media=args.no_media,
            regenerate_media=args.regenerate_media,
            ffmpeg=args.ffmpeg,
            engine=args.engine,
            export_template=args.export_template,
        )
    except Exception as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
