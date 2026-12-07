# OVO Lab · Vidovo v1.5.1

Packaging and family-integration release for the 1.5 engineering candidate.

## What changed

- `360-agent` publishes under the distribution name `vidovo`; the import package `agent360` and the `360agent` command stay compatible.
- `uep` and `vidovo` are both 1.5.1 and can be installed from PyPI with `pip install vidovo` (which installs `uep`).
- Added package readmes, repository links and a release workflow with separate PyPI trusted-publishing jobs.
- Vidovo is now a first-class OVO Lab product directory with its own `AGENTS.md`; family vocabulary, contracts and schema registration include `vidovo`.

## Boundary

No camera backend, original footage, FFmpeg binary, VLM provider, NLE host or distribution licence is bundled. Real VLM quality, two-person Gold Sets, 10-minute/1-hour footage, Premiere/Resolve host verification, GPU comparison and real user adoption remain external gates. This release does not change those statuses.
