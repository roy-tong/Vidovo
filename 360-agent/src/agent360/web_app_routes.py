"""Highlight, candidate review, and artifact helper routes for Vidovo local web server."""
from __future__ import annotations

import json
import threading
from copy import deepcopy
from datetime import datetime, timezone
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


class WebAppRoutesMixin:
    """Mixin implementing highlight, candidate, and output review routes for _RequestHandler."""

    def _candidate_pools(self, job_id: str, job: JobManifest) -> list[dict]:
        pools = []
        for artifact in job.artifacts:
            if artifact.kind != "candidate_pool" or artifact.status != "AVAILABLE":
                continue
            path = _artifact_path(self.service, job_id, job, artifact)
            if not path.is_file():
                raise HttpError(409, f"candidate pool {artifact.artifact_id} is missing")
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                raise HttpError(
                    409, f"candidate pool {artifact.artifact_id} is invalid"
                ) from error
            if not isinstance(payload, dict) or not isinstance(
                payload.get("candidates"), list
            ):
                raise HttpError(409, f"candidate pool {artifact.artifact_id} is invalid")
            pools.append({"artifact_id": artifact.artifact_id, "payload": payload})
        return pools

    def _highlight_plan(
        self, job_id: str, job: JobManifest
    ) -> Optional[tuple[ArtifactRef, Path, dict]]:
        for artifact in job.artifacts:
            if artifact.kind != "highlight_plan" or artifact.status != "AVAILABLE":
                continue
            path = _artifact_path(self.service, job_id, job, artifact)
            if not path.is_file():
                raise HttpError(409, f"highlight plan {artifact.artifact_id} is missing")
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                raise HttpError(
                    409, f"highlight plan {artifact.artifact_id} is invalid"
                ) from error
            if not isinstance(payload, dict) or not isinstance(payload.get("highlights"), list):
                raise HttpError(409, f"highlight plan {artifact.artifact_id} is invalid")
            return artifact, path, payload
        return None

    def _get_highlight(self, job_id: str) -> None:
        job = self._job(job_id)
        found = self._highlight_plan(job_id, job)
        if found is None:
            raise HttpError(404, "highlight plan not available")
        artifact, path, payload = found
        review_path = path.with_suffix(path.suffix + ".review.json")
        review = None
        if review_path.is_file():
            try:
                review = json.loads(review_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                review = None
        response = {
            "job_id": job_id,
            "artifact_id": artifact.artifact_id,
            "status": "AVAILABLE",
            "document": payload,
            "review": review,
            "preview_artifacts": [
                {
                    "artifact_id": item.artifact_id,
                    "kind": item.kind,
                    "url": f"/api/jobs/{job_id}/artifacts/{item.artifact_id}/download",
                }
                for item in job.artifacts
                if item.status == "AVAILABLE"
                and item.uri
                and Path(item.uri).suffix.lower() == ".mp4"
            ],
        }
        if getattr(self.server, "remote", False):
            response.pop("review", None)
            response["review_available"] = review is not None
        self._send_json(200, response)

    def _review_highlight(self, job_id: str) -> None:
        job = self._job(job_id)
        found = self._highlight_plan(job_id, job)
        if found is None:
            raise HttpError(404, "highlight plan not available")
        artifact, path, document = found
        payload = self._read_json()
        decisions = payload.get("decisions")
        if not isinstance(decisions, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in decisions.items()
        ):
            raise HttpError(400, "decisions must be an object of string values")
        normalized = {
            "selected": "selected",
            "rejected": "rejected",
            "SELECTED": "selected",
            "REJECTED": "rejected",
        }
        invalid = sorted(set(decisions.values()) - set(normalized))
        if invalid:
            raise HttpError(400, f"invalid decisions: {', '.join(invalid)}")
        known = {
            str(item.get("highlight_id"))
            for item in document["highlights"]
            if isinstance(item, dict) and item.get("highlight_id")
        }
        unknown = sorted(set(decisions) - known)
        if unknown:
            raise HttpError(400, f"unknown highlights: {', '.join(unknown)}")
        reasons = payload.get("reasons") or {}
        if not isinstance(reasons, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in reasons.items()
        ):
            raise HttpError(400, "reasons must be an object of string values")
        preferred_shots = payload.get("preferred_shots") or {}
        if not isinstance(preferred_shots, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in preferred_shots.items()
        ):
            raise HttpError(400, "preferred_shots must be an object of string values")
        known_shots = {
            str(item.get("shot_id"))
            for item in document.get("shots") or []
            if isinstance(item, dict) and item.get("shot_id")
        }
        unknown_shots = sorted(set(preferred_shots.values()) - known_shots)
        if unknown_shots:
            raise HttpError(400, f"unknown shots: {', '.join(unknown_shots)}")
        reviewer = str(payload.get("reviewer") or "unknown")
        note = str(payload.get("note") or "")
        lock = self._review_lock(f"{job_id}:highlight")
        if lock is not None and not lock.acquire(blocking=False):
            raise HttpError(409, "highlight review already in progress")
        try:
            updated = deepcopy(document)
            for item in updated["highlights"]:
                if isinstance(item, dict) and item.get("highlight_id") in decisions:
                    item["selection"] = normalized[decisions[str(item["highlight_id"])]]
            state = {
                "schema": "org.ovolab.vidovo.highlight-review/1",
                "document_id": document.get("document_id"),
                "asset_id": document.get("asset_id"),
                "reviewer": reviewer,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "note": note,
                "decisions": [
                    {
                        "highlight_id": highlight_id,
                        "decision": normalized[decision],
                        "reason": reasons.get(highlight_id, ""),
                    }
                    for highlight_id, decision in decisions.items()
                ],
                "preferred_shots": preferred_shots,
            }
            reviewed_path = path.with_suffix(path.suffix + ".reviewed.json")
            review_path = path.with_suffix(path.suffix + ".review.json")
            for target, value in ((reviewed_path, updated), (review_path, state)):
                temp = target.with_name(target.name + ".tmp")
                temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                temp.replace(target)
        finally:
            if lock is not None:
                lock.release()
        response = {
            "status": "REVIEWED",
            "artifact_id": artifact.artifact_id,
            "reviewed_document": str(reviewed_path),
            "review_state": str(review_path),
            "document": updated,
            "review": state,
        }
        if getattr(self.server, "remote", False):
            response.pop("reviewed_document", None)
            response.pop("review_state", None)
        self._send_json(200, response)

    def _correct_highlight(self, job_id: str) -> None:
        from agent360.highlight.contracts import HighlightDocument
        from agent360.highlight.corrections import CorrectionError, apply_corrections

        job = self._job(job_id)
        found = self._highlight_plan(job_id, job)
        if found is None:
            raise HttpError(404, "highlight plan not available")
        artifact, path, document = found
        payload = self._read_json()
        corrections = payload.get("corrections")
        if not isinstance(corrections, list) or not corrections:
            raise HttpError(400, "corrections must be a non-empty list")
        lock = self._review_lock(f"{job_id}:highlight")
        if lock is not None and not lock.acquire(blocking=False):
            raise HttpError(409, "highlight edit already in progress")
        try:
            try:
                model = HighlightDocument.model_validate(document)
                updated, receipt = apply_corrections(model, corrections)
            except (ValueError, CorrectionError) as error:
                raise HttpError(400, str(error)) from error
            correction_path = path.with_suffix(path.suffix + ".corrections.json")
            temp = correction_path.with_name(correction_path.name + ".tmp")
            temp.write_text(
                json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            temp.replace(correction_path)
            if receipt["status"] == "APPLIED":
                reviewed_path = path.with_suffix(path.suffix + ".reviewed.json")
                temp = reviewed_path.with_name(reviewed_path.name + ".tmp")
                temp.write_text(
                    json.dumps(updated.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                temp.replace(reviewed_path)
        finally:
            if lock is not None:
                lock.release()
        response = {
            "status": "APPLIED" if receipt["status"] == "APPLIED" else "REJECTED",
            "artifact_id": artifact.artifact_id,
            "correction": receipt,
            "document": updated.model_dump(mode="json", by_alias=True),
            "correction_state": str(correction_path),
        }
        if getattr(self.server, "remote", False):
            response.pop("correction_state", None)
        self._send_json(200, response)

    def _get_review_output(self, job_id: str) -> None:
        from agent360.business_api import output_summary

        job = self._job(job_id)
        workspace = _job_workspace(self.service, job_id, job)
        review_path = workspace / "output-review.json"
        user_review = None
        if review_path.is_file():
            try:
                user_review = json.loads(review_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                user_review = None
        payload = output_summary(job)
        payload["user_review"] = user_review
        if getattr(self.server, "remote", False):
            payload.pop("user_review", None)
            payload["user_review_available"] = user_review is not None
        self._send_json(200, payload)

    def _review_output(self, job_id: str) -> None:
        from agent360.business_api import output_summary

        job = self._job(job_id)
        payload = self._read_json()
        decision = str(payload.get("decision") or "").strip().casefold()
        if decision not in {"accepted", "rejected"}:
            raise HttpError(400, "decision must be accepted or rejected")
        reviewer = str(payload.get("reviewer") or "unknown").strip() or "unknown"
        note = str(payload.get("note") or "")
        issues = payload.get("issues") or []
        if not isinstance(issues, list) or not all(isinstance(item, str) for item in issues):
            raise HttpError(400, "issues must be a list of strings")
        lock = self._review_lock(f"{job_id}:output")
        if lock is not None and not lock.acquire(blocking=False):
            raise HttpError(409, "output review already in progress")
        try:
            workspace = _job_workspace(self.service, job_id, job)
            target = workspace / "output-review.json"
            state = {
                "schema": "org.ovolab.vidovo.output-review/1",
                "job_id": job_id,
                "decision": decision,
                "reviewer": reviewer,
                "note": note,
                "issues": issues,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "user_reported": True,
                "gates": {
                    "editorial": "UNVERIFIED",
                    "host": "UNVERIFIED",
                    "platform": "UNVERIFIED",
                    "user_acceptance": "RECORDED" if decision == "accepted" else "REJECTED",
                },
                "note_scope": "Local user decision only; not L2/L3 business acceptance.",
            }
            temp = target.with_name(target.name + ".tmp")
            temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temp.replace(target)
        finally:
            if lock is not None:
                lock.release()
        response = output_summary(job)
        response["user_review"] = state
        response["status"] = "REVIEWED"
        self._send_json(200, response)

    def _plan_summaries(self, job_id: str, job: JobManifest) -> list[dict]:
        summaries = []
        for artifact in job.artifacts:
            if artifact.kind != "shot_plans" or artifact.status != "AVAILABLE":
                continue
            try:
                path = _artifact_path(self.service, job_id, job, artifact)
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, HttpError):
                continue
            if not isinstance(payload, dict) or not isinstance(
                payload.get("candidates"), list
            ):
                continue
            for item in payload["candidates"]:
                if not isinstance(item, dict):
                    continue
                plan = item.get("plan")
                if not isinstance(plan, dict):
                    continue
                asset_id = plan.get("asset_id") or item.get("asset_id")
                local_candidate_id = (
                    plan.get("local_candidate_id")
                    or plan.get("candidate_id")
                    or item.get("candidate_id")
                )
                review_id = plan.get("review_id") or item.get("review_id")
                if not review_id and asset_id and local_candidate_id:
                    review_id = f"{asset_id}:{local_candidate_id}"
                if not review_id:
                    continue
                summaries.append(
                    {
                        "review_id": review_id,
                        "candidate_id": local_candidate_id,
                        "asset_id": asset_id,
                        "camera_action": plan.get("camera_action"),
                        "selected": bool(item.get("selected")),
                        "recommended": bool(item.get("selected")),
                        "recommendation_reason": item.get("recommendation_reason"),
                        "budget_status": item.get("budget_status"),
                        "exclusion_reason": item.get("exclusion_reason"),
                        "constraint_status": item.get("constraint_status")
                        or plan.get("constraint_status"),
                        "status": plan.get("status"),
                        "score": item.get("score"),
                    }
                )
        return summaries

    def _get_candidates(self, job_id: str) -> None:
        job = self._job(job_id)
        pools = []
        candidates = []
        for pool in self._candidate_pools(job_id, job):
            payload = pool["payload"]
            pool_candidates = payload["candidates"]
            candidates.extend(pool_candidates)
            pools.append(
                {
                    "artifact_id": pool["artifact_id"],
                    "schema": payload.get("schema"),
                    "candidates": pool_candidates,
                    "selected_highlights": payload.get("selected_highlights", []),
                    "selection_status": payload.get("selection_status"),
                }
            )
        self._send_json(
            200,
            {
                "job_id": job_id,
                "pools": pools,
                "candidates": candidates,
                "plan_summaries": self._plan_summaries(job_id, job),
            },
        )

    def _validate_review_decisions(
        self, job_id: str, job: JobManifest, decisions: Dict[str, str]
    ) -> None:
        bare_to_pools: Dict[str, set[str]] = {}
        review_ids = set()
        for pool in self._candidate_pools(job_id, job):
            for candidate in pool["payload"]["candidates"]:
                if not isinstance(candidate, dict):
                    continue
                candidate_id = candidate.get("candidate_id")
                if candidate_id is not None:
                    bare_to_pools.setdefault(str(candidate_id), set()).add(
                        pool["artifact_id"]
                    )
                if candidate.get("review_id"):
                    review_ids.add(str(candidate["review_id"]))
        for decision_key in decisions:
            if decision_key in review_ids:
                continue
            if len(bare_to_pools.get(decision_key, set())) > 1:
                raise HttpError(
                    409,
                    f"ambiguous candidate id {decision_key}; "
                    "use asset_id:candidate_id review_id",
                )

    def _review_lock(self, job_id: str) -> Optional[threading.Lock]:
        guard = getattr(self.server, "review_locks_guard", None)
        locks = getattr(self.server, "review_locks", None)
        if guard is None or locks is None:
            return None
        with guard:
            return locks.setdefault(job_id, threading.Lock())

    def _review_job(self, job_id: str) -> None:
        job = self._job(job_id)
        payload = self._read_json()
        decisions = payload.get("decisions")
        if not isinstance(decisions, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in decisions.items()
        ):
            raise HttpError(400, "decisions must be an object of string values")
        invalid = sorted(set(decisions.values()) - REVIEW_DECISIONS)
        if invalid:
            raise HttpError(
                400,
                f"invalid decisions: {', '.join(invalid)}; "
                "use SELECTED, REJECTED or UNVERIFIED",
            )
        self._validate_review_decisions(job_id, job, decisions)
        lock = self._review_lock(job_id)
        if lock is not None and not lock.acquire(blocking=False):
            raise HttpError(409, "candidate review already in progress")
        try:
            report = self.service.review_candidates(job_id, decisions)
        except ValueError as error:
            raise HttpError(409, str(error)) from error
        finally:
            if lock is not None:
                lock.release()
        if getattr(self.server, "remote", False):
            report = _redact_remote_paths(report)
        self._send_json(200, report)
