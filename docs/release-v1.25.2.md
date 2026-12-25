# Vidovo v1.25.2 (with UEP 1.25.2) — task-result product enum alignment

Patch release keeping `vidovo` and `uep` versions in lockstep.

## Fixed

- Extend the `task-result` JSON Schema `product` enum (`360-agent/specs/task-result.schema.json`) to include `resovo` and `adovo`, matching the seven-product OVO Lab family vocabulary so Vidovo validators accept family task-result envelopes emitted by Resovo and Adovo.

## Verification

- Architecture invariant tests and CI `uep` / `360-agent` pytest suites run on the release tag (`release.yml`).
