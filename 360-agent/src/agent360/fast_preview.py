"""AG-006: Fast Low-Resolution Preview & Incremental Render DAG Execution.

Connects ``IncrementalRenderDAG`` to real shot rendering so local modifications never trigger
full recomputation of unchanged shots, and provides a fast 480p proxy preview generator for
rapid proposal comparison and iterative directing.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import imageio_ffmpeg

from agent360.qa.incremental import IncrementalRenderDAG, RenderNodeState
from agent360.v2.contracts import CandidateShotV2
from uep.encoding import default_video_codec, video_encoder_arguments


def render_fast_lowres_preview(
    source_path: Path,
    output_path: Path,
    *,
    start_s: float = 0.0,
    duration_s: float = 2.0,
    aspect_ratio: str = "16:9",
    fps: int = 15,
) -> dict[str, Any]:
    """Generate a fast low-resolution proxy preview clip (480p/270p) for rapid visual comparison."""
    t0 = time.monotonic()
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = (270, 480) if aspect_ratio == "9:16" else ((360, 360) if aspect_ratio == "1:1" else (480, 270))
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps}"
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{max(0.0, start_s):.3f}",
        "-i",
        str(Path(source_path).resolve()),
        "-t",
        f"{max(0.2, duration_s):.3f}",
        "-vf",
        vf,
        *video_encoder_arguments(default_video_codec()),
        "-pix_fmt",
        "yuv420p",
        "-an",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    subprocess.run(cmd, check=True)
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        "schema": "vidovo.fast-preview/1",
        "output_path": str(output_path),
        "width": w,
        "height": h,
        "fps": fps,
        "duration_s": round(duration_s, 3),
        "elapsed_ms": elapsed_ms,
        "status": "PREVIEW_READY" if output_path.is_file() else "FAILED",
    }


def execute_incremental_shot_renders(
    shots: Sequence[CandidateShotV2],
    dag: IncrementalRenderDAG,
    renderer: Callable[[CandidateShotV2], str],
    *,
    output_config: Optional[dict[str, Any]] = None,
    order_changed: bool = False,
    audio_changed: bool = False,
) -> dict[str, Any]:
    """AG-006: Execute renders strictly for dirty shots; reuse cached outputs for unchanged shots."""
    t0 = time.monotonic()
    plan = dag.diff(
        shots,
        output_config=output_config,
        order_changed=order_changed,
        audio_changed=audio_changed,
    )
    rendered_paths: dict[str, str] = {}
    computed_ids: list[str] = []

    for shot in shots:
        node: RenderNodeState = plan.nodes[shot.shot_id]
        if node.status == "CACHED_VALID" and node.output_path:
            rendered_paths[shot.shot_id] = node.output_path
        else:
            out_path = renderer(shot)
            dag.mark_rendered(shot, out_path, output_config=output_config)
            rendered_paths[shot.shot_id] = out_path
            computed_ids.append(shot.shot_id)

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    total = len(shots)
    reused = len(plan.reused_shot_ids)
    return {
        "schema": "vidovo.incremental-render-receipt/1",
        "total_shots": total,
        "reused_count": reused,
        "recomputed_count": len(computed_ids),
        "cache_hit_ratio": round(reused / total, 4) if total else 1.0,
        "reused_shot_ids": list(plan.reused_shot_ids),
        "recomputed_shot_ids": computed_ids,
        "timeline_dirty": plan.timeline_dirty,
        "rendered_paths": rendered_paths,
        "elapsed_ms": elapsed_ms,
    }
