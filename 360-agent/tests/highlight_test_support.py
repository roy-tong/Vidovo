"""Shared synthetic fixtures for panoramic highlight tests."""

from __future__ import annotations

import math

from agent360.highlight.contracts import (
    EventCandidate,
    EventPhaseRange,
    Highlight,
    SubjectRef,
    ViewpointSpec,
)
from agent360.highlight.evaluation import score_event
from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, Provenance, SpatialGraph


def make_graph(
    *,
    duration_ns: int = 12_000_000_000,
    step_ns: int = 500_000_000,
    two_subjects: bool = False,
    seam: bool = False,
) -> SpatialGraph:
    provenance = Provenance(source="fixture", analysis_recipe_version="highlight_test_v1")
    observations = []
    count = max(2, duration_ns // step_ns + 1)
    for index in range(count):
        fraction = index / max(1, count - 1)
        yaw = math.radians(-30.0 + 60.0 * fraction)
        if seam and index == count - 1:
            yaw = math.radians(195.0)
        observations.append(
            Observation(
                observation_id=f"obs_{index:03d}",
                media_time_ns=index * step_ns,
                direction_xyz=(math.sin(yaw), 0.08 * math.sin(fraction * math.pi), math.cos(yaw)),
                angular_radius_rad=0.10,
                observation_type="DETECTION",
                status="OBSERVED",
                provenance=provenance,
            )
        )
    objects = [
        ObjectNode(
            object_id="skier",
            object_type="person",
            tracks=[ObjectTrack(track_id="track_skier", observations=observations)],
            status="OBSERVED",
            provenance=provenance,
        )
    ]
    if two_subjects:
        objects.append(
            ObjectNode(
                object_id="friend",
                object_type="person",
                tracks=[
                    ObjectTrack(
                        track_id="track_friend",
                        observations=[
                            observation.model_copy(
                                update={
                                    "observation_id": f"friend_{index:03d}",
                                    "direction_xyz": (
                                        math.sin(math.radians(35.0 + 10.0 * index / count)),
                                        0.05,
                                        math.cos(math.radians(35.0 + 10.0 * index / count)),
                                    ),
                                }
                            )
                            for index, observation in enumerate(observations)
                        ],
                    )
                ],
                status="OBSERVED",
                provenance=provenance,
            )
        )
    return SpatialGraph(
        graph_id="graph_fixture",
        graph_revision=1,
        asset_id="asset_fixture",
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="highlight_test_v1",
        created_at="2026-12-13T00:00:00Z",
        objects=objects,
    )


def make_event(
    *,
    event_id: str = "event_001",
    start_ns: int = 2_000_000_000,
    end_ns: int = 9_000_000_000,
    category: str = "action",
    categories: list[str] | None = None,
    scene: str = "ski",
    confidence: float = 0.8,
    subjects: list[str] | None = None,
) -> EventCandidate:
    duration = end_ns - start_ns
    peak_start = start_ns + int(duration * 0.45)
    peak_end = peak_start + max(300_000_000, int(duration * 0.15))
    return EventCandidate(
        event_id=event_id,
        asset_id="asset_fixture",
        categories=categories or [category],  # type: ignore[list-item]
        scene_profile=scene,  # type: ignore[arg-type]
        source_range_ns=(start_ns, end_ns),
        phases=[
            EventPhaseRange(phase="prelude", start_ns=start_ns, end_ns=start_ns + int(duration * 0.2)),
            EventPhaseRange(
                phase="build_up",
                start_ns=start_ns + int(duration * 0.2),
                end_ns=peak_start,
            ),
            EventPhaseRange(phase="peak", start_ns=peak_start, end_ns=peak_end),
            EventPhaseRange(phase="reaction", start_ns=peak_end, end_ns=peak_end + int(duration * 0.15)),
            EventPhaseRange(phase="resolution", start_ns=peak_end + int(duration * 0.15), end_ns=end_ns),
        ],
        subjects=[
            SubjectRef(subject_id=subject_id, role="primary" if index == 0 else "secondary")
            for index, subject_id in enumerate(subjects or ["skier"])
        ],
        confidence=confidence,
        status="INFERRED",
        renderability="VIABLE",
    )


def make_viewpoint(
    *,
    event: EventCandidate | None = None,
    viewpoint_id: str = "viewpoint_001",
    scheme: str = "best_moment",
    direction_xyz: tuple[float, float, float] = (0.0, 0.0, 1.0),
    hfov_deg: float = 90.0,
    visibility: float = 0.98,
    composition: float = 0.85,
    action: float = 0.85,
    sampling: float = 1.2,
    safety: float = 0.9,
    utility: float = 0.85,
) -> ViewpointSpec:
    event = event or make_event()
    return ViewpointSpec(
        viewpoint_id=viewpoint_id,
        event_id=event.event_id,
        scheme=scheme,  # type: ignore[arg-type]
        direction_xyz=direction_xyz,
        yaw_deg=0.0,
        pitch_deg=0.0,
        roll_deg=0.0,
        hfov_deg=hfov_deg,
        vfov_deg=58.0,
        angle_class="front_side",
        shot_scale="medium_wide",
        subject_visibility=visibility,
        composition_score=composition,
        action_readability=action,
        environment_context=0.7,
        sampling_ratio=sampling,
        spherical_safety=safety,
        utility=utility,
        hazards=[],
        reasons=["fixture"],
    )


def make_highlight(event: EventCandidate | None = None, *, selection: str = "selected") -> Highlight:
    event = event or make_event()
    value = score_event(event, goal_categories=("action",), edit_goal="sports_reel", scene_profile="ski")
    return Highlight(
        highlight_id=f"highlight_{event.event_id}",
        event_id=event.event_id,
        categories=list(event.categories),
        event_value=value,
        user_relevance=1.0,
        retention=value.retention,
        selection=selection,  # type: ignore[arg-type]
        reason="fixture",
    )
