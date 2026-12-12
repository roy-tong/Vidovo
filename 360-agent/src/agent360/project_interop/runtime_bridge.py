"""Bridge integrating Project Interoperability jobs into Vidovo's ``JobService``.

Every interop conversion submitted through ``vidovo project job`` or MCP
``submit_project_conversion`` runs inside ``JobService`` (WAL ``jobs.sqlite3``
leases, cross-process cancellation, interruption recovery, and
``ovo.task-result/1`` projection), so ``vidovo job <id>`` and
``vidovo cancel <id>`` operate on the exact same durable job record.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from agent360.jobs import ArtifactRef, JobManifest
from agent360.project_interop.jobs import InteropJob
from uep.interchange.codecs.base import Authorization
from uep.interchange.errors import InteropError
from uep.interchange.pipeline import ConversionOptions, InteropEngine


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def execute_interop_job(
    job: JobManifest,
    workspace: Path,
    cancelled: Callable[[], bool],
    report: Callable[[str, float], None],
    *,
    engine: Optional[InteropEngine] = None,
    authorization: Optional[Authorization] = None,
    adapter_options: Optional[Dict[str, Any]] = None,
) -> dict:
    """``JobService`` executor for ``mode == 'interop'`` conversion jobs."""

    source_path = Path(job.preferences.get("interop_source") or job.source_directory)
    target = str(job.preferences.get("interop_target") or "")
    output_dir = Path(job.preferences.get("interop_output_directory") or (workspace / "package"))
    raw_options = job.preferences.get("interop_options_json") or "{}"
    options_dict = json.loads(raw_options)
    options_dict.setdefault("target_application", target)
    opt_auth = options_dict.pop("authorization", None)
    opt_adapter = options_dict.pop("adapter_options", None)
    options = ConversionOptions.model_validate(options_dict)

    eff_auth = authorization
    if eff_auth is None:
        raw_auth = job.preferences.get("interop_authorization_json")
        if raw_auth:
            eff_auth = Authorization.model_validate(json.loads(raw_auth))
        elif isinstance(opt_auth, dict):
            eff_auth = Authorization.model_validate(opt_auth)
    eff_adapter_options: Dict[str, Any] = {}
    if isinstance(opt_adapter, dict):
        eff_adapter_options.update(opt_adapter)
    raw_adapter_opts = job.preferences.get("interop_adapter_options_json")
    if raw_adapter_opts:
        eff_adapter_options.update(json.loads(raw_adapter_opts))
    if adapter_options:
        eff_adapter_options.update(adapter_options)

    def progress(stage: str, value: float) -> None:
        if cancelled():
            raise InteropError("interop conversion cancelled", code="CANCELLED")
        report(stage.upper(), max(0.0, min(1.0, float(value))))

    active_engine = engine if engine is not None else InteropEngine()
    try:
        result = active_engine.convert(
            source_path,
            output_dir,
            options,
            authorization=eff_auth,
            adapter_options=eff_adapter_options or None,
            progress_callback=progress,
        )
    except InteropError as error:
        if error.code == "CANCELLED" or cancelled():
            return {"status": "CANCELLED", "artifacts": [], "receipt_refs": [], "error": str(error)}
        return {"status": "BLOCKED", "artifacts": [], "receipt_refs": [], "error": str(error)}

    result_path = _atomic_write_json(
        workspace / "result.json",
        result.model_dump(mode="json", by_alias=True),
    )
    receipt_refs = []
    receipt_path: Optional[Path] = None
    if result.receipt is not None:
        receipt_path = _atomic_write_json(
            workspace / "receipt.json",
            result.receipt.model_dump(mode="json", by_alias=True),
        )
        receipt_refs.append(str(receipt_path))

    artifacts = [
        ArtifactRef(
            artifact_id="interop_result",
            kind="interop_result",
            uri=str(result_path),
            status="AVAILABLE",
        )
    ]
    if result.output_directory and result.project_file:
        project_path = Path(result.output_directory) / result.project_file
        if project_path.is_file():
            artifacts.append(
                ArtifactRef(
                    artifact_id="interop_project",
                    kind="interop_project",
                    uri=str(project_path),
                    status="AVAILABLE",
                )
            )
    if receipt_path is not None:
        artifacts.append(
            ArtifactRef(
                artifact_id="interop_receipt",
                kind="interop_receipt",
                uri=str(receipt_path),
                status="AVAILABLE",
            )
        )

    job.stage_refs["result_path"] = str(result_path)
    if receipt_path is not None:
        job.stage_refs["receipt_path"] = str(receipt_path)
    if result.output_directory:
        job.stage_refs["output_directory"] = result.output_directory
    if result.warnings:
        job.stage_refs["warnings_json"] = json.dumps(result.warnings, ensure_ascii=False)

    final_status = result.status if result.status in ("DELIVERED", "PARTIAL", "BLOCKED") else "FAILED"
    try:
        from agent360.c01_contracts import export_c01_bundle

        projected_job = job.model_copy(update={"status": final_status, "artifacts": artifacts})
        c01 = export_c01_bundle(
            projected_job,
            authorization_ref=str(
                job.preferences.get("authorization_ref")
                or (eff_auth.authorization_id if eff_auth is not None and getattr(eff_auth, "authorization_id", None) else "")
                or (f"vidovo:interop:{job.job_id}" if final_status in ("DELIVERED", "PARTIAL") else "")
            ),
            workspace_id=str(workspace),
        )
        c01_path = _atomic_write_json(workspace / "c01-bundle.json", c01)
        job.stage_refs["c01_bundle_path"] = str(c01_path)
    except Exception:  # noqa: BLE001 - optional when ovo_acceptance is absent
        pass

    if result.status in ("DELIVERED", "PARTIAL", "BLOCKED"):
        return {
            "status": result.status,
            "artifacts": artifacts,
            "receipt_refs": receipt_refs,
            "error": "; ".join(result.warnings) if result.status == "BLOCKED" and result.warnings else None,
        }
    return {
        "status": "FAILED",
        "artifacts": artifacts,
        "receipt_refs": receipt_refs,
        "error": "; ".join(result.warnings) if result.warnings else f"conversion returned {result.status}",
    }


def interop_job_from_manifest(
    manifest: JobManifest, *, revision: int = 1
) -> InteropJob:
    """Project a ``JobService`` interop ``JobManifest`` into ``uep.interop-job/1``."""

    options_payload: Dict[str, Any] = {}
    raw_opts = manifest.preferences.get("interop_options_json")
    if raw_opts:
        try:
            options_payload = json.loads(raw_opts)
        except json.JSONDecodeError:
            options_payload = {}
    warnings = []
    raw_warnings = manifest.stage_refs.get("warnings_json")
    if raw_warnings:
        try:
            parsed = json.loads(raw_warnings)
            if isinstance(parsed, list):
                warnings = [str(w) for w in parsed]
        except json.JSONDecodeError:
            pass
    return InteropJob(
        job_id=manifest.job_id,
        status=manifest.status,
        created_at=manifest.created_at,
        updated_at=datetime.now(timezone.utc).isoformat(),
        revision=max(1, int(revision)),
        source=manifest.preferences.get("interop_source") or manifest.source_directory,
        target=manifest.preferences.get("interop_target") or "",
        output_directory=manifest.preferences.get("interop_output_directory")
        or manifest.stage_refs.get("output_directory", ""),
        options=options_payload,
        stage=manifest.current_stage.lower(),
        progress=manifest.progress,
        cancel_requested=manifest.cancel_requested,
        result_path=manifest.stage_refs.get("result_path"),
        receipt_path=manifest.stage_refs.get("receipt_path"),
        error=manifest.error,
        warnings=warnings,
    )
