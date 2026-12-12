import hashlib
import json
from pathlib import Path

import jsonschema

from uep.interchange.adapters import default_adapter_registry
from uep.interchange.codecs import default_codec_registry
from uep.interchange.model.enums import GateStatus
from uep.interchange.pipeline import ConversionOptions, InteropEngine
from uep.interchange.translation import TranslationOptions, TranslationPlanner, default_feature_registry
from uep.interchange.translation.task import TaskSource, TaskTarget, TranslationTask
from uep.interchange.validation import HostEvidence

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures/interchange"
SPECS = Path(__file__).resolve().parent.parent / "specs/interchange"


def _schema(name: str) -> dict:
    return json.loads((SPECS / name).read_text(encoding="utf-8"))


def test_sample_manifest_hashes_are_current():
    manifest = json.loads((FIXTURES / "manifests/samples.json").read_text(encoding="utf-8"))

    assert manifest["schema"] == "uep.interop-samples/1"
    for sample in manifest["samples"]:
        path = FIXTURES / sample["path"]
        assert path.is_file(), sample["path"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sample["sha256"]
        assert path.stat().st_size == sample["size_bytes"]


def test_intake_report_validates_against_schema():
    report = InteropEngine().inspect(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"
    )

    jsonschema.validate(report.model_dump(mode="json", by_alias=True), _schema("project-intake.schema.json"))


def test_canonical_project_validates_against_schema():
    analysis = InteropEngine().analyze(
        FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio"
    )

    jsonschema.validate(
        analysis.project.model_dump(mode="json", by_alias=True),
        _schema("canonical-project.schema.json"),
    )


def test_translation_plan_validates_against_schema():
    analysis = InteropEngine().analyze(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"
    )
    adapters = default_adapter_registry()
    plan = TranslationPlanner().plan(
        analysis.project,
        adapters.get("premiere"),
        adapters.get("premiere"),
        options=TranslationOptions(allow_approximate=True, allow_bake=True),
        context=__import__(
            "uep.interchange.adapters", fromlist=["AdapterContext"]
        ).AdapterContext(target_format="fcp7_xml"),
    )

    jsonschema.validate(plan.model_dump(mode="json", by_alias=True), _schema("translation-plan.schema.json"))


def test_receipt_validates_against_schema(tmp_path):
    result = InteropEngine().convert(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        tmp_path / "package",
        ConversionOptions(
            target_application="premiere",
            target_format="fcp7_xml",
            allow_approximate=True,
        ),
    )

    jsonschema.validate(
        result.receipt.model_dump(mode="json", by_alias=True),
        _schema("translation-receipt.schema.json"),
    )


def test_adapter_and_codec_capabilities_validate():
    for capability in default_adapter_registry().capabilities():
        jsonschema.validate(
            capability.model_dump(mode="json", by_alias=True),
            _schema("adapter-capabilities.schema.json"),
        )
    for capability in default_codec_registry().capabilities():
        jsonschema.validate(
            capability.model_dump(mode="json", by_alias=True),
            _schema("codec-capabilities.schema.json"),
        )


def test_host_evidence_validates():
    evidence = HostEvidence(
        application="premiere",
        operation="open",
        status=GateStatus.PASS,
        artifacts=["/tmp/host.log"],
    )

    jsonschema.validate(evidence.model_dump(mode="json", by_alias=True), _schema("host-evidence.schema.json"))


def test_dji_panorama_handoff_validates(tmp_path):
    from uep.interchange.pipeline import ConversionOptions, InteropEngine

    result = InteropEngine().convert(
        FIXTURES / "projects/insta360/5.0/windows/basic_move/basic_move.insprj",
        tmp_path / "dji",
        ConversionOptions(
            target_application="dji",
            target_format="dji_panorama",
            allow_approximate=True,
            allow_bake=True,
        ),
    )
    payload = json.loads((tmp_path / "dji" / "dji_panorama.json").read_text(encoding="utf-8"))
    jsonschema.validate(payload, _schema("dji-panorama.schema.json"))
    assert result.status in ("DELIVERED", "PARTIAL")


def test_translation_task_validates():
    task = TranslationTask(
        source=TaskSource(path="./source.draft", application="jianying", version="11.4"),
        target=TaskTarget(application="premiere", version="27.x", format="fcp7_xml"),
    )

    jsonschema.validate(task.model_dump(mode="json", by_alias=True), _schema("translation-task.schema.json"))


def test_feature_mapping_schema_accepts_registry_matrix():
    jsonschema.validate(default_feature_registry().matrix(), _schema("feature-mapping.schema.json"))


def test_native_document_and_spatial_delivery_validate():
    from uep.interchange.model.native import NativeObject, NativeProjectDocument
    from uep.interchange.spatial_delivery import E1BakeRequest, SpatialDeliveryPlan, SpatialDeliveryLevel

    document = NativeProjectDocument(
        application="premiere",
        native_format="prproj",
        root_id="1",
        objects=[NativeObject(object_id="1", object_type="PremiereData")],
    )
    jsonschema.validate(
        document.model_dump(mode="json", by_alias=True),
        _schema("native-project-document.schema.json"),
    )
    delivery = SpatialDeliveryPlan(
        level=SpatialDeliveryLevel.E1,
        target_application="premiere",
        trajectory_count=1,
        requires_bake=True,
        reason="target cannot express the virtual camera natively",
    )
    jsonschema.validate(
        delivery.model_dump(mode="json", by_alias=True),
        _schema("spatial-delivery-plan.schema.json"),
    )
    request = E1BakeRequest(project_id="project_1", trajectory_id="camera_1")
    jsonschema.validate(
        request.model_dump(mode="json", by_alias=True),
        _schema("e1-bake-request.schema.json"),
    )
