# Vidovo 1.8.0 — 2026-12-10

## Added

- Job submission, stage transitions, interrupt/recovery/repair and terminal states emit the shared `ovo.capability-usage/2` contract.
- MP4 delivery emits `delivery.ready` separately from `job.delivered`; delivered never becomes user acceptance, and partial output stays `indeterminate`.
- The optional adapter is fail-open and keeps `job.json` authoritative. It never uploads source paths, edit instructions, raw media, GPS/IMU or user files.

## Verification

- `test_runtime.py` and `test_jobs.py`: 32 passed. The stdio MCP job-tool test passes in isolation. The full suite remains subject to the existing local MCP timing sensitivity.

## Boundary

- This release is an engineering candidate. Real VLM provider, Gold Sets, long footage, NLE host verification, GPU comparison and real user acceptance remain external gates.
