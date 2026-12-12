"""Roundtrip validation facade."""

from __future__ import annotations

from typing import Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import GateStatus
from uep.interchange.model.project import CanonicalProject
from uep.interchange.receipts.translation import InteropTranslationReceipt, build_receipt
from uep.interchange.translation.plan import TranslationPlan
from uep.interchange.validation.host import HostValidator
from uep.interchange.validation.semantic import SemanticReport, SemanticValidator
from uep.interchange.validation.structural import StructuralReport, StructuralValidator
from uep.interchange.validation.visual import AudioComparison, VisualComparison


class RoundtripReport(InteropModel):
    schema_: str = Field(default="uep.roundtrip-validation/1", alias="schema")
    status: GateStatus = GateStatus.UNCHECKED
    structural: Optional[StructuralReport] = None
    semantic: Optional[SemanticReport] = None
    host: GateStatus = GateStatus.UNCHECKED
    visual: GateStatus = GateStatus.UNCHECKED
    audio: GateStatus = GateStatus.UNCHECKED
    media_relink: GateStatus = GateStatus.UNCHECKED
    receipt: Optional[InteropTranslationReceipt] = None
    warnings: list[str] = Field(default_factory=list)


class RoundtripValidator:
    """Source -> target -> reparse -> source comparison."""

    def __init__(self):
        self.structural = StructuralValidator()
        self.semantic = SemanticValidator()

    def validate(
        self,
        source: CanonicalProject,
        target: Optional[CanonicalProject],
        plan: TranslationPlan,
        *,
        visual: Optional[VisualComparison] = None,
        audio: Optional[AudioComparison] = None,
        host: Optional[HostValidator] = None,
        media_status: GateStatus = GateStatus.UNCHECKED,
    ) -> RoundtripReport:
        structural = self.structural.validate(source, target)
        semantic = self.semantic.validate(plan, source, target)
        host_gate = (
            host.gate(expected_application=plan.target.application)
            if host is not None
            else GateStatus.UNCHECKED
        )
        receipt = build_receipt(
            plan,
            source,
            media_relink=media_status,
            structural_validation=structural.status,
            semantic_validation=semantic.status,
            host_validation=host_gate,
            visual_parity=visual.status if visual else GateStatus.UNCHECKED,
            audio_parity=audio.status if audio else GateStatus.UNCHECKED,
            warnings=plan.warnings,
        )
        status = receipt.overall
        return RoundtripReport(
            status=GateStatus(status) if status != "PARTIAL" else GateStatus.UNCHECKED,
            structural=structural,
            semantic=semantic,
            host=host_gate,
            visual=visual.status if visual else GateStatus.UNCHECKED,
            audio=audio.status if audio else GateStatus.UNCHECKED,
            media_relink=media_status,
            receipt=receipt,
            warnings=receipt.warnings,
        )
