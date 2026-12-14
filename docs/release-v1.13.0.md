# Vidovo 1.13.0

Vidovo 1.13.0 combines the dual-engine V2 architecture with the V2.1 highlight review, business API and long-media layer.

## Dual-engine V2

- Projection facts are persisted as L0–L4 `ProjectionDescriptorV2` evidence; `vidovo edit` routes panoramic, planar and mixed assets from persisted facts instead of aspect-ratio guesses.
- Independent planar cinematography (`agent360.planar`) and spatial highlight (`agent360.highlight`) engines, with AST guards against policy sharing.
- Unified Director V2 sequences cross-asset events by narrative role and calibrated value.
- QA gates, bounded targeted repair and an incremental render DAG.
- Projection corpus and 250-task benchmark suites remain synthetic/engineering evidence; real Gold Sets, long footage, GPU and NLE host gates stay `UNCHECKED`.

## Highlight review and business surfaces

- `vidovo business discover|review|correct|viewpoints|direct|edit|render|review-output` with a shared `org.ovolab.vidovo.business-result/1` contract; the same operations are exposed as MCP tools.
- `vidovo preferences` keeps long-term preferences and per-task overrides separate, records explicit confirmations and blocks external actions without approval.
- `/highlight` review page: job status, candidate timeline, category/state filters, multi-viewpoint comparison, event-boundary and yaw/pitch/HFOV corrections, output review, 3x3 grid/action-safe guides and source-time preview links.
- `highlight_writeback.json` records how review decisions changed render selection; `highlight_metrics.evaluation` carries Recall/Precision/tIoU/MOS fields with an explicit `UNVERIFIED` state until a real Gold Set exists.
- `vidovo keyframes validate|edit|undo|redo|recover` adds autosaved keyframe edits, undo/redo, crash recovery and start/end consistency checks.

## Long media and delivery

- `vidovo media-scan` streams bounded segment decoding and reports frames per segment.
- `vidovo media-proxy` generates low-resolution proxy segments with source-time mapping and duration-tolerance receipts.
- Seven-stage content-addressed cache with downstream invalidation; per-segment checkpoints resume only completed segments with an output hash.
- Discovery-only supports generic equirectangular MP4 and writes candidate/viewpoint evidence without a highlight reel; Reframe-only exports individual clips without a reel.

## Verification

- `360-agent/tests` and `uep/tests` pass on the release commit with synthetic and contract tests.
- `360-agent/scripts/v2_1_external_gates.py` covers ten external gates (10-minute/1-hour footage, GoPro, Premiere, Resolve, real Gold Set, GPU, real users, distribution licence, mobile/AMD). Without inputs every gate reports `BLOCKED_INPUT`; `READY_TO_RUN` is not a pass.

## Boundaries

A rendered MP4, a generated NLE project, or a passing synthetic test is not editorial acceptance, NLE host verification or user acceptance. Real dual-reviewer Gold Sets, 10-minute/1-hour footage, Premiere/Resolve host round-trips, GPU comparison, real user tasks and commercial distribution licensing remain external gates.
