from __future__ import annotations

from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CandidateScores(BaseModel):
    highlight: Optional[float] = None
    composition: Optional[float] = None
    motion_quality: Optional[float] = None
    technical_quality: Optional[float] = None


class ShotCandidate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_: Literal["uep.shot-candidate/1"] = Field(default="uep.shot-candidate/1", alias="schema")
    candidate_id: str
    asset_id: str
    source_range_ns: Tuple[int, int]
    event: Dict[str, str]
    subjects: List[str] = Field(default_factory=list)
    viewpoint: Dict[str, str]
    motion: Dict[str, str]
    narrative_role: Optional[str] = None
    scores: CandidateScores = Field(default_factory=CandidateScores)
    evidence_refs: List[str] = Field(default_factory=list)
    status: Literal["UNVERIFIED", "VERIFIED", "SELECTED", "REJECTED"] = "UNVERIFIED"

    @model_validator(mode="after")
    def validate_range(self) -> "ShotCandidate":
        start, end = self.source_range_ns
        if start < 0 or end <= start:
            raise ValueError("shot candidate source range must be positive and non-empty")
        return self
