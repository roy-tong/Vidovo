"""Read an ``ovo.storyboard-handoff/1`` object produced by Folovo.

The reader is intentionally narrow: it validates the contract, preserves the
source approval and returns the shots. It does not infer camera motion, copy
footage or claim editorial acceptance.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

SCHEMA = "ovo.storyboard-handoff/1"
CONFIRMATION_SCHEMA = "folovo.approval-confirmation/1"
REQUIRED = ("schema", "handoff_id", "source", "storyboard", "shots", "approval", "boundary")


def _load_approval_secret(
    *,
    secret: Optional[bytes | str] = None,
    secret_path: Optional[str | Path] = None,
) -> Optional[bytes]:
    if secret is not None:
        raw = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
        return raw if len(raw) >= 16 else None
    path = (
        Path(secret_path).expanduser()
        if secret_path is not None
        else (
            Path(os.environ["FOLOVO_APPROVAL_SECRET"]).expanduser()
            if os.environ.get("FOLOVO_APPROVAL_SECRET")
            else Path.home() / ".folovo" / "approval-secret"
        )
    )
    if not path.is_file():
        return None
    data = path.read_bytes()
    if data.endswith(b"\n"):
        data = data[:-1]
    if data.endswith(b"\r"):
        data = data[:-1]
    return data if len(data) >= 16 else None


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def load_storyboard(
    path: str | Path,
    *,
    verify_signature: bool = True,
    secret: Optional[bytes | str] = None,
    secret_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_storyboard(
        document,
        verify_signature=verify_signature,
        secret=secret,
        secret_path=secret_path,
    )


def validate_storyboard(
    document: Dict[str, Any],
    *,
    verify_signature: bool = True,
    secret: Optional[bytes | str] = None,
    secret_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    if not isinstance(document, dict):
        raise ValueError("storyboard handoff must be an object")
    if document.get("schema") != SCHEMA:
        raise ValueError("storyboard handoff schema must be %s" % SCHEMA)
    missing = [key for key in REQUIRED if key not in document]
    if missing:
        raise ValueError("storyboard handoff missing %s" % ", ".join(missing))
    shots: List[Dict[str, Any]] = document.get("shots") or []
    if not shots:
        raise ValueError("storyboard handoff requires at least one shot")
    for index, shot in enumerate(shots, 1):
        if not isinstance(shot, dict) or not shot.get("shot_id") or not shot.get("sources"):
            raise ValueError("shot %d needs shot_id and sources" % index)

    source = document.get("source")
    if not isinstance(source, dict):
        raise ValueError("storyboard handoff source must be an object")
    approval = document.get("approval")
    if not isinstance(approval, dict):
        raise ValueError("storyboard handoff approval must be an object")
    if not approval.get("actor") or not approval.get("content_sha256"):
        raise ValueError("storyboard handoff requires a named approval and content hash")

    # Cross-field integrity: approval content hash and review_id must match source
    if str(approval.get("content_sha256") or "") != str(source.get("content_sha256") or ""):
        raise ValueError(
            "storyboard handoff approval.content_sha256 does not match source.content_sha256"
        )
    if source.get("review_id") and approval.get("review_id") != source.get("review_id"):
        raise ValueError(
            "storyboard handoff approval.review_id does not match source.review_id"
        )

    if verify_signature:
        token = str(approval.get("confirmation_token") or "").strip()
        if not token or "." not in token:
            raise ValueError(
                "storyboard handoff requires a signed approval.confirmation_token "
                "(bare actor/review_id is not verifiable human approval)"
            )
        body, signature = token.rsplit(".", 1)
        expected_sig_field = str(approval.get("approval_signature") or "").strip()
        if expected_sig_field and expected_sig_field != f"hmac-sha256:{signature}":
            raise ValueError("storyboard handoff approval_signature does not match confirmation_token")
        key = _load_approval_secret(secret=secret, secret_path=secret_path)
        if key is None:
            raise ValueError(
                "storyboard handoff signature verification failed: approval secret is unavailable"
            )
        expected_hmac = hmac.new(key, body.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected_hmac):
            raise ValueError("storyboard handoff approval confirmation signature is invalid")
        try:
            payload = json.loads(_unb64(body).decode("utf-8"))
        except Exception as exc:
            raise ValueError("storyboard handoff confirmation_token payload is invalid") from exc
        if payload.get("schema") != CONFIRMATION_SCHEMA:
            raise ValueError("storyboard handoff confirmation_token schema is invalid")
        if (
            payload.get("project_id") != source.get("project_id")
            or payload.get("draft_id") != source.get("draft_id")
            or payload.get("content_sha256") != source.get("content_sha256")
            or payload.get("actor") != approval.get("actor")
            or (approval.get("review_id") and payload.get("review_id") != approval.get("review_id"))
        ):
            raise ValueError(
                "storyboard handoff confirmation_token payload does not match source/approval metadata"
            )
    return document


def shot_payloads(document: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the fields Vidovo's planner can consume, without inventing any."""
    payloads = []
    for shot in document.get("shots") or []:
        payloads.append({
            "shot_id": shot["shot_id"],
            "index": shot.get("index"),
            "description": shot.get("description", ""),
            "camera": dict(shot.get("camera") or {}),
            "text_blocks": list(shot.get("text_blocks") or []),
            "media": list(shot.get("media") or []),
            "sources": list(shot.get("sources") or []),
        })
    return payloads


def _storyboard_camera_to_quat(yaw_deg: float, pitch_deg: float) -> tuple[float, float, float, float]:
    cy = math.cos(math.radians(yaw_deg) * 0.5)
    sy = math.sin(math.radians(yaw_deg) * 0.5)
    cp = math.cos(math.radians(pitch_deg) * 0.5)
    sp = math.sin(math.radians(pitch_deg) * 0.5)
    w, x, y, z = cy * cp, cy * sp, sy * cp, -sy * sp
    norm = math.hypot(w, x, y, z) or 1.0
    return (w / norm, x / norm, y / norm, z / norm)


def _spatial_motion_from_move(move: str) -> str:
    mapping = {
        "static": "static",
        "dolly": "zoom",
        "zoom": "zoom",
        "pan": "pan_tilt",
        "tilt": "pan_tilt",
        "follow": "follow",
        "reveal": "reveal",
    }
    return mapping.get(move.strip().lower(), "static")


def _planar_motion_from_move(move: str) -> str:
    mapping = {
        "static": "PRESERVE",
        "dolly": "DIGITAL_PUSH_IN",
        "zoom": "DIGITAL_PUSH_IN",
        "pan": "CROP_PAN",
        "follow": "CROP_FOLLOW",
    }
    return mapping.get(move.strip().lower(), "PRESERVE")


def storyboard_material_report(document: Dict[str, Any]) -> Dict[str, Any]:
    payloads = shot_payloads(document)
    storyboard = document.get("storyboard") or {}
    total_s = max(float(storyboard.get("duration_seconds") or len(payloads) * 4.0), float(len(payloads)))
    per_shot_ns = max(1_000_000_000, int((total_s / max(1, len(payloads))) * 1_000_000_000))
    slots: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    for index, payload in enumerate(payloads):
        media = next((item for item in (payload.get("media") or []) if isinstance(item, dict)), {})
        source_path_value = media.get("uri") or media.get("path")
        source_path = str(source_path_value) if source_path_value else None
        raw_range = media.get("source_range_ns") or media.get("source_range")
        source_range = None
        if isinstance(raw_range, (list, tuple)) and len(raw_range) == 2:
            start_ns, end_ns = int(raw_range[0]), int(raw_range[1])
            if start_ns >= 0 and end_ns > start_ns:
                source_range = [start_ns, end_ns]
        reasons: list[str] = []
        if not source_path:
            reasons.append("media_reference_missing")
        elif not Path(source_path).expanduser().is_file():
            reasons.append("media_file_unavailable")
        if source_range is None:
            reasons.append("source_time_range_missing")
        status = "AVAILABLE" if not reasons else "UNRESOLVED"
        slot = {
            "intent_id": f"intent_{payload['shot_id']}",
            "shot_id": payload["shot_id"],
            "description": payload.get("description") or "",
            "camera": dict(payload.get("camera") or {}),
            "program_range_ns": [index * per_shot_ns, (index + 1) * per_shot_ns],
            "source_range_ns": source_range,
            "source_path": source_path,
            "asset_id": str(media.get("asset_id") or source_path or payload["shot_id"]),
            "media_evidence_refs": [str(item) for item in (media.get("evidence_refs") or [])],
            "material_status": status,
            "gap_reasons": reasons,
        }
        slots.append(slot)
        if reasons:
            gaps.append({"shot_id": payload["shot_id"], "intent_id": slot["intent_id"], "reasons": reasons})
    return {"intent_slots": slots, "material_gaps": gaps}


def storyboard_shots_to_candidates(
    document: Dict[str, Any],
    *,
    default_engine: Literal["SPATIAL", "PLANAR"] = "SPATIAL",
) -> list[Any]:
    """Convert validated storyboard ``shot_payloads`` into ``CandidateShotV2`` items."""
    from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
    from agent360.v2.recipes import (
        CropBox,
        CropRecipe,
        QuaternionKeyframe,
        QuaternionTrajectory,
        TransformKeyframe,
        TransformTrajectory,
        ViewpointRecipe,
    )

    payloads = shot_payloads(document)
    if not payloads:
        return []
    storyboard = document.get("storyboard") or {}
    aspect_ratio = str(storyboard.get("format") or "16:9")
    if aspect_ratio not in ("16:9", "9:16", "1:1"):
        aspect_ratio = "16:9"
    material = storyboard_material_report(document)
    slots_by_id = {slot["shot_id"]: slot for slot in material["intent_slots"]}

    candidates: list[CandidateShotV2] = []
    for idx, payload in enumerate(payloads):
        shot_id = str(payload["shot_id"])
        slot = slots_by_id[shot_id]
        if slot["material_status"] != "AVAILABLE":
            continue
        start_ns, end_ns = slot["source_range_ns"]
        source_path = slot["source_path"]
        asset_id = slot["asset_id"]

        camera = payload.get("camera") or {}
        yaw_deg = float(camera.get("yaw_deg", 0.0))
        pitch_deg = float(camera.get("pitch_deg", 0.0))
        hfov_deg = max(20.0, min(150.0, float(camera.get("fov_deg", 65.0))))
        move = str(camera.get("move") or "static")

        text_blocks = payload.get("text_blocks") or []
        roles_text = {str(tb.get("role", "")).lower() for tb in text_blocks if isinstance(tb, dict)}
        shot_roles: list[str] = []
        if idx == 0 or "title" in roles_text:
            shot_roles.append("HOOK")
        if idx == len(payloads) - 1 and len(payloads) > 1:
            shot_roles.append("CLOSURE")
        if roles_text & {"claim", "evidence", "quote", "narration"}:
            shot_roles.append("CONTEXT")
        if not shot_roles:
            shot_roles.append("ACTION")

        evidence_refs = list(slot["media_evidence_refs"])

        if default_engine == "SPATIAL":
            yr, pr = math.radians(yaw_deg), math.radians(pitch_deg)
            direction = (math.sin(yr) * math.cos(pr), math.sin(pr), math.cos(yr) * math.cos(pr))
            quat = _storyboard_camera_to_quat(yaw_deg, pitch_deg)
            framing = ViewpointRecipe(
                recipe_id=f"vp_{shot_id}",
                yaw_deg=yaw_deg,
                pitch_deg=pitch_deg,
                hfov_deg=hfov_deg,
                vfov_deg=max(15.0, min(130.0, hfov_deg * 0.62)),
                direction_xyz=direction,
                aspect_ratio=aspect_ratio,
            )
            motion = QuaternionTrajectory(
                motion_id=f"qt_{shot_id}",
                motion_type=_spatial_motion_from_move(move),  # type: ignore[arg-type]
                keyframes=[
                    QuaternionKeyframe(media_time_ns=start_ns, quaternion_wxyz=quat, hfov_deg=hfov_deg),
                    QuaternionKeyframe(media_time_ns=end_ns, quaternion_wxyz=quat, hfov_deg=hfov_deg),
                ],
            )
        else:
            framing = CropRecipe(
                recipe_id=f"crop_{shot_id}",
                crop=CropBox(),
                target_aspect_ratio=aspect_ratio,
            )
            motion = TransformTrajectory(
                motion_id=f"tr_{shot_id}",
                motion_type=_planar_motion_from_move(move),  # type: ignore[arg-type]
                keyframes=[
                    TransformKeyframe(media_time_ns=start_ns, cx=0.5, cy=0.5, width=1.0, height=1.0),
                    TransformKeyframe(media_time_ns=end_ns, cx=0.5, cy=0.5, width=1.0, height=1.0),
                ],
            )

        candidates.append(
            CandidateShotV2(
                shot_id=shot_id,
                asset_id=asset_id,
                source_path=source_path,
                projection_ref=f"storyboard:{document['handoff_id']}",
                engine=default_engine,
                event_id=f"evt_{shot_id}",
                source_range=TimeRangeV2(start_ns=start_ns, end_ns=end_ns),
                event_value=0.0,
                shot_quality=0.0,
                field_provenance={
                    "event_value": "UNKNOWN",
                    "shot_quality": "UNKNOWN",
                    "shot_roles": "DEFAULTED",
                    "framing_recipe": "USER_DECLARED",
                    "motion_recipe": "USER_DECLARED",
                },
                shot_roles=shot_roles,  # type: ignore[arg-type]
                categories=["narrative"] if not roles_text else ["narrative", "knowledge"],
                framing_recipe_ref=framing.recipe_id,
                motion_recipe_ref=motion.motion_id,
                framing_recipe=framing,
                motion_recipe=motion,
                quality_evidence_refs=evidence_refs,
                has_dialogue=bool(text_blocks),
            )
        )
    return candidates


def plan_from_storyboard(
    storyboard_path: str | Path,
    *,
    secret: Optional[bytes | str] = None,
    secret_path: Optional[str | Path] = None,
    verify_signature: bool = True,
    default_engine: Literal["SPATIAL", "PLANAR"] = "SPATIAL",
    preferences: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Load an approved Folovo ``ovo.storyboard-handoff/1`` and plan shots via ``director_v2``."""
    from agent360.director_v2.intent import parse_edit_intent_v2
    from agent360.director_v2.planner import plan_director_sequence
    from agent360.director_v2.shot_pool import UnifiedShotPool

    document = load_storyboard(
        storyboard_path,
        verify_signature=verify_signature,
        secret=secret,
        secret_path=secret_path,
    )
    payloads = shot_payloads(document)
    material = storyboard_material_report(document)
    candidates = storyboard_shots_to_candidates(document, default_engine=default_engine)

    storyboard = document.get("storyboard") or {}
    prompt = " ".join(
        part for part in (str(storyboard.get("title") or ""), str(storyboard.get("logline") or "")) if part
    )
    duration_seconds = storyboard.get("duration_seconds")
    prefs = dict(preferences or {})
    prefs.setdefault("max_shots", max(len(candidates), 10))
    intent = parse_edit_intent_v2(
        prompt,
        target_duration_seconds=int(duration_seconds) if duration_seconds else None,
        aspect_ratio=str(storyboard.get("format") or "16:9"),
        preferences=prefs,
    )
    pool = UnifiedShotPool()
    pool.extend(candidates)
    sequence_plan = plan_director_sequence(pool, intent) if candidates else None

    return {
        "handoff_schema": SCHEMA,
        "handoff_id": document["handoff_id"],
        "source": dict(document["source"]),
        "approval": dict(document["approval"]),
        "boundary": document["boundary"],
        "shot_payloads": payloads,
        "intent_slots": material["intent_slots"],
        "material_gaps": material["material_gaps"],
        "candidate_shot_ids": [candidate.shot_id for candidate in candidates],
        "auto_render_allowed": bool(candidates),
        "complete_story_supported": not material["material_gaps"],
        "delivery_status": "PLANNED" if not material["material_gaps"] else ("PARTIAL" if candidates else "BLOCKED"),
        "director_plan": sequence_plan.model_dump(mode="json", by_alias=True) if sequence_plan else None,
    }


def _file_sha256(path: Path) -> tuple[str, int]:
    hasher = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
            size += len(chunk)
    return f"sha256:{hasher.hexdigest()}", size


def build_folovo_media_result(
    *,
    job_id: str,
    storyboard_handoff_id: str,
    take_exports: List[Dict[str, Any]],
    base_dir: Optional[str | Path] = None,
    host_verified: bool = False,
    project_id: str = "",
) -> Dict[str, Any]:
    """Package rendered Vidovo Take/shot outputs with real file SHA-256 digests for Folovo.

    Reads every local deliverable file to compute its canonical ``sha256:<64 hex>``
    digest and fails closed if any referenced file is missing. Emits the exact
    structure consumed by ``ovo_acceptance.handoff_pipeline.vidovo_to_folovo``.
    """
    clean_job = str(job_id or "").strip()
    clean_sb = str(storyboard_handoff_id or "").strip()
    if not clean_job:
        raise ValueError("job_id is required")
    if not clean_sb:
        raise ValueError("storyboard_handoff_id is required")
    if not take_exports:
        raise ValueError("take_exports requires at least one rendered deliverable")

    root = Path(base_dir).expanduser().resolve() if base_dir is not None else None
    deliverables: List[Dict[str, Any]] = []
    bindings: List[Dict[str, Any]] = []

    for idx, item in enumerate(take_exports, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"take export {idx} must be a dict")
        raw_path = str(item.get("path") or item.get("ref") or "").strip()
        if not raw_path:
            raise ValueError(f"take export {idx} requires path")
        resolved = Path(raw_path).expanduser()
        if not resolved.is_absolute() and root is not None:
            resolved = root / resolved
        resolved = resolved.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"take export {idx} file does not exist: {resolved}")

        digest, size_bytes = _file_sha256(resolved)
        asset_id = str(item.get("asset_id") or f"vid-asset-{idx:02d}").strip()
        if root is not None:
            try:
                stored_path = resolved.relative_to(root).as_posix()
            except ValueError as exc:
                raise ValueError(f"take export {idx} escapes base_dir: {raw_path}") from exc
        else:
            stored_path = str(resolved)
        entry: Dict[str, Any] = {
            "asset_id": asset_id,
            "path": stored_path,
            "kind": str(item.get("kind") or "video").strip().lower(),
            "sha256": digest,
            "size_bytes": size_bytes,
        }
        for opt in ("shot_id", "take_id", "revision", "mime"):
            if item.get(opt) is not None and str(item.get(opt)).strip():
                entry[opt] = str(item[opt]).strip()
        deliverables.append(entry)

        target_slide = str(item.get("slide_id") or item.get("target_slide") or "").strip()
        if target_slide:
            binding: Dict[str, Any] = {
                "asset_id": asset_id,
                "target_kind": "slide",
                "target_id": target_slide,
            }
            if entry.get("shot_id"):
                binding["shot_id"] = entry["shot_id"]
            if item.get("claim_ids"):
                binding["claim_ids"] = [str(c).strip() for c in item["claim_ids"] if str(c or "").strip()]
            bindings.append(binding)

    payload: Dict[str, Any] = {
        "job_id": clean_job,
        "project_id": str(project_id or clean_job).strip(),
        "storyboard_handoff_id": clean_sb,
        "host_verified": bool(host_verified),
        "deliverables": deliverables,
    }
    if bindings:
        payload["bindings"] = bindings
    return payload
