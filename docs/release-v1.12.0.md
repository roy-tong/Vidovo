# Vidovo v1.12.0 — 2026-12-12

## Added

- C-01 contract adapter and Proof Bundle export for Vidovo jobs.
- Storyboard handoff tests carry their own authoritative fixture; independent CI no longer skips the approval path.

## Changed

- Job control uses revision CAS on all update/recover/review/repair paths, cancellation goes through the durable store, and the default runtime root is stable across subdirectories.

## Verification

- Full Vidovo test suites pass; C-01, proof and cross-directory workspace checks pass.
- Boundary: engineering candidate; real VLM, Gold Set, long footage and NLE host verification remain external gates.
