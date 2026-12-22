# uep — Headless Pandoc + Git for NLE Timelines

**Universal Editing Protocol (`uep`)** is an open-source, zero-AI-dependency deterministic compiler for video timelines, spatial camera metadata, and cross-NLE interoperability.

You do **not** need a 360° camera or a running desktop copy of Premiere Pro, DaVinci Resolve, or CapCut to use `uep`. Pair it with **Claude Code, Codex, OpenClaw, Remotion, or FFmpeg** to compile agent-generated edits into real editable NLE projects, inspect structural diffs, or merge human edits back safely.

```bash
pip install uep
# or zero-install via uvx:
uvx uep --help
```

## Why `uep`?

| Capability | Typical FFmpeg / Video Skills | Live Desktop NLE MCPs (Resolve / Premiere) | `uep` (Headless Compiler) |
| --- | --- | --- | --- |
| Runs offline & headless (CI / laptop / server) | Yes | No (requires open desktop app / Studio license) | **Yes** |
| CapCut / Jianying draft support | No | No | **Yes (7/7 verified on CapCut 9.9.0 macOS)** |
| Cross-NLE conversion (`CapCut / Premiere / Resolve / OTIO / AAF`) | One-way simple XML | Single vendor only | **128/128 zero-crash multi-NLE conversions** |
| Structural timeline diff & 3-way merge | No | No | **`uep project diff` + `ThreeWayMerger`** |
| Explicit loss policy & Proof Bundle | No | No | **`EXACT / APPROXIMATE / BAKED / DROPPED / BLOCKED`** |

## Common Workflows (CLI & Coding Agent Recipes)

```bash
# 1. Fingerprint and inspect any NLE project
uep project inspect ./project.draft
uep project analyze ./project.draft --output ./canonical.json

# 2. Preview loss/conflict policy before converting (fail-closed)
uep project convert ./source_project --target premiere --plan-only

# 3. Compile to CapCut draft, Premiere FCP7 XML, or DaVinci Resolve OTIO
uep project convert ./source_project --target capcut --output ./capcut-draft --allow-bake --allow-partial
uep project convert ./source_project --target premiere --format fcp7_xml --output ./premiere-out --allow-approximate
uep project convert ./source_project --target resolve --output ./resolve-out

# 4. Structural timeline diff ("git diff" for video projects) & host readback
uep project diff ./v1_project ./v2_project
uep project readback ./source_project --target premiere --input ./human_edited.xml

# 5. Validate translated project & generate a Proof Bundle
uep project validate ./source_project ./premiere-out/project.xml --application fcp7-xml
```

## Physical Telemetry & Spatial Foundations

- **360° Spherical Geometry (`uep.spatial`, `uep.reproject`, `uep.horizon`)**: quaternion virtual cameras, IMU horizon leveling, **0°–180° global spherical visual horizon leveling**, and streaming reprojection.
- **Drone & Camera Telemetry (`uep.sensors`)**: Insta360/DJI IMU, **DJI `.SRT` drone flight logs** (altitude, speed, GPS, gimbal pitch/yaw, exposure), and deterministic solar elevation (`golden_hour / blue_hour`) metadata.

## Honest Boundaries

Encrypted or protected projects return `BLOCKED`; `uep` never decrypts, extracts keys, or bypasses access controls. File-level conversion and zero-crash translation do not replace real desktop host verification (`NLE-001` for Premiere/Resolve stays `UNCHECKED` until verified on the target host). See [`docs/project-interop-engine.md`](../docs/project-interop-engine.md), [`uep/specs/interchange/`](specs/interchange/), and [`uep/fixtures/interchange/`](fixtures/interchange/).

- Source and architecture: https://github.com/roy-tong/Vidovo
- License: MIT
