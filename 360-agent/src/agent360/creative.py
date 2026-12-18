from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from agent360.spatial.planning import ShotIntent
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
from agent360.v2.recipes import QuaternionTrajectory, TransformTrajectory


class CreativeConflictError(ValueError):
    pass


class CreativeLockError(ValueError):
    pass


class CreativeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class TakeRevision(CreativeModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False, frozen=True)

    take_id: str
    intent_id: str
    revision: int = Field(ge=1)
    parent_revision: Optional[int] = Field(default=None, ge=1)
    candidate: CandidateShotV2
    source_sha256: Optional[str] = None
    render_recipe_sha256: Optional[str] = None
    evidence_refs: list[str] = Field(default_factory=list)
    constraint_status: Literal["UNCHECKED", "SATISFIED", "UNSATISFIED", "BLOCKED", "UNKNOWN"] = "UNCHECKED"
    preview_path: Optional[str] = None
    output_path: Optional[str] = None
    output_sha256: Optional[str] = None
    created_at: str


class ClipInstance(CreativeModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False, frozen=True)

    clip_id: str
    revision: int = Field(ge=1)
    take_id: str
    pinned_take_revision: int = Field(ge=1)
    timeline_range: TimeRangeV2
    edit_trim: TimeRangeV2
    speed: float = Field(default=1.0, gt=0.0)
    audio: dict[str, Any] = Field(default_factory=dict)
    transition: dict[str, Any] = Field(default_factory=lambda: {"type": "cut"})


class CreativeLock(CreativeModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False, frozen=True)

    target_type: Literal["intent", "take", "clip", "shot", "timeline"]
    target_id: str
    revision: Optional[int] = Field(default=None, ge=1)
    fields: list[str] = Field(default_factory=lambda: ["*"])
    owner: str
    reason: str = ""
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ShotPatch(CreativeModel):
    target_type: Literal["take", "clip"]
    target_id: str
    base_revision: int = Field(ge=1)
    change: dict[str, Any]
    preserve: list[str] = Field(default_factory=list)
    lock_policy: Literal["respect"] = "respect"
    dry_run: bool = False


class CreativeProject(CreativeModel):
    schema_: Literal["vidovo.task-revision/1"] = Field(default="vidovo.task-revision/1", alias="schema")
    state_kind: Literal["creative_project"] = "creative_project"
    revision: int = 0
    intents: dict[str, ShotIntent] = Field(default_factory=dict)
    takes: dict[str, list[TakeRevision]] = Field(default_factory=dict)
    clips: dict[str, ClipInstance] = Field(default_factory=dict)
    timeline: list[str] = Field(default_factory=list)
    locks: list[CreativeLock] = Field(default_factory=list)
    selected_takes: dict[str, str] = Field(default_factory=dict)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dump(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", by_alias=True)
    return value


def _changed_fields(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    keys = set(before) | set(after)
    return {
        key: {"before": before.get(key), "after": after.get(key)}
        for key in sorted(keys)
        if before.get(key) != after.get(key)
    }


class CreativeProjectStore:
    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.path = self.workspace / "creative_project.json"

    def load(self) -> CreativeProject:
        if not self.path.is_file():
            return CreativeProject()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise CreativeConflictError("creative project is unreadable") from error
        return CreativeProject.model_validate(payload)

    def _save(self, project: CreativeProject) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        payload = project.model_copy(update={"revision": project.revision + 1})
        temp = self.path.with_suffix(".json.tmp")
        with temp.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, self.path)

    def register_intent(self, intent: ShotIntent) -> ShotIntent:
        if not intent.intent_id:
            raise ValueError("ShotIntent.intent_id is required for creative projects")
        project = self.load()
        existing = project.intents.get(intent.intent_id)
        if existing is not None:
            if existing != intent:
                raise CreativeConflictError(f"intent {intent.intent_id!r} already exists with different content")
            return existing
        project.intents[intent.intent_id] = intent
        self._save(project)
        return intent

    def add_take(
        self,
        *,
        intent_id: str,
        candidate: CandidateShotV2,
        take_id: Optional[str] = None,
        base_revision: Optional[int] = None,
        source_sha256: Optional[str] = None,
        evidence_refs: Optional[list[str]] = None,
    ) -> TakeRevision:
        project = self.load()
        if intent_id not in project.intents:
            raise CreativeConflictError(f"unknown intent_id: {intent_id!r}")
        resolved_id = take_id or f"take_{candidate.shot_id}"
        revisions = list(project.takes.get(resolved_id) or [])
        latest = revisions[-1] if revisions else None
        if latest is not None and latest.intent_id != intent_id:
            raise CreativeConflictError(f"take {resolved_id!r} belongs to another intent")
        if base_revision is not None and (latest is None or latest.revision != base_revision):
            actual = latest.revision if latest else None
            raise CreativeConflictError(f"stale take base_revision: expected {base_revision}, current {actual}")
        take = TakeRevision(
            take_id=resolved_id,
            intent_id=intent_id,
            revision=(latest.revision + 1) if latest else 1,
            parent_revision=latest.revision if latest else None,
            candidate=candidate,
            source_sha256=source_sha256,
            evidence_refs=list(evidence_refs or candidate.quality_evidence_refs),
            created_at=_now(),
        )
        revisions.append(take)
        project.takes[resolved_id] = revisions
        project.selected_takes[intent_id] = f"{resolved_id}@{take.revision}"
        self._save(project)
        return take

    def get_take(self, take_id: str, revision: Optional[int] = None) -> TakeRevision:
        revisions = self.load().takes.get(take_id) or []
        if not revisions:
            raise CreativeConflictError(f"unknown take_id: {take_id!r}")
        if revision is None:
            return revisions[-1]
        take = next((item for item in revisions if item.revision == revision), None)
        if take is None:
            raise CreativeConflictError(f"unknown take revision: {take_id}@{revision}")
        return take

    def select_take(self, *, intent_id: str, take_id: str, revision: int) -> dict[str, Any]:
        project = self.load()
        take = self.get_take(take_id, revision)
        if take.intent_id != intent_id:
            raise CreativeConflictError("selected take does not belong to the requested intent")
        project.selected_takes[intent_id] = f"{take_id}@{revision}"
        self._save(project)
        return {"intent_id": intent_id, "take_id": take_id, "pinned_revision": revision}

    def add_clip(
        self,
        *,
        clip_id: str,
        take_id: str,
        timeline_range: TimeRangeV2,
        edit_trim: Optional[TimeRangeV2] = None,
        take_revision: Optional[int] = None,
        speed: float = 1.0,
        audio: Optional[dict[str, Any]] = None,
        transition: Optional[dict[str, Any]] = None,
    ) -> ClipInstance:
        project = self.load()
        if clip_id in project.clips:
            raise CreativeConflictError(f"clip_id already exists: {clip_id!r}")
        take = self.get_take(take_id, take_revision)
        candidate_range = take.candidate.edit_span or take.candidate.source_range
        clip = ClipInstance(
            clip_id=clip_id,
            revision=1,
            take_id=take_id,
            pinned_take_revision=take.revision,
            timeline_range=timeline_range,
            edit_trim=edit_trim or candidate_range,
            speed=speed,
            audio=audio or {},
            transition=transition or {"type": "cut"},
        )
        project.clips[clip_id] = clip
        project.timeline.append(clip_id)
        self._save(project)
        return clip

    def lock(self, lock: CreativeLock) -> CreativeLock:
        project = self.load()
        if any(item.target_type == lock.target_type and item.target_id == lock.target_id for item in project.locks):
            raise CreativeConflictError(f"target is already locked: {lock.target_type}:{lock.target_id}")
        project.locks.append(lock)
        self._save(project)
        return lock

    def unlock(self, *, target_type: str, target_id: str) -> bool:
        project = self.load()
        remaining = [item for item in project.locks if (item.target_type, item.target_id) != (target_type, target_id)]
        changed = len(remaining) != len(project.locks)
        if changed:
            project.locks = remaining
            self._save(project)
        return changed

    def _check_locks(
        self,
        project: CreativeProject,
        *,
        target_type: str,
        target_id: str,
        fields: set[str],
        revision: int,
    ) -> None:
        for lock in project.locks:
            if lock.target_type == "timeline":
                raise CreativeLockError(f"timeline lock blocks {target_type}:{target_id}; owner={lock.owner}")
            if lock.target_type == target_type and lock.target_id == target_id:
                if lock.revision is not None and lock.revision != revision:
                    continue
                if "*" in lock.fields or fields.intersection(lock.fields):
                    raise CreativeLockError(
                        f"creative lock blocks {target_type}:{target_id} fields {sorted(fields)}; owner={lock.owner}"
                    )

    def assert_shot_mutable(self, shot_id: str, fields: Optional[set[str]] = None) -> None:
        project = self.load()
        requested = fields or {"*"}
        for lock in project.locks:
            if lock.target_type == "timeline":
                raise CreativeLockError(f"timeline lock blocks shot {shot_id}; owner={lock.owner}")
            if lock.target_type == "shot" and lock.target_id == shot_id:
                if "*" in lock.fields or requested.intersection(lock.fields) or "*" in requested:
                    raise CreativeLockError(f"creative lock blocks shot:{shot_id}; owner={lock.owner}")
            if lock.target_type == "take":
                take = self.get_take(lock.target_id, lock.revision)
                if take.candidate.shot_id == shot_id and ("*" in lock.fields or requested.intersection(lock.fields) or "*" in requested):
                    raise CreativeLockError(f"creative lock blocks shot:{shot_id} through {lock.target_id}; owner={lock.owner}")

    def apply_patch(self, patch: ShotPatch) -> dict[str, Any]:
        if patch.target_type == "take":
            return self._apply_take_patch(patch)
        return self._apply_clip_patch(patch)

    def _apply_take_patch(self, patch: ShotPatch) -> dict[str, Any]:
        project = self.load()
        revisions = list(project.takes.get(patch.target_id) or [])
        latest = revisions[-1] if revisions else None
        if latest is None:
            raise CreativeConflictError(f"unknown take_id: {patch.target_id!r}")
        if latest.revision != patch.base_revision:
            raise CreativeConflictError(
                f"stale take base_revision: expected {patch.base_revision}, current {latest.revision}"
            )
        forbidden = {"shot_id", "asset_id", "source_path", "projection_ref", "engine", "event_id"}
        if forbidden.intersection(patch.change):
            raise CreativeConflictError(f"identity changes require a new Take: {sorted(forbidden.intersection(patch.change))}")
        before = latest.candidate.model_dump(mode="json", by_alias=True)
        after = CandidateShotV2.model_validate({**before, **patch.change})
        after_dump = after.model_dump(mode="json", by_alias=True)
        for field in patch.preserve:
            if before.get(field) != after_dump.get(field):
                raise CreativeConflictError(f"preserved field would change: {field}")
        self._check_locks(
            project,
            target_type="take",
            target_id=patch.target_id,
            fields=set(patch.change),
            revision=latest.revision,
        )
        diff = _changed_fields(before, after_dump)
        impacted = [
            clip.clip_id
            for clip in project.clips.values()
            if clip.take_id == patch.target_id and clip.pinned_take_revision == latest.revision
        ]
        result: dict[str, Any] = {
            "status": "DRY_RUN" if patch.dry_run else "APPLIED",
            "target_id": patch.target_id,
            "base_revision": latest.revision,
            "diff": diff,
            "impacted_clip_ids": impacted,
            "non_target_clip_ids_unchanged": True,
        }
        if patch.dry_run:
            result["candidate"] = after_dump
            return result
        take = TakeRevision(
            take_id=latest.take_id,
            intent_id=latest.intent_id,
            revision=latest.revision + 1,
            parent_revision=latest.revision,
            candidate=after,
            source_sha256=latest.source_sha256,
            render_recipe_sha256=latest.render_recipe_sha256,
            evidence_refs=list(latest.evidence_refs),
            constraint_status="UNCHECKED",
            created_at=_now(),
        )
        revisions.append(take)
        project.takes[patch.target_id] = revisions
        project.selected_takes[take.intent_id] = f"{take.take_id}@{take.revision}"
        self._save(project)
        result["take"] = take.model_dump(mode="json", by_alias=True)
        return result

    def _apply_clip_patch(self, patch: ShotPatch) -> dict[str, Any]:
        project = self.load()
        clip = project.clips.get(patch.target_id)
        if clip is None:
            raise CreativeConflictError(f"unknown clip_id: {patch.target_id!r}")
        if clip.revision != patch.base_revision:
            raise CreativeConflictError(
                f"stale clip base_revision: expected {patch.base_revision}, current {clip.revision}"
            )
        allowed = {"pinned_take_revision", "timeline_range", "edit_trim", "speed", "audio", "transition"}
        unknown = set(patch.change) - allowed
        if unknown:
            raise CreativeConflictError(f"unsupported clip changes: {sorted(unknown)}")
        before = clip.model_dump(mode="json", by_alias=True)
        updated = ClipInstance.model_validate({**before, **patch.change, "revision": clip.revision + 1})
        if updated.pinned_take_revision != clip.pinned_take_revision:
            take = self.get_take(clip.take_id, updated.pinned_take_revision)
            if take.take_id != clip.take_id:
                raise CreativeConflictError("clip cannot switch to another Take")
        after = updated.model_dump(mode="json", by_alias=True)
        for field in patch.preserve:
            if before.get(field) != after.get(field):
                raise CreativeConflictError(f"preserved field would change: {field}")
        self._check_locks(
            project,
            target_type="clip",
            target_id=clip.clip_id,
            fields=set(patch.change),
            revision=clip.revision,
        )
        result: dict[str, Any] = {
            "status": "DRY_RUN" if patch.dry_run else "APPLIED",
            "target_id": clip.clip_id,
            "base_revision": clip.revision,
            "diff": _changed_fields(before, after),
            "impacted_clip_ids": [clip.clip_id],
            "non_target_clip_ids_unchanged": True,
        }
        if patch.dry_run:
            result["clip"] = after
            return result
        project.clips[clip.clip_id] = updated
        self._save(project)
        result["clip"] = after
        return result

    def ensure_candidate(self, candidate: CandidateShotV2) -> TakeRevision:
        intent_id = f"intent_{candidate.event_id}"
        project = self.load()
        if intent_id not in project.intents:
            motion = candidate.motion_recipe
            action = "Follow"
            if isinstance(motion, QuaternionTrajectory):
                action = {
                    "static": "Static",
                    "pan_tilt": "Pan",
                    "zoom": "Zoom",
                    "reveal": "Reveal",
                }.get(motion.motion_type, "Follow")
            elif isinstance(motion, TransformTrajectory):
                action = {
                    "PRESERVE": "Static",
                    "STATIC_CROP": "Static",
                    "CROP_PAN": "Pan",
                    "DIGITAL_PUSH_IN": "Zoom",
                    "DIGITAL_PULL_OUT": "Zoom",
                }.get(motion.motion_type, "Follow")
            self.register_intent(
                ShotIntent(
                    intent_id=intent_id,
                    event_id=candidate.event_id,
                    target_subject=(candidate.subject_ids or ["scene_anchor"])[0],
                    narrative_intent=(candidate.shot_roles or ["highlight"])[0].lower(),
                    expression_goal=candidate.event_id,
                    camera_action=action,
                )
            )
        take_id = f"take_{candidate.shot_id}"
        try:
            latest = self.get_take(take_id)
        except CreativeConflictError:
            return self.add_take(intent_id=intent_id, candidate=candidate, take_id=take_id)
        if latest.candidate == candidate:
            return latest
        self.assert_shot_mutable(candidate.shot_id)
        return self.add_take(
            intent_id=intent_id,
            candidate=candidate,
            take_id=take_id,
            base_revision=latest.revision,
        )
