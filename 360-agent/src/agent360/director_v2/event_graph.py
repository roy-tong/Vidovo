"""DIR-504: Cross-Asset Event Graph linking multi-camera/multi-asset events & duplicates."""

from __future__ import annotations

from typing import Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.v2.contracts import EventDescriptorV2
from uep.projection import ProjectionDescriptorV2

CrossAssetRelation = Literal[
    "SAME_EVENT_MULTI_ANGLE",
    "SAME_EVENT_SEQUENTIAL_PHASE",
    "SAME_SUBJECT_CROSS_SCENE",
    "DUPLICATE_SCENE_TAKE",
    "REPEATED_ACTION_ATTEMPT",
    "DERIVED_EXPORT_DUPLICATE",
]


class EventLinkEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_a_id: str
    event_b_id: str
    asset_a_id: str
    asset_b_id: str
    relation: CrossAssetRelation
    confidence: float = Field(ge=0.0, le=1.0)
    sync_offset_ms: Optional[float] = None
    sync_error_bound_ms: Optional[float] = None
    multi_angle_action_cut_safe: bool = False
    evidence: list[str] = Field(default_factory=list)


class CrossAssetEventGraph(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: Literal["org.ovolab.vidovo.cross-asset-event-graph/1"] = Field(
        default="org.ovolab.vidovo.cross-asset-event-graph/1", alias="schema"
    )
    event_ids: list[str] = Field(default_factory=list)
    edges: list[EventLinkEdge] = Field(default_factory=list)
    duplicate_groups: list[list[str]] = Field(default_factory=list)

    def duplicate_cluster_for(self, event_id: str) -> set[str]:
        for group in self.duplicate_groups:
            if event_id in group:
                return set(group)
        return {event_id}


def build_cross_asset_event_graph(
    events: Sequence[EventDescriptorV2],
    *,
    projections: Optional[dict[str, ProjectionDescriptorV2]] = None,
    audio_fingerprints: Optional[dict[str, str]] = None,
    max_sync_error_ms: float = 120.0,
) -> CrossAssetEventGraph:
    """Link events across assets using lineage, timestamps, audio fingerprints, subjects and semantics."""
    projections = projections or {}
    audio_fingerprints = audio_fingerprints or {}
    edges: list[EventLinkEdge] = []
    dup_adj: dict[str, set[str]] = {ev.event_id: set() for ev in events}

    for i, a in enumerate(events):
        for b in events[i + 1 :]:
            evidence: list[str] = []
            proj_a = projections.get(a.asset_id)
            proj_b = projections.get(b.asset_id)

            # 1. Derived export duplicate via content fingerprint or capture_origin.original_asset_id
            same_fingerprint = bool(
                proj_a and proj_b and proj_a.content_fingerprint == proj_b.content_fingerprint
            )
            derived_lineage = bool(
                proj_a
                and proj_b
                and (
                    proj_a.capture_origin.original_asset_id == b.asset_id
                    or proj_b.capture_origin.original_asset_id == a.asset_id
                )
            )
            if (same_fingerprint or derived_lineage) and a.asset_id != b.asset_id:
                edges.append(
                    EventLinkEdge(
                        event_a_id=a.event_id,
                        event_b_id=b.event_id,
                        asset_a_id=a.asset_id,
                        asset_b_id=b.asset_id,
                        relation="DERIVED_EXPORT_DUPLICATE",
                        confidence=0.96,
                        evidence=["lineage_or_fingerprint_match"],
                    )
                )
                dup_adj[a.event_id].add(b.event_id)
                dup_adj[b.event_id].add(a.event_id)
                continue

            # 2. Synchronized multi-angle same event (capture timestamps + audio fingerprint)
            fp_a = audio_fingerprints.get(a.asset_id)
            fp_b = audio_fingerprints.get(b.asset_id)
            audio_match = bool(fp_a and fp_b and fp_a == fp_b)
            if a.asset_id != b.asset_id and a.capture_timestamp_ns is not None and b.capture_timestamp_ns is not None:
                a_start = a.capture_timestamp_ns + a.source_range.start_ns
                a_end = a.capture_timestamp_ns + a.source_range.end_ns
                b_start = b.capture_timestamp_ns + b.source_range.start_ns
                b_end = b.capture_timestamp_ns + b.source_range.end_ns
                overlap = min(a_end, b_end) - max(a_start, b_start)
                if overlap > 0:
                    offset_ms = round((b_start - a_start) / 1_000_000.0, 2)
                    err_bound_ms = 40.0 if audio_match else 180.0
                    evidence.append("capture_timestamp_overlap")
                    if audio_match:
                        evidence.append("audio_fingerprint_match")
                    edges.append(
                        EventLinkEdge(
                            event_a_id=a.event_id,
                            event_b_id=b.event_id,
                            asset_a_id=a.asset_id,
                            asset_b_id=b.asset_id,
                            relation="SAME_EVENT_MULTI_ANGLE",
                            confidence=0.92 if audio_match else 0.72,
                            sync_offset_ms=offset_ms,
                            sync_error_bound_ms=err_bound_ms,
                            multi_angle_action_cut_safe=(err_bound_ms <= max_sync_error_ms),
                            evidence=evidence,
                        )
                    )
                    dup_adj[a.event_id].add(b.event_id)
                    dup_adj[b.event_id].add(a.event_id)
                    continue
                gap_ns = max(a_start, b_start) - min(a_end, b_end)
                if 0 <= gap_ns <= 3_000_000_000:
                    edges.append(
                        EventLinkEdge(
                            event_a_id=a.event_id,
                            event_b_id=b.event_id,
                            asset_a_id=a.asset_id,
                            asset_b_id=b.asset_id,
                            relation="SAME_EVENT_SEQUENTIAL_PHASE",
                            confidence=0.75,
                            evidence=["adjacent_capture_timestamps"],
                        )
                    )
                    continue

            # 3. Same asset repeated action attempt or duplicate scene take
            shared_subjs = set(a.subject_ids) & set(b.subject_ids)
            shared_cats = set(a.categories) & set(b.categories)
            if a.asset_id == b.asset_id and shared_cats:
                if "action" in shared_cats and shared_subjs:
                    edges.append(
                        EventLinkEdge(
                            event_a_id=a.event_id,
                            event_b_id=b.event_id,
                            asset_a_id=a.asset_id,
                            asset_b_id=b.asset_id,
                            relation="REPEATED_ACTION_ATTEMPT",
                            confidence=0.68,
                            evidence=["same_asset_same_subject_action"],
                        )
                    )
                elif a.scene_profile == b.scene_profile and not shared_subjs and "visual" in shared_cats:
                    edges.append(
                        EventLinkEdge(
                            event_a_id=a.event_id,
                            event_b_id=b.event_id,
                            asset_a_id=a.asset_id,
                            asset_b_id=b.asset_id,
                            relation="DUPLICATE_SCENE_TAKE",
                            confidence=0.65,
                            evidence=["same_asset_visual_scene"],
                        )
                    )
            elif a.asset_id != b.asset_id and shared_subjs:
                edges.append(
                    EventLinkEdge(
                        event_a_id=a.event_id,
                        event_b_id=b.event_id,
                        asset_a_id=a.asset_id,
                        asset_b_id=b.asset_id,
                        relation="SAME_SUBJECT_CROSS_SCENE",
                        confidence=0.74,
                        evidence=[f"shared_subjects:{sorted(shared_subjs)}"],
                    )
                )

    # Extract connected components of duplicate events
    visited: set[str] = set()
    groups: list[list[str]] = []
    for eid in dup_adj:
        if eid in visited or not dup_adj[eid]:
            continue
        stack = [eid]
        comp: list[str] = []
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            comp.append(cur)
            stack.extend(dup_adj[cur] - visited)
        if len(comp) > 1:
            groups.append(sorted(comp))

    return CrossAssetEventGraph(
        event_ids=[ev.event_id for ev in events],
        edges=edges,
        duplicate_groups=groups,
    )
