import json
import xml.etree.ElementTree as ET

from uep.demo import create_demo_project
from uep.delivery import export_project
from uep.validation import validate_project


def test_synthetic_project_passes_g1_g2_g3_but_not_unchecked_g4(tmp_path):
    context = create_demo_project(
        tmp_path / "demo.uep",
        width=64,
        height=64,
        frame_rate=2,
        duration_ns=2_000_000_000,
    )

    proof = validate_project(context.project)

    assert proof["gates"]["schema_integrity"] == "PASS"
    assert proof["gates"]["structural_roundtrip"] == "PASS"
    assert proof["gates"]["visual_parity"] == "PASS"
    assert proof["gates"]["host_verification"] == "UNCHECKED"
    assert proof["overall"] == "PARTIAL"
    assert proof["visual_metrics"]


def test_premiere_and_resolve_exports_roundtrip(tmp_path):
    context = create_demo_project(
        tmp_path / "demo.uep",
        width=64,
        height=64,
        frame_rate=30,
        duration_ns=2_000_000_000,
    )

    for target, suffix in (("resolve", "otio"), ("premiere", "xml"), ("final-cut", "fcpxml")):
        output = tmp_path / f"delivery.{suffix}"
        receipt = export_project(context.project, target, output)
        assert output.exists()
        assert receipt.gates.schema_integrity == "PASS"
        assert receipt.gates.structural_roundtrip == "PASS"
        assert receipt.gates.host_verification == "UNCHECKED"
        if target == "resolve":
            assert json.loads(output.read_text())["OTIO_SCHEMA"] == "Timeline.1"
        else:
            assert ET.parse(output).getroot() is not None
