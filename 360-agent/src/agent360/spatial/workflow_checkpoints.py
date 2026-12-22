"""Sequence consistency evaluation and render checkpoint proof persistence."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from uep.project import UEPProject
from uep.project_delivery import reconcile_project_shots
from uep.validation import validate_project

NAMESPACE = "org.ovolab.vidovo"

def _has_perceptual_metrics(metric: dict) -> bool:
    sharpness = metric.get("sharpness") or {}
    motion = metric.get("motion") or {}
    completeness = metric.get("completeness") or {}
    return (
        "minimum" in sharpness
        and "mean" in sharpness
        and "max_angular_speed_rad_s" in motion
        and "min_subject_completeness" in completeness
    )


def _perceptual_gate(metrics: list[dict], expected_count: int) -> str:
    if any(metric.get("status") == "FAIL" for metric in metrics):
        return "FAIL"
    actual = [metric for metric in metrics if _has_perceptual_metrics(metric)]
    if not actual or len(actual) != expected_count:
        return "UNCHECKED"
    if any(metric.get("status") == "WARNING" for metric in actual):
        return "WARNING"
    return "PASS" if all(metric.get("status") == "PASS" for metric in actual) else "UNCHECKED"


def _otio_clip_names(node) -> list[str]:
    if isinstance(node, dict):
        names = []
        if str(node.get("OTIO_SCHEMA", "")).startswith("Clip") and node.get("name"):
            names.append(node["name"])
        for value in node.values():
            names.extend(_otio_clip_names(value))
        return names
    if isinstance(node, list):
        names = []
        for value in node:
            names.extend(_otio_clip_names(value))
        return names
    return []


def _otio_clip_durations(node) -> dict[str, int]:
    if isinstance(node, dict):
        durations = {}
        source_range = node.get("source_range") or {}
        duration = source_range.get("duration") or {}
        if (
            str(node.get("OTIO_SCHEMA", "")).startswith("Clip")
            and node.get("name")
            and isinstance(duration.get("value"), (int, float))
        ):
            durations[node["name"]] = int(duration["value"])
        for value in node.values():
            durations.update(_otio_clip_durations(value))
        return durations
    if isinstance(node, list):
        durations = {}
        for value in node:
            durations.update(_otio_clip_durations(value))
        return durations
    return {}


def _durations_within_one_frame(expected: dict[str, int], actual: dict[str, int]) -> bool:
    return set(expected) == set(actual) and all(
        abs(expected[shot_id] - actual[shot_id]) <= 1 for shot_id in expected
    )


def evaluate_sequence_consistency(
    project: UEPProject,
    shots: list[dict],
    exports: dict[str, str],
    *,
    include_nle: bool,
) -> dict:
    try:
        sequence_plan = project.read_extension(NAMESPACE, "sequence_plan")
    except FileNotFoundError:
        sequence_plan = None
    expected = (
        [cut["shot_id"] for cut in sequence_plan.get("cuts", [])]
        if sequence_plan is not None
        else [shot["shot_id"] for shot in shots]
    )
    rendered = [shot["shot_id"] for shot in shots]
    timeline_path = project.path / project.manifest.timeline
    timeline_ids = (
        _otio_clip_names(json.loads(timeline_path.read_text(encoding="utf-8")))
        if timeline_path.is_file()
        else []
    )
    checks = {
        "timeline_exists": timeline_path.is_file(),
        "plan_equals_render": expected == rendered,
        "render_equals_timeline": rendered == timeline_ids,
    }
    details = {
        "expected_shot_ids": expected,
        "rendered_shot_ids": rendered,
        "timeline_shot_ids": timeline_ids,
    }
    durations = {}
    for shot in shots:
        recipe = shot.get("recipe") or {}
        source_range = recipe.get("source_range_ns")
        frame_rate_num = recipe.get("frame_rate_num")
        frame_rate_den = recipe.get("frame_rate_den")
        if source_range and frame_rate_num and frame_rate_den:
            durations[shot["shot_id"]] = round(
                (source_range[1] - source_range[0]) * frame_rate_num
                / (1_000_000_000 * frame_rate_den)
            )
        else:
            durations[shot["shot_id"]] = int(shot.get("frame_count", 0))
    exports_detail = {}
    for target, path in exports.items():
        export_path = Path(path)
        if not export_path.is_file():
            checks[f"{target}_export_exists"] = False
            continue
        if target == "resolve":
            payload = json.loads(export_path.read_text(encoding="utf-8"))
            export_ids = _otio_clip_names(payload)
            export_durations = _otio_clip_durations(payload)
        elif target == "premiere":
            root = ET.parse(export_path).getroot()
            clipitems = root.findall(".//media/video/track/clipitem")
            export_ids = [item.findtext("name") for item in clipitems]
            export_durations = {
                item.findtext("name"): int(item.findtext("out")) - int(item.findtext("in"))
                for item in clipitems
                if item.findtext("name")
                and item.findtext("in") is not None
                and item.findtext("out") is not None
            }
        else:
            continue
        checks[f"plan_equals_{target}_export"] = expected == export_ids
        checks[f"{target}_durations_within_one_frame"] = _durations_within_one_frame(
            durations, export_durations
        )
        exports_detail[target] = {
            "path": str(export_path),
            "shot_ids": export_ids,
            "durations_frames": export_durations,
        }
    if include_nle:
        checks["nle_exports_present"] = set(exports) == {"premiere", "resolve"}
    report = {
        "schema": "org.ovolab.vidovo.sequence-consistency/1",
        "status": "PASS" if checks and all(checks.values()) else "FAIL",
        "checks": checks,
        **details,
        "plan_durations_frames": durations,
        "exports": exports_detail,
        "source": "sequence_plan" if sequence_plan is not None else "shot_selection",
    }
    receipt_path = project.path / "receipts" / "sequence_consistency.json"
    receipt_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    report["receipt_path"] = str(receipt_path)
    return report


def _shot_checkpoint_proof(project: UEPProject, shots: list[dict]) -> dict:
    technical_metrics = [
        {**shot["quality"]["technical"], "shot_id": shot["shot_id"]}
        for shot in shots
    ]
    visual_metrics = [
        {**shot["quality"]["visual"], "shot_id": shot["shot_id"]}
        for shot in shots
    ]
    perceptual_metrics = [
        {**shot["quality"]["perceptual"], "shot_id": shot["shot_id"]}
        for shot in shots
        if shot["quality"].get("perceptual", {}).get("status") != "UNCHECKED"
    ]

    def gate(metrics: list[dict]) -> str:
        if not metrics:
            return "UNCHECKED"
        return "FAIL" if any(value["status"] != "PASS" for value in metrics) else "PASS"

    gates = {
        "schema_integrity": "UNCHECKED",
        "structural_roundtrip": "UNCHECKED",
        "technical_qa": gate(technical_metrics),
        "visual_parity": gate(visual_metrics),
        "perceptual_qa": _perceptual_gate(perceptual_metrics, len(shots)),
        "editorial_qa": "UNCHECKED",
        "host_verification": "UNCHECKED",
    }
    return {
        "schema": "uep.proof-bundle/1",
        "project_id": project.manifest.project_id,
        "gates": gates,
        "overall": "FAIL" if "FAIL" in gates.values() else "PARTIAL",
        "integrity_errors": [],
        "structural_errors": [],
        "technical_errors": [
            f"{shot['shot_id']}: {shot.get('error')}"
            for shot in shots
            if shot["quality"]["technical"]["status"] != "PASS"
        ],
        "technical_metrics": technical_metrics,
        "visual_errors": [
            f"{shot['shot_id']}: {shot.get('error')}"
            for shot in shots
            if shot["quality"]["visual"]["status"] != "PASS"
        ],
        "visual_metrics": visual_metrics,
        "perceptual_errors": [
            f"{metric['shot_id']}: deterministic perceptual QA failed"
            for metric in perceptual_metrics
            if metric["status"] == "FAIL"
        ],
        "perceptual_warnings": [
            warning
            for metric in perceptual_metrics
            for warning in metric.get("warnings", [])
        ],
        "perceptual_metrics": perceptual_metrics,
        "host_verification_reason": "No supported NLE host application was detected or invoked.",
        "evidence_refs": [
            "manifest.json",
            "assets/registry.json",
            "assets/representations.json",
            "timelines/main.otio",
            "bindings/shot_media_map.json",
        ],
    }


def _overlay_shot_perceptual_qa(proof: dict, shots: list[dict]) -> dict:
    current = [
        {**shot["quality"]["perceptual"], "shot_id": shot["shot_id"]}
        for shot in shots
        if shot["quality"].get("perceptual", {}).get("status") != "UNCHECKED"
    ]
    if not current:
        return proof
    current_gate = _perceptual_gate(current, len(shots))
    if proof["gates"].get("perceptual_qa") != "FAIL":
        proof["gates"]["perceptual_qa"] = current_gate
    existing = {
        metric["shot_id"]: metric
        for metric in proof.get("perceptual_metrics", [])
        if metric.get("shot_id") not in {value["shot_id"] for value in current}
    }
    proof["perceptual_metrics"] = [*existing.values(), *current]
    proof["perceptual_errors"] = [
        f"{metric['shot_id']}: deterministic perceptual QA failed"
        for metric in proof["perceptual_metrics"]
        if metric["status"] == "FAIL"
    ]
    proof["perceptual_warnings"] = [
        warning
        for metric in proof["perceptual_metrics"]
        for warning in metric.get("warnings", [])
    ]
    proof["overall"] = "FAIL" if "FAIL" in proof["gates"].values() else "PARTIAL"
    return proof


def _persist_render_checkpoint(
    project: UEPProject,
    payload: dict,
    shots: list[dict],
    selected_count: int,
    include_nle: bool,
    exports: dict | None = None,
    full_qa: bool = True,
    validated_proof: dict | None = None,
) -> tuple[str, dict, str]:
    successful = [shot for shot in shots if shot["render_status"] == "RENDERED"]
    failed = [shot for shot in shots if shot["render_status"] == "FAILED"]
    status = (
        "DELIVERED"
        if full_qa and selected_count > 0 and len(successful) == selected_count and not failed
        else "PARTIAL"
    )
    payload["render_status"] = status
    payload["rendered_shot_ids"] = [shot["shot_id"] for shot in successful]
    payload["shot_results"] = [
        {
            "shot_id": shot["shot_id"],
            "review_id": shot.get("review_id"),
            "render_status": shot["render_status"],
            "error": shot.get("error"),
            "output": shot.get("output") if shot["render_status"] == "RENDERED" else None,
            "sha256": shot.get("sha256") if shot["render_status"] == "RENDERED" else None,
            "discarded_output": shot.get("discarded_output"),
            "discarded_sha256": shot.get("discarded_sha256"),
        }
        for shot in shots
    ]
    project.save_extension(NAMESPACE, "shot_plans", payload)
    if full_qa and successful:
        reconcile_project_shots(project, [shot["shot_id"] for shot in successful])
    proof = validated_proof or (
        validate_project(project, measured_shots=shots)
        if full_qa and successful
        else _shot_checkpoint_proof(project, shots)
    )
    proof = _overlay_shot_perceptual_qa(proof, shots)
    required_gates = ("schema_integrity", "structural_roundtrip", "technical_qa", "visual_parity")
    perceptual_gate = proof["gates"].get("perceptual_qa")
    if full_qa and (
        any(proof["gates"][gate] != "PASS" for gate in required_gates)
        or perceptual_gate not in ("PASS", "WARNING")
    ):
        status = "PARTIAL"
        payload["render_status"] = status
        project.save_extension(NAMESPACE, "shot_plans", payload)
    proof["render_status"] = status
    proof["render_errors"] = [
        {"shot_id": shot["shot_id"], "error": shot.get("error")} for shot in failed
    ]
    for name in ("validation.json", "proof_bundle.json"):
        (project.path / "receipts" / name).write_text(
            json.dumps(proof, indent=2) + "\n",
            encoding="utf-8",
        )
    (project.path / "receipts" / "render_results.json").write_text(
        json.dumps({"schema": "org.ovolab.vidovo.render-results/1", "shots": shots}, indent=2) + "\n",
        encoding="utf-8",
    )
    receipt = {
        "schema": "org.ovolab.vidovo.spatial-render-delivery/1",
        "status": status,
        "shot_count": len(successful),
        "failed_shot_count": len(failed),
        "shot_ids": [shot["shot_id"] for shot in successful],
        "failed_shot_ids": [shot["shot_id"] for shot in failed],
        "shot_results": payload["shot_results"],
        "include_nle": include_nle,
        "exports": {target: str(path) for target, path in (exports or {}).items()},
        "proof": str(project.path / "receipts" / "proof_bundle.json"),
    }
    receipt_path = project.path / "receipts" / "spatial_render_delivery.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return status, proof, str(receipt_path)

