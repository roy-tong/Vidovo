from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, Optional

from agent360.jobs import ArtifactRef, JobManifest, OutputTarget, ResourceBudget, submit_edit_job

JobExecutor = Callable[[JobManifest, Path, Callable[[], bool], Callable[[str, float], None]], dict]


class JobService:
    def __init__(self, storage_root: Path, executor: JobExecutor, workers: int = 1) -> None:
        self.storage_root = storage_root.resolve()
        self.storage_root.mkdir(parents=True, exist_ok=True)
        self.executor = executor
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self._jobs: Dict[str, JobManifest] = {}
        self._lock = threading.Lock()

    def _job_directory(self, job_id: str) -> Path:
        return self.storage_root / job_id

    def _job_path(self, job_id: str) -> Path:
        return self._job_directory(job_id) / "job.json"

    def _write(self, job: JobManifest) -> None:
        directory = self._job_directory(job.job_id)
        directory.mkdir(parents=True, exist_ok=True)
        directory.joinpath("job.json").write_text(
            job.model_dump_json(by_alias=True, indent=2), encoding="utf-8"
        )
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
        self.pool.submit(self._run, job.job_id)
        return job

    def _update(self, job_id: str, **changes) -> None:
        job = self.get_job(job_id)
        for key, value in changes.items():
            setattr(job, key, value)
        self._write(job)

    def _run(self, job_id: str) -> None:
        job = self.get_job(job_id)
        if job.cancel_requested:
            self._update(job_id, status="CANCELLED", current_stage="CANCELLED", progress=0)
            return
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
        self._write(job)
        return job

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

    def close(self) -> None:
        self.pool.shutdown(wait=True)


def create_job_service(storage_root: Path) -> JobService:
    from agent360.job_executor import execute_edit_job

    return JobService(storage_root, execute_edit_job)
