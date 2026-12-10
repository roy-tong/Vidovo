# Vidovo 1.9.1 — 2026-12-10

## Fixed

- Job start, stage progress and terminal delivery share one explicit attempt context, so a job does not split across root and job traces.

## Verification

- Runtime and job suites: 32 passed.

## Boundary

This remains an engineering candidate. DELIVERED is not user acceptance; real VLM quality and NLE host verification remain external gates.
