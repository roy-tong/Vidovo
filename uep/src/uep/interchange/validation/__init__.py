"""L6 validation."""

from uep.interchange.validation.engine import ValidationEngine, ValidationResult
from uep.interchange.validation.host import HostEvidence, HostReport, HostValidator
from uep.interchange.validation.merge import MergeConflict, MergeResult, ThreeWayMerger
from uep.interchange.validation.roundtrip import RoundtripReport, RoundtripValidator
from uep.interchange.validation.semantic import FeatureResult, SemanticReport, SemanticValidator
from uep.interchange.validation.structural import (
    CheckResult,
    DiffOperation,
    ProjectDiff,
    ProjectDiffer,
    StructuralReport,
    StructuralValidator,
)
from uep.interchange.validation.visual import (
    AudioComparison,
    VisualComparison,
    VisualParityValidator,
    compare_audio,
    compare_frames,
    compare_videos,
)

__all__ = [
    "AudioComparison",
    "CheckResult",
    "DiffOperation",
    "FeatureResult",
    "HostEvidence",
    "HostReport",
    "HostValidator",
    "MergeConflict",
    "MergeResult",
    "ProjectDiff",
    "ProjectDiffer",
    "RoundtripReport",
    "RoundtripValidator",
    "SemanticReport",
    "SemanticValidator",
    "StructuralReport",
    "StructuralValidator",
    "ThreeWayMerger",
    "ValidationEngine",
    "ValidationResult",
    "VisualComparison",
    "VisualParityValidator",
    "compare_audio",
    "compare_frames",
    "compare_videos",
]
