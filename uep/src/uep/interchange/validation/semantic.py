"""Editing-semantics validation."""

from __future__ import annotations

import math
from typing import List, Optional
from urllib.parse import unquote

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.enums import GateStatus, MappingStatus
from uep.interchange.model.project import CanonicalProject, ClipItem
from uep.interchange.translation.plan import TranslationDecision, TranslationPlan
from uep.interchange.validation.structural import (
    _canonical_media_uri,
    _has_editorial_items,
    _identity_matched_clip_pairs,
)


class FeatureResult(InteropModel):
    feature: str
    status: GateStatus = GateStatus.UNCHECKED
    detail: str = ""
    source_count: int = 0
    target_count: int = 0


class SemanticReport(InteropModel):
    schema_: str = Field(default="uep.semantic-validation/1", alias="schema")
    status: GateStatus = GateStatus.UNCHECKED
    results: List[FeatureResult] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)

    def recompute(self) -> "SemanticReport":
        if not self.results:
            self.status = GateStatus.UNCHECKED
        elif any(result.status == GateStatus.FAIL for result in self.results):
            self.status = GateStatus.FAIL
        elif all(result.status == GateStatus.PASS for result in self.results):
            self.status = GateStatus.PASS
        else:
            self.status = GateStatus.UNCHECKED
        return self


def _pairs(source: CanonicalProject, target: CanonicalProject) -> List[tuple[Optional[ClipItem], Optional[ClipItem]]]:
    return _identity_matched_clip_pairs(source, target)


class SemanticValidator:
    def validate(
        self,
        plan: TranslationPlan,
        source: Optional[CanonicalProject],
        target: Optional[CanonicalProject],
    ) -> SemanticReport:
        report = SemanticReport()
        if source is None or target is None:
            report.warnings.append("source or target project missing; semantic validation is UNCHECKED")
            return report
        for decision in plan.decisions:
            report.results.append(self._check(decision, source, target))
        return report.recompute()

    def _check(
        self, decision: TranslationDecision, source: CanonicalProject, target: CanonicalProject
    ) -> FeatureResult:
        feature = decision.feature
        if decision.status in (MappingStatus.DROPPED, MappingStatus.BLOCKED, MappingStatus.UNKNOWN):
            return FeatureResult(
                feature=feature,
                status=GateStatus.FAIL,
                detail=f"feature is {decision.status.value}",
                source_count=self._source_count(feature, source),
                target_count=self._target_count(feature, target),
            )
        source_count = self._source_count(feature, source)
        target_count = self._target_count(feature, target)
        if decision.status != MappingStatus.EXACT:
            present = self._presence(feature, source, target, source_count)
            return FeatureResult(
                feature=feature,
                status=GateStatus.PASS if present else GateStatus.FAIL,
                detail=f"strategy {decision.status.value}; presence={present}",
                source_count=source_count,
                target_count=target_count,
            )
        passed, detail = self._exact_check(feature, source, target)
        return FeatureResult(
            feature=feature,
            status=GateStatus.PASS if passed else GateStatus.FAIL,
            detail=detail,
            source_count=source_count,
            target_count=target_count,
        )

    def _source_count(self, feature: str, project: CanonicalProject) -> int:
        return project.feature_inventory().get(feature, 0)

    def _target_count(self, feature: str, project: CanonicalProject) -> int:
        return project.feature_inventory().get(feature, 0)

    def _presence(
        self,
        feature: str,
        source: CanonicalProject,
        target: CanonicalProject,
        source_count: int,
    ) -> bool:
        if source_count == 0:
            return True
        target_count = self._target_count(feature, target)
        if target_count > 0:
            return True
        target_clips = target.all_clips()
        # Approximated clip-level properties are representable when the target
        # keeps the clip, even if the adapter normalizes the value.  The receipt
        # records APPROXIMATED and the warning discloses the difference.
        if feature in ("effect.transform", "effect.crop", "effect.speed", "effect.audio"):
            return bool(target_clips)
        if feature in (
            "effect.effects",
            "effect.color",
            "metadata.vendor",
            "timeline.transitions",
            "effect.keyframes",
        ):
            return bool(target.vendor_extensions)
        if feature == "spatial.camera":
            return bool(target.spatial_trajectories) or bool(target.vendor_extensions)
        if feature in ("effect.caption", "effect.markers", "effect.multicam"):
            return bool(target.vendor_extensions) or any(
                clip.metadata.get("caption") for clip in target_clips
            )
        if feature == "media.assets":
            return bool(target.media_assets)
        return False

    def _exact_check(
        self, feature: str, source: CanonicalProject, target: CanonicalProject
    ) -> tuple[bool, str]:
        if feature == "timeline.tracks":
            source_tracks = source.primary_timeline.tracks if source.primary_timeline else []
            target_tracks = target.primary_timeline.tracks if target.primary_timeline else []
            source_nonempty = sum(1 for track in source_tracks if _has_editorial_items(track))
            target_nonempty = sum(1 for track in target_tracks if _has_editorial_items(track))
            return (
                source_nonempty == target_nonempty,
                f"nonempty tracks source={source_nonempty} target={target_nonempty} "
                f"(totals {len(source_tracks)}/{len(target_tracks)})",
            )
        if feature in ("timeline.clips", "metadata.vendor"):
            source_count = self._source_count(feature, source)
            target_count = self._target_count(feature, target)
            return source_count == target_count, f"source={source_count} target={target_count}"
        if feature == "media.assets":
            source_uris = {_canonical_media_uri(asset.uri) for asset in source.media_assets if asset.uri}
            target_uris = {_canonical_media_uri(asset.uri) for asset in target.media_assets if asset.uri}
            missing = sorted(source_uris - target_uris)
            extra = sorted(target_uris - source_uris)
            return (
                not missing,
                f"source={len(source_uris)} target={len(target_uris)} missing={missing} extra={extra}",
            )
        if feature in ("effect.speed", "effect.transform", "effect.crop", "effect.audio"):
            for source_clip, target_clip in _pairs(source, target):
                if source_clip is None or target_clip is None:
                    return False, "clip count differs"
                if feature == "effect.speed" and (
                    source_clip.speed.ratio != target_clip.speed.ratio
                    or source_clip.speed.reverse != target_clip.speed.reverse
                ):
                    return False, f"speed differs for {source_clip.clip_id}"
                if feature == "effect.transform" and source_clip.transform != target_clip.transform:
                    return False, f"transform differs for {source_clip.clip_id}"
                if feature == "effect.crop" and source_clip.crop != target_clip.crop:
                    return False, f"crop differs for {source_clip.clip_id}"
                if feature == "effect.audio" and source_clip.audio != target_clip.audio:
                    return False, f"audio differs for {source_clip.clip_id}"
            return True, "exact comparison passed"
        if feature == "spatial.camera":
            source_trajectories = source.spatial_trajectories
            target_trajectories = target.spatial_trajectories
            if len(source_trajectories) != len(target_trajectories):
                return (
                    False,
                    f"trajectories source={len(source_trajectories)} target={len(target_trajectories)}",
                )
            for src_traj, dst_traj in zip(source_trajectories, target_trajectories):
                if len(src_traj.keyframes) != len(dst_traj.keyframes):
                    return (
                        False,
                        f"keyframe count differs for {src_traj.trajectory_id}: "
                        f"{len(src_traj.keyframes)} vs {len(dst_traj.keyframes)}",
                    )
                for idx, (src_kf, dst_kf) in enumerate(zip(src_traj.keyframes, dst_traj.keyframes)):
                    if abs(src_kf.media_time_ns - dst_kf.media_time_ns) > 2_000_000:
                        return (
                            False,
                            f"spatial keyframe {idx} time differs: "
                            f"{src_kf.media_time_ns} vs {dst_kf.media_time_ns}",
                        )
                    if abs(src_kf.hfov_rad - dst_kf.hfov_rad) > 0.01:
                        return (
                            False,
                            f"spatial keyframe {idx} fov differs: "
                            f"{src_kf.hfov_rad:.4f} vs {dst_kf.hfov_rad:.4f}",
                        )
                    dot = abs(
                        sum(a * b for a, b in zip(src_kf.quaternion_wxyz, dst_kf.quaternion_wxyz))
                    )
                    src_norm = math.sqrt(sum(a * a for a in src_kf.quaternion_wxyz)) or 1.0
                    dst_norm = math.sqrt(sum(b * b for b in dst_kf.quaternion_wxyz)) or 1.0
                    cos_half = min(1.0, max(0.0, dot / (src_norm * dst_norm)))
                    angle_deg = math.degrees(2.0 * math.acos(cos_half))
                    if angle_deg > 1.0:
                        return (
                            False,
                            f"spatial keyframe {idx} orientation differs by {angle_deg:.2f} deg",
                        )
            return True, f"trajectories source={len(source_trajectories)} target={len(target_trajectories)} verified"
        source_count = self._source_count(feature, source)
        target_count = self._target_count(feature, target)
        return source_count == target_count, f"source={source_count} target={target_count}"
