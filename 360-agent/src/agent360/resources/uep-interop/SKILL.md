---
name: uep-interop
description: Headless Universal Editing Protocol (`uep`) NLE compiler, diff, and three-way merge tool for CapCut, Premiere Pro XML, DaVinci Resolve OTIO, Avid AAF, Insta360, and DJI projects. Use whenever an AI agent or video pipeline (FFmpeg, Remotion, Claude Code, Codex) needs to inspect, convert, diff, relink, or hand off editable timelines WITHOUT opening heavy desktop NLE apps.
---

# UEP — Headless Pandoc + Git for NLE Timelines

`uep` is the standalone, zero-AI-dependency deterministic engineering layer underneath Vidovo. You do **not** need a 360° camera or a running copy of Premiere/Resolve/CapCut to use it.

## Core Commands & MCP Tools

| Goal | CLI (`uvx uep ...`) | MCP Tool |
| --- | --- | --- |
| Fingerprint & inspect any NLE project | `uep project inspect PATH` | `inspect_project` |
| Convert between CapCut / Premiere / Resolve / OTIO | `uep project convert SRC --target capcut\|premiere\|resolve --output DIR` | `convert_project` |
| Preview loss/conflict policy before converting | `uep project convert SRC --target TARGET --plan-only` | `convert_project(plan_only=True)` |
| Structural diff (`git diff` for timelines) | `uep project diff A B` | `diff_projects` |
| Read back human NLE edits & three-way merge | `uep project readback SRC --target TARGET --input MODIFIED` | `readback_interop_project` |
| Validate translated project + Proof Bundle | `uep project validate SRC TARGET_PATH` | `validate_translation` |

## Agent Workflow Pattern (Complementing Remotion / FFmpeg / Resolve MCP)

1. Build or rough-cut a timeline with your coding agent (FFmpeg, Remotion, or Vidovo).
2. Run `convert_project(..., plan_only=True)` to inspect explicit loss policies (`EXACT / APPROXIMATE / BAKED / DROPPED / BLOCKED`) before committing.
3. Compile to **CapCut draft** (verified 7/7 on CapCut 9.9.0 macOS), **Premiere FCP7 XML**, or **DaVinci Resolve OTIO** for human polish.
4. When a human editor tweaks cut points in the NLE, run `readback_interop_project` with `apply=False` first to inspect structural diffs and conflicts safely.

## Honest Boundaries

- Encrypted/protected projects return `BLOCKED`; never attempt decryption or access-control bypass.
- File-level conversion (`DELIVERED` / `PARTIAL`) and zero-crash translation do not replace real host-app verification (`NLE-001` stays `UNCHECKED` until verified in the target desktop app).
