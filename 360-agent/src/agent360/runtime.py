from __future__ import annotations

import json
import os
import subprocess
import threading
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Optional

from agent360.jobs import ArtifactRef, JobManifest, OutputTarget, ResourceBudget, submit_edit_job
from agent360 import telemetry as ovo_telemetry

JobExecutor = Callable[[JobManifest, Path, Callable[[], bool], Callable[[str, float], None]], dict]


class JobService:
    def __init__(self, storage_root: Path, executor: JobExecutor, workers: int = 1) -> None:
        self.storage_root = storage_root.resolve()
        self.storage_root.mkdir(parents=True, exist_ok=True)
        self.executor = executor
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self._jobs: Dict[str, JobManifest] = {}
        self._lock = threading.Lock()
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
            if job.status != "RUNNING":
                continue
            runner = directory / "runner.json"
            owner_alive = False
            if runner.is_file():
                try:
                    runner_doc = json.loads(runner.read_text(encoding="utf-8"))
                    pid = int(runner_doc.get("pid") or 0)
                    owner_alive = self._pid_alive(
                        pid, str(runner_doc.get("process_start") or ""))
                except (ValueError, TypeError, json.JSONDecodeError, OSError):
                    owner_alive = False
            if owner_alive:
                continue
            job.stage_refs["previous_stage"] = job.current_stage
            job.status = "INTERRUPTED"
            job.current_stage = "INTERRUPTED"
            job.error = "process_interrupted: the owning process exited while the job was RUNNING"
            directory.joinpath("job.json").write_text(
                job.model_dump_json(by_alias=True, indent=2), encoding="utf-8")
            try:
                runner.unlink()
            except FileNotFoundError:
                pass
            with self._lock:
                self._jobs[job.job_id] = job
            ovo_telemetry.emit(
                "job.interrupted", task_id=job.job_id, run_id=job.job_id,
                status="blocked", error_code="process_interrupted",
                product_status="interrupted", product_event="video.job.interrupted",
                details={"mode": job.mode, "stage_id": job.current_stage.lower(),
                         "reason_code": "process_interrupted"})

    def _write(self, job: JobManifest) -> None:
        directory = self._job_directory(job.job_id)
        directory.mkdir(parents=True, exist_ok=True)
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

    def _update(self, job_id: str, **changes) -> None:
        job = self.get_job(job_id)
        previous_status = job.status
        previous_stage = job.current_stage
        for key, value in changes.items():
            setattr(job, key, value)
        self._write(job)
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
        job = self.get_job(job_id)
        if job.cancel_requested:
            self._update(job_id, status="CANCELLED", current_stage="CANCELLED", progress=0)
            return
        runner = self._runner_path(job_id)
        runner.parent.mkdir(parents=True, exist_ok=True)
        pid = os.getpid()
        runner.write_text(json.dumps({
            "pid": pid,
            "process_start": self._process_start_marker(pid),
            "instance_token": uuid.uuid4().hex,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }), encoding="utf-8")
        attempt_id = ovo_telemetry.new_attempt_id()
        with ovo_telemetry.attempt(attempt_id):
            self._update(job_id, status="RUNNING", current_stage="INSPECT", progress=0.05)
        try:
            from agent360.model_budget import bind_model_call_budget, model_call_budget_for_job

            with bind_model_call_budget(model_call_budget_for_job(job)):
                with ovo_telemetry.bind(task_id=job_id, run_id=job_id):
                    with ovo_telemetry.attempt(attempt_id):
                        result = self.executor(
                            job,
                            self._job_directory(job_id),
                            lambda: self.get_job(job_id).cancel_requested,
                            lambda stage, progress: self._update(job_id, current_stage=stage, progress=progress),
                        )
            if self.get_job(job_id).cancel_requested:
                self._update(job_id, status="CANCELLED", current_stage="CANCELLED")
                return
            with ovo_telemetry.bind(task_id=job_id, run_id=job_id):
                with ovo_telemetry.attempt(attempt_id):
                    self._update(
                        job_id,
                        status="DELIVERED" if result.get("status") != "PARTIAL" else "PARTIAL",
                        current_stage="DELIVERED",
                        progress=1,
                        artifacts=result.get("artifacts", []),
                        receipt_refs=result.get("receipt_refs", []),
                        error=result.get("error"),
                    )
        except Exception as error:
            if self.get_job(job_id).cancel_requested:
                self._update(job_id, status="CANCELLED", current_stage="CANCELLED")
            else:
                self._update(job_id, status="FAILED", current_stage="FAILED", error=str(error))
        finally:
            try:
                runner.unlink()
            except FileNotFoundError:
                pass

    def get_job(self, job_id: str) -> JobManifest:
        with self._lock:
            if job_id in self._jobs:
                return self._jobs[job_id]
        path = self._job_path(job_id)
        if not path.exists():
            raise KeyError(f"unknown job: {job_id}")
        job = JobManifest.model_validate_json(path.read_text(encoding="utf-8"))
        with self._lock:
            self._jobs[job_id] = job
        return job

    def cancel_job(self, job_id: str) -> JobManifest:
        job = self.get_job(job_id)
        job.cancel_requested = True
        if job.status in ("QUEUED", "RUNNING"):
            job.status = "CANCELLED"
            job.current_stage = "CANCELLED"
            ovo_telemetry.emit(
                "job.failed", task_id=job.job_id, run_id=job.job_id, status="cancelled",
                product_status="cancelled", product_event="video.job.cancelled",
                details={"mode": job.mode, "stage_id": "cancelled",
                         "reason_code": "cancelled"})
        self._write(job)
        return job

    def recovery_check(self, job_id: str) -> dict:
        """Read-only check: what can safely resume, repair or block."""
        from agent360.spatial.workflows import NAMESPACE
        from uep.project import UEPProject

        job = self.get_job(job_id)
        if job.status not in ("INTERRUPTED", "RUNNING"):
            raise ValueError(f"recovery check requires an interrupted job; current status is {job.status}")
        owner_alive = False
        runner = self._runner_path(job_id)
        if runner.is_file():
            try:
                owner_alive = self._pid_alive(
                    int(json.loads(runner.read_text(encoding="utf-8")).get("pid") or 0))
            except (ValueError, TypeError, json.JSONDecodeError, OSError):
                owner_alive = False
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
            self._write(job)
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
            self._write(job)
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
            self._write(job)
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
        self._write(job)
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
            self._write(revised)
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

    return JobService(storage_root, execute_edit_job)
