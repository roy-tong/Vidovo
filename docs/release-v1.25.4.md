# Vidovo v1.25.4 (with UEP 1.25.4) — optional bit-exact native reproject sampling kernel

Patch release keeping `uep` and `vidovo` versions identical (`1.25.4`) and aligning `uep/native/reproject` crate version.

## Added / Changed

- Add optional pure-Rust bilinear LUT sampling cdylib (`uep/native/reproject`, zero external crates) loaded via `ctypes` (`uep/reproject_native.py`).
- `uep.reproject.render_projection` uses the native sampling kernel when built/available (default `UEP_REPROJECT_NATIVE=auto`) and falls back to the unchanged NumPy implementation when absent or `UEP_REPROJECT_NATIVE=0`. LUT computation stays in NumPy so indices/weights remain single-sourced and output is bit-exact.

## Measured performance (real 5.7K 360 source)

- Real 667.3s, 5760x2880 source profile: `render_perspective` accounts for 86.29% of full render pipeline wall time.
- Full `render_perspective` on real 5.7K frames: warm LUT 167.35 -> 15.22 ms/frame (11.0x); cold moving poses 205.59 -> 14.70 ms/frame (14.0x); 0 differing pixel channels across cold/warm and multi-projection checks.

## Verification

- Optional native library is not bundled in setuptools wheels by default; pure-Python installs work unchanged.
- `native-reproject` CI job compiles the crate and verifies bitwise parity across projections; `uep` and `360-agent` tests run on tag release CI.
