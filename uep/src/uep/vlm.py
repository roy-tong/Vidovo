from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Dict, List, Literal, Optional, Protocol, Union

from pydantic import BaseModel, ConfigDict, Field


CloudSubmission = Literal["NOT_ATTEMPTED", "ATTEMPTED", "CONFIRMED", "UNKNOWN"]


class ModelCallBudget:
    """Atomically acquire calls before provider execution; failed attempts are not released."""

    def __init__(self, max_calls: Optional[int] = None) -> None:
        if max_calls is not None and max_calls < 0:
            raise ValueError("max_calls must be non-negative")
        self.max_calls = max_calls
        self._calls = 0
        self._lock = threading.Lock()

    @property
    def calls(self) -> int:
        with self._lock:
            return self._calls

    @property
    def remaining(self) -> Optional[int]:
        with self._lock:
            if self.max_calls is None:
                return None
            return self.max_calls - self._calls

    def try_acquire(self) -> bool:
        with self._lock:
            if self.max_calls is not None and self._calls >= self.max_calls:
                return False
            self._calls += 1
            return True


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
    cloud_submission: CloudSubmission = "NOT_ATTEMPTED"
    error: Optional[str] = None
    cost_usd: Optional[float] = None


class VLMProvider(Protocol):
    name: str
    execution_location: Literal["local", "cloud"]

    def analyze(self, task: VLMTask) -> VLMJudgment:
        ...


class UnconfiguredVLMProvider:
    name = "unconfigured"
    execution_location = "local"

    def analyze(self, task: VLMTask) -> VLMJudgment:
        return VLMJudgment(
            candidate_id=task.candidate_id,
            provider=self.name,
            status="UNAVAILABLE",
            evidence_refs=task.evidence_refs,
            error="No VLM provider is configured",
        )


_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
_AUDIO_SUFFIXES = {".wav", ".mp3", ".aac", ".m4a", ".flac"}
_VIDEO_SUFFIXES = {".mp4", ".mov", ".insv", ".osv"}


def _evidence_kind_matches(task: "VLMTask") -> bool:
    for reference in task.evidence_refs:
        suffix = Path(reference).suffix.lower()
        if suffix in _IMAGE_SUFFIXES and task.evidence_kind != "frames":
            return False
        if suffix in _AUDIO_SUFFIXES and task.evidence_kind != "audio":
            return False
        if suffix in _VIDEO_SUFFIXES and task.evidence_kind != "original_video":
            return False
    return True


class VLMTaskRouter:
    def __init__(
        self,
        provider: Optional[VLMProvider] = None,
        max_calls: Optional[int] = None,
        max_evidence_items: int = 6,
        cloud_authorized: bool = False,
        cloud_consent: Optional[CloudConsent] = None,
        model_call_budget: Optional[ModelCallBudget] = None,
        audit_path: Optional[Union[str, Path]] = None,
    ) -> None:
        if max_calls is not None and max_calls < 0:
            raise ValueError("invalid VLM budget")
        if max_evidence_items <= 0:
            raise ValueError("invalid VLM budget")
        if (
            model_call_budget is not None
            and max_calls is not None
            and model_call_budget.max_calls != max_calls
        ):
            raise ValueError("max_calls conflicts with the shared model call budget")
        self.provider = provider or UnconfiguredVLMProvider()
        self.model_call_budget = model_call_budget or ModelCallBudget(10 if max_calls is None else max_calls)
        self.max_calls = self.model_call_budget.max_calls
        self.max_evidence_items = max_evidence_items
        self.cloud_authorized = cloud_authorized
        self.cloud_consent = cloud_consent
        self.audit_path = Path(audit_path) if audit_path is not None else None
        self.audit_events: List[dict] = []
        self._audit_lock = threading.Lock()

    @property
    def calls(self) -> int:
        return self.model_call_budget.calls

    @property
    def execution_location(self) -> str:
        location = getattr(self.provider, "execution_location", "cloud")
        return location if location == "local" else "cloud"

    def _authorization_scope(self) -> dict:
        if self.cloud_consent is None:
            return {"cloud_authorized": self.cloud_authorized}
        return {
            "allowed_assets": list(self.cloud_consent.allowed_assets),
            "allow_frames": self.cloud_consent.allow_frames,
            "allow_audio": self.cloud_consent.allow_audio,
            "allow_original_video": self.cloud_consent.allow_original_video,
            "retention_policy": self.cloud_consent.retention_policy,
            "revoked": self.cloud_consent.revoked,
        }

    @staticmethod
    def _evidence_sha256(evidence_ref: str) -> str:
        path = Path(evidence_ref)
        try:
            if path.is_file():
                digest = hashlib.sha256()
                with path.open("rb") as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
                return digest.hexdigest()
        except OSError:
            pass
        return hashlib.sha256(evidence_ref.encode("utf-8")).hexdigest()

    def _record_cloud_audit(
        self,
        task: VLMTask,
        judgment: VLMJudgment,
        error_type: Optional[str] = None,
    ) -> None:
        if error_type is None and judgment.error:
            error_type = "PROVIDER_REPORTED_FAILURE"
        event = {
            "schema": "uep.vlm-cloud-audit/1",
            "provider": self.provider.name,
            "model": judgment.model or getattr(self.provider, "model", None),
            "execution_location": self.execution_location,
            "asset_id": task.asset_id,
            "candidate_id": task.candidate_id,
            "evidence_kind": task.evidence_kind,
            "evidence_sha256": [self._evidence_sha256(ref) for ref in task.evidence_refs],
            "authorization_scope": self._authorization_scope(),
            "calls": self.calls,
            "cost_usd": judgment.cost_usd or 0.0,
            "status": judgment.status,
            "cloud_submission": judgment.cloud_submission,
            "error_type": error_type,
        }
        with self._audit_lock:
            self.audit_events.append(event)
            if self.audit_path is not None:
                self.audit_path.parent.mkdir(parents=True, exist_ok=True)
                with self.audit_path.open("a", encoding="utf-8") as audit_file:
                    audit_file.write(json.dumps(event, sort_keys=True) + "\n")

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
        if isinstance(self.provider, UnconfiguredVLMProvider):
            return self.provider.analyze(task)
        if not _evidence_kind_matches(task):
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.provider.name,
                status="BLOCKED",
                evidence_refs=task.evidence_refs,
                error="Evidence references do not match the declared evidence kind",
            )
        cloud_denied = self.execution_location == "cloud" and (
            not self.cloud_authorized
            or (self.cloud_consent is not None and not self.cloud_consent.allows(task))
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
        if not self.model_call_budget.try_acquire():
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.provider.name,
                status="BLOCKED",
                evidence_refs=task.evidence_refs,
                error=f"VLM call budget exceeded: {self.max_calls}",
            )
        try:
            judgment = self.provider.analyze(task)
        except Exception as error:
            if self.execution_location == "cloud":
                failure = VLMJudgment(
                    candidate_id=task.candidate_id,
                    provider=self.provider.name,
                    model=getattr(self.provider, "model", None),
                    status="FAILED",
                    evidence_refs=task.evidence_refs,
                    cloud_used=True,
                    cloud_submission="ATTEMPTED",
                    error=str(error),
                )
                try:
                    self._record_cloud_audit(task, failure, error_type=type(error).__name__)
                except Exception as audit_error:
                    setattr(error, "audit_error", str(audit_error))
            raise
        if self.execution_location == "cloud":
            if judgment.cloud_submission == "NOT_ATTEMPTED":
                if judgment.status in ("BLOCKED", "UNAVAILABLE"):
                    judgment.cloud_submission = "NOT_ATTEMPTED"
                else:
                    judgment.cloud_submission = "UNKNOWN"
            judgment.cloud_used = judgment.cloud_submission in (
                "ATTEMPTED",
                "CONFIRMED",
                "UNKNOWN",
            )
            self._record_cloud_audit(task, judgment)
        else:
            judgment.cloud_used = False
            judgment.cloud_submission = "NOT_ATTEMPTED"
        return judgment
