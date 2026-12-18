from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from agent360.creative import ClipInstance, TakeRevision


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _check(name: str, expected: Any, actual: Any) -> dict[str, Any]:
    if expected is None or actual is None:
        status = "UNPROVEN"
    else:
        status = "PASS" if expected == actual else "FAIL"
    return {"name": name, "status": status, "expected": expected, "actual": actual}


def build_take_execution_trace(
    *,
    take: TakeRevision,
    clip: Optional[ClipInstance],
    render_record: dict[str, Any],
    pixel_verification: Optional[dict[str, Any]],
) -> dict[str, Any]:
    candidate = take.candidate
    planned_framing = candidate.framing_recipe.model_dump(mode="json", by_alias=True) if candidate.framing_recipe else None
    planned_motion = candidate.motion_recipe.model_dump(mode="json", by_alias=True) if candidate.motion_recipe else None
    expected_range = candidate.edit_span or candidate.source_range
    actual_range = render_record.get("source_range_ns") or render_record.get("source_range")
    if isinstance(actual_range, (list, tuple)) and len(actual_range) == 2:
        actual_range = [int(actual_range[0]), int(actual_range[1])]
    else:
        actual_range = None
    pixel_status = (pixel_verification or {}).get("verdict")
    pixel_check = {
        "name": "pixel_verification",
        "status": "PASS" if pixel_status == "PASS" else ("FAIL" if pixel_status == "FAIL" else "UNPROVEN"),
        "expected": "PASS",
        "actual": pixel_status,
    }
    checks = [
        _check("rendered_shot_identity", candidate.shot_id, render_record.get("shot_id")),
        _check(
            "clip_take_pin",
            take.revision,
            clip.pinned_take_revision if clip is not None and clip.take_id == take.take_id else (None if clip is None else -1),
        ),
        _check("source_range", [expected_range.start_ns, expected_range.end_ns], actual_range),
        _check(
            "source_content",
            take.source_sha256,
            render_record.get("source_sha256") or render_record.get("asset_sha256"),
        ),
        _check(
            "render_recipe",
            take.render_recipe_sha256,
            render_record.get("render_recipe_sha256") or render_record.get("recipe_sha256"),
        ),
        _check(
            "framing_decision",
            _canonical_sha256(planned_framing) if planned_framing is not None else None,
            _canonical_sha256(render_record["framing_recipe"]) if render_record.get("framing_recipe") is not None else None,
        ),
        _check(
            "motion_decision",
            _canonical_sha256(planned_motion) if planned_motion is not None else None,
            _canonical_sha256(render_record["motion_recipe"]) if render_record.get("motion_recipe") is not None else None,
        ),
        _check("rendered_output", take.output_sha256, render_record.get("output_sha256") or render_record.get("sha256")),
        pixel_check,
    ]
    statuses = {check["status"] for check in checks}
    verdict = "FAIL" if "FAIL" in statuses else ("UNPROVEN" if "UNPROVEN" in statuses else "PASS")
    return {
        "record_kind": "take_execution_trace",
        "verdict": verdict,
        "intent_id": take.intent_id,
        "take_id": take.take_id,
        "take_revision": take.revision,
        "clip_id": clip.clip_id if clip else None,
        "shot_id": candidate.shot_id,
        "checks": checks,
        "causal_chain": [
            f"intent:{take.intent_id}",
            f"take:{take.take_id}@{take.revision}",
            f"clip:{clip.clip_id}@{clip.pinned_take_revision}" if clip else "clip:none",
            f"render:{render_record.get('render_recipe_sha256') or render_record.get('recipe_sha256') or 'unknown'}",
            f"pixels:{pixel_status or 'unknown'}",
        ],
    }
