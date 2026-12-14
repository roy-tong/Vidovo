"""Highlight quality metrics and dataset-scaffold helpers.

Metrics are split by layer so a bad final cut can be attributed to event
discovery, viewpoint choice, camera motion or editing instead of a single MOS.
"""

from __future__ import annotations

from typing import Literal, Sequence

from pydantic import Field

from agent360.highlight.contracts import (
    HighlightDocument,
    HighlightModel,
    TimeRange,
)
from agent360.highlight.taxonomy import AngleClass, CameraMove
from uep.evaluation import temporal_iou

DATASETS = ("D-S01", "D-S02", "D-S03", "D-S04", "D-S05", "D-S06")
DATASET_NAMES = {
    "D-S01": "动作高光",
    "D-S02": "动态跟随",
    "D-S03": "视角选择",
    "D-S04": "Reveal",
    "D-S05": "人物互动",
    "D-S06": "长视频剪辑",
}


class ReferenceEvent(HighlightModel):
    event_id: str
    source_range_ns: TimeRange
    peak_range_ns: TimeRange
    categories: list[str] = Field(min_length=1)
    acceptable_view_angles: list[AngleClass] = Field(default_factory=list)
    acceptable_moves: list[CameraMove] = Field(default_factory=list)
    minimum_duration_ns: int = Field(default=1, gt=0)


class ReferenceSet(HighlightModel):
    schema_: Literal["org.ovolab.vidovo.highlight-reference/1"] = Field(
        default="org.ovolab.vidovo.highlight-reference/1", alias="schema"
    )
    dataset: Literal["D-S01", "D-S02", "D-S03", "D-S04", "D-S05", "D-S06"]
    source_kind: Literal["SYNTHETIC_FIXTURE", "REAL_WORLD_GOLD"]
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer_refs: list[str] = Field(default_factory=list)
    events: list[ReferenceEvent] = Field(default_factory=list)


def _match_events(
    references: Sequence[ReferenceEvent],
    document: HighlightDocument,
    threshold: float = 0.30,
) -> dict[str, object]:
    matches: dict[str, object] = {}
    for reference in references:
        best = None
        best_iou = 0.0
        for event in document.events:
            value = temporal_iou(reference.source_range_ns, event.source_range_ns)
            if value > best_iou:
                best_iou = value
                best = event
        matches[reference.event_id] = {
            "event_id": best.event_id if best else None,
            "iou": round(best_iou, 6),
            "matched": best_iou >= threshold,
            "predicted": best,
        }
    return matches


def _peak_alignment_ns(reference: ReferenceEvent, event) -> float:
    ref_peak = (reference.peak_range_ns[0] + reference.peak_range_ns[1]) / 2
    predicted = next((phase for phase in event.phases if phase.phase == "peak"), None)
    if predicted is None:
        return float("inf")
    predicted_peak = (predicted.start_ns + predicted.end_ns) / 2
    return abs(predicted_peak - ref_peak)


def evaluate_document(
    document: HighlightDocument,
    references: Sequence[ReferenceEvent],
    *,
    source_kind: str = "SYNTHETIC_FIXTURE",
) -> dict:
    """Evaluate a document against multiple acceptable reference events."""
    if not references:
        return {
            "status": "UNCHECKED",
            "reason": "no reference events",
            "candidate_recall": None,
            "selected_precision": None,
        }
    matches = _match_events(references, document)
    matched_refs = [value for value in matches.values() if value["matched"]]
    selected = [highlight for highlight in document.highlights if highlight.selection == "selected"]
    selected_event_ids = {highlight.event_id for highlight in selected}
    matched_event_ids = {
        value["predicted"].event_id
        for value in matched_refs
        if value["predicted"] is not None
    }
    true_positive = selected_event_ids & matched_event_ids
    candidate_recall = len(matched_refs) / len(references)
    selected_precision = len(true_positive) / len(selected) if selected else 0.0
    temporal_scores = [
        float(value["iou"]) for value in matched_refs if value["iou"] > 0
    ]
    peak_errors = [
        _peak_alignment_ns(reference, matches[reference.event_id]["predicted"])
        for reference in references
        if matches[reference.event_id]["matched"]
        and matches[reference.event_id]["predicted"] is not None
    ]
    selected_shots = [shot for shot in document.shots if shot.shot_id in {
        cut.shot_id for cut in document.edit_plan.cuts
    }]
    viewpoint_quality = (
        sum(shot.quality.score for shot in selected_shots if shot.quality) / len(selected_shots)
        if selected_shots else 0.0
    )
    motion_pass = (
        sum(
            1
            for shot in selected_shots
            if shot.camera_path and shot.camera_path.status in ("PASS", "PASS_WITH_GAP")
        )
        / len(selected_shots)
        if selected_shots else 0.0
    )
    categories = {
        category
        for highlight in selected
        for category in highlight.categories
    }
    diversity = len(categories) / len(selected) if selected else 0.0
    report = {
        "schema": "org.ovolab.vidovo.highlight-metrics/1",
        "dataset": "REFERENCE",
        "source_kind": source_kind,
        "status": "UNCHECKED",
        "candidate_recall": round(candidate_recall, 6),
        "selected_precision": round(selected_precision, 6),
        "temporal_iou": round(sum(temporal_scores) / len(temporal_scores), 6) if temporal_scores else 0.0,
        "peak_alignment_ns": round(sum(peak_errors) / len(peak_errors), 2) if peak_errors else None,
        "viewpoint_quality": round(viewpoint_quality, 4),
        "motion_pass_rate": round(motion_pass, 4),
        "diversity_ratio": round(diversity, 4),
        "selected_count": len(selected),
        "reference_count": len(references),
        "matched_reference_ids": sorted(
            reference.event_id
            for reference in references
            if matches[reference.event_id]["matched"]
        ),
        "matched_event_ids": sorted(matched_event_ids),
        "critic_status": document.critic.status,
        "edit_status": document.edit_plan.status,
    }
    if source_kind != "REAL_WORLD_GOLD":
        report["reason"] = "synthetic or unverified reference; never satisfies a real Gold Gate"
        return report
    gates = (
        candidate_recall >= 0.90
        and selected_precision >= 0.80
        and viewpoint_quality >= 65.0
        and motion_pass >= 0.60
    )
    report["status"] = "PASS" if gates else "FAIL"
    return report


def benchmark_scaffold(dataset: str) -> dict:
    """Return an explicit empty scaffold; no synthetic case may claim real-world recall."""
    if dataset not in DATASETS:
        raise ValueError("dataset must be one of " + ", ".join(DATASETS))
    return {
        "schema": "org.ovolab.vidovo.highlight-reference/1",
        "dataset": dataset,
        "dataset_name": DATASET_NAMES[dataset],
        "source_kind": "SYNTHETIC_FIXTURE",
        "source_sha256": "0" * 64,
        "reviewer_refs": [],
        "events": [],
        "status": "UNCHECKED",
        "notes": [
            "Add two independent human reviewers and a real 360 source before claiming recall or precision.",
            "Candidate Recall and Selected Precision must be reported separately.",
        ],
    }
