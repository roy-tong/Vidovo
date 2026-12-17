"""HTTP range, workspace path boundary, and static asset helpers for Vidovo local web routes."""
from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from agent360.jobs import ArtifactRef, JobManifest

REVIEW_DECISIONS = {"SELECTED", "REJECTED", "UNVERIFIED"}

DOWNLOAD_TYPES = {
    ".mp4": "video/mp4",
    ".json": "application/json; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".otio": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".zip": "application/zip",
    ".csv": "text/csv; charset=utf-8",
}


class HttpError(Exception):
    def __init__(
        self,
        status: int,
        message: str,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.headers = headers or {}


class RangeNotSatisfiable(ValueError):
    pass


def _index_bytes() -> bytes:
    return resources.files("agent360").joinpath("static", "index.html").read_bytes()


def _highlight_bytes() -> bytes:
    return resources.files("agent360").joinpath("static", "highlight.html").read_bytes()


def _job_workspace(service: Any, job_id: str, job: JobManifest) -> Path:
    configured = job.stage_refs.get("workspace")
    if configured:
        workspace = Path(configured)
    else:
        storage_root = getattr(service, "storage_root", None)
        if storage_root is None:
            raise HttpError(409, "job workspace is not recorded")
        workspace = Path(storage_root) / job_id
    return workspace.resolve()


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def _artifact_path(
    service: Any,
    job_id: str,
    job: JobManifest,
    artifact: ArtifactRef,
) -> Path:
    if not artifact.uri:
        raise HttpError(409, f"artifact {artifact.artifact_id} has no file")
    workspace = _job_workspace(service, job_id, job)
    path = Path(artifact.uri)
    if not path.is_absolute():
        path = workspace / path
    resolved = path.resolve()
    if not _is_within(resolved, workspace):
        raise HttpError(409, "artifact is outside the job workspace")
    return resolved


def _parse_range(header: str, size: int) -> Optional[Tuple[int, int]]:
    if header[: len("bytes=")].lower() != "bytes=":
        raise RangeNotSatisfiable
    spec = header[len("bytes=") :].strip()
    if not spec or "," in spec:
        raise RangeNotSatisfiable
    if spec.startswith("-"):
        suffix_text = spec[1:]
        if not suffix_text.isdigit():
            raise RangeNotSatisfiable
        suffix = int(suffix_text)
        if suffix <= 0 or size <= 0:
            raise RangeNotSatisfiable
        return max(size - suffix, 0), size - 1
    if "-" not in spec:
        raise RangeNotSatisfiable
    start_text, end_text = spec.split("-", 1)
    if not start_text.isdigit():
        raise RangeNotSatisfiable
    start = int(start_text)
    if size <= 0 or start >= size:
        raise RangeNotSatisfiable
    if not end_text:
        return start, size - 1
    if not end_text.isdigit():
        raise RangeNotSatisfiable
    end = int(end_text)
    if end < start:
        raise RangeNotSatisfiable
    return start, min(end, size - 1)


def _safe_filename(name: str, fallback: str) -> str:
    cleaned = name.replace('"', "").replace("\r", "").replace("\n", "")
    return cleaned.encode("ascii", "ignore").decode() or fallback


def _redact_remote_paths(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _redact_remote_paths(item)
            for key, item in value.items()
            if key
            not in {
                "uri",
                "project_path",
                "output",
                "receipt_refs",
                "stage_refs",
                "checkpoint",
            }
        }
    if isinstance(value, list):
        return [_redact_remote_paths(item) for item in value]
    return value
