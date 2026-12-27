---
name: 360-editing
description: Analyze DJI OSV and Insta360 INSV footage with a local 360 Editing Agent. Use when the user asks to find highlights, choose viewpoints, plan camera motion, render clips, or create a highlight reel from 360 footage.
---

# OVO Lab · Vidovo (Pure-Rust 360° Editing & Hardware Render Core)

Use the pure-Rust `vidovo mcp` (`ovo vidovo`) tools instead of processing video frames yourself or invoking Python wrappers.

## Primary AI-Native Strategy & Hardware Media Loop (`vidovo mcp` / `ovo vidovo`)

1. **Retrieve Cinematography Strategies (`ovo_strategy_search` / `ovo_session_open`):** Pass `product: "vidovo"` with `structured_intent` or 3–6 `expanded_queries` + `exclusions` to recall situational 360° framing, antimeridian seam handling, horizon leveling, and checkpoint-recovery strategies.
2. **Plan, Commit & Execute (`ovo_session_check` → `ovo_session_commit` → `ovo_session_execute`):** Probe raw footage (`ovo_vidovo_probe_mp4`), build bounded cut plans (`ovo_vidovo_plan_cut`), project SO(3) camera poses (`ovo_vidovo_project`), execute VideoToolbox hardware 360°→1080p MP4 rendering (`ovo_vidovo_render_mp4` or `ovo_vidovo_media_op` `render_segmented` with SHA-256 resume), and verify NLE exports (`ovo_vidovo_export_nle` / `ovo_vidovo_verify_nle`).
3. **Dynamic Observation (`ovo_session_observe`):** Propagate mid-edit reject lists or aspect-ratio changes selectively without re-rendering unaffected locked segments.

## Workflow

1. Call `inspect_media` with the source directory. Confirm supported assets and missing companions.
2. For discovery-only requests, call `submit_discovery_job`. Read the Spatial Graph, Candidate Pool and Viewport Evidence; do not render all candidates. For an explicit automatic edit, call `submit_edit_job` with the task, event preferences, aspect ratio, individual clips, highlight reel and target duration. Return the `job_id` immediately for long jobs.
3. Poll `get_job` until status is `DELIVERED`, `PARTIAL`, `FAILED`, `CANCELLED`, `BLOCKED` or `INTERRUPTED`.
4. Read `highlight_reel`, `review`, brand pools and individual shot artifacts with `get_artifact`.
5. Use `review_candidates` only for explicit user selection or rejection. Do not re-render all candidates by default. For Spatial Graph projects, call `plan_shots`, then `review_shot_plans` for selection or targeted modifications, and call `render_selected_shots` only for selected plans.
6. If a render is incomplete, call `repair_shots` with no IDs to repair checkpoint failures, or with explicit selected shot IDs to force a targeted repair. A failed repair must preserve the previous delivery.
7. If a job is `INTERRUPTED`, call `check_job_recovery` first. It is read-only. Apply `recover_job` with `auto`, `resume`, `repair`, `blocked` or `wait` only after checking the source and project. Recovery is not quality or user acceptance.
8. Use `learn_camera_preference` only from at least two delivered, reviewed edit jobs. It proposes a camera action; saving a named local profile is a separate opt-in step. The current task's explicit camera instruction always wins.
9. Use `cancel_job` when the user asks to stop.
10. Set `output.include_uep=true` when the user requests an editable project. Read `uep_project`, `premiere_project`, `resolve_project` and `proof_bundle` with `get_artifact`.
11. For a modified exported timeline, call `readback_project` with `apply=false` first. Apply only when the report has no unmapped clips or conflicts. Do not claim arbitrary NLE round-trip support.
12. Call `reframe_shot` for a named shot after readback. Preserve the other shots and report the new render hash. Host verification remains `UNCHECKED` until the real NLE is tested.
13. Call `get_job(task_result=True)` when a family host needs the read-only `ovo.task-result/1` projection. It reports artifacts, blockers and next actions; it does not turn delivery into business acceptance.
14. For Direct revisions, call `revise_task` with `target_shot_id` and the current `base_version_id`; use `dry_run=true` before committing consequential changes. Use `lock=true` with a named `lock_owner` only when the user confirms a shot, and `unlock=true` only on an explicit unlock request. Semantic direction changes require `spatial_evidence`; missing evidence must remain blocked.

## Delivery contract

- Default outputs are independent MP4 clips, `highlight_reel.mp4`, `review.html` and JSON receipts. A professional NLE project is optional, not a prerequisite.
- Target duration is a constraint, not padding. If selected content is shorter, report the actual duration and reason.
- Candidate and tracking results remain unconfirmed until reviewed. `visual_change`, `sensor_motion`, `audio_peak` and color tracks are not semantic event labels. Graph inference is not human verification; insufficient evidence must remain UNKNOWN or abstain.
- Shot intents include Static, Follow, Reveal, Pan and Zoom. Semantic event ranking uses explicit local editorial evidence. Single-origin reframing uses rotation and field of view from the captured camera position. Road POV and reveal destinations need observed direction evidence; static events may remain static.
- Take revisions are immutable, timeline clips pin their Take revision, and user locks override automatic repair or global resequencing. Restoring an old version preserves other branches.
- Do not upload source footage. Cloud VLM requires explicit authorization and proxy-only evidence. If no VLM is configured, report `UNAVAILABLE` rather than inventing semantic judgments.
- Preserve original files and report missing IMU, calibration, sidecars, host verification and unsupported platforms explicitly.
- `task_result.status=partial_result` means artifacts exist but business acceptance is not recorded. It does not mean the artifact set is incomplete. `user_decision_required` stays false unless the task itself is waiting for a decision.
- A saved camera profile is a named local preference record, not a quality verdict or training data. It stays under `VIDOVO_HOME` / `~/.vidovo`; removal is explicit.

## Professional references

- [Follow Shot](references/follow-shot.md): preconditions, instructional tool scope, strategy and validation for tracked-subject shots.
- [Repair and Recovery](references/repair-and-recovery.md): checkpoint repair, forced shot repair and interrupted-job recovery boundaries.
- [Camera Profiles](references/camera-profiles.md): explicit preference learning, local storage, precedence and deletion.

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


## AI-Native Strategy & Execution Loop (v4 Rust Core)

When directing 360 editing via `vidovo mcp` / `ovo mcp`, let the Host AI reformulate creative constraints into `expanded_queries` + `exclusions` (`ovo_session_open` / `ovo_experience_catalog`), validate cut/framing plans with `ovo_session_check` → `ovo_session_commit` (`strategy_ids` + `depends_on`) and `ovo_vidovo_plan_cut` / `ovo_vidovo_project`, and propagate mid-edit constraint changes through `ovo_session_observe`.
