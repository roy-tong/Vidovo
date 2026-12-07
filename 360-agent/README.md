# vidovo

AI spatial cinematography and editing runtime. Understand → Plan → Render, with UEP as the deterministic engineering layer.

```bash
pip install vidovo
vidovo --version
360agent doctor
```

The distribution is `vidovo`; the Python module is `agent360`, and both `vidovo` and `360agent` expose the same CLI. The package depends on `uep` for timeline, spatial and render execution.

This is a 1.5.x engineering candidate. It does not bundle original footage, third-party camera backends, FFmpeg binaries, Premiere/Resolve, or a real VLM provider. Host-application verification, two-person Gold Sets, long-footage benchmarks and distribution licensing remain external gates.

- Source: https://github.com/roy-tong/Vidovo
- Architecture: https://github.com/roy-tong/Vidovo/blob/main/docs/vidovo-architecture-decisions.md
