# Vidovo Project Interoperability Engine

**Status:** engineering implementation of the V1.11 Interop Foundation and the
V1.12 standard-exchange path. CapCut 9.9.0 has a minimal 24-frame (~1s)
live-host round-trip receipt; complex native projects, Jianying/Insta360
interactive round-trips and the remaining hosts stay `UNCHECKED` until evidence
is recorded. See the [readiness review](interop-readiness-review.md) for the
completed/partial/blocked traceability against the full architecture plan.

The engine is a six-layer subsystem inside `uep`. It reads, understands,
translates and validates editing projects. It is not a file-import button, and
it is not a format-specific pile of `if/else` statements.

## Why this is a separate engine

A project file is not a video. It contains identity, timeline structure, media
references, effects, keyframes, speed curves, audio, color, captions and — for
Vidovo — spatial camera trajectories. OTIO covers the timeline core but cannot
carry all of that. The engine therefore keeps:

- **OTIO** for the generic timeline;
- **UEP Core** for complete project semantics and spatial facts;
- **Vendor extensions** for native data that is not yet understood.

The canonical model is deliberately strict: unknown fields are an error, and
unknown native data is preserved as an opaque payload instead of being
silently discarded.

## Six layers

| Layer | Module | Responsibility |
| --- | --- | --- |
| L6 | `uep.interchange.validation`, `uep.interchange.receipts` | Structural, semantic, visual, audio and host gates; translation receipt; proof bundle |
| L5 | `uep.interchange.translation` | Feature mapping, loss policy, translation plan, target compiler, package builder |
| L4 | `uep.interchange.model` | Canonical project IR: timeline, media, effects, keyframes, spatial trajectory, provenance, identity |
| L3 | `uep.interchange.adapters` | Native and standard project adapters |
| L2 | `uep.interchange.codecs` | Plain, compression, official SDK, authorized local codec and host bridge providers |
| L1 | `uep.interchange.forensics` | File/container/encoding/compression/protection/version detection, fingerprints |

Decoding, parsing, understanding and translating are separate outcomes. A
successful decompression is not a parse, and a parsed timeline is not a host
verification.

## Time is integer ticks

The canonical model never uses floating-point seconds. Every value is an
integer tick count at a rational timebase:

- 24 fps → `Timebase(num=24)`;
- 29.97 fps → `Timebase(num=30000, den=1001)`;
- Premiere ticks → `Timebase(num=254016000000)`;
- Jianying microseconds → `Timebase(num=1_000_000)`;
- FCPXML rational frames → the frame rate encoded by the document.

Conversions are exact where possible. A non-aligned conversion raises when
`rounding="exact"` is requested, so long projects and high frame rates do not
accumulate a floating-point drift.

## Identity is not a name

`ObjectIdentity` maintains a permanent mapping between native object IDs and
UEP object IDs. Clips are never matched only by name or media path: renamed
clips, reused media and duplicate references would otherwise collapse into the
wrong object.

## Codec and authorization boundary

`ProjectCodecProvider` implementations:

- plain JSON/XML/SQLite;
- ZIP/GZIP/BZIP2/XZ with bounded extraction, path-traversal rejection and
  encrypted-member blocking;
- official vendor SDKs, only when actually installed;
- authorized local codecs, only through an explicit `Authorization` record;
- host bridges for Premiere UXP or Resolve scripting.

The engine does **not** provide decryption, key extraction, licence bypass or
DRM circumvention. An encrypted or protected payload returns `BLOCKED` and
directs the user to an official SDK, an authorized local codec, or an
interchange export from the source application.

## Adapter support matrix

| Application | Native read | Native write | Verified exchange formats | Status |
| --- | --- | --- | --- | --- |
| OpenTimelineIO | yes | yes | `otio_json`, `otioz` | AVAILABLE |
| Final Cut Pro 7 XML | yes | yes | `fcp7_xml` | AVAILABLE |
| Final Cut Pro FCPXML | yes | yes | `fcpxml` | AVAILABLE |
| AAF | via `pyaaf2` if installed | no | read-only | EXPERIMENTAL / UNAVAILABLE |
| Adobe Premiere Pro | PRPROJ read-only, experimental | via authorized UXP bridge only | FCP7 XML, FCPXML, OTIO | EXPERIMENTAL |
| DaVinci Resolve | DRT/DRP read-only, experimental | via Resolve scripting bridge only | OTIO, FCPXML, FCP7 XML | EXPERIMENTAL |
| Jianying | plain draft JSON | native draft generation, unverified | FCP7 XML, FCPXML, OTIO | EXPERIMENTAL |
| CapCut | plain draft JSON, independent matrix | native draft generation, unverified | FCP7 XML, FCPXML, OTIO | EXPERIMENTAL |
| Insta360 | `.insprj` read; `.insproj` research | `.insprj` experimental | OTIO, FCP7 XML, FCPXML | EXPERIMENTAL |
| DJI Mimo / Studio | `uep.dji-panorama/1` handoff | handoff only | — | EXPERIMENTAL (native host UNCHECKED) |

A generated project is not a host verification. No adapter claims editorial
acceptance. The complete source × target status table is in
[Interop conversion matrix](interop-conversion-matrix.md).

## Feature mapping and loss policy

Every feature is named once in `FeatureMappingRegistry` and mapped to one of:

`EXACT`, `APPROXIMATED`, `BAKED`, `PRESERVED_OPAQUE`, `DROPPED`, `BLOCKED`,
`UNKNOWN`.

The default is **strict**:

- exact and preserved-opaque mappings are allowed;
- approximated mappings require `--allow-approximate`;
- baked mappings (for example panoramic camera → flat reframe) require
  `--allow-bake`;
- dropped mappings require `--allow-drop`;
- blocked mappings always stop the conversion.

Strict mode never silently changes speed, frame rate, media or effects.

## Validation gates

`InteropTranslationReceipt` records:

- `media_relink`;
- `structural_validation`;
- `semantic_validation`;
- `host_validation`;
- `visual_parity`;
- `audio_parity`.

`UNCHECKED` is a first-class value. A package with no host receipt or no
rendered frame comparison remains `PARTIAL`/`UNCHECKED`; it is never reported
as a pass.

`ProofBundle` hashes the project, receipt, proof bundle, media relink report
and opaque sidecars.

## CLI

```bash
# L1 forensics
uep project inspect ./project.draft

# L4 canonical analysis
uep project analyze ./project.draft --output ./canonical.json

# Capability and feature matrix
uep project adapters
uep project capabilities premiere
uep project matrix
uep project codecs

# L5 translation
uep project convert ./source_project \
  --target premiere \
  --format fcp7_xml \
  --output ./translated \
  --allow-approximate

# L6 validation
uep project validate ./source_project ./translated/project.xml \
  --application fcp7-xml \
  --host-evidence ./host-receipt.json

# Durable conversion job (vidovo/360agent CLI)
vidovo project job submit ./source_project \
  --target premiere \
  --output ./translated \
  --options-json ./options.json --wait
vidovo project job status JOB_ID --task-result
vidovo project job cancel JOB_ID
vidovo project job recover JOB_ID --action auto

# Diff and readback
uep project diff ./source_project ./translated_project
uep project readback ./source_project --target premiere --input ./modified.xml
```

The same command group is registered as `vidovo project` and `360agent project`.

## MCP tools

The 360-agent server exposes:

- `inspect_project`
- `analyze_project`
- `get_project_capabilities`
- `convert_project`
- `validate_translation`
- `readback_interop_project`
- `diff_projects`
- `get_translation_receipt`
- `submit_project_conversion`
- `get_project_conversion`
- `cancel_project_conversion`
- `recover_project_conversion`
- `list_project_conversions`
- `get_project_conversion_receipt`

Conversion is a long-running task. `submit_project_conversion` persists a
durable interop job manifest atomically, records a runner PID/start marker,
supports cancellation and interrupted-job recovery, and writes result/receipt
artifacts. The in-process engine is synchronous; the job layer supplies the
durable progress/cancel/recovery boundary.

## Evidence levels

Every reverse-engineering conclusion carries:

- `CONFIRMED` — multiple independent samples and real host verification;
- `OBSERVED` — observed in a real sample;
- `INFERRED` — inferred from field relationships;
- `UNKNOWN` — not established.

Synthetic fixtures are `OBSERVED` at best. They are not real-quality claims.

## Current evidence and external gates

Implemented and covered by synthetic and real-sample tests:

- forensics, bounded codecs, canonical model, OTIO/FCP7/FCPXML bridges;
- PRPROJ/DRT/DRP/Jianying/CapCut/Insta360 read paths;
- feature mapping, strict loss policy, package builder;
- structural, semantic, visual and audio validators;
- durable interop job submit/status/cancel/recover;
- CLI, MCP and 360-agent workflows.

A public real-project run (17 files, 16 analyzed, 128 conversion attempts, no
crashes) is recorded
in [Real-project interoperability sample run](interop-real-sample-report.md).
It confirms real PRPROJ, FCPXML 1.7–1.11, CapCut 8.7, Jianying template and
encrypted Jianying, and OTIO nested timelines. Effects-only track loss and
nested non-OTIO targets are explicitly reported as `PARTIAL`/`BLOCKED`, not
hidden as passes.

Still external:

- real Premiere, Resolve, Final Cut, Jianying, CapCut, Insta360 and DJI host
  receipts;
- two-person Gold Sets and editorial acceptance;
- real 10-minute/1-hour footage;
- commercial licensing review for FFmpeg/INSV Studio and vendor SDKs;
- visual-parity thresholds frozen per host.

## Roadmap

- **V1.11 Interop Foundation** — implemented in this repository.
- **V1.12 Standard Exchange** — implemented for OTIO/FCP7/FCPXML; AAF is
  available only when `pyaaf2` is installed.
- **V1.13 Consumer & 360 Interop** — Jianying/CapCut/Insta360 read paths are
  implemented; native write remains experimental and host-unverified. DJI has
  no public project-file specification, so the engine implements a documented
  `uep.dji-panorama/1` media + spatial metadata handoff rather than claiming a
  native DJI project.
- **V1.14 Production Interop** — bidirectional edits, incremental readback,
  complex effect mapping and real host acceptance remain open.
