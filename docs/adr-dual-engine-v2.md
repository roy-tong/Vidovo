# Vidovo Dual-Engine Architecture Decision Records (V2.0)

**Status:** Implemented (R0–R7 engineering modules & tests complete; external real-footage Gold Sets, 10min/1h long-footage, GPU comparison, Windows NLE host verification, and competitor blind evaluation remain explicitly `UNCHECKED` external gates).

## Ten Architecture Decision Records (ADR-01 ~ ADR-10)

1. **ADR-01 — Asset projection is a persisted fact, never a runtime aspect-ratio guess.**
   Implemented via `uep.projection.ProjectionDescriptorV2` (`uep.projection-descriptor/2`) with L0–L4 evidence fusion, explicit conflict detection (`CONFLICTED`), auditable human overrides, single authoritative storage linked by `Asset.projection_ref`, and strict 4-state UEP Validator rules (`PASS | FAIL | UNCHECKED | NOT_APPLICABLE`).
2. **ADR-02 — Spatial and Planar own completely independent cinematography, highlight, framing, and motion decision systems.**
   Implemented via `agent360.highlight` / `agent360.highlight.spatial_v2` (Spatial Intelligence) and `agent360.planar` (Planar Intelligence P1–P6), enforced by AST import guards in `360-agent/tests/test_dual_engine_v2.py`.
3. **ADR-03 — Share media and perception infrastructure, never share cinematography policies.**
   Shared proxy sampling, audio cue extraction, subject detection/identity matching, pluggable ASR/OCR interfaces, and C0–C6 layered cache live in `agent360.v2.perception` and `agent360.v2.cache`.
4. **ADR-04 — Event, Highlight, Shot, and Sequence are modeled independently.**
   Modeled by `EventDescriptorV2`, `HighlightDescriptorV2`, `CandidateShotV2`, and `DirectorSequencePlanV2`.
5. **ADR-05 — Event Value, Shot Quality, and Sequence Value are scored independently.**
   Modeled by `EventValueScore`, `ShotQualityScore`, and `SequenceValueScore`; technical defects never zero out Event Value, and pretty framing never fabricates Event Value.
6. **ADR-06 — Planar editing respects native cinematography; Spatial editing actively creates virtual viewing angles.**
   Planar P3/P4 defaults to `ORIGINAL_FRAMING` / `PRESERVE` and enforces all five anti-over-editing prohibitions; Spatial L3/L4 actively explores the six-type viewpoint candidate pool and dynamic HFOV/VFOV.
7. **ADR-07 — Mixed editing sequences by narrative role and calibrated value, never by asset projection type.**
   `agent360.director_v2.planner.plan_director_sequence` replaces hardcoded `flat -> spatial -> flat` ordering with 12-role narrative optimization, cross-engine score calibration, and `CrossAssetEventGraph` deduplication.
8. **ADR-08 — UEP remains an independent engineering layer with zero dependency on Agent logic.**
   `uep` owns `Asset`, `ProjectionDescriptorV2`, `PlanarTransformGraph`, `MediaClock`, `VirtualCamera`, `RenderRecipe`, OTIO timelines, and validators; static AST tests forbid any `agent360` import inside `uep/`.
9. **ADR-09 — Prefer local targeted repair and incremental rendering over full-pipeline reruns.**
   Implemented by `agent360.qa.repair.TargetedRepairController` (bounded max 2 rounds + single-shot user feedback) and `agent360.qa.incremental.IncrementalRenderDAG`.
10. **ADR-10 — Never claim quality or editorial acceptance without real evidence and gates.**
    `DELIVERED`, `TECHNICALLY_VALIDATED`, and `ACCEPTED` are strictly separated in `DualEngineProofBundleV2`; `eval_v2.metrics.evaluate_release_readiness` keeps all unmeasured external gates `UNCHECKED` and blocks `PASSED`.

## Phase R0–R7 Implementation Map (64 Work Items)

| Phase | Tickets | Primary Modules |
| --- | --- | --- |
| R0 素材检测与 UEP 纠偏 | PROJ-001 ~ PROJ-008 | `uep/src/uep/projection.py`, `uep/src/uep/planar_transform.py`, `uep/src/uep/project.py`, `uep/src/uep/validation.py`, `360-agent/src/agent360/pipeline_router.py` |
| R1 双引擎契约与共享基础设施 | ARCH-101 ~ ARCH-108 | `uep/src/uep/media_clock.py`, `360-agent/src/agent360/v2/{interfaces,contracts,recipes,perception,cache,compat}.py` |
| R2 平面理解与高光引擎 | PLN-201 ~ PLN-210 | `360-agent/src/agent360/planar/{motion_analysis,understanding,highlight,engine}.py`, `cli.py`, `mcp_server.py` |
| R3 平面摄影与二次构图 | CAM-P301 ~ CAM-P309 | `360-agent/src/agent360/planar/{composition,motion_directing,render_backend,critic}.py`, `planar_pipeline.py` |
| R4 全景高光能力增强 | SPH-401 ~ SPH-408 | `360-agent/src/agent360/highlight/spatial_v2.py` |
| R5 统一导演与混剪引擎 | DIR-501 ~ DIR-509 | `360-agent/src/agent360/director_v2/{intent,shot_pool,event_graph,planner}.py`, `mixed_pipeline.py` |
| R6 质量返工与增量交付 | QA-601 ~ QA-606 | `360-agent/src/agent360/qa/{gates,repair,incremental}.py` |
| R7 真实评测与性能验收 | EVAL-701 ~ EVAL-706 | `360-agent/src/agent360/eval_v2/{projection_corpus,benchmarks,metrics}.py` |

## Evidence Boundary

- Synthetic and deterministic unit/integration tests verify engineering contracts, projection detection on synthetic and FFmpeg fixtures, FFmpeg rendering, and UEP validation rules.
- Real-world 250-task dual-reviewer Gold Sets (100 Spatial / 100 Planar / 50 Mixed), ≥600 iid projection corpus statistical verification, 10-minute/1-hour footage benchmarks, GPU comparisons, Windows NLE host verification, and blind competitor evaluations remain external gates (`UNCHECKED`).
- Stop condition: do not mark `overall_release_gate` as `PASSED` until every external gate has independent recorded evidence.
