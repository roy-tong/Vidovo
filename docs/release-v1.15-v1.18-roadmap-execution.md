# Vidovo Full-Stack Optimization Delivery (v1.15 → v1.18, 32 Tickets)

Baseline: `v1.14.0` (`e15474b`).
Date: `2026-12-16`.

## Positioning Alignment
- Updated root `README.md` hero positioning so **Vidovo** leads as an **AI-Native Spatial Cinematography & Editing Agent**, with `UEP` positioned underneath as its deterministic engineering foundation.

## Milestone Summary (All 32 Tickets Implemented & Verified)

### v1.15 — 事实修复与质量可信 (8/8)
| Ticket | Scope | Primary Files |
| --- | --- | --- |
| `FIX-001` | Removed fixed 1/3 flat vs 2/3 spatial duration split; global candidate quality allocates duration | `360-agent/src/agent360/mixed_pipeline.py` |
| `FIX-002` | Removed hardcoded 82/78/84 scores & engine-based role assignments; preserved real engine evidence & provenance | `360-agent/src/agent360/mixed_pipeline.py`, `v2/contracts.py`, `highlight/spatial_v2.py`, `planar/engine.py` |
| `FIX-003` | Plan-First, Render-Selected-Only mixed pipeline; zero rendering of unselected shots and zero tail appending | `360-agent/src/agent360/mixed_pipeline.py` |
| `FIX-004` | Removed fake `0.85` composition fallback when subject evidence is missing; reports unverified state | `360-agent/src/agent360/highlight/quality_metrics.py` |
| `FIX-005` | True rectangular pinhole frustum projection (`16:9` / `9:16` / `1:1`), roll awareness, edge coverage, and SLERP interpolation across sparse keyframes | `360-agent/src/agent360/highlight/quality_metrics.py` |
| `FIX-006` | Separated `dynamic_intensity_score` from 6-dimension `six_dimension_highlight_value` so calm scenic/emotional/dialogue highlights are not undervalued | `360-agent/src/agent360/highlight/quality_metrics.py` |
| `FIX-007` | Replaced naive midpoint trimming with `compute_phase_aware_trim_window` preserving real event climaxes | `360-agent/src/agent360/director_v2/planner.py` |
| `EVAL-001` | Enhanced Gold Set inter-rater agreement (omissions, boundary delta ms, matched-only vs overall kappa) + 5-arm comparative guard, 6-factor causal attribution & North-Star KPI harness | `360-agent/src/agent360/eval_v2/gold_set.py`, `eval_v2/pilot_eval.py` |

### v1.16 — AI 视频理解与高光 (8/8)
| Ticket | Scope | Primary Files |
| --- | --- | --- |
| `AI-001` | Pluggable `DetectorRegistry` (`MultiRegionSaliencyDetector` w/ 24-dim embeddings + optional OpenCV HOG & YOLO adapters) wired into `SharedPerceptionBundle` | `360-agent/src/agent360/understanding/detectors.py`, `v2/perception.py` |
| `AI-002` | Cross-time, ±180° spherical seam-invariant, occlusion Re-ID & cross-asset subject association | `360-agent/src/agent360/understanding/tracker.py` |
| `AI-003` | Pluggable ASR (`FasterWhisper`, `WhisperCLI`, honest `LocalVADActivityProvider`), spectral audio event classification & searchable audio index | `360-agent/src/agent360/understanding/audio_intel.py`, `v2/perception.py` |
| `AI-004` | Evidence-backed `VLMEventAnalyzer` (L3–L4) enforcing `CloudConsent` & `ModelCallBudget` with honest local multimodal fallback | `360-agent/src/agent360/understanding/vlm_events.py` |
| `AI-005` | 8-direction full-sphere ERP scan + budgeted `MultiViewActiveExplorer` reducing off-axis blind spots | `360-agent/src/agent360/understanding/active_multiview.py` |
| `AI-006` | Motion/audio-driven event phase & key-action recognition (`setup → build_up → peak → outcome → reaction → tail`) | `360-agent/src/agent360/understanding/event_phases.py` |
| `AI-007` | Natural-language dynamic 6-dimension highlight value policy & intent-differentiated ranker | `360-agent/src/agent360/understanding/value_ranker.py` |
| `AI-008` | SQLite SHA-256 persistent `SemanticIndexStore` reusing prior understanding & enabling multimodal search | `360-agent/src/agent360/understanding/semantic_index.py` |

### v1.17 — AI 摄影与导演 (8/8)
| Ticket | Scope | Primary Files |
| --- | --- | --- |
| `CAM-001` | Multi-expression cinematography proposals (`environmental`, `action`, `immersive_pov`, `landscape_reveal`, `reaction`) with explicit single-optical-center physics boundary | `360-agent/src/agent360/cinematography/multi_angle.py` |
| `CAM-002` | Joint dynamic FOV, rectangular frustum coverage & latitude-aware ERP sampling optimizer | `360-agent/src/agent360/cinematography/fov_optimizer.py` |
| `CAM-003` | Event-phase-synchronized quaternion + FOV trajectory controller with angular-speed bounds & seam continuity | `360-agent/src/agent360/cinematography/phase_camera.py` |
| `CAM-004` | Multi-proposal → preview → independent geometric/aesthetic critic selector | `360-agent/src/agent360/cinematography/candidate_selector.py` |
| `DIR-001` | Dynamic causal `CreativeBrief` planner (with pluggable LLM provider hook) replacing single fixed templates | `360-agent/src/agent360/director_v2/creative_director.py` |
| `DIR-002` | Cross-asset global sequence optimizer (beam search + 2-opt refinement) honoring budget, continuity & deduplication | `360-agent/src/agent360/director_v2/global_optimizer.py` |
| `DIR-003` | Real FFmpeg J/L-cut crossfades, music-bed volume ducking & beat-snapped cut timing | `360-agent/src/agent360/director_v2/audio_renderer.py` |
| `DIR-004` | Cut-level 8-defect Aesthetic Critic & bounded autonomous rework loop with quality-gain stop criteria | `360-agent/src/agent360/qa/aesthetic_critic.py` |

### v1.18 — Agent 体验与自主交付 (8/8)
| Ticket | Scope | Primary Files |
| --- | --- | --- |
| `AG-001` | Unified semantic `revise_task` engine & MCP tool (included in default 12-tool task profile) | `360-agent/src/agent360/revision_engine.py`, `mcp_server.py` |
| `AG-002` | Persistent per-job `TaskVersionStore` supporting multi-turn revisions, undo, redo, restore & structured diffs | `360-agent/src/agent360/task_versions.py` |
| `AG-003` | Standalone Discovery 2.0 (7 capabilities: hidden moments, best viewpoints, subject stories, scene discovery, alternatives, visual search, smart collections) | `360-agent/src/agent360/discovery_v2.py` |
| `AG-004` | 7-domain `PersonalCreativeMemoryStore` strictly separating objective quality, long-term memory & task overrides (unselected ≠ dislike) | `360-agent/src/agent360/creative_memory.py` |
| `AG-005` | Four-mode workflow contract (`Delegate`/`Discover`/`Direct`/`Export`), proposal comparison store & live HTTP routes | `360-agent/src/agent360/comparison_review.py`, `web_app.py` |
| `AG-006` | Fast low-res proxy preview renderer & real `IncrementalRenderDAG` execution reusing unchanged renders | `360-agent/src/agent360/fast_preview.py` |
| `AG-007` | 10-minute & 1-hour segmented long-video benchmark + checkpoint/resume harness | `360-agent/src/agent360/eval_v2/long_video_bench.py` |
| `AG-008` | Multi-turn natural-language task suite validating first delivery, revision, undo/restore, Discovery 2.0 & memory isolation | `360-agent/src/agent360/eval_v2/e2e_nl_tasks.py` |

## Honest Evidence Boundary
- All unit, integration, FFmpeg audio/preview, mixed-pipeline, web API, and multi-turn NL tests run locally and deterministically.
- External gates remain pending until real human/hardware sessions are recorded: two-person blind real-footage Gold Set ratings, blind human MOS / competitor win-rates, live Premiere/Resolve desktop hosts, and physical 1-hour raw footage throughput.
