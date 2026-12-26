# Vidovo v1.25.5 (with UEP 1.25.5) — bundled native reprojection wheels

- Platform `uep` wheels on Linux x86-64, macOS Intel, macOS Apple Silicon and Windows x86-64 now include `libuep_reproject_native` and load it automatically (`UEP_REPROJECT_NATIVE=auto`).
- Pure NumPy remains the automatic fallback when `UEP_NATIVE_LIBRARY` points to a different path or `UEP_REPROJECT_NATIVE=0` is set. Setting `UEP_SKIP_RUST_BUILD=1` allows an explicit pure-Python source build.
- The sdist includes the Rust crate source; CI builds and tests native parity from source and installs each platform wheel in a clean virtual environment to assert that the bundled library loads.
