"""Translation receipt (``uep.translation-receipt/1``)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import List, Literal, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import GateStatus, MappingStatus
from uep.interchange.model.project import CanonicalProject, ProjectIdentity
from uep.interchange.translation.plan import (
    FeatureSummary,
    TranslationPlan,
    TargetIdentity,
)


class SourceRef(InteropModel):
    application: str
    version: Optional[str] = None
    sha256: Optional[str] = None
    path: Optional[str] = None


class TargetRef(InteropModel):
    application: str
    version: Optional[str] = None
    format: str
    sha256: Optional[str] = None
    path: Optional[str] = None


class MappingCount(InteropModel):
    total: int = 0
    exact: int = 0
    approximated: int = 0
    baked: int = 0
    preserved_opaque: int = 0
    dropped: int = 0
    blocked: int = 0
    unknown: int = 0


class MappingSummary(InteropModel):
    clips: MappingCount = Field(default_factory=MappingCount)
    effects: MappingCount = Field(default_factory=MappingCount)
    keyframes: MappingCount = Field(default_factory=MappingCount)
    transitions: MappingCount = Field(default_factory=MappingCount)
    media: MappingCount = Field(default_factory=MappingCount)
    spatial: MappingCount = Field(default_factory=MappingCount)
    null_mappings: List[str] = Field(default_factory=list)


def _count_for_feature(
    plan: TranslationPlan,
    feature: str,
    total: int = 0,
) -> MappingCount:
    decision = next((value for value in plan.decisions if value.feature == feature), None)
    if decision is None:
        return MappingCount(total=total)
    status = decision.status
    count = MappingCount(total=max(total, 1))
    field = {
        MappingStatus.EXACT: "exact",
        MappingStatus.APPROXIMATED: "approximated",
        MappingStatus.BAKED: "baked",
        MappingStatus.PRESERVED_OPAQUE: "preserved_opaque",
        MappingStatus.DROPPED: "dropped",
        MappingStatus.BLOCKED: "blocked",
        MappingStatus.UNKNOWN: "unknown",
    }[status]
    setattr(count, field, count.total)
    return count


class InteropTranslationReceipt(InteropModel):
    schema_: Literal["uep.translation-receipt/1"] = Field(
        default="uep.translation-receipt/1", alias="schema"
    )
    receipt_id: str
    created_at: str
    source: SourceRef
    target: TargetRef
    mapping: MappingSummary = Field(default_factory=MappingSummary)
    media_relink: GateStatus = GateStatus.UNCHECKED
    structural_validation: GateStatus = GateStatus.UNCHECKED
    semantic_validation: GateStatus = GateStatus.UNCHECKED
    host_validation: GateStatus = GateStatus.UNCHECKED
    visual_parity: GateStatus = GateStatus.UNCHECKED
    audio_parity: GateStatus = GateStatus.UNCHECKED
    overall: Literal["PASS", "FAIL", "PARTIAL"] = "PARTIAL"
    warnings: List[str] = Field(default_factory=list)
    evidence_refs: List[str] = Field(default_factory=list)
    translation_plan_sha256: Optional[str] = None
    canonical_project_sha256: Optional[str] = None
    receipt_sha256: Optional[str] = None

    def update_overall(self) -> "InteropTranslationReceipt":
        statuses = [
            self.media_relink,
            self.structural_validation,
            self.semantic_validation,
            self.host_validation,
            self.visual_parity,
            self.audio_parity,
        ]
        if any(status in (GateStatus.FAIL, GateStatus.EXPIRED) for status in statuses):
            self.overall = "FAIL"
        elif all(status == GateStatus.PASS for status in statuses):
            self.overall = "PASS"
        else:
            self.overall = "PARTIAL"
        return self

    def sha256(self) -> str:
        payload = self.model_dump(mode="json", by_alias=True, exclude={"receipt_sha256"})
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def with_hash(self) -> "InteropTranslationReceipt":
        return self.model_copy(update={"receipt_sha256": self.sha256()})


def build_receipt(
    plan: TranslationPlan,
    project: CanonicalProject,
    *,
    generated_sha256: Optional[str] = None,
    generated_path: Optional[str] = None,
    media_relink: GateStatus = GateStatus.UNCHECKED,
    structural_validation: GateStatus = GateStatus.UNCHECKED,
    semantic_validation: GateStatus = GateStatus.UNCHECKED,
    host_validation: GateStatus = GateStatus.UNCHECKED,
    visual_parity: GateStatus = GateStatus.UNCHECKED,
    audio_parity: GateStatus = GateStatus.UNCHECKED,
    warnings: Optional[List[str]] = None,
    evidence_refs: Optional[List[str]] = None,
) -> InteropTranslationReceipt:
    inventory = project.feature_inventory()
    mapping = MappingSummary(
        clips=_count_for_feature(plan, "timeline.clips", inventory.get("timeline.clips", 0)),
        effects=_count_for_feature(
            plan,
            "effect.effects",
            inventory.get("effect.effects", 0) + inventory.get("effect.color", 0),
        ),
        keyframes=_count_for_feature(plan, "effect.keyframes", inventory.get("effect.keyframes", 0)),
        transitions=_count_for_feature(
            plan, "timeline.transitions", inventory.get("timeline.transitions", 0)
        ),
        media=_count_for_feature(plan, "media.assets", inventory.get("media.assets", 0)),
        spatial=_count_for_feature(plan, "spatial.camera", inventory.get("spatial.camera", 0)),
    )
    null_mappings = [
        decision.feature
        for decision in plan.decisions
        if decision.status in (MappingStatus.DROPPED, MappingStatus.BLOCKED, MappingStatus.UNKNOWN)
    ]
    mapping.null_mappings = null_mappings
    receipt = InteropTranslationReceipt(
        receipt_id="pending",
        created_at=datetime.now(timezone.utc).isoformat(),
        source=SourceRef(
            application=project.source.source_application,
            version=project.source.source_version,
            sha256=project.source.sha256,
            path=project.source.source_path,
        ),
        target=TargetRef(
            application=plan.target.application,
            version=plan.target.version,
            format=plan.target.format,
            sha256=generated_sha256,
            path=generated_path,
        ),
        mapping=mapping,
        media_relink=media_relink,
        structural_validation=structural_validation,
        semantic_validation=semantic_validation,
        host_validation=host_validation,
        visual_parity=visual_parity,
        audio_parity=audio_parity,
        warnings=warnings or [],
        evidence_refs=evidence_refs or [],
        translation_plan_sha256=plan.plan_sha256,
        canonical_project_sha256=project.sha256(),
    ).update_overall()
    digest = receipt.sha256()[:16]
    return receipt.model_copy(update={"receipt_id": f"receipt_{digest}"}).with_hash()
