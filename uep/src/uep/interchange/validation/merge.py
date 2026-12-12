"""Limited three-way merge for incremental bidirectional interop readback (INT-006).

Compares a common ``base`` canonical project against local edits (``ours``) and
host readback edits (``theirs``).  Non-conflicting clip modifications, deletions
and additions merge deterministically; conflicting edits on the same clip field
or delete-vs-modify conflicts are never silently overwritten under ``manual``
strategy.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import unquote

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.project import (
    CanonicalProject,
    ClipItem,
    MediaAsset,
    MediaRepresentation,
    Track,
)
from uep.interchange.validation.structural import _identity_matched_clip_pairs

MergeStrategy = Literal["manual", "prefer_ours", "prefer_theirs"]


class MergeConflict(InteropModel):
    object_id: str
    field: str
    base_value: Optional[str] = None
    ours_value: Optional[str] = None
    theirs_value: Optional[str] = None
    resolution: Literal["UNRESOLVED", "OURS", "THEIRS"] = "UNRESOLVED"
    message: str = ""


class MergeResult(InteropModel):
    schema_: str = Field(default="uep.three-way-merge/1", alias="schema")
    status: Literal["MERGED", "CONFLICT"] = "CONFLICT"
    base_project_id: str
    ours_project_id: str
    theirs_project_id: str
    strategy: MergeStrategy = "manual"
    applied_from_ours: List[str] = Field(default_factory=list)
    applied_from_theirs: List[str] = Field(default_factory=list)
    conflicts: List[MergeConflict] = Field(default_factory=list)
    merged_project: Optional[CanonicalProject] = None
    warnings: List[str] = Field(default_factory=list)


def _dump_sig(value: Any) -> str:
    if hasattr(value, "model_dump"):
        payload = value.model_dump(mode="json", by_alias=True)
    else:
        payload = value
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _range_sig(clip: ClipItem, attr: str) -> str:
    start_ns, end_ns = getattr(clip, attr).to_ns()
    return f"{start_ns}:{end_ns}"


def _media_uri(project: CanonicalProject, clip: ClipItem) -> str:
    asset = project.asset_for_representation(clip.media_representation_id or "")
    return unquote(asset.uri) if asset else ""


def _map_from_base(
    base: CanonicalProject, branch: CanonicalProject
) -> tuple[Dict[str, Optional[ClipItem]], List[ClipItem]]:
    mapping: Dict[str, Optional[ClipItem]] = {}
    added: List[ClipItem] = []
    for base_clip, branch_clip in _identity_matched_clip_pairs(base, branch):
        if base_clip is not None:
            mapping[base_clip.clip_id] = branch_clip
        elif branch_clip is not None:
            added.append(branch_clip)
    return mapping, added


def _ensure_media(
    assets: Dict[str, MediaAsset],
    reps: Dict[str, MediaRepresentation],
    source_project: CanonicalProject,
    clip: ClipItem,
) -> Optional[str]:
    rep_id = clip.media_representation_id
    if not rep_id:
        return None
    if rep_id in reps:
        return rep_id
    src_rep = source_project.representation_by_id().get(rep_id)
    if src_rep is None:
        return rep_id
    src_asset = source_project.media_by_id().get(src_rep.asset_id)
    if src_asset is not None and src_asset.asset_id not in assets:
        assets[src_asset.asset_id] = src_asset
    reps[src_rep.representation_id] = src_rep
    return src_rep.representation_id


class ThreeWayMerger:
    """Three-way merger for ``CanonicalProject`` timelines."""

    def merge(
        self,
        base: CanonicalProject,
        ours: CanonicalProject,
        theirs: CanonicalProject,
        *,
        strategy: MergeStrategy = "manual",
    ) -> MergeResult:
        if strategy not in ("manual", "prefer_ours", "prefer_theirs"):
            raise ValueError(f"unsupported merge strategy: {strategy}")

        ours_map, ours_added = _map_from_base(base, ours)
        theirs_map, theirs_added = _map_from_base(base, theirs)

        conflicts: List[MergeConflict] = []
        applied_ours: List[str] = []
        applied_theirs: List[str] = []
        warnings: List[str] = []

        merged_assets: Dict[str, MediaAsset] = {a.asset_id: a for a in ours.media_assets}
        merged_reps: Dict[str, MediaRepresentation] = {
            r.representation_id: r for r in ours.media_representations
        }

        def _resolve_conflict(
            object_id: str,
            field: str,
            base_val: Optional[str],
            ours_val: Optional[str],
            theirs_val: Optional[str],
            message: str,
        ) -> Literal["UNRESOLVED", "OURS", "THEIRS"]:
            if strategy == "prefer_ours":
                resolution: Literal["UNRESOLVED", "OURS", "THEIRS"] = "OURS"
            elif strategy == "prefer_theirs":
                resolution = "THEIRS"
            else:
                resolution = "UNRESOLVED"
            conflicts.append(
                MergeConflict(
                    object_id=object_id,
                    field=field,
                    base_value=base_val,
                    ours_value=ours_val,
                    theirs_value=theirs_val,
                    resolution=resolution,
                    message=message,
                )
            )
            return resolution

        def _clip_changed(ref: ClipItem, branch: ClipItem, ref_proj: CanonicalProject, br_proj: CanonicalProject) -> bool:
            return (
                _range_sig(ref, "source_range") != _range_sig(branch, "source_range")
                or _range_sig(ref, "record_range") != _range_sig(branch, "record_range")
                or _dump_sig(ref.speed) != _dump_sig(branch.speed)
                or _dump_sig(ref.transform) != _dump_sig(branch.transform)
                or _dump_sig(ref.crop) != _dump_sig(branch.crop)
                or _dump_sig(ref.audio) != _dump_sig(branch.audio)
                or _dump_sig(ref.color) != _dump_sig(branch.color)
                or _media_uri(ref_proj, ref) != _media_uri(br_proj, branch)
                or ref.name != branch.name
            )

        base_timeline = base.primary_timeline
        merged_tracks: List[Track] = []
        for track in base_timeline.tracks if base_timeline else []:
            merged_items = []
            for item in track.items:
                if not isinstance(item, ClipItem):
                    merged_items.append(item)
                    continue
                b_clip = item
                o_clip = ours_map.get(b_clip.clip_id)
                t_clip = theirs_map.get(b_clip.clip_id)

                # Both deleted
                if o_clip is None and t_clip is None:
                    applied_ours.append(f"clip_deleted:{b_clip.clip_id}")
                    continue
                # Deleted in ours only
                if o_clip is None and t_clip is not None:
                    if not _clip_changed(b_clip, t_clip, base, theirs):
                        applied_ours.append(f"clip_deleted:{b_clip.clip_id}")
                        continue
                    choice = _resolve_conflict(
                        b_clip.clip_id,
                        "lifecycle",
                        "present",
                        "deleted",
                        "modified",
                        f"clip {b_clip.clip_id} was deleted locally but modified in readback",
                    )
                    if choice == "THEIRS":
                        rep_id = _ensure_media(merged_assets, merged_reps, theirs, t_clip)
                        merged_items.append(t_clip.model_copy(update={"media_representation_id": rep_id}))
                        applied_theirs.append(f"clip_kept:{b_clip.clip_id}")
                    continue
                # Deleted in theirs only
                if t_clip is None and o_clip is not None:
                    if not _clip_changed(b_clip, o_clip, base, ours):
                        applied_theirs.append(f"clip_deleted:{b_clip.clip_id}")
                        continue
                    choice = _resolve_conflict(
                        b_clip.clip_id,
                        "lifecycle",
                        "present",
                        "modified",
                        "deleted",
                        f"clip {b_clip.clip_id} was modified locally but deleted in readback",
                    )
                    if choice == "OURS":
                        merged_items.append(o_clip)
                        applied_ours.append(f"clip_kept:{b_clip.clip_id}")
                    continue

                assert o_clip is not None and t_clip is not None
                updates: Dict[str, Any] = {}
                # Range fields compared in nanoseconds to handle differing timebases cleanly
                for range_field in ("source_range", "record_range"):
                    b_sig = _range_sig(b_clip, range_field)
                    o_sig = _range_sig(o_clip, range_field)
                    t_sig = _range_sig(t_clip, range_field)
                    if o_sig == t_sig:
                        updates[range_field] = getattr(o_clip, range_field)
                    elif o_sig == b_sig:
                        updates[range_field] = getattr(t_clip, range_field)
                        applied_theirs.append(f"{range_field}:{b_clip.clip_id}")
                    elif t_sig == b_sig:
                        updates[range_field] = getattr(o_clip, range_field)
                        applied_ours.append(f"{range_field}:{b_clip.clip_id}")
                    else:
                        choice = _resolve_conflict(
                            b_clip.clip_id,
                            range_field,
                            b_sig,
                            o_sig,
                            t_sig,
                            f"both sides modified {range_field} on clip {b_clip.clip_id}",
                        )
                        if choice == "THEIRS":
                            updates[range_field] = getattr(t_clip, range_field)
                        else:
                            updates[range_field] = getattr(o_clip, range_field)

                # Value/model fields
                for field_name in ("name", "speed", "transform", "crop", "audio", "color"):
                    b_val = getattr(b_clip, field_name)
                    o_val = getattr(o_clip, field_name)
                    t_val = getattr(t_clip, field_name)
                    b_sig, o_sig, t_sig = _dump_sig(b_val), _dump_sig(o_val), _dump_sig(t_val)
                    if o_sig == t_sig:
                        updates[field_name] = o_val
                    elif o_sig == b_sig:
                        updates[field_name] = t_val
                        applied_theirs.append(f"{field_name}:{b_clip.clip_id}")
                    elif t_sig == b_sig:
                        updates[field_name] = o_val
                        applied_ours.append(f"{field_name}:{b_clip.clip_id}")
                    else:
                        choice = _resolve_conflict(
                            b_clip.clip_id,
                            field_name,
                            b_sig,
                            o_sig,
                            t_sig,
                            f"both sides modified {field_name} on clip {b_clip.clip_id}",
                        )
                        updates[field_name] = t_val if choice == "THEIRS" else o_val

                # Media binding
                b_uri = _media_uri(base, b_clip)
                o_uri = _media_uri(ours, o_clip)
                t_uri = _media_uri(theirs, t_clip)
                if o_uri == t_uri:
                    updates["media_representation_id"] = o_clip.media_representation_id
                elif o_uri == b_uri:
                    updates["media_representation_id"] = _ensure_media(
                        merged_assets, merged_reps, theirs, t_clip
                    )
                    applied_theirs.append(f"media:{b_clip.clip_id}")
                elif t_uri == b_uri:
                    updates["media_representation_id"] = o_clip.media_representation_id
                    applied_ours.append(f"media:{b_clip.clip_id}")
                else:
                    choice = _resolve_conflict(
                        b_clip.clip_id,
                        "media",
                        b_uri,
                        o_uri,
                        t_uri,
                        f"both sides changed media on clip {b_clip.clip_id}",
                    )
                    if choice == "THEIRS":
                        updates["media_representation_id"] = _ensure_media(
                            merged_assets, merged_reps, theirs, t_clip
                        )
                    else:
                        updates["media_representation_id"] = o_clip.media_representation_id

                merged_items.append(o_clip.model_copy(update=updates))
            merged_tracks.append(track.model_copy(update={"items": merged_items}))

        # Append clips added in ours or theirs onto the primary video track (or a new track).
        if ours_added or theirs_added:
            if not merged_tracks:
                merged_tracks.append(Track(track_id="track_1", name="V1", kind="video"))
            target_items = list(merged_tracks[0].items)
            existing_ids = {item.clip_id for item in target_items if isinstance(item, ClipItem)}
            for clip in ours_added:
                if clip.clip_id not in existing_ids:
                    _ensure_media(merged_assets, merged_reps, ours, clip)
                    target_items.append(clip)
                    existing_ids.add(clip.clip_id)
                    applied_ours.append(f"clip_added:{clip.clip_id}")
            for clip in theirs_added:
                if clip.clip_id not in existing_ids:
                    rep_id = _ensure_media(merged_assets, merged_reps, theirs, clip)
                    target_items.append(clip.model_copy(update={"media_representation_id": rep_id}))
                    existing_ids.add(clip.clip_id)
                    applied_theirs.append(f"clip_added:{clip.clip_id}")
            merged_tracks[0] = merged_tracks[0].model_copy(update={"items": target_items})

        # Spatial trajectories merge
        b_spatial = _dump_sig(base.spatial_trajectories)
        o_spatial = _dump_sig(ours.spatial_trajectories)
        t_spatial = _dump_sig(theirs.spatial_trajectories)
        merged_spatial = ours.spatial_trajectories
        if o_spatial != t_spatial:
            if o_spatial == b_spatial:
                merged_spatial = theirs.spatial_trajectories
                applied_theirs.append("spatial_trajectories")
            elif t_spatial == b_spatial:
                merged_spatial = ours.spatial_trajectories
                applied_ours.append("spatial_trajectories")
            else:
                choice = _resolve_conflict(
                    base.project_id,
                    "spatial_trajectories",
                    f"{len(base.spatial_trajectories)} trajectories",
                    f"{len(ours.spatial_trajectories)} trajectories",
                    f"{len(theirs.spatial_trajectories)} trajectories",
                    "both sides modified spatial trajectories",
                )
                merged_spatial = (
                    theirs.spatial_trajectories if choice == "THEIRS" else ours.spatial_trajectories
                )

        has_unresolved = any(conflict.resolution == "UNRESOLVED" for conflict in conflicts)
        if has_unresolved:
            warnings.append(
                f"{len(conflicts)} merge conflict(s) require manual resolution or an explicit strategy"
            )
            return MergeResult(
                status="CONFLICT",
                base_project_id=base.project_id,
                ours_project_id=ours.project_id,
                theirs_project_id=theirs.project_id,
                strategy=strategy,
                applied_from_ours=applied_ours,
                applied_from_theirs=applied_theirs,
                conflicts=conflicts,
                merged_project=None,
                warnings=warnings,
            )

        merged_timelines = list(ours.timelines)
        if base_timeline is not None:
            merged_timelines[0] = base_timeline.model_copy(update={"tracks": merged_tracks})
        merged_project = ours.model_copy(
            update={
                "timelines": merged_timelines,
                "media_assets": list(merged_assets.values()),
                "media_representations": list(merged_reps.values()),
                "spatial_trajectories": merged_spatial,
            }
        )
        return MergeResult(
            status="MERGED",
            base_project_id=base.project_id,
            ours_project_id=ours.project_id,
            theirs_project_id=theirs.project_id,
            strategy=strategy,
            applied_from_ours=applied_ours,
            applied_from_theirs=applied_theirs,
            conflicts=conflicts,
            merged_project=merged_project,
            warnings=warnings,
        )
