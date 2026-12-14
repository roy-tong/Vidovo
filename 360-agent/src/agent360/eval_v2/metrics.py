"""EVAL-705 & EVAL-706: Highlight/MOS/Product Metrics, Competitor Blind-Eval & Release Readiness Gate."""

from __future__ import annotations

from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.eval_v2.benchmarks import AcceptableTimeInterval, BenchmarkSuiteManifest

# Section 16.4 final video evaluation weights (sum to 1.0)
FINAL_VIDEO_MOS_WEIGHTS: dict[str, float] = {
    "highlight_accuracy": 0.25,
    "narrative_coherence": 0.20,
    "composition_cinematography": 0.15,
    "motion_visual_effects": 0.15,
    "editing_pacing": 0.10,
    "audio_visual_sync": 0.10,
    "user_personalization": 0.05,
}

# Section 18 competitor blind-eval reference matrix
COMPETITOR_REFERENCE_MATRIX: dict[str, list[str]] = {
    "Insta360": ["panoramic_highlights", "smart_tracking", "auto_reframe"],
    "DJI Mimo / Studio": ["action_video", "panoramic_processing", "auto_reel"],
    "CapCut / 剪映": ["planar_auto_edit", "pacing", "vertical_reframe"],
    "GoPro Quik": ["action_highlights", "fast_reel"],
    "Adobe Premiere Pro": ["pro_planar_edit", "auto_reframe", "project_interop"],
    "DaVinci Resolve": ["pro_image_quality", "color", "delivery"],
    "Human Professional Editor": ["aesthetic_taste", "director_decisions", "gold_reference"],
}


class MetricsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ProductExperienceMetrics(MetricsModel):
    first_pass_acceptance: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    human_edit_distance: Optional[float] = Field(default=None, ge=0.0)
    time_to_accepted_output_s: Optional[float] = Field(default=None, ge=0.0)
    high_value_event_retention: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    autonomous_completion_rate: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    targeted_repair_success: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    cost_per_accepted_video_usd: Optional[float] = Field(default=None, ge=0.0)


class ReleaseReadinessReport(MetricsModel):
    schema_: Literal["org.ovolab.vidovo.release-readiness/2"] = Field(
        default="org.ovolab.vidovo.release-readiness/2", alias="schema"
    )
    spatial_gold_status: Literal["PASS", "UNCHECKED", "FAIL"]
    planar_gold_status: Literal["PASS", "UNCHECKED", "FAIL"]
    mixed_gold_status: Literal["PASS", "UNCHECKED", "FAIL"]
    projection_gate_status: Literal["PASS", "UNCHECKED", "FAIL"]
    long_footage_10m_status: Literal["PASS", "UNCHECKED", "FAIL"] = "UNCHECKED"
    long_footage_1h_status: Literal["PASS", "UNCHECKED", "FAIL"] = "UNCHECKED"
    gpu_comparison_status: Literal["PASS", "UNCHECKED", "FAIL"] = "UNCHECKED"
    windows_host_nle_status: Literal["PASS", "UNCHECKED", "FAIL"] = "UNCHECKED"
    competitor_blind_eval_status: Literal["PASS", "UNCHECKED", "FAIL"] = "UNCHECKED"
    overall_release_gate: Literal["PASSED", "BLOCKED_EXTERNAL_GATES", "FAILED"]
    pending_external_gates: list[str] = Field(default_factory=list)


def temporal_iou(a: tuple[int, int], b: tuple[int, int]) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    union = max(a[1], b[1]) - min(a[0], b[0])
    return round(inter / union, 4) if union > 0 else 0.0


def best_interval_tiou(
    predicted: tuple[int, int],
    acceptable_intervals: Sequence[AcceptableTimeInterval],
) -> float:
    """Section 17: Allow multiple valid event intervals per Gold annotation."""
    if not acceptable_intervals:
        return 0.0
    return max(temporal_iou(predicted, (iv.start_ns, iv.end_ns)) for iv in acceptable_intervals)


def compute_highlight_retrieval_metrics(
    predicted_ranges: Sequence[tuple[int, int]],
    gold_event_intervals: Sequence[Sequence[AcceptableTimeInterval]],
    *,
    k: int,
    tiou_threshold: float = 0.50,
) -> dict[str, float]:
    """Fixed-K Recall@K, Precision@K and mean matched tIoU (prevents inflating K)."""
    top_k = list(predicted_ranges[: max(1, k)])
    matched_gold: set[int] = set()
    matched_tious: list[float] = []
    hits_in_k = 0

    for pred in top_k:
        best_g = -1
        best_iou = 0.0
        for g_idx, intervals in enumerate(gold_event_intervals):
            if g_idx in matched_gold:
                continue
            iou = best_interval_tiou(pred, intervals)
            if iou > best_iou:
                best_iou = iou
                best_g = g_idx
        if best_g >= 0 and best_iou >= tiou_threshold:
            matched_gold.add(best_g)
            matched_tious.append(best_iou)
            hits_in_k += 1

    recall_k = round(len(matched_gold) / len(gold_event_intervals), 4) if gold_event_intervals else 0.0
    precision_k = round(hits_in_k / len(top_k), 4) if top_k else 0.0
    mean_tiou = round(sum(matched_tious) / len(matched_tious), 4) if matched_tious else 0.0
    return {
        "k": float(k),
        "recall_at_k": recall_k,
        "precision_at_k": precision_k,
        "mean_tiou": mean_tiou,
    }


def compute_subject_visibility_rate(
    frame_records: Sequence[dict[str, Any]],
) -> Optional[float]:
    """Compute visibility ONLY across frames with explicit subject constraints (skip scenic frames)."""
    constrained = [r for r in frame_records if r.get("has_constrained_subject", True)]
    if not constrained:
        return None
    visible = sum(1 for r in constrained if r.get("subject_visible", False))
    return round(visible / len(constrained), 4)


def compute_weighted_final_mos(dimension_scores_1_to_5: dict[str, float]) -> float:
    """Section 16.4 weighted final video MOS on 1.0 - 5.0 scale."""
    total = 0.0
    for dim, weight in FINAL_VIDEO_MOS_WEIGHTS.items():
        val = max(1.0, min(5.0, float(dimension_scores_1_to_5.get(dim, 3.0))))
        total += val * weight
    return round(total, 3)


def evaluate_release_readiness(
    manifests: dict[str, BenchmarkSuiteManifest],
    *,
    projection_gate_passed: bool,
    long_footage_10m_passed: Optional[bool] = None,
    long_footage_1h_passed: Optional[bool] = None,
    gpu_comparison_passed: Optional[bool] = None,
    windows_host_nle_passed: Optional[bool] = None,
    competitor_blind_eval_passed: Optional[bool] = None,
) -> ReleaseReadinessReport:
    """Honest release gate: external unmeasured gates stay UNCHECKED and block PASSED claim."""
    def suite_status(key: str) -> Literal["PASS", "UNCHECKED", "FAIL"]:
        m = manifests.get(key)
        if m is None or m.completeness_status != "COMPLETE":
            return "UNCHECKED"
        return "PASS"

    def opt_status(flag: Optional[bool]) -> Literal["PASS", "UNCHECKED", "FAIL"]:
        if flag is None:
            return "UNCHECKED"
        return "PASS" if flag else "FAIL"

    spatial_s = suite_status("SPATIAL")
    planar_s = suite_status("PLANAR")
    mixed_s = suite_status("MIXED")
    proj_s: Literal["PASS", "UNCHECKED", "FAIL"] = "PASS" if projection_gate_passed else "FAIL"
    lf10 = opt_status(long_footage_10m_passed)
    lf1h = opt_status(long_footage_1h_passed)
    gpu = opt_status(gpu_comparison_passed)
    win = opt_status(windows_host_nle_passed)
    comp = opt_status(competitor_blind_eval_passed)

    all_gates = {
        "spatial_gold_100": spatial_s,
        "planar_gold_100": planar_s,
        "mixed_gold_50": mixed_s,
        "projection_gate": proj_s,
        "long_footage_10m": lf10,
        "long_footage_1h": lf1h,
        "gpu_comparison": gpu,
        "windows_host_nle": win,
        "competitor_blind_eval": comp,
    }
    pending = [name for name, st in all_gates.items() if st == "UNCHECKED"]
    failed = [name for name, st in all_gates.items() if st == "FAIL"]

    overall: Literal["PASSED", "BLOCKED_EXTERNAL_GATES", "FAILED"] = (
        "FAILED" if failed else ("BLOCKED_EXTERNAL_GATES" if pending else "PASSED")
    )
    return ReleaseReadinessReport(
        spatial_gold_status=spatial_s,
        planar_gold_status=planar_s,
        mixed_gold_status=mixed_s,
        projection_gate_status=proj_s,
        long_footage_10m_status=lf10,
        long_footage_1h_status=lf1h,
        gpu_comparison_status=gpu,
        windows_host_nle_status=win,
        competitor_blind_eval_status=comp,
        overall_release_gate=overall,
        pending_external_gates=pending,
    )
