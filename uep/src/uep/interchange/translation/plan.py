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


_FIDELITY_SEVERITY: Dict[MappingStatus, int] = {
    MappingStatus.EXACT: 0,
    MappingStatus.APPROXIMATED: 1,
    MappingStatus.BAKED: 2,
    MappingStatus.PRESERVED_OPAQUE: 3,
    MappingStatus.DROPPED: 4,
    MappingStatus.UNKNOWN: 5,
    MappingStatus.BLOCKED: 6,
}


def _parse_mapping_status(value: Optional[str]) -> Optional[MappingStatus]:
    if value is None:
        return None
    if value == "UNSUPPORTED":
        return MappingStatus.BLOCKED
    try:
        return MappingStatus(value)
    except ValueError:
        return None


def _worst_fidelity(*statuses: Optional[MappingStatus]) -> MappingStatus:
    """Return the worst fidelity level across source, mapping and target stages."""
    present = [s for s in statuses if s is not None]
    if not present:
        return MappingStatus.UNKNOWN
    return max(present, key=lambda s: _FIDELITY_SEVERITY.get(s, 5))


class FeatureMapper:
    def __init__(self, registry: Optional[FeatureMappingRegistry] = None):
        self.registry = registry or default_feature_registry()

    def map(
        self,
        feature: str,
        source_adapter: NativeProjectAdapter,
        target_adapter: NativeProjectAdapter,
    ) -> MappingStatus:
        """Compute 3-stage fidelity: worst of (F_source, F_mapping, F_target).

        Loss introduced while parsing the source format cannot be recovered
        just because the target format supports a feature cleanly.
        """
        f_source = _parse_mapping_status(
            source_adapter.capabilities().feature_support.get(feature)
        )
        f_target = _parse_mapping_status(
            target_adapter.capabilities().feature_support.get(feature)
        )
        if f_source == MappingStatus.BLOCKED or f_target == MappingStatus.BLOCKED:
            return MappingStatus.BLOCKED
        if f_source is not None and f_target is not None:
            # When both adapters explicitly declare support, intermediate
            # canonical mapping only degrades when the registry marks the
            # feature as inherently unmappable/blocked or when both endpoints
            # aren't EXACT and the registry strategy is stricter.
            reg_status = self.registry.get(feature).strategy
            f_mapping = (
                MappingStatus.EXACT
                if f_source == MappingStatus.EXACT and f_target == MappingStatus.EXACT
                and reg_status != MappingStatus.BLOCKED
                else reg_status
            )
            return _worst_fidelity(f_source, f_mapping, f_target)
        f_mapping = self.registry.get(feature).strategy
        return _worst_fidelity(f_source, f_mapping, f_target)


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

        # Check native-write vs exchange-write & host bridge availability at plan time
        target_caps = target_adapter.capabilities()
        native_formats = set(target_caps.native_write_formats)
        has_context_bridge = any(
            context.options.get(key) is not None
            for key in ("premiere_uxp_bridge", "resolve_bridge", "host_bridge")
        )
        bridge_ready = bool(target_caps.host_bridge_available or has_context_bridge)
        if target_format in native_formats and not target_caps.native_write and not bridge_ready:
            exchange_hint = (
                ", ".join(target_caps.exchange_write_formats)
                if target_caps.exchange_write_formats
                else "otio_json"
            )
            conflicts.append(
                TranslationConflict(
                    code="NATIVE_WRITE_BRIDGE_REQUIRED",
                    feature="target.format",
                    message=(
                        f"target format {target_format!r} for {target_caps.application} requires "
                        f"native write support or a live host bridge ({target_caps.host_bridge or 'host bridge'}); "
                        f"direct deliverable exchange formats: {exchange_hint}"
                    ),
                    severity="BLOCKER",
                    resolution_options=[
                        f"use exchange format ({exchange_hint})",
                        "supply an authorized host bridge (e.g. premiere_uxp_bridge / resolve_bridge)",
                    ],
                )
            )
        elif not target_caps.writes:
            conflicts.append(
                TranslationConflict(
                    code="TARGET_WRITE_UNSUPPORTED",
                    feature="target.format",
                    message=f"target adapter {target_caps.application} does not support writing projects",
                    severity="BLOCKER",
                    resolution_options=["select a writable target application or interchange format"],
                )
            )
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
