from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from agent360.model_budget import current_model_call_budget
from agent360.spatial.active import ActivePerceptionResult, ActivePerceptionTask, run_active_perception
from uep.vlm import CloudConsent, VLMTask, VLMTaskRouter


def build_job_vlm_router(
    provider,
    *,
    max_evidence_items: int = 6,
    cloud_authorized: bool = False,
    cloud_consent: Optional[CloudConsent] = None,
    audit_path: Optional[Path] = None,
) -> VLMTaskRouter:
    return VLMTaskRouter(
        provider=provider,
        max_evidence_items=max_evidence_items,
        cloud_authorized=cloud_authorized,
        cloud_consent=cloud_consent,
        model_call_budget=current_model_call_budget(),
        audit_path=audit_path,
    )


def analyze_with_job_budget(
    task: VLMTask,
    provider,
    *,
    max_evidence_items: int = 6,
    cloud_authorized: bool = False,
    cloud_consent: Optional[CloudConsent] = None,
    audit_path: Optional[Path] = None,
):
    location = getattr(provider, "execution_location", "cloud")
    if location != "local" and audit_path is None:
        raise ValueError("cloud VLM execution requires an audit_path")
    return build_job_vlm_router(
        provider,
        max_evidence_items=max_evidence_items,
        cloud_authorized=cloud_authorized,
        cloud_consent=cloud_consent,
        audit_path=audit_path,
    ).analyze(task)


def _evidence_sha256(reference: str) -> str:
    path = Path(reference)
    try:
        if path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            return digest.hexdigest()
    except OSError:
        pass
    return hashlib.sha256(reference.encode("utf-8")).hexdigest()


def _write_active_audit(
    audit_path: Path,
    provider,
    task: ActivePerceptionTask,
    result: ActivePerceptionResult,
    *,
    cloud_authorized: bool,
    cloud_consent: Optional[CloudConsent],
) -> None:
    event = {
        "schema": "agent360.active-cloud-audit/1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "provider": provider.name,
        "execution_location": getattr(provider, "execution_location", "cloud"),
        "asset_id": task.asset_id,
        "candidate_id": task.candidate_id,
        "cloud_authorized": cloud_authorized,
        "cloud_consent": (
            cloud_consent.model_dump(mode="json") if cloud_consent is not None else None
        ),
        "evidence_sha256": [_evidence_sha256(ref) for ref in result.evidence_refs],
        "status": result.status,
        "action": result.action,
        "iterations": result.iterations,
        "confidence": result.confidence,
    }
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    with audit_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, sort_keys=True) + "\n")


def run_active_with_job_budget(
    provider,
    task: ActivePerceptionTask,
    viewport_builder,
    *,
    max_iterations: int = 3,
    min_improvement: float = 0.05,
    cloud_authorized: bool = False,
    cloud_consent: Optional[CloudConsent] = None,
    audit_path: Optional[Path] = None,
) -> ActivePerceptionResult:
    location = getattr(provider, "execution_location", "cloud")
    if location != "local" and audit_path is None:
        raise ValueError("cloud active perception requires an audit_path")
    result = run_active_perception(
        provider,
        task,
        viewport_builder,
        max_iterations=max_iterations,
        min_improvement=min_improvement,
        model_call_budget=current_model_call_budget(),
        cloud_authorized=cloud_authorized,
        cloud_consent=cloud_consent,
    )
    if location != "local":
        _write_active_audit(
            audit_path,
            provider,
            task,
            result,
            cloud_authorized=cloud_authorized,
            cloud_consent=cloud_consent,
        )
    return result
