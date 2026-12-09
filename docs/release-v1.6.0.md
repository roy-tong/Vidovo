# Vidovo v1.6.0

Vidovo v1.6.0 is an engineering candidate. The Vidovo and UEP packages share version 1.6.0.

- `vidovo repair-shots` repairs failed shots found in the current render checkpoint or a supplied list. Verified unchanged renders are reused, and an incomplete repair preserves the previous delivery.
- `vidovo learn-camera` builds an optional preference profile from explicitly selected, reviewed edits. The current edit's camera instruction takes priority.
- The job CLI and MCP expose a task-result projection for family evaluation and telemetry.

Tests exercise synthetic renders, reuse, checkpoint recovery and MCP stdio. Real long footage, independently scored Gold Sets and native NLE host acceptance remain separate.

## Later

v1.7.0 adds process-interruption recovery and persistent named camera profiles. See `docs/release-v1.7.0.md`.
