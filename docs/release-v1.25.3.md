# Vidovo v1.25.3 (with UEP 1.25.3) — projection layers split and dynamic fast entry

Patch release keeping `uep` and `vidovo` versions identical.

## Changed / Fixed

- Split `uep/projection.py` into `uep/projection_layers/` evidence modules with public `uep.projection` imports preserved.
- Lightweight `agent360.fast_cli` console entry with dynamically resolved `--version` from installed `vidovo` metadata (replacing stale hardcoded `1.25.1`), delegating real commands to Typer `app`.

## Verification

- `uep` and `360-agent` tests pass; installed `vidovo version` and `vidovo --version` report `1.25.3`; UEP Rust rewrite remains deferred pending real 10-minute 360 footage profiling.
