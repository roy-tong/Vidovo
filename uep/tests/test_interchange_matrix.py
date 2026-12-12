"""Exhaustive source × target interoperability matrix.

This is intentionally broader than a single happy path.  Every supported
source is translated into every target format; unsupported native writers must
return ``BLOCKED`` with a reason instead of raising or silently degrading.
"""

import json
from pathlib import Path

import pytest

from uep.interchange.pipeline import ConversionOptions, InteropEngine

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures/interchange"
SOURCES = {
    "premiere": FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj",
    "resolve": FIXTURES / "projects/resolve/19.0/windows/basic_cut/basic_cut.drt",
    "fcp7-xml": FIXTURES / "projects/fcp7/legacy/basic_cut/basic_cut.xml",
    "fcpxml": FIXTURES / "projects/fcpxml/1.10/basic_cut/basic_cut.fcpxml",
    "otio": FIXTURES / "projects/otio/0.18/basic_cut/basic_cut.otio",
    "jianying": FIXTURES / "projects/jianying/11.4/windows/basic_cut/draft_content.json",
    "capcut": FIXTURES / "projects/capcut/5.0/windows/basic_cut/draft_content.json",
    "insta360": FIXTURES / "projects/insta360/5.0/windows/basic_move/basic_move.insprj",
}

TARGETS = [
    ("premiere", "fcp7_xml"),
    ("premiere", "fcpxml"),
    ("premiere", "otio_json"),
    ("premiere", "prproj"),
    ("resolve", "otio_json"),
    ("resolve", "fcpxml"),
    ("resolve", "fcp7_xml"),
    ("resolve", "drt"),
    ("resolve", "drp"),
    ("final-cut", "fcpxml"),
    ("otio", "otio_json"),
    ("otio", "otioz"),
    ("fcp7-xml", "fcp7_xml"),
    ("jianying", "draft_content"),
    ("capcut", "draft_content"),
    ("insta360", "insprj"),
    ("aaf", "aaf"),
    ("dji", "dji_panorama"),
]

NATIVE_BLOCKED = {
    ("premiere", "prproj"),
    ("resolve", "drt"),
    ("resolve", "drp"),
    ("aaf", "aaf"),
}

# OTIOZ is a self-contained media bundle.  The synthetic fixtures have no
# local media, so the writer correctly refuses instead of producing a bundle
# with missing media.  A real-media OTIOZ roundtrip is covered separately.
MEDIA_REQUIRED_BLOCKED = {("otio", "otioz")}


def _expected(source: str, target: str, target_format: str) -> set[str]:
    if (target, target_format) in NATIVE_BLOCKED | MEDIA_REQUIRED_BLOCKED:
        return {"BLOCKED"}
    if target == "insta360" and source != "insta360":
        return {"BLOCKED"}
    if target == "dji" and source != "insta360":
        return {"BLOCKED"}
    return {"DELIVERED", "PARTIAL"}


@pytest.mark.parametrize("source_id", sorted(SOURCES))
def test_every_source_reaches_every_target_without_crash(source_id, tmp_path):
    engine = InteropEngine()
    source = SOURCES[source_id]
    analysis = engine.analyze(source)
    assert analysis.status == "ANALYZED", analysis.warnings

    for target, target_format in TARGETS:
        with __import__("tempfile").TemporaryDirectory() as directory:
            result = engine.convert(
                source,
                Path(directory) / "package",
                ConversionOptions(
                    target_application=target,
                    target_format=target_format,
                    allow_approximate=True,
                    allow_bake=True,
                ),
            )
        expected = _expected(source_id, target, target_format)
        assert result.status in expected, (
            source_id,
            target,
            target_format,
            result.status,
            result.warnings,
        )
        if result.status in ("DELIVERED", "PARTIAL"):
            assert result.receipt is not None
            assert result.receipt.structural_validation.value in ("PASS", "UNCHECKED")
            assert result.receipt.semantic_validation.value in ("PASS", "UNCHECKED")
        else:
            assert result.warnings, (source_id, target, target_format)


def test_dji_and_aaf_sources_are_research_only(tmp_path):
    engine = InteropEngine()
    dji = tmp_path / "sample.dji"
    dji.write_text('{"dji": "mimo"}', encoding="utf-8")
    aaf = tmp_path / "sample.aaf"
    aaf.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)

    for source in (dji, aaf):
        analysis = engine.analyze(source)
        assert analysis.status in ("RESEARCH_ONLY", "UNSUPPORTED", "BLOCKED")
        result = engine.convert(
            source,
            tmp_path / f"{source.stem}-out",
            ConversionOptions(target_application="premiere", target_format="fcp7_xml"),
        )
        assert result.status in ("RESEARCH_ONLY", "UNSUPPORTED", "BLOCKED")
        assert result.warnings


def test_capcut_native_target_roundtrips_through_parser(tmp_path):
    result = InteropEngine().convert(
        SOURCES["capcut"],
        tmp_path / "capcut-package",
        ConversionOptions(
            target_application="capcut",
            target_format="draft_content",
            allow_approximate=True,
            allow_bake=True,
        ),
    )

    assert result.status in ("DELIVERED", "PARTIAL")
    generated = tmp_path / "capcut-package" / "draft_content.json"
    assert generated.is_file()
    analysis = InteropEngine().analyze(generated)
    assert analysis.status == "ANALYZED"
    assert analysis.source_adapter == "capcut"
    assert len(analysis.project.all_clips()) == 4


def test_dji_insta360_panorama_roundtrip(tmp_path):
    engine = InteropEngine()
    dji_package = tmp_path / "dji-package"
    converted = engine.convert(
        SOURCES["insta360"],
        dji_package,
        ConversionOptions(
            target_application="dji",
            target_format="dji_panorama",
            allow_approximate=True,
            allow_bake=True,
        ),
    )
    assert converted.status in ("DELIVERED", "PARTIAL")
    handoff = dji_package / "dji_panorama.json"
    assert handoff.is_file()
    assert converted.receipt is not None
    assert converted.receipt.structural_validation.value == "PASS"
    assert converted.receipt.semantic_validation.value == "PASS"

    analysis = engine.analyze(handoff)
    assert analysis.status == "ANALYZED"
    assert analysis.source_adapter == "dji"
    assert len(analysis.project.spatial_trajectories) == 1

    insta360_package = tmp_path / "insta360-package"
    back = engine.convert(
        handoff,
        insta360_package,
        ConversionOptions(
            target_application="insta360",
            target_format="insprj",
            allow_approximate=True,
            allow_bake=True,
        ),
    )
    assert back.status in ("DELIVERED", "PARTIAL")
    assert back.project_file.endswith(".insprj")
    assert back.receipt is not None
    assert back.receipt.structural_validation.value == "PASS"
    assert back.receipt.semantic_validation.value == "PASS"


def test_dji_panorama_handoff_converts_to_all_flat_targets(tmp_path):
    engine = InteropEngine()
    converted = engine.convert(
        SOURCES["insta360"],
        tmp_path / "dji",
        ConversionOptions(
            target_application="dji",
            target_format="dji_panorama",
            allow_approximate=True,
            allow_bake=True,
        ),
    )
    handoff = tmp_path / "dji" / "dji_panorama.json"
    assert converted.status in ("DELIVERED", "PARTIAL")
    for target, target_format in (
        ("premiere", "fcp7_xml"),
        ("resolve", "otio_json"),
        ("final-cut", "fcpxml"),
        ("otio", "otio_json"),
        ("jianying", "draft_content"),
        ("capcut", "draft_content"),
    ):
        with __import__("tempfile").TemporaryDirectory() as directory:
            result = engine.convert(
                handoff,
                Path(directory) / "package",
                ConversionOptions(
                    target_application=target,
                    target_format=target_format,
                    allow_approximate=True,
                    allow_bake=True,
                ),
            )
        assert result.status in ("DELIVERED", "PARTIAL"), (target, result.warnings)
        assert result.receipt is not None
        assert result.receipt.structural_validation.value == "PASS"
        assert result.receipt.semantic_validation.value == "PASS"


def test_insta360_single_clip_target_is_the_only_native_shape(tmp_path):
    result = InteropEngine().convert(
        SOURCES["insta360"],
        tmp_path / "insta360-package",
        ConversionOptions(
            target_application="insta360",
            target_format="insprj",
            allow_approximate=True,
            allow_bake=True,
        ),
    )

    assert result.status in ("DELIVERED", "PARTIAL")
    assert result.project_file.endswith(".insprj")


def test_all_adapter_capabilities_are_declared():
    from uep.interchange.adapters import default_adapter_registry

    capabilities = {
        value.application: value for value in default_adapter_registry().capabilities()
    }
    for application in (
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
    ):
        assert application in capabilities
        assert capabilities[application].formats
