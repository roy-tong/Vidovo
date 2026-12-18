# Release v1.23.1 — 2026-12-18

Quality-of-evidence release for the AI Director stack. No new editing skills.

## Added

- **Field provenance on candidates (VID-171)**: `CandidateShotV2.field_provenance` records where `event_value`, `shot_quality`, `shot_roles`, dynamics and recipes came from (`MEASURED / MODEL_INFERRED / USER_DECLARED / DEFAULTED / UNKNOWN`); the Film Critic raises `E17` while any active shot carries defaulted or unknown quality fields, so such a report is at best `PASS_WITH_GAP`.
- **Rework comparison on real pixels (VID-174)**: `qa/rework_compare.py` compares the previous and new pixel reports shot by shot and persists `rework_comparison.json` (`improved` / `unchanged` / `unchanged_with_defects` / `regressed`).
- **Final-mix measurement (VID-176)**: `qa/audio_mix_verifier.py` measures LUFS, true peak, volume, clipping and near-silence with ffmpeg and checks planned vs mixed layers; missing ffmpeg is `UNAVAILABLE`, silent or audio-less reels are `FAIL`.
- **Labelled evaluation harnesses (VID-175/177/178)**: director-vs-host increment on the synthetic corpus, subject visibility from real frame observations only, cold/warm reprojection timing on synthetic frames; real-footage, GPU and long-footage numbers remain external gates.
- **Skill utilization review and editing experience (VID-179/180)**: zero-finding skills are listed for named human review; `agent360/experience.py` keeps a local append-only record of revision outcomes whose summary is descriptive only.

## Fixed

- **Pixel verification fails closed (VID-172/173)**: an empty sequence, a missing output or a decode failure is `FAIL`; `measured_defects` and `proxy_risks` are reported separately and proxies only yield `PASS_WITH_GAP`.
