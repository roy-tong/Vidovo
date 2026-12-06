from __future__ import annotations

from statistics import mean
from typing import List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator


class EvaluationModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class EventAnnotation(EvaluationModel):
    event_id: str
    event_type: str
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)
    subject: Optional[str] = None
    visibility: str
    highlight_level: Literal["candidate", "highlight", "reject"]
    annotation_confidence: float = Field(ge=0, le=1)
    reviewer: str

    @model_validator(mode="after")
    def validate_range(self) -> "EventAnnotation":
        if self.end_ns <= self.start_ns:
            raise ValueError("annotation range must be non-empty")
        return self


class AnnotationSet(EvaluationModel):
    schema_: Literal["uep.annotation-set/1"] = Field(default="uep.annotation-set/1", alias="schema")
    asset_id: str
    events: List[EventAnnotation]
    independent_reviewers: List[str] = Field(min_length=2)
    adjudication_status: Literal["UNREVIEWED", "RESOLVED"] = "UNREVIEWED"


class SubjectAnnotation(EvaluationModel):
    subject_id: str
    reviewer: str
    observations: List[dict]


class ShotAnnotation(EvaluationModel):
    shot_id: str
    intent: Literal["Static", "Follow", "Reveal"]
    mos: int = Field(ge=1, le=5)
    reviewer: str


class BenchmarkManifest(EvaluationModel):
    schema_: Literal["uep.benchmark-manifest/1"] = Field(default="uep.benchmark-manifest/1", alias="schema")
    asset_id: str
    source_kind: Literal["SYNTHETIC_FIXTURE", "REAL_WORLD_GOLD"]
    events: List[EventAnnotation]
    subjects: List[SubjectAnnotation]
    views: List[dict]
    shots: List[ShotAnnotation]
    independent_reviewers: List[str] = Field(min_length=2)
    adjudication_status: Literal["UNREVIEWED", "RESOLVED"]


def temporal_iou(left: Tuple[int, int], right: Tuple[int, int]) -> float:
    intersection = max(0, min(left[1], right[1]) - max(left[0], right[0]))
    union = max(left[1], right[1]) - min(left[0], right[0])
    return intersection / union if union else 0.0


def event_recall(
    annotations: List[EventAnnotation],
    candidates: List[Tuple[int, int]],
    iou_threshold: float = 0.1,
) -> float:
    if not annotations:
        raise ValueError("event recall requires annotations")
    matches = sum(
        any(temporal_iou((event.start_ns, event.end_ns), candidate) >= iou_threshold for candidate in candidates)
        for event in annotations
    )
    return matches / len(annotations)


def selected_precision(selected: List[EventAnnotation]) -> float:
    if not selected:
        raise ValueError("selected precision requires reviewed selections")
    return sum(event.highlight_level == "highlight" for event in selected) / len(selected)


PERCEPTION_METHOD_DESCRIPTIONS = {
    "A": "Direct ERP input",
    "B": "Fixed multi-view input",
    "C": "Sensor recall plus adaptive perspective",
    "D": "Active perception with multi-frame VLM",
    "E": "Spatial Graph multi-view fusion and object association",
}


def evaluate_perception_methods(annotations: List[EventAnnotation], method_results: dict) -> dict:
    if set(method_results) != set("ABCDE"):
        raise ValueError("perception benchmark requires methods A, B, C, D and E")
    versions = {result["model_version"] for result in method_results.values()}
    if len(versions) != 1:
        raise ValueError("perception comparisons must use the same VLM model version")
    methods = {}
    for method, result in method_results.items():
        methods[method] = {
            "event_recall": event_recall(annotations, result["candidates"]),
            "selected_precision": selected_precision(result["selected"]),
            "spatial_accuracy_mae_rad": mean(result["spatial_errors_rad"]) if result["spatial_errors_rad"] else None,
            "cost": result["cost"],
            "groups": result["groups"],
        }
    return {
        "schema": "uep.perception-benchmark/1",
        "model_version": versions.pop(),
        "method_descriptions": PERCEPTION_METHOD_DESCRIPTIONS,
        "methods": methods,
    }


def evaluate_shot_planning_methods(method_results: dict) -> dict:
    methods = {}
    for method, result in method_results.items():
        comparisons = result["pairwise_comparisons"]
        if comparisons <= 0:
            raise ValueError("pairwise comparisons must be positive")
        methods[method] = {
            "name": result["name"],
            "mos": mean(result["mos_scores"]),
            "pairwise_preference": result["pairwise_wins"] / comparisons,
        }
    return {"schema": "uep.shot-planning-benchmark/1", "methods": methods}
