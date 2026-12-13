# Real-project interoperability sample run

**Date:** 2026-12-11  
**Scope:** public, account-free real project files downloaded for local testing. The
files are **not** committed to this repository; only the report and hashes are
retained under `artifacts/interop-real-samples/` (ignored by git).

## What was run

- 17 real/synthetic project files across Premiere PRPROJ/XML, FCPXML 1.7–1.11,
  CapCut 6.2.8/8.7, Jianying template and encrypted Jianying 9.0.0, six OTIO
  sample timelines, and one synthetic Insta360 panoramic fixture (no public real
  sample was found).
- Every analyzable project was converted to `premiere`, `resolve`, `final-cut`,
  `otio`, `jianying`, `capcut` and `insta360` with `--allow-approximate
  --allow-bake`.
- Structural, semantic, media-relink, host and visual gates were recorded for
  every conversion.

Full report: `artifacts/interop-real-samples/results/real-interop-report.md`.

## Result summary

| Result | Count |
| --- | --- |
| Samples analyzed | 16 |
| Encrypted Jianying sample blocked | 1 |
| Conversion attempts | 128 |
| Conversions with no crash | 128 |
| `DELIVERED` per target | 4–5 |
| `PARTIAL` per target | 11 |
| `BLOCKED` per target | 1–15 (Insta360 multi-clip/empty, DJI flat-source, nested non-OTIO) |

Representative successful paths:

- Real PRPROJ (gzip XML, 6 tracks, 3 clips) → Premiere FCP7 XML / OTIO / FCPXML
  / Jianying: structural and semantic `PASS`; media relink `FAIL` because the
  project references another machine's media.
- Real FCPXML music-video (multi-track, transitions, audio) → all standard
  targets: `DELIVERED` or `PARTIAL`, structural/semantic `PASS`.
- Real CapCut 8.7 active draft → Premiere / Resolve / Final Cut / OTIO /
  Jianying: structural/semantic `PASS`; media relink `FAIL` for the
  `C:/Users/...` source path.
- Real OTIO nested timeline → OTIO: `DELIVERED` after nested-stack range fix.
- BBC FCPXML 1.7 with an apostrophe in the clip name → Premiere / Resolve /
  Final Cut / OTIO / Jianying: structural/semantic `PASS` after the native
  fallback and XML name sanitization.
- Encrypted Jianying 9.0.0 draft: detection `ENCODED`, analysis `BLOCKED` with
  the authorized-codec guidance. No decryption or key extraction was attempted.

## Real losses and blocked paths

- `otio-effects.otio` → Premiere / FCPXML / Resolve / Jianying / CapCut:
  originally reported `PARTIAL` due to 5 gap-only empty tracks and bare POSIX
  vs `file://` URI comparison; fixed in `StructuralValidator` /
  `SemanticValidator` (2026-12-12) so all 5 targets now pass structural and
  semantic validation (`PASS`).
- Nested OTIO timelines (`nested_example.otio`) → non-OTIO targets: `BLOCKED`
  by default to prevent silent flattening; with explicit `--flatten-nested`,
  all 5 targets (`premiere`, `final-cut`, `resolve`, `jianying`, `capcut`)
  return `DELIVERED` with structural/semantic `PASS` while preserving the full
  compound hierarchy in `vendor_extensions["uep.nested.preserved"]` + `opaque/`.
- CapCut native draft writing: implemented and round-trips structurally. Native
  CapCut import is verified only for the 24-frame (~1s) minimal live-host
  project; complex native projects remain `UNCHECKED`.
- Insta360 native `.insprj` writing: supported for one spherical media clip;
  empty or multi-clip timelines are `BLOCKED`.
- DJI: no public native project format; see the panoramic handoff section
  below. Flat sources are `BLOCKED` for the DJI target.
- Media relink remains `FAIL` whenever the original media path does not exist
  on this machine. This is deliberate: no silent path fallback.

## Panoramic Insta360 ↔ DJI handoff

Insta360 `.insprj` -> DJI `uep.dji-panorama/1` -> Insta360 `.insprj` passes
structural and semantic validation, including camera quaternion/FOV keyframes
and spherical media. DJI handoff -> Premiere / Resolve / Final Cut / OTIO /
Jianying / CapCut also passes structural and semantic validation. This is a
documented media + spatial metadata handoff, **not** a native DJI Studio/Mimo
project; native DJI import remains `UNCHECKED`.

## Additional real samples & live apps verified (2026-12-12)

- **Real DaVinci Resolve 20.3.1 `.drp`** (`samples/davinci_resolve/leon_re9_edit.drp`, 113 KB):
  after fixing C++ `::` XML tag sanitization, `Sm2TiTrack` detection, IEEE-754 hex
  `MediaFrameRate` decoding (60 fps), and unsorted clip gap padding in
  `ResolveParser`, parses **11 tracks / 73 clips / 13 media assets** cleanly;
  converts to Premiere FCP7 XML and Resolve OTIO with `struct=PASS, sem=PASS`.
- **Real Avid/OTIO `.aaf` samples** (6 files from `OpenTimelineIO/otio-aaf-adapter`
  under `artifacts/interop-real-samples/downloads/otio_aaf/`): after installing
  `pyaaf2` (`aaf2` 1.7.1) and fixing `AAFAdapter` (`import aaf2`, in-context
  traversal, multi-track `Picture`/`Sound`, `Filler`/`OperationGroup`/`NestedScope`),
  all 6 real `.aaf` files analyze cleanly; `30fps.aaf` and
  `avid_data_track_example.aaf` pass `struct=PASS, sem=PASS` across all 5 targets
  (Premiere, Final Cut, Resolve, Jianying, CapCut).
- **Real raw 360 camera E1 planar baking**:
  - Real Insta360 X5 `.insv` (`samples/camera_raw/VID_20250416_143628_00_005.insv`, 580 MB)
    → Premiere FCP7 XML: stitched via `insv-studio`, reprojected into a real 24-frame
    planar MP4 (`e1_0000.mp4`, 369 KB), `DELIVERED` with `struct=PASS, sem=PASS, media=PASS, E1=PASS`.
  - Real DJI Osmo 360 `.OSV` (`samples/camera_raw/CAM_20250715191201_0003_D.OSV`, 375 MB)
    → CapCut native draft: stitched via `OpenOSV` (`osvtool-real`), reprojected into a
    real 24-frame planar MP4 (`e1_0000.mp4`, 337 KB), `DELIVERED` with `struct=PASS, sem=PASS, media=PASS, E1=PASS`.
- **Real 11.1-minute (667.3s, 2.57 GB) 5.7K 360° deep-seek E1 benchmark**
  (`samples/camera_raw/archive_cc/sexycyborg/bangkok_asiatique_nightmarket_5.7k.mp4`,
  seeking to `t = 600.0s` with 250 ms handles): baked to Premiere FCP7 XML (`11.02s`)
  and CapCut (`11.84s`), both `DELIVERED` (`struct/sem/media = PASS`, 30 frames / 253 KB),
  cross-run `compare_videos` `SSIM=1.0000, PSNR=100.0, MAE=0.0`, `compare_audio`
  `correlation=1.0000, offset=0.0000s`.
- **Locally installed macOS desktop apps & live host verification** (official SHA256-verified installers):
  - `/Applications/CapCut.app` (`9.9.0`): **full 7-operation `HostValidator=PASS` closed loop**
    (`artifacts/interop-host-runs/capcut_host_evidence.json`). Live opening caught & fixed
    a real `file://` URI relink modal bug (`_native_media_path()` in `jianying.py`). With the
    fix, `Vidovo_Live_Verify` opened in CapCut 9.9.0 (`1415x923`) with zero relink dialog,
    saved 14 timeline files + 6 draft files, reopened cleanly, read back `ANALYZED` (1 track /
    1 clip), and rendered a real 1080p 24-frame `.mov` (`Vidovo_Live_Verify.mov`, 1.07 MB).
    Comparing CapCut's live render against the 1.000s UEP timeline reference passed both
    visual (`SSIM=0.99912`, `PSNR=42.716 dB`, `MAE=1.096`, `black_frames=0`) and audio
    (`correlation=0.99632`, `offset=0.0000s`, `duration_delta=0.0015s`) parity gates.
  - `/Applications/VideoFusion-macOS.app` (剪映专业版 `11.9.3`): live-created draft `12月12日`
    confirmed macOS 11.9.3 writes encrypted/encoded `draft_info.json` and `draft_meta_info.json`;
    `InteropEngine` accurately reported `protection=ENCODED` and `status=BLOCKED` with zero
    bypass attempts.
  - `/Applications/Insta360 Studio.app` (`6.0.8`): opened real `VID_20250416_143628_00_005.insv`
    directly (`media_cards.json` indexed `Insta360 X5` 8K footage) and parsed real
    `nle/pro.insproj` (`ANALYZED`, 0 warnings). Interactive timeline save/export remains `UNCHECKED`.

## Not covered by this run

- Premiere Pro, DaVinci Resolve, Final Cut Pro, and DJI Studio desktop apps are not
  installed on this machine (Premiere/FCP require paid licenses/App Store; Resolve/DJI
  require vendor portal downloads); their interactive host open/save/reopen/export gates
  remain `UNCHECKED`.
- CapCut 9.9.0 has a minimal 24-frame (~1s) GUI open/save/reopen/export
  receipt; complex native projects and Premiere/Resolve GUI receipts remain
  `UNCHECKED`. JianyingPro 11.9.3 and Insta360 Studio 6.0.8 interactive
  save/export remain `UNCHECKED`.
- Real 10-minute/1-hour footage benchmarks and two-person Gold Set review remain open.

## Interpretation

The run proves that the six-layer engine can read and translate a meaningful
subset of real projects without crashing, including multi-track FCPXML, real
PRPROJ, CapCut 8.7 and nested OTIO. It does **not** prove that a target
application opens, saves, reopens and renders the generated project with
editorial parity. That requires the real host gates and remains the next
external step.
