"""QA-604: Incremental Render DAG ensuring single-shot edits never recompute unchanged shots."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.v2.contracts import CandidateShotV2


class RenderNodeState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shot_id: str
    engine: Literal["SPATIAL", "PLANAR"]
    recipe_fingerprint: str
    output_path: Optional[str] = None
    output_sha256: Optional[str] = None
    status: Literal["DIRTY", "CACHED_VALID", "RENDERED"] = "DIRTY"


class IncrementalRenderPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["org.ovolab.vidovo.incremental-render-dag/1"] = Field(
        default="org.ovolab.vidovo.incremental-render-dag/1", alias="schema"
    )
    reused_shot_ids: list[str] = Field(default_factory=list)
    dirty_shot_ids: list[str] = Field(default_factory=list)
    timeline_dirty: bool = False
    nodes: dict[str, RenderNodeState] = Field(default_factory=dict)


def _file_sha256(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    candidate = Path(path).expanduser()
    if not candidate.is_file():
        return None
    digest = hashlib.sha256()
    try:
        with candidate.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def shot_render_fingerprint(shot: CandidateShotV2, output_config: Optional[dict[str, Any]] = None) -> str:
    payload = {
        "fingerprint_version": 2,
        "shot_id": shot.shot_id,
        "asset_id": shot.asset_id,
        "source_path": shot.source_path,
        "source_sha256": _file_sha256(shot.source_path),
        "projection_ref": shot.projection_ref,
        "engine": shot.engine,
        "source_range": shot.source_range.model_dump(mode="json"),
        "edit_span": shot.edit_span.model_dump(mode="json") if shot.edit_span else None,
        "framing_recipe": shot.framing_recipe.model_dump(mode="json", by_alias=True) if shot.framing_recipe else None,
        "motion_recipe": shot.motion_recipe.model_dump(mode="json", by_alias=True) if shot.motion_recipe else None,
        "audio": {"has_dialogue": shot.has_dialogue, "audio_peak_db": shot.audio_peak_db},
        "output_config": output_config or {},
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def clip_render_fingerprint(
    shot: CandidateShotV2,
    clip: Any,
    output_config: Optional[dict[str, Any]] = None,
) -> str:
    payload = {
        "take_recipe": shot_render_fingerprint(shot, output_config=output_config),
        "clip_id": clip.clip_id,
        "take_id": clip.take_id,
        "pinned_take_revision": clip.pinned_take_revision,
        "edit_trim": clip.edit_trim.model_dump(mode="json"),
        "speed": clip.speed,
        "audio": clip.audio,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def timeline_assembly_fingerprint(clips: Sequence[Any], output_config: Optional[dict[str, Any]] = None) -> str:
    payload = {
        "clips": [
            {
                "clip_id": clip.clip_id,
                "clip_revision": clip.revision,
                "take_id": clip.take_id,
                "pinned_take_revision": clip.pinned_take_revision,
                "timeline_range": clip.timeline_range.model_dump(mode="json"),
                "transition": clip.transition,
            }
            for clip in clips
        ],
        "output_config": output_config or {},
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class IncrementalRenderDAG:
    """Tracks per-shot fingerprints so modifying one shot only re-renders that shot + final assembly."""

    def __init__(self, prior_state: Optional[dict[str, RenderNodeState]] = None) -> None:
        self._prior: dict[str, RenderNodeState] = dict(prior_state or {})

    def diff(
        self,
        shots: Sequence[CandidateShotV2],
        *,
        output_config: Optional[dict[str, Any]] = None,
        order_changed: bool = False,
        audio_changed: bool = False,
    ) -> IncrementalRenderPlan:
        reused: list[str] = []
        dirty: list[str] = []
        nodes: dict[str, RenderNodeState] = {}

        for shot in shots:
            fp = shot_render_fingerprint(shot, output_config=output_config)
            prev = self._prior.get(shot.shot_id)
            if (
                prev is not None
                and prev.recipe_fingerprint == fp
                and prev.status in ("CACHED_VALID", "RENDERED")
                and prev.output_path
                and prev.output_sha256
                and prev.output_sha256 == _file_sha256(prev.output_path)
            ):
                reused.append(shot.shot_id)
                nodes[shot.shot_id] = prev.model_copy(update={"status": "CACHED_VALID"})
            else:
                dirty.append(shot.shot_id)
                nodes[shot.shot_id] = RenderNodeState(
                    shot_id=shot.shot_id,
                    engine=shot.engine,
                    recipe_fingerprint=fp,
                    output_path=None,
                    status="DIRTY",
                )

        prior_order = list(self._prior.keys())
        new_order = [s.shot_id for s in shots]
        timeline_dirty = bool(dirty) or order_changed or audio_changed or (prior_order != new_order)
        return IncrementalRenderPlan(
            reused_shot_ids=reused,
            dirty_shot_ids=dirty,
            timeline_dirty=timeline_dirty,
            nodes=nodes,
        )

    def mark_rendered(self, shot: CandidateShotV2, output_path: str, *, output_config: Optional[dict[str, Any]] = None) -> None:
        self._prior[shot.shot_id] = RenderNodeState(
            shot_id=shot.shot_id,
            engine=shot.engine,
            recipe_fingerprint=shot_render_fingerprint(shot, output_config=output_config),
            output_path=output_path,
            output_sha256=_file_sha256(output_path),
            status="RENDERED",
        )
