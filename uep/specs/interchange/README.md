# Interchange schemas

These JSON Schemas freeze the cross-application contracts. They are generated
from the Pydantic models so the runtime and the published contract cannot
drift apart.

| Schema | Runtime model | Purpose |
| --- | --- | --- |
| `project-intake.schema.json` | `uep.interchange.forensics.ProjectIntakeReport` | L1 fingerprint, detection, capabilities and evidence |
| `codec-capabilities.schema.json` | `uep.interchange.codecs.CodecCapabilities` | L2 provider availability and authorization |
| `adapter-capabilities.schema.json` | `uep.interchange.adapters.AdapterCapabilities` | L3 application/format/feature matrix |
| `canonical-project.schema.json` | `uep.interchange.model.CanonicalProject` | L4 project IR |
| `native-project-document.schema.json` | `uep.interchange.model.NativeProjectDocument` | L3 native object graph |
| `translation-task.schema.json` | `uep.interchange.translation.TranslationTask` | L5 conversion request |
| `translation-plan.schema.json` | `uep.interchange.translation.TranslationPlan` | L5 decisions, conflicts and loss policy |
| `translation-receipt.schema.json` | `uep.interchange.receipts.InteropTranslationReceipt` | L6 gate results |
| `host-evidence.schema.json` | `uep.interchange.validation.HostEvidence` | Real host open/save/reopen/export evidence |
| `feature-mapping.schema.json` | `FeatureMappingRegistry.matrix()` | Feature status vocabulary |
| `spatial-delivery-plan.schema.json` | `uep.interchange.spatial_delivery.SpatialDeliveryPlan` | E1/E2/E3 spatial delivery decision |
| `e1-bake-request.schema.json` | `uep.interchange.spatial_delivery.E1BakeRequest` | E1 planar bake request (render is external) |
| `dji-panorama.schema.json` | `uep.interchange.adapters.dji` | Documented DJI panoramic media + spatial metadata handoff (not native DJI project) |

## Rules

- `schema` values are versioned with `/1`; a breaking change needs a new
  schema file and a new runtime version.
- Time is integer ticks at a rational timebase. Float seconds are not a valid
  interchange representation.
- `UNCHECKED` means no evidence was recorded. It is not a pass.
- A native project parser may be read-only. A writer is only exposed when the
  target application or an authorized bridge is explicitly available.
- Opaque payloads may contain vendor bytes. They are written as sidecars and
  hashed in the proof bundle; they are never silently interpreted.

## Regenerating

```bash
.venv/bin/python - <<'PY'
from uep.interchange.forensics.report import ProjectIntakeReport
# ... import every model and write model_json_schema(by_alias=True)
PY
```

The test suite includes `test_interchange_schemas.py`, which validates the
runtime models against these files and verifies fixture hashes.
