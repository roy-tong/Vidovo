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
    aspect_ratio: Literal["16:9", "9:16", "auto"] = "auto"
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
    mode: Literal["discovery", "edit", "interop"] = "edit"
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
        "INTERRUPTED",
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

    def task_result(self) -> dict:
        """Project verified job state without treating rendering as adoption."""
        available = [item for item in self.artifacts if item.status == "AVAILABLE" and item.uri]
        evidence = list(dict.fromkeys([item.uri for item in available] + self.receipt_refs))
        completed = [f"已生成 {item.kind} 工件（{item.artifact_id}）" for item in available]
        scope = self.mode
        resume = f"vidovo job {self.job_id} --task-result"
        detail = f"当前步骤：{self.current_stage}"
        status = "running"
        missing = []
        action = {"kind": "command", "command": resume,
                  "description": "重新读取任务状态。", "requires_user": False}
        if self.status == "DELIVERED":
            status = "partial_result" if completed or evidence else "waiting_external"
            detail = (
                "候选镜头已交付，采用结果待记录。"
                if self.mode == "discovery"
                else (
                    "工程互操作转换已交付，宿主打开与编辑验收待完成。"
                    if self.mode == "interop"
                    else "工程交付已结束，成片质量和采用结果待验收。"
                )
            )
            action = {"kind": "instruction", "description": detail, "requires_user": True}
            missing.append({"code": "business_acceptance_pending", "detail": detail,
                            "scope": scope, "blocking": True})
        elif self.status in ("INTERRUPTED", "PARTIAL", "BLOCKED", "FAILED", "CANCELLED"):
            if self.status == "PARTIAL" and (completed or evidence):
                status = "partial_result"
            elif self.status == "BLOCKED":
                status = "waiting_external"
            else:
                status = "unable_to_complete"
            detail = self.error or {
                "INTERRUPTED": "任务在进程中断时停留在 RUNNING；完成恢复检查后可继续或修复。",
                "PARTIAL": "仍有请求的输出待生成。",
                "BLOCKED": "当前步骤需要可用的输入或运行环境。",
                "FAILED": "当前步骤失败。",
                "CANCELLED": "任务已取消。",
            }[self.status]
            missing.append({"code": self.status.lower(), "detail": detail,
                            "scope": scope, "blocking": True})
            if self.status == "INTERRUPTED":
                action = {"kind": "command",
                          "command": f"vidovo job {self.job_id} --recover --action auto",
                          "description": "先做恢复检查；可安全继续或进入局部修复。",
                          "requires_user": False}
            else:
                action = {"kind": "instruction",
                          "description": "核对所需输出和任务范围后，提交对应的新任务。",
                          "requires_user": True}
        return {
            "schema": "ovo.task-result/1", "task_id": self.job_id, "product": "vidovo",
            "status": status, "completed": completed, "observations": [detail],
            "evidence_refs": evidence, "missing_conditions": missing,
            "next_actions": [action], "user_decision_required": False, "resume_ref": resume,
        }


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
