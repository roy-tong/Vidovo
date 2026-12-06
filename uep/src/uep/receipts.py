from __future__ import annotations

from enum import Enum
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GateStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNCHECKED = "UNCHECKED"
    EXPIRED = "EXPIRED"


class SemanticMapping(BaseModel):
    object_id: str
    feature: str
    mapping: Literal["EXACT", "APPROXIMATED", "BAKED", "PRESERVED_ONLY", "UNSUPPORTED"]
    max_frame_error: Optional[int] = None


class GateResults(BaseModel):
    schema_integrity: GateStatus = GateStatus.UNCHECKED
    structural_roundtrip: GateStatus = GateStatus.UNCHECKED
    visual_parity: GateStatus = GateStatus.UNCHECKED
    host_verification: GateStatus = GateStatus.UNCHECKED


class TranslationReceipt(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_: Literal["uep.translation-receipt/1"] = Field(
        default="uep.translation-receipt/1", alias="schema"
    )
    target_application: str
    target_version: Optional[str] = None
    delivery_level: Literal["E1", "E2", "E3"]
    semantics: List[SemanticMapping] = Field(default_factory=list)
    gates: GateResults = Field(default_factory=GateResults)
    overall: Literal["PASS", "FAIL", "PARTIAL"] = "PARTIAL"
    evidence_refs: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def update_overall(self) -> "TranslationReceipt":
        statuses = [
            self.gates.schema_integrity,
            self.gates.structural_roundtrip,
            self.gates.visual_parity,
            self.gates.host_verification,
        ]
        if GateStatus.FAIL in statuses or GateStatus.EXPIRED in statuses:
            self.overall = "FAIL"
        elif all(status == GateStatus.PASS for status in statuses):
            self.overall = "PASS"
        else:
            self.overall = "PARTIAL"
        return self
