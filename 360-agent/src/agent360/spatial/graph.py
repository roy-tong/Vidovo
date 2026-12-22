from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from typing import List, Literal, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EvidenceStatus = Literal["OBSERVED", "INFERRED", "UNKNOWN", "CONFLICTED", "HUMAN_VERIFIED"]


class GraphModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class Provenance(GraphModel):
    source: str
    model_version: Optional[str] = None
    analysis_recipe_version: str


class Observation(GraphModel):
    observation_id: str
    media_time_ns: int = Field(ge=0)
    direction_xyz: Tuple[float, float, float]
    angular_radius_rad: float = Field(default=0, ge=0, le=math.pi)
    observation_type: Literal["DETECTION", "PREDICTION"]
    status: EvidenceStatus
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    evidence_refs: List[str] = Field(default_factory=list)
    provenance: Provenance

    @field_validator("direction_xyz")
    @classmethod
    def normalize_direction(cls, value):
        direction = np.asarray(value, dtype=np.float64)
        if not np.isfinite(direction).all() or np.linalg.norm(direction) < 1e-12:
            raise ValueError("direction must be a finite non-zero XYZ vector")
        return tuple((direction / np.linalg.norm(direction)).tolist())


class ObjectTrack(GraphModel):
    track_id: str
    observations: List[Observation] = Field(min_length=1)
    association_confidence: Optional[float] = Field(default=None, ge=0, le=1)


class ObjectNode(GraphModel):
    object_id: str
    object_type: str = "UNKNOWN"
    label: Optional[str] = None
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    tracks: List[ObjectTrack] = Field(default_factory=list)
    status: EvidenceStatus = "UNKNOWN"
    provenance: Optional[Provenance] = None


class EventNode(GraphModel):
    event_id: str
    event_type: str
    source_range_ns: Tuple[int, int]
    subject_ids: List[str] = Field(default_factory=list)
    evidence_refs: List[str] = Field(default_factory=list)
    status: EvidenceStatus = "UNKNOWN"
    provenance: Optional[Provenance] = None

    @model_validator(mode="after")
    def validate_range(self):
        if self.source_range_ns[0] < 0 or self.source_range_ns[1] <= self.source_range_ns[0]:
            raise ValueError("event range must be positive and non-empty")
        return self


class SpatialRelation(GraphModel):
    relation_id: str
    source_id: str
    target_id: str
    relation_type: str
    status: EvidenceStatus = "UNKNOWN"
    provenance: Optional[Provenance] = None


class SpatialGraph(GraphModel):
    schema_: Literal["org.ovolab.vidovo.spatial-graph/1"] = Field(
        default="org.ovolab.vidovo.spatial-graph/1", alias="schema"
    )
    graph_id: str
    graph_revision: int = Field(ge=1)
    asset_id: str
    source_asset_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_uri: Optional[str] = None
    raw_source_uri: Optional[str] = None
    time_map_version: str
    calibration_version: str
    analysis_recipe_version: str
    created_at: str
    parent_revision: Optional[int] = None
    objects: List[ObjectNode] = Field(default_factory=list)
    events: List[EventNode] = Field(default_factory=list)
    relations: List[SpatialRelation] = Field(default_factory=list)
    status: EvidenceStatus = "UNKNOWN"


def revise_graph(graph: SpatialGraph, changes: dict) -> SpatialGraph:
    return graph.model_copy(
        update={
            **changes,
            "graph_revision": graph.graph_revision + 1,
            "parent_revision": graph.graph_revision,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )


def analysis_cache_key(graph: SpatialGraph) -> str:
    payload = {
        "source_asset_hash": graph.source_asset_hash,
        "time_map_version": graph.time_map_version,
        "calibration_version": graph.calibration_version,
        "analysis_recipe_version": graph.analysis_recipe_version,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def merge_objects(graph: SpatialGraph, source_ids: List[str], target_id: str) -> SpatialGraph:
    if len(source_ids) < 2 or target_id in graph_object_ids(graph):
        raise ValueError("merge requires at least two source objects and a new target id")
    objects = {obj.object_id: obj for obj in graph.objects}
    if any(object_id not in objects for object_id in source_ids):
        raise ValueError("merge source object not found")
    tracks = [track for object_id in source_ids for track in objects[object_id].tracks]
    merged = ObjectNode(
        object_id=target_id,
        tracks=tracks,
        status="INFERRED",
        provenance=Provenance(source="object_association", analysis_recipe_version=graph.analysis_recipe_version),
    )
    return revise_graph(
        graph,
        {"objects": [obj for obj in graph.objects if obj.object_id not in source_ids] + [merged]},
    )


def split_object(graph: SpatialGraph, object_id: str, track_ids: List[str], new_object_id: str) -> SpatialGraph:
    source = next((obj for obj in graph.objects if obj.object_id == object_id), None)
    if source is None or new_object_id in graph_object_ids(graph):
        raise ValueError("split source is missing or target already exists")
    selected = [track for track in source.tracks if track.track_id in track_ids]
    remaining = [track for track in source.tracks if track.track_id not in track_ids]
    if not selected or not remaining:
        raise ValueError("split must leave tracks in both objects")
    original = source.model_copy(update={"tracks": remaining})
    created = source.model_copy(update={"object_id": new_object_id, "tracks": selected})
    objects = [obj for obj in graph.objects if obj.object_id != object_id]
    return revise_graph(graph, {"objects": [*objects, original, created]})


def graph_object_ids(graph: SpatialGraph) -> set[str]:
    return {obj.object_id for obj in graph.objects}


def build_spatial_graph_from_tracking(
    asset_id: str,
    source_asset_hash: str,
    tracking_report: dict,
    graph_id: str,
    time_map_version: str = "time_v1",
    calibration_version: str = "coord_v1",
    analysis_recipe_version: str = "analysis_v1",
    source_uri: Optional[str] = None,
    raw_source_uri: Optional[str] = None,
) -> SpatialGraph:
    provenance = Provenance(source="legacy_tracking", analysis_recipe_version=analysis_recipe_version)
    objects = []
    for track in tracking_report["tracks"]:
        observations = [
            Observation(
                observation_id=f"{track['subject_id']}_obs_{index:04d}",
                media_time_ns=item["media_time_ns"],
                direction_xyz=item["direction_xyz"] if "direction_xyz" in item else item["direction_wxyz"],
                angular_radius_rad=item["angular_radius_rad"],
                observation_type=item["observation_type"],
                status="OBSERVED" if item["observation_type"] == "DETECTION" else "UNKNOWN",
                evidence_refs=item.get("evidence_refs", []),
                provenance=provenance,
            )
            for index, item in enumerate(track["observations"], start=1)
        ]
        objects.append(
            ObjectNode(
                object_id=track["subject_id"],
                object_type=track["subject_hint"],
                label=track.get("label") or track["subject_hint"],
                confidence=track.get("confidence"),
                tracks=[
                    ObjectTrack(
                        track_id=track.get("track_id") or f"track_{track['subject_id']}",
                        observations=observations,
                        association_confidence=track.get("confidence"),
                    )
                ],
                status=(
                    "OBSERVED"
                    if any(item["observation_type"] == "DETECTION" for item in track["observations"])
                    else "UNKNOWN"
                ),
                provenance=provenance,
            )
        )
    return SpatialGraph(
        graph_id=graph_id,
        graph_revision=1,
        asset_id=asset_id,
        source_asset_hash=source_asset_hash,
        source_uri=source_uri,
        raw_source_uri=raw_source_uri,
        time_map_version=time_map_version,
        calibration_version=calibration_version,
        analysis_recipe_version=analysis_recipe_version,
        created_at=datetime.now(timezone.utc).isoformat(),
        objects=objects,
    )
