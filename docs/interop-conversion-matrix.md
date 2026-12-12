# Interop conversion matrix

**Legend:** ✅ supported and regression-tested · ⚠️ supported with an explicit
loss/approximation or unverified native host · ⛔ blocked by capability, not by
a crash.

The matrix is enforced by
[`uep/tests/test_interchange_matrix.py`](../uep/tests/test_interchange_matrix.py).
It covers every source adapter against every target format, including the
expected `BLOCKED` pairs. `BLOCKED` always carries a reason in the result; it
never silently produces a different project.

| Source \ Target | Premiere FCP7 | Premiere FCPXML | Premiere OTIO | Premiere PRPROJ | Resolve OTIO | Resolve FCPXML | Resolve FCP7 | Resolve DRP/DRT | Final Cut FCPXML | Jianying draft | CapCut draft | Insta360 `.insprj` | DJI handoff | AAF |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Premiere PRPROJ | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ⛔ multi-clip | ⛔ flat source | ⛔ write |
| Premiere XML | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ⛔ multi-clip | ⛔ flat source | ⛔ write |
| Resolve DRT | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ⛔ multi-clip | ⛔ flat source | ⛔ write |
| FCP7 XML | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ⛔ multi-clip | ⛔ flat source | ⛔ write |
| FCPXML | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ⛔ multi-clip | ⛔ flat source | ⛔ write |
| OTIO | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ⛔ multi-clip | ⛔ flat source | ⛔ write |
| Jianying plain draft | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ⛔ multi-clip | ⛔ flat source | ⛔ write |
| CapCut plain draft | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ⛔ multi-clip | ⛔ flat source | ⛔ write |
| Insta360 `.insprj` | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ⚠️ single clip | ✅ handoff | ⛔ write |
| DJI handoff | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ✅ | ✅ | ⛔ bridge | ✅ | ⚠️ | ⚠️ | ✅ single clip | ✅ handoff | ⛔ write |
| AAF | ⛔ pyaaf2 | ⛔ pyaaf2 | ⛔ pyaaf2 | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ |

## What the statuses mean

- **✅ exchange target:** the target is an interchange project (FCP7 XML,
  FCPXML, OTIO, Jianying/CapCut draft, Insta360 single-spherical `.insprj`,
  DJI panoramic handoff). Structural and semantic validation must pass; media
  relink may still be `FAIL` when the source media is absent.
- **⚠️ native draft / experimental:** the adapter writes a native-shaped draft
  or a single-clip Insta360 project, but the target application has not been
  launched. Host verification remains `UNCHECKED`.
- **⛔ native bridge:** native Premiere PRPROJ and Resolve DRP/DRT writing
  requires the official UXP/Resolve scripting bridge. The engine does not
  fabricate private project files.
- **⛔ multi-clip Insta360:** the `.insprj` media-page format represents one
  spherical media clip. Multi-clip timelines must use an exchange project or
  E1 baking.
- **⛔ flat source -> DJI:** the DJI panoramic handoff requires a spherical
  media + camera trajectory. A flat timeline is not silently converted into a
  360 project.
- **⛔ AAF write:** AAF is read-only and only available when `pyaaf2` is
  installed; no writer is claimed.
- **⛔ OTIOZ without local media:** `.otioz` is a self-contained media bundle.
  A timeline with missing media is blocked instead of writing an incomplete
  bundle; `otio_json` remains available.

## Not a promise of lossless conversion

Even a ✅ pair may carry `APPROXIMATED`, `BAKED` or `PRESERVED_OPAQUE`
mappings. The translation receipt records them per feature. A `PARTIAL`
receipt is not editorial acceptance and does not mean the target host opened
the project.
