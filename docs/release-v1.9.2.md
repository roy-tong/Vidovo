# Vidovo 1.9.2 — 2026-12-10

## Added

- MCP `tools/call` emits one `capability.invoked` / `capability.completed|failed` attempt per tool call. Instrumentation wraps the tool manager that FastMCP's registered handler actually invokes, so it is not bypassed by the constructor-time binding. The tool name travels as the `intent` detail; telemetry stays fail-open.

## Verification

- New MCP telemetry tests cover success and failure attempt pairing.

## Boundary

This remains an engineering candidate. DELIVERED is not user acceptance; real VLM quality, two-person Gold Sets, NLE host verification and distribution licensing remain external gates.
