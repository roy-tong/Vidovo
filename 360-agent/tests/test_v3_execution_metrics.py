from __future__ import annotations

from datetime import datetime, timedelta, timezone

from agent360.creative import ClipInstance, TakeRevision
from agent360.eval_v2.metrics import TaskExecutionRecord, summarize_task_experience
from agent360.execution_trace import build_take_execution_trace
from agent360.v2.contracts import CandidateShotV2, TimeRangeV2
from agent360.v2.recipes import QuaternionKeyframe, QuaternionTrajectory, ViewpointRecipe


def _take() -> TakeRevision:
    viewpoint = ViewpointRecipe(recipe_id="vp1", viewpoint_type="subject_view", hfov_deg=80.0)
    motion = QuaternionTrajectory(
        motion_id="m1", motion_type="follow", keyframes=[QuaternionKeyframe(media_time_ns=0)]
    )
    candidate = CandidateShotV2(
        shot_id="s1",
        asset_id="a1",
        projection_ref="p1",
        engine="SPATIAL",
        event_id="e1",
        source_range=TimeRangeV2(start_ns=0, end_ns=4_000_000_000),
        edit_span=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
        event_value=85.0,
        shot_quality=88.0,
        framing_recipe_ref="vp1",
        motion_recipe_ref="m1",
        framing_recipe=viewpoint,
        motion_recipe=motion,
    )
    return TakeRevision(
        take_id="take_s1",
        intent_id="intent_e1",
        revision=1,
        candidate=candidate,
        source_sha256="source-sha",
        render_recipe_sha256="recipe-sha",
        output_sha256="output-sha",
        created_at="2026-12-18T00:00:00+00:00",
    )


def _render_record(take: TakeRevision) -> dict:
    return {
        "shot_id": "s1",
        "source_range_ns": [0, 2_000_000_000],
        "source_sha256": "source-sha",
        "render_recipe_sha256": "recipe-sha",
        "framing_recipe": take.candidate.framing_recipe.model_dump(mode="json", by_alias=True),
        "motion_recipe": take.candidate.motion_recipe.model_dump(mode="json", by_alias=True),
        "output_sha256": "output-sha",
    }


def test_take_execution_trace_proves_plan_render_pixel_chain() -> None:
    take = _take()
    clip = ClipInstance(
        clip_id="clip1",
        revision=1,
        take_id="take_s1",
        pinned_take_revision=1,
        timeline_range=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
        edit_trim=TimeRangeV2(start_ns=0, end_ns=2_000_000_000),
    )
    trace = build_take_execution_trace(
        take=take, clip=clip, render_record=_render_record(take), pixel_verification={"verdict": "PASS"}
    )
    assert trace["verdict"] == "PASS"
    assert all(check["status"] == "PASS" for check in trace["checks"])
    assert trace["causal_chain"][0] == "intent:intent_e1"


def test_take_execution_trace_detects_mismatch_and_missing_evidence() -> None:
    take = _take()
    record = _render_record(take)
    record["motion_recipe"] = record["motion_recipe"] | {"motion_id": "different-motion"}
    mismatch = build_take_execution_trace(
        take=take, clip=None, render_record=record, pixel_verification={"verdict": "PASS"}
    )
    assert mismatch["verdict"] == "FAIL"
    assert next(check for check in mismatch["checks"] if check["name"] == "motion_decision")["status"] == "FAIL"

    missing = build_take_execution_trace(take=take, clip=None, render_record=_render_record(take), pixel_verification=None)
    assert missing["verdict"] == "UNPROVEN"
    assert next(check for check in missing["checks"] if check["name"] == "clip_take_pin")["status"] == "UNPROVEN"


def test_task_experience_metrics_use_observed_times_costs_and_confidence_interval() -> None:
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    records = [
        TaskExecutionRecord(
            task_id="discover-1",
            path="discover",
            submitted_at=start,
            first_usable_at=start + timedelta(seconds=12),
            accepted_at=start + timedelta(seconds=50),
            accepted=True,
            human_minutes=1.5,
            model_calls=2,
            model_cost_usd=0.04,
            rerender_count=1,
        ),
        TaskExecutionRecord(
            task_id="story-1",
            path="story",
            submitted_at=start,
            first_usable_at=start + timedelta(seconds=30),
            accepted=False,
            human_minutes=4.0,
            model_calls=3,
            rerender_count=2,
            revision_count=1,
        ),
    ]
    summary = summarize_task_experience(records)
    assert summary["time_to_first_usable_shot_s"] == {"mean": 21.0, "sample_count": 2}
    assert summary["time_to_accepted_output_s"] == {"mean": 50.0, "sample_count": 1}
    assert summary["acceptance_rate"] == 0.5
    assert summary["acceptance_rate_wilson95"][0] < 0.5 < summary["acceptance_rate_wilson95"][1]
    assert summary["human_minutes"] == {"mean": 2.75, "sample_count": 2}
    assert summary["model_cost_status"] == "PARTIAL"
    assert summary["model_cost_usd_total"] == 0.04
    assert summary["critical_failure_count"] == 0

    assert summarize_task_experience([])["status"] == "UNCHECKED"
