# Vidovo 1.9.3 — 2026-12-10

## Fixed

- The whole job run now shares one task trace and one attempt. `job.started`, stage started/completed, `job.delivered` and failure updates are emitted inside the same `bind` / `attempt` context. Previously the first RUNNING update and the final delivery update ran in separate contexts.

## Verification

- New runtime test asserts every event for one job shares one trace and one attempt; MCP tool telemetry tests still pass.

## Boundary

This remains an engineering candidate. DELIVERED is not user acceptance; real VLM quality, two-person Gold Sets, NLE host verification and distribution licensing remain external gates.
