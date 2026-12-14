"""Phase R7 Evaluation V2: Projection Corpus, Spatial/Planar/Mixed Benchmarks & Release Readiness."""

from agent360.eval_v2.benchmarks import (
    AcceptableTimeInterval,
    BenchmarkSuiteManifest,
    BenchmarkTaskSpec,
    BenchmarkTrack,
    GoldHighlightAnnotation,
    GoldTaskStatus,
    build_default_benchmark_manifests,
)
from agent360.eval_v2.metrics import (
    COMPETITOR_REFERENCE_MATRIX,
    FINAL_VIDEO_MOS_WEIGHTS,
    ProductExperienceMetrics,
    ReleaseReadinessReport,
    best_interval_tiou,
    compute_highlight_retrieval_metrics,
    compute_subject_visibility_rate,
    compute_weighted_final_mos,
    evaluate_release_readiness,
    temporal_iou,
)
from agent360.eval_v2.projection_corpus import (
    ExpectedClass,
    ProjectionEvalReport,
    ProjectionEvalSample,
    evaluate_projection_corpus,
    sample_from_descriptor,
)

__all__ = [
    "AcceptableTimeInterval",
    "BenchmarkSuiteManifest",
    "BenchmarkTaskSpec",
    "BenchmarkTrack",
    "COMPETITOR_REFERENCE_MATRIX",
    "ExpectedClass",
    "FINAL_VIDEO_MOS_WEIGHTS",
    "GoldHighlightAnnotation",
    "GoldTaskStatus",
    "ProductExperienceMetrics",
    "ProjectionEvalReport",
    "ProjectionEvalSample",
    "ReleaseReadinessReport",
    "best_interval_tiou",
    "build_default_benchmark_manifests",
    "compute_highlight_retrieval_metrics",
    "compute_subject_visibility_rate",
    "compute_weighted_final_mos",
    "evaluate_projection_corpus",
    "evaluate_release_readiness",
    "sample_from_descriptor",
    "temporal_iou",
]
