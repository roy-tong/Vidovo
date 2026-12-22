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

from agent360.web_app_route_helpers import (
    DOWNLOAD_TYPES,
    HttpError,
    REVIEW_DECISIONS,
    RangeNotSatisfiable,
    _artifact_path,
    _highlight_bytes,
    _index_bytes,
    _is_within,
    _job_workspace,
    _parse_range,
    _redact_remote_paths,
    _safe_filename,
)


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

    def _load_multi_angle_catalog(
        self, job_id: str, job: JobManifest, highlight_path: Path
    ) -> tuple[Optional[Path], dict]:
        catalog_path = highlight_path.parent / "multi_angle_options.json"
        if not catalog_path.is_file():
            ref = job.stage_refs.get("multi_angle_options")
            if ref and Path(ref).is_file():
                catalog_path = Path(ref)
        if not catalog_path.is_file():
            return None, {}
        try:
            data = json.loads(catalog_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None, {}
        if not isinstance(data, dict):
            return None, {}
        events_map = data.get("events") or {}
        enriched: dict = {}
        for ev_id, opts in events_map.items():
            if not isinstance(opts, list):
                continue
            ev_list = []
            for opt in opts:
                if not isinstance(opt, dict):
                    continue
                item = deepcopy(opt)
                p = item.get("preview_path")
                if p and Path(p).is_file():
                    fname = Path(p).name
                    item["preview_url"] = (
                        f"/api/jobs/{job_id}/highlight/preview-file/{ev_id}/{fname}"
                    )
                ev_list.append(item)
            enriched[str(ev_id)] = ev_list
        return catalog_path, {**data, "events": enriched}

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
        _, catalog = self._load_multi_angle_catalog(job_id, job, path)
        doc_asset_id = str(payload.get("asset_id") or "")
        preview_artifacts = []
        for item in job.artifacts:
            if item.status == "AVAILABLE" and item.uri and Path(item.uri).suffix.lower() == ".mp4":
                matches_asset = bool(doc_asset_id and doc_asset_id in item.artifact_id)
                preview_artifacts.append(
                    {
                        "artifact_id": item.artifact_id,
                        "kind": item.kind,
                        "asset_id": doc_asset_id if matches_asset else None,
                        "is_reel": item.artifact_id == "highlight_reel" or "reel" in item.artifact_id.lower(),
                        "url": f"/api/jobs/{job_id}/artifacts/{item.artifact_id}/download",
                    }
                )
        response = {
            "job_id": job_id,
            "artifact_id": artifact.artifact_id,
            "status": "AVAILABLE",
            "document": payload,
            "review": review,
            "multi_angle_options": catalog.get("events", {}),
            "estimated_usable_duration_s": job.stage_refs.get("estimated_usable_duration_s"),
            "duration_gap_warning": job.stage_refs.get("duration_gap_warning"),
            "preview_artifacts": preview_artifacts,
        }
        if getattr(self.server, "remote", False):
            response.pop("review", None)
            response["review_available"] = review is not None
        self._send_json(200, response)

    def _get_highlight_preview_file(self, job_id: str, event_id: str, filename: str) -> None:
        job = self._job(job_id)
        found = self._highlight_plan(job_id, job)
        if found is None:
            raise HttpError(404, "highlight plan not available")
        _, hl_path, _ = found
        if "/" in event_id or "\\" in event_id or ".." in event_id or "/" in filename or "\\" in filename or ".." in filename:
            raise HttpError(400, "invalid preview path")
        workspace = _job_workspace(self.service, job_id, job)
        candidate = (hl_path.parent / "angle_previews" / event_id / filename).resolve()
        if not _is_within(candidate, workspace) or not candidate.is_file():
            raise HttpError(404, "preview file not found")
        size = candidate.stat().st_size
        range_header = self.headers.get("Range")
        start, end = 0, max(0, size - 1)
        status = 200
        if range_header:
            try:
                parsed = _parse_range(range_header, size)
            except RangeNotSatisfiable as err:
                raise HttpError(416, "range not satisfiable") from err
            if parsed is not None:
                start, end = parsed
                status = 206
        length = (end - start + 1) if size > 0 else 0
        self._mark_started()
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if size > 0:
            with candidate.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

    def _generate_highlight_previews(self, job_id: str) -> None:
        from agent360.highlight.contracts import HighlightDocument
        from agent360.multi_angle_runtime import (
            build_multi_angle_options_for_event,
            render_multi_angle_previews,
        )

        job = self._job(job_id)
        found = self._highlight_plan(job_id, job)
        if found is None:
            raise HttpError(404, "highlight plan not available")
        _, hl_path, doc_dict = found
        payload = self._read_json() if self.headers.get("Content-Length") else {}
        target_event_id = str(payload.get("event_id") or "").strip() or None
        catalog_path, catalog = self._load_multi_angle_catalog(job_id, job, hl_path)
        spherical_str = str(catalog.get("spherical_source") or "")
        if not spherical_str or not Path(spherical_str).is_file():
            # Fallback: look for sphere-*.mp4 in asset workspace or source_directory
            candidates_mp4 = sorted(hl_path.parent.glob("sphere-*.mp4"))
            if candidates_mp4:
                spherical_str = str(candidates_mp4[0])
            elif Path(job.source_directory).is_file():
                spherical_str = str(Path(job.source_directory).resolve())
        if not spherical_str or not Path(spherical_str).is_file():
            raise HttpError(409, "spherical source video not found for multi-angle preview rendering")

        hl_doc = HighlightDocument.model_validate(doc_dict)
        aspect_ratio = str(catalog.get("aspect_ratio") or job.output.aspect_ratio or "9:16")
        events_map = dict(catalog.get("events") or {})
        updated_events: dict = {}
        for ev in hl_doc.events:
            if target_event_id and ev.event_id != target_event_id:
                continue
            opts = events_map.get(ev.event_id)
            if not opts:
                ev_shots = [s for s in hl_doc.shots if s.event_id == ev.event_id]
                base_yaw = float(ev_shots[0].viewpoint.yaw_deg) if ev_shots else 0.0
                base_pitch = float(ev_shots[0].viewpoint.pitch_deg) if ev_shots else 0.0
                opts = build_multi_angle_options_for_event(
                    event_id=ev.event_id,
                    source_range_ns=ev.source_range_ns,
                    base_yaw_deg=base_yaw,
                    base_pitch_deg=base_pitch,
                    existing_shots=ev_shots,
                )
            rendered = render_multi_angle_previews(
                spherical_path=Path(spherical_str),
                asset_id=hl_doc.asset_id,
                event_id=ev.event_id,
                source_range_ns=ev.source_range_ns,
                options=opts,
                output_dir=hl_path.parent / "angle_previews" / ev.event_id,
                aspect_ratio=aspect_ratio,
            )
            for item in rendered:
                if item.get("preview_path"):
                    item["preview_url"] = (
                        f"/api/jobs/{job_id}/highlight/preview-file/{ev.event_id}/{Path(item['preview_path']).name}"
                    )
            events_map[ev.event_id] = rendered
            updated_events[ev.event_id] = rendered

        out_catalog_path = catalog_path or (hl_path.parent / "multi_angle_options.json")
        out_payload = {
            "asset_id": hl_doc.asset_id,
            "spherical_source": spherical_str,
            "aspect_ratio": aspect_ratio,
            "events": events_map,
        }
        tmp = out_catalog_path.with_name(out_catalog_path.name + ".tmp")
        tmp.write_text(json.dumps(out_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(out_catalog_path)
        self._send_json(200, {"status": "READY", "events": updated_events, "multi_angle_options": events_map})

    def _apply_highlight_review(self, job_id: str) -> None:
        from agent360.highlight.contracts import HighlightDocument
        from agent360.multi_angle_runtime import apply_highlight_review_to_project

        job = self._job(job_id)
        found = self._highlight_plan(job_id, job)
        if found is None:
            raise HttpError(404, "highlight plan not available")
        _, hl_path, base_doc = found
        payload = self._read_json() if self.headers.get("Content-Length") else {}
        reviewed_path = hl_path.with_suffix(hl_path.suffix + ".reviewed.json")
        review_path = hl_path.with_suffix(hl_path.suffix + ".review.json")
        doc_data = (
            json.loads(reviewed_path.read_text(encoding="utf-8"))
            if reviewed_path.is_file()
            else deepcopy(base_doc)
        )
        preferred_shots: dict[str, str] = {}
        if review_path.is_file():
            try:
                saved = json.loads(review_path.read_text(encoding="utf-8"))
                if isinstance(saved.get("preferred_shots"), dict):
                    preferred_shots.update({str(k): str(v) for k, v in saved["preferred_shots"].items()})
            except (OSError, json.JSONDecodeError):
                pass
        if isinstance(payload.get("preferred_shots"), dict):
            preferred_shots.update({str(k): str(v) for k, v in payload["preferred_shots"].items()})
        if isinstance(payload.get("decisions"), dict):
            norm = {"selected": "selected", "rejected": "rejected", "SELECTED": "selected", "REJECTED": "rejected"}
            for hl in doc_data.get("highlights", []):
                hid = str(hl.get("highlight_id") or "")
                if hid in payload["decisions"] and payload["decisions"][hid] in norm:
                    hl["selection"] = norm[payload["decisions"][hid]]

        _, catalog = self._load_multi_angle_catalog(job_id, job, hl_path)
        lock = self._review_lock(f"{job_id}:highlight")
        if lock is not None and not lock.acquire(blocking=False):
            raise HttpError(409, "highlight apply already in progress")
        try:
            workspace = _job_workspace(self.service, job_id, job)
            result = apply_highlight_review_to_project(
                job=job,
                workspace=workspace,
                reviewed_document=HighlightDocument.model_validate(doc_data),
                preferred_shots=preferred_shots,
                multi_angle_catalog=catalog.get("events") if isinstance(catalog, dict) else None,
                explicit_decisions=payload.get("decisions") if isinstance(payload.get("decisions"), dict) else None,
                resequence=bool(payload.get("resequence", False)),
            )
        except ValueError as error:
            raise HttpError(400, str(error)) from error
        finally:
            if lock is not None:
                lock.release()
        self._send_json(200, {"job_id": job_id, **result})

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
        _, angle_catalog = self._load_multi_angle_catalog(job_id, job, path)
        for opts in (angle_catalog.get("events") or {}).values():
            for opt in opts or []:
                if isinstance(opt, dict) and opt.get("shot_id"):
                    known_shots.add(str(opt["shot_id"]))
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

    def _get_editing_skills(self) -> None:
        from agent360.editing_skills import EditingSkillRegistry

        reg = EditingSkillRegistry.load_default()
        self._send_json(
            200,
            {
                "total_skills": len(reg.all_skills),
                "skills": [
                    {
                        "skill_id": s.skill_id,
                        "name": s.name,
                        "category": s.category,
                        "constraint_tier": s.constraint_tier,
                        "purpose": s.purpose,
                        "exceptions": s.exceptions,
                    }
                    for s in reg.all_skills
                ],
            },
        )

    def _get_director_overview(self, job_id: str) -> None:
        from agent360.director_v2.creative_director import plan_multi_intent_variants
        from agent360.eval_v2.director_benchmarks import build_e01_e16_positive_negative_corpus

        job = self._job(job_id)
        workspace = _job_workspace(self.service, job_id, job)
        renders_dir = workspace / "renders"

        def _load_opt(name: str):
            p = renders_dir / name
            if p.is_file():
                try:
                    return json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    return None
            return None

        demo_pool = list(build_e01_e16_positive_negative_corpus()["E01"]["pool"])
        variants = {
            k: v.model_dump(mode="json", by_alias=True)
            for k, v in plan_multi_intent_variants(demo_pool).items()
        }
        payload = {
            "job_id": job_id,
            "creative_brief": _load_opt("creative_brief.json"),
            "shot_group_plan": _load_opt("shot_group_plan.json"),
            "rhythm_sound_plan": _load_opt("rhythm_sound_plan.json"),
            "film_critic": _load_opt("film_critic_report.json"),
            "pixel_verification": _load_opt("pixel_verification.json"),
            "director_variants": variants,
        }
        if getattr(self.server, "remote", False):
            payload = _redact_remote_paths(payload)
        self._send_json(200, payload)

    def _record_freeview(self, job_id: str) -> None:
        from agent360.cinematography.freeview_recorder import FreeViewSample, compile_freeview_recording

        job = self._job(job_id)
        workspace = _job_workspace(self.service, job_id, job)
        payload = self._read_json()
        shot_id = str(payload.get("shot_id") or "shot_001")
        raw_samples = payload.get("samples")
        if not isinstance(raw_samples, list) or not raw_samples:
            raise HttpError(400, "samples must be a non-empty list")
        try:
            samples = [FreeViewSample.model_validate(item) for item in raw_samples]
            compiled = compile_freeview_recording(shot_id, samples)
        except Exception as error:
            raise HttpError(400, str(error)) from error

        out_dir = workspace / "freeview"
        out_dir.mkdir(parents=True, exist_ok=True)
        traj_dict = compiled["trajectory"].model_dump(mode="json", by_alias=True)
        (out_dir / f"{shot_id}_freeview.json").write_text(
            json.dumps(traj_dict, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        self._send_json(
            200,
            {
                "job_id": job_id,
                "shot_id": shot_id,
                "raw_sample_count": compiled["raw_sample_count"],
                "keyframe_count": compiled["keyframe_count"],
                "trajectory": traj_dict,
            },
        )
