from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol

import numpy as np

from agent360.spatial.graph import ObjectNode, ObjectTrack, Observation, Provenance, SpatialGraph


class SubjectDetector(Protocol):
    name: str

    def detect(self, rgb, media_time_ns: int) -> list[dict]:
        ...


def associate_detections(
    detector: SubjectDetector,
    frames,
    asset_id: str,
    source_asset_hash: str,
    graph_id: str,
    association_threshold_rad: float = 0.1,
) -> SpatialGraph:
    provenance = Provenance(source=detector.name, analysis_recipe_version="perception_v1")
    objects = []
    for rgb, media_time_ns in frames:
        for detection in detector.detect(rgb, media_time_ns):
            direction = np.asarray(detection["direction_xyz"], dtype=np.float64)
            direction /= np.linalg.norm(direction)
            match = None
            for obj in objects:
                previous = obj.tracks[0].observations[-1]
                distance = np.arccos(np.clip(np.dot(previous.direction_xyz, direction), -1, 1))
                if distance <= association_threshold_rad:
                    match = obj
                    break
            if match is None:
                match = ObjectNode(
                    object_id=f"object_{len(objects) + 1:03d}",
                    tracks=[],
                    status="OBSERVED",
                    provenance=provenance,
                )
                objects.append(match)
            observation = Observation(
                observation_id=f"obs_{match.object_id}_{sum(len(track.observations) for track in match.tracks) + 1:04d}",
                media_time_ns=media_time_ns,
                direction_xyz=direction.tolist(),
                angular_radius_rad=detection["angular_radius_rad"],
                observation_type=detection["observation_type"],
                status=detection.get("status", "OBSERVED"),
                confidence=detection.get("confidence"),
                evidence_refs=detection.get("evidence_refs", []),
                provenance=provenance,
            )
            if not match.tracks:
                match.tracks.append(
                    ObjectTrack(
                        track_id=f"track_{match.object_id}",
                        observations=[observation],
                        association_confidence=1.0,
                    )
                )
            else:
                match.tracks[0].observations.append(observation)
    return SpatialGraph(
        graph_id=graph_id,
        graph_revision=1,
        asset_id=asset_id,
        source_asset_hash=source_asset_hash,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="perception_v1",
        created_at=datetime.now(timezone.utc).isoformat(),
        objects=objects,
        status="OBSERVED" if objects else "UNKNOWN",
    )
