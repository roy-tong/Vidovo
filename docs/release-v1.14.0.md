# Vidovo & UEP v1.14.0 (2026-12-15)

## Highlights

- **VID-01 Dual-Engine Gold Set & MCP Task Profile**: introduces `agent360.eval_v2.gold_set` (`vidovo.dual-gold-set/1`) with panoramic + planar blind-review registry and inter-rater agreement (IoU + Cohen's kappa), and converges default `mcp_server.py` to `VIDOVO_MCP_PROFILE=task` (12 task-level tools; `full` exposes all 43 tools).
- **VID-02 Panoramic Highlight & Cinematography Quality Metrics**: adds `agent360.highlight.quality_metrics` (`vidovo.panoramic-quality/1`) computing 5 independent quantitative scores (candidate recall, framing, camera smoothness, subject visibility, excitement), and wires `storyboard.plan_from_storyboard()` into `director_v2` for Folovo->Vidovo handoffs.
- **VID-03 Cross-Platform NLE Host & Render Verification**: adds `agent360.interop_verification` (`vidovo.host-verification/1`) and `360-agent/scripts/verify_hosts_and_render.py` for host detection, receipt verification, 8-format UEP roundtrip matrix, and FFmpeg A/V sync checks; extracts `web_app_routes.py` reducing `web_app.py` from 1,388 to 820 lines.

## Verification

- `uep`: 403/403 passed; `360-agent`: 647/647 passed.
- External gates (Premiere/Resolve/FCP live desktop hosts, 1-hour footage, dual-rater human Gold Set) remain honestly marked `BLOCKED`/`UNPROVEN`.
