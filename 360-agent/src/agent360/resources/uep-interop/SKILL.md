---
name: uep-interop
description: Headless Universal Editing Protocol (`uep`) NLE compiler, diff, and three-way merge tool for CapCut, Premiere Pro XML, DaVinci Resolve OTIO, Avid AAF, Insta360, and DJI projects. Use whenever an AI agent or video pipeline (FFmpeg, Remotion, Claude Code, Codex) needs to inspect, convert, diff, relink, or hand off editable timelines WITHOUT opening heavy desktop NLE apps.
---

# UEP — Headless Pandoc + Git for NLE Timelines (Pure-Rust Native Core)

`uep` (`ovo vidovo` / `vidovo mcp`) is the standalone, zero-Python pure-Rust deterministic engineering layer underneath Vidovo. You do **not** need a 360° camera, `uvx`, or a running copy of Premiere/Resolve/CapCut to compile and verify timelines.

## Primary AI-Native Timeline & NLE Interop Loop (`vidovo mcp` / `uep`)

| Goal | Pure-Rust CLI (`uep` / `ovo vidovo`) | Native MCP Tool (`vidovo mcp`) |
| --- | --- | --- |
| Retrieve NLE/timeline interop strategies | `ovo experience search "<goal>" --product vidovo` | `ovo_strategy_search` / `ovo_session_open` |
| Probe MP4 timing, FPS & A/V drift | `uep probe-mp4 --input clip.mp4` | `ovo_vidovo_probe_mp4` |
| Build reject-filtered & HFOV-bounded cut plan | `uep plan-cut --input plan.json` | `ovo_vidovo_plan_cut` |
| Compile to FCPXML 1.10 / Premiere XMEML / CapCut | `uep export-nle --input plan.json --format fcpxml\|premiere\|capcut --out proj` | `ovo_vidovo_export_nle` |
| Convert an existing timeline with explicit loss policies | `uep project convert ./source_project --target capcut --output ./capcut-draft --allow-bake --allow-partial` | `readback_interop_project` |
| Independent readback & reject-leak verification | `uep verify-nle --input proj --reject seg_bad` | `ovo_vidovo_verify_nle` |
| Export self-verifying `ovo.proof/1` bundle | `uep export-proof --input plan.json --out-dir ./proof` | `ovo_vidovo_media_op` (`op="export_proof"`) |

## Agent Workflow Pattern (Complementing Remotion / FFmpeg / Resolve MCP)

1. Build or rough-cut a timeline with your coding agent (FFmpeg, Remotion, or Vidovo).
2. Run `uep project convert ./source_project --target premiere --plan-only` to inspect explicit loss policies (`EXACT / APPROXIMATE / BAKED / DROPPED / BLOCKED`) before committing.
3. Compile to **CapCut draft** (verified 7/7 on CapCut 9.9.0 macOS), **Premiere FCP7 XML**, or **DaVinci Resolve OTIO** for human polish.
4. When a human editor tweaks cut points in the NLE, run `readback_interop_project` with `apply=False` first to inspect structural diffs and conflicts safely.

## Honest Boundaries

- Encrypted/protected projects return `BLOCKED`; never attempt decryption or access-control bypass.
- File-level conversion (`DELIVERED` / `PARTIAL`) and zero-crash translation do not replace real host-app verification (`NLE-001` stays `UNCHECKED` until verified in the target desktop app).


## AI-Native Strategy & Execution Loop (v4 Rust Core)

When orchestrating UEP timeline/NLE interop via `vidovo mcp` / `ovo mcp`, drive planning through `ovo_session_open` (host `expanded_queries` & `exclusions`) → `ovo_session_check` → `ovo_session_commit` (binding `strategy_ids` & `depends_on`) → `ovo_session_observe` so timeline or export constraint changes propagate deterministically to dependent nodes.
