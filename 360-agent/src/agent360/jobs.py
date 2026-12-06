from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class JobModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class ResourceBudget(JobModel):
    max_analysis_seconds: Optional[int] = Field(default=None, gt=0)
    max_render_seconds: Optional[int] = Field(default=None, gt=0)
    max_model_calls: Optional[int] = Field(default=None, ge=0)
    max_disk_bytes: Optional[int] = Field(default=None, gt=0)


class OutputTarget(JobModel):
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    individual_clips: bool = True
    highlight_reel: bool = True
    target_duration_seconds: Optional[int] = Field(default=None, gt=0)
    format: Literal["mp4"] = "mp4"
    include_uep: bool = False

    @model_validator(mode="after")
    def validate_delivery(self) -> "OutputTarget":
        if not self.individual_clips and not self.highlight_reel and not self.include_uep:
            raise ValueError("at least one delivery output must be enabled")
        return self


class ArtifactRef(JobModel):
    artifact_id: str
    kind: str
    uri: Optional[str] = None
    status: Literal["PENDING", "AVAILABLE", "FAILED"] = "PENDING"
    metadata: Dict[str, str] = Field(default_factory=dict)


class JobManifest(JobModel):
    schema_: Literal["agent360.job-manifest/1"] = Field(
        default="agent360.job-manifest/1", alias="schema"
    )
    job_id: str
    mode: Literal["discovery", "edit"] = "edit"
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    source_directory: str
    task: str
    preferences: Dict[str, str] = Field(default_factory=dict)
    output: OutputTarget = Field(default_factory=OutputTarget)
    budget: ResourceBudget = Field(default_factory=ResourceBudget)
    stage_refs: Dict[str, str] = Field(default_factory=dict)
    artifacts: List[ArtifactRef] = Field(default_factory=list)
    receipt_refs: List[str] = Field(default_factory=list)
    status: Literal[
        "QUEUED",
        "RUNNING",
        "PARTIAL",
        "BLOCKED",
        "FAILED",
        "CANCELLED",
        "DELIVERED",
    ] = "QUEUED"
    current_stage: str = "QUEUED"
    progress: float = Field(default=0, ge=0, le=1)
    cancel_requested: bool = False
    error: Optional[str] = None


def submit_edit_job(
    source_directory: str,
    task: str,
    preferences: Optional[Dict[str, str]] = None,
    output: Optional[OutputTarget] = None,
    budget: Optional[ResourceBudget] = None,
) -> JobManifest:
    return JobManifest(
        job_id=f"job_{uuid.uuid4().hex[:16]}",
        source_directory=source_directory,
        task=task,
        preferences=preferences or {},
        output=output or OutputTarget(),
        budget=budget or ResourceBudget(),
    )
