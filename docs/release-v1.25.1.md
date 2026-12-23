# Vidovo 1.25.1 — 2026-12-23

## Fixed

- `build_folovo_media_result` now emits root-relative POSIX paths for both relative and absolute inputs under `base_dir`, and rejects root escapes so the shared Folovo consumer accepts the same verified package.
- Multi-angle proposals distinguish `OBSERVED`, `USER_DECLARED` and `INFERRED`; camera parameters without evidence references no longer acquire synthetic observation refs.
- Review-pipeline tests now replace `validate_project` in the checkpoint module that actually calls it, restoring full-project validation and reused-shot regression coverage.

## Verification

- Both complete `uep/tests` and `360-agent/tests` pytest roots pass.
- The review pipeline (25 tests), storyboard handoff and multi-angle evidence regressions pass.
- Python 3.12 standalone and family installation checks pass for `uep` and `vidovo` 1.25.1.

## Boundary

Vidovo remains an engineering candidate. These fixes do not close real VLM, two-person Gold Set, long-footage, Premiere/Resolve host, GPU or distribution-licensing gates.
