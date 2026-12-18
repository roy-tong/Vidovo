# Release v1.24.0 — 2026-12-18

V3 creative-state, evidence-driven cinematography and production-reliability release. No new editing-skill count and no new autonomous agents.

## Added

- **Intent / Take / Clip creative objects**: richer ShotIntent, immutable Take revisions, pinned Clip Instances, independent repinning and version restore without deleting sibling branches.
- **Creative transactions**: stable target IDs, base-version checks, dry-run diffs, preserve fields, explicit locks, atomic project writes and parent-based undo. `revise_task` and the Web revision API expose these controls.
- **Evidence-supported camera choices**: subject and same-direction wide defaults; observed road/reveal directions; static-event restraint; Follow/POV visibility hard gates and Pareto diagnostics.
- **Execution evidence**: source/camera/RenderRecipe hashes on previews, Take→Clip→render→pixel traces, and observed task metrics for first usable shot, accepted output, human minutes, costs, rerenders and Wilson intervals.
- **Storyboard material gaps**: Folovo program time stays separate from source media time; missing local media or source ranges cannot become renderable shots.
- **Preference governance**: explicit preference provenance, task-override cleanup, long-term preference removal and authorized-person deletion.
- **Work-order evidence**: `docs/evidence/v3/work-order-status.json` maps all 40 V3 task packages to implementation evidence or external blockers.

## Fixed

- Incremental render fingerprints cover source content and edit spans; missing, corrupt or legacy unverified outputs cannot be reused.
- Invalid shot ordinals are rejected instead of clamped; locked shots cannot be changed by local revision, global resequencing or automatic Director audits.
- “看看海” and road-only prompts require observed directions instead of fixed-angle guesses or silent rider-camera fallback.
- GoPro `.360` probing reports actual CUBEMAP/EAC facts and `UNSTITCHED` status instead of assuming 2:1 equirectangular input.
- Rational frame rates rounded to integer nanoseconds now work in OTIO assembly, reference rendering and visual validation while exact mathematical conversion remains available. Technical MP4 QC uses a bounded relative FPS tolerance for equivalent container rationals and still rejects real rate mismatches. Final project validation reuses current shot measurements instead of decoding the same source twice; independent validation can still re-measure everything.
- Long-footage spherical analysis sequentially decodes each segment once and shares a decoder-scaled analysis proxy across observation and subject detection; source-hash-partitioned JPEGs also serve contact sheets and visual fingerprints. Final rendering still uses the original source.
- Planar Director audits retain original CandidateShotV2 objects; all three production pipelines persist the shared creative-state projection.

## Validation

- Agent full suite: **744 passed / 7 skipped**; UEP full suite: **413 passed / 1 skipped**.
- Architecture guards and schema registry coverage: 20 tests passed; brand glossary consistency: 9 tests passed.
- Focused V3 creative, cinematography, storyboard, provenance, execution and real-rendering regressions passed.
- Real GoPro MAX container probe: `docs/evidence/v3/gopro-real-probe.json`.
- Real 667.299-second 5.7K source: 23 analysis segments and a 3-shot, 10.911-second reel with independent QC PASS; two motion/sampling editorial gaps remain (`docs/evidence/v3/perf-001-real-delivery.json`).
- Final full-suite counts, wheel hashes and real-footage receipts are recorded in `docs/evidence/v3/release-validation.json`.

## External gates

Two-person Gold Sets, human MOS/blind review, one-hour physical footage, Premiere/Resolve host sessions, Windows/NVIDIA GPU comparison, CapCut complex host projects, real user acceptance and distribution licensing remain separate gates. `CODE_DONE` does not turn those gates into `PASS`.
