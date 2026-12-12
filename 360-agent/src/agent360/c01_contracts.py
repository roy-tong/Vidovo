"""C-01 four-contract projections and Proof Bundle export for Vidovo."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from agent360 import __version__
from agent360.jobs import JobManifest


def export_c01_bundle(
    job: JobManifest,
    *,
    authorization_ref: str = "",
    business_owner_id: str = "editor-unassigned",
    workspace_id: str = "vidovo-workspace",
) -> Dict[str, Dict[str, Any]]:
    """Build Vidovo's four C-01 projections from a JobManifest with real evidence hashes."""
    from ovo_acceptance import adapters

    task_result = dict(job.task_result())
    refs = list(task_result.get("evidence_refs") or [])
    ev_hashes, missing = adapters.resolve_evidence_hashes(refs)
    has_completed = bool(task_result.get("completed"))
    if task_result.get("status") == "completed":
        if not str(authorization_ref or "").strip():
            task_result["status"] = "needs_decision"
            task_result["user_decision_required"] = True
            task_result["missing_conditions"] = list(task_result.get("missing_conditions") or []) + [{
                "code": "missing_authorization",
                "detail": "authorization_ref is required before completion",
                "blocking": True,
            }]
        elif not refs or missing:
            task_result["status"] = "partial_result" if has_completed else "unable_to_complete"
            task_result["missing_conditions"] = list(task_result.get("missing_conditions") or []) + [{
                "code": "unresolved_evidence",
                "detail": "missing or unresolved job artifacts: " + (", ".join(missing) if missing else "none"),
                "blocking": True,
            }]
    primary_artifact = next((ref for ref in refs if ref in ev_hashes), None)
    delegated_task = adapters.delegated_task_record(
        task_id=task_result["task_id"],
        product="vidovo",
        goal_type=f"spatial_{job.mode}",
        goal_ref=job.task or f"job:{job.job_id}",
        workspace_id=workspace_id,
        requested_artifacts=["mp4_deliverable", "uep_project", "shot_plan", "review_report"],
        business_owner_id=business_owner_id,
        authorization_ref=authorization_ref,
        state=adapters.delegated_state_for_task_status(
            task_result["status"],
            authorization_ref=authorization_ref,
        ),
    )
    result_receipt = adapters.receipt_from_task_result(
        task_result,
        origin_version=__version__,
        run_id=job.job_id,
        subject_id=job.job_id,
        source_ref="task-result.json",
        artifact_path=primary_artifact,
        evidence_sha256=ev_hashes,
        workspace_id=workspace_id,
    )
    service_capability = adapters.capability_descriptor("vidovo")
    return {
        "task_result": task_result,
        "delegated_task": delegated_task,
        "result_receipt": result_receipt,
        "service_capability": service_capability,
    }


def export_proof_bundle(
    out_dir: str | Path,
    *,
    job: JobManifest,
    artifact_bytes: bytes,
    artifact_name: str = "edit-review.json",
    owner: str = "vidovo-operator",
    classification: str = "synthetic",
) -> Path:
    """Export a read-only ``ovo.proof/1`` bundle for one Vidovo job deliverable."""
    from ovo_acceptance import adapters

    return adapters.export_artifact_proof_bundle(
        out_dir,
        product="vidovo",
        product_version=__version__,
        contract_id=f"vidovo-{job.job_id}",
        goal=job.task or f"Spatial edit job {job.job_id}",
        owner=owner,
        artifact_rel=f"artifacts/{artifact_name}",
        artifact_bytes=artifact_bytes,
        artifact_id="primary-delivery",
        classification=classification,
        action_name="vidovo_render_deliverable",
        tool_name="agent360.c01_contracts",
        limitation="Engineering-candidate proof only; real footage editorial review and NLE host verification remain separate.",
    )


__all__ = ["export_c01_bundle", "export_proof_bundle"]
