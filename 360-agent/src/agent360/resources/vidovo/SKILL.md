---
name: vidovo
description: Open-source 3D spatial cinematography engine and verifiable video CLI/MCP (`vidovo` + `uep`). Use when editing 360° footage (Insta360 `.insv`, DJI `.OSV`, GoPro `.360`, ERP), drone/action-cam clips, or mixed flat+360° reels with Claude Code, Codex, OpenClaw, or Cursor — without uploading raw footage or configuring nested LLM API keys.
---

# Vidovo — Spatial Cinematography Engine for AI Agents

Vidovo does **not** replace your reasoning. You (the host agent) are the director; Vidovo provides deterministic **3D spatial eyes**, **dirty-footage triage**, **virtual camera physics**, **immutable Take/Clip transactions**, and **fail-closed pixel/audio verification**.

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
