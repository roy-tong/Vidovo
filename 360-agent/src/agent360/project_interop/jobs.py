"""Durable interop conversion jobs.

Project conversion is a long task.  This module persists job state through
same-directory temporary files, fsync and atomic replace, records a runner PID
and start marker, and exposes cancel/recovery semantics.  It deliberately does
not reuse the edit-pipeline ``JobManifest`` mode literal; the interop job is a
separate product line while sharing the same durable-state discipline.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from pydantic import Field

from uep.interchange.errors import InteropError
from uep.interchange.model.base import InteropModel
from uep.interchange.pipeline import ConversionOptions, InteropEngine

try:  # Reuse the existing cross-process lock primitive when available.
    from agent360.job_store import job_lock  # type: ignore
except Exception:  # pragma: no cover - fallback for a standalone uep install
    @contextmanager
    def job_lock(directory: Path) -> Iterator[None]:  # type: ignore
        directory.mkdir(parents=True, exist_ok=True)
        yield


class InteropJobStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    INTERRUPTED = "INTERRUPTED"
    DELIVERED = "DELIVERED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"


class InteropJob(InteropModel):
    schema_: str = Field(default="uep.interop-job/1", alias="schema")
    job_id: str
    status: str = "QUEUED"
    created_at: str
    updated_at: str
    revision: int = 1
    source: str
    target: str
    output_directory: str
    options: Dict[str, Any] = Field(default_factory=dict)
    stage: str = "queued"
    progress: float = 0.0
    cancel_requested: bool = False
    runner_pid: Optional[int] = None
    runner_started_at: Optional[str] = None
    runner_start_marker: Optional[str] = None
    recovered_job_id: Optional[str] = None
    result_path: Optional[str] = None
    receipt_path: Optional[str] = None
    error: Optional[str] = None
    warnings: List[str] = Field(default_factory=list)

    def task_result(self) -> dict:
        return {
            "schema": "uep.interop-job-result/1",
            "job_id": self.job_id,
            "status": self.status,
            "partial_result": self.status in ("PARTIAL", "INTERRUPTED", "RUNNING", "QUEUED"),
            "user_decision_required": self.status == "BLOCKED",
            "result_path": self.result_path,
            "receipt_path": self.receipt_path,
            "stage": self.stage,
            "progress": self.progress,
            "warnings": self.warnings,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pid_alive(pid: Optional[int]) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def _process_start_marker(pid: Optional[int]) -> str:
    if not pid or pid <= 0 or os.name == "nt":
        return ""
    try:
        completed = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


def _runner_alive(pid: Optional[int], start_marker: Optional[str]) -> bool:
    if not _pid_alive(pid):
        return False
    if start_marker:
        observed = _process_start_marker(pid)
        if observed and observed != start_marker:
            return False
    return True


class InteropJobStore:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.jobs_root = self.root / "project-interop-jobs"
        self.jobs_root.mkdir(parents=True, exist_ok=True)
        try:
            self.recover_interrupted()
        except (OSError, ValueError):
            # A store must remain usable even if one corrupt manifest is found.
            pass

    def _job_dir(self, job_id: str) -> Path:
        if not job_id or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for character in job_id):
            raise ValueError("invalid interop job id")
        return self.jobs_root / job_id

    def _job_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "job.json"

    @staticmethod
    def _write(path: Path, job: InteropJob) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        payload = job.model_dump(mode="json", by_alias=True)
        with temporary.open("w", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)

    def create(
        self,
        source: str,
        target: str,
        output_directory: str,
        options: Optional[ConversionOptions] = None,
    ) -> InteropJob:
        job_id = f"interop_{uuid.uuid4().hex[:20]}"
        now = _now()
        job = InteropJob(
            job_id=job_id,
            created_at=now,
            updated_at=now,
            source=source,
            target=target,
            output_directory=output_directory,
            options=(options or ConversionOptions(target_application=target)).model_dump(
                mode="json", by_alias=True
            ),
        )
        self._write(self._job_path(job_id), job)
        return job

    def get(self, job_id: str) -> InteropJob:
        path = self._job_path(job_id)
        if not path.is_file():
            raise KeyError(f"unknown interop job: {job_id}")
        return InteropJob.model_validate_json(path.read_text(encoding="utf-8"))

    def list(self, limit: int = 100) -> List[InteropJob]:
        jobs = []
        for path in self.jobs_root.glob("*/job.json"):
            try:
                jobs.append(InteropJob.model_validate_json(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        jobs.sort(key=lambda job: job.created_at, reverse=True)
        return jobs[: max(0, limit)]

    def update(self, job_id: str, **changes: Any) -> InteropJob:
        path = self._job_path(job_id)
        with job_lock(path.parent):
            current = self.get(job_id)
            revision = current.revision + 1
            updated = current.model_copy(
                update={**changes, "updated_at": _now(), "revision": revision}
            )
            self._write(path, updated)
            return updated

    def request_cancel(self, job_id: str) -> InteropJob:
        path = self._job_path(job_id)
        with job_lock(path.parent):
            current = self.get(job_id)
            changes: Dict[str, Any] = {"cancel_requested": True}
            if current.status == "QUEUED":
                changes["status"] = "CANCELLED"
                changes["stage"] = "cancelled"
            updated = current.model_copy(
                update={**changes, "updated_at": _now(), "revision": current.revision + 1}
            )
            self._write(path, updated)
            return updated

    def recover_interrupted(self) -> List[InteropJob]:
        recovered = []
        for job in self.list(limit=10_000):
            if job.status == "RUNNING" and not _runner_alive(job.runner_pid, job.runner_start_marker):
                recovered.append(
                    self.update(
                        job.job_id,
                        status="INTERRUPTED",
                        stage="interrupted",
                        error=f"runner process {job.runner_pid} is not alive",
                    )
                )
        return recovered

    def write_artifact(self, job_id: str, name: str, payload: Dict[str, Any]) -> Path:
        path = self._job_dir(job_id) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        return path


class InteropJobRunner:
    def __init__(self, store: InteropJobStore, engine: Optional[InteropEngine] = None):
        self.store = store
        self.engine = engine or InteropEngine()

    def submit(
        self,
        source: str,
        target: str,
        output_directory: str,
        options: Optional[ConversionOptions] = None,
        *,
        wait: bool = False,
        detach: bool = False,
    ) -> InteropJob:
        job = self.store.create(source, target, output_directory, options)
        if wait:
            return self._run(job.job_id)
        if detach:
            self._spawn_detached(job.job_id)
            return job
        thread = threading.Thread(
            target=self._run,
            args=(job.job_id,),
            name=f"interop-{job.job_id}",
            daemon=True,
        )
        thread.start()
        return job

    def _spawn_detached(self, job_id: str) -> None:
        kwargs: Dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name != "nt":
            kwargs["start_new_session"] = True
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "agent360.project_interop.jobs",
                "--root",
                str(self.store.root),
                "--run-job",
                job_id,
            ],
            **kwargs,
        )

    def _run(self, job_id: str) -> InteropJob:
        job = self.store.get(job_id)
        if job.cancel_requested or job.status == "CANCELLED":
            return self.store.update(job_id, status="CANCELLED", stage="cancelled")
        pid = os.getpid()
        job = self.store.update(
            job_id,
            status="RUNNING",
            stage="starting",
            progress=0.0,
            runner_pid=pid,
            runner_started_at=_now(),
            runner_start_marker=_process_start_marker(pid) or None,
        )

        def progress(stage: str, value: float) -> None:
            latest = self.store.get(job_id)
            if latest.cancel_requested:
                raise InteropError("interop conversion cancelled", code="CANCELLED")
            self.store.update(job_id, stage=stage, progress=max(0.0, min(1.0, value)))

        try:
            options = ConversionOptions.model_validate(job.options)
            result = self.engine.convert(
                Path(job.source),
                Path(job.output_directory),
                options,
                progress_callback=progress,
            )
            if self.store.get(job_id).cancel_requested:
                return self.store.update(job_id, status="CANCELLED", stage="cancelled")
            result_payload = result.model_dump(mode="json", by_alias=True)
            result_path = self.store.write_artifact(job_id, "result.json", result_payload)
            receipt_path = None
            if result.receipt is not None:
                receipt_path = self.store.write_artifact(
                    job_id,
                    "receipt.json",
                    result.receipt.model_dump(mode="json", by_alias=True),
                )
            status = result.status if result.status in ("DELIVERED", "PARTIAL", "BLOCKED") else "FAILED"
            return self.store.update(
                job_id,
                status=status,
                stage="finished",
                progress=1.0,
                result_path=str(result_path),
                receipt_path=str(receipt_path) if receipt_path else None,
                warnings=result.warnings,
            )
        except InteropError as error:
            status = "CANCELLED" if error.code == "CANCELLED" else "BLOCKED"
            return self.store.update(
                job_id,
                status=status,
                stage="cancelled" if status == "CANCELLED" else "blocked",
                error=str(error),
            )
        except Exception as error:  # noqa: BLE001 - job boundary
            if self.store.get(job_id).cancel_requested:
                return self.store.update(job_id, status="CANCELLED", stage="cancelled")
            return self.store.update(
                job_id,
                status="FAILED",
                stage="failed",
                error=f"{type(error).__name__}: {error}",
            )

    def cancel(self, job_id: str) -> InteropJob:
        return self.store.request_cancel(job_id)

    def recover(self, job_id: str, action: str = "auto", *, wait: bool = False, detach: bool = False) -> InteropJob:
        job = self.store.get(job_id)
        if job.status != "INTERRUPTED":
            return job
        if action in ("auto", "resume"):
            resumed = self.submit(
                job.source,
                job.target,
                job.output_directory,
                ConversionOptions.model_validate(job.options),
                wait=wait,
                detach=detach,
            )
            self.store.update(
                job_id,
                status="BLOCKED",
                stage="recovered",
                recovered_job_id=resumed.job_id,
                warnings=[*job.warnings, f"superseded by recovered job {resumed.job_id}"],
            )
            return resumed
        if action == "blocked":
            return self.store.update(job_id, status="BLOCKED", stage="blocked")
        return job


def default_interop_job_store(runtime_root: Path) -> InteropJobStore:
    return InteropJobStore(runtime_root)


if __name__ == "__main__":  # pragma: no cover - detached worker entry
    import argparse

    parser = argparse.ArgumentParser(description="Run a persisted interop conversion job.")
    parser.add_argument("--root", required=True)
    parser.add_argument("--run-job", required=True)
    args = parser.parse_args()
    InteropJobRunner(InteropJobStore(Path(args.root)))._run(args.run_job)
