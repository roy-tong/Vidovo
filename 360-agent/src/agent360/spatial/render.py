from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from agent360.spatial.planning import ShotPlanV2
from uep.project import RenderRecipe, model_sha256
from uep.spatial import VirtualCamera


def build_render_recipe_for_plan(
    plan: ShotPlanV2,
    camera: VirtualCamera,
    source_path: Path,
    source_sha256: str,
    source_duration_ns: int,
    frame_rate: Fraction,
) -> RenderRecipe:
    start_ns, end_ns = plan.source_range_ns
    handle_before_ns = min(plan.handle_before_ns, start_ns)
    handle_after_ns = min(plan.handle_after_ns, source_duration_ns - end_ns)
    width, height = (1080, 1920) if plan.aspect_ratio == "9:16" else (1920, 1080)
    camera_hash = model_sha256(camera)
    return RenderRecipe(
        recipe_id=f"recipe_{plan.shot_id}_r{plan.plan_revision}",
        asset_id=plan.asset_id,
        asset_sha256=source_sha256,
        camera_id=camera.camera_id,
        virtual_camera_sha256=camera_hash,
        source_range_ns=plan.source_range_ns,
        handle_before_ns=handle_before_ns,
        handle_after_ns=handle_after_ns,
        output_width=width,
        output_height=height,
        frame_rate_num=frame_rate.numerator,
        frame_rate_den=frame_rate.denominator,
        backend="cpu-stream-reference",
        backend_version="1.2.0",
        source_revisions={
            "graph_revision": str(plan.graph_revision),
            "shot_plan_version": f"{plan.plan_version}.{plan.plan_revision}",
            "camera_trajectory_sha256": camera_hash,
            "source_path": str(source_path),
        },
    )
