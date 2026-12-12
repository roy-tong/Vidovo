# UEP Host Bridges & Real Host Verification Harness

These host-side scripts connect `uep project` to real editing applications on a
workstation where the application is licensed and installed:

- **`resolve_host_runner.py`** (`DR-INT-001` / `HOST-INT-001`): Uses the
  official DaVinci Resolve Scripting API (`DaVinciResolveScript`) to import a
  translated `.otio` / `.fcpxml` / `.xml` timeline, verify clips/media, save the
  project, reopen it, export a native `.drp` / `.drt` or exchange timeline, and
  write a `uep.host-evidence/1` receipt JSON.
- **`premiere_uxp/`** (`PR-INT-001` / `HOST-INT-001`): Adobe Premiere Pro UXP
  plugin scaffold (`manifest.json` + `index.js`) using the official UXP
  `premierepro` API to open/import exchange files, save `.prproj`, reopen,
  export, and emit a `uep.host-evidence/1` receipt JSON.

## Usage

After running the host script on a machine with the NLE installed, pass the
recorded evidence JSON into UEP validation:

```bash
uep project validate ./source_project ./translated_package/project.otio \
  --application resolve \
  --host-evidence ./resolve_host_evidence.json \
  --visual-reference ./source_render.mp4 \
  --visual-candidate ./resolve_render.mp4 \
  --audio-reference ./source_render.mp4 \
  --audio-candidate ./resolve_render.mp4
```

Without real host execution, these scripts refuse to fabricate `PASS` records
and emit `UNCHECKED` / `BLOCKED`.
