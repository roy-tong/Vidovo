---
name: 360-editing
description: Analyze DJI OSV and Insta360 INSV footage with a local 360 Editing Agent. Use when the user asks to find highlights, choose viewpoints, plan camera motion, render clips, or create a highlight reel from 360 footage.
---

# OVO Lab · Vidovo

Use the local Vidovo MCP tools instead of processing video frames yourself. The runtime performs media parsing, spherical analysis, tracking, camera planning, rendering and validation.

## Workflow

1. Call `inspect_media` with the source directory. Confirm supported assets and missing companions.
2. For discovery-only requests, call `submit_discovery_job`. Read the Spatial Graph, Candidate Pool and Viewport Evidence; do not render all candidates. For an explicit automatic edit, call `submit_edit_job` with the task, event preferences, aspect ratio, individual clips, highlight reel and target duration. Return the `job_id` immediately for long jobs.
3. Poll `get_job` until status is `DELIVERED`, `PARTIAL`, `FAILED`, `CANCELLED` or `BLOCKED`.
4. Read `highlight_reel`, `review`, brand pools and individual shot artifacts with `get_artifact`.
5. Use `review_candidates` only for explicit user selection or rejection. Do not re-render all candidates by default. For Spatial Graph projects, call `plan_shots`, then `review_shot_plans` for selection or targeted modifications, and call `render_selected_shots` only for selected plans.
6. Use `cancel_job` when the user asks to stop.
7. Set `output.include_uep=true` when the user requests an editable project. Read `uep_project`, `premiere_project`, `resolve_project` and `proof_bundle` with `get_artifact`.
8. For a modified exported timeline, call `readback_project` with `apply=false` first. Apply only when the report has no unmapped clips or conflicts. Do not claim arbitrary NLE round-trip support.
9. Call `reframe_shot` for a named shot after readback. Preserve the other shots and report the new render hash. Host verification remains `UNCHECKED` until the real NLE is tested.

## Delivery contract

- Default outputs are independent MP4 clips, `highlight_reel.mp4`, `review.html` and JSON receipts. A professional NLE project is optional, not a prerequisite.
- Target duration is a constraint, not padding. If selected content is shorter, report the actual duration and reason.
- Candidate and tracking results remain unconfirmed until reviewed. `visual_change`, `sensor_motion`, `audio_peak` and color tracks are not semantic event labels. Graph inference is not human verification; insufficient evidence must remain UNKNOWN or abstain.
- Current shot intents are Static, Follow and Reveal only. Do not promise Lead or Sweep.
- Do not upload source footage. Cloud VLM requires explicit authorization and proxy-only evidence. If no VLM is configured, report `UNAVAILABLE` rather than inventing semantic judgments.
- Preserve original files and report missing IMU, calibration, sidecars, host verification and unsupported platforms explicitly.

## Professional references

- [Follow Shot](references/follow-shot.md): preconditions, instructional tool scope, strategy and validation for tracked-subject shots.

## Example

User: "Find all highlights in ~/Movies/SkiTrip and make a three-minute reel."

```json
{
  "source_directory": "~/Movies/SkiTrip",
  "task": "Find all worthwhile highlights, choose natural viewpoints and follow motion",
  "preferences": {
    "events": "jump,turn,interaction,landscape",
    "camera_style": "cinematic"
  },
  "output": {
    "aspect_ratio": "16:9",
    "individual_clips": true,
    "highlight_reel": true,
    "target_duration_seconds": 180,
    "format": "mp4",
    "include_uep": false
  }
}
```

Call `submit_edit_job`, then `get_job`, then read `highlight_reel` and `review`.
