# uep

Universal Editing Protocol runtime: OTIO timeline, spatial metadata, render recipes and NLE handoff for the Vidovo product.

```bash
pip install uep
uep --help
```

UEP is the deterministic infrastructure layer. It does not call a model, decide a shot or claim that a rendered project is editorially accepted. Original media, third-party backends and local artifacts are not part of the package.

- Source and architecture: https://github.com/roy-tong/Vidovo
- Product boundary: MP4 is the default delivery; UEP/NLE projects are optional professional handoff.
