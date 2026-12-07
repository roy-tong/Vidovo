# Controlled LGPL-only FFmpeg 9.0.3 build and codec validation

Date: 2026-12-06  
Scope: local macOS arm64 technical evidence only. This resolves the previous unknown-provenance GPL FFmpeg binary issue for the validated local workflow. It is not legal advice, distribution approval, or release approval.

## Source integrity and corresponding source

- Source archive: <https://ffmpeg.org/releases/ffmpeg-9.0.3.tar.xz>
- Detached signature: <https://ffmpeg.org/releases/ffmpeg-9.0.3.tar.xz.asc>
- Archive SHA-256: `ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da`
- Detached-signature SHA-256: `f3bf04dd2abbc2c2ae6b679eac26164ed44e410da2c6406671003a1b41b19c`
- Signature status: **NOT_VERIFIED_GPG_UNAVAILABLE**. Neither `gpg` nor `gpgv` was installed. No GPG verification claim is made.
- The archive was downloaded over HTTPS from the official URL and hashed. The build script now pins and enforces that SHA-256 before every build. This is an integrity/reproducibility control, not a substitute for detached-signature authenticity verification.
- The unmodified archive, detached signature, extracted source, in-source build outputs, and installed binaries remain locally under ignored `third_party/`. No source archive or binary is tracked in Git.
- FFmpeg rejects out-of-tree builds when the source path contains whitespace. The script therefore re-extracts the hash-verified archive and performs a clean in-source build; the pristine archive is the exact corresponding source.

Reproduce from the repository root:

```bash
tools/ffmpeg/build-macos-lgpl.sh
```

The script requires macOS command-line developer tools, `curl`, `shasum`, `tar`, `clang`, `make`, and `otool`. It installs to `third_party/ffmpeg/9.0.3-lgpl-arm64/` on this Mac and retains raw build metadata in that prefix's `share/doc/ffmpeg/` directory.

## Binary identity and configuration

- FFmpeg binary: Mach-O 64-bit arm64, version 9.0.3
- FFmpeg SHA-256: `e36f5efd458985c1e9ee37ab595a55a8cc9430c6c29a5e7c7dc9546e5f884b49`
- FFprobe SHA-256: `788ea7b3d460878a0f382febeb5c781877597283faa413b2d950b3b4de5b406c`
- `-version` contains `--disable-gpl --disable-nonfree` and contains neither `--enable-gpl` nor `--enable-nonfree`.
- External-library autodetection is disabled. Explicit external/native features are VideoToolbox, AudioToolbox, pthreads, and zlib.

Full configure command with only the workspace prefix sanitized:

```bash
./configure \
  "--prefix=${ROOT_DIR}/third_party/ffmpeg/9.0.3-lgpl-arm64" \
  --disable-gpl \
  --disable-nonfree \
  --disable-autodetect \
  --disable-debug \
  --disable-doc \
  --disable-ffplay \
  --disable-shared \
  --enable-static \
  --enable-ffmpeg \
  --enable-ffprobe \
  --enable-pthreads \
  --enable-videotoolbox \
  --enable-audiotoolbox \
  --enable-zlib
```

Post-build assertions found `h264_videotoolbox`; decoders `h264`, `hevc`, `aac`, `png`, and `mjpeg`; filters `aresample`, `select`, `scale`, `format`, and `sine`; muxers `mp4`, `image2`, and `rawvideo`; and demuxer support for `mov`, `image2`, `rawvideo`, and `concat`.

## Dynamic dependencies

`otool -L` reports the same system dependencies for `ffmpeg` and `ffprobe`:

```text
/System/Library/Frameworks/AudioToolbox.framework/Versions/A/AudioToolbox
/System/Library/Frameworks/CoreAudio.framework/Versions/A/CoreAudio
/usr/lib/libSystem.B.dylib
/usr/lib/libz.1.dylib
/System/Library/Frameworks/VideoToolbox.framework/Versions/A/VideoToolbox
/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation
/System/Library/Frameworks/CoreMedia.framework/Versions/A/CoreMedia
/System/Library/Frameworks/CoreVideo.framework/Versions/A/CoreVideo
/System/Library/Frameworks/CoreServices.framework/Versions/A/CoreServices
```

There are no `libx264`, other external codec-library, Homebrew, or third-party dylib dependencies. FFmpeg's own libraries are statically linked into the standalone executables; Vidovo invokes the executable as a subprocess. The system libraries above are not bundled by this build.

## License notices and remaining release work

Exact upstream notices are tracked at:

- `docs/evidence/professional-discovery/ffmpeg-notices/LICENSE.md`
- `docs/evidence/professional-discovery/ffmpeg-notices/COPYING.LGPLv2.1`
- `docs/evidence/professional-discovery/ffmpeg-notices/COPYING.LGPLv3`

They are also installed beside the local binary's build metadata. [FFmpeg's legal guidance](https://www.ffmpeg.org/legal.html) says to build without `--enable-gpl`/`--enable-nonfree`, avoid GPL libraries such as libx264, provide corresponding source and compilation information, and handle notices and other distribution obligations. This evidence does not claim those distribution steps are complete. A release owner/legal reviewer must still decide the actual FFmpeg and INSV distribution modes, source offer/hosting, notices/EULA, patent considerations, and all other release Gates.

## Explicit codec integration

`uep/src/uep/encoding.py` defines the production contract:

- macOS default: `h264_videotoolbox` with `-b:v 8M`.
- Other-platform default: `libx264` with the preserved `-preset medium -crf 18` behavior.
- `VIDOVO_VIDEO_CODEC` explicitly overrides the platform default with one of those supported codecs.
- `RenderRecipe.codec` uses the same default factory and remains part of `content_sha256()`, so changing codec invalidates the render cache identity.

The helper is used by still/stream rendering, reel assembly, the INSV sphere path, and the FFmpeg-based synthetic generator. The development-only PyAV `libx264` fixture in `uep/tests/test_quality.py` is unchanged. The controlled local FFmpeg binary does not contain libx264; requesting that override requires a separate binary and is not the validated macOS distribution configuration.

## Real VideoToolbox encode/decode/quality validation

Command, using the actual built executable through the same environment variable consumed by imageio-ffmpeg:

```bash
IMAGEIO_FFMPEG_EXE="$PWD/third_party/ffmpeg/9.0.3-lgpl-arm64/bin/ffmpeg" \
  .venv/bin/python artifacts/ffmpeg-validation/encode_decode_quality.py
```

The ignored local validation script encodes six deterministic 128x72 RGB frames using `-c:v h264_videotoolbox -b:v 2M -pix_fmt yuv420p`, decodes them to RGB, probes the MP4, and compares every decoded pixel with the source. Results:

- Encoder log: `rawvideo (native) -> h264 (h264_videotoolbox)` and `encoder: Lavc63.1.103 h264_videotoolbox`.
- Output: H.264, 128x72, yuv420p, 6 frames; decoded frame count 6.
- Mean absolute error: `1.2506510416666667` (threshold `12.0`), **PASS**.
- MP4 SHA-256: `bb63b2f85243b8b9522a7d2b6706fcc90134af3facfff7c1d7b6e55707baf061`.

Raw commands, logs, media, and `validation.json` remain ignored under `artifacts/ffmpeg-validation/`.

## Test results with the controlled binary

Every command below used `env -u VIDOVO_VIDEO_CODEC IMAGEIO_FFMPEG_EXE="$PWD/third_party/ffmpeg/9.0.3-lgpl-arm64/bin/ffmpeg"` and `.venv/bin/python -m pytest`.

| Scope | Test paths | Exact result |
|---|---|---|
| Focused | `uep/tests/test_encoding.py uep/tests/test_render.py uep/tests/test_stream_render.py uep/tests/test_editing.py uep/tests/test_schemas.py uep/tests/test_project.py uep/tests/test_quality.py` | **21 passed in 6.53s** |
| Complete UEP | `uep/tests` | **106 passed, 12 warnings in 19.38s** |
| Complete Agent | `360-agent/tests` | **103 passed in 24.29s** |

Total complete-suite result: **209 passed, 0 failed**. The 12 UEP warnings are existing OpenTimelineIO FCP/FCPX adapter deprecation warnings. Raw test logs remain ignored under `artifacts/ffmpeg-validation/`.

## Limitations

- Detached signature authenticity is unverified because no GPG toolchain was available; the pinned archive hash was verified.
- Validation covers this Mac's macOS arm64 environment only. It is not a universal binary, x86_64 build, Windows/Linux build, or cross-platform hardware validation.
- The non-macOS libx264 contract is unit-tested and was separately exercised with the prior available libx264-capable binary; the controlled LGPL-only binary intentionally cannot run that override.
- REL-001 and REL-002 remain **BLOCKED / REVIEW_REQUIRED**. Formal owner/legal approval, actual distribution packaging/source offer, INSV policy, PERF-002, USER-002, installer upgrade/rollback, and other external Gates are separate and unresolved.


## OpenOSV RAW integration follow-up

The original real failure remains preserved at `artifacts/agent-acceptance/runtime-discovery-1/job_23ee18a3b5ce46d6/job.json`: job `job_23ee18a3b5ce46d6` failed because OpenOSV supplied `--codec libx265` and codec-specific CRF arguments; the controlled FFmpeg exited with `Unrecognized option 'crf'`.

The production DJI RAW path now uses `render_openosv_sphere_frames()` in `uep/src/uep/backends.py`. It runs OpenOSV with `--mode equirect --out %05d.png --range 0-N`, with no codec/FFmpeg/CRF arguments, and validates the exact expected PNG sequence. The existing MP4 backend remains available for explicit compatible external encoders. `_render_openosv_sphere()` in `uep/src/uep/raw_workflow.py` renders into a bounded `TemporaryDirectory`, encodes the sequence and optional source audio through `imageio_ffmpeg.get_ffmpeg_exe()` plus `default_video_codec()/video_encoder_arguments()`, applies `-frames:v`, and removes temporary frames on success or failure.

A fresh real short Discovery run used:

```bash
OSVTOOL_CLI=<existing-openosv>/bin/osvtool \
IMAGEIO_FFMPEG_EXE="$PWD/third_party/ffmpeg/9.0.3-lgpl-arm64/bin/ffmpeg" \
AGENT360_RUNTIME_DIR="$PWD/artifacts/performance/short-dji-controlled-ffmpeg/runtime" \
/usr/bin/time -l .venv/bin/python -u \
  artifacts/performance/short-dji-controlled-ffmpeg/run_discovery.py
```

Actual result for job `job_261ee272c9bf4a95`: **DELIVERED**. The source hash was unchanged and RAW quality was PASS. Sphere probe results: H.264, encoder `Lavc63.1.103 h264_videotoolbox`, 1440x720, yuv420p, exactly 50 frames, with AAC source audio. Sphere SHA-256: `b9651f97863f24092921d6f64b984cca66a6e35fe7fb1838ff1ef9c65f498a6a`. RAW sampled-frame MAE was `1.73094741298011` against threshold `20.0`; audio/video duration delta was 16 ms.

Discovery delivered 26 unselected candidates, Spatial Graph `graph_dji` with 20 objects, and two OBSERVED viewport evidence files. There were zero per-candidate MP4 renders; only the existing sphere and reference dynamic MP4 were produced. No temporary OpenOSV frame directory remained. `/usr/bin/time -l` measured 146.15 seconds wall clock and 1,413,971,968 bytes maximum RSS for this short run only; no long-run performance or GPU claim is made.

Sanitized artifact identities and hashes are tracked in `docs/evidence/professional-discovery/openosv-controlled-ffmpeg-run.json`; `short-dji-run.json` links this separate fresh run without rewriting the original historical run.

New focused tests in `uep/tests/test_openosv_frames.py` cover the codec-free command, missing expected frames, VideoToolbox arguments/audio mapping/exact frame limit, and cleanup after success and FFmpeg failure. They initially failed four times because the functions were absent, then passed `4 passed in 1.56s` after implementation.

Final controlled-binary regressions after the RAW fix:

| Scope | Exact result |
|---|---|
| Focused OpenOSV/encoding/render/schema tests | **25 passed in 12.91s** |
| Complete UEP | **110 passed, 12 existing OTIO warnings in 98.66s** |
| Complete Agent | **118 passed in 107.88s** |

Total: **228 passed, 0 failed**. External Gates and formal release/legal approval remain unchanged and separate.
