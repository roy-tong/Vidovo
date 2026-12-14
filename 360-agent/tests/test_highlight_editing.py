from __future__ import annotations

import math

from agent360.highlight.contracts import ShotDesign
from agent360.highlight.directing import compile_camera_path
from agent360.highlight.editing import cut_overlaps, phase_for_time, plan_edit
from agent360.highlight.evaluation import score_shot_quality, shot_quality_dimensions
from agent360.highlight.viewpoints import plan_viewpoints
from highlight_test_support import make_event, make_graph, make_highlight


def _shot(event, *, scheme="best_moment", quality=0.9):
    graph = make_graph()
    viewpoint = next(
        item for item in plan_viewpoints(event, graph, top_k=6) if item.scheme == scheme
    )
    path = compile_camera_path(event, viewpoint, graph, scene_profile=event.scene_profile)
    return ShotDesign(
        shot_id=f"shot_{event.event_id}_{scheme}",
        event_id=event.event_id,
        scheme=scheme,  # type: ignore[arg-type]
        viewpoint=viewpoint,
        camera_path=path,
        quality=score_shot_quality(
            shot_quality_dimensions(
                subject_visibility=quality,
                action_legibility=quality,
                composition=quality,
                motion_naturalness=quality,
                temporal_completeness=quality,
                sampling_quality=quality,
                occlusion_distortion=quality,
                scene_style_match=quality,
            )
        ),
        status="SELECTED",
    )


def test_plan_edit_builds_opening_to_closing_with_phase_structure():
    event = make_event(start_ns=0, end_ns=8_000_000_000)
    plan = plan_edit([make_highlight(event)], [_shot(event)], [event], target_duration_ns=30_000_000_000)
    assert plan.shot_count == 1
    cut = plan.cuts[0]
    assert cut.role == "opening"
    peak = next(phase for phase in event.phases if phase.phase == "peak")
    assert cut.start_ns <= peak.start_ns
    assert peak.end_ns <= cut.end_ns
    assert cut.end_ns <= event.source_range_ns[1]
    assert cut.duration_ns == cut.end_ns - cut.start_ns
    assert math.isclose(sum(phase.ratio for phase in cut.phase_structure), 1.0, abs_tol=1e-4)
    assert plan.status in ("SHORTER_THAN_TARGET", "SATISFIED", "TRIMMED")
    assert plan.target_duration_ns == 30_000_000_000


def test_plan_edit_never_pads_a_short_reel_with_weak_material():
    event = make_event(start_ns=0, end_ns=6_000_000_000)
    plan = plan_edit([make_highlight(event)], [_shot(event)], [event], target_duration_ns=60_000_000_000)
    assert plan.status == "SHORTER_THAN_TARGET"
    assert plan.total_duration_ns < 60_000_000_000
    assert plan.notes


def test_plan_edit_trims_to_target_and_keeps_peak_inside():
    event = make_event(start_ns=0, end_ns=12_000_000_000)
    plan = plan_edit([make_highlight(event)], [_shot(event)], [event], target_duration_ns=5_000_000_000)
    assert plan.total_duration_ns <= 5_000_000_000
    assert plan.cuts
    cut = plan.cuts[0]
    peak = next(phase for phase in event.phases if phase.phase == "peak")
    assert cut.start_ns <= peak.start_ns < peak.end_ns <= cut.end_ns


def test_empty_edit_plan_is_explicit():
    plan = plan_edit([], [], [])
    assert plan.status == "EMPTY"
    assert plan.shot_count == 0
    assert plan.total_duration_ns == 0


def test_same_event_is_never_selected_twice():
    event = make_event(start_ns=0, end_ns=8_000_000_000)
    shot_a = _shot(event, scheme="best_moment")
    shot_b = _shot(event, scheme="natural")
    plan = plan_edit([make_highlight(event)], [shot_a, shot_b], [event])
    assert plan.shot_count == 1
    assert plan.cuts[0].shot_id == shot_a.shot_id


def test_multiple_events_are_ordered_and_categories_diversified():
    first = make_event(event_id="event_001", start_ns=0, end_ns=7_000_000_000, category="action")
    second = make_event(
        event_id="event_002", start_ns=10_000_000_000, end_ns=17_000_000_000, category="scenery"
    )
    plan = plan_edit(
        [make_highlight(first), make_highlight(second)],
        [_shot(first), _shot(second)],
        [first, second],
        target_duration_ns=30_000_000_000,
    )
    assert plan.shot_count == 2
    assert [cut.event_id for cut in plan.cuts] == ["event_001", "event_002"]
    assert plan.diversity_ratio == 1.0
    assert plan.cuts[0].start_ns < plan.cuts[1].start_ns


def test_phase_for_time_returns_containing_phase():
    event = make_event(start_ns=0, end_ns=8_000_000_000)
    plan = plan_edit([make_highlight(event)], [_shot(event)], [event])
    cut = plan.cuts[0]
    peak = next(phase for phase in cut.phase_structure if phase.phase == "peak")
    assert phase_for_time(cut, peak.start_ns + 1) == "peak"
    assert phase_for_time(cut, cut.end_ns - 1) == cut.phase_structure[-1].phase


def test_cut_overlap_helper_is_strict():
    event = make_event(start_ns=0, end_ns=8_000_000_000)
    plan = plan_edit([make_highlight(event)], [_shot(event)], [event])
    cut = plan.cuts[0]
    assert cut_overlaps(cut, cut)
    adjacent = cut.model_copy(
        update={
            "start_ns": cut.end_ns,
            "end_ns": cut.end_ns + 1,
            "duration_ns": 1,
        }
    )
    assert not cut_overlaps(cut, adjacent)


def test_edit_goal_modes_change_pacing_without_dropping_events():
    from agent360.highlight.taxonomy import edit_goal_duration_multiplier

    assert edit_goal_duration_multiplier("highlight_reel") == 0.90
    assert edit_goal_duration_multiplier("event_record") == 1.20
    assert edit_goal_duration_multiplier("cinematic") == 1.35
    event = make_event(start_ns=0, end_ns=10_000_000_000)
    highlights = [make_highlight(event)]
    shots = [_shot(event)]
    reel = plan_edit(highlights, shots, [event], edit_goal="highlight_reel")
    record = plan_edit(highlights, shots, [event], edit_goal="event_record")
    cinematic = plan_edit(highlights, shots, [event], edit_goal="cinematic")
    assert reel.cuts and record.cuts and cinematic.cuts
    assert cinematic.total_duration_ns >= record.total_duration_ns >= reel.total_duration_ns
