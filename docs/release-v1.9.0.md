# Vidovo 1.9.0 — 2026-12-10

## Added

- Every job runs inside its own telemetry task context; stage transitions and the final stage completion are recorded separately from job delivery.
- Failed and blocked jobs emit a stage failure event with the stage and error code.

## Verification

- Runtime and job suites: 32 passed. The full suite still depends on the local MCP timing environment.

## Boundary

This remains an engineering candidate. DELIVERED is not user acceptance; real VLM quality, NLE host verification and distribution licensing remain external gates.
