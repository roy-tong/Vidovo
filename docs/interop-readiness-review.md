# Interop readiness review

**Review date:** 2026-12-12  
**Baseline:** Vidovo 1.10.0 engineering candidate  
**Scope:** the six-layer Project Interoperability Engine and the V1.11–V1.14
roadmap in the architecture plan.

## Executive verdict

The **core architecture is sound and substantially implemented**. The engine
can inspect, decode, parse, translate, validate and package a meaningful set of
real and synthetic projects without crashing. The exchange path (FCP7 XML,
FCPXML, OTIO, Jianying/CapCut drafts, single-clip Insta360, DJI panoramic
handoff) is the strongest part.

The **full production goal still has external gates**:

- native PRPROJ/DRP/DRT/AAF writing requires an authorized host bridge or SDK;
- real host import/save/reopen/export is `UNCHECKED`;
- real host-rendered visual/audio parity and frozen per-host thresholds are `UNCHECKED`;
- real populated Jianying, Resolve, Insta360 and DJI project samples are missing;
- two-person Gold Set review and V1.11+ release bump remain open.

So the correct conclusion is:

> **All software-deliverable layers (L1–L6, REA tooling, media policies, E1 local
> baking, E2 parameter compilation, video/audio parity checks, three-way merge,
> CLI/MCP and durable jobs) are implemented and regression-tested; external host
> verification, real proprietary samples and Gold Sets remain explicit `UNCHECKED`
> gates.** It should not be described as host-verified without host receipts.

## Requirement traceability

| Plan area | Required outcome | Status | Evidence / gap |
| --- | --- | --- | --- |
| L1 Forensics | Identify containers, encodings, compression, protection and versions | **DONE** | `uep.interchange.forensics`; 6+ container classes; encrypted/protected payloads block |
| L1 REA tooling | File watcher, binary/JSON/XML/SQLite diff, container inspector, object graph, schema extractor | **DONE** | `uep.interchange.forensics.rea` + `uep project rea {diff,inspect,graph,schema,snapshot,watch}` with volatile UUID/timestamp noise filtering |
| L2 Codecs | Plain, compression, official SDK, authorized local codec, host bridge | **DONE** | `uep.interchange.codecs`; bounded extraction; encrypted members blocked; `convert()` passes `authorization` and `HostBridge` |
| L2 Authorization | No DRM/licence bypass; explicit authorization | **DONE** | `Authorization` and `CodecBlocked`; encrypted Jianying 9 sample returns `BLOCKED` |
| L3 Standard adapters | OTIO, FCP7 XML, FCPXML, AAF | **DONE (read for all 4; write for OTIO/FCP7/FCPXML)** | `pyaaf2` (`aaf2` 1.7.1) installed and fixed (`aaf2` import, in-context mob traversal, `Picture`/`Sound` slots, `Filler`/`OperationGroup`/`NestedScope`); verified against 6 real OpenTimelineIO `.aaf` files; AAF writing still requires explicit writer callback |
| L3 Native adapters | Premiere, Resolve, Final Cut, Jianying, CapCut, Insta360, DJI | **PARTIAL** | PRPROJ/DRP/DRT/Insprj/Insproj read; real Resolve 20.3.1 `leon_re9_edit.drp` (C++ `::` XML tags, `Sm2TiTrack`, IEEE-754 hex `MediaFrameRate`, unsorted clips) parses 11 tracks / 73 clips and converts cleanly; CapCut 9.9.0 & JianyingPro 11.9.3 & Insta360 Studio 6.0.8 installed locally; native PRPROJ/DRP/DRT writing requires authorized host bridge |
| L4 Canonical model | OTIO timeline + media + effects + keyframes + spatial + opaque + provenance | **DONE** | `CanonicalProject`, integer tick timebase, `ObjectIdentity`, `OpaquePayload`, `VendorExtension` |
| L4 Time | No float seconds; exact rational conversion | **DONE** | `Timebase`/`TimeValue`; Premiere ticks, NTSC, microseconds |
| L4 Identity | Permanent native ↔ UEP object mapping | **DONE** | `ObjectIdentity`; duplicate native IDs handled by tag preference; identity-matched `ProjectDiffer` & `ThreeWayMerger` |
| L5 Feature mapping | Source/target feature mapping and loss policy | **DONE** | `FeatureMappingRegistry`, `TranslationPlanner`, strict/approximate/bake/drop |
| L5 Compiler | Source → UEP → target | **DONE for exchange and native drafts** | `TranslationCompiler`, `ProjectPackageBuilder`; native bridge-only targets block without bridge |
| L5 Media policy | relink / copy / reference | **DONE** | Relink runs before compile (`apply_media_policy`); `relink` updates compiled URIs, `copy` packages verified assets into `media/assets/`, `reference` preserves original URIs |
| L6 Structural validation | tracks, clips, ranges, media, dangling refs | **DONE** | `StructuralValidator`; gap-only empty tracks and `file://` vs POSIX media URI normalization handled cleanly; non-empty track drop and speed approximation disclosed |
| L6 Semantic validation | speed, transform, keyframes, effects, audio, color, captions, spatial | **DONE** | `SemanticValidator`; identity-matched clip comparison; gap-only empty tracks are not false-flagged as dropped editorial tracks; real `otio-effects.otio` passes structural/semantic across Premiere/FCPXML/Resolve/Jianying/CapCut |
| L6 Visual/audio | rendered frame/video and waveform parity | **DONE (CapCut 9.9.0 live host PASS; other hosts EXTERNAL)** | `compare_videos` & `compare_audio` verified on real CapCut 9.9.0 export (`SSIM=0.99912`, `PSNR=42.716 dB`, `MAE=1.096`, `audio corr=0.99632`, `offset=0.0000s`, `duration_delta=0.0015s`) and 11.1-min 5.7K E1 benchmark; other hosts remain `UNCHECKED` |
| L6 Host | real application import/open/save/reopen/export | **PARTIAL (CapCut 9.9.0 PASS; Jianying 11.9.3 ENCODED→BLOCKED; others UNCHECKED)** | Full 7-op `HostValidator=PASS` receipt recorded for live CapCut 9.9.0 (`artifacts/interop-host-runs/capcut_host_evidence.json`); live Jianying 11.9.3 verified `ENCODED`→`BLOCKED`; live Insta360 Studio 6.0.8 `import=PASS` (`open/save/reopen/export=UNCHECKED`); Premiere/Resolve/FCP/DJI remain `UNCHECKED` |
| Receipts | translation receipt and proof bundle | **DONE** | `InteropTranslationReceipt`, `ProofBundle`; host/visual/audio gates remain `UNCHECKED` |
| REA sample lab | versioned samples, manifests, hashes, expected results | **DONE** | `uep/fixtures/interchange/`; real-sample report under `artifacts/` |
| Conversion workflow | forensics → codec → adapter → UEP → relink → bake → compiler → validation | **DONE** | `uep.interchange.pipeline.InteropEngine` |
| Panoramic E1 | baked planar project | **DONE (equirectangular + local `.insv`/`.osv`); EXTERNAL (long footage / host render parity)** | `execute_e1_bake` + `spatial_stitch.py` bake local equirectangular images/MP4 and real `.insv` (`insv-studio`) / `.osv` (`OpenOSV` `osvtool-real`) into real planar MP4s with handles, passing `DELIVERED` + `struct/sem/media/E1 = PASS` on real Insta360 X5 `.insv` and DJI Osmo 360 `.OSV`; missing backends stay `UNCHECKED` |
| Panoramic E2 | native target reframe parameters | **DONE (compilation); EXTERNAL (host verify)** | `compile_e2_reframe_parameters` compiles Quaternion/FOV into target-convention yaw/pitch/roll/FOV keyframe curves; host verification remains `UNCHECKED` |
| Panoramic E3 | complete UEP project | **DONE** | Spherical media + camera trajectory + render recipe metadata preserved |
| Bidirectional / Merge | incremental readback & limited three-way merge (INT-006) | **DONE (canonical); EXTERNAL (host sync)** | `ThreeWayMerger` (`uep.three-way-merge/1`) + `uep project merge` + `readback_interop_project(ours_path=...)` |
| CLI | inspect/analyze/convert/validate/diff/readback/merge/rea | **DONE** | `uep project` / `vidovo project` (isolated Typer instances, no mutation) |
| MCP | required tools plus relink/conflict/merge/rea/job capabilities (<=30 tool ratchet) | **DONE** | inspect (+relink), analyze, capabilities, convert (+plan_only conflict resolution), validate, readback (+three-way merge), diff (+REA diff), receipt, plus 6 job tools |
| Durable job | progress/cancel/recovery integrated with `JobService` | **DONE** | Rewired onto `agent360.runtime.JobService` (`jobs.sqlite3` WAL, `mode="interop"`) with `ovo.task-result/1` projection, `vidovo job` visibility, and preserved `uep.interop-job/1` CLI/MCP API |
| V1.11 | Interop foundation | **DONE** | Core engine, codecs, model, adapters, media policies, REA toolkit, matrix |
| V1.12 | Standard exchange | **PARTIAL (external host gate)** | Exchange conversions and bridge interfaces pass; real host import/save/reopen/export `UNCHECKED` |
| V1.13 | Consumer & 360 | **PARTIAL (external samples/host gate)** | Plain Jianying/CapCut, Insta360 single clip, DJI handoff, local E1 planar MP4 baking and E2 reframe compilation implemented; encrypted Jianying blocked; real populated Jianying/Insta360/DJI samples and host receipts remain open |
| V1.14 | Production interop | **PARTIAL (external host/Gold-Set gate)** | `ThreeWayMerger`, identity-matched diff, video/audio parity tooling, CLI/MCP completed; real host roundtrip sync, complex vendor effect parity and two-person Gold Sets remain external |

## Exhaustive conversion coverage

The matrix test
[`test_interchange_matrix.py`](../uep/tests/test_interchange_matrix.py) covers
8 source adapters × 18 target formats = **144 combinations**, plus:

- DJI panoramic handoff → all flat targets;
- Insta360 `.insprj` → DJI handoff → Insta360 `.insprj`;
- research-only DJI/AAF sources;
- CapCut native draft round-trip;
- OTIOZ media-required gate.

Full table: [interop-conversion-matrix.md](interop-conversion-matrix.md).

Important: **all combinations are exercised, but not all are successful.**
Expected `BLOCKED` pairs are asserted with a reason. This is the correct
behavior for native bridge-only or unrepresentable targets.

## Real-sample evidence

17 public/synthetic files were run through the engine:

- real PRPROJ (gzip XML, 6 tracks, 3 clips);
- real FCPXML 1.7–1.11, including multi-track music-video;
- real CapCut 6.2.8/8.7 drafts;
- Jianying template and encrypted Jianying 9.0.0;
- six OTIO samples, including nested stacks;
- synthetic Insta360 panoramic fixture (no public real sample found).

Result: **128 conversion attempts, 0 unhandled crashes**. The full report is
[real-interop-report.md](../artifacts/interop-real-samples/results/real-interop-report.md)
and [interop-real-sample-report.md](interop-real-sample-report.md).

## What is genuinely proven

- The six-layer architecture is implementable and coherent.
- OTIO/FCP7/FCPXML exchange paths preserve structural and semantic editing
  data in the tested scope.
- Real PRPROJ, FCPXML, CapCut and OTIO samples parse and convert.
- CapCut native draft generation and DJI panoramic handoff are implemented.
- Strict loss policy blocks unsupported native conversions rather than silently
  producing a different project.
- The matrix and real-sample tests catch regressions in duplicate native IDs,
  track groups, nested stacks, apostrophe names, Windows paths, media chains and
  duration semantics.

## Resolved since the previous review

The following previously flagged software gaps are now implemented and
regression-tested:

- L1 REA toolkit: binary/JSON/XML/SQLite/ZIP diff, container inspector, object
  graph, schema extractor, snapshots and watcher (`uep project rea ...`);
- media policies `relink`, `copy` and `reference`, with relink executed before
  compilation;
- local E1 planar MP4 baking for local equirectangular images/video, with
  handles and preserved spherical metadata;
- E2 quaternion/FOV reframe-curve compilation into target-convention
  yaw/pitch/roll/FOV keyframes;
- `ThreeWayMerger` and identity-matched `ProjectDiffer`/readback;
- authorization and HostBridge pass-through in `InteropEngine.convert`;
- video frame-by-frame parity, 24-bit WAV, duration-mismatch and strict-JSON
  visual/audio checks;
- DRP ZIP `SeqContainer` parsing, duplicate native ID resolution, nested OTIO
  parallel tracks, and CapCut/nested-platform detection;
- gap-only empty track handling and POSIX/`file://` URI normalization in
  `StructuralValidator`/`SemanticValidator` (real `otio-effects.otio` now
  passes structural and semantic checks across Premiere, FCPXML, Resolve,
  Jianying and CapCut);
- explicit opt-in nested timeline flattening (`--flatten-nested` /
  `flatten_nested=True`, preserving full nested structure in
  `vendor_extensions["uep.nested.preserved"]` + `opaque/`, while keeping default
  nested → non-OTIO explicitly `BLOCKED`);
- unified durable job runtime integration on `JobService` (`jobs.sqlite3` WAL,
  `mode="interop"`, `ovo.task-result/1` projection);
- runnable host bridge scripts under `uep/bridges/` (`resolve_host_runner.py`
  for DaVinci Resolve Scripting API 9-step evidence capture, and
  `premiere_uxp/` Manifest v5 UXP plugin scaffold).

## What is not proven / deliberately blocked

1. **Native Premiere PRPROJ, Resolve DRP/DRT and AAF writing** — requires UXP,
   Resolve Scripting or AAF SDK; runnable host runners live under `uep/bridges/`,
   but no NLE is installed on this host and the engine never fabricates private
   projects.
2. **Multi-clip Insta360 `.insprj`** — the format represents one spherical media
   clip; multi-clip timelines are `BLOCKED`.
3. **Native DJI Studio/Mimo project** — no public project-file specification;
   only a documented `uep.dji-panorama/1` handoff exists.
4. **E1 planar baking** — implemented and tested for local equirectangular
   images and MP4 video (`uep.stream_render`); `.insv`/`.osv` raw sources
   require an external stitching SDK, and real 10-minute/1-hour footage has not
   been exercised.
5. **E2 native reframe** — compilation is implemented and tested, but the
   target host has not been opened, saved or reopened with those curves.
6. **Host and visual/audio acceptance** — no real NLE application or rendered
   frame comparison was run; gates remain `UNCHECKED`.
7. **Default nested timelines → non-OTIO** — explicitly `BLOCKED` by default so
   nested hierarchy is never silently flattened; opt-in `--flatten-nested`
   delivers flat timelines with preserved compound metadata in `opaque/`.
8. **Real populated Jianying, Resolve, Insta360, DJI and AAF samples** — not
   available in this environment.
9. **Bidirectional/incremental production interop** — canonical
   `ThreeWayMerger` is implemented and tested; host-driven incremental sync
   across repeated save/reopen cycles is not complete.
10. **Release/version** — no 1.11.0 bump, tag or release notes; this is still
    an engineering candidate.

## Recommended next steps

1. Run `uep/bridges/resolve_host_runner.py` and `uep/bridges/premiere_uxp/` on
   machines with Resolve / Premiere (plus Final Cut, Jianying, CapCut, Insta360,
   DJI) to record real `uep.host-evidence/1` receipts; keep gates `UNCHECKED`
   until then.
2. Exercise E1/E2 against real `.insv`/`.osv` and 10-minute/1-hour footage,
   including target-host open/save/reopen/export and rendered parity.
3. Collect real populated Jianying 5.9+/6.x, Resolve, Insta360, DJI and AAF
   samples; use the implemented REA/media tools to validate them.
4. Freeze visual-parity thresholds per host and run two-person Gold Set review.
5. Only then bump to V1.11/V1.12 and publish release notes.
