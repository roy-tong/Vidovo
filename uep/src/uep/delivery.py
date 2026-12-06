from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Union

import opentimelineio as otio

from uep.project import UEPProject, _write_json
from uep.receipts import GateResults, GateStatus, SemanticMapping, TranslationReceipt
from uep.timeline import export_timeline


def _timeline_signature(timeline: otio.schema.Timeline) -> List[Dict]:
    return [
        {
            "name": clip.name,
            "start_seconds": clip.source_range.start_time.to_seconds(),
            "duration_seconds": clip.source_range.duration.to_seconds(),
        }
        for clip in timeline.find_clips()
    ]


def validate_export_roundtrip(
    project: UEPProject, target: str, output_path: Path
) -> List[Dict[str, Union[str, List[Dict]]]]:
    adapters = {"resolve": "otio_json", "premiere": "fcp_xml", "final-cut": "fcpx_xml"}
    source = otio.adapters.read_from_file(str(project.path / "timelines" / "main.otio"))
    exported = otio.adapters.read_from_file(str(output_path), adapter_name=adapters[target])
    source_signature = _timeline_signature(source)
    exported_signature = _timeline_signature(exported)
    if source_signature == exported_signature:
        return []
    return [
        {
            "error": "timeline structural diff",
            "source": source_signature,
            "exported": exported_signature,
        }
    ]


def export_project(
    project: UEPProject,
    target: str,
    output_path: Path,
    visual_status: GateStatus = GateStatus.UNCHECKED,
) -> TranslationReceipt:
    export_timeline(project, target, output_path)
    errors = validate_export_roundtrip(project, target, output_path)
    structural_status = GateStatus.PASS if not errors else GateStatus.FAIL
    semantics = [SemanticMapping(object_id="timeline", feature="timeline_range", mapping="EXACT", max_frame_error=0)]
    semantics.extend(
        SemanticMapping(object_id=shot.shot_id, feature="virtual_camera", mapping="BAKED")
        for shot in project.shots()
    )
    receipt = TranslationReceipt(
        target_application=target,
        delivery_level="E1",
        semantics=semantics,
        gates=GateResults(
            schema_integrity=GateStatus.PASS,
            structural_roundtrip=structural_status,
            visual_parity=visual_status,
            host_verification=GateStatus.UNCHECKED,
        ),
        evidence_refs=[str(output_path)] if not errors else [str(errors)],
    )
    _write_json(project.path / "receipts" / f"translation_{target}.json", receipt)
    if errors:
        raise ValueError(f"{target} structural round-trip failed: {errors}")
    return receipt
