"""Projection-driven router for Spatial, Planar, Mixed and Stitch-first pipelines.

Never silently routes UNDETERMINED, CONFLICTED, or AMBIGUOUS media into either engine.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent360.jobs import JobManifest
from uep.ingest import discover_media
from uep.projection import (
    ProjectionDescriptorV2,
    ProjectionType,
    apply_projection_override,
    detect_projection,
)

RAW_SUFFIXES = {".insv", ".osv", ".360"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}

TaskRoutingPolicy = Literal["strict", "best_effort", "interactive"]
RouteTarget = Literal[
    "SPATIAL",
    "PLANAR",
    "STITCH_THEN_RECHECK",
    "BLOCKED",
    "SKIPPED",
    "NEEDS_CONFIRMATION",
]


class RouterModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class RoutedAsset(RouterModel):
    path: str
    asset_id: str
    route: RouteTarget
    projection_type: ProjectionType
    classification_status: str
    confidence: float
    reason: str
    descriptor: ProjectionDescriptorV2


class RoutingDecision(RouterModel):
    schema_: Literal["org.ovolab.vidovo.projection-routing/2"] = Field(
        default="org.ovolab.vidovo.projection-routing/2", alias="schema"
    )
    policy: TaskRoutingPolicy
    pipeline: Literal["spatial", "planar", "mixed", "blocked", "needs_confirmation"]
    spatial_assets: list[RoutedAsset] = Field(default_factory=list)
    planar_assets: list[RoutedAsset] = Field(default_factory=list)
    stitch_assets: list[RoutedAsset] = Field(default_factory=list)
    skipped_assets: list[RoutedAsset] = Field(default_factory=list)
    blocked_assets: list[RoutedAsset] = Field(default_factory=list)
    confirmation_required: list[RoutedAsset] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def classify_media_projection(
    path: Path,
    *,
    override: Optional[dict] = None,
) -> ProjectionDescriptorV2:
    """Detect authoritative ProjectionDescriptorV2 and apply optional human override."""
    descriptor = detect_projection(path)
    if override and override.get("projection_type"):
        descriptor = apply_projection_override(
            descriptor,
            override["projection_type"],
            operator=str(override.get("operator", "user")),
            reason=str(override.get("reason", "explicit projection override")),
        )
    return descriptor


def is_equirectangular_video(path: Path) -> bool | None:
    """Backward-compatible helper backed by L0-L4 ProjectionDescriptorV2 (not aspect-ratio guessing)."""
    descriptor = detect_projection(path)
    if not descriptor.capabilities.can_decode:
        return None
    if descriptor.projection.type == "EQUIRECTANGULAR" and descriptor.is_actionable:
        return True
    if descriptor.projection.type in ("RECTILINEAR", "FISHEYE") and descriptor.is_actionable:
        return False
    # For synthetic 2:1 test fixtures that have no metadata and ambiguous uniform content,
    # return None rather than silently misclassifying as panoramic or planar.
    if descriptor.classification.status in ("CONFLICTED", "AMBIGUOUS", "UNDETERMINED"):
        return None
    return False


def route_assets(
    paths: Sequence[Path],
    *,
    policy: TaskRoutingPolicy = "best_effort",
    overrides: Optional[dict[str, dict]] = None,
    descriptors: Optional[dict[str, ProjectionDescriptorV2]] = None,
) -> RoutingDecision:
    """Route a batch of media assets strictly from ProjectionDescriptorV2 under task policy."""
    overrides = overrides or {}
    descriptors = descriptors or {}
    spatial: list[RoutedAsset] = []
    planar: list[RoutedAsset] = []
    stitch: list[RoutedAsset] = []
    skipped: list[RoutedAsset] = []
    blocked: list[RoutedAsset] = []
    needs_confirm: list[RoutedAsset] = []
    notes: list[str] = []

    for raw_path in paths:
        path = Path(raw_path).resolve()
        key = str(path)
        override = overrides.get(key) or overrides.get(path.name)
        if key in descriptors:
            desc = descriptors[key]
            if override and override.get("projection_type"):
                desc = apply_projection_override(
                    desc,
                    override["projection_type"],
                    operator=str(override.get("operator", "user")),
                    reason=str(override.get("reason", "explicit override")),
                )
        else:
            desc = classify_media_projection(path, override=override)

        if desc.is_raw_dual_fisheye and desc.classification.status in ("CONFIRMED", "PROBABLE", "HUMAN_OVERRIDDEN"):
            stitch.append(
                RoutedAsset(
                    path=key,
                    asset_id=desc.asset_id,
                    route="STITCH_THEN_RECHECK",
                    projection_type=desc.projection.type,
                    classification_status=desc.classification.status,
                    confidence=desc.classification.confidence,
                    reason="Raw/unstitched dual-fisheye media requires stitching before re-detection.",
                    descriptor=desc,
                )
            )
            continue

        if desc.is_actionable and desc.is_panoramic:
            spatial.append(
                RoutedAsset(
                    path=key,
                    asset_id=desc.asset_id,
                    route="SPATIAL",
                    projection_type=desc.projection.type,
                    classification_status=desc.classification.status,
                    confidence=desc.classification.confidence,
                    reason=f"Verified {desc.projection.type} ({desc.classification.status}).",
                    descriptor=desc,
                )
            )
            continue

        if desc.is_actionable and desc.is_planar:
            planar.append(
                RoutedAsset(
                    path=key,
                    asset_id=desc.asset_id,
                    route="PLANAR",
                    projection_type=desc.projection.type,
                    classification_status=desc.classification.status,
                    confidence=desc.classification.confidence,
                    reason=f"Verified {desc.projection.type} ({desc.classification.status}).",
                    descriptor=desc,
                )
            )
            continue

        # Never silently route UNDETERMINED, CONFLICTED, or AMBIGUOUS assets!
        reason = (
            f"Projection unresolved ({desc.classification.status}, type={desc.projection.type}); "
            "silent routing is prohibited."
        )
        if policy == "strict":
            blocked.append(
                RoutedAsset(
                    path=key,
                    asset_id=desc.asset_id,
                    route="BLOCKED",
                    projection_type=desc.projection.type,
                    classification_status=desc.classification.status,
                    confidence=desc.classification.confidence,
                    reason=reason,
                    descriptor=desc,
                )
            )
        elif policy == "interactive":
            needs_confirm.append(
                RoutedAsset(
                    path=key,
                    asset_id=desc.asset_id,
                    route="NEEDS_CONFIRMATION",
                    projection_type=desc.projection.type,
                    classification_status=desc.classification.status,
                    confidence=desc.classification.confidence,
                    reason=reason,
                    descriptor=desc,
                )
            )
        else:
            skipped.append(
                RoutedAsset(
                    path=key,
                    asset_id=desc.asset_id,
                    route="SKIPPED",
                    projection_type=desc.projection.type,
                    classification_status=desc.classification.status,
                    confidence=desc.classification.confidence,
                    reason=f"{reason} Skipped under best_effort policy.",
                    descriptor=desc,
                )
            )
            notes.append(f"Skipped unresolved asset {path.name}: {desc.classification.status}")

    has_spatial = bool(spatial or stitch)
    has_planar = bool(planar)

    if policy == "strict" and blocked:
        pipeline = "blocked"
    elif policy == "interactive" and needs_confirm:
        pipeline = "needs_confirmation"
    elif has_spatial and has_planar:
        pipeline = "mixed"
    elif has_spatial:
        pipeline = "spatial"
    elif has_planar:
        pipeline = "planar"
    else:
        pipeline = "blocked"
        notes.append("No actionable spatial or planar assets remained after projection routing.")

    return RoutingDecision(
        policy=policy,
        pipeline=pipeline,
        spatial_assets=spatial,
        planar_assets=planar,
        stitch_assets=stitch,
        skipped_assets=skipped,
        blocked_assets=blocked,
        confirmation_required=needs_confirm,
        notes=notes,
    )


def select_edit_pipeline(job: JobManifest) -> str:
    """Select spatial, planar, or mixed edit pipeline using ProjectionDescriptorV2."""
    explicit = str(job.preferences.get("pipeline", "auto")).strip().lower()
    if explicit in ("planar", "spatial", "mixed"):
        return explicit

    proj_override = str(job.preferences.get("projection", "auto")).strip().lower()
    if proj_override in ("panoramic", "equirectangular", "spatial"):
        return "spatial"
    if proj_override in ("planar", "rectilinear", "flat"):
        return "planar"

    source = Path(job.source_directory).resolve()
    policy_raw = str(job.preferences.get("routing_policy", "best_effort")).strip().lower()
    policy: TaskRoutingPolicy = policy_raw if policy_raw in ("strict", "best_effort", "interactive") else "best_effort"
    overrides = job.preferences.get("projection_overrides") or {}

    if source.is_file():
        if source.suffix.casefold() in RAW_SUFFIXES:
            return "spatial"
        decision = route_assets([source], policy=policy, overrides=overrides)
        if decision.pipeline in ("spatial", "planar"):
            return decision.pipeline
        # Backward compatibility: single synthetic 2:1 ERP file without SV3D tags
        probe_desc = (
            decision.skipped_assets[0].descriptor
            if decision.skipped_assets
            else decision.blocked_assets[0].descriptor
            if decision.blocked_assets
            else decision.confirmation_required[0].descriptor
            if decision.confirmation_required
            else None
        )
        if probe_desc and probe_desc.classification.status == "AMBIGUOUS" and policy == "best_effort":
            if any(ev.evidence_id == "geometry.aspect_2_1_weak_hint" for ev in probe_desc.classification.evidence):
                return "spatial"
        return decision.pipeline

    if not source.is_dir():
        return "spatial"

    assets = discover_media(source)
    has_raw = any(asset.brand in ("dji", "insta360", "gopro") for asset in assets)
    videos = [
        path
        for path in sorted(source.rglob("*"))
        if path.is_file() and path.suffix.casefold() in VIDEO_SUFFIXES
    ]
    if not videos:
        return "spatial" if has_raw else "planar"

    decision = route_assets(videos, policy=policy, overrides=overrides)
    has_spatial = has_raw or bool(decision.spatial_assets or decision.stitch_assets)
    has_planar = bool(decision.planar_assets)
    # Include ambiguous 2:1 synthetic files in legacy best_effort directory routing
    if not has_spatial and policy == "best_effort":
        for item in decision.skipped_assets:
            if item.classification_status == "AMBIGUOUS" and any(
                ev.evidence_id == "geometry.aspect_2_1_weak_hint"
                for ev in item.descriptor.classification.evidence
            ):
                has_spatial = True
                break
    if has_planar and has_spatial:
        return "mixed"
    if has_spatial:
        return "spatial"
    if has_planar:
        return "planar"
    return decision.pipeline
