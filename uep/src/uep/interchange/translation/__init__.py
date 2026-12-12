"""L5 translation engine."""

from uep.interchange.translation.compiler import CompilationResult, TranslationCompiler
from uep.interchange.translation.feature_registry import (
    FeatureMappingRegistry,
    FeatureRule,
    default_feature_registry,
)
from uep.interchange.translation.loss_policy import (
    LossPolicy,
    LossPolicyEvaluator,
    TranslationOptions,
)
from uep.interchange.translation.package_builder import (
    PackageArtifact,
    PackageManifest,
    ProjectPackageBuilder,
)
from uep.interchange.translation.plan import (
    FeatureMapper,
    FeatureSummary,
    TargetIdentity,
    TranslationConflict,
    TranslationDecision,
    TranslationPlan,
    TranslationPlanner,
)
from uep.interchange.translation.task import (
    TaskSource,
    TaskTarget,
    TaskValidation,
    TranslationTask,
)

__all__ = [
    "CompilationResult",
    "FeatureMapper",
    "FeatureMappingRegistry",
    "FeatureRule",
    "FeatureSummary",
    "LossPolicy",
    "LossPolicyEvaluator",
    "PackageArtifact",
    "PackageManifest",
    "ProjectPackageBuilder",
    "TargetIdentity",
    "TaskSource",
    "TaskTarget",
    "TaskValidation",
    "TranslationCompiler",
    "TranslationConflict",
    "TranslationDecision",
    "TranslationOptions",
    "TranslationPlan",
    "TranslationPlanner",
    "TranslationTask",
    "default_feature_registry",
]
