# Vidovo Craft & Cinematography Optimization Delivery (v1.19 → v1.21, P0–P2 Full Scope)

Baseline: `v1.14.0` + `v1.15–v1.18` (32 tickets).  
Date: `2026-12-16`.  
Source Synthesis: 18 public Bilibili 360° post-production & editing-craft tutorials transcribed locally (`artifacts/user-research/bilibili-360-guides-20261216/vidovo-optimization-synthesis-20261216.md`).

## Delivered Scope (9/9 Workstreams across P0, P1, P2)

### v1.19 — P0 核心观感与专业剪辑法则
| Item | Scope | Primary Files |
| --- | --- | --- |
| `P0-1` | Keyframe easing (`ease_in_out`, `cubic_bezier`, `ease_in`, `ease_out`, `hold`), static start/end stabilization anchors (`insert_hold_anchors`), `direction_lock` helmet/vehicle POV reference frame, and composition-offset-preserving follow | `uep/src/uep/spatial.py`, `360-agent/src/agent360/v2/recipes.py`, `360-agent/src/agent360/cinematography/phase_camera.py` |
| `P0-2` | Wide-angle (`HFOV > 90°`) human edge-distortion protection clamping horizontal offset near center & recommending Panini projection | `360-agent/src/agent360/cinematography/fov_optimizer.py` |
| `P0-3` | 0–100 IRE exposure/sharpness/shake frame quality gate, dead-pause & hesitation trimming wired into `compute_phase_aware_trim_window`, mixed intra-shot move splitting, and dedicated Empty-Shot (B-Roll) Pool in `discovery_v2` | `360-agent/src/agent360/understanding/shot_selection.py`, `director_v2/planner.py`, `discovery_v2.py` |
| `P0-4` | Aesthetic Critic professional editing-law checks & autonomous rework: `axis_crossing_180` (360° same-hemisphere re-pick or planar neutral B-Roll insertion), `jump_cut_30deg` (skipped in `stylized_contrast`), `wide_edge_face_distortion`, and `motion_direction_mismatch` | `360-agent/src/agent360/qa/aesthetic_critic.py` |
| `P0-5` | Rhythm formulas (`two_short_one_long`, `ramp_out_release`, `three_stage_silence_drop`, `polar_scale_contrast`), anti-monotony multi-act layout (`>=90s`), Cold Open, 5 audio-visual blocks, Visual Expansion, Walter Murch `MURCH_NARRATIVE_WEIGHTS`, and real FFmpeg Silence-Before-Drop + synthesized sub-bass drop audio renderer | `360-agent/src/agent360/director_v2/creative_director.py`, `global_optimizer.py`, `audio_renderer.py` |

### v1.20 — P1 360° 独占能力与专业工作流
| Item | Scope | Primary Files |
| --- | --- | --- |
| `P1-6` | Multi-projection family (`rectilinear`, `panini`, `fisheye` with continuous `distortion`, `stereographic`), piecewise `SpeedCurve` + native high-FPS slow-motion guard (`check_native_slowmo_support`), and multi-subframe spherical shutter motion blur in `render_stream_shot` | `uep/src/uep/reproject.py`, `uep/src/uep/stream_render.py` |
| `P1-7` | 360° single-audio multi-speaker auto-multicam shot-reverse-shot & listener reaction planner with locked continuous master audio | `360-agent/src/agent360/cinematography/dialogue_multicam.py` |
| `P1-8` | Parameterized 360° motion presets with non-destructive direction override (`override_preset_direction`); Insta360 `.lrv` + DJI `.lrf` companion proxy pairing & camera highlight marker extraction; `ColorDeliveryConfig` (`.cube` LUT intensity blend, macOS `Rec.709-A`, 10-bit Log passthrough) + NLE 2:1-to-16:9 black-bar & 1/4 proxy guards | `360-agent/src/agent360/cinematography/motion_presets.py`, `uep/src/uep/ingest.py`, `uep/src/uep/color.py` |

### v1.21 — P2 差异化探索
| Item | Scope | Primary Files |
| --- | --- | --- |
| `P2-9` | Reference film deconstruction (`vidovo learn-edit`, `edit-profiles`, `edit-profile`) extracting shot duration/energy curves and rhythm patterns into reusable local `EditRhythmProfile` applied via `apply_rhythm_profile_to_brief` | `360-agent/src/agent360/cinematography/learn_edit.py`, `360-agent/src/agent360/cli.py` |

## Honest Evidence Boundary
- All UEP and `360-agent` unit, FFmpeg audio/video rendering, PyAV cut deconstruction, and CLI tests run locally and deterministically.
- Real-footage blind MOS evaluation, NLE desktop host roundtrip on Resolve/Premiere, and physical 1-hour 8K stress tests remain pending external gates until recorded with real human reviewers and hardware.
