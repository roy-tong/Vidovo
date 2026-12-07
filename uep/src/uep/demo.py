from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from uep.encoding import default_video_codec
from uep.project import (
    Asset,
    RenderRecipe,
    Representation,
    ShotBinding,
    UEPProject,
    model_sha256,
)
from uep.render import RenderResult, render_shot
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler
from uep.synthetic import create_synthetic_sphere
from uep.timeline import build_timeline


@dataclass(frozen=True)
class DemoContext:
    project: UEPProject
    source_path: Path
    asset: Asset
    camera: VirtualCamera
    recipe: RenderRecipe
    render_result: RenderResult


def create_demo_project(
    output_path: Path,
    width: int = 640,
    height: int = 360,
    frame_rate: int = 30,
    duration_ns: int = 4_000_000_000,
) -> DemoContext:
    project = UEPProject.create(output_path, "UEP Synthetic Geometry Demo")
    source_path = project.path / "media" / "spherical" / "synthetic_sphere.png"
    create_synthetic_sphere(source_path)
    asset = project.register_asset(source_path)
    camera = VirtualCamera(
        camera_id="vcam_synthetic_001",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=[1, 0, 0, 0],
                hfov_rad=math.radians(90),
            ),
            VirtualCameraKeyframe(
                media_time_ns=duration_ns,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=math.pi / 2).tolist(),
                hfov_rad=math.radians(80),
            ),
        ],
        stabilization_ref="synthetic_fixed_sphere",
    )
    project.save_virtual_camera(camera)
    handle_ns = duration_ns // 4
    selected_range = (handle_ns, duration_ns - handle_ns)
    recipe = RenderRecipe(
        recipe_id="recipe_synthetic_001",
        asset_id=asset.asset_id,
        asset_sha256=asset.sha256,
        camera_id=camera.camera_id,
        virtual_camera_sha256=model_sha256(camera),
        source_range_ns=selected_range,
        handle_before_ns=handle_ns,
        handle_after_ns=handle_ns,
        output_width=width,
        output_height=height,
        frame_rate_num=frame_rate,
        frame_rate_den=1,
        codec=default_video_codec(),
        backend="cpu-reference",
        backend_version="0.1.0",
        color={"space": "sRGB", "intent": "synthetic-only"},
    )
    project.save_render_recipe(recipe)
    output_path = project.path / "media" / "rendered_shots" / "shot_synthetic_001.mp4"
    result = render_shot(source_path, camera, recipe, output_path)
    representation = Representation(
        representation_id="render_synthetic_001",
        asset_id=asset.asset_id,
        kind="rendered_shot",
        uri=output_path.as_uri(),
        sha256=result.sha256,
        duration_ns=recipe.rendered_duration_ns,
        width=width,
        height=height,
        frame_rate_num=frame_rate,
        frame_rate_den=1,
        render_recipe_sha256=recipe.content_sha256(),
    )
    project.add_representation(representation)
    shot = ShotBinding(
        shot_id="shot_synthetic_001",
        clip_instance_id="clip_synthetic_001",
        asset_id=asset.asset_id,
        representation_id=representation.representation_id,
        virtual_camera_id=camera.camera_id,
        render_recipe_sha256=recipe.content_sha256(),
        source_range_ns=selected_range,
        handle_before_ns=handle_ns,
        handle_after_ns=handle_ns,
    )
    project.add_shot(shot)
    build_timeline(project)
    return DemoContext(project, source_path, asset, camera, recipe, result)
