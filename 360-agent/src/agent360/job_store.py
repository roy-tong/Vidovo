"""Cross-process job state, cancellation and runner leases for Vidovo.

``job.json`` remains the human-readable manifest. SQLite (WAL) holds the
cross-process status/revision/cancel/lease record, so a CLI process can cancel
a render owned by an MCP process and the runner sees it on its next poll.

This module does not decide editorial quality; it only makes task control
durable and race-safe.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

if os.name == "nt":  # pragma: no cover - exercised on Windows CI
    import msvcrt
else:
    import fcntl


TERMINAL_STATUSES = frozenset({"DELIVERED", "PARTIAL", "FAILED", "BLOCKED", "CANCELLED"})
JOB_STATUSES = frozenset({
    "QUEUED", "RUNNING", "INTERRUPTED", "PARTIAL", "BLOCKED", "FAILED",
    "CANCELLED", "DELIVERED",
})
RESULT_STATUSES = frozenset({"DELIVERED", "PARTIAL"})
SCHEMA = "vidovo.job-store/1"


class JobConflict(RuntimeError):
    """Another process changed the job between read and write."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso() -> str:
    return _now().isoformat(timespec="seconds")


def _process_start_marker(pid: int) -> str:
    """Best-effort process start timestamp to detect PID reuse."""
    if pid <= 0 or os.name == "nt":
        return ""
    try:
        completed = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True, text=True, timeout=2, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return " ".join(completed.stdout.split())


def _pid_alive(pid: int, start_marker: str = "") -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    if start_marker:
        current = _process_start_marker(pid)
        if current and current != start_marker:
            return False
    return True


@contextmanager
def job_lock(directory: Path) -> Iterator[None]:
    """Serialize one job's manifest+SQLite update across processes."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "job.lock"
    descriptor = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":  # pragma: no cover - exercised on Windows CI
            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            while True:
                try:
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


class JobStore:
    """SQLite WAL companion store for job control state."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "jobs.sqlite3"
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    revision INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    current_stage TEXT NOT NULL DEFAULT '',
                    progress REAL NOT NULL DEFAULT 0,
                    lease_owner TEXT NOT NULL DEFAULT '',
                    lease_pid INTEGER NOT NULL DEFAULT 0,
                    lease_start_marker TEXT NOT NULL DEFAULT '',
                    lease_expires_at REAL NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO metadata(key, value) VALUES('schema', ?)", (SCHEMA,))

    def snapshot(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row is not None else None

    def rows(self) -> Dict[str, Dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM jobs").fetchall()
        return {row["job_id"]: dict(row) for row in rows}

    def upsert(self, job_id: str, *, status: str, cancel_requested: bool,
               current_stage: str, progress: float,
               expected_revision: Optional[int] = None) -> int:
        if status not in JOB_STATUSES:
            raise ValueError("unknown job status: %s" % status)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT revision FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                revision = 1
                connection.execute(
                    """INSERT INTO jobs(job_id, revision, status, cancel_requested,
                                        current_stage, progress, updated_at)
                       VALUES(?, ?, ?, ?, ?, ?, ?)""",
                    (job_id, revision, status, int(bool(cancel_requested)),
                     str(current_stage), float(progress), _iso()))
            else:
                current = int(row["revision"])
                if expected_revision is not None and current != expected_revision:
                    connection.rollback()
                    raise JobConflict(
                        "job %s changed from revision %s to %s"
                        % (job_id, expected_revision, current))
                revision = current + 1
                connection.execute(
                    """UPDATE jobs SET revision=?, status=?, cancel_requested=?,
                                       current_stage=?, progress=?, updated_at=?
                       WHERE job_id=?""",
                    (revision, status, int(bool(cancel_requested)),
                     str(current_stage), float(progress), _iso(), job_id))
            connection.commit()
            return revision

    def request_cancel(self, job_id: str) -> Dict[str, Any]:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                connection.rollback()
                raise KeyError("unknown job: %s" % job_id)
            status = str(row["status"])
            if status in ("QUEUED", "RUNNING"):
                status = "CANCELLED"
            stage = "CANCELLED" if status == "CANCELLED" else str(row["current_stage"])
            connection.execute(
                """UPDATE jobs SET revision=revision+1, cancel_requested=1,
                                   status=?, current_stage=?, updated_at=?
                   WHERE job_id=?""",
                (status, stage, _iso(), job_id))
            connection.commit()
            updated = connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(updated)

    def acquire_lease(self, job_id: str, *, owner: str, pid: int,
                      start_marker: str = "", ttl_seconds: float = 900.0) -> bool:
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                connection.rollback()
                raise KeyError("unknown job: %s" % job_id)
            holder = str(row["lease_owner"] or "")
            expires = float(row["lease_expires_at"] or 0)
            holder_pid = int(row["lease_pid"] or 0)
            holder_marker = str(row["lease_start_marker"] or "")
            if holder:
                if holder == owner:
                    connection.execute(
                        "UPDATE jobs SET lease_expires_at=? WHERE job_id=?",
                        (now + ttl_seconds, job_id))
                    connection.commit()
                    return True
                if expires > now and _pid_alive(holder_pid, holder_marker):
                    connection.rollback()
                    return False
            connection.execute(
                """UPDATE jobs SET lease_owner=?, lease_pid=?, lease_start_marker=?,
                                   lease_expires_at=?, updated_at=? WHERE job_id=?""",
                (owner, int(pid), str(start_marker), now + ttl_seconds, _iso(), job_id))
            connection.commit()
            return True

    def renew_lease(self, job_id: str, *, owner: str, ttl_seconds: float = 900.0) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """UPDATE jobs SET lease_expires_at=?, updated_at=?
                   WHERE job_id=? AND lease_owner=?""",
                (time.time() + ttl_seconds, _iso(), job_id, owner))
            connection.commit()
            return cursor.rowcount == 1

    def release_lease(self, job_id: str, *, owner: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """UPDATE jobs SET lease_owner='', lease_pid=0, lease_start_marker='',
                                   lease_expires_at=0, updated_at=?
                   WHERE job_id=? AND lease_owner=?""",
                (_iso(), job_id, owner))
            connection.commit()

    def lease_owner(self, job_id: str) -> Dict[str, Any]:
        row = self.snapshot(job_id) or {}
        return {
            "owner": str(row.get("lease_owner") or ""),
            "pid": int(row.get("lease_pid") or 0),
            "start_marker": str(row.get("lease_start_marker") or ""),
            "expires_at": float(row.get("lease_expires_at") or 0),
        }

    def seed_from_manifest(self, job_id: str, *, status: str, cancel_requested: bool,
                           current_stage: str, progress: float) -> None:
        """Insert a manifest that predates the store without bumping a live row."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT revision FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                connection.execute(
                    """INSERT INTO jobs(job_id, revision, status, cancel_requested,
                                        current_stage, progress, updated_at)
                       VALUES(?, 1, ?, ?, ?, ?, ?)""",
                    (job_id, status, int(bool(cancel_requested)), str(current_stage),
                     float(progress), _iso()))
            connection.commit()

    def merge_manifest_state(self, job: Any) -> Dict[str, Any]:
        """Merge DB control state into a manifest object (in memory)."""
        row = self.snapshot(job.job_id)
        if not row:
            return {"revision": 0, "cancel_requested": bool(job.cancel_requested)}
        if row["cancel_requested"]:
            job.cancel_requested = True
        if row["status"] == "CANCELLED" and job.status in ("QUEUED", "RUNNING", "INTERRUPTED"):
            job.status = "CANCELLED"
            job.current_stage = "CANCELLED"
        return {"revision": int(row["revision"]),
                "cancel_requested": bool(row["cancel_requested"])}


__all__ = [
    "JOB_STATUSES",
    "RESULT_STATUSES",
    "TERMINAL_STATUSES",
    "JobConflict",
    "JobStore",
    "job_lock",
]
