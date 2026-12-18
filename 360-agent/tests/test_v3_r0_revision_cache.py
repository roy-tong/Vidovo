from __future__ import annotations

from pathlib import Path

import pytest

from agent360.qa.incremental import IncrementalRenderDAG, RenderNodeState, shot_render_fingerprint
from agent360.revision_engine import RevisionTargetError, apply_semantic_revision
from agent360.task_versions import TaskVersionStore
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe


def _shot(source_path: Path, shot_id: str = "s1", event_id: str = "e1") -> CandidateShotV2:
    viewpoint = ViewpointRecipe(recipe_id=f"vp_{shot_id}", viewpoint_type="subject_view", hfov_deg=84.0)
    trajectory = QuaternionTrajectory(
        motion_id=f"motion_{shot_id}",
        motion_type="follow",
        keyframes=[QuaternionKeyframe(media_time_ns=0)],
    )
    return CandidateShotV2(
        shot_id=shot_id,
        asset_id="asset1",
        source_path=str(source_path),
        projection_ref="projection1",
        engine="SPATIAL",
        event_id=event_id,
        source_range=TimeRangeV2(start_ns=0, end_ns=5_000_000_000),
        edit_span=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
        event_value=85.0,
        shot_quality=88.0,
        framing_recipe_ref=viewpoint.recipe_id,
        motion_recipe_ref=trajectory.motion_id,
        framing_recipe=viewpoint,
        motion_recipe=trajectory,
    )


def test_render_fingerprint_covers_edit_span_and_source_content(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"original source")
    shot = _shot(source)
    longer = shot.model_copy(update={"edit_span": TimeRangeV2(start_ns=0, end_ns=3_000_000_000)})

    assert shot_render_fingerprint(shot) != shot_render_fingerprint(longer)

    baseline = shot_render_fingerprint(shot)
    source.write_bytes(b"replacement source at the same path")
    assert shot_render_fingerprint(shot) != baseline


def test_cache_rejects_missing_corrupt_and_legacy_unverified_outputs(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    output = tmp_path / "shot.mp4"
    source.write_bytes(b"source")
    output.write_bytes(b"rendered output")
    shot = _shot(source)
    dag = IncrementalRenderDAG()
    dag.mark_rendered(shot, str(output))

    assert dag.diff([shot]).reused_shot_ids == [shot.shot_id]

    output.unlink()
    assert dag.diff([shot]).dirty_shot_ids == [shot.shot_id]

    output.write_bytes(b"rendered output")
    output.write_bytes(b"corrupted output")
    assert dag.diff([shot]).dirty_shot_ids == [shot.shot_id]

    output.write_bytes(b"rendered output")
    legacy = RenderNodeState(
        shot_id=shot.shot_id,
        engine=shot.engine,
        recipe_fingerprint=shot_render_fingerprint(shot),
        output_path=str(output),
        status="RENDERED",
    )
    assert IncrementalRenderDAG({shot.shot_id: legacy}).diff([shot]).dirty_shot_ids == [shot.shot_id]


def test_out_of_range_revision_target_is_rejected_without_creating_version(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    shots = [_shot(source), _shot(source, "s2", "e2")]
    workspace = tmp_path / "versions"

    with pytest.raises(RevisionTargetError, match="out of range"):
        apply_semantic_revision(
            workspace=workspace,
            instruction="第3个镜头延长2秒",
            candidate_pool=shots,
        )

    assert TaskVersionStore(workspace).current() is None
    assert not (workspace / "task_versions.json").exists()


def test_local_duration_revision_renders_only_target_shot(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    shots = [_shot(source), _shot(source, "s2", "e2")]
    output_config = {"aspect_ratio": "16:9"}
    dag = IncrementalRenderDAG()
    for shot in shots:
        output = tmp_path / f"{shot.shot_id}.mp4"
        output.write_bytes(f"rendered {shot.shot_id}".encode())
        dag.mark_rendered(shot, str(output), output_config=output_config)

    result = apply_semantic_revision(
        workspace=tmp_path / "versions",
        instruction="第2个镜头延长2秒",
        candidate_pool=shots,
        prior_render_nodes=dag._prior,
        base_output_config=output_config,
    )

    assert result["dirty_shot_ids"] == ["s2"]
    assert result["reused_shot_ids"] == ["s1"]
    revised = TaskVersionStore(tmp_path / "versions").current()["state"]["shots"]
    assert revised[0] == shots[0].model_dump(mode="json", by_alias=True)
    assert revised[1]["edit_span"]["end_ns"] - revised[1]["edit_span"]["start_ns"] == 4_000_000_000
