"""Human review surface for a conversion result."""

from __future__ import annotations

from typing import Any, Dict, List

from pydantic import Field

from uep.interchange.model.base import InteropModel


class ConversionReview(InteropModel):
    schema_: str = Field(default="uep.conversion-review/1", alias="schema")
    status: str = "UNCHECKED"
    gates: Dict[str, str] = Field(default_factory=dict)
    blockers: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    next_actions: List[str] = Field(default_factory=list)
    summary: str = ""


def review_conversion(result: Dict[str, Any]) -> ConversionReview:
    receipt = result.get("receipt") or {}
    plan = result.get("plan") or {}
    gates = {
        "media_relink": str(receipt.get("media_relink", "UNCHECKED")),
        "structural_validation": str(receipt.get("structural_validation", "UNCHECKED")),
        "semantic_validation": str(receipt.get("semantic_validation", "UNCHECKED")),
        "host_validation": str(receipt.get("host_validation", "UNCHECKED")),
        "visual_parity": str(receipt.get("visual_parity", "UNCHECKED")),
        "audio_parity": str(receipt.get("audio_parity", "UNCHECKED")),
    }
    blockers = [
        str(conflict.get("message"))
        for conflict in plan.get("conflicts", [])
        if conflict.get("severity") == "BLOCKER"
    ]
    warnings = list(result.get("warnings", [])) + list(receipt.get("warnings", []))
    next_actions: List[str] = []
    if gates["media_relink"] != "PASS":
        next_actions.append("Resolve media relink conflicts before delivery.")
    if gates["host_validation"] != "PASS":
        next_actions.append("Open, save, reopen and export the project in the target host; record host evidence.")
    if gates["visual_parity"] != "PASS":
        next_actions.append("Render reference and candidate frames and record a visual comparison.")
    if gates["audio_parity"] != "PASS":
        next_actions.append("Compare audio waveform and sync offset.")
    if not next_actions and result.get("status") == "DELIVERED":
        next_actions.append("All recorded gates passed; editorial acceptance is still a human decision.")
    status = str(result.get("status", "UNCHECKED"))
    summary = (
        f"{status}: {plan.get('source', {}).get('source_application', 'unknown')} -> "
        f"{plan.get('target', {}).get('application', 'unknown')}; "
        f"blockers={len(blockers)} warnings={len(warnings)}"
    )
    return ConversionReview(
        status=status,
        gates=gates,
        blockers=blockers,
        warnings=warnings,
        next_actions=next_actions,
        summary=summary,
    )
