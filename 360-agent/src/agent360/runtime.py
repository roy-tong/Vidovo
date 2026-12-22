from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Optional

from agent360.jobs import ArtifactRef, JobManifest, OutputTarget, ResourceBudget, submit_edit_job
from agent360.job_store import JobConflict, JobStore, RESULT_STATUSES, job_lock
from agent360 import telemetry as ovo_telemetry

JobExecutor = Callable[[JobManifest, Path, Callable[[], bool], Callable[[str, float], None]], dict]


def _resolve_workspace_root(workspace: Optional[Path] = None) -> Path:
    if workspace is not None:
        return Path(workspace).expanduser().resolve()
    env_workspace = os.environ.get("AGENT360_WORKSPACE")
    if env_workspace:
        return Path(env_workspace).expanduser().resolve()
    current = Path.cwd().resolve()
    markers = (".git", "pyproject.toml", "uep.json", ".vidovo-workspace")
    for candidate in (current, *current.parents):
        if any((candidate / marker).exists() for marker in markers):
            return candidate
    return current


def default_runtime_root(workspace: Optional[Path] = None) -> Path:
    """Stable user-level runtime root partitioned by resolved workspace/project root."""
    override = os.environ.get("AGENT360_RUNTIME_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":  # pragma: no cover - exercised on Windows CI
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":  # pragma: no cover - platform-specific
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    digest = hashlib.sha256(str(_resolve_workspace_root(workspace)).encode("utf-8")).hexdigest()[:16]
    return base / "ovo" / "vidovo" / "workspaces" / digest


class JobService:
    def __init__(self, storage_root: Path, executor: JobExecutor, workers: int = 1) -> None:
        self.storage_root = storage_root.resolve()
        self.storage_root.mkdir(parents=True, exist_ok=True)
        self.executor = executor
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self._jobs: Dict[str, JobManifest] = {}
        self._revisions: Dict[str, int] = {}
        self._lock = threading.Lock()
        self.store = JobStore(self.storage_root)
        self._recover_stale_running()

    def _job_directory(self, job_id: str) -> Path:
        return self.storage_root / job_id

    def _job_path(self, job_id: str) -> Path:
        return self._job_directory(job_id) / "job.json"

    def _runner_path(self, job_id: str) -> Path:
        return self._job_directory(job_id) / "runner.json"

    @staticmethod
    def _process_start_marker(pid: int) -> str:
        """Best-effort process start marker to detect PID reuse."""
        try:
            completed = subprocess.run(
                ["ps", "-o", "lstart=", "-p", str(pid)],
                capture_output=True, text=True, timeout=2, check=False)
        except (OSError, subprocess.SubprocessError):
            return ""
        return " ".join(completed.stdout.split())

    @classmethod
    def _pid_alive(cls, pid: int, start_marker: str = "") -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        if start_marker:
            current = cls._process_start_marker(pid)
            if current and current != start_marker:
                return False
        return True

    def _owner_alive(self, job_id: str, runner: Path) -> bool:
        """Check SQLite lease first (authoritative), falling back to legacy runner.json."""
        import time as _time

        snap = self.store.snapshot(job_id)
        if snap and str(snap.get("lease_owner") or ""):
            expires = float(snap.get("lease_expires_at") or 0)
            pid = int(snap.get("lease_pid") or 0)
            marker = str(snap.get("lease_start_marker") or "")
            if expires > _time.time() and self._pid_alive(pid, marker):
                return True
            # Lease explicitly recorded in SQLite is expired or dead; authoritative.
            return False
        if runner.is_file():
            try:
                runner_doc = json.loads(runner.read_text(encoding="utf-8"))
                pid = int(runner_doc.get("pid") or 0)
                return self._pid_alive(pid, str(runner_doc.get("process_start") or ""))
            except (ValueError, TypeError, json.JSONDecodeError, OSError):
                return False
        return False

    def _recover_stale_running(self) -> None:
        """Mark RUNNING jobs whose owning process is gone as INTERRUPTED.

        A live runner is left alone: another process may share this runtime
        directory. Recovery never re-runs work on startup; it only records the
        interruption so the caller can resume or repair deliberately.
        """
        for directory in sorted(self.storage_root.iterdir()):
            if not directory.is_dir() or not (directory / "job.json").is_file():
                continue
            try:
                job = JobManifest.model_validate_json(
                    (directory / "job.json").read_text(encoding="utf-8"))
            except Exception:
                continue
            if self.store.snapshot(job.job_id) is None:
                self.store.seed_from_manifest(
                    job.job_id, status=job.status,
                    cancel_requested=job.cancel_requested,
                    current_stage=job.current_stage, progress=job.progress)
            if job.status != "RUNNING":
                continue
            runner = directory / "runner.json"
            owner_alive = self._owner_alive(job.job_id, runner)
            if owner_alive:
                continue
            job.stage_refs["previous_stage"] = job.current_stage
            job.status = "INTERRUPTED"
            job.current_stage = "INTERRUPTED"
            job.error = "process_interrupted: the owning process exited while the job was RUNNING"
            snap = self.store.snapshot(job.job_id)
            self._write(job, expected_revision=int(snap["revision"]) if snap else None)
            try:
                runner.unlink()
            except FileNotFoundError:
                pass
            ovo_telemetry.emit(
                "job.interrupted", task_id=job.job_id, run_id=job.job_id,
                status="blocked", error_code="process_interrupted",
                product_status="interrupted", product_event="video.job.interrupted",
                details={"mode": job.mode, "stage_id": job.current_stage.lower(),
                         "reason_code": "process_interrupted"})

    def _write(self, job: JobManifest, *, expected_revision: Optional[int] = None) -> None:
        directory = self._job_directory(job.job_id)
        directory.mkdir(parents=True, exist_ok=True)
        with job_lock(directory):
            self._write_locked(job, expected_revision=expected_revision)

    def _write_locked(self, job: JobManifest, *,
                      expected_revision: Optional[int] = None) -> None:
        directory = self._job_directory(job.job_id)
        directory.mkdir(parents=True, exist_ok=True)
        # Validate CAS and advance the SQLite revision before replacing job.json
        # so a revision conflict never clobbers the on-disk manifest.
        revision = self.store.upsert(
            job.job_id, status=job.status,
            cancel_requested=job.cancel_requested,
            current_stage=job.current_stage, progress=job.progress,
            expected_revision=expected_revision)
        target = directory / "job.json"
        temporary = directory / (".job.json.%s.tmp" % uuid.uuid4().hex)
        try:
            with temporary.open("w", encoding="utf-8") as stream:
                stream.write(job.model_dump_json(by_alias=True, indent=2))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            try:
                directory_fd = os.open(directory, os.O_DIRECTORY)
            except (AttributeError, OSError):
                directory_fd = None
            if directory_fd is not None:
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        with self._lock:
            self._jobs[job.job_id] = job
            self._revisions[job.job_id] = revision

    def _read_manifest(self, job_id: str) -> JobManifest:
        path = self._job_path(job_id)
        if not path.exists():
            raise KeyError(f"unknown job: {job_id}")
        return JobManifest.model_validate_json(path.read_text(encoding="utf-8"))

    def submit(
        self,
        source_directory: str,
        task: str,
        preferences: Optional[Dict[str, str]] = None,
        output: Optional[OutputTarget] = None,
        budget: Optional[ResourceBudget] = None,
        mode: str = "edit",
    ) -> JobManifest:
        job = submit_edit_job(source_directory, task, preferences, output, budget)
        job.mode = mode
        job.stage_refs["workspace"] = str(self._job_directory(job.job_id))
        self._write(job)
        ovo_telemetry.emit(
            "job.submitted", task_id=job.job_id, run_id=job.job_id, status="pending",
            product_status="queued", product_event="video.job.submitted",
            details={"mode": job.mode, "stage_id": "queued"})
        self.pool.submit(self._run, job.job_id)
        return job

    def submit_interop(
        self,
        source: str,
        target: str,
        output_directory: str,
        options: Optional[Dict[str, object]] = None,
        *,
        wait: bool = False,
    ) -> JobManifest:
        """Submit a project-interop conversion job into the unified JobService runtime."""

        payload = dict(options or {})
        payload.setdefault("target_application", target)
        preferences = {
            "interop_source": str(source),
            "interop_target": str(target),
            "interop_output_directory": str(output_directory),
            "interop_options_json": json.dumps(payload, ensure_ascii=False),
        }
        job = submit_edit_job(
            str(source),
            f"convert {Path(source).name} -> {target}",
            preferences=preferences,
        )
        job.mode = "interop"
        job.stage_refs["workspace"] = str(self._job_directory(job.job_id))
        job.stage_refs["output_directory"] = str(output_directory)
        self._write(job)
        ovo_telemetry.emit(
            "job.submitted", task_id=job.job_id, run_id=job.job_id, status="pending",
            product_status="queued", product_event="video.job.submitted",
            details={"mode": job.mode, "stage_id": "queued"})
        if wait:
            self._run(job.job_id)
            return self.get_job(job.job_id)
        self.pool.submit(self._run, job.job_id)
        return job

    def list_jobs(self, *, mode: Optional[str] = None, limit: int = 100) -> list[JobManifest]:
        items: list[JobManifest] = []
        for directory in sorted(self.storage_root.iterdir()):
            if not directory.is_dir() or not (directory / "job.json").is_file():
                continue
            try:
                manifest = self.get_job(directory.name)
            except Exception:
                continue
            if mode is not None and manifest.mode != mode:
                continue
            items.append(manifest)
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items[: max(0, limit)]

    def _update(self, job_id: str, **changes) -> None:
        directory = self._job_directory(job_id)
        with job_lock(directory):
            job = self._read_manifest(job_id)
            row = self.store.snapshot(job_id)
            if row is not None:
                if row["cancel_requested"]:
                    job.cancel_requested = True
                if row["status"] == "CANCELLED" and "status" not in changes:
                    changes["status"] = "CANCELLED"
                    changes["current_stage"] = "CANCELLED"
            previous_status = job.status
            previous_stage = job.current_stage
            expected_rev = int(row["revision"]) if row is not None else None
            for key, value in changes.items():
                setattr(job, key, value)
            self._write_locked(job, expected_revision=expected_rev)
        self._emit_transition(job, previous_status, previous_stage)

    def _emit_transition(self, job: JobManifest, previous_status: str,
                         previous_stage: str) -> None:
        """Project a state change; the job manifest remains authoritative."""
        task_id = ovo_telemetry.safe_id(job.job_id)
        details = {"mode": job.mode, "stage_id": str(job.current_stage or "unknown").lower()}
        if job.status != previous_status:
            if job.status == "RUNNING":
                ovo_telemetry.emit(
                    "job.started", task_id=task_id, run_id=task_id, status="pending",
                    product_status="running", product_event="video.job.started",
                    details=details)
            elif job.status == "DELIVERED":
                ovo_telemetry.emit(
                    "job.delivered", task_id=task_id, run_id=task_id, status="completed",
                    product_status="delivered_pending_acceptance",
                    product_event="video.job.delivered",
                    details={**details, "artifact_type": "video", "artifact_format": "mp4"})
                ovo_telemetry.emit(
                    "delivery.ready", task_id=task_id, run_id=task_id, status="pending",
                    product_status="ready_for_acceptance",
                    product_event="video.delivery.ready",
                    details={**details, "artifact_type": "video", "artifact_format": "mp4"})
            elif job.status == "PARTIAL":
                ovo_telemetry.emit(
                    "job.delivered", task_id=task_id, run_id=task_id,
                    status="indeterminate", product_status="partial",
                    product_event="video.job.delivered",
                    details={**details, "artifact_type": "video", "artifact_format": "mp4",
                             "reason_code": "partial_output"})
            elif job.status == "INTERRUPTED":
                ovo_telemetry.emit(
                    "job.interrupted", task_id=task_id, run_id=task_id, status="blocked",
                    error_code="process_interrupted", product_status="interrupted",
                    product_event="video.job.interrupted",
                    details={**details, "reason_code": "process_interrupted"})
            elif job.status == "BLOCKED":
                ovo_telemetry.emit(
                    "job.failed", task_id=task_id, run_id=task_id, status="blocked",
                    error_code="job_blocked", product_status="blocked",
                    product_event="video.job.failed",
                    details={**details, "reason_code": "job_blocked"})
            elif job.status == "FAILED":
                ovo_telemetry.emit(
                    "job.failed", task_id=task_id, run_id=task_id, status="failed",
                    error_code="job_failed", product_status="failed",
                    product_event="video.job.failed",
                    details={**details, "reason_code": "job_failed"})
            elif job.status == "CANCELLED":
                ovo_telemetry.emit(
                    "job.failed", task_id=task_id, run_id=task_id, status="cancelled",
                    product_status="cancelled", product_event="video.job.cancelled",
                    details={**details, "reason_code": "cancelled"})
        if job.current_stage != previous_stage and job.status == "RUNNING":
            if previous_stage and previous_stage not in ("QUEUED", "RUNNING"):
                ovo_telemetry.emit(
                    "step.completed", task_id=task_id, run_id=task_id, status="completed",
                    product_event="video.stage.completed",
                    details={"stage_id": str(previous_stage).lower(), "phase": "stage"})
            ovo_telemetry.emit(
                "step.started", task_id=task_id, run_id=task_id, status="pending",
                product_event="video.stage.started",
                details={"stage_id": str(job.current_stage).lower(), "phase": "stage"})
        if job.status in ("DELIVERED", "PARTIAL") and previous_stage not in (
                "QUEUED", "RUNNING", "DELIVERED"):
            ovo_telemetry.emit(
                "step.completed", task_id=task_id, run_id=task_id,
                status="completed" if job.status == "DELIVERED" else "indeterminate",
                product_event="video.stage.completed",
                details={"stage_id": str(previous_stage).lower(), "phase": "stage"})
        if job.status in ("FAILED", "BLOCKED") and job.status != previous_status:
            ovo_telemetry.emit(
                "step.failed", task_id=task_id, run_id=task_id,
                status="blocked" if job.status == "BLOCKED" else "failed",
                error_code="job_blocked" if job.status == "BLOCKED" else "job_failed",
                product_event="video.stage.failed",
                details={"stage_id": str(previous_stage or job.current_stage).lower(),
                         "phase": "stage", "reason_code": job.status.lower()})

    def _run(self, job_id: str) -> None:
        owner = "vidovo:%s:%s" % (os.getpid(), uuid.uuid4().hex)
        start_marker = self._process_start_marker(os.getpid())
        if not self.store.acquire_lease(
                job_id, owner=owner, pid=os.getpid(), start_marker=start_marker):
            return
        stop = threading.Event()

        def heartbeat() -> None:
            while not stop.wait(60.0):
                try:
                    if not self.store.renew_lease(job_id, owner=owner):
                        return
                except Exception:  # noqa: BLE001 - a lost lease is handled by the runner
                    return

        pulse = threading.Thread(target=heartbeat, daemon=True)
        pulse.start()
        runner = self._runner_path(job_id)
        try:
            job = self.get_job(job_id)
            if job.cancel_requested or job.status == "CANCELLED":
                self._update(job_id, status="CANCELLED", current_stage="CANCELLED", progress=0)
                return
            runner.parent.mkdir(parents=True, exist_ok=True)
            temporary = runner.with_suffix(".json.tmp-%s" % uuid.uuid4().hex)
            try:
                temporary.write_text(json.dumps({
                    "pid": os.getpid(),
                    "process_start": start_marker,
                    "instance_token": uuid.uuid4().hex,
                    "lease_owner": owner,
                    "started_at": datetime.now(timezone.utc).isoformat(),
                }), encoding="utf-8")
                os.replace(temporary, runner)
            finally:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
            attempt_id = ovo_telemetry.new_attempt_id()
            with ovo_telemetry.bind(task_id=job_id, run_id=job_id):
                with ovo_telemetry.attempt(attempt_id):
                    self._update(job_id, status="RUNNING", current_stage="INSPECT", progress=0.05)
                    try:
                        from agent360.model_budget import bind_model_call_budget, model_call_budget_for_job

                        with bind_model_call_budget(model_call_budget_for_job(job)):
                            result = self.executor(
                                job,
                                self._job_directory(job_id),
                                lambda: self.get_job(job_id).cancel_requested,
                                lambda stage, progress: self._update(job_id, current_stage=stage, progress=progress),
                            )
                        if self.get_job(job_id).cancel_requested:
                            self._update(job_id, status="CANCELLED", current_stage="CANCELLED")
                            return
                        result_status = str(result.get("status") or "").upper()
                        allowed_statuses = (
                            RESULT_STATUSES | {"BLOCKED", "CANCELLED"}
                            if job.mode == "interop"
                            else RESULT_STATUSES | {"CANCELLED"}
                        )
                        if result_status not in allowed_statuses:
                            raise ValueError(
                                "executor returned an invalid result status %r; only %s may complete a job"
                                % (result.get("status"), ", ".join(sorted(RESULT_STATUSES))))
                        terminal_stage = (
                            result_status
                            if result_status in ("BLOCKED", "CANCELLED")
                            else "DELIVERED"
                        )
                        self._update(
                            job_id,
                            status=result_status,
                            current_stage=terminal_stage,
                            progress=1 if result_status in RESULT_STATUSES else job.progress,
                            artifacts=result.get("artifacts", []),
                            receipt_refs=result.get("receipt_refs", []),
                            stage_refs=dict(job.stage_refs),
                            error=result.get("error"),
                        )
                    except Exception as error:
                        if self.get_job(job_id).cancel_requested:
                            self._update(job_id, status="CANCELLED", current_stage="CANCELLED")
                        else:
                            self._update(job_id, status="FAILED", current_stage="FAILED",
                                         stage_refs=dict(job.stage_refs), error=str(error))
        finally:
            stop.set()
            pulse.join(timeout=2.0)
            try:
                runner.unlink()
            except FileNotFoundError:
                pass
            self.store.release_lease(job_id, owner=owner)

    def get_job(self, job_id: str) -> JobManifest:
        path = self._job_path(job_id)
        snapshot = self.store.snapshot(job_id)
        with self._lock:
            cached = self._jobs.get(job_id)
            cached_revision = self._revisions.get(job_id, -1)
            if cached is not None and snapshot is not None:
                if int(snapshot["revision"]) <= cached_revision:
                    if not snapshot["cancel_requested"] or cached.cancel_requested:
                        return cached
        if not path.exists():
            raise KeyError(f"unknown job: {job_id}")
        with job_lock(self._job_directory(job_id)):
            job = JobManifest.model_validate_json(path.read_text(encoding="utf-8"))
            snapshot = self.store.snapshot(job_id)
            if snapshot is None:
                self.store.seed_from_manifest(
                    job_id, status=job.status, cancel_requested=job.cancel_requested,
                    current_stage=job.current_stage, progress=job.progress)
                snapshot = self.store.snapshot(job_id)
            self.store.merge_manifest_state(job)
        new_revision = int(snapshot["revision"]) if snapshot else 0
        with self._lock:
            if new_revision >= self._revisions.get(job_id, -1):
                self._jobs[job_id] = job
                self._revisions[job_id] = new_revision
            else:
                return self._jobs[job_id]
        return job

    def cancel_job(self, job_id: str) -> JobManifest:
        from uep.backends import terminate_active_backend_processes

        directory = self._job_directory(job_id)
        with job_lock(directory):
            job = self._read_manifest(job_id)
            if self.store.snapshot(job_id) is None:
                self.store.seed_from_manifest(
                    job_id, status=job.status, cancel_requested=job.cancel_requested,
                    current_stage=job.current_stage, progress=job.progress)
            updated_row = self.store.request_cancel(job_id)
            job.cancel_requested = True
            job.status = str(updated_row["status"])
            job.current_stage = str(updated_row["current_stage"])
            target = directory / "job.json"
            temp = directory / f".job.{uuid.uuid4().hex}.tmp"
            temp.write_text(job.model_dump_json(indent=2), encoding="utf-8")
            os.replace(temp, target)
            with self._lock:
                self._jobs[job.job_id] = job
                self._revisions[job.job_id] = int(updated_row["revision"])
        # Immediately terminate any active external backend process groups spawned in this runner
        # so stitching/encoding halts and stops writing frames right away.
        terminate_active_backend_processes()
        if job.status == "CANCELLED":
            ovo_telemetry.emit(
                "job.failed", task_id=job.job_id, run_id=job.job_id, status="cancelled",
                product_status="cancelled", product_event="video.job.cancelled",
                details={"mode": job.mode, "stage_id": "cancelled",
                         "reason_code": "cancelled"})
        return job

    def recovery_check(self, job_id: str) -> dict:
        """Read-only check: what can safely resume, repair or block."""
        from agent360.spatial.workflows import NAMESPACE
        from uep.project import UEPProject

        job = self.get_job(job_id)
        if job.status not in ("INTERRUPTED", "RUNNING"):
            raise ValueError(f"recovery check requires an interrupted job; current status is {job.status}")
        owner_alive = self._owner_alive(job_id, self._runner_path(job_id))
        source_exists = Path(job.source_directory).exists()
        project_path = Path(job.stage_refs.get("project_path") or "")
        project_exists = bool(job.stage_refs.get("project_path")) and project_path.is_file()
        failed_shots = []
        checkpoint_error = None
        if project_exists:
            try:
                project = UEPProject.open(project_path)
                checkpoint = project.read_extension(NAMESPACE, "shot_plans")
                failed_shots = [row.get("shot_id") for row in checkpoint.get("shot_results", [])
                                if row.get("render_status") == "FAILED" and row.get("shot_id")]
            except Exception as error:  # a broken checkpoint is reported, not hidden
                checkpoint_error = str(error)
        can_resume = source_exists and not owner_alive
        can_repair = (job.mode == "edit" and project_exists and not owner_alive
                      and checkpoint_error is None)
        if owner_alive:
            recommended = "wait"
        elif can_repair:
            recommended = "repair"
        elif can_resume:
            recommended = "resume"
        else:
            recommended = "blocked"
        return {
            "schema": "vidovo.job-recovery/1", "job_id": job.job_id,
            "status": job.status, "owner_alive": owner_alive,
            "previous_stage": job.stage_refs.get("previous_stage", ""),
            "source_exists": source_exists, "project_exists": project_exists,
            "checkpoint_error": checkpoint_error, "failed_shots": failed_shots,
            "available_artifacts": [item.artifact_id for item in job.artifacts
                                    if item.status == "AVAILABLE" and item.uri],
            "can_resume": can_resume, "can_repair": can_repair,
            "recommended_action": recommended,
            "boundary": "恢复检查只读；继续会从头重跑该任务，修复只重建指定镜头，既不代表质量验收也不代表用户接受。",
        }

    def recover_job(self, job_id: str, action: str = "auto") -> dict:
        """Move an interrupted job to resume, repair-ready or blocked."""
        job = self.get_job(job_id)
        if job.status == "RUNNING":
            self._recover_stale_running()
            job = self.get_job(job_id)
        if job.status != "INTERRUPTED":
            raise ValueError(f"recover requires an interrupted job; current status is {job.status}")
        report = self.recovery_check(job_id)
        if action not in ("auto", "resume", "repair", "blocked", "wait"):
            raise ValueError("recovery action must be auto, resume, repair, blocked or wait")
        resolved = report["recommended_action"] if action == "auto" else action
        if resolved == "wait":
            return {"schema": "vidovo.job-recovery-result/1", "job_id": job_id,
                    "action": "wait", "status": job.status, "check": report,
                    "boundary": report["boundary"]}
        if resolved == "resume":
            if not report["can_resume"]:
                raise ValueError("resume is not safe: the source directory is missing")
            job.error = None
            job.status = "QUEUED"
            job.current_stage = "QUEUED"
            job.progress = 0
            job.stage_refs.pop("previous_stage", None)
            job.stage_refs["recovery_action"] = "resume"
            snap = self.store.snapshot(job_id)
            self._write(job, expected_revision=int(snap["revision"]) if snap else None)
            ovo_telemetry.emit(
                "job.recovered", task_id=job_id, run_id=job_id, status="pending",
                product_status="resumed", product_event="video.job.recovered",
                details={"mode": job.mode, "stage_id": "queued", "reason_code": "resume"})
            self.pool.submit(self._run, job_id)
        elif resolved == "repair":
            if not report["can_repair"]:
                raise ValueError("repair is not available: a readable project checkpoint is required")
            job.status = "PARTIAL"
            job.current_stage = "RECOVERY_REPAIR"
            job.stage_refs["recovery_action"] = "repair"
            snap = self.store.snapshot(job_id)
            self._write(job, expected_revision=int(snap["revision"]) if snap else None)
            ovo_telemetry.emit(
                "job.recovered", task_id=job_id, run_id=job_id, status="pending",
                product_status="repair_ready", product_event="video.job.recovered",
                details={"mode": job.mode, "stage_id": "recovery_repair",
                         "reason_code": "repair"})
        elif resolved == "blocked":
            job.status = "BLOCKED"
            job.current_stage = "RECOVERY_BLOCKED"
            job.error = ("recovery blocked: source directory is missing and no readable "
                         "project checkpoint is available")
            snap = self.store.snapshot(job_id)
            self._write(job, expected_revision=int(snap["revision"]) if snap else None)
            ovo_telemetry.emit(
                "job.recovered", task_id=job_id, run_id=job_id, status="blocked",
                error_code="recovery_blocked", product_status="blocked",
                product_event="video.job.recovery_blocked",
                details={"mode": job.mode, "stage_id": "recovery_blocked",
                         "reason_code": "blocked"})
        else:
            raise ValueError("recovery could not choose an action")
        return {"schema": "vidovo.job-recovery-result/1", "job_id": job_id,
                "action": resolved, "status": self.get_job(job_id).status,
                "check": report, "boundary": report["boundary"]}

    def get_artifact(self, job_id: str, artifact_id: str) -> ArtifactRef:
        job = self.get_job(job_id)
        for artifact in job.artifacts:
            if artifact.artifact_id == artifact_id:
                return artifact
        raise KeyError(f"unknown artifact {artifact_id} for job {job_id}")

    def review_candidates(self, job_id: str, decisions: Dict[str, str]) -> dict:
        from agent360.selection import apply_human_candidate_review

        job = self.get_job(job_id)
        if job.status != "DELIVERED":
            raise ValueError(
                f"candidate review requires DELIVERED job; current status is {job.status}"
            )
        if job.mode == "edit":
            from agent360.review_pipeline import apply_candidate_review

            report = apply_candidate_review(
                job,
                self._job_directory(job_id),
                decisions,
            )
        else:
            pool_artifacts = [
                artifact for artifact in job.artifacts if artifact.kind == "candidate_pool"
            ]
            pools = [
                json.loads(Path(artifact.uri).read_text(encoding="utf-8"))
                for artifact in pool_artifacts
            ]
            known = {
                key
                for pool in pools
                for candidate in pool["candidates"]
                for key in (candidate["candidate_id"], candidate.get("review_id"))
                if key
            }
            unknown = sorted(set(decisions) - known)
            if unknown:
                raise ValueError(f"unknown candidates: {', '.join(unknown)}")
            reports = []
            for artifact, pool in zip(pool_artifacts, pools):
                keys = {
                    key
                    for candidate in pool["candidates"]
                    for key in (candidate["candidate_id"], candidate.get("review_id"))
                    if key
                }
                local_decisions = {
                    key: value for key, value in decisions.items() if key in keys
                }
                reports.append(
                    apply_human_candidate_review(Path(artifact.uri), local_decisions)
                    if local_decisions
                    else pool
                )
            report = reports[0] if len(reports) == 1 else {
                "candidates": [
                    candidate for value in reports for candidate in value["candidates"]
                ],
                "selected_highlights": [
                    candidate
                    for value in reports
                    for candidate in value["selected_highlights"]
                ],
                "pools": reports,
            }
            report = {**report, "render_status": "NOT_REQUESTED"}
        if job.mode == "discovery":
            job.stage_refs["reviewed"] = "true"
        snap = self.store.snapshot(job_id)
        self._write(job, expected_revision=int(snap["revision"]) if snap else None)
        return report

    def repair_shots(self, job_id: str, shot_ids: Optional[list[str]] = None) -> dict:
        from agent360.review_pipeline import apply_candidate_review
        from agent360.spatial.workflows import NAMESPACE
        from uep.project import UEPProject

        job = self.get_job(job_id)
        if job.status == "INTERRUPTED":
            raise ValueError("run recovery first; an interrupted job cannot be repaired directly")
        if job.status not in ("DELIVERED", "PARTIAL"):
            raise ValueError(f"repair requires a delivered or partial job; current status is {job.status}")
        if job.mode != "edit" or not job.stage_refs.get("project_path"):
            raise ValueError("repair requires an edit job with a saved project")
        if shot_ids is None:
            project = UEPProject.open(Path(job.stage_refs["project_path"]))
            checkpoint = project.read_extension(NAMESPACE, "shot_plans")
            shot_ids = [row["shot_id"] for row in checkpoint.get("shot_results", [])
                        if row.get("render_status") == "FAILED"]
            if not shot_ids:
                raise ValueError("no failed shots in the current render checkpoint; specify shot IDs to force repair")
        if not shot_ids or any(not isinstance(shot_id, str) or not shot_id.strip() for shot_id in shot_ids):
            raise ValueError("repair requires one or more shot IDs")
        # A failed repair leaves the selected version and prior delivery available.
        revised = job.model_copy(deep=True)
        result = apply_candidate_review(revised, self._job_directory(job_id), {},
                                        repair_shot_ids=frozenset(shot_ids))
        if result["status"] == "DELIVERED":
            snap = self.store.snapshot(job_id)
            self._write(revised, expected_revision=int(snap["revision"]) if snap else None)
            ovo_telemetry.emit(
                "capability.completed", task_id=job_id, run_id=job_id, status="completed",
                product_event="video.shots.repaired",
                details={"stage_id": "repair", "repaired_count": len(shot_ids),
                         "artifact_type": "video"})
        return result

    def learn_camera_preference(self, job_ids: list[str], owner: str) -> dict:
        """Use explicitly selected, reviewed local jobs as opt-in preference examples."""
        from agent360.spatial.workflows import NAMESPACE
        from uep.project import UEPProject

        if not owner.strip() or len(set(job_ids)) < 2:
            raise ValueError("learning requires a named owner and at least two different reviewed jobs")
        votes = Counter()
        examples = []
        for job_id in dict.fromkeys(job_ids):
            job = self.get_job(job_id)
            if (job.mode != "edit" or job.status != "DELIVERED" or
                    job.stage_refs.get("reviewed") != "true" or not job.stage_refs.get("project_path")):
                raise ValueError(f"{job_id}: requires a delivered, reviewed edit")
            project = UEPProject.open(Path(job.stage_refs["project_path"]))
            plans = project.read_extension(NAMESPACE, "shot_plans")["candidates"]
            actions = {row["plan"]["camera_action"] for row in plans
                       if row.get("selected") and row["plan"].get("status") == "HUMAN_VERIFIED"}
            if len(actions) == 1:
                action = next(iter(actions))
                votes[action] += 1
                examples.append({"job_id": job_id, "camera_action": action})
        ranked = votes.most_common()
        preference = None
        if ranked and ranked[0][1] >= 2 and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
            preference = ranked[0][0]
        return {"owner": owner.strip(), "camera_action": preference, "examples": examples}

    def close(self) -> None:
        self.pool.shutdown(wait=True)


def create_job_service(storage_root: Path) -> JobService:
    from agent360.job_executor import execute_edit_job

    os.environ.setdefault(
        "VIDOVO_CACHE_DIR", str(_resolve_workspace_root() / ".agent-runtime" / "sphere-cache")
    )
    return JobService(storage_root, execute_edit_job)
