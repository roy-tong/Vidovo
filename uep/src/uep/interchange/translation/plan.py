"""Translation planning and conflict detection."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Dict, List, Optional

from pydantic import Field

from uep.interchange.adapters.base import AdapterContext, NativeProjectAdapter
from uep.interchange.errors import TranslationError
from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import MappingStatus
from uep.interchange.model.project import CanonicalProject, ProjectIdentity
from uep.interchange.translation.feature_registry import FeatureMappingRegistry, default_feature_registry
from uep.interchange.translation.loss_policy import (
    LossPolicyEvaluator,
    TranslationOptions,
)


class TargetIdentity(InteropModel):
    application: str
    version: Optional[str] = None
    format: str
    platform: Optional[str] = None


class TranslationDecision(InteropModel):
    feature: str
    object_id: Optional[str] = None
    source_value: Optional[str] = None
    target_value: Optional[str] = None
    status: MappingStatus = MappingStatus.UNKNOWN
    allowed: bool = False
    reason: str = ""
    resolution_options: List[str] = Field(default_factory=list)


class TranslationConflict(InteropModel):
    code: str
    feature: str
    object_id: Optional[str] = None
    message: str
    severity: str = "BLOCKER"
    resolution_options: List[str] = Field(default_factory=list)


class FeatureSummary(InteropModel):
    total: int = 0
    exact: int = 0
    approximated: int = 0
    baked: int = 0
    preserved_opaque: int = 0
    dropped: int = 0
    blocked: int = 0
    unknown: int = 0


class TranslationPlan(InteropModel):
    schema_: str = Field(default="uep.translation-plan/1", alias="schema")
    plan_id: str
    created_at: str
    source: ProjectIdentity
    target: TargetIdentity
    options: TranslationOptions = Field(default_factory=TranslationOptions)
    decisions: List[TranslationDecision] = Field(default_factory=list)
    conflicts: List[TranslationConflict] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    can_proceed: bool = False
    feature_summary: FeatureSummary = Field(default_factory=FeatureSummary)
    plan_sha256: Optional[str] = None

    def sha256(self) -> str:
        payload = self.model_dump(mode="json", by_alias=True, exclude={"plan_sha256"})
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def with_hash(self) -> "TranslationPlan":
        return self.model_copy(update={"plan_sha256": self.sha256()})


class FeatureMapper:
    def __init__(self, registry: Optional[FeatureMappingRegistry] = None):
        self.registry = registry or default_feature_registry()

    def map(
        self,
        feature: str,
        source_adapter: NativeProjectAdapter,
        target_adapter: NativeProjectAdapter,
    ) -> MappingStatus:
        source_support = source_adapter.capabilities().feature_support.get(feature)
        target_support = target_adapter.capabilities().feature_support.get(feature)
        if source_support in (MappingStatus.BLOCKED.value, "UNSUPPORTED"):
            return MappingStatus.BLOCKED
        if target_support in (MappingStatus.BLOCKED.value, "UNSUPPORTED"):
            return MappingStatus.BLOCKED
        if target_support in (
            MappingStatus.EXACT.value,
            MappingStatus.APPROXIMATED.value,
            MappingStatus.BAKED.value,
            MappingStatus.PRESERVED_OPAQUE.value,
            MappingStatus.DROPPED.value,
        ):
            return MappingStatus(target_support)
        return self.registry.get(feature).strategy


class TranslationPlanner:
    def __init__(self, registry: Optional[FeatureMappingRegistry] = None):
        self.registry = registry or default_feature_registry()
        self.mapper = FeatureMapper(self.registry)

    def resolve_target_format(
        self, target_adapter: NativeProjectAdapter, requested: Optional[str]
    ) -> str:
        capabilities = target_adapter.capabilities()
        if requested is None:
            return target_adapter.default_format
        normalized = requested.strip().lower()
        aliases = {
            "otio": "otio_json",
            "xml": "fcp7_xml",
            "finalcut": "fcpxml",
            "premiere": "fcp7_xml",
            "resolve": "otio_json",
            "jianying": "draft_content",
            "capcut": "draft_content",
            "insta360": "insprj",
            "dji": "dji_panorama",
        }
        normalized = aliases.get(normalized, normalized)
        if normalized not in capabilities.formats:
            raise TranslationError(
                f"target {capabilities.application} does not support format {requested}",
                code="TARGET_FORMAT_UNSUPPORTED",
                details={
                    "application": capabilities.application,
                    "requested": requested,
                    "formats": capabilities.formats,
                },
            )
        return normalized

    def plan(
        self,
        project: CanonicalProject,
        source_adapter: NativeProjectAdapter,
        target_adapter: NativeProjectAdapter,
        options: Optional[TranslationOptions] = None,
        context: Optional[AdapterContext] = None,
    ) -> TranslationPlan:
        options = options or TranslationOptions()
        context = context or AdapterContext()
        evaluator = LossPolicyEvaluator(options)
        target_format = self.resolve_target_format(target_adapter, context.target_format)
        target = TargetIdentity(
            application=target_adapter.application,
            version=context.target_version or target_adapter.capabilities().versions[0]
            if target_adapter.capabilities().versions
            else context.target_version,
            format=target_format,
            platform=context.platform,
        )
        inventory = project.feature_inventory()
        decisions: List[TranslationDecision] = []
        conflicts: List[TranslationConflict] = []
        summary = FeatureSummary()
        for feature in sorted(inventory):
            count = inventory[feature]
            if count <= 0 and feature not in ("timeline.clips", "timeline.tracks"):
                continue
            status = self.mapper.map(feature, source_adapter, target_adapter)
            allowed = evaluator.allows(status)
            reason = self._reason(feature, status, evaluator, source_adapter, target_adapter)
            decision = TranslationDecision(
                feature=feature,
                source_value=str(count),
                status=status,
                allowed=allowed,
                reason=reason,
                resolution_options=evaluator.resolution_options(status)
                if not allowed
                else [],
            )
            decisions.append(decision)
            summary.total += 1
            status_field = {
                MappingStatus.EXACT: "exact",
                MappingStatus.APPROXIMATED: "approximated",
                MappingStatus.BAKED: "baked",
                MappingStatus.PRESERVED_OPAQUE: "preserved_opaque",
                MappingStatus.DROPPED: "dropped",
                MappingStatus.BLOCKED: "blocked",
                MappingStatus.UNKNOWN: "unknown",
            }[status]
            setattr(summary, status_field, getattr(summary, status_field) + 1)
            if not allowed:
                conflicts.append(
                    TranslationConflict(
                        code="LOSS_POLICY_BLOCKED",
                        feature=feature,
                        message=(
                            f"{feature} is {status.value} and the active loss policy "
                            f"({options.loss_policy.value}) does not allow it"
                        ),
                        severity="BLOCKER",
                        resolution_options=decision.resolution_options,
                    )
                )
        warnings = list(target_adapter.capabilities().warnings)
        if target_adapter.capabilities().status in ("EXPERIMENTAL", "RESEARCH_ONLY"):
            warnings.append(
                f"{target_adapter.display_name} is {target_adapter.capabilities().status}; "
                "host verification remains UNCHECKED"
            )
        plan = TranslationPlan(
            plan_id="pending",
            created_at=datetime.now(timezone.utc).isoformat(),
            source=project.source,
            target=target,
            options=options,
            decisions=decisions,
            conflicts=conflicts,
            warnings=warnings,
            can_proceed=not any(conflict.severity == "BLOCKER" for conflict in conflicts),
            feature_summary=summary,
        )
        digest = plan.sha256()[:16]
        return plan.model_copy(update={"plan_id": f"plan_{digest}"}).with_hash()

    def _reason(
        self,
        feature: str,
        status: MappingStatus,
        evaluator: LossPolicyEvaluator,
        source_adapter: NativeProjectAdapter,
        target_adapter: NativeProjectAdapter,
    ) -> str:
        rule = self.registry.get(feature)
        return (
            f"source {source_adapter.application} -> target {target_adapter.application}: "
            f"{rule.description}; strategy {status.value}; "
            f"policy {evaluator.policy.value}"
        )
