from __future__ import annotations

from pathlib import Path

import pytest

from agent360.cinematography.candidate_selector import evaluate_and_rank_proposals
from agent360.cinematography.multi_angle import plan_multi_expression_proposals
from agent360.multi_angle_runtime import build_multi_angle_option_report
from agent360.revision_engine import (
    RevisionEvidenceError,
    apply_semantic_revision,
    parse_revision_instruction,
)
from agent360.task_versions import TaskVersionStore
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe


def _shot() -> CandidateShotV2:
    viewpoint = ViewpointRecipe(recipe_id="vp1", viewpoint_type="subject_view", yaw_deg=10.0, hfov_deg=80.0)
    motion = QuaternionTrajectory(
        motion_id="m1", motion_type="follow", keyframes=[QuaternionKeyframe(media_time_ns=0)]
    )
    return CandidateShotV2(
        shot_id="s1",
        asset_id="a1",
        projection_ref="p1",
        engine="SPATIAL",
        event_id="e1",
        source_range=TimeRangeV2(start_ns=0, end_ns=4_000_000_000),
        event_value=85.0,
        shot_quality=88.0,
        framing_recipe_ref="vp1",
        motion_recipe_ref="m1",
        framing_recipe=viewpoint,
        motion_recipe=motion,
    )


def test_multi_angle_without_direction_evidence_returns_safe_candidates_and_reasons() -> None:
    report = build_multi_angle_option_report(
        event_id="e1", source_range_ns=(0, 4_000_000_000), base_yaw_deg=20.0, base_pitch_deg=3.0
    )

    assert [item["angle_key"] for item in report["options"]] == ["rider_follow", "third_person_env"]
    assert report["options"][1]["yaw_deg"] == 20.0
    assert {item["reason"] for item in report["rejected_options"]} == {
        "road_direction_evidence_missing",
        "reveal_destination_evidence_missing",
    }


def test_multi_angle_observed_directions_control_road_and_reveal() -> None:
    report = build_multi_angle_option_report(
        event_id="e1",
        source_range_ns=(0, 4_000_000_000),
        base_yaw_deg=20.0,
        base_pitch_deg=3.0,
        spatial_evidence={
            "road": {"yaw_deg": -135.0, "pitch_deg": -2.0, "evidence_refs": ["road_obs"]},
            "environment": {"yaw_deg": 45.0, "evidence_refs": ["env_obs"]},
            "reveal": {"end_yaw_deg": 110.0, "end_pitch_deg": 8.0, "evidence_refs": ["reveal_obs"]},
        },
    )

    assert len(report["options"]) == 4
    by_key = {item["angle_key"]: item for item in report["options"]}
    assert by_key["road_pov"]["yaw_deg"] == -135.0
    assert by_key["road_pov"]["evidence_refs"] == ["road_obs"]
    assert by_key["road_pov"]["evidence_status"] == "OBSERVED"
    assert by_key["third_person_env"]["yaw_deg"] == 45.0
    assert by_key["dynamic_reveal"]["end_yaw_deg"] == 110.0
    assert by_key["dynamic_reveal"]["evidence_status"] == "OBSERVED"
    assert report["rejected_options"] == []


def test_multi_angle_user_parameters_without_refs_are_not_observations() -> None:
    report = build_multi_angle_option_report(
        event_id="e1", source_range_ns=(0, 4_000_000_000),
        base_yaw_deg=20.0, base_pitch_deg=3.0,
        spatial_evidence={"road": {"yaw_deg": 45.0}, "reveal": {"end_yaw_deg": 75.0}},
    )
    by_key = {item["angle_key"]: item for item in report["options"]}
    for key in ("road_pov", "dynamic_reveal"):
        assert by_key[key]["evidence_status"] == "USER_DECLARED"
        assert by_key[key]["evidence_refs"] == []


def test_expression_proposals_require_pov_reveal_evidence_and_respect_static_events() -> None:
    baseline = plan_multi_expression_proposals("e1", (0.0, 0.0, 1.0), is_static_event=True)
    assert {item.expressive_style for item in baseline} == {"environmental_expression", "action_expression"}
    assert all(item.recommended_motion == "static" for item in baseline)

    evidenced = plan_multi_expression_proposals(
        "e1",
        (0.0, 0.0, 1.0),
        secondary_direction_xyz=(-0.7, 0.0, -0.7),
        pov_direction_xyz=(0.0, 0.0, -1.0),
        reveal_direction_xyz=(1.0, 0.0, 0.0),
    )
    assert len(evidenced) == 5
    by_style = {item.expressive_style: item for item in evidenced}
    assert by_style["immersive_pov_expression"].viewpoint.yaw_deg == 180.0
    assert by_style["landscape_reveal_expression"].viewpoint.yaw_deg == 90.0


def test_follow_visibility_hard_gate_cannot_be_compensated(monkeypatch) -> None:
    proposals = plan_multi_expression_proposals("e1", (0.0, 0.0, 1.0))
    monkeypatch.setattr("agent360.cinematography.candidate_selector.subject_visibility", lambda *args, **kwargs: 0.5)

    ranked = evaluate_and_rank_proposals(
        proposals,
        0,
        4_000_000_000,
        subject_track=[{"media_time_ns": 0, "yaw_deg": 0.0, "pitch_deg": 0.0}],
    )

    action = next(item for item in ranked["ranked_proposals"] if item["expressive_style"] == "action_expression")
    assert action["eligible"] is False
    assert action["proposal_id"] in ranked["rejected_proposal_ids"]
    assert ranked["selected_proposal_id"] != action["proposal_id"]
    assert ranked["pareto_proposal_ids"]


def test_semantic_sea_revision_requires_and_consumes_spatial_evidence(tmp_path: Path) -> None:
    shot = _shot()
    plan = parse_revision_instruction("第1个镜头不要跟着我，转过去看看海")
    assert plan.environment_query == "sea"
    assert plan.requires_spatial_evidence is True
    assert plan.yaw_delta_deg is None

    with pytest.raises(RevisionEvidenceError, match="observed direction"):
        apply_semantic_revision(
            workspace=tmp_path / "missing",
            instruction="第1个镜头不要跟着我，转过去看看海",
            candidate_pool=[shot],
        )
    assert TaskVersionStore(tmp_path / "missing").current() is None

    result = apply_semantic_revision(
        workspace=tmp_path / "observed",
        instruction="第1个镜头不要跟着我，转过去看看海",
        candidate_pool=[shot],
        spatial_evidence={
            "e1": {"sea": {"yaw_deg": 120.0, "pitch_deg": 5.0, "evidence_refs": ["sea_observation"]}}
        },
    )
    assert result["revision_plan"]["yaw_delta_deg"] == 110.0
    assert result["revision_plan"]["evidence_refs"] == ["sea_observation"]
    revised = TaskVersionStore(tmp_path / "observed").current()["state"]["shots"][0]
    assert revised["framing_recipe"]["yaw_deg"] == 120.0
    assert revised["framing_recipe"]["pitch_deg"] == 5.0
