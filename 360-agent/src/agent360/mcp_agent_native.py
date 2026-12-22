"""Agent-Native 14-tool MCP primitives & Typed ShotPatch (Zero-Nested-LLM interface).

Gives host agents (Claude Code, Codex, OpenClaw, Cursor) deterministic spatial eyes,
pre-edit dirty-footage triage, typed single-shot patching (no brittle regex guessing),
and native SRT/cover/benchmark tools.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Optional

from agent360.creative import CreativeLock, CreativeLockError, CreativeProjectStore
from agent360.delivery_extras import (
    build_uep_subtitle_track,
    detect_speech_cleanup_candidates,
    extract_cover_candidates,
    write_srt_from_utterances,
)
from agent360.ingest_triage import triage_footage as run_triage_footage
from agent360.spatial_peek import peek_spatial_media
from agent360.task_versions import TaskVersionStore
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe
from agent360.highlight.spatial_v2 import yaw_pitch_to_quaternion_wxyz

# Symmetric 14-tool Agent-Native MCP profile (VIDOVO_MCP_PROFILE=agent)
AGENT_PROFILE_TOOLS: tuple[str, ...] = (
    "inspect_media",
    "detect_media_projection",
    "triage_footage",
    "peek_spatial_view",
    "discover_highlights",
    "apply_shot_patch",
    "submit_edit_job",
    "get_job",
    "critique_film_quality",
    "repair_shots",
    "inspect_project",
    "convert_project",
    "diff_projects",
    "validate_translation",
)

TYPED_SHOT_PATCH_SCHEMA = "vidovo.typed-shot-patch/1"


def _wrap_yaw(deg: float) -> float:
    return ((float(deg) + 180.0) % 360.0) - 180.0


def apply_typed_shot_patch(
    workspace: Path,
    target_shot_id: str,
    *,
    base_version_id: Optional[str] = None,
    yaw_deg: Optional[float] = None,
    pitch_deg: Optional[float] = None,
    roll_deg: Optional[float] = None,
    hfov_deg: Optional[float] = None,
    projection_mode: Optional[str] = None,
    motion_type: Optional[str] = None,
    max_angular_speed_deg_s: Optional[float] = None,
    duration_delta_seconds: Optional[float] = None,
    lock: bool = False,
    unlock: bool = False,
    lock_owner: str = "user",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Deterministically patch ONE shot by stable ID using typed cinematography parameters.

    Never mutates sibling shots, never runs global resequencing, enforces base_version_id
    and CreativeLock, and defaults to dry_run=True so the host agent can inspect diffs first.
    """
    ws = Path(workspace).expanduser().resolve()
    vstore = TaskVersionStore(ws)
    cstore = CreativeProjectStore(ws)
    current = vstore.current()
    if current is None:
        raise ValueError(f"no saved task version found in workspace {ws}")
    cur_ver = str(current["version_id"])
    if base_version_id is not None and base_version_id != cur_ver:
        raise ValueError(f"base_version_id conflict: expected {cur_ver}, got {base_version_id}")

    shots_raw = list(current["state"].get("shots") or [])
    shots = [CandidateShotV2.model_validate(item) for item in shots_raw]
    target_idx = next((i for i, s in enumerate(shots) if s.shot_id == target_shot_id), None)
    if target_idx is None:
        raise ValueError(f"target_shot_id {target_shot_id!r} not found in version {cur_ver}")

    if lock and unlock:
        raise ValueError("cannot specify both lock=True and unlock=True")

    if lock or unlock:
        if dry_run:
            return {
                "schema": TYPED_SHOT_PATCH_SCHEMA,
                "status": "DRY_RUN",
                "base_version_id": cur_ver,
                "target_shot_id": target_shot_id,
                "planned_changes": [f"{'lock' if lock else 'unlock'}:{target_shot_id}"],
                "untouched_shot_ids": [s.shot_id for s in shots if s.shot_id != target_shot_id],
            }
        if lock:
            cstore.lock(CreativeLock(target_type="shot", target_id=target_shot_id, owner=lock_owner))
        else:
            cstore.unlock(target_type="shot", target_id=target_shot_id)
        return {
            "schema": TYPED_SHOT_PATCH_SCHEMA,
            "status": "LOCKED" if lock else "UNLOCKED",
            "version_id": cur_ver,
            "target_shot_id": target_shot_id,
            "untouched_shot_ids": [s.shot_id for s in shots if s.shot_id != target_shot_id],
        }

    # Check CreativeLock before mutating target shot
    cstore.assert_shot_mutable(target_shot_id)

    orig = shots[target_idx]
    patched = orig.model_copy(deep=True)
    changes: list[str] = []

    if isinstance(patched.framing_recipe, ViewpointRecipe):
        vp_updates: dict[str, Any] = {}
        if yaw_deg is not None:
            vp_updates["yaw_deg"] = round(_wrap_yaw(yaw_deg), 2)
            changes.append(f"yaw_deg:{orig.framing_recipe.yaw_deg}->{vp_updates['yaw_deg']}")
        if pitch_deg is not None:
            vp_updates["pitch_deg"] = round(max(-85.0, min(85.0, float(pitch_deg))), 2)
            changes.append(f"pitch_deg:{orig.framing_recipe.pitch_deg}->{vp_updates['pitch_deg']}")
        if hfov_deg is not None:
            clamped_fov = round(max(25.0, min(135.0, float(hfov_deg))), 2)
            vp_updates["hfov_deg"] = clamped_fov
            vp_updates["vfov_deg"] = round(clamped_fov * 9.0 / 16.0, 2)
            changes.append(f"hfov_deg:{orig.framing_recipe.hfov_deg}->{clamped_fov}")
        if projection_mode is not None:
            if projection_mode not in ("rectilinear", "panini", "stereographic"):
                raise ValueError(f"unsupported projection_mode {projection_mode!r}")
            vp_updates["projection_mode"] = projection_mode
            changes.append(f"projection_mode:{orig.framing_recipe.projection_mode}->{projection_mode}")
        if vp_updates:
            patched = patched.model_copy(
                update={"framing_recipe": patched.framing_recipe.model_copy(update=vp_updates)}
            )

    if isinstance(patched.motion_recipe, QuaternionTrajectory):
        mot_updates: dict[str, Any] = {}
        if motion_type is not None:
            mot_updates["motion_type"] = motion_type
            changes.append(f"motion_type:{orig.motion_recipe.motion_type}->{motion_type}")
        if max_angular_speed_deg_s is not None:
            spd = max(0.0, float(max_angular_speed_deg_s))
            mot_updates["max_angular_speed_deg_s"] = round(spd, 2)
            changes.append(f"max_angular_speed_deg_s:{orig.motion_recipe.max_angular_speed_deg_s}->{spd}")
        if yaw_deg is not None or pitch_deg is not None or roll_deg is not None or hfov_deg is not None:
            final_yaw = float(
                patched.framing_recipe.yaw_deg
                if isinstance(patched.framing_recipe, ViewpointRecipe)
                else (yaw_deg or 0.0)
            )
            final_pitch = float(
                patched.framing_recipe.pitch_deg
                if isinstance(patched.framing_recipe, ViewpointRecipe)
                else (pitch_deg or 0.0)
            )
            final_roll = float(roll_deg or 0.0)
            final_fov = float(
                patched.framing_recipe.hfov_deg
                if isinstance(patched.framing_recipe, ViewpointRecipe)
                else (hfov_deg or 80.0)
            )
            q_new = yaw_pitch_to_quaternion_wxyz(final_yaw, final_pitch, final_roll)
            new_kfs = [
                QuaternionKeyframe(
                    media_time_ns=kf.media_time_ns,
                    quaternion_wxyz=q_new,
                    hfov_deg=final_fov,
                    easing=kf.easing,
                )
                for kf in patched.motion_recipe.keyframes
            ]
            mot_updates["keyframes"] = new_kfs
            if roll_deg is not None:
                changes.append(f"roll_deg:0.0->{final_roll}")
        if mot_updates:
            patched = patched.model_copy(
                update={"motion_recipe": patched.motion_recipe.model_copy(update=mot_updates)}
            )

    if duration_delta_seconds is not None and abs(float(duration_delta_seconds)) > 1e-6:
        cur_span = patched.edit_span or patched.source_range
        delta_ns = int(round(float(duration_delta_seconds) * 1_000_000_000))
        new_end = max(cur_span.start_ns + 500_000_000, cur_span.end_ns + delta_ns)
        patched = patched.model_copy(update={"edit_span": TimeRangeV2(start_ns=cur_span.start_ns, end_ns=new_end)})
        changes.append(f"duration_delta_seconds:{duration_delta_seconds:+.2f}s")

    untouched = [s.shot_id for s in shots if s.shot_id != target_shot_id]
    if dry_run or not changes:
        return {
            "schema": TYPED_SHOT_PATCH_SCHEMA,
            "status": "DRY_RUN" if dry_run else "NO_OP",
            "base_version_id": cur_ver,
            "target_shot_id": target_shot_id,
            "planned_changes": changes,
            "untouched_shot_ids": untouched,
            "patched_shot": patched.model_dump(mode="json", by_alias=True),
        }

    shots[target_idx] = patched
    new_state = {**current["state"], "shots": [s.model_dump(mode="json", by_alias=True) for s in shots]}
    saved = vstore.record_version(
        prompt=f"typed_patch:{target_shot_id}:" + ",".join(changes),
        state=new_state,
        revision_plan={"modified_shot_ids": [target_shot_id], "untouched_shot_ids": untouched, "changes": changes},
    )
    return {
        "schema": TYPED_SHOT_PATCH_SCHEMA,
        "status": "APPLIED",
        "base_version_id": cur_ver,
        "version_id": saved["version_id"],
        "target_shot_id": target_shot_id,
        "applied_changes": changes,
        "untouched_shot_ids": untouched,
        "patched_shot": patched.model_dump(mode="json", by_alias=True),
    }


def register_agent_native_tools(mcp: Any, service_getter: Callable[[], Any], runtime_root_getter: Callable[[], Path]) -> None:
    """Register Zero-Nested-LLM Agent-Native atomic tools onto the FastMCP server."""

    @mcp.tool()
    def peek_spatial_view(
        media_path: str,
        output_dir: str,
        time_seconds: Optional[float] = None,
        hfov_deg: float = 92.0,
        auto_level_horizon: bool = True,
        projection_override: Optional[str] = None,
    ) -> dict[str, object]:
        """Generate a leveled 6-direction perspective contact sheet (360) or temporal strip (planar) for host vision."""
        return peek_spatial_media(
            media_path,
            output_dir,
            time_seconds=time_seconds,
            hfov_deg=hfov_deg,
            auto_level_horizon=auto_level_horizon,
            projection_override=projection_override,
        )

    @mcp.tool()
    def triage_footage(
        source: str,
        duplicate_hamming_threshold: int = 6,
    ) -> dict[str, object]:
        """Pre-edit dirty-footage triage: detect black/blur/overexposure/flicker/SAR distortion/clipping/duplicate NGs."""
        return run_triage_footage(
            source,
            duplicate_hamming_threshold=duplicate_hamming_threshold,
        )

    @mcp.tool()
    def apply_shot_patch(
        job_id: str,
        target_shot_id: str,
        base_version_id: Optional[str] = None,
        yaw_deg: Optional[float] = None,
        pitch_deg: Optional[float] = None,
        roll_deg: Optional[float] = None,
        hfov_deg: Optional[float] = None,
        projection_mode: Optional[str] = None,
        motion_type: Optional[str] = None,
        max_angular_speed_deg_s: Optional[float] = None,
        duration_delta_seconds: Optional[float] = None,
        lock: bool = False,
        unlock: bool = False,
        lock_owner: str = "user",
        dry_run: bool = True,
    ) -> dict[str, object]:
        """Deterministically patch ONE shot by ID with typed camera/duration/lock parameters (dry_run=True by default)."""
        svc = service_getter()
        _ = svc.get_job(job_id)
        ws = runtime_root_getter() / "jobs" / job_id
        return apply_typed_shot_patch(
            ws,
            target_shot_id,
            base_version_id=base_version_id,
            yaw_deg=yaw_deg,
            pitch_deg=pitch_deg,
            roll_deg=roll_deg,
            hfov_deg=hfov_deg,
            projection_mode=projection_mode,
            motion_type=motion_type,
            max_angular_speed_deg_s=max_angular_speed_deg_s,
            duration_delta_seconds=duration_delta_seconds,
            lock=lock,
            unlock=unlock,
            lock_owner=lock_owner,
            dry_run=dry_run,
        )

    @mcp.tool()
    def extract_cover_frames(
        video_path: str,
        output_dir: str,
        top_k: int = 3,
        aspect_ratios: Optional[list[str]] = None,
    ) -> dict[str, object]:
        """Extract Top-K sharp, well-exposed cover candidate JPEGs in requested aspect ratios (default 16:9 & 9:16)."""
        return extract_cover_candidates(
            video_path,
            output_dir,
            top_k=top_k,
            aspect_ratios=tuple(aspect_ratios or ("16:9", "9:16")),
        )

    @mcp.tool()
    def export_subtitles(
        utterances: list[dict],
        output_srt_path: str,
        detect_cleanup: bool = True,
    ) -> dict[str, object]:
        """Write UTF-8 .srt sidecar, UEP subtitle track payload, and optional filler/pause/false-start cleanup markers."""
        srt_res = write_srt_from_utterances(utterances, output_srt_path)
        out: dict[str, object] = {
            **srt_res,
            "uep_subtitle_track": build_uep_subtitle_track(utterances),
        }
        if detect_cleanup:
            out["speech_cleanup"] = detect_speech_cleanup_candidates(utterances)
        return out
