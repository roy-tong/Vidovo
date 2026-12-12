"""Spatial delivery levels for panoramic projects (SPATIAL-INT-001 / SPATIAL-INT-002).

E1 is a baked planar project: the panorama is reprojected through the virtual
camera into ordinary planar MP4 video with optional handles, while keeping the
original spherical media reference and UEP camera trajectory in metadata.
E2 keeps the spherical source and compiles the camera trajectory into target
reframe parameters (yaw/pitch/roll/FOV curves).
E3 keeps the complete UEP project for further work in Vidovo.

When a local equirectangular source file (`.mp4`, `.mov`, `.png`, `.jpg`, `.jpeg`)
is available and E1 baking is enabled, this module invokes UEP's deterministic
equirectangular renderer (`uep.stream_render` / `uep.render`).  When the source
file is absent or requires a proprietary camera SDK (`.insv`/`.osv`), the bake
request stays ``UNCHECKED`` and is disclosed rather than fabricated.
"""

from __future__ import annotations

import hashlib
import json
import math
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from pydantic import Field

from uep.interchange.adapters.base import AdapterCapabilities
from uep.interchange.model.base import InteropModel
from uep.interchange.model.project import (
    CameraTrajectory,
    CanonicalProject,
    ClipItem,
    Effect,
    Keyframe,
    KeyframeCurve,
    MediaAsset,
    MediaRepresentation,
    OpaquePayload,
    TimeRange,
    TimeValue,
    Timebase,
    VendorExtension,
)

from uep.interchange.spatial_stitch import (
    RAW_SPHERICAL_SUFFIXES,
    stitch_raw_spherical_to_equirect,
)

_IMAGE_EQUIRECT_SUFFIXES = {".png", ".jpg", ".jpeg"}
_VIDEO_EQUIRECT_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv"}


class SpatialDeliveryLevel(str, Enum):
    E1 = "E1"
    E2 = "E2"
    E3 = "E3"


class SpatialDeliveryPlan(InteropModel):
    schema_: str = Field(default="uep.spatial-delivery-plan/1", alias="schema")
    level: SpatialDeliveryLevel
    target_application: str
    trajectory_count: int = 0
    requires_bake: bool = False
    baked_count: int = 0
    reason: str = ""
    warnings: List[str] = Field(default_factory=list)


class E1BakeRequest(InteropModel):
    schema_: str = Field(default="uep.e1-bake-request/1", alias="schema")
    project_id: str
    trajectory_id: str
    source_uri: Optional[str] = None
    output_path: Optional[str] = None
    output_sha256: Optional[str] = None
    render_recipe_sha256: Optional[str] = None
    frame_count: int = 0
    handle_before_ns: int = 0
    handle_after_ns: int = 0
    status: str = "UNCHECKED"
    note: str = "E1 baking requires a local equirectangular source; missing or proprietary raw sources stay UNCHECKED"


class E2ReframeCompilation(InteropModel):
    schema_: str = Field(default="uep.e2-reframe/1", alias="schema")
    trajectory_id: str
    target_application: str
    effect_name: str
    parameter_convention: str
    curves: List[KeyframeCurve] = Field(default_factory=list)
    host_verified: bool = False
    warnings: List[str] = Field(default_factory=list)


class E1BakeExecution(InteropModel):
    project: CanonicalProject
    plan: SpatialDeliveryPlan
    requests: List[E1BakeRequest] = Field(default_factory=list)
    baked_files: Dict[str, Path] = Field(default_factory=dict)
    warnings: List[str] = Field(default_factory=list)


def _quaternion_to_euler_deg(quaternion_wxyz: List[float]) -> Tuple[float, float, float]:
    """Invert UEP's Y(yaw) * X(pitch) * Z(roll) intrinsic rotation convention."""

    from uep.spatial import quaternion_to_matrix

    m = quaternion_to_matrix(quaternion_wxyz)
    sin_pitch = max(-1.0, min(1.0, float(-m[1, 2])))
    pitch = math.asin(sin_pitch)
    if abs(math.cos(pitch)) > 1e-6:
        yaw = math.atan2(float(m[0, 2]), float(m[2, 2]))
        roll = math.atan2(float(m[1, 0]), float(m[1, 1]))
    else:
        yaw = math.atan2(float(-m[2, 0]), float(m[0, 0]))
        roll = 0.0
    return math.degrees(yaw), math.degrees(pitch), math.degrees(roll)


def _path_from_uri(uri: Optional[str]) -> Optional[Path]:
    if not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return Path(unquote(parsed.path))
    if parsed.scheme in ("", "relative"):
        return Path(uri)
    return None


def plan_spatial_delivery(
    project: CanonicalProject,
    target_capabilities: AdapterCapabilities,
) -> Optional[SpatialDeliveryPlan]:
    if not project.spatial_trajectories:
        return None
    target_support = target_capabilities.feature_support.get("spatial.camera", "UNKNOWN")
    reframe_support = target_capabilities.feature_support.get("spatial.reframe", "UNKNOWN")
    if target_support == "EXACT":
        return SpatialDeliveryPlan(
            level=SpatialDeliveryLevel.E2,
            target_application=target_capabilities.application,
            trajectory_count=len(project.spatial_trajectories),
            requires_bake=False,
            reason="target supports native panoramic reframe parameters",
            warnings=[],
        )
    if target_support == "BAKED" or reframe_support == "BAKED":
        return SpatialDeliveryPlan(
            level=SpatialDeliveryLevel.E1,
            target_application=target_capabilities.application,
            trajectory_count=len(project.spatial_trajectories),
            requires_bake=True,
            reason="target cannot express the virtual camera natively; E1 baked planar delivery is required",
            warnings=[
                "E1 planar baking is required for this flat target; when local equirectangular media is absent, the bake request stays UNCHECKED",
                "the spherical source and camera trajectory remain preserved in UEP metadata",
            ],
        )
    return SpatialDeliveryPlan(
        level=SpatialDeliveryLevel.E3,
        target_application=target_capabilities.application,
        trajectory_count=len(project.spatial_trajectories),
        requires_bake=False,
        reason="target has no verified spatial expression; keep the complete UEP project",
        warnings=[
            "target spatial support is UNKNOWN; do not claim a native reframe or a baked planar render"
        ],
    )


def build_e1_bake_requests(
    project: CanonicalProject,
    output_directory: Path,
    *,
    handle_ns: int = 0,
) -> List[E1BakeRequest]:
    requests: List[E1BakeRequest] = []
    for index, trajectory in enumerate(project.spatial_trajectories):
        asset_uri = project.media_assets[0].uri if project.media_assets else None
        requests.append(
            E1BakeRequest(
                project_id=project.project_id,
                trajectory_id=trajectory.trajectory_id,
                source_uri=asset_uri,
                output_path=str(output_directory / f"e1_{index:04d}.mp4"),
                handle_before_ns=handle_ns,
                handle_after_ns=handle_ns,
            )
        )
    return requests


def compile_e2_reframe_parameters(
    trajectory: CameraTrajectory,
    target_application: str,
) -> E2ReframeCompilation:
    """Compile a UEP quaternion/FOV trajectory into target reframe keyframe curves."""

    app = target_application.lower()
    if app in ("premiere", "fcp7-xml"):
        effect_name = "VR Rotate Sphere"
        convention = "premiere_vr_rotate_sphere_deg"
        param_names = ("Pan (Yaw)", "Tilt (Pitch)", "Roll", "Horizontal FOV")
    elif app == "resolve":
        effect_name = "Reframe360"
        convention = "resolve_reframe360_deg"
        param_names = ("Yaw", "Pitch", "Roll", "Field of View")
    elif app in ("final-cut", "fcpxml"):
        effect_name = "360 Orientation"
        convention = "fcpx_360_orientation_deg"
        param_names = ("Pan", "Tilt", "Roll", "FOV")
    elif app in ("insta360", "dji"):
        effect_name = "Spatial Camera"
        convention = f"{app}_spherical_deg"
        param_names = ("yaw", "pitch", "roll", "fov")
    else:
        effect_name = "UEP Spatial Reframe"
        convention = "uep_euler_deg"
        param_names = ("yaw_deg", "pitch_deg", "roll_deg", "hfov_deg")

    timebase = Timebase(num=1_000_000)  # microsecond precision
    yaw_kfs: List[Keyframe] = []
    pitch_kfs: List[Keyframe] = []
    roll_kfs: List[Keyframe] = []
    fov_kfs: List[Keyframe] = []
    for kf in trajectory.keyframes:
        yaw_deg, pitch_deg, roll_deg = _quaternion_to_euler_deg(kf.quaternion_wxyz)
        fov_deg = math.degrees(kf.hfov_rad)
        t_val = TimeValue(value=int(round(kf.media_time_ns / 1000)), timebase=timebase)
        yaw_kfs.append(Keyframe(time=t_val, value=round(yaw_deg, 4), interpolation="linear"))
        pitch_kfs.append(Keyframe(time=t_val, value=round(pitch_deg, 4), interpolation="linear"))
        roll_kfs.append(Keyframe(time=t_val, value=round(roll_deg, 4), interpolation="linear"))
        fov_kfs.append(Keyframe(time=t_val, value=round(fov_deg, 4), interpolation="linear"))

    curves = [
        KeyframeCurve(property=param_names[0], keyframes=yaw_kfs),
        KeyframeCurve(property=param_names[1], keyframes=pitch_kfs),
        KeyframeCurve(property=param_names[2], keyframes=roll_kfs),
        KeyframeCurve(property=param_names[3], keyframes=fov_kfs),
    ]
    return E2ReframeCompilation(
        trajectory_id=trajectory.trajectory_id,
        target_application=target_application,
        effect_name=effect_name,
        parameter_convention=convention,
        curves=curves,
        host_verified=False,
        warnings=[
            f"E2 reframe parameters compiled for {target_application} ({effect_name}); host verification remains UNCHECKED"
        ],
    )


def apply_e2_reframe(
    project: CanonicalProject, target_application: str
) -> Tuple[CanonicalProject, List[E2ReframeCompilation]]:
    """Attach compiled E2 reframe keyframe curves onto clips referencing spherical trajectories."""

    if not project.spatial_trajectories:
        return project, []
    compilations = [
        compile_e2_reframe_parameters(traj, target_application)
        for traj in project.spatial_trajectories
    ]
    comp_by_id = {comp.trajectory_id: comp for comp in compilations}
    default_comp = compilations[0]
    new_timelines = []
    for timeline in project.timelines:
        new_tracks = []
        for track in timeline.tracks:
            new_items = []
            for item in track.items:
                if isinstance(item, ClipItem) and track.kind == "video":
                    traj_id = str(item.metadata.get("trajectory_id") or "")
                    comp = comp_by_id.get(traj_id, default_comp)
                    effect = Effect(
                        effect_id=f"e2_{comp.trajectory_id}",
                        name=comp.effect_name,
                        effect_type="spatial.reframe",
                        vendor=target_application,
                        parameters={
                            "convention": comp.parameter_convention,
                            "trajectory_id": comp.trajectory_id,
                            "host_verified": False,
                        },
                        keyframes=comp.curves,
                    )
                    effects = [*item.effects, effect]
                    new_items.append(item.model_copy(update={"effects": effects}))
                else:
                    new_items.append(item)
            new_tracks.append(track.model_copy(update={"items": new_items}))
        new_timelines.append(timeline.model_copy(update={"tracks": new_tracks}))
    return project.model_copy(update={"timelines": new_timelines}), compilations


def _build_virtual_camera(trajectory: CameraTrajectory):
    from uep.spatial import VirtualCamera, VirtualCameraKeyframe

    seen: Dict[int, VirtualCameraKeyframe] = {}
    for kf in sorted(trajectory.keyframes, key=lambda item: item.media_time_ns):
        seen[kf.media_time_ns] = VirtualCameraKeyframe(
            media_time_ns=kf.media_time_ns,
            quaternion_wxyz=list(kf.quaternion_wxyz),
            hfov_rad=max(0.05, min(math.pi - 0.05, kf.hfov_rad)),
        )
    keyframes = [seen[t] for t in sorted(seen)]
    if not keyframes:
        keyframes = [
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=[1.0, 0.0, 0.0, 0.0],
                hfov_rad=math.radians(90.0),
            )
        ]
    return VirtualCamera(
        camera_id=trajectory.trajectory_id,
        reference_frame=trajectory.coordinate_frame or "stabilized_sphere",
        keyframes=keyframes,
    )


def execute_e1_bake(
    project: CanonicalProject,
    plan: SpatialDeliveryPlan,
    staging_directory: Path,
    *,
    final_package_root: Optional[Path] = None,
    render_media: bool = True,
    handle_ns: int = 0,
    output_width: int = 640,
    output_height: int = 360,
) -> E1BakeExecution:
    """Plan and (when local equirectangular media is present) execute E1 planar baking.

    If local equirectangular `.mp4`/`.mov` or `.png`/`.jpg` media exists, this
    renders a real planar MP4 with handles via UEP's deterministic renderer,
    rebinds the flat target clip to that baked MP4, and preserves the original
    spherical media and camera trajectory inside ``vendor_extensions``.
    """

    requests = build_e1_bake_requests(project, staging_directory, handle_ns=handle_ns)
    if not render_media or plan.level != SpatialDeliveryLevel.E1:
        return E1BakeExecution(
            project=project,
            plan=plan,
            requests=requests,
            warnings=list(plan.warnings),
        )

    from uep.media import EquirectangularSphericalStream
    from uep.project import RenderRecipe, model_sha256, sha256_file
    from uep.render import render_shot
    from uep.stream_render import render_stream_shot

    baked_files: Dict[str, Path] = {}
    updated_requests: List[E1BakeRequest] = []
    warnings: List[str] = []
    assets_by_id = {asset.asset_id: asset for asset in project.media_assets}
    reps_by_id = {rep.representation_id: rep for rep in project.media_representations}
    clips = project.all_clips()
    primary_clip = clips[0] if clips else None
    fps_tb = (
        project.primary_timeline.frame_rate
        if project.primary_timeline and project.primary_timeline.frame_rate
        else Timebase(num=30)
    )
    # Tick-based clocks (microseconds/nanoseconds/Premiere ticks) are not video FPS;
    # fall back to asset frame_rate or 30 fps when rate exceeds 240 fps.
    if fps_tb.rate > 240.0 or fps_tb.rate <= 0.0:
        asset_rate = next(
            (a.frame_rate for a in project.media_assets if a.frame_rate and 0.0 < a.frame_rate.rate <= 240.0),
            None,
        )
        fps_tb = asset_rate or Timebase(num=30)
    fps_num = max(1, fps_tb.num)
    fps_den = max(1, fps_tb.den)

    new_assets = list(project.media_assets)
    new_reps = list(project.media_representations)
    preserved_payloads: List[OpaquePayload] = []
    rebound_clip_map: Dict[str, Tuple[str, int, int]] = {}  # clip_id -> (new_rep_id, handle_before_ns, baked_duration_ns)

    for index, (trajectory, request) in enumerate(zip(project.spatial_trajectories, requests)):
        clip = next(
            (c for c in clips if c.metadata.get("trajectory_id") == trajectory.trajectory_id),
            clips[index] if index < len(clips) else primary_clip,
        )
        asset: Optional[MediaAsset] = None
        if clip and clip.media_representation_id:
            asset = project.asset_for_representation(clip.media_representation_id)
        if asset is None and project.media_assets:
            asset = project.media_assets[0]
        source_path = _path_from_uri(asset.uri) if asset else None
        if source_path is None or not source_path.is_file():
            updated_requests.append(
                request.model_copy(
                    update={
                        "status": "UNCHECKED",
                        "note": "spherical source file is not present locally; E1 bake not executed",
                    }
                )
            )
            warnings.append(
                f"E1 bake skipped for {trajectory.trajectory_id}: local source file not found ({request.source_uri})"
            )
            continue

        suffix = source_path.suffix.lower()
        if (
            suffix not in _IMAGE_EQUIRECT_SUFFIXES
            and suffix not in _VIDEO_EQUIRECT_SUFFIXES
            and suffix not in RAW_SPHERICAL_SUFFIXES
        ):
            updated_requests.append(
                request.model_copy(
                    update={
                        "status": "UNCHECKED",
                        "note": f"source format {suffix} requires an external stitching SDK before E1 baking",
                    }
                )
            )
            warnings.append(
                f"E1 bake skipped for {trajectory.trajectory_id}: unsupported raw spherical container {suffix}"
            )
            continue

        if clip is not None:
            start_ns, end_ns = clip.source_range.to_ns()
        else:
            start_ns = 0
            end_ns = max(
                1_000_000_000,
                max((kf.media_time_ns for kf in trajectory.keyframes), default=1_000_000_000),
            )
        if end_ns <= start_ns:
            end_ns = start_ns + 1_000_000_000

        camera = _build_virtual_camera(trajectory)
        source_hash = sha256_file(source_path)
        camera_hash = model_sha256(camera)
        effective_handle_before = min(handle_ns, start_ns)
        effective_handle_after = handle_ns

        output_rel = f"media/baked/e1_{index:04d}.mp4"
        output_path = staging_directory / f"e1_{index:04d}.mp4"
        staging_directory.mkdir(parents=True, exist_ok=True)

        render_source_path = source_path
        render_suffix = suffix
        render_backend = "uep.stream_render"
        stitched_offset_ns = 0
        if suffix in RAW_SPHERICAL_SUFFIXES:
            from uep.backends import BackendUnavailable

            try:
                render_source_path, render_backend, stitched_offset_ns = stitch_raw_spherical_to_equirect(
                    source_path,
                    start_ns=start_ns,
                    end_ns=end_ns,
                    handle_before_ns=effective_handle_before,
                    handle_after_ns=effective_handle_after,
                    fps_num=fps_num,
                    fps_den=fps_den,
                    work_dir=staging_directory / "_stitched",
                    index=index,
                )
                render_suffix = ".mp4"
                source_hash = sha256_file(render_source_path)
            except BackendUnavailable as exc:
                updated_requests.append(
                    request.model_copy(
                        update={
                            "status": "UNCHECKED",
                            "note": f"raw spherical stitching backend unavailable for {suffix}: {exc}",
                        }
                    )
                )
                warnings.append(
                    f"E1 bake skipped for {trajectory.trajectory_id}: {exc}"
                )
                continue
            except Exception as exc:  # noqa: BLE001 - stitch backend boundary
                updated_requests.append(
                    request.model_copy(
                        update={
                            "status": "FAIL",
                            "note": f"raw spherical stitch failed for {suffix}: {exc}",
                        }
                    )
                )
                warnings.append(
                    f"E1 stitch failed for {trajectory.trajectory_id}: {exc}"
                )
                continue

        try:
            if render_suffix in _VIDEO_EQUIRECT_SUFFIXES:
                stream = EquirectangularSphericalStream(render_source_path)
                rel_start_ns = max(0, start_ns - stitched_offset_ns)
                rel_end_ns = max(rel_start_ns + 1, end_ns - stitched_offset_ns)
                if rel_start_ns >= stream.duration_ns:
                    rel_start_ns = 0
                clamped_end = min(rel_end_ns, stream.duration_ns)
                if clamped_end <= rel_start_ns:
                    clamped_end = stream.duration_ns
                eff_before = min(effective_handle_before, rel_start_ns)
                max_after = max(0, stream.duration_ns - clamped_end)
                eff_after = min(effective_handle_after, max_after)
                if stitched_offset_ns > 0:
                    shifted_kfs = [
                        kf.model_copy(update={"media_time_ns": max(0, kf.media_time_ns - stitched_offset_ns)})
                        for kf in camera.keyframes
                    ]
                    camera = camera.model_copy(update={"keyframes": shifted_kfs})
                    camera_hash = model_sha256(camera)
                recipe = RenderRecipe(
                    recipe_id=f"e1_recipe_{index:04d}",
                    asset_id=asset.asset_id if asset else f"asset_{index}",
                    asset_sha256=source_hash,
                    camera_id=camera.camera_id,
                    virtual_camera_sha256=camera_hash,
                    source_range_ns=(rel_start_ns, clamped_end),
                    handle_before_ns=eff_before,
                    handle_after_ns=eff_after,
                    output_width=output_width,
                    output_height=output_height,
                    frame_rate_num=fps_num,
                    frame_rate_den=fps_den,
                    backend=render_backend,
                    backend_version="1.0",
                )
                render_result = render_stream_shot(stream, camera, recipe, output_path)
                effective_handle_before = eff_before
                effective_handle_after = eff_after
            else:
                recipe = RenderRecipe(
                    recipe_id=f"e1_recipe_{index:04d}",
                    asset_id=asset.asset_id if asset else f"asset_{index}",
                    asset_sha256=source_hash,
                    camera_id=camera.camera_id,
                    virtual_camera_sha256=camera_hash,
                    source_range_ns=(start_ns, end_ns),
                    handle_before_ns=effective_handle_before,
                    handle_after_ns=effective_handle_after,
                    output_width=output_width,
                    output_height=output_height,
                    frame_rate_num=fps_num,
                    frame_rate_den=fps_den,
                    backend="uep.render",
                    backend_version="1.0",
                )
                render_result = render_shot(source_path, camera, recipe, output_path)
        except Exception as exc:  # noqa: BLE001 - render boundary
            updated_requests.append(
                request.model_copy(
                    update={
                        "status": "FAIL",
                        "note": f"E1 bake failed: {exc}",
                    }
                )
            )
            warnings.append(f"E1 bake failed for {trajectory.trajectory_id}: {exc}")
            continue

        baked_files[output_rel] = render_result.output_path
        baked_asset_id = f"baked_e1_{index:04d}"
        baked_rep_id = f"rep_baked_e1_{index:04d}"
        baked_duration_ns = recipe.rendered_duration_ns
        target_media_path = (
            (final_package_root.resolve() / output_rel)
            if final_package_root is not None
            else render_result.output_path.resolve()
        )
        baked_uri = target_media_path.as_uri()
        new_assets.append(
            MediaAsset(
                asset_id=baked_asset_id,
                uri=baked_uri,
                original_paths=[str(target_media_path)],
                sha256=render_result.sha256,
                media_type="mp4",
                duration_ns=baked_duration_ns,
                width=output_width,
                height=output_height,
                frame_rate=fps_tb,
                metadata={
                    "e1_baked_from": asset.asset_id if asset else None,
                    "e1_source_uri": asset.uri if asset else None,
                    "trajectory_id": trajectory.trajectory_id,
                    "render_recipe_sha256": recipe.content_sha256(),
                    "package_relative_path": output_rel,
                },
            )
        )
        new_reps.append(
            MediaRepresentation(
                representation_id=baked_rep_id,
                asset_id=baked_asset_id,
                kind="rendered_shot",
                uri=baked_uri,
                sha256=render_result.sha256,
                duration_ns=baked_duration_ns,
                width=output_width,
                height=output_height,
                frame_rate=fps_tb,
            )
        )
        if clip is not None:
            rebound_clip_map[clip.clip_id] = (baked_rep_id, effective_handle_before, baked_duration_ns)
        preserved_bytes = trajectory.model_dump_json(by_alias=True).encode("utf-8")
        preserved_payloads.append(
            OpaquePayload(
                payload_id=f"e1_spatial_{trajectory.trajectory_id}",
                vendor="uep",
                node_type="spatial.camera_trajectory",
                media_type="application/json",
                raw_payload_ref=f"opaque/e1_spatial_{trajectory.trajectory_id}.bin",
                sha256=hashlib.sha256(preserved_bytes).hexdigest(),
                size_bytes=len(preserved_bytes),
                raw_data=preserved_bytes,
            )
        )
        updated_requests.append(
            request.model_copy(
                update={
                    "output_path": output_rel,
                    "output_sha256": render_result.sha256,
                    "render_recipe_sha256": recipe.content_sha256(),
                    "frame_count": render_result.frame_count,
                    "handle_before_ns": effective_handle_before,
                    "handle_after_ns": effective_handle_after,
                    "status": "PASS",
                    "note": "E1 planar MP4 baked via UEP equirectangular renderer",
                }
            )
        )

    # Rebind flat clips to baked planar representations while keeping original spherical assets in metadata/extensions.
    updated_timelines = project.timelines
    if rebound_clip_map:
        rebuilt_timelines = []
        for timeline in project.timelines:
            rebuilt_tracks = []
            for track in timeline.tracks:
                rebuilt_items = []
                for item in track.items:
                    if isinstance(item, ClipItem) and item.clip_id in rebound_clip_map:
                        new_rep_id, h_before, _ = rebound_clip_map[item.clip_id]
                        tb = item.source_range.timebase
                        new_start = TimeValue.from_ns(h_before, tb)
                        new_source_range = TimeRange(
                            start=new_start,
                            duration=item.source_range.duration,
                        )
                        meta = dict(item.metadata)
                        meta["e1_original_representation_id"] = item.media_representation_id
                        rebuilt_items.append(
                            item.model_copy(
                                update={
                                    "media_representation_id": new_rep_id,
                                    "source_range": new_source_range,
                                    "metadata": meta,
                                }
                            )
                        )
                    else:
                        rebuilt_items.append(item)
                rebuilt_tracks.append(track.model_copy(update={"items": rebuilt_items}))
            rebuilt_timelines.append(timeline.model_copy(update={"tracks": rebuilt_tracks}))
        updated_timelines = rebuilt_timelines
        # Prune spherical assets/representations no longer referenced by any flat clip;
        # their full provenance remains preserved in vendor_extensions["uep.spatial.e1"].
        active_rep_ids = {
            clip.media_representation_id
            for tl in updated_timelines
            for clip in tl.clips()
            if clip.media_representation_id
        }
        new_reps = [rep for rep in new_reps if rep.representation_id in active_rep_ids]
        active_asset_ids = {rep.asset_id for rep in new_reps}
        new_assets = [item for item in new_assets if item.asset_id in active_asset_ids]

    extensions = list(project.vendor_extensions)
    if preserved_payloads:
        extensions.append(
            VendorExtension(
                vendor="uep",
                namespace="uep.spatial.e1",
                document=json.dumps(
                    {
                        "delivery_level": "E1",
                        "requests": [req.model_dump(mode="json", by_alias=True) for req in updated_requests],
                    },
                    ensure_ascii=False,
                ),
                opaque_payloads=preserved_payloads,
            )
        )

    baked_count = sum(1 for req in updated_requests if req.status == "PASS")
    updated_plan = plan.model_copy(
        update={
            "baked_count": baked_count,
            "warnings": warnings if baked_count else list(plan.warnings),
        }
    )
    updated_project = project.model_copy(
        update={
            "timelines": updated_timelines,
            "media_assets": new_assets,
            "media_representations": new_reps,
            "vendor_extensions": extensions,
        }
    )
    updated_project = annotate_project(updated_project, updated_plan)
    return E1BakeExecution(
        project=updated_project,
        plan=updated_plan,
        requests=updated_requests,
        baked_files=baked_files,
        warnings=warnings,
    )


def annotate_project(
    project: CanonicalProject, delivery: Optional[SpatialDeliveryPlan]
) -> CanonicalProject:
    if delivery is None:
        return project
    metadata = dict(project.metadata)
    metadata["spatial_delivery"] = delivery.model_dump(mode="json", by_alias=True)
    return project.model_copy(update={"metadata": metadata})
