"""AI-002: Cross-Time, Cross-Viewpoint & Cross-Asset Multi-Subject Association & Re-ID.

Combines geodesic spherical motion continuity (seam-invariant across +/-180 deg) OR planar IoU
with cosine appearance similarity to associate subjects across time, across viewpoints, through
short occlusions, and across distinct assets (e.g. phone clip + 360 camera clip).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

import numpy as np

from agent360.highlight.spatial_v2 import erp_uv_to_direction, geodesic_angle_rad
from agent360.v2.perception import DetectedSubjectBox, match_subject_identity


@dataclass
class SubjectTrackObservation:
    media_time_ns: int
    label: str
    confidence: float
    bbox_xywh: Optional[tuple[float, float, float, float]] = None
    direction_xyz: Optional[tuple[float, float, float]] = None
    angular_radius_rad: float = 0.10
    appearance_embedding: tuple[float, ...] = ()
    viewpoint_yaw_deg: Optional[float] = None


@dataclass
class AssociatedSubjectTrack:
    track_id: str
    subject_id: str
    asset_id: str
    label: str
    observations: list[SubjectTrackObservation] = field(default_factory=list)
    reid_recoveries: int = 0

    @property
    def mean_embedding(self) -> tuple[float, ...]:
        embs = [o.appearance_embedding for o in self.observations if o.appearance_embedding]
        if not embs:
            return ()
        dim = len(embs[0])
        aligned = [e for e in embs if len(e) == dim]
        if not aligned:
            return ()
        mean_vec = np.mean(np.asarray(aligned, dtype=np.float64), axis=0)
        norm = float(np.linalg.norm(mean_vec)) or 1.0
        return tuple(round(float(v / norm), 5) for v in mean_vec)

    @property
    def last_time_ns(self) -> int:
        return self.observations[-1].media_time_ns if self.observations else 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "subject_id": self.subject_id,
            "asset_id": self.asset_id,
            "label": self.label,
            "observation_count": len(self.observations),
            "reid_recoveries": self.reid_recoveries,
            "mean_embedding": list(self.mean_embedding),
            "observations": [
                {
                    "media_time_ns": o.media_time_ns,
                    "label": o.label,
                    "confidence": o.confidence,
                    "bbox_xywh": list(o.bbox_xywh) if o.bbox_xywh else None,
                    "direction_xyz": list(o.direction_xyz) if o.direction_xyz else None,
                    "angular_radius_rad": o.angular_radius_rad,
                    "viewpoint_yaw_deg": o.viewpoint_yaw_deg,
                }
                for o in self.observations
            ],
        }


def _bbox_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ax1, ay1 = ax0 + aw, ay0 + ah
    bx1, by1 = bx0 + bw, by0 + bh
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 1e-9 else 0.0


class MultiSubjectTracker:
    """Associates detections across frames, spherical viewpoints (+/-180 deg), and occlusions."""

    def __init__(
        self,
        *,
        asset_id: str = "asset_0",
        is_spherical: bool = False,
        max_gap_ns: int = 2_000_000_000,
        reid_gap_ns: int = 8_000_000_000,
        max_geodesic_rad: float = 0.60,
        min_appearance_sim: float = 0.78,
    ) -> None:
        self.asset_id = asset_id
        self.is_spherical = is_spherical
        self.max_gap_ns = max_gap_ns
        self.reid_gap_ns = reid_gap_ns
        self.max_geodesic_rad = max_geodesic_rad
        self.min_appearance_sim = min_appearance_sim
        self._tracks: list[AssociatedSubjectTrack] = []

    def update(
        self,
        media_time_ns: int,
        detections: Sequence[DetectedSubjectBox | dict[str, Any]],
    ) -> list[AssociatedSubjectTrack]:
        obs_list: list[SubjectTrackObservation] = []
        for det in detections:
            if isinstance(det, DetectedSubjectBox):
                cx = det.x + det.w * 0.5
                cy = det.y + det.h * 0.5
                direction = erp_uv_to_direction(cx, cy) if self.is_spherical else None
                obs_list.append(
                    SubjectTrackObservation(
                        media_time_ns=media_time_ns,
                        label=det.label,
                        confidence=det.confidence,
                        bbox_xywh=(det.x, det.y, det.w, det.h),
                        direction_xyz=direction,
                        angular_radius_rad=max(0.05, min(0.6, math.hypot(det.w, det.h) * 0.5)),
                        appearance_embedding=det.appearance_embedding,
                    )
                )
            else:
                direction = tuple(float(v) for v in det["direction_xyz"]) if det.get("direction_xyz") else None
                bbox = tuple(float(v) for v in det["bbox_xywh"]) if det.get("bbox_xywh") else None
                if direction is None and self.is_spherical and "u" in det and "v" in det:
                    direction = erp_uv_to_direction(float(det["u"]), float(det["v"]))
                emb = tuple(float(v) for v in (det.get("appearance_embedding") or ()))
                obs_list.append(
                    SubjectTrackObservation(
                        media_time_ns=int(det.get("media_time_ns", media_time_ns)),
                        label=str(det.get("label", "person")),
                        confidence=float(det.get("confidence", 0.7)),
                        bbox_xywh=bbox,  # type: ignore[arg-type]
                        direction_xyz=direction,  # type: ignore[arg-type]
                        angular_radius_rad=float(det.get("angular_radius_rad", 0.10)),
                        appearance_embedding=emb,
                        viewpoint_yaw_deg=det.get("viewpoint_yaw_deg"),
                    )
                )

        # Build pairwise affinity scores between detections and existing tracks
        candidates: list[tuple[float, int, int, bool]] = []
        for di, ob in enumerate(obs_list):
            for ti, track in enumerate(self._tracks):
                dt = ob.media_time_ns - track.last_time_ns
                if dt < 0 or dt > self.reid_gap_ns:
                    continue
                is_reid = dt > self.max_gap_ns
                last = track.observations[-1]

                # Appearance similarity
                _, app_sim = match_subject_identity(ob.appearance_embedding, track.mean_embedding, threshold=self.min_appearance_sim)
                has_emb = bool(ob.appearance_embedding and track.mean_embedding)

                if is_reid:
                    # Occlusion / cross-viewpoint Re-ID requires strong appearance & compatible label
                    if not has_emb or app_sim < self.min_appearance_sim:
                        continue
                    if ob.label != track.label and "salient" not in ob.label and "salient" not in track.label:
                        continue
                    score = app_sim * 0.90
                    candidates.append((score, di, ti, True))
                    continue

                # Short-horizon spatial/geodesic + appearance matching
                spatial_sim = 0.0
                if self.is_spherical and ob.direction_xyz and last.direction_xyz:
                    ang = geodesic_angle_rad(ob.direction_xyz, last.direction_xyz)
                    if ang > self.max_geodesic_rad and (not has_emb or app_sim < self.min_appearance_sim):
                        continue
                    spatial_sim = max(0.0, 1.0 - ang / max(self.max_geodesic_rad, 1e-4))
                elif ob.bbox_xywh and last.bbox_xywh:
                    iou = _bbox_iou(ob.bbox_xywh, last.bbox_xywh)
                    acx, acy = ob.bbox_xywh[0] + ob.bbox_xywh[2] * 0.5, ob.bbox_xywh[1] + ob.bbox_xywh[3] * 0.5
                    bcx, bcy = last.bbox_xywh[0] + last.bbox_xywh[2] * 0.5, last.bbox_xywh[1] + last.bbox_xywh[3] * 0.5
                    dist = math.hypot(acx - bcx, acy - bcy)
                    spatial_sim = max(iou, max(0.0, 1.0 - dist / 0.35))
                    if spatial_sim < 0.25 and (not has_emb or app_sim < self.min_appearance_sim):
                        continue
                else:
                    spatial_sim = 0.5

                combined = (0.55 * spatial_sim + 0.45 * app_sim) if has_emb else spatial_sim
                if combined >= 0.38:
                    candidates.append((combined, di, ti, False))

        candidates.sort(key=lambda item: item[0], reverse=True)
        used_d: set[int] = set()
        used_t: set[int] = set()
        for _score, di, ti, is_reid in candidates:
            if di in used_d or ti in used_t:
                continue
            used_d.add(di)
            used_t.add(ti)
            self._tracks[ti].observations.append(obs_list[di])
            if is_reid:
                self._tracks[ti].reid_recoveries += 1

        for di, ob in enumerate(obs_list):
            if di in used_d:
                continue
            idx = len(self._tracks) + 1
            self._tracks.append(
                AssociatedSubjectTrack(
                    track_id=f"{self.asset_id}_track_{idx:03d}",
                    subject_id=f"{self.asset_id}_subj_{idx:03d}",
                    asset_id=self.asset_id,
                    label=ob.label,
                    observations=[ob],
                )
            )
        return list(self._tracks)

    @property
    def tracks(self) -> list[AssociatedSubjectTrack]:
        return list(self._tracks)


def link_subjects_across_assets(
    tracks_by_asset: dict[str, Sequence[AssociatedSubjectTrack]],
    *,
    similarity_threshold: float = 0.82,
) -> dict[str, Any]:
    """AI-002: Link identical subjects across distinct assets (e.g. phone + 360 camera) via embeddings."""
    all_tracks = [t for tracks in tracks_by_asset.values() for t in tracks]
    parent: dict[str, str] = {t.track_id: t.track_id for t in all_tracks}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    links: list[dict[str, Any]] = []
    for i, ta in enumerate(all_tracks):
        emb_a = ta.mean_embedding
        if not emb_a:
            continue
        for tb in all_tracks[i + 1 :]:
            if ta.asset_id == tb.asset_id:
                continue
            emb_b = tb.mean_embedding
            if not emb_b:
                continue
            matched, sim = match_subject_identity(emb_a, emb_b, threshold=similarity_threshold)
            if matched:
                union(ta.track_id, tb.track_id)
                links.append(
                    {
                        "track_a": ta.track_id,
                        "asset_a": ta.asset_id,
                        "track_b": tb.track_id,
                        "asset_b": tb.asset_id,
                        "appearance_similarity": sim,
                        "label": ta.label,
                    }
                )

    clusters: dict[str, list[AssociatedSubjectTrack]] = {}
    for t in all_tracks:
        clusters.setdefault(find(t.track_id), []).append(t)

    canonical_entities: list[dict[str, Any]] = []
    for idx, (_root, members) in enumerate(sorted(clusters.items())):
        global_id = f"entity_{idx + 1:03d}"
        canonical_entities.append(
            {
                "global_subject_id": global_id,
                "label": members[0].label,
                "assets": sorted({m.asset_id for m in members}),
                "track_ids": [m.track_id for m in members],
                "cross_asset": len({m.asset_id for m in members}) > 1,
            }
        )
    return {
        "schema": "vidovo.subject-association/1",
        "entities": canonical_entities,
        "links": links,
    }
