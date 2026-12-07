# Vidovo Professional Discovery evidence

This directory is the mergeable evidence index for the professional-discovery branch. It contains sanitized text and JSON only. Original footage, generated media, virtual environments, executables, bulky logs, secrets, and runtime state remain ignored under `artifacts/`, `samples/`, `third_party/`, and the environment directories.

Paths inside these summaries are repository-relative artifact identities. A hash identifies evidence; it does not grant permission to publish the underlying media. Ignored raw receipts remain local supporting evidence and are not required for these summaries to be reviewable after merge.

## Index

- [Validation and packaging summary](validation-summary.json): the final pre-fix clean non-editable baseline of UEP 98 + Agent 89 = 187 passing tests, the retained initial packaging failure, package-data/resource remediation, doctor resolver remediation, and privacy/degradation facts.
- [Pre-compatibility final-fix baseline](final-fix-validation.json): the earlier UEP 98 + Agent 103 = 201 passing-test stage, plus real Python 3.12 editable/non-editable Skill checks. Python 3.10/3.11 API compatibility is unit-level evidence only; those runtimes were not available or executed. External Gates remain Blocked.
- [Short real DJI run](short-dji-run.json): normalized source/artifact identities and SHA-256 hashes, 23.4-second source, measured wall/CPU/RSS values, artifact kinds, and explicit non-extrapolation.
- [OpenOSV controlled-FFmpeg RAW integration](openosv-controlled-ffmpeg-run.json): preserved initial libx265/CRF failure reference, successful frame-sequence/VideoToolbox replacement, real Discovery DELIVERED evidence, exact sphere codec/frame/audio/quality facts, cleanup, no per-candidate render set, short-run RSS/timing, and 228-test regression result.
- [Expanded sanitized raw-360 inventory](expanded-dataset-inventory.json): fresh verification of all 64 original files (4,292,377,143 bytes), per-file SHA-256/size/readability and video codecs/durations, 27 INSP + 27 DNG photo coverage, no flat MP4/MOV/JPEG originals, and 169.816299 seconds across six capture groups.
- [Expanded real Discovery runs](expanded-real-discovery-runs.json): fresh current-code DJI Osmo 360 II and Insta360 X5 Discovery jobs with controlled backends/FFmpeg, source and artifact hashes, exact codecs, candidates/graph/viewport results, retained OSV metadata warnings, measured short-run performance, the retained initial invocation error, and explicit 50-frame visual-analysis scope.
- [Legacy INSV decode and backend compatibility](legacy-insv-validation.json): fresh full audio/video decode and exact frame-count checks for both original ONE X2, ONE RS and X3 lenses plus the ONE RS native LRV proxy; standalone INSV Studio 0.0.4 remains incompatible with the older trailer layouts, so no stitched output is claimed.
- [Controlled FFmpeg build and codec validation](ffmpeg-lgpl-build.md): official FFmpeg 9.0.3 source/hash and signature status, LGPL-only configure/dependency evidence, retained corresponding-source locations, real VideoToolbox quality validation, and focused/full-suite results using the controlled binary.
- [Real Codex CLI provider evidence](codex-cli-real-provider.json): sanitized OpenAI `gpt-6.2-sol` frame-only VLM and active-perception calls, actual usage/latency, observed and unobserved action paths, configurable Aries model findings, and blocked monetary cost.
- [External gates and license facts](external-gates.md): Codex and NLE preflight, blind-review status, user-research status, FFmpeg/INSV license observations, and unresolved blockers.
- [Tracked user-research protocol](user-research-protocol.md): generic, sanitized protocol for later authorized execution; current participant count is zero and all tasks are NOT_RUN.

- [Work-order status](work-order-status.json): machine-readable status for all 20 planned work orders, with four local Done items and 16 externally blocked items.
- [Final compatibility validation](final-compatibility-validation.json): legacy Recipe identity, truthful provider submission accounting, complete cache identity, and the current UEP 124 + Agent 127 = 251 passing tests. External Gates remain Blocked.
- [External input requirements](external-input-requirements.md): responsible parties, actual missing inputs, affected work orders and evidence required to unblock them.

No document here is commercial, legal, host, human-research, or release approval. External Gates remain blocked as described in `docs/vidovo-external-blockers.md`.
