# uep

Universal Editing Protocol runtime: OTIO timeline, spatial metadata, render recipes and NLE handoff for the Vidovo product.

```bash
pip install uep
uep --help
```

UEP is the deterministic infrastructure layer. It does not call a model, decide a shot or claim that a rendered project is editorially accepted. Original media, third-party backends and local artifacts are not part of the package.

## Project interoperability

```bash
uep project inspect ./project.draft
uep project analyze ./project.draft --output ./canonical.json
uep project adapters
uep project capabilities premiere
uep project matrix
uep project convert ./source_project --target premiere --format fcp7_xml --output ./translated --allow-approximate
uep project validate ./source_project ./translated/project.xml --application fcp7-xml
uep project diff ./source_project ./translated_project
uep project readback ./source_project --target premiere --input ./modified.xml
```

The six-layer engine covers project forensics, bounded codecs, native adapters,
the canonical UEP project model, feature mapping/loss policy and validation
receipts. Encrypted or protected projects return `BLOCKED`; the engine does not
decrypt, extract keys or bypass access controls. A generated project is not host
verification and never implies editorial acceptance. See
[`docs/project-interop-engine.md`](../docs/project-interop-engine.md),
[`uep/specs/interchange/`](specs/interchange/) and
[`uep/fixtures/interchange/`](fixtures/interchange/).

- Source and architecture: https://github.com/roy-tong/Vidovo
- Product boundary: MP4 is the default delivery; UEP/NLE projects are optional professional handoff.
