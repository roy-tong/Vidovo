"""Validation orchestration."""

from __future__ import annotations

from typing import List, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import GateStatus
from uep.interchange.model.project import CanonicalProject
from uep.interchange.receipts.proof_bundle import ProofArtifact, ProofBundle, build_proof_bundle
from uep.interchange.receipts.translation import InteropTranslationReceipt, build_receipt
from uep.interchange.translation.plan import TranslationPlan
from uep.interchange.validation.host import HostValidator
from uep.interchange.validation.semantic import SemanticReport, SemanticValidator
from uep.interchange.validation.structural import StructuralReport, StructuralValidator
from uep.interchange.validation.visual import AudioComparison, VisualComparison


class ValidationResult(InteropModel):
    schema_: str = Field(default="uep.validation-result/1", alias="schema")
    status: str = "PARTIAL"
    structural: StructuralReport
    semantic: SemanticReport
    host: GateStatus = GateStatus.UNCHECKED
    visual: GateStatus = GateStatus.UNCHECKED
    audio: GateStatus = GateStatus.UNCHECKED
    media_relink: GateStatus = GateStatus.UNCHECKED
    receipt: InteropTranslationReceipt
    proof_bundle: ProofBundle
    warnings: List[str] = Field(default_factory=list)


def _media_gate(status: Optional[str]) -> GateStatus:
    if status is None:
        return GateStatus.UNCHECKED
    return {
        "PASS": GateStatus.PASS,
        "FAIL": GateStatus.FAIL,
        "PARTIAL": GateStatus.UNCHECKED,
        "UNRESOLVED": GateStatus.UNCHECKED,
    }.get(status, GateStatus.UNCHECKED)


class ValidationEngine:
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
        media_status: Optional[str] = None,
        generated_sha256: Optional[str] = None,
        generated_path: Optional[str] = None,
        artifacts: Optional[List[ProofArtifact]] = None,
    ) -> ValidationResult:
        structural = self.structural.validate(source, target)
        semantic = self.semantic.validate(plan, source, target)
        host_gate = (
            host.gate(expected_application=plan.target.application)
            if host is not None
            else GateStatus.UNCHECKED
        )
        visual_gate = visual.status if visual else GateStatus.UNCHECKED
        audio_gate = audio.status if audio else GateStatus.UNCHECKED
        media_gate = _media_gate(media_status)
        receipt = build_receipt(
            plan,
            source,
            generated_sha256=generated_sha256,
            generated_path=generated_path,
            media_relink=media_gate,
            structural_validation=structural.status,
            semantic_validation=semantic.status,
            host_validation=host_gate,
            visual_parity=visual_gate,
            audio_parity=audio_gate,
            warnings=plan.warnings,
        )
        proof = build_proof_bundle(receipt, artifacts or [])
        warnings = list(plan.warnings)
        if receipt.host_validation == GateStatus.UNCHECKED:
            warnings.append("host verification is UNCHECKED; no application open/save/reopen receipt")
        elif receipt.host_validation in (GateStatus.FAIL, GateStatus.EXPIRED):
            warnings.append(f"host verification is {receipt.host_validation.value}; review host evidence")
        if receipt.visual_parity == GateStatus.UNCHECKED:
            warnings.append("visual parity is UNCHECKED; no rendered frame comparison was supplied")
        elif receipt.visual_parity in (GateStatus.FAIL, GateStatus.EXPIRED):
            warnings.append(f"visual parity is {receipt.visual_parity.value}; review frame comparison")
        if receipt.audio_parity in (GateStatus.FAIL, GateStatus.EXPIRED):
            warnings.append(f"audio parity is {receipt.audio_parity.value}; review audio comparison")
        return ValidationResult(
            status=receipt.overall,
            structural=structural,
            semantic=semantic,
            host=host_gate,
            visual=visual_gate,
            audio=audio_gate,
            media_relink=media_gate,
            receipt=receipt,
            proof_bundle=proof,
            warnings=warnings,
        )
