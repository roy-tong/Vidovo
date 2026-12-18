from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from agent360.creative import (
    CreativeConflictError,
    CreativeLock,
    CreativeLockError,
    CreativeProjectStore,
    ShotPatch,
)
from agent360.revision_engine import (
    RevisionConflictError,
    RevisionLockError,
    apply_semantic_revision,
)
from agent360.qa.incremental import clip_render_fingerprint, timeline_assembly_fingerprint
from agent360.spatial.planning import ShotIntent
from agent360.task_versions import TaskVersionStore
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe


def _shot(shot_id: str = "s1", event_id: str = "e1") -> CandidateShotV2:
    viewpoint = ViewpointRecipe(recipe_id=f"vp_{shot_id}", viewpoint_type="subject_view", hfov_deg=84.0)
    trajectory = QuaternionTrajectory(
        motion_id=f"motion_{shot_id}",
        motion_type="follow",
        keyframes=[QuaternionKeyframe(media_time_ns=0)],
    )
    return CandidateShotV2(
        shot_id=shot_id,
        asset_id="asset1",
        projection_ref="projection1",
        engine="SPATIAL",
        event_id=event_id,
        source_range=TimeRangeV2(start_ns=0, end_ns=5_000_000_000),
        edit_span=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
        event_value=85.0,
        shot_quality=88.0,
        subject_ids=["subject1"],
        framing_recipe_ref=viewpoint.recipe_id,
        motion_recipe_ref=trajectory.motion_id,
        framing_recipe=viewpoint,
        motion_recipe=trajectory,
    )


def _store_with_take(tmp_path: Path) -> tuple[CreativeProjectStore, CandidateShotV2]:
    store = CreativeProjectStore(tmp_path / "creative")
    shot = _shot()
    store.register_intent(
        ShotIntent(
            intent_id="intent_e1",
            event_id="e1",
            target_subject="subject1",
            expression_goal="preserve the complete action",
            required_phases=["peak"],
            camera_action="Follow",
        )
    )
    store.add_take(intent_id="intent_e1", candidate=shot, take_id="take_s1")
    return store, shot


def test_intent_take_revisions_and_restore_preserve_history(tmp_path: Path) -> None:
    store, shot = _store_with_take(tmp_path)
    first = store.get_take("take_s1")
    changed = shot.model_copy(
        update={"framing_recipe": shot.framing_recipe.model_copy(update={"hfov_deg": 68.0})}
    )
    second = store.add_take(
        intent_id="intent_e1", candidate=changed, take_id="take_s1", base_revision=1
    )

    assert second.revision == 2
    assert second.parent_revision == 1
    assert store.get_take("take_s1", 1).candidate.framing_recipe.hfov_deg == 84.0
    assert store.get_take("take_s1").candidate.framing_recipe.hfov_deg == 68.0
    with pytest.raises(ValidationError):
        first.revision = 9

    selected = store.select_take(intent_id="intent_e1", take_id="take_s1", revision=1)
    assert selected["pinned_revision"] == 1
    assert len(store.load().takes["take_s1"]) == 2


def test_clip_instances_pin_take_and_repin_independently(tmp_path: Path) -> None:
    store, _ = _store_with_take(tmp_path)
    store.add_clip(
        clip_id="clip_a",
        take_id="take_s1",
        timeline_range=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
        edit_trim=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
    )
    store.add_clip(
        clip_id="clip_b",
        take_id="take_s1",
        timeline_range=TimeRangeV2(start_ns=2_000_000_000, end_ns=4_000_000_000),
        edit_trim=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
    )
    patched = store.apply_patch(
        ShotPatch(
            target_type="take",
            target_id="take_s1",
            base_revision=1,
            change={"shot_quality": 91.0},
            preserve=["event_id", "subject_ids"],
        )
    )
    assert patched["take"]["revision"] == 2
    assert set(patched["impacted_clip_ids"]) == {"clip_a", "clip_b"}
    assert store.load().clips["clip_a"].pinned_take_revision == 1
    assert store.load().clips["clip_b"].pinned_take_revision == 1

    patch = ShotPatch(
        target_type="clip",
        target_id="clip_a",
        base_revision=1,
        change={"pinned_take_revision": 2},
        preserve=["timeline_range", "edit_trim"],
        dry_run=True,
    )
    preview = store.apply_patch(patch)
    assert preview["status"] == "DRY_RUN"
    assert store.load().clips["clip_a"].revision == 1

    committed = store.apply_patch(patch.model_copy(update={"dry_run": False}))
    assert committed["clip"]["pinned_take_revision"] == 2
    assert store.load().clips["clip_a"].revision == 2
    assert store.load().clips["clip_b"].revision == 1
    assert store.load().clips["clip_b"].pinned_take_revision == 1


def test_patch_dry_run_stale_base_preserve_and_locks_fail_closed(tmp_path: Path) -> None:
    store, _ = _store_with_take(tmp_path)
    patch = ShotPatch(
        target_type="take", target_id="take_s1", base_revision=1, change={"shot_quality": 95.0}, dry_run=True
    )
    preview = store.apply_patch(patch)
    assert preview["diff"]["shot_quality"]["after"] == 95.0
    assert store.get_take("take_s1").revision == 1

    with pytest.raises(CreativeConflictError, match="stale take base_revision"):
        store.apply_patch(patch.model_copy(update={"base_revision": 2, "dry_run": False}))
    with pytest.raises(CreativeConflictError, match="preserved field"):
        store.apply_patch(
            ShotPatch(
                target_type="take",
                target_id="take_s1",
                base_revision=1,
                change={"shot_quality": 95.0},
                preserve=["shot_quality"],
            )
        )

    store.lock(
        CreativeLock(
            target_type="take",
            target_id="take_s1",
            revision=1,
            fields=["framing_recipe"],
            owner="reviewer",
        )
    )
    framing = store.get_take("take_s1").candidate.framing_recipe.model_dump(mode="json", by_alias=True)
    with pytest.raises(CreativeLockError):
        store.apply_patch(
            ShotPatch(
                target_type="take",
                target_id="take_s1",
                base_revision=1,
                change={"framing_recipe": framing},
            )
        )


def test_revision_engine_stable_id_base_version_dry_run_and_lock(tmp_path: Path) -> None:
    workspace = tmp_path / "revision"
    shots = [_shot(), _shot("s2", "e2")]
    initial = apply_semantic_revision(
        workspace=workspace,
        instruction="第1个镜头延长1秒",
        candidate_pool=shots,
    )
    store = CreativeProjectStore(workspace)
    assert store.get_take("take_s1").revision == 1
    assert store.get_take("take_s2").revision == 1
    creative_revision = store.load().revision

    preview = apply_semantic_revision(
        workspace=workspace,
        instruction="延长2秒",
        candidate_pool=shots,
        target_shot_id="s2",
        base_version_id=initial["version_id"],
        dry_run=True,
    )
    assert preview["rework_outcome"] == "DRY_RUN"
    assert preview["target_shot_id"] == "s2"
    assert TaskVersionStore(workspace).current()["version_id"] == initial["version_id"]
    assert store.load().revision == creative_revision

    with pytest.raises(RevisionConflictError, match="stale base_version_id"):
        apply_semantic_revision(
            workspace=workspace,
            instruction="延长2秒",
            candidate_pool=shots,
            target_shot_id="s2",
            base_version_id="v999",
        )

    store.lock(CreativeLock(target_type="shot", target_id="s2", owner="founder"))
    with pytest.raises(RevisionLockError):
        apply_semantic_revision(
            workspace=workspace,
            instruction="延长2秒",
            candidate_pool=shots,
            target_shot_id="s2",
            base_version_id=initial["version_id"],
        )
    assert TaskVersionStore(workspace).current()["version_id"] == initial["version_id"]

    store.unlock(target_type="shot", target_id="s2")
    applied = apply_semantic_revision(
        workspace=workspace,
        instruction="延长2秒",
        candidate_pool=shots,
        target_shot_id="s2",
        base_version_id=initial["version_id"],
    )
    assert applied["version_id"] == "v2"
    assert store.get_take("take_s2").revision == 2
    assert store.get_take("take_s1").revision == 1


def test_global_revision_cannot_remove_locked_shot(tmp_path: Path) -> None:
    workspace = tmp_path / "revision"
    shots = [_shot(), _shot("s2", "e2")]
    apply_semantic_revision(
        workspace=workspace, instruction="第1个镜头延长1秒", candidate_pool=shots
    )
    store = CreativeProjectStore(workspace)
    store.lock(CreativeLock(target_type="shot", target_id="s1", owner="founder"))

    with pytest.raises(RevisionLockError):
        apply_semantic_revision(workspace=workspace, instruction="删掉 s1", candidate_pool=shots)
    assert TaskVersionStore(workspace).current()["version_id"] == "v1"


def test_version_branch_does_not_delete_redo_history(tmp_path: Path) -> None:
    store = TaskVersionStore(tmp_path)
    store.record_version(prompt="one", state={"shots": [{"shot_id": "s1"}]})
    store.record_version(prompt="two", state={"shots": [{"shot_id": "s2"}]})
    store.undo()
    branch = store.record_version(prompt="branch", state={"shots": [{"shot_id": "s3"}]})

    assert branch["version_id"] == "v3"
    assert branch["parent_version_id"] == "v1"
    assert len(store.list_versions()) == 3
    assert store.undo()["version_id"] == "v1"
    with pytest.raises(ValueError, match="multiple child branches"):
        store.redo()
    assert store.restore("v2")["state"]["shots"][0]["shot_id"] == "s2"


def test_clip_and_timeline_fingerprints_separate_render_from_assembly(tmp_path: Path) -> None:
    store, shot = _store_with_take(tmp_path)
    clip = store.add_clip(
        clip_id="clip_a",
        take_id="take_s1",
        timeline_range=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
        edit_trim=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
    )
    baseline_clip = clip_render_fingerprint(shot, clip)
    baseline_timeline = timeline_assembly_fingerprint([clip])

    moved = clip.model_copy(
        update={"timeline_range": TimeRangeV2(start_ns=3_000_000_000, end_ns=5_000_000_000)}
    )
    assert clip_render_fingerprint(shot, moved) == baseline_clip
    assert timeline_assembly_fingerprint([moved]) != baseline_timeline

    retimed = clip.model_copy(update={"speed": 1.25})
    assert clip_render_fingerprint(shot, retimed) != baseline_clip

    trimmed = clip.model_copy(
        update={"edit_trim": TimeRangeV2(start_ns=500_000_000, end_ns=2_000_000_000)}
    )
    assert clip_render_fingerprint(shot, trimmed) != baseline_clip

    transitioned = clip.model_copy(update={"transition": {"type": "dissolve", "duration_ns": 250_000_000}})
    assert clip_render_fingerprint(shot, transitioned) == baseline_clip
    assert timeline_assembly_fingerprint([transitioned]) != baseline_timeline


def test_legacy_candidate_migration_preserves_original_version(tmp_path: Path) -> None:
    workspace = tmp_path / "migration"
    versions = TaskVersionStore(workspace)
    legacy_state = {"shots": [_shot().model_dump(mode="json", by_alias=True)], "future_field": {"keep": True}}
    versions.record_version(prompt="legacy", state=legacy_state)
    original = versions.history_path.read_bytes()

    migrated = CreativeProjectStore(workspace).ensure_candidate(_shot())

    assert migrated.revision == 1
    assert versions.history_path.read_bytes() == original
    assert versions.current()["state"]["future_field"] == {"keep": True}


def test_failed_creative_commit_keeps_previous_manifest(tmp_path: Path, monkeypatch) -> None:
    store, shot = _store_with_take(tmp_path)
    original = store.path.read_bytes()

    def fail_replace(source, destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr("agent360.creative.os.replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        store.add_take(intent_id="intent_e1", candidate=shot, take_id="take_s1", base_revision=1)
    monkeypatch.undo()

    assert store.path.read_bytes() == original
    assert store.get_take("take_s1").revision == 1


def test_timeline_lock_blocks_regardless_of_target_revision(tmp_path: Path) -> None:
    store, _ = _store_with_take(tmp_path)
    store.lock(CreativeLock(target_type="timeline", target_id="main", revision=1, owner="founder"))
    with pytest.raises(CreativeLockError, match="timeline lock"):
        store.apply_patch(
            ShotPatch(
                target_type="take",
                target_id="take_s1",
                base_revision=1,
                change={"shot_quality": 90.0},
            )
        )
