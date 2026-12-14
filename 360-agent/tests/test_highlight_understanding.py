from __future__ import annotations

import pytest

from agent360.highlight.understanding import (
    SEAM_DOT_THRESHOLD,
    discover_events,
    interpolate_direction,
    merge_signal_windows,
    normalize_signals,
    segment_phases,
    subject_kinematics,
    subject_visibility_summary,
)
from highlight_test_support import make_graph


def test_phase_segmentation_is_ordered_disjoint_and_contains_peak():
    phases = segment_phases(0, 10_000_000_000, 5_000_000_000, category="action")
    assert phases
    assert phases[0].start_ns == 0
    assert phases[-1].end_ns == 10_000_000_000
    for left, right in zip(phases, phases[1:]):
        assert left.end_ns <= right.start_ns
    peak = next(phase for phase in phases if phase.phase == "peak")
    assert peak.start_ns <= 5_000_000_000 < peak.end_ns
    assert {phase.phase for phase in phases} <= {
        "prelude",
        "build_up",
        "peak",
        "reaction",
        "resolution",
    }


def test_short_event_collapses_to_single_peak_phase():
    phases = segment_phases(0, 300_000_000, 150_000_000)
    assert len(phases) == 1
    assert phases[0].phase == "peak"


def test_signal_normalization_clamps_ranges_and_maps_kinds():
    signals = normalize_signals(
        [
            {"candidate_id": "a", "kind": "motion", "source_range_ns": [1, 2], "signal_strength": 0.8},
            {"candidate_id": "b", "kind": "audio", "source_range_ns": [-5, 50], "signal_strength": 1.0},
            {"candidate_id": "c", "kind": "visual", "source_range_ns": [5, 5]},
        ],
        source_duration_ns=10,
    )
    assert [signal.signal_id for signal in signals] == ["a", "b"]
    assert signals[0].kind == "motion_peak"
    assert signals[1].source_range_ns == (0, 10)
    assert signals[0].source_range_ns == (1, 2)


def test_signal_windows_merge_nearby_and_split_distant():
    signals = normalize_signals(
        [
            {"kind": "motion", "source_range_ns": [0, 1_000_000_000]},
            {"kind": "audio", "source_range_ns": [1_200_000_000, 2_000_000_000]},
            {"kind": "visual", "source_range_ns": [4_000_000_000, 5_000_000_000]},
        ],
        source_duration_ns=10_000_000_000,
    )
    windows = merge_signal_windows(signals, merge_gap_ns=400_000_000)
    assert len(windows) == 2
    assert [signal.kind for signal in windows[0]] == ["motion_peak", "audio_peak"]
    assert [signal.kind for signal in windows[1]] == ["visual_change"]


def test_spherical_interpolation_never_uses_erp_pixel_coordinates():
    graph = make_graph()
    observations = graph.objects[0].tracks[0].observations
    middle = interpolate_direction(observations, observations[2].media_time_ns)
    assert abs(float((middle**2).sum()) - 1.0) < 1e-9
    assert middle[2] > 0.0


def test_subject_kinematics_reports_peak_speed_and_safety():
    graph = make_graph()
    kinematics = subject_kinematics(graph, 0, 12_000_000_000)
    assert "skier" in kinematics
    item = kinematics["skier"]
    assert item.observation_count >= 20
    assert item.peak_speed_rad_s > 0.0
    assert 0.0 <= item.min_spherical_safety <= 1.0
    assert item.peak_time_ns == item.speed_series[0][0] or item.peak_time_ns > 0


def test_seam_crossing_is_flagged_on_sphere_not_as_disappearance():
    graph = make_graph(seam=True)
    kinematics = subject_kinematics(graph, 0, 12_000_000_000)
    item = kinematics["skier"]
    last = item.observations[-1]
    previous = item.observations[-2]
    dot = float(
        previous.direction_xyz[0] * last.direction_xyz[0]
        + previous.direction_xyz[1] * last.direction_xyz[1]
        + previous.direction_xyz[2] * last.direction_xyz[2]
    )
    assert dot < SEAM_DOT_THRESHOLD
    assert item.seam_crossed is True


def test_discover_events_builds_multimodal_candidates_with_phases_and_subjects():
    graph = make_graph()
    signals = [
        {
            "candidate_id": "motion_1",
            "kind": "motion_peak",
            "event_type": "jump",
            "source_range_ns": [1_000_000_000, 4_000_000_000],
            "signal_strength": 0.9,
        },
        {
            "candidate_id": "audio_1",
            "kind": "audio_peak",
            "event_type": "reaction",
            "source_range_ns": [6_000_000_000, 8_000_000_000],
            "signal_strength": 0.7,
        },
    ]
    events = discover_events(graph, signals, source_duration_ns=12_000_000_000, scene_profile="ski")
    assert len(events) == 2
    first, second = events
    assert first.event_id == "event_001"
    assert first.asset_id == "asset_fixture"
    assert first.scene_profile == "ski"
    assert "action" in first.categories
    assert first.subjects[0].subject_id == "skier"
    assert first.source_range_ns[0] >= 1_000_000_000
    assert first.source_range_ns[1] <= 4_000_000_000
    assert len(first.phases) >= 1
    assert first.value_hints
    assert 0.0 <= first.confidence <= 1.0
    assert second.event_id == "event_002"


def test_discover_events_returns_empty_without_signals():
    assert discover_events(make_graph(), [], source_duration_ns=12_000_000_000) == []


def test_discover_events_rejects_non_positive_duration():
    with pytest.raises(ValueError, match="positive"):
        discover_events(make_graph(), [], source_duration_ns=0)


def test_subject_visibility_summary_contains_gap_and_direction_change():
    graph = make_graph()
    event = discover_events(
        graph,
        [
            {
                "kind": "motion",
                "event_type": "turn",
                "source_range_ns": [0, 10_000_000_000],
                "signal_strength": 1.0,
            }
        ],
        source_duration_ns=12_000_000_000,
        scene_profile="ski",
    )[0]
    summary = subject_visibility_summary(graph, event)
    assert summary["skier"]["observation_count"] >= 2
    assert summary["skier"]["direction_change_deg"] >= 0.0
    assert summary["skier"]["max_gap_ns"] >= 0
