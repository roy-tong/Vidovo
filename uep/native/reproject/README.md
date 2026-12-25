# UEP optional native bilinear sampling kernel

Pure-Rust `cdylib` with no third-party crate dependencies. It accelerates the
bilinear gather/blend/round stage of `uep.reproject.render_projection` while LUT
indices and weights stay computed by Python NumPy (bit-exact output parity).

Build (from repository root):

```bash
cargo build --release --manifest-path uep/native/reproject/Cargo.toml
```

When built from a source checkout, `uep.reproject_native` discovers the library
under `target/release/` automatically. For non-default paths set:

- `UEP_NATIVE_LIBRARY=/absolute/path/to/libuep_reproject_native.so` (`.dylib` on macOS)
- `UEP_REPROJECT_NATIVE=0` to force the pure NumPy path (default is `auto`, which uses
  the native library only when it is built and loadable).

Python wheels built with setuptools do not bundle this binary by default, so
machines without Rust keep the original NumPy implementation unchanged.
