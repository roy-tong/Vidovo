from __future__ import annotations

from typing import Dict, List, Literal, Optional, Protocol

from pydantic import BaseModel, ConfigDict, Field


class VLMModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CloudConsent(VLMModel):
    allowed_assets: List[str]
    allow_frames: bool = True
    allow_audio: bool = False
    allow_original_video: bool = False
    retention_policy: Literal["delete_after_task", "delete_after_review", "provider_policy"]
    revoked: bool = False

    def allows(self, task: "VLMTask") -> bool:
        if self.revoked or task.asset_id not in self.allowed_assets:
            return False
        permissions = {
            "frames": self.allow_frames,
            "audio": self.allow_audio,
            "original_video": self.allow_original_video,
            "metadata": True,
        }
        return permissions[task.evidence_kind]


class VLMTask(VLMModel):
    task_type: Literal["event_semantics", "subject_relation", "photography_value"]
    candidate_id: str
    asset_id: str
    source_range_ns: List[int]
    evidence_refs: List[str]
    evidence_kind: Literal["frames", "audio", "original_video", "metadata"] = "frames"
    requires_cloud: bool = False


class VLMJudgment(VLMModel):
    schema_: Literal["uep.vlm-judgment/1"] = Field(default="uep.vlm-judgment/1", alias="schema")
    candidate_id: str
    provider: str
    model: Optional[str] = None
    status: Literal["UNAVAILABLE", "BLOCKED", "FAILED", "UNVERIFIED", "VERIFIED"]
    event_type: Optional[str] = None
    narrative_role: Optional[str] = None
    rationale: Optional[str] = None
    scores: Dict[str, float] = Field(default_factory=dict)
    evidence_refs: List[str]
    cloud_used: bool = False
    error: Optional[str] = None
    cost_usd: Optional[float] = None


class VLMProvider(Protocol):
    name: str

    def analyze(self, task: VLMTask) -> VLMJudgment:
        ...


class UnconfiguredVLMProvider:
    name = "unconfigured"

    def analyze(self, task: VLMTask) -> VLMJudgment:
        return VLMJudgment(
            candidate_id=task.candidate_id,
            provider=self.name,
            status="UNAVAILABLE",
            evidence_refs=task.evidence_refs,
            error="No VLM provider is configured",
        )


class VLMTaskRouter:
    def __init__(
        self,
        provider: Optional[VLMProvider] = None,
        max_calls: int = 10,
        max_evidence_items: int = 6,
        cloud_authorized: bool = False,
        cloud_consent: Optional[CloudConsent] = None,
    ) -> None:
        if max_calls < 0 or max_evidence_items <= 0:
            raise ValueError("invalid VLM budget")
        self.provider = provider or UnconfiguredVLMProvider()
        self.max_calls = max_calls
        self.max_evidence_items = max_evidence_items
        self.cloud_authorized = cloud_authorized
        self.cloud_consent = cloud_consent
        self.calls = 0

    def analyze(self, task: VLMTask) -> VLMJudgment:
        if not task.evidence_refs:
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.provider.name,
                status="FAILED",
                evidence_refs=[],
                error="VLM analysis requires local proxy evidence",
            )
        if len(task.evidence_refs) > self.max_evidence_items:
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.provider.name,
                status="BLOCKED",
                evidence_refs=task.evidence_refs,
                error=f"Evidence budget exceeded: {len(task.evidence_refs)} > {self.max_evidence_items}",
            )
        cloud_denied = task.requires_cloud and (
            (self.cloud_consent is not None and not self.cloud_consent.allows(task))
            or (self.cloud_consent is None and not self.cloud_authorized)
        )
        if cloud_denied:
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.provider.name,
                status="BLOCKED",
                evidence_refs=task.evidence_refs,
                cloud_used=False,
                error="Cloud VLM was not authorized for this task and evidence type",
            )
        if self.calls >= self.max_calls:
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.provider.name,
                status="BLOCKED",
                evidence_refs=task.evidence_refs,
                error=f"VLM call budget exceeded: {self.max_calls}",
            )
        self.calls += 1
        judgment = self.provider.analyze(task)
        judgment.cloud_used = task.requires_cloud and judgment.status in ("UNVERIFIED", "VERIFIED")
        return judgment
