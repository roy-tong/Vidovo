import json
from pathlib import Path

import pytest

from uep.interchange.model.enums import GateStatus
from uep.interchange.pipeline import ConversionOptions, InteropEngine

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures/interchange"


def test_inspect_and_analyze_otio_fixture():
    engine = InteropEngine()
    path = FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio"

    report = engine.inspect(path)
    analysis = engine.analyze(path)

    assert report.detection.application == "otio"
    assert analysis.status == "ANALYZED"
    assert analysis.project is not None
    assert len(analysis.project.all_clips()) == 2
    assert analysis.adapter is not None
    assert analysis.adapter.application == "otio"


def test_convert_premiere_to_fcp7_xml_delivers_package(tmp_path):
    engine = InteropEngine()
    output = tmp_path / "package"
    result = engine.convert(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        output,
        ConversionOptions(
            target_application="premiere",
            target_format="fcp7_xml",
            allow_approximate=True,
            allow_bake=True,
        ),
    )

    assert result.status == "PARTIAL"
    assert result.manifest is not None
    assert result.project_file is not None
    assert (output / result.project_file).is_file()
    assert (output / "manifest.json").is_file()
    assert (output / "receipts" / "translation.json").is_file()
    assert (output / "receipts" / "proof_bundle.json").is_file()
    assert result.receipt is not None
    assert result.receipt.structural_validation == GateStatus.PASS
    assert result.receipt.semantic_validation == GateStatus.PASS
    assert result.receipt.media_relink == GateStatus.FAIL
    assert result.target_project is not None
    assert len(result.target_project.all_clips()) == 3


def test_convert_jianying_to_resolve_otio(tmp_path):
    result = InteropEngine().convert(
        FIXTURES / "projects/jianying/11.4/windows/basic_cut/draft_content.json",
        tmp_path / "package",
        ConversionOptions(
            target_application="resolve",
            target_format="otio_json",
            allow_approximate=True,
            allow_bake=True,
        ),
    )

    assert result.status == "PARTIAL"
    assert result.project_file == "Basic_Cut.otio"
    assert result.receipt is not None
    assert result.receipt.structural_validation == GateStatus.PASS
    assert result.target_project is not None
    assert len(result.target_project.all_clips()) == 4


def test_strict_policy_blocks_insta360_to_premiere(tmp_path):
    result = InteropEngine().convert(
        FIXTURES / "projects/insta360/5.0/windows/basic_move/basic_move.insprj",
        tmp_path / "package",
        ConversionOptions(target_application="premiere", target_format="fcp7_xml"),
    )

    assert result.status == "BLOCKED"
    assert result.plan is not None
    assert any(conflict.feature == "spatial.camera" for conflict in result.plan.conflicts)
    assert not (tmp_path / "package").exists()


def test_allow_bake_reports_e1_planar_delivery(tmp_path):
    result = InteropEngine().convert(
        FIXTURES / "projects/insta360/5.0/windows/basic_move/basic_move.insprj",
        tmp_path / "package",
        ConversionOptions(
            target_application="premiere",
            target_format="fcp7_xml",
            allow_approximate=True,
            allow_bake=True,
        ),
    )

    assert result.status == "PARTIAL"
    assert result.spatial_delivery is not None
    assert result.spatial_delivery.level.value == "E1"
    assert result.spatial_delivery.requires_bake is True
    assert any("E1" in warning for warning in result.warnings)


def test_insta360_to_insta360_reports_e2_native_reframe(tmp_path):
    result = InteropEngine().convert(
        FIXTURES / "projects/insta360/5.0/windows/basic_move/basic_move.insprj",
        tmp_path / "package",
        ConversionOptions(
            target_application="insta360",
            target_format="insprj",
            allow_approximate=True,
            allow_bake=True,
        ),
    )

    assert result.status == "PARTIAL"
    assert result.spatial_delivery is not None
    assert result.spatial_delivery.level.value == "E2"
    assert result.spatial_delivery.requires_bake is False
    assert result.project_file.endswith(".insprj")


def test_insta360_native_write_rejects_multi_clip_timeline(tmp_path):
    result = InteropEngine().convert(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
        tmp_path / "package",
        ConversionOptions(
            target_application="insta360",
            target_format="insprj",
            allow_approximate=True,
            allow_bake=True,
        ),
    )

    assert result.status == "BLOCKED"
    assert any("single-spherical-media" in warning for warning in result.warnings)
    assert not (tmp_path / "package").exists()


def test_insta360_to_otio_reports_e3_unverified_target(tmp_path):
    result = InteropEngine().convert(
        FIXTURES / "projects/insta360/5.0/windows/basic_move/basic_move.insprj",
        tmp_path / "package",
        ConversionOptions(
            target_application="otio",
            target_format="otio_json",
            allow_approximate=True,
            allow_bake=True,
        ),
    )

    assert result.status == "PARTIAL"
    assert result.spatial_delivery is not None
    assert result.spatial_delivery.level.value == "E3"
    assert any("UNKNOWN" in warning for warning in result.spatial_delivery.warnings)


def test_capcut_native_write_roundtrips_with_unchecked_host(tmp_path):
    result = InteropEngine().convert(
        FIXTURES / "projects/jianying/11.4/windows/basic_cut/draft_content.json",
        tmp_path / "package",
        ConversionOptions(
            target_application="capcut",
            target_format="draft_content",
            allow_approximate=True,
            allow_bake=True,
        ),
    )

    assert result.status in ("DELIVERED", "PARTIAL")
    assert result.project_file == "draft_content.json"
    assert (tmp_path / "package" / "draft_info.json").is_file()
    assert result.receipt is not None
    assert result.receipt.structural_validation == GateStatus.PASS
    assert result.receipt.semantic_validation == GateStatus.PASS
    assert any("UNCHECKED" in warning for warning in result.warnings)


def test_validate_conversion_of_generated_fcp7(tmp_path):
    engine = InteropEngine()
    source = FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"
    output = tmp_path / "package"
    result = engine.convert(
        source,
        output,
        ConversionOptions(
            target_application="premiere",
            target_format="fcp7_xml",
            allow_approximate=True,
        ),
    )
    generated = output / result.project_file

    validation = engine.validate_conversion(
        source,
        generated,
        target_application="fcp7-xml",
    )

    assert validation.structural.status == GateStatus.PASS
    assert validation.receipt.structural_validation == GateStatus.PASS


def test_diff_and_readback_identical_project(tmp_path):
    engine = InteropEngine()
    path = FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio"

    diff = engine.diff(path, path)
    readback = engine.readback(path, path, target_application="otio", apply=False)

    assert diff.operations == []
    assert readback.status == "PASS"
    assert readback.read_only is True
    assert readback.diff is not None


def test_capabilities_matrix_has_all_adapters():
    engine = InteropEngine()
    applications = {capability.application for capability in engine.capabilities()}

    assert {
        "otio",
        "fcp7-xml",
        "final-cut",
        "aaf",
        "premiere",
        "resolve",
        "jianying",
        "capcut",
        "insta360",
        "dji",
    }.issubset(applications)
    assert "spatial.camera" in engine.feature_matrix()["premiere"]
