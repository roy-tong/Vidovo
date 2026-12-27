---
name: vidovo
description: Open-source 3D spatial cinematography engine and verifiable video CLI/MCP (`vidovo` + `uep`). Use when editing 360° footage (Insta360 `.insv`, DJI `.OSV`, GoPro `.360`, ERP), drone/action-cam clips, or mixed flat+360° reels with Claude Code, Codex, OpenClaw, or Cursor — without uploading raw footage or configuring nested LLM API keys.
---

# Vidovo — Spatial Cinematography Engine for AI Agents (Pure-Rust Native Core)

Vidovo does **not** replace your reasoning. You (the host agent) are the director; Vidovo's pure-Rust native binary (`ovo vidovo` / `vidovo` / `uep` / `360agent`) and `vidovo mcp` server provide deterministic **3D spatial geometry (SO(3) SLERP)**, **AVFoundation/VideoToolbox hardware MP4 decode/encode**, **segmented SHA-256 checkpoint resume**, and **multi-host NLE export & independent readback verification** (zero Python / zero external `ffmpeg` required).

## Primary AI-Native Cinematography & Typed Execution Loop (`vidovo mcp` / `ovo vidovo`)

1. **Situational Framing Strategy Retrieval:** Reformulate creative framing goals, motion constraints, and rejected segments into `structured_intent` or 3–6 `expanded_queries` (**`ovo_strategy_search`** with `product: "vidovo"` / `ovo_session_open` / `ovo_experience_catalog`).
2. **Bind Real Tools & Execute Typed DAG (`ovo_session_check` → `ovo_session_commit` → `ovo_session_execute`):** Connect via `vidovo-mcp` (or `vidovo mcp`, exposing ≤ 12 compact default tools) and bind every executable `ActionNode` to an exact registered `tool` ID (`vidovo.probe_mp4`, `vidovo.plan_cut`, `vidovo.render_mp4`, `vidovo.export_nle`, `vidovo.verify_nle`) plus `expected_outputs` for SHA-256 disk verification, or call `ovo_vidovo_media_op` directly (`probe_mp4`, `render_mp4`, `render_segmented`, `export_nle`, `verify_nle`, `export_proof`). Classify editorial direction choices explicitly as `execution_kind: "host_step"` or `"human_step"`.
3. **Selective Revision & Lesson Ingestion (`ovo_session_observe` / `ovo_experience_manage`):** When new rejected clips or camera constraints arrive, invalidate only impacted segments while preserving verified shots. Ingest cinematography lessons in natural language via `ovo_experience_manage(op="ingest")`.

## Recommended Agent-Native Workflow (Zero Nested LLM Key)

1. **Triage raw footage first** (`triage_footage` / `vidovo triage SOURCE`):
   - Grades clips `A / B / C / REJECT`, isolates black/flicker/blur/overexposure/clipping defects and perceptual-hash duplicate NGs before spending time or compute.
2. **Inspect spatial reality directly with your own eyes** (`peek_spatial_view` / `vidovo peek VIDEO --out DIR`):
   - Auto-levels tilted 360° camera mounts (0°–180° sky/ground spherical dipole leveling) and renders a labeled 6-direction contact sheet (`front / right / back / left / up / down` with yaw/pitch coordinates).
   - Read `peek_contact_sheet.jpg` directly to confirm exact subject and road/scenery directions instead of guessing labels.
3. **Inspect physical telemetry** (`vidovo telemetry SOURCE`):
   - Extracts DJI `.SRT` drone altitude/speed/GPS/gimbal logs, EXIF focal/exposure data, and deterministic golden-hour/blue-hour lighting windows.
4. **Plan, render, or patch surgically** (`submit_edit_job`, `apply_shot_patch` / `vidovo patch`, `vidovo dual-aspect`):
   - Always pass `dry_run=true` first on `apply_shot_patch` to verify only the intended `target_shot_id` changes and sibling shots stay untouched (identical SHA-256).
   - Use `lock=true` once the user approves a shot so later edits or automatic reworks never silently alter it.
   - Use `vidovo dual-aspect` to output independent geometry-solved `16:9` and `9:16` cuts from the same spatial source.
5. **Verify before delivering** (`critique_film_quality`, `vidovo qc`, `extract_cover_frames`, `export_subtitles`):
   - Severe horizon tilt (>= 15°), black/corrupt frames, or lost subjects are hard-vetoed (`FAIL`). Fix via `apply_shot_patch` + `repair_shots` until clean.
   - Optionally export `.srt` subtitles, Top-3 cover JPEGs, and editable CapCut / Premiere XML / DaVinci Resolve OTIO projects via UEP.

## Honest Boundaries

- Never upload original footage; all spatial projection, triage, audio cleaning, and rendering run locally.
- Never label an unverified direction as `"Road POV"` unless observed in `peek_spatial_view` or explicit spatial evidence.
- A generated MP4 or NLE project is a technical artifact, not human editorial acceptance or proprietary host certification.


## AI-Native Strategy & Execution Loop (v4 Rust Core)

When planning multi-shot edits or spatial reframing workflows via `ovo` CLI or MCP (`vidovo mcp` / `ovo mcp`):

1. **Host Intent & Constraints:** Extract creative goals, rejected segments, HFOV/framing limits, and prohibitions into `facts`, 3–6 `expanded_queries`, and authoritative `exclusions`; open a decision session with `ovo_session_open` (or inspect `ovo_experience_catalog`).
2. **Deterministic Geometry & Plan Gates:** Check and commit plans via `ovo_session_check` → `ovo_session_commit` (linking `strategy_ids` and `depends_on`), using `ovo_vidovo_plan_cut` and `ovo_vidovo_project` for reject-list enforcement and SO(3)/HFOV validation before rendering.
3. **Selective Revision:** When new reject clips, camera constraints, or user overrides arrive, invoke `ovo_session_observe` to invalidate only impacted segments while preserving validated shots.
