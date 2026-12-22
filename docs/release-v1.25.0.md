# Vidovo 1.25.0 — 2026-12-22

## Added

- **Independent Blender Perspective Reference Regression (`V3-01`)**: Added synthetic 3D gallery reference fixtures (`uep/fixtures/benchmark/gallery_v3_01/`) and `uep/tests/test_blender_reference_projection.py` verifying `uep.reproject.render_projection` + `uep.spatial.quaternion_from_euler` against Blender direct perspective renders at 0°, 90°, and 180° (0 px pillar edge discrepancy on row 225, reversed-yaw negative test, and physical 1 m shift occlusion check) with zero Blender or FFmpeg runtime dependency.
- **Real-SHA256 Folovo Media Handoff Exporter**: Added `agent360.storyboard.build_folovo_media_result()` to package rendered Take/shot deliverables with computed streaming SHA-256 digests, byte sizes, shot/take provenance, and slide/claim bindings compatible with `ovo-lab>=1.8.0` (`ovo.media-binding/1` and `vidovo_to_folovo(..., verify_files=True)`).
- **Agent-Native 3D Spatial & Headless NLE Wave Upgrades**: Added `vidovo triage`, `vidovo peek`, `cli_agent_native.py`, `mcp_agent_native.py`, `dual_aspect.py`, `cross_modal_critic.py`, `vlm_rerank.py`, and expanded `uep` / `agent360` test coverage.

## Verification

- `uep/tests` (420 passed, including `test_blender_reference_projection.py`) and `360-agent/tests` (including `test_storyboard_handoff.py`) run cleanly.

## Boundary

This remains an engineering candidate. Synthetic Blender reference geometry passes do not close real-world external gates (real VLM provider, two-person Gold Sets, 10 min / 1 h footage, Premiere/Resolve host verification, GPU benchmark, and distribution licensing).
