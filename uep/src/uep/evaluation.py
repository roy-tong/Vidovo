from __future__ import annotations

from enum import Enum
from statistics import mean
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator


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


SourceKind = Literal["SYNTHETIC_FIXTURE", "REAL_WORLD_GOLD"]
LayerName = Literal["L0", "L1", "L2", "L3"]
GateMetricStatus = Literal["PASS", "WARNING", "FAIL", "UNCHECKED"]


class TemporalAcceptableRange(EvaluationModel):
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_non_empty_range(self) -> "TemporalAcceptableRange":
        if self.end_ns <= self.start_ns:
            raise ValueError("acceptable range must be non-empty")
        return self


class ReferenceOutcome(EvaluationModel):
    """A reviewed reference result, not a single gold video.

    The acceptable outcome is represented by one or more temporal ranges,
    excellent shots and explicitly unacceptable errors. A reference edit can
    therefore accept several valid cuts instead of forcing one exact timeline.
    """

    acceptable_ranges: List[TemporalAcceptableRange] = Field(min_length=1)
    excellent_shot_ids: List[str] = Field(default_factory=list)
    unacceptable_errors: List[str] = Field(default_factory=list)
    adjudication_status: Literal["UNREVIEWED", "RESOLVED"] = "UNREVIEWED"
    source_kind: SourceKind = "SYNTHETIC_FIXTURE"
    reviewer: Optional[str] = Field(default=None, min_length=1)
    provenance: Optional[str] = Field(default=None, min_length=1)
    evidence: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_provenance(self) -> "ReferenceOutcome":
        if self.source_kind == "REAL_WORLD_GOLD":
            if not self.provenance:
                raise ValueError("real-world reference outcome requires provenance")
            if not self.reviewer:
                raise ValueError("real-world reference outcome requires a reviewer")
            if self.adjudication_status != "RESOLVED":
                raise ValueError("real-world reference outcome must be RESOLVED")
            if _claims_synthetic_fixture(self.provenance):
                raise ValueError("real-world reference outcome cannot claim SYNTHETIC_FIXTURE provenance")
        if self.source_kind == "SYNTHETIC_FIXTURE" and _claims_real_world_gold(self.provenance):
            raise ValueError("synthetic reference outcome cannot claim REAL_WORLD_GOLD provenance")
        return self


class PairwisePreference(str, Enum):
    BETTER = "BETTER"
    SAME = "SAME"
    WORSE = "WORSE"
    LEFT_BETTER = "LEFT_BETTER"
    RIGHT_BETTER = "RIGHT_BETTER"
    TIE = "TIE"


class PairwiseComparison(EvaluationModel):
    left_system: str = Field(
        min_length=1,
        validation_alias=AliasChoices("left_system", "left"),
    )
    right_system: str = Field(
        min_length=1,
        validation_alias=AliasChoices("right_system", "right"),
    )
    preference: PairwisePreference
    reviewer: str = Field(min_length=1)
    evidence: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_distinct_systems(self) -> "PairwiseComparison":
        if self.left_system == self.right_system:
            raise ValueError("pairwise comparison requires two distinct systems")
        return self

    @property
    def left_outcome(self) -> Literal["win", "loss", "tie"]:
        return _LEFT_OUTCOME[self.preference]


_LEFT_OUTCOME = {
    PairwisePreference.BETTER: "win",
    PairwisePreference.LEFT_BETTER: "win",
    PairwisePreference.SAME: "tie",
    PairwisePreference.TIE: "tie",
    PairwisePreference.WORSE: "loss",
    PairwisePreference.RIGHT_BETTER: "loss",
}

_FLIPPED_OUTCOME = {"win": "loss", "loss": "win", "tie": "tie"}


def summarize_pairwise(
    records: List,
    system: Optional[str] = None,
    *,
    source_kind: Optional[SourceKind] = None,
    provenance: Optional[str] = None,
) -> dict:
    """Summarize pairwise preferences without dropping ties.

    Every record is read from its left system's perspective. When ``system`` is
    supplied, records where that system appears on the right are flipped, so a
    ``RIGHT_BETTER`` record is never counted as a win for the left system.
    Without ``system``, a single shared left (or right) system is inferred; mixed
    orientations are rejected instead of being silently misread.
    """

    source_kind = _validate_source_kind(source_kind)
    provenance = provenance or None
    _validate_source_provenance(source_kind, provenance, "pairwise summary")

    comparisons = [
        record if isinstance(record, PairwiseComparison) else PairwiseComparison.model_validate(record)
        for record in records
    ]

    if system is None and comparisons:
        left_systems = {comparison.left_system for comparison in comparisons}
        right_systems = {comparison.right_system for comparison in comparisons}
        if len(left_systems) == 1:
            system = next(iter(left_systems))
        elif len(right_systems) == 1:
            system = next(iter(right_systems))
        else:
            raise ValueError("mixed left/right orders require an explicit system=...")

    wins = losses = ties = 0
    for comparison in comparisons:
        if system == comparison.left_system:
            outcome = comparison.left_outcome
        elif system == comparison.right_system:
            outcome = _FLIPPED_OUTCOME[comparison.left_outcome]
        else:
            raise ValueError(
                f"system {system!r} is not part of pairwise comparison "
                f"{comparison.left_system!r} vs {comparison.right_system!r}"
            )
        if outcome == "win":
            wins += 1
        elif outcome == "loss":
            losses += 1
        else:
            ties += 1

    total = len(comparisons)
    decisive = wins + losses
    return {
        "schema": "uep.pairwise-summary/1",
        "system": system,
        "comparisons": total,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "decisive_comparisons": decisive,
        "win_rate_including_ties": wins / total if total else None,
        "win_rate_excluding_ties": wins / decisive if decisive else None,
        "reviewers": sorted({comparison.reviewer for comparison in comparisons}),
        "source_kind": source_kind,
        "provenance": provenance,
        "status": "CHECKED" if total else "UNCHECKED",
    }


def _claims_real_world_gold(provenance: Optional[str]) -> bool:
    return bool(provenance) and provenance.strip().upper() == "REAL_WORLD_GOLD"


def _claims_synthetic_fixture(provenance: Optional[str]) -> bool:
    return bool(provenance) and provenance.strip().upper() == "SYNTHETIC_FIXTURE"


def _validate_source_kind(source_kind: Optional[str]) -> Optional[SourceKind]:
    if source_kind is None:
        return None
    if source_kind not in ("SYNTHETIC_FIXTURE", "REAL_WORLD_GOLD"):
        raise ValueError("source_kind must be SYNTHETIC_FIXTURE or REAL_WORLD_GOLD")
    return source_kind


def _validate_source_provenance(
    source_kind: Optional[SourceKind],
    provenance: Optional[str],
    label: str,
) -> None:
    if source_kind == "SYNTHETIC_FIXTURE" and _claims_real_world_gold(provenance):
        raise ValueError(f"synthetic {label} cannot claim REAL_WORLD_GOLD provenance")
    if source_kind == "REAL_WORLD_GOLD" and _claims_synthetic_fixture(provenance):
        raise ValueError(f"real-world {label} cannot claim SYNTHETIC_FIXTURE provenance")


class ProductGateMetric(EvaluationModel):
    name: str = Field(min_length=1)
    value: Optional[float] = None
    status: GateMetricStatus = "UNCHECKED"
    sample_size: Optional[int] = Field(default=None, ge=0)
    provenance: Optional[str] = Field(default=None, min_length=1)
    source_kind: Optional[SourceKind] = None
    reviewer: Optional[str] = Field(default=None, min_length=1)
    evidence: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_checked_metric(self) -> "ProductGateMetric":
        _validate_source_provenance(self.source_kind, self.provenance, "metric")
        if self.status == "UNCHECKED":
            return self
        if self.value is None:
            raise ValueError("checked metric requires a value")
        if self.sample_size is None or self.sample_size <= 0:
            raise ValueError("checked metric requires a positive sample_size")
        if not self.provenance:
            raise ValueError("checked metric requires provenance")
        if not self.reviewer:
            raise ValueError("checked metric requires a reviewer")
        return self


class ProductGateLayer(EvaluationModel):
    metrics: List[ProductGateMetric] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_unique_metric_names(self) -> "ProductGateLayer":
        names = [metric.name for metric in self.metrics]
        if len(names) != len(set(names)):
            raise ValueError("metric names must be unique within a layer")
        return self

    def metric(self, name: str) -> Optional[ProductGateMetric]:
        return next((metric for metric in self.metrics if metric.name == name), None)

    def status(self) -> GateMetricStatus:
        checked = [metric for metric in self.metrics if metric.status != "UNCHECKED"]
        if not checked:
            return "UNCHECKED"
        statuses = {metric.status for metric in checked}
        if "FAIL" in statuses:
            return "FAIL"
        if "WARNING" in statuses:
            return "WARNING"
        if len(checked) == len(self.metrics) and statuses == {"PASS"}:
            return "PASS"
        return "WARNING"


def _empty_product_gate_layers() -> Dict[LayerName, ProductGateLayer]:
    return {name: ProductGateLayer() for name in ("L0", "L1", "L2", "L3")}


class ProductGateReport(EvaluationModel):
    schema_: Literal["uep.product-gates/1"] = Field(
        default="uep.product-gates/1", alias="schema"
    )
    source_kind: SourceKind = "SYNTHETIC_FIXTURE"
    layers: Dict[LayerName, ProductGateLayer] = Field(default_factory=_empty_product_gate_layers)
    reviewer: Optional[str] = Field(default=None, min_length=1)
    provenance: Optional[str] = Field(default=None, min_length=1)
    evidence: List[str] = Field(default_factory=list)
    adjudication_status: Literal["UNREVIEWED", "RESOLVED"] = "UNREVIEWED"

    @model_validator(mode="after")
    def validate_layer_names_and_provenance(self) -> "ProductGateReport":
        missing = [name for name in ("L0", "L1", "L2", "L3") if name not in self.layers]
        if missing:
            raise ValueError(f"product gate report requires layers: {', '.join(missing)}")
        if self.source_kind == "REAL_WORLD_GOLD":
            if not self.provenance:
                raise ValueError("real-world product gate report requires provenance")
            if not self.reviewer:
                raise ValueError("real-world product gate report requires a reviewer")
            if _claims_synthetic_fixture(self.provenance):
                raise ValueError(
                    "real-world product gate report cannot claim SYNTHETIC_FIXTURE provenance"
                )
        else:
            if _claims_real_world_gold(self.provenance):
                raise ValueError(
                    "synthetic product gate report cannot claim REAL_WORLD_GOLD provenance"
                )
        for layer in self.layers.values():
            for metric in layer.metrics:
                if self.source_kind == "SYNTHETIC_FIXTURE":
                    if metric.source_kind == "REAL_WORLD_GOLD" or _claims_real_world_gold(
                        metric.provenance
                    ):
                        raise ValueError(
                            f"metric {metric.name!r} in a synthetic report cannot claim REAL_WORLD_GOLD"
                        )
                else:
                    if metric.source_kind == "SYNTHETIC_FIXTURE" or _claims_synthetic_fixture(
                        metric.provenance
                    ):
                        raise ValueError(
                            f"metric {metric.name!r} cannot be SYNTHETIC_FIXTURE in a real-world "
                            "report; checked metrics must be REAL_WORLD_GOLD"
                        )
                    if metric.status != "UNCHECKED" and metric.source_kind != "REAL_WORLD_GOLD":
                        raise ValueError(
                            f"checked metric {metric.name!r} in a real-world report must be REAL_WORLD_GOLD"
                        )
        return self

    def layer_status(self, layer_name: LayerName) -> GateMetricStatus:
        return self.layers[layer_name].status()

    def overall_status(self) -> GateMetricStatus:
        statuses = [self.layer_status(name) for name in ("L0", "L1", "L2", "L3")]
        if "FAIL" in statuses:
            return "FAIL"
        if "WARNING" in statuses:
            return "WARNING"
        if all(status == "PASS" for status in statuses):
            return "PASS"
        return "UNCHECKED"

    def summary(self) -> dict:
        layers = {}
        for name in ("L0", "L1", "L2", "L3"):
            layer = self.layers[name]
            checked = [metric for metric in layer.metrics if metric.status != "UNCHECKED"]
            layers[name] = {
                "status": layer.status(),
                "metric_count": len(layer.metrics),
                "checked_metric_count": len(checked),
                "sample_size": sum(metric.sample_size or 0 for metric in checked),
                "metrics": {
                    metric.name: metric.model_dump(by_alias=True, mode="json")
                    for metric in layer.metrics
                },
            }
        overall = self.overall_status()
        return {
            "schema": "uep.product-gate-summary/1",
            "source_kind": self.source_kind,
            "reviewer": self.reviewer,
            "provenance": self.provenance,
            "evidence": self.evidence,
            "adjudication_status": self.adjudication_status,
            "status": overall,
            "overall_status": overall,
            "layers": layers,
        }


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


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _pairwise_records_from_result(result: dict) -> Tuple[Optional[List], str]:
    records = result.get("pairwise_records")
    if records is not None:
        if isinstance(records, (str, bytes)) or not isinstance(records, (list, tuple)):
            raise ValueError("pairwise_records must be a sequence")
        return list(records), "COMPARISON_RECORDS"
    comparisons = result.get("pairwise_comparisons")
    if isinstance(comparisons, (list, tuple)):
        return list(comparisons), "COMPARISON_RECORDS"
    if any(
        key in result
        for key in ("pairwise_comparisons", "pairwise_wins", "pairwise_losses", "pairwise_ties")
    ):
        return None, "LEGACY_COUNTS"
    return None, "MISSING"


def _pairwise_metadata(result: dict) -> dict:
    source_kind = _validate_source_kind(result.get("source_kind"))
    provenance = result.get("pairwise_provenance") or result.get("provenance") or None
    _validate_source_provenance(source_kind, provenance, "pairwise summary")
    return {"source_kind": source_kind, "provenance": provenance}


def _missing_pairwise_summary(result: dict) -> dict:
    comparisons = result.get("pairwise_comparisons")
    wins = result.get("pairwise_wins")
    comparisons = comparisons if _is_number(comparisons) else None
    wins = wins if _is_number(wins) else None
    metadata = _pairwise_metadata(result)
    return {
        "schema": "uep.pairwise-summary/1",
        "system": result.get("system") or result.get("name"),
        "comparisons": comparisons,
        "wins": wins,
        "losses": None,
        "ties": None,
        "decisive_comparisons": None,
        "win_rate_including_ties": wins / comparisons if comparisons and wins is not None else None,
        "win_rate_excluding_ties": None,
        "reviewers": [],
        "source_kind": metadata["source_kind"],
        "provenance": metadata["provenance"],
        "status": "UNCHECKED",
        "legacy": any(
            key in result
            for key in ("pairwise_comparisons", "pairwise_wins", "pairwise_losses", "pairwise_ties")
        ),
    }


def _legacy_pairwise_summary(result: dict) -> dict:
    if "pairwise_comparisons" not in result or "pairwise_wins" not in result:
        return _missing_pairwise_summary(result)
    comparisons = result["pairwise_comparisons"]
    wins = result["pairwise_wins"]
    if not _is_number(comparisons) or not _is_number(wins):
        return _missing_pairwise_summary(result)
    if comparisons <= 0:
        raise ValueError("pairwise comparisons must be positive")
    if wins < 0 or wins > comparisons:
        raise ValueError("pairwise wins must be between zero and comparisons")
    explicit_ties = result.get("pairwise_ties")
    explicit_losses = result.get("pairwise_losses")
    if explicit_ties is not None and (
        not _is_number(explicit_ties) or explicit_ties < 0 or explicit_ties > comparisons
    ):
        raise ValueError("pairwise ties must be a non-negative count within comparisons")
    if explicit_losses is not None and (
        not _is_number(explicit_losses) or explicit_losses < 0 or explicit_losses > comparisons
    ):
        raise ValueError("pairwise losses must be a non-negative count within comparisons")
    if explicit_ties is not None and explicit_losses is not None:
        if wins + explicit_ties + explicit_losses != comparisons:
            raise ValueError("pairwise wins, ties and losses must sum to comparisons")
        ties = explicit_ties
        losses = explicit_losses
        status = "CHECKED"
    elif explicit_ties is not None:
        if wins + explicit_ties > comparisons:
            raise ValueError("pairwise ties must leave a non-negative loss count")
        ties = explicit_ties
        losses = comparisons - wins - ties
        status = "CHECKED"
    elif explicit_losses is not None:
        if wins + explicit_losses > comparisons:
            raise ValueError("pairwise losses must leave a non-negative tie count")
        losses = explicit_losses
        ties = comparisons - wins - losses
        status = "CHECKED"
    else:
        ties = None
        losses = None
        status = "UNCHECKED"
    decisive = wins + losses if losses is not None else None
    metadata = _pairwise_metadata(result)
    return {
        "schema": "uep.pairwise-summary/1",
        "system": result.get("system") or result.get("name"),
        "comparisons": comparisons,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "decisive_comparisons": decisive,
        "win_rate_including_ties": wins / comparisons,
        "win_rate_excluding_ties": wins / decisive if decisive else None,
        "reviewers": [],
        "source_kind": metadata["source_kind"],
        "provenance": metadata["provenance"],
        "status": status,
        "legacy": True,
    }


def _records_pairwise_summary(result: dict, records: List) -> dict:
    name = result.get("name")
    if not name:
        raise ValueError("method result requires a name")
    explicit_system = result.get("system")
    if explicit_system is not None and explicit_system != name:
        raise ValueError("explicit system must match the method name")
    metadata = _pairwise_metadata(result)
    summary = summarize_pairwise(
        records,
        system=name,
        source_kind=metadata["source_kind"],
        provenance=metadata["provenance"],
    )
    summary["legacy"] = False
    return summary


def evaluate_shot_planning_methods(method_results: dict) -> dict:
    methods = {}
    for method, result in method_results.items():
        scores = list(result.get("mos_scores") or [])
        if any(not _is_number(score) or score < 1 or score > 5 for score in scores):
            raise ValueError("MOS scores must be between 1 and 5")
        source_kind = _validate_source_kind(result.get("source_kind"))
        mos_reviewer = result.get("mos_reviewer", result.get("reviewer")) or None
        mos_provenance = result.get("mos_provenance", result.get("provenance")) or None
        _validate_source_provenance(source_kind, mos_provenance, "MOS")
        mos_checked = (
            bool(scores)
            and source_kind is not None
            and bool(mos_reviewer)
            and bool(mos_provenance)
        )
        records, pairwise_source = _pairwise_records_from_result(result)
        if records is None:
            pairwise = _legacy_pairwise_summary(result)
        else:
            pairwise = _records_pairwise_summary(result, records)
        methods[method] = {
            "name": result["name"],
            "system": pairwise["system"],
            "source_kind": source_kind,
            "mos": mean(scores) if scores else None,
            "mos_sample_size": len(scores),
            "mos_status": "CHECKED" if mos_checked else "UNCHECKED",
            "mos_reviewer": mos_reviewer,
            "mos_provenance": mos_provenance,
            "pairwise_preference": pairwise["win_rate_including_ties"],
            "pairwise": pairwise,
            "comparisons": pairwise["comparisons"],
            "wins": pairwise["wins"],
            "losses": pairwise["losses"],
            "ties": pairwise["ties"],
            "decisive_comparisons": pairwise["decisive_comparisons"],
            "pairwise_comparisons": pairwise["comparisons"],
            "pairwise_wins": pairwise["wins"],
            "pairwise_losses": pairwise["losses"],
            "pairwise_ties": pairwise["ties"],
            "pairwise_reviewers": pairwise["reviewers"],
            "win_rate_including_ties": pairwise["win_rate_including_ties"],
            "win_rate_excluding_ties": pairwise["win_rate_excluding_ties"],
            "pairwise_source": pairwise_source,
            "pairwise_legacy": pairwise_source == "LEGACY_COUNTS",
            "pairwise_status": pairwise["status"],
        }
    return {"schema": "uep.shot-planning-benchmark/1", "methods": methods}
