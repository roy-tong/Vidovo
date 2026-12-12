"""Explicit nested-timeline flattening with opaque compound preservation.

Strict conversion blocks nested timelines on non-OTIO targets rather than
silently discarding hierarchy.  When the caller explicitly requests
``flatten_nested=True``, this module expands nested ``NestedItem`` tracks into
linear tracks at their exact record offsets and preserves the original compound
hierarchy inside ``vendor_extensions["uep.nested.preserved"]`` and an
``OpaquePayload`` sidecar.
"""

from __future__ import annotations

import hashlib
import json
from typing import Dict, List, Tuple

from uep.interchange.model.project import (
    CanonicalProject,
    ClipItem,
    GapItem,
    NestedItem,
    OpaquePayload,
    TimeRange,
    TimeValue,
    Timeline,
    Track,
    TrackItem,
    TransitionItem,
    VendorExtension,
)


def has_nested_items(project: CanonicalProject) -> bool:
    return any(isinstance(item, NestedItem) for item in project.all_items())


def _shift_item(item: TrackItem, offset_ns: int) -> TrackItem:
    if offset_ns == 0:
        return item
    tb = item.record_range.timebase
    start_ns, _ = item.record_range.to_ns()
    shifted_start = TimeValue.from_ns(max(0, start_ns + offset_ns), tb)
    shifted_range = TimeRange(start=shifted_start, duration=item.record_range.duration)
    return item.model_copy(update={"record_range": shifted_range})


def _pad_track_with_gaps(items: List[TrackItem]) -> List[TrackItem]:
    """Insert explicit ``GapItem`` spacers so sequential formats preserve record offsets."""

    if not items:
        return []
    padded: List[TrackItem] = []
    cursor_ns = 0
    gap_idx = 0
    for item in items:
        start_ns, end_ns = item.record_range.to_ns()
        if start_ns > cursor_ns:
            gap_idx += 1
            tb = item.record_range.timebase
            gap_start = TimeValue.from_ns(cursor_ns, tb)
            gap_dur = TimeValue.from_ns(start_ns - cursor_ns, tb)
            if gap_dur.value > 0:
                padded.append(
                    GapItem(
                        gap_id=f"flat_gap_{gap_idx}",
                        name="Gap",
                        record_range=TimeRange(start=gap_start, duration=gap_dur),
                    )
                )
        padded.append(item)
        cursor_ns = max(cursor_ns, end_ns)
    return padded


def _flatten_track_items(
    items: List[TrackItem],
    parent_kind: str,
    base_offset_ns: int,
    preserved: List[Dict],
    extra_tracks: List[Track],
    track_counter: List[int],
) -> List[TrackItem]:
    linear: List[TrackItem] = []
    for item in items:
        if not isinstance(item, NestedItem):
            linear.append(_shift_item(item, base_offset_ns))
            continue
        item_start_ns, item_end_ns = item.record_range.to_ns()
        nested_offset_ns = base_offset_ns + item_start_ns
        nested_limit_ns = base_offset_ns + item_end_ns
        preserved.append(
            {
                "nested_id": item.nested_id,
                "name": item.name,
                "record_offset_ns": nested_offset_ns,
                "timeline": item.timeline.model_dump(mode="json", by_alias=True),
            }
        )
        inline_used = False
        parent_cursor_ns = max((i.record_range.to_ns()[1] for i in linear), default=0)
        for child_track in item.timeline.tracks:
            child_items = _flatten_track_items(
                child_track.items,
                child_track.kind,
                nested_offset_ns,
                preserved,
                extra_tracks,
                track_counter,
            )
            if not child_items:
                continue
            child_start_ns = min(i.record_range.to_ns()[0] for i in child_items)
            child_end_ns = max(i.record_range.to_ns()[1] for i in child_items)
            fits_inline = (
                child_track.kind == parent_kind
                and not inline_used
                and child_start_ns >= parent_cursor_ns
                and child_end_ns <= nested_limit_ns
            )
            if fits_inline:
                linear.extend(child_items)
                parent_cursor_ns = child_end_ns
                inline_used = True
            else:
                track_counter[0] += 1
                extra_tracks.append(
                    Track(
                        track_id=f"flat_{track_counter[0]}_{child_track.track_id}",
                        name=f"{child_track.name} ({item.name})",
                        kind=child_track.kind,
                        items=_pad_track_with_gaps(child_items),
                        enabled=child_track.enabled,
                        locked=child_track.locked,
                        index=track_counter[0],
                        metadata={
                            **child_track.metadata,
                            "flattened_from_nested_id": item.nested_id,
                        },
                    )
                )
    return linear


def flatten_nested_timelines(project: CanonicalProject) -> Tuple[CanonicalProject, List[str]]:
    """Flatten all ``NestedItem`` instances into linear tracks with full provenance."""

    if not has_nested_items(project):
        return project, []

    preserved: List[Dict] = []
    new_timelines: List[Timeline] = []
    for timeline in project.timelines:
        rebuilt_tracks: List[Track] = []
        extra_tracks: List[Track] = []
        track_counter = [len(timeline.tracks)]
        for track in timeline.tracks:
            linear = _flatten_track_items(
                track.items,
                track.kind,
                0,
                preserved,
                extra_tracks,
                track_counter,
            )
            rebuilt_tracks.append(track.model_copy(update={"items": _pad_track_with_gaps(linear)}))
        rebuilt_tracks.extend(extra_tracks)
        # Ensure track IDs remain strictly unique after flattening.
        seen_ids: set[str] = set()
        unique_tracks: List[Track] = []
        for idx, tr in enumerate(rebuilt_tracks):
            tid = tr.track_id
            while tid in seen_ids:
                tid = f"{tr.track_id}_{idx}"
            seen_ids.add(tid)
            unique_tracks.append(tr.model_copy(update={"track_id": tid, "index": idx}))
        new_timelines.append(timeline.model_copy(update={"tracks": unique_tracks}))

    raw_bytes = json.dumps(preserved, sort_keys=True, ensure_ascii=False).encode("utf-8")
    opaque = OpaquePayload(
        payload_id=f"nested_preserved_{project.project_id}",
        vendor="uep",
        node_type="timeline.nested",
        media_type="application/json",
        raw_payload_ref=f"opaque/nested_preserved_{project.project_id}.bin",
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
        size_bytes=len(raw_bytes),
        raw_data=raw_bytes,
    )
    extensions = [
        *project.vendor_extensions,
        VendorExtension(
            vendor="uep",
            namespace="uep.nested.preserved",
            document=raw_bytes.decode("utf-8"),
            opaque_payloads=[opaque],
        ),
    ]
    warnings = [
        f"flattened {len(preserved)} nested timeline(s) into linear tracks (APPROXIMATED); "
        "original compound hierarchy is preserved in vendor_extensions['uep.nested.preserved']"
    ]
    return (
        project.model_copy(update={"timelines": new_timelines, "vendor_extensions": extensions}),
        warnings,
    )
