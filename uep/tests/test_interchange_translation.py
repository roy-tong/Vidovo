import json
from pathlib import Path

import pytest

from uep.interchange.adapters import AdapterContext, default_adapter_registry
from uep.interchange.codecs import CodecContext, SourceData, default_codec_registry
from uep.interchange.errors import TranslationBlocked, TranslationError
from uep.interchange.pipeline import InteropEngine
from uep.interchange.receipts import build_proof_bundle, build_receipt
from uep.interchange.translation import (
    LossPolicy,
    ProjectPackageBuilder,
    TranslationCompiler,
    TranslationOptions,
    TranslationPlanner,
    default_feature_registry,
)
from uep.interchange.translation.loss_policy import LossPolicyEvaluator
from uep.interchange.model.enums import MappingStatus

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures/interchange"


def _analysis(sample_path: str):
    return InteropEngine().analyze(FIXTURES / sample_path)


def _plan(source_path: str, target: str, **options):
    analysis = _analysis(source_path)
    adapters = default_adapter_registry()
    source_adapter = adapters.get(analysis.source_adapter)
    target_adapter = adapters.get(target)
    context = AdapterContext(target_application=target, target_format=options.pop("target_format", None))
    return (
        analysis.project,
        source_adapter,
        target_adapter,
        TranslationPlanner().plan(
            analysis.project,
            source_adapter,
            target_adapter,
            options=TranslationOptions(**options),
            context=context,
        ),
    )


def test_feature_registry_exposes_spatial_bake_strategy():
    registry = default_feature_registry()

    assert registry.get("spatial.camera").strategy == MappingStatus.BAKED
    assert registry.get("timeline.clips").strategy == MappingStatus.EXACT
    assert "metadata.vendor" in registry.matrix()


def test_strict_policy_blocks_spatial_camera_without_bake():
    evaluator = LossPolicyEvaluator(TranslationOptions(loss_policy=LossPolicy.STRICT))

    assert evaluator.allows(MappingStatus.EXACT) is True
    assert evaluator.allows(MappingStatus.PRESERVED_OPAQUE) is True
    assert evaluator.allows(MappingStatus.APPROXIMATED) is False
    assert evaluator.allows(MappingStatus.BAKED) is False
    assert evaluator.allows(MappingStatus.DROPPED) is False


def test_allow_bake_permits_spatial_camera():
    evaluator = LossPolicyEvaluator(
        TranslationOptions(loss_policy=LossPolicy.ALLOW_BAKE, allow_bake=True)
    )

    assert evaluator.allows(MappingStatus.BAKED) is True
    assert evaluator.allows(MappingStatus.APPROXIMATED) is False


def test_insta360_to_premiere_strict_plan_is_blocked():
    _, _, _, plan = _plan(
        "projects/insta360/5.0/windows/basic_move/basic_move.insprj",
        "premiere",
        target_format="fcp7_xml",
    )

    assert plan.can_proceed is False
    assert any(conflict.feature == "spatial.camera" for conflict in plan.conflicts)


def test_jianying_to_resolve_allow_approximate_plan_proceeds():
    _, _, _, plan = _plan(
        "projects/jianying/11.4/windows/basic-cut/draft_content.json".replace("basic-cut", "basic_cut"),
        "resolve",
        target_format="otio_json",
        allow_approximate=True,
        allow_bake=True,
    )

    assert plan.can_proceed is True
    assert plan.feature_summary.total >= 4
    assert plan.plan_sha256


def test_compiler_translates_premiere_to_fcp7_xml():
    project, source_adapter, target_adapter, plan = _plan(
        "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        "premiere",
        target_format="fcp7_xml",
        allow_approximate=True,
        allow_bake=True,
    )
    compilation = TranslationCompiler().compile(
        project,
        plan,
        target_adapter,
        AdapterContext(target_format="fcp7_xml"),
    )

    assert compilation.generated.format == "fcp7_xml"
    assert compilation.generated.data.startswith(b"<?xml")
    assert compilation.target_project is not None
    assert len(compilation.target_project.all_clips()) == 3


def test_compiler_blocks_when_loss_policy_disallows():
    project, source_adapter, target_adapter, plan = _plan(
        "projects/insta360/5.0/windows/basic_move/basic_move.insprj",
        "premiere",
        target_format="fcp7_xml",
    )

    with pytest.raises(TranslationBlocked):
        TranslationCompiler().compile(project, plan, target_adapter, AdapterContext())


def test_unsupported_target_format_raises():
    analysis = _analysis("projects/premiere/26.3/windows/basic_cut/basic_cut.prproj")
    adapters = default_adapter_registry()
    with pytest.raises(TranslationError, match="does not support"):
        TranslationPlanner().plan(
            analysis.project,
            adapters.get("premiere"),
            adapters.get("premiere"),
            context=AdapterContext(target_format="not-a-format"),
        )


def test_package_builder_writes_manifest_receipt_and_proof(tmp_path):
    project, _, target_adapter, plan = _plan(
        "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        "premiere",
        target_format="fcp7_xml",
        allow_approximate=True,
        allow_bake=True,
    )
    compilation = TranslationCompiler().compile(
        project, plan, target_adapter, AdapterContext(target_format="fcp7_xml")
    )
    receipt = build_receipt(
        plan,
        project,
        generated_sha256="a" * 64,
        structural_validation=__import__("uep.interchange.model.enums", fromlist=["GateStatus"]).GateStatus.PASS,
        semantic_validation=__import__("uep.interchange.model.enums", fromlist=["GateStatus"]).GateStatus.PASS,
        media_relink=__import__("uep.interchange.model.enums", fromlist=["GateStatus"]).GateStatus.PASS,
        host_validation=__import__("uep.interchange.model.enums", fromlist=["GateStatus"]).GateStatus.UNCHECKED,
    )
    proof = build_proof_bundle(receipt)
    output = tmp_path / "package"

    manifest = ProjectPackageBuilder().build(output, compilation, receipt, proof)

    assert manifest.project_file
    assert (output / manifest.project_file).is_file()
    assert (output / "manifest.json").is_file()
    assert (output / "receipts" / "translation.json").is_file()
    assert (output / "receipts" / "proof_bundle.json").is_file()
    payload = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert payload["target_format"] == "fcp7_xml"
    assert payload["artifacts"]


def test_package_builder_refuses_nonempty_directory_without_force(tmp_path):
    project, _, target_adapter, plan = _plan(
        "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        "premiere",
        target_format="fcp7_xml",
        allow_approximate=True,
    )
    compilation = TranslationCompiler().compile(
        project, plan, target_adapter, AdapterContext(target_format="fcp7_xml")
    )
    receipt = build_receipt(plan, project)
    proof = build_proof_bundle(receipt)
    output = tmp_path / "package"
    output.mkdir()
    (output / "keep.txt").write_text("keep", encoding="utf-8")

    with pytest.raises(FileExistsError):
        ProjectPackageBuilder().build(output, compilation, receipt, proof)
