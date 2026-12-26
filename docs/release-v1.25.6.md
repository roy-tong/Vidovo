# Vidovo v1.25.6 (with UEP 1.25.6) — native UEP platform wheels release

Supersedes v1.25.5, whose release workflow combined the UEP and agent pytest roots into one invocation and stopped at duplicate test module names before publishing packages. v1.25.6 runs each root separately as required.

- Linux x86-64, macOS Intel/Apple Silicon and Windows x86-64 `uep` wheels bundle the Rust reprojection library.
- Clean wheel smoke tests must load `native_available()` successfully before PyPI or GitHub publication.
