"""EVAL-701: Projection Regression Corpus & Statistical Evaluator (Macro-F1, misroute rates, 95% upper bound)."""

from __future__ import annotations

import math
from typing import Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from uep.projection import ProjectionDescriptorV2, ProjectionType

ExpectedClass = Literal[
    "EQUIRECTANGULAR",
    "RECTILINEAR",
    "DUAL_FISHEYE",
    "CUBEMAP",
    "CONFLICTED",
    "UNDETERMINED",
]


class ProjectionEvalSample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sample_id: str
    expected: ExpectedClass
    predicted_projection: ProjectionType
    predicted_status: str
    is_adversarial: bool = False
    is_overridden: bool = False
    evidence_traceable: bool = True


class ProjectionEvalReport(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["org.ovolab.vidovo.projection-eval-report/2"] = Field(
        default="org.ovolab.vidovo.projection-eval-report/2", alias="schema"
    )
    sample_count: int
    supported_macro_f1: float
    coverage: float
    rejection_rate: float
    planar_to_spatial_error_rate: float
    spatial_to_planar_error_rate: float
    unknown_correct_rejection_rate: Optional[float] = None
    conflict_detection_rate: Optional[float] = None
    adversarial_severe_misroutes: int
    override_accuracy: Optional[float] = None
    evidence_traceability_rate: float
    one_sided_95_upper_bound: float
    sample_size_sufficient_for_0_5pct: bool
    confusion_matrix: dict[str, dict[str, int]] = Field(default_factory=dict)
    gate_verdict: Literal["PASS", "FAIL", "UNCHECKED"]


def _clopper_pearson_upper_95(errors: int, total: int) -> float:
    """Exact one-sided 95% upper bound for binomial error rate (exact for k=0; Wilson upper approx for k>0)."""
    if total <= 0:
        return 1.0
    if errors == 0:
        # 1 - (0.05)^(1/n)
        return round(1.0 - (0.05 ** (1.0 / total)), 6)
    p = errors / total
    z = 1.6448536
    denom = 1.0 + (z * z) / total
    center = p + (z * z) / (2.0 * total)
    margin = z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)
    return round(min(1.0, (center + margin) / denom), 6)


def sample_from_descriptor(
    sample_id: str,
    expected: ExpectedClass,
    descriptor: ProjectionDescriptorV2,
    *,
    is_adversarial: bool = False,
) -> ProjectionEvalSample:
    return ProjectionEvalSample(
        sample_id=sample_id,
        expected=expected,
        predicted_projection=descriptor.projection.type,
        predicted_status=descriptor.classification.status,
        is_adversarial=is_adversarial,
        is_overridden=descriptor.override is not None,
        evidence_traceable=bool(descriptor.classification.detector_version),
    )


def evaluate_projection_corpus(samples: Sequence[ProjectionEvalSample]) -> ProjectionEvalReport:
    if not samples:
        return ProjectionEvalReport(
            sample_count=0,
            supported_macro_f1=0.0,
            coverage=0.0,
            rejection_rate=0.0,
            planar_to_spatial_error_rate=0.0,
            spatial_to_planar_error_rate=0.0,
            adversarial_severe_misroutes=0,
            evidence_traceability_rate=0.0,
            one_sided_95_upper_bound=1.0,
            sample_size_sufficient_for_0_5pct=False,
            gate_verdict="UNCHECKED",
        )

    def effective_label(s: ProjectionEvalSample) -> str:
        if s.predicted_status == "CONFLICTED":
            return "CONFLICTED"
        if s.predicted_status in ("UNDETERMINED", "AMBIGUOUS") or s.predicted_projection == "UNDETERMINED":
            return "UNDETERMINED"
        return s.predicted_projection

    confusion: dict[str, dict[str, int]] = {}
    for s in samples:
        pred = effective_label(s)
        confusion.setdefault(s.expected, {})
        confusion[s.expected][pred] = confusion[s.expected].get(pred, 0) + 1

    supported_classes = ("EQUIRECTANGULAR", "RECTILINEAR", "DUAL_FISHEYE", "CUBEMAP")
    f1s: list[float] = []
    for cls in supported_classes:
        tp = confusion.get(cls, {}).get(cls, 0)
        fp = sum(row.get(cls, 0) for exp, row in confusion.items() if exp != cls)
        fn = sum(cnt for pred, cnt in confusion.get(cls, {}).items() if pred != cls)
        if tp + fp + fn == 0:
            continue
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1s.append((2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0)
    macro_f1 = round(sum(f1s) / len(f1s), 4) if f1s else 0.0

    supported_samples = [s for s in samples if s.expected in supported_classes]
    answered = [s for s in supported_samples if effective_label(s) not in ("UNDETERMINED", "CONFLICTED")]
    coverage = round(len(answered) / len(supported_samples), 4) if supported_samples else 0.0
    rejection_rate = round(1.0 - coverage, 4) if supported_samples else 0.0

    planar_samples = [s for s in samples if s.expected == "RECTILINEAR"]
    spatial_samples = [s for s in samples if s.expected in ("EQUIRECTANGULAR", "CUBEMAP")]
    p2s_errors = sum(1 for s in planar_samples if effective_label(s) in ("EQUIRECTANGULAR", "CUBEMAP"))
    s2p_errors = sum(1 for s in spatial_samples if effective_label(s) == "RECTILINEAR")
    p2s_rate = round(p2s_errors / len(planar_samples), 5) if planar_samples else 0.0
    s2p_rate = round(s2p_errors / len(spatial_samples), 5) if spatial_samples else 0.0

    unknown_samples = [s for s in samples if s.expected == "UNDETERMINED"]
    unk_rej = (
        round(
            sum(1 for s in unknown_samples if effective_label(s) in ("UNDETERMINED", "CONFLICTED"))
            / len(unknown_samples),
            4,
        )
        if unknown_samples
        else None
    )

    conflict_samples = [s for s in samples if s.expected == "CONFLICTED"]
    conf_det = (
        round(sum(1 for s in conflict_samples if effective_label(s) == "CONFLICTED") / len(conflict_samples), 4)
        if conflict_samples
        else None
    )

    adv_misroutes = sum(
        1
        for s in samples
        if s.is_adversarial
        and (
            (s.expected == "RECTILINEAR" and effective_label(s) in ("EQUIRECTANGULAR", "CUBEMAP"))
            or (s.expected in ("EQUIRECTANGULAR", "CUBEMAP") and effective_label(s) == "RECTILINEAR")
            or (s.expected in ("CONFLICTED", "UNDETERMINED") and effective_label(s) in ("EQUIRECTANGULAR", "RECTILINEAR"))
        )
    )

    overridden = [s for s in samples if s.is_overridden]
    override_acc = (
        round(sum(1 for s in overridden if effective_label(s) == s.expected) / len(overridden), 4)
        if overridden
        else None
    )
    traceability = round(sum(1 for s in samples if s.evidence_traceable) / len(samples), 4)

    total_cross_errors = p2s_errors + s2p_errors
    upper_95 = _clopper_pearson_upper_95(total_cross_errors, len(samples))
    sufficient = len(samples) >= 600 and upper_95 <= 0.005

    passed = (
        macro_f1 >= 0.99
        and p2s_rate <= 0.005
        and s2p_rate <= 0.005
        and adv_misroutes == 0
        and traceability == 1.0
        and (unk_rej is None or unk_rej >= 0.95)
        and (conf_det is None or conf_det >= 0.95)
        and (override_acc is None or override_acc == 1.0)
    )
    verdict: Literal["PASS", "FAIL", "UNCHECKED"] = "PASS" if passed else "FAIL"

    return ProjectionEvalReport(
        sample_count=len(samples),
        supported_macro_f1=macro_f1,
        coverage=coverage,
        rejection_rate=rejection_rate,
        planar_to_spatial_error_rate=p2s_rate,
        spatial_to_planar_error_rate=s2p_rate,
        unknown_correct_rejection_rate=unk_rej,
        conflict_detection_rate=conf_det,
        adversarial_severe_misroutes=adv_misroutes,
        override_accuracy=override_acc,
        evidence_traceability_rate=traceability,
        one_sided_95_upper_bound=upper_95,
        sample_size_sufficient_for_0_5pct=sufficient,
        confusion_matrix=confusion,
        gate_verdict=verdict,
    )
