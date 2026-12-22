from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import List, Literal, Optional, Tuple

import av
import imageio_ffmpeg
from pydantic import BaseModel, ConfigDict, Field

from uep.encoding import default_video_codec, video_encoder_arguments
from uep.media import EquirectangularSphericalStream
from uep.project import RenderRecipe, model_sha256, sha256_file
from uep.spatial import VirtualCamera
from uep.stream_render import render_stream_shot, validate_stream_render


class ShotPlan(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    schema_: Literal["uep.shot-plan/1"] = Field(default="uep.shot-plan/1", alias="schema")
    shot_id: str
    clip_instance_id: str
    candidate_id: str
    asset_id: str
    source_range_ns: Tuple[int, int]
    camera_id: str
    camera_sha256: str
    output_width: int = 1920
    output_height: int = 1080
    frame_rate_num: int = 25
    frame_rate_den: int = 1
    status: Literal["UNVERIFIED", "SELECTED", "RENDERED", "FAILED"] = "UNVERIFIED"


@dataclass(frozen=True)
class ReelResult:
    output_path: Path
    shot_count: int
    duration_ns: int
    audio_duration_ns: Optional[int]
    av_duration_delta_ns: Optional[int]
    target_duration_ns: Optional[int]
    note: Optional[str] = None


def aligned_source_range(source_range_ns: Tuple[int, int], frame_rate: Fraction) -> Tuple[int, int]:
    start = math.floor(source_range_ns[0] * frame_rate.numerator / (1_000_000_000 * frame_rate.denominator))
    end = math.ceil(source_range_ns[1] * frame_rate.numerator / (1_000_000_000 * frame_rate.denominator))
    if end <= start:
        raise ValueError("shot must contain at least one output frame")
    return (
        round(start * 1_000_000_000 * frame_rate.denominator / frame_rate.numerator),
        round(end * 1_000_000_000 * frame_rate.denominator / frame_rate.numerator),
    )


def build_shot_plan(
    candidate: dict,
    camera: VirtualCamera,
    frame_rate: Fraction,
    output_width: int = 1920,
    output_height: int = 1080,
) -> ShotPlan:
    return ShotPlan(
        shot_id=f"shot_{candidate['asset_id']}_{candidate['candidate_id']}",
        clip_instance_id=f"clip_{candidate['asset_id']}_{candidate['candidate_id']}",
        candidate_id=candidate["candidate_id"],
        asset_id=candidate["asset_id"],
        source_range_ns=aligned_source_range(candidate["source_range_ns"], frame_rate),
        camera_id=camera.camera_id,
        camera_sha256=model_sha256(camera),
        output_width=output_width,
        output_height=output_height,
        frame_rate_num=frame_rate.numerator,
        frame_rate_den=frame_rate.denominator,
        status="SELECTED",
    )


def render_shot(
    spherical_path: Path,
    camera: VirtualCamera,
    plan: ShotPlan,
    output_path: Path,
) -> dict:
    recipe = RenderRecipe(
        recipe_id=f"recipe_{plan.shot_id}",
        asset_id=plan.asset_id,
        asset_sha256=sha256_file(spherical_path),
        camera_id=plan.camera_id,
        virtual_camera_sha256=plan.camera_sha256,
        source_range_ns=plan.source_range_ns,
        output_width=plan.output_width,
        output_height=plan.output_height,
        frame_rate_num=plan.frame_rate_num,
        frame_rate_den=plan.frame_rate_den,
        codec=default_video_codec(),
        backend="cpu-stream-reference",
        backend_version="0.1.0",
    )
    with EquirectangularSphericalStream(spherical_path) as stream:
        result = render_stream_shot(stream, camera, recipe, output_path)
        quality = validate_stream_render(stream, camera, recipe, output_path)
    return {
        "shot_id": plan.shot_id,
        "clip_instance_id": plan.clip_instance_id,
        "candidate_id": plan.candidate_id,
        "output": str(result.output_path),
        "sha256": result.sha256,
        "cached": result.cached,
        "frame_count": result.frame_count,
        "quality": quality,
        "status": "RENDERED",
        "plan": plan.model_dump(mode="json", by_alias=True),
        "camera": camera.model_dump(mode="json", by_alias=True),
        "recipe": recipe.model_dump(mode="json", by_alias=True),
        "spherical_source": str(spherical_path.resolve()),
    }


def _shot_source_duration_ns(shot: dict) -> int:
    recipe = shot.get("recipe")
    if recipe is not None:
        start_ns, end_ns = recipe["source_range_ns"]
        return end_ns - start_ns
    return shot["quality"]["video_duration_ns"]


def select_shots_for_target(shots: List[dict], target_duration_ns: Optional[int]) -> Tuple[List[dict], Optional[str]]:
    if target_duration_ns is None:
        return shots, None
    selected = []
    total = 0
    for shot in shots:
        duration = _shot_source_duration_ns(shot)
        if selected and total + duration > target_duration_ns:
            break
        selected.append(shot)
        total += duration
    reason = None
    if total < target_duration_ns:
        reason = f"Only {total / 1e9:.3f}s of selected content is available; no repeated or padded shots were added."
    return selected, reason


def _shot_content_for_reel(shot: dict, output_directory: Path, index: int) -> Path:
    recipe = shot.get("recipe")
    if not recipe or (recipe["handle_before_ns"] == 0 and recipe["handle_after_ns"] == 0):
        return Path(shot["output"]).resolve()
    output_directory.mkdir(parents=True, exist_ok=True)
    output = output_directory / f"{index:04d}.mp4"
    duration_ns = _shot_source_duration_ns(shot)
    start_ns = recipe["handle_before_ns"]
    from uep.temporal import TimeBase

    time_base = TimeBase(num=recipe["frame_rate_den"], den=recipe["frame_rate_num"])
    try:
        frame_count = time_base.ns_to_frame_rounded(duration_ns)
    except ValueError as exc:
        raise ValueError("shot source range is not aligned to its output frame rate") from exc
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{start_ns / 1_000_000_000:.9f}",
            "-i",
            str(Path(shot["output"]).resolve()),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-frames:v",
            str(frame_count),
            "-t",
            f"{duration_ns / 1_000_000_000:.9f}",
            *video_encoder_arguments(default_video_codec()),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-af",
            "aresample=async=1:first_pts=0",
            "-movflags",
            "+faststart",
            str(output),
        ],
        check=True,
    )
    return output


def assemble_reel(
    shots: List[dict],
    output_path: Path,
    target_duration_ns: Optional[int] = None,
) -> ReelResult:
    selected, reason = select_shots_for_target(shots, target_duration_ns)
    if not selected:
        raise ValueError("no selected shots for highlight reel")
    output_path = output_path.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    content_paths = [
        _shot_content_for_reel(shot, output_path.parent / "reel_segments", index)
        for index, shot in enumerate(selected)
    ]
    concat_path = output_path.with_suffix(".concat.txt")
    concat_path.write_text(
        "".join(f"file '{path}'\n" for path in content_paths),
        encoding="utf-8",
    )
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_path),
            *video_encoder_arguments(default_video_codec()),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        check=True,
    )
    with av.open(str(output_path)) as container:
        video = container.streams.video[0]
        duration_ns = round(Fraction(video.duration) * Fraction(video.time_base) * 1_000_000_000)
        audio_duration_ns = None
        if container.streams.audio:
            audio = container.streams.audio[0]
            if audio.duration is not None:
                audio_duration_ns = round(Fraction(audio.duration) * Fraction(audio.time_base) * 1_000_000_000)
    return ReelResult(
        output_path=output_path,
        shot_count=len(selected),
        duration_ns=duration_ns,
        audio_duration_ns=audio_duration_ns,
        av_duration_delta_ns=abs(duration_ns - audio_duration_ns) if audio_duration_ns else None,
        target_duration_ns=target_duration_ns,
        note=reason,
    )


def validate_reel(
    result: ReelResult,
    expected_shots: int,
    frame_rate: Fraction,
    expected_duration_ns: Optional[int] = None,
) -> dict:
    status = "PASS"
    reasons = []
    if result.shot_count != expected_shots:
        status = "FAIL"
        reasons.append(f"shot count {result.shot_count} != {expected_shots}")
    tolerance_ns = round(1_000_000_000 * frame_rate.denominator / frame_rate.numerator)
    if result.av_duration_delta_ns is not None and result.av_duration_delta_ns > tolerance_ns:
        status = "FAIL"
        reasons.append(f"audio/video delta {result.av_duration_delta_ns} exceeds {tolerance_ns}")
    content_tolerance_ns = 2 * tolerance_ns
    if expected_duration_ns is not None and abs(result.duration_ns - expected_duration_ns) > content_tolerance_ns:
        status = "FAIL"
        reasons.append(f"content duration {result.duration_ns} != {expected_duration_ns}")
    if result.target_duration_ns is not None and result.duration_ns > result.target_duration_ns:
        status = "FAIL"
        reasons.append(f"content duration {result.duration_ns} exceeds target {result.target_duration_ns}")
    return {"status": status, "reasons": reasons, "av_sync_tolerance_ns": tolerance_ns}
