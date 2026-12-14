"""EVAL-702, EVAL-703, EVAL-704: Spatial (100), Planar (100) & Mixed (50) Benchmark Suites & Gold Set Schemas.

External real-footage tasks stay explicitly PENDING_REAL_FOOTAGE / UNCHECKED until real dual-reviewer
annotations are recorded. Synthetic fixtures are never reported as real-world editorial quality.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

BenchmarkTrack = Literal["SPATIAL", "PLANAR", "MIXED"]
GoldTaskStatus = Literal["PENDING_REAL_FOOTAGE", "ANNOTATED_SINGLE", "DUAL_VERIFIED", "ARBITRATED"]


class EvalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class AcceptableTimeInterval(EvalModel):
    start_ns: int = Field(ge=0)
    end_ns: int = Field(gt=0)
    label: str = "primary"


class GoldHighlightAnnotation(EvalModel):
    """Dual-annotator Gold Set entry allowing multiple valid boundaries and multiple valid framings."""

    schema_: Literal["org.ovolab.vidovo.gold-annotation/2"] = Field(
        default="org.ovolab.vidovo.gold-annotation/2", alias="schema"
    )
    annotation_id: str
    task_id: str
    event_category: str
    acceptable_intervals: list[AcceptableTimeInterval] = Field(min_length=1)
    acceptable_viewpoints_or_crops: list[str] = Field(default_factory=list)
    has_constrained_subject: bool = True
    annotator_a_mos: Optional[float] = Field(default=None, ge=1.0, le=5.0)
    annotator_b_mos: Optional[float] = Field(default=None, ge=1.0, le=5.0)
    arbitrator_mos: Optional[float] = Field(default=None, ge=1.0, le=5.0)

    @property
    def consensus_mos(self) -> Optional[float]:
        if self.arbitrator_mos is not None:
            return self.arbitrator_mos
        if self.annotator_a_mos is not None and self.annotator_b_mos is not None:
            return round((self.annotator_a_mos + self.annotator_b_mos) / 2.0, 2)
        return None


class BenchmarkTaskSpec(EvalModel):
    task_id: str
    track: BenchmarkTrack
    scene_profile: str
    prompt: str
    target_duration_s: int = Field(gt=0)
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    status: GoldTaskStatus = "PENDING_REAL_FOOTAGE"
    annotations: list[GoldHighlightAnnotation] = Field(default_factory=list)


class BenchmarkSuiteManifest(EvalModel):
    schema_: Literal["org.ovolab.vidovo.benchmark-suite/2"] = Field(
        default="org.ovolab.vidovo.benchmark-suite/2", alias="schema"
    )
    suite_id: str
    track: BenchmarkTrack
    target_task_count: int
    tasks: list[BenchmarkTaskSpec] = Field(default_factory=list)

    @property
    def verified_task_count(self) -> int:
        return sum(1 for t in self.tasks if t.status in ("DUAL_VERIFIED", "ARBITRATED"))

    @property
    def completeness_status(self) -> Literal["COMPLETE", "INCOMPLETE_EXTERNAL_GATE"]:
        return "COMPLETE" if self.verified_task_count >= self.target_task_count else "INCOMPLETE_EXTERNAL_GATE"


def build_default_benchmark_manifests() -> dict[BenchmarkTrack, BenchmarkSuiteManifest]:
    """Create the canonical 100 Spatial + 100 Planar + 50 Mixed (250 tasks) benchmark blueprints."""
    spatial_scenes = ("ski", "cycling", "motorcycle", "travel", "family", "pets", "concert", "city_walk", "vlog", "pov")
    planar_scenes = ("sports", "family", "travel", "aerial", "interview", "tutorial", "pets", "event", "vlog", "landscape")
    mixed_scenes = ("sports", "travel", "family", "event", "vlog")

    spatial_tasks = [
        BenchmarkTaskSpec(
            task_id=f"spatial_{i + 1:03d}",
            track="SPATIAL",
            scene_profile=spatial_scenes[i % len(spatial_scenes)],
            prompt=f"Extract panoramic highlights for {spatial_scenes[i % len(spatial_scenes)]} task #{i + 1}",
            target_duration_s=30 if i % 2 == 0 else 45,
            aspect_ratio="9:16" if i % 3 == 0 else "16:9",
        )
        for i in range(100)
    ]
    planar_tasks = [
        BenchmarkTaskSpec(
            task_id=f"planar_{i + 1:03d}",
            track="PLANAR",
            scene_profile=planar_scenes[i % len(planar_scenes)],
            prompt=f"Edit planar highlights for {planar_scenes[i % len(planar_scenes)]} task #{i + 1}",
            target_duration_s=30 if i % 2 == 0 else 60,
            aspect_ratio="9:16" if i % 3 == 0 else "16:9",
        )
        for i in range(100)
    ]
    mixed_tasks = [
        BenchmarkTaskSpec(
            task_id=f"mixed_{i + 1:03d}",
            track="MIXED",
            scene_profile=mixed_scenes[i % len(mixed_scenes)],
            prompt=f"Mixed spatial+planar narrative edit for {mixed_scenes[i % len(mixed_scenes)]} task #{i + 1}",
            target_duration_s=30 if i % 2 == 0 else 60,
            aspect_ratio="9:16" if i % 3 == 0 else "16:9",
        )
        for i in range(50)
    ]

    return {
        "SPATIAL": BenchmarkSuiteManifest(
            suite_id="vidovo_spatial_benchmark_v2",
            track="SPATIAL",
            target_task_count=100,
            tasks=spatial_tasks,
        ),
        "PLANAR": BenchmarkSuiteManifest(
            suite_id="vidovo_planar_benchmark_v2",
            track="PLANAR",
            target_task_count=100,
            tasks=planar_tasks,
        ),
        "MIXED": BenchmarkSuiteManifest(
            suite_id="vidovo_mixed_benchmark_v2",
            track="MIXED",
            target_task_count=50,
            tasks=mixed_tasks,
        ),
    }
