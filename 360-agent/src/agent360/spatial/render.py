from __future__ import annotations

import math
from fractions import Fraction
from pathlib import Path

from agent360.spatial.cinematography import output_dimensions as dimensions_for_aspect
from agent360.spatial.planning import ShotPlanV2
from uep.encoding import default_video_codec
from uep.project import RenderRecipe, model_sha256
from uep.spatial import VirtualCamera


def _plan_trim_ns(plan: ShotPlanV2) -> int:
    original_range_ns = plan.requested_source_range_ns or plan.source_range_ns
    return max(
        0,
        original_range_ns[1] - original_range_ns[0]
        - (plan.source_range_ns[1] - plan.source_range_ns[0]),
    )


def source_range_for_plan(
    plan: ShotPlanV2,
    source_duration_ns: int,
    frame_rate: Fraction,
) -> tuple[int, int]:
    if source_duration_ns <= 0:
        raise ValueError("source duration must be positive")
    requested_start_ns, requested_end_ns = plan.source_range_ns
    start_ns = min(max(0, requested_start_ns), source_duration_ns)
    end_ns = min(max(0, requested_end_ns), source_duration_ns)
    frame_duration_ns = Fraction(1_000_000_000 * frame_rate.denominator, frame_rate.numerator)
    aligned_start_ns = round(math.floor(Fraction(start_ns) / frame_duration_ns) * frame_duration_ns)
    if _plan_trim_ns(plan):
        aligned_end_ns = round(math.floor(Fraction(end_ns) / frame_duration_ns) * frame_duration_ns)
    else:
        aligned_end_ns = round(math.ceil(Fraction(end_ns) / frame_duration_ns) * frame_duration_ns)
    if plan.target_duration_ns is not None:
        target_duration_ns = round(
            math.floor(Fraction(plan.target_duration_ns) / frame_duration_ns) * frame_duration_ns
        )
        aligned_end_ns = min(aligned_end_ns, aligned_start_ns + target_duration_ns)
    if aligned_end_ns > source_duration_ns:
        aligned_end_ns = round(math.floor(Fraction(source_duration_ns) / frame_duration_ns) * frame_duration_ns)
    if aligned_end_ns <= aligned_start_ns:
        raise ValueError("clamped shot does not contain a complete output frame")
    peak = plan.editorial and plan.editorial.peak_range_ns
    if peak and not (aligned_start_ns <= peak[0] < peak[1] <= aligned_end_ns):
        raise ValueError("EVENT_PEAK_EXCEEDS_FRAME_ALIGNED_RANGE")
    return aligned_start_ns, aligned_end_ns


def build_render_recipe_for_plan(
    plan: ShotPlanV2,
    camera: VirtualCamera,
    source_path: Path,
    source_sha256: str,
    source_duration_ns: int,
    frame_rate: Fraction,
) -> RenderRecipe:
    requested_end_ns = plan.source_range_ns[1]
    end_ns = min(max(0, requested_end_ns), source_duration_ns)
    frame_duration_ns = Fraction(1_000_000_000 * frame_rate.denominator, frame_rate.numerator)

    def floor_frame(media_time_ns: int) -> int:
        return round(math.floor(Fraction(media_time_ns) / frame_duration_ns) * frame_duration_ns)

    aligned_start_ns, aligned_end_ns = source_range_for_plan(
        plan,
        source_duration_ns,
        frame_rate,
    )
    rendered_start_ns = floor_frame(max(0, aligned_start_ns - plan.handle_before_ns))
    rendered_end_ns = floor_frame(min(source_duration_ns, aligned_end_ns + plan.handle_after_ns))
    handle_before_ns = aligned_start_ns - rendered_start_ns
    handle_after_ns = rendered_end_ns - aligned_end_ns
    if handle_after_ns < 0 or rendered_end_ns <= rendered_start_ns:
        raise ValueError("render range does not contain a complete output frame")
    original_range_ns = plan.requested_source_range_ns or plan.source_range_ns
    trim_ns = _plan_trim_ns(plan)
    width, height = dimensions_for_aspect(plan.aspect_ratio)
    camera_hash = model_sha256(camera)
    return RenderRecipe(
        recipe_id=f"recipe_{plan.shot_id}_r{plan.plan_revision}",
        asset_id=plan.asset_id,
        asset_sha256=source_sha256,
        camera_id=camera.camera_id,
        virtual_camera_sha256=camera_hash,
        source_range_ns=(aligned_start_ns, aligned_end_ns),
        handle_before_ns=handle_before_ns,
        handle_after_ns=handle_after_ns,
        output_width=width,
        output_height=height,
        frame_rate_num=frame_rate.numerator,
        frame_rate_den=frame_rate.denominator,
        codec=default_video_codec(),
        backend="cpu-stream-reference",
        backend_version="1.2.0",
        source_revisions={
            "graph_revision": str(plan.graph_revision),
            "shot_plan_version": f"{plan.plan_version}.{plan.plan_revision}",
            "camera_trajectory_sha256": camera_hash,
            "source_path": str(source_path),
            "requested_source_range_ns": f"{original_range_ns[0]}:{original_range_ns[1]}",
            "downstream_trim_applied": "true" if trim_ns else "false",
            "downstream_trim_ns": str(trim_ns),
            "frame_tail_clamped": (
                "true"
                if end_ns != requested_end_ns or aligned_end_ns != end_ns
                else "false"
            ),
            "source_duration_ns": str(source_duration_ns),
        },
    )
