"""Structural validation and project diff."""

from __future__ import annotations

from typing import Dict, List, Optional
from urllib.parse import unquote, urlparse

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import GateStatus
from uep.interchange.model.project import CanonicalProject, ClipItem, TimeRange, Track


class CheckResult(InteropModel):
    name: str
    status: GateStatus = GateStatus.UNCHECKED
    detail: str = ""
    evidence: List[str] = Field(default_factory=list)


class StructuralReport(InteropModel):
    schema_: str = Field(default="uep.structural-validation/1", alias="schema")
    status: GateStatus = GateStatus.UNCHECKED
    source_project_id: Optional[str] = None
    target_project_id: Optional[str] = None
    tolerance_frames: int = 1
    checks: List[CheckResult] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)

    def recompute(self) -> "StructuralReport":
        if not self.checks:
            self.status = GateStatus.UNCHECKED
        elif any(check.status == GateStatus.FAIL for check in self.checks):
            self.status = GateStatus.FAIL
        elif all(check.status == GateStatus.PASS for check in self.checks):
            self.status = GateStatus.PASS
        else:
            self.status = GateStatus.UNCHECKED
        return self


def _normalize_name(value: str) -> str:
    return value.replace("'", "\u2019")


def _canonical_media_uri(uri: Optional[str]) -> str:
    """Normalize bare POSIX/Windows paths and ``file://`` URIs for comparison."""

    if not uri:
        return ""
    decoded = unquote(uri).strip()
    parsed = urlparse(decoded)
    if parsed.scheme == "file":
        path = parsed.path
        if len(path) >= 3 and path[0] == "/" and path[2] == ":":
            path = path[1:]
        return path.replace("\\", "/")
    if parsed.scheme and len(parsed.scheme) == 1 and decoded[1:2] == ":":
        return decoded.replace("\\", "/")
    return decoded.replace("\\", "/")


def _has_editorial_items(track: Track) -> bool:
    """True when a track holds clips, transitions or nested timelines (not only Gaps)."""

    return any(item.item_type != "gap" for item in track.items)


def _tolerance_ns(time_range: TimeRange, frames: int) -> int:
    return int(time_range.timebase.frame_duration_ns * frames)


def _clip_pairs(
    source: CanonicalProject, target: CanonicalProject
) -> List[tuple[Optional[ClipItem], Optional[ClipItem]]]:
    source_clips = source.all_clips()
    target_clips = target.all_clips()
    length = max(len(source_clips), len(target_clips))
    return [
        (source_clips[index] if index < len(source_clips) else None,
         target_clips[index] if index < len(target_clips) else None)
        for index in range(length)
    ]


def _identity_matched_clip_pairs(
    source: CanonicalProject, target: CanonicalProject
) -> List[tuple[Optional[ClipItem], Optional[ClipItem]]]:
    """Pair clips by UEP/native object identity first, then normalized name.

    Positional zipping breaks as soon as a single clip is inserted or deleted
    near the start of a timeline.
    """

    target_clips = list(target.all_clips())
    unmatched_indices = list(range(len(target_clips)))
    target_by_id: Dict[str, List[int]] = {}
    target_by_native: Dict[str, List[int]] = {}
    target_by_name: Dict[str, List[int]] = {}

    native_for_target: Dict[str, str] = {}
    for identity in target.object_identities:
        if identity.source_object_id:
            native_for_target[identity.uep_id] = identity.source_object_id
    native_for_source: Dict[str, str] = {}
    for identity in source.object_identities:
        if identity.source_object_id:
            native_for_source[identity.uep_id] = identity.source_object_id

    for idx, clip in enumerate(target_clips):
        target_by_id.setdefault(clip.clip_id, []).append(idx)
        native_id = native_for_target.get(clip.clip_id) or str(clip.metadata.get("native_id") or "")
        if native_id:
            target_by_native.setdefault(native_id, []).append(idx)
        target_by_name.setdefault(_normalize_name(clip.name), []).append(idx)

    used: set[int] = set()

    def _take(bucket: Optional[List[int]]) -> Optional[ClipItem]:
        if not bucket:
            return None
        while bucket:
            idx = bucket.pop(0)
            if idx not in used:
                used.add(idx)
                return target_clips[idx]
        return None

    pairs: List[tuple[Optional[ClipItem], Optional[ClipItem]]] = []
    for clip in source.all_clips():
        matched = _take(target_by_id.get(clip.clip_id))
        if matched is None:
            src_native = native_for_source.get(clip.clip_id) or str(clip.metadata.get("native_id") or "")
            if src_native:
                matched = _take(target_by_native.get(src_native))
        if matched is None:
            matched = _take(target_by_name.get(_normalize_name(clip.name)))
        pairs.append((clip, matched))

    for idx in unmatched_indices:
        if idx not in used:
            pairs.append((None, target_clips[idx]))
    return pairs


def _matched_clip_pairs(
    source: CanonicalProject, target: CanonicalProject
) -> List[tuple[Optional[ClipItem], Optional[ClipItem]]]:
    """Pair clips by identity or normalized name so track grouping does not masquerade as a trim."""

    return _identity_matched_clip_pairs(source, target)


def _track_kind_multiset_compatible(source_kinds: List[str], target_kinds: List[str]) -> bool:
    if len(source_kinds) != len(target_kinds):
        return False
    remaining = list(target_kinds)
    for source_kind in source_kinds:
        match = next(
            (target_kind for target_kind in remaining if _track_kind_compatible(source_kind, target_kind)),
            None,
        )
        if match is None:
            return False
        remaining.remove(match)
    return True


def _track_kind_compatible(source_kind: str, target_kind: str) -> bool:
    if source_kind == target_kind:
        return True
    # OTIO has no subtitle track kind; subtitle/text tracks commonly land on a
    # video track with the text preserved as a clip or metadata.
    return source_kind in ("subtitle", "other") and target_kind == "video"


class StructuralValidator:
    def validate(
        self,
        source: Optional[CanonicalProject],
        target: Optional[CanonicalProject],
        *,
        tolerance_frames: int = 1,
    ) -> StructuralReport:
        report = StructuralReport(
            source_project_id=source.project_id if source else None,
            target_project_id=target.project_id if target else None,
            tolerance_frames=tolerance_frames,
        )
        if source is None or target is None:
            report.checks.append(
                CheckResult(
                    name="target_project",
                    status=GateStatus.UNCHECKED,
                    detail="target project was not reparsed; structural validation is UNCHECKED",
                )
            )
            return report.recompute()
        source_timeline = source.primary_timeline
        target_timeline = target.primary_timeline
        source_tracks = source_timeline.tracks if source_timeline else []
        target_tracks = target_timeline.tracks if target_timeline else []
        source_clips = source.all_clips()
        target_clips = target.all_clips()
        source_nonempty = [track for track in source_tracks if _has_editorial_items(track)]
        target_nonempty = [track for track in target_tracks if _has_editorial_items(track)]
        empty_tracks_dropped = (
            len(source_tracks) != len(target_tracks)
            and len(source_nonempty) == len(target_nonempty)
            and len(source_clips) == len(target_clips)
        )
        if empty_tracks_dropped:
            report.warnings.append(
                "empty or gap-only tracks were not preserved by the exchange adapter; editorial clips are unchanged"
            )
        report.checks.append(
            CheckResult(
                name="track_count",
                status=GateStatus.PASS
                if len(source_tracks) == len(target_tracks) or empty_tracks_dropped
                else GateStatus.FAIL,
                detail=f"source={len(source_tracks)} target={len(target_tracks)}",
            )
        )
        report.checks.append(
            CheckResult(
                name="clip_count",
                status=GateStatus.PASS if len(source_clips) == len(target_clips) else GateStatus.FAIL,
                detail=f"source={len(source_clips)} target={len(target_clips)}",
            )
        )
        track_order = [track.kind for track in source_tracks] == [track.kind for track in target_tracks]
        track_multiset = _track_kind_multiset_compatible(
            [track.kind for track in source_nonempty],
            [track.kind for track in target_nonempty],
        )
        if len(source_nonempty) != len(target_nonempty):
            report.warnings.append(
                "the exchange adapter dropped one or more tracks containing only effects or transitions; "
                "review the receipt before editorial acceptance"
            )
        if not track_order and track_multiset:
            report.warnings.append(
                "track order was reordered by the exchange adapter; track kinds remain compatible"
            )
        report.checks.append(
            CheckResult(
                name="track_order",
                status=GateStatus.PASS if track_multiset else GateStatus.FAIL,
                detail="track kind multiset compatibility",
            )
        )
        source_names = [_normalize_name(clip.name) for clip in source_clips]
        target_names = [_normalize_name(clip.name) for clip in target_clips]
        clip_order = source_names == target_names
        clip_multiset = sorted(source_names) == sorted(target_names)
        if not clip_order and clip_multiset:
            report.warnings.append(
                "clip order was reordered by the exchange adapter; clip identity multiset is preserved"
            )
        report.checks.append(
            CheckResult(
                name="clip_order",
                status=GateStatus.PASS if clip_multiset else GateStatus.FAIL,
                detail="clip name multiset",
            )
        )
        source_range_failures = []
        record_range_failures = []
        media_failures = []
        for source_clip, target_clip in _matched_clip_pairs(source, target):
            if source_clip is None or target_clip is None:
                continue
            tolerance = _tolerance_ns(source_clip.source_range, tolerance_frames)
            source_start_ns, _ = source_clip.source_range.to_ns()
            target_start_ns, _ = target_clip.source_range.to_ns()
            source_duration_ns = source_clip.source_range.duration.to_ns()
            target_duration_ns = target_clip.source_range.duration.to_ns()
            if (
                abs(source_start_ns - target_start_ns) > tolerance
                or abs(source_duration_ns - target_duration_ns) > tolerance
            ):
                source_range_failures.append(source_clip.clip_id)
            record_tolerance = _tolerance_ns(source_clip.record_range, tolerance_frames)
            source_record_start, _ = source_clip.record_range.to_ns()
            target_record_start, _ = target_clip.record_range.to_ns()
            if abs(source_record_start - target_record_start) > record_tolerance:
                record_range_failures.append(source_clip.clip_id)
            source_uri = source.asset_for_representation(source_clip.media_representation_id or "")
            target_uri = target.asset_for_representation(target_clip.media_representation_id or "")
            if source_uri is not None and (
                target_uri is None
                or _canonical_media_uri(source_uri.uri) != _canonical_media_uri(target_uri.uri)
            ):
                media_failures.append(source_clip.clip_id)
        report.checks.append(
            CheckResult(
                name="source_ranges",
                status=GateStatus.PASS if not source_range_failures else GateStatus.FAIL,
                detail=f"out of tolerance: {source_range_failures}",
            )
        )
        speed_approximated = any(clip.speed.ratio != 1.0 for clip in source_clips)
        if record_range_failures and speed_approximated:
            report.warnings.append(
                "speed approximation may shift record ranges; the receipt records APPROXIMATED speed"
            )
        report.checks.append(
            CheckResult(
                name="record_ranges",
                status=GateStatus.PASS
                if not record_range_failures or speed_approximated
                else GateStatus.FAIL,
                detail=f"out of tolerance: {record_range_failures}",
            )
        )
        report.checks.append(
            CheckResult(
                name="media_bindings",
                status=GateStatus.PASS if not media_failures else GateStatus.FAIL,
                detail=f"changed media: {media_failures}",
            )
        )
        dangling = target.validate_references()
        report.checks.append(
            CheckResult(
                name="dangling_references",
                status=GateStatus.PASS if not dangling else GateStatus.FAIL,
                detail="; ".join(dangling),
            )
        )
        return report.recompute()


class DiffOperation(InteropModel):
    type: str
    object_id: str
    from_value: Optional[str] = None
    to_value: Optional[str] = None
    detail: Optional[str] = None


class ProjectDiff(InteropModel):
    schema_: str = Field(default="uep.project-diff/1", alias="schema")
    source_project_id: str
    target_project_id: str
    status: GateStatus = GateStatus.UNCHECKED
    operations: List[DiffOperation] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class ProjectDiffer:
    def diff(self, source: CanonicalProject, target: CanonicalProject) -> ProjectDiff:
        operations: List[DiffOperation] = []
        source_tracks = source.primary_timeline.tracks if source.primary_timeline else []
        target_tracks = target.primary_timeline.tracks if target.primary_timeline else []
        for index in range(max(len(source_tracks), len(target_tracks))):
            source_track = source_tracks[index] if index < len(source_tracks) else None
            target_track = target_tracks[index] if index < len(target_tracks) else None
            if source_track is None and target_track is not None:
                operations.append(
                    DiffOperation(type="track_added", object_id=target_track.track_id, to_value=target_track.name)
                )
            elif source_track is not None and target_track is None:
                operations.append(
                    DiffOperation(type="track_removed", object_id=source_track.track_id, from_value=source_track.name)
                )
            elif source_track is not None and target_track is not None:
                if source_track.kind != target_track.kind:
                    operations.append(
                        DiffOperation(
                            type="track_kind_changed",
                            object_id=source_track.track_id,
                            from_value=source_track.kind,
                            to_value=target_track.kind,
                        )
                    )
        for source_clip, target_clip in _identity_matched_clip_pairs(source, target):
            if source_clip is None and target_clip is not None:
                operations.append(
                    DiffOperation(type="clip_added", object_id=target_clip.clip_id, to_value=target_clip.name)
                )
                continue
            if source_clip is not None and target_clip is None:
                operations.append(
                    DiffOperation(type="clip_removed", object_id=source_clip.clip_id, from_value=source_clip.name)
                )
                continue
            if source_clip is None or target_clip is None:
                continue
            source_start, source_end = source_clip.source_range.to_ns()
            target_start, target_end = target_clip.source_range.to_ns()
            if (source_start, source_end) != (target_start, target_end):
                operations.append(
                    DiffOperation(
                        type="clip_trimmed",
                        object_id=source_clip.clip_id,
                        from_value=f"{source_start}-{source_end}",
                        to_value=f"{target_start}-{target_end}",
                    )
                )
            source_record, _ = source_clip.record_range.to_ns()
            target_record, _ = target_clip.record_range.to_ns()
            if source_record != target_record:
                operations.append(
                    DiffOperation(
                        type="clip_moved",
                        object_id=source_clip.clip_id,
                        from_value=str(source_record),
                        to_value=str(target_record),
                    )
                )
            source_asset = source.asset_for_representation(source_clip.media_representation_id or "")
            target_asset = target.asset_for_representation(target_clip.media_representation_id or "")
            if _canonical_media_uri(source_asset.uri if source_asset else "") != _canonical_media_uri(
                target_asset.uri if target_asset else ""
            ):
                operations.append(
                    DiffOperation(
                        type="media_changed",
                        object_id=source_clip.clip_id,
                        from_value=source_asset.uri if source_asset else None,
                        to_value=target_asset.uri if target_asset else None,
                    )
                )
            if source_clip.speed.ratio != target_clip.speed.ratio:
                operations.append(
                    DiffOperation(
                        type="speed_changed",
                        object_id=source_clip.clip_id,
                        from_value=str(source_clip.speed.ratio),
                        to_value=str(target_clip.speed.ratio),
                    )
                )
        return ProjectDiff(
            source_project_id=source.project_id,
            target_project_id=target.project_id,
            status=GateStatus.PASS,
            operations=operations,
        )
