# Vidovo v1.11.0 — 2026-12-12

## Added

- Cross-process `JobStore` (SQLite WAL) with revision, cancellation, runner leases and strict result status.
- Project interoperability and UEP interchange surfaces, with optional imports when the paired `uep` release is not installed.

## Changed

- CLI exit codes distinguish `PARTIAL` (2) and `CANCELLED` (3); default runtime root is user-level per workspace.
- `uep` and `vidovo` versions advance together.

## Verification

- Full Vidovo test suites pass locally; runtime, CLI, task-result and project-interop targeted checks pass.
- Boundary: engineering candidate; real VLM, Gold Set, long footage and NLE host verification remain external gates.
