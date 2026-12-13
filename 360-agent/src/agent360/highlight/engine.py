"""Panoramic highlight engine: understanding -> evaluation -> viewpoints -> directing -> edit -> critic."""

from __future__ import annotations

import math
from typing import Optional, Sequence

from agent360.highlight.contracts import HighlightDocument, ShotDesign
from agent360.highlight.critic import apply_rework, critique_sequence
from agent360.highlight.directing import compile_camera_path, temporal_completeness
from agent360.highlight.editing import plan_edit
from agent360.highlight.evaluation import (
    quality_from_viewpoint_and_path,
    select_highlights,
)
from agent360.highlight.taxonomy import (
    DEFAULT_MOTION_LIMITS,
    EditGoal,
    HighlightCategory,
    MotionLimits,
    SceneProfile,
    canonical_scene,
)
from agent360.highlight.understanding import discover_events
from agent360.highlight.viewpoints import plan_viewpoints, scene_style_match
from agent360.spatial.graph import SpatialGraph


class PanoramicHighlightEngine:
    """Deterministic six-layer highlight planner.

    The engine never claims editorial acceptance. Its output is a planning
    document whose status is INFERRED/PLANNED until a human Gold Set and a
    rendered review exist.
    """

    def __init__(
        self,
        graph: SpatialGraph,
        *,
        source_dimensions: Optional[tuple[int, int]] = None,
        aspect_ratio: str = "16:9",
        scene_profile: Optional[SceneProfile] = None,
        goal_categories: Sequence[HighlightCategory] = (),
        edit_goal: EditGoal = "balanced",
        target_duration_ns: Optional[int] = None,
        max_shots: Optional[int] = None,
        limits: MotionLimits = DEFAULT_MOTION_LIMITS,
    ) -> None:
        if aspect_ratio not in ("16:9", "9:16"):
            raise ValueError("aspect ratio must be 16:9 or 9:16")
        if target_duration_ns is not None and target_duration_ns <= 0:
            raise ValueError("target duration must be positive")
        if max_shots is not None and max_shots <= 0:
            raise ValueError("max_shots must be positive")
        self.graph = graph
        self.source_dimensions = source_dimensions
        self.aspect_ratio = aspect_ratio
        self.scene_profile = canonical_scene(scene_profile) if scene_profile else None
        self.goal_categories = tuple(goal_categories)
        self.edit_goal = edit_goal
        self.target_duration_ns = target_duration_ns
        self.max_shots = max_shots
        self.limits = limits

    def _plan_shots(self, events, highlights) -> list[ShotDesign]:
        shots: list[ShotDesign] = []
        selected_event_ids = {
            highlight.event_id for highlight in highlights if highlight.selection == "selected"
        }
        for event in events:
            if event.event_id not in selected_event_ids:
                continue
            viewpoints = plan_viewpoints(
                event,
                self.graph,
                source_dimensions=self.source_dimensions,
                aspect_ratio=self.aspect_ratio,
                scene_profile=self.scene_profile,
                edit_goal=self.edit_goal,
                top_k=max(3, min(6, self.max_shots or 6)),
                goal_categories=self.goal_categories,
            )
            for viewpoint in viewpoints:
                path = compile_camera_path(
                    event,
                    viewpoint,
                    self.graph,
                    limits=self.limits,
                    scene_profile=self.scene_profile,
                )
                quality = quality_from_viewpoint_and_path(
                    subject_visibility=viewpoint.subject_visibility,
                    composition_score=viewpoint.composition_score,
                    action_readability=viewpoint.action_readability,
                    sampling_ratio=viewpoint.sampling_ratio,
                    spherical_safety=viewpoint.spherical_safety,
                    motion={
                        "status": path.status,
                        "max_angular_speed_deg_s": path.max_angular_speed_deg_s,
                        "overshoot_count": 0,
                        "reversal_count": 1 if path.issues else 0,
                        "fov_oscillation_count": 0,
                    },
                    temporal_completeness=temporal_completeness(event, path),
                    scene_style_match=scene_style_match(event.scene_profile),
                )
                shots.append(
                    ShotDesign(
                        shot_id=f"shot_{event.event_id}_{viewpoint.scheme}_{len(shots):03d}",
                        event_id=event.event_id,
                        scheme=viewpoint.scheme,
                        viewpoint=viewpoint,
                        camera_path=path,
                        quality=quality,
                        status=(
                            "CANDIDATE"
                            if path.status != "FAIL" and quality.grade != "needs_alternative"
                            else "REWORK_REQUIRED"
                        ),
                        reason=(
                            f"{viewpoint.scheme}: utility={viewpoint.utility:.3f}, "
                            f"quality={quality.score:.1f} ({quality.grade}), "
                            f"motion={path.status}"
                        ),
                    )
                )
        return self._select_best_per_event(shots)

    @staticmethod
    def _select_best_per_event(shots: Sequence[ShotDesign]) -> list[ShotDesign]:
        best: dict[str, ShotDesign] = {}
        for shot in shots:
            current = best.get(shot.event_id)
            if current is None or _shot_rank(shot) > _shot_rank(current):
                best[shot.event_id] = shot
        selected_ids = {shot.shot_id for shot in best.values()}
        return [
            shot.model_copy(
                update={"status": "SELECTED" if shot.shot_id in selected_ids else "CANDIDATE"}
            )
            for shot in shots
        ]

    def run(
        self,
        signals: Sequence[dict],
        *,
        audio_cues: Sequence[dict] = (),
        source_duration_ns: Optional[int] = None,
    ) -> HighlightDocument:
        duration_ns = source_duration_ns or self._infer_source_duration()
        if duration_ns <= 0:
            raise ValueError("source duration must be positive")
        events = discover_events(
            self.graph,
            signals,
            source_duration_ns=duration_ns,
            scene_profile=self.scene_profile,
            goal_categories=self.goal_categories,
            audio_cues=audio_cues,
        )
        highlights = select_highlights(
            events,
            goal_categories=self.goal_categories,
            edit_goal=self.edit_goal,
            target_duration_ns=self.target_duration_ns,
            max_shots=self.max_shots,
            scene_profile=self.scene_profile,
        )
        shots = self._plan_shots(events, highlights)
        edit_plan = plan_edit(
            highlights,
            shots,
            events,
            target_duration_ns=self.target_duration_ns,
            max_shots=self.max_shots,
            edit_goal=self.edit_goal,
        )
        critic = critique_sequence(
            [shot for shot in shots if shot.status == "SELECTED"],
            edit_plan,
            limits=self.limits,
            events=events,
        )
        if critic.status == "FAIL":
            shots, critic, _ = apply_rework(shots, critic)
            edit_plan = plan_edit(
                highlights,
                [shot for shot in shots if shot.status in ("SELECTED", "CANDIDATE")],
                events,
                target_duration_ns=self.target_duration_ns,
                max_shots=self.max_shots,
                edit_goal=self.edit_goal,
            )
        selected_ids = {cut.shot_id for cut in edit_plan.cuts}
        shots = [
            shot.model_copy(
                update={
                    "status": (
                        "SELECTED"
                        if shot.shot_id in selected_ids
                        else "CANDIDATE"
                        if shot.status == "SELECTED"
                        else shot.status
                    )
                }
            )
            for shot in shots
        ]
        if not events:
            status = "UNCHECKED"
        elif critic.status == "FAIL":
            status = "PARTIAL"
        elif not edit_plan.cuts:
            status = "UNCHECKED"
        else:
            status = "PLANNED"
        scene = self.scene_profile or (events[0].scene_profile if events else "travel")
        limitations = [
            "All event and shot values are deterministic planning estimates, not human editorial acceptance.",
            "A real-world two-reviewer Gold Set, 10-minute and 1-hour footage, and NLE host verification remain external gates.",
            "Single-optical-center 360 footage cannot create true parallax; no Dolly or Orbit is claimed.",
            "Rendered output and critic reports do not replace MOS or user preference evidence.",
        ]
        return HighlightDocument(
            document_id=f"highlight_{self.graph.asset_id}_{self.graph.graph_revision}",
            asset_id=self.graph.asset_id,
            source_duration_ns=duration_ns,
            scene_profile=canonical_scene(scene),
            edit_goal=self.edit_goal,
            target_duration_ns=self.target_duration_ns,
            events=events,
            highlights=highlights,
            shots=shots,
            edit_plan=edit_plan,
            critic=critic,
            status=status,  # type: ignore[arg-type]
            limitations=limitations,
        )

    def _infer_source_duration(self) -> int:
        times = [
            observation.media_time_ns
            for obj in self.graph.objects
            for track in obj.tracks
            for observation in track.observations
        ]
        if not times:
            raise ValueError("source duration is required when the spatial graph has no observations")
        return max(times) + 1_000_000_000


def _shot_rank(shot: ShotDesign) -> tuple:
    quality = shot.quality.score if shot.quality else 0.0
    path_status = 2 if shot.camera_path and shot.camera_path.status == "PASS" else (
        1 if shot.camera_path and shot.camera_path.status == "PASS_WITH_GAP" else 0
    )
    scheme_priority = {"best_moment": 3, "natural": 2, "cinematic": 1}.get(shot.scheme, 0)
    return (quality, path_status, shot.viewpoint.utility, scheme_priority)


def build_highlight_document(
    graph: SpatialGraph,
    signals: Sequence[dict],
    *,
    source_duration_ns: Optional[int] = None,
    source_dimensions: Optional[tuple[int, int]] = None,
    aspect_ratio: str = "16:9",
    scene_profile: Optional[SceneProfile] = None,
    goal_categories: Sequence[HighlightCategory] = (),
    edit_goal: EditGoal = "balanced",
    target_duration_ns: Optional[int] = None,
    max_shots: Optional[int] = None,
) -> HighlightDocument:
    """Convenience entry point used by the CLI and integration tests."""
    engine = PanoramicHighlightEngine(
        graph,
        source_dimensions=source_dimensions,
        aspect_ratio=aspect_ratio,
        scene_profile=scene_profile,
        goal_categories=goal_categories,
        edit_goal=edit_goal,
        target_duration_ns=target_duration_ns,
        max_shots=max_shots,
    )
    return engine.run(signals, source_duration_ns=source_duration_ns)


def synthetic_demo_document(
    *,
    asset_id: str = "demo_sphere",
    source_duration_ns: int = 30_000_000_000,
) -> HighlightDocument:
    """Build a deterministic demo document without video or network access."""
    from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, Provenance, SpatialGraph

    provenance = Provenance(source="synthetic_demo", analysis_recipe_version="highlight_demo_v1")
    observations = [
        Observation(
            observation_id=f"obs_{index:03d}",
            media_time_ns=index * 250_000_000,
            direction_xyz=(
                0.25 * math.sin(index / 8.0),
                0.08 * math.sin(index / 11.0),
                1.0,
            ),
            angular_radius_rad=0.10 + 0.02 * math.sin(index / 5.0),
            observation_type="DETECTION",
            status="OBSERVED",
            provenance=provenance,
        )
        for index in range(0, 121)
    ]
    graph = SpatialGraph(
        graph_id="graph_demo",
        graph_revision=1,
        asset_id=asset_id,
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="highlight_demo_v1",
        created_at="2026-12-13T00:00:00Z",
        objects=[
            ObjectNode(
                object_id="skier",
                object_type="person",
                tracks=[ObjectTrack(track_id="track_skier", observations=observations)],
                status="OBSERVED",
                provenance=provenance,
            )
        ],
    )
    signals = [
        {
            "candidate_id": "demo_jump",
            "kind": "motion_peak",
            "event_type": "jump",
            "signal_strength": 1.0,
            "source_range_ns": [5_000_000_000, 12_000_000_000],
        },
        {
            "candidate_id": "demo_landing",
            "kind": "audio_peak",
            "event_type": "reaction",
            "signal_strength": 0.7,
            "source_range_ns": [12_000_000_000, 16_000_000_000],
        },
        {
            "candidate_id": "demo_scenery",
            "kind": "scene_change",
            "event_type": "scenery_reveal",
            "signal_strength": 0.8,
            "source_range_ns": [20_000_000_000, 27_000_000_000],
        },
    ]
    return build_highlight_document(
        graph,
        signals,
        source_duration_ns=source_duration_ns,
        source_dimensions=(5760, 2880),
        scene_profile="ski",
        goal_categories=("action", "achievement"),
        edit_goal="sports_reel",
        target_duration_ns=30_000_000_000,
        max_shots=6,
    )
