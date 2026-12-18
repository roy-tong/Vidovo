"""Deterministic planar-video editing: probe, segment, select, trim, assemble and export."""

from __future__ import annotations

import json
import math
import subprocess
import time
from concurrent.futures import CancelledError
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Optional

import av
import imageio_ffmpeg
import numpy as np

from agent360.intent import parse_editing_intent
from agent360.jobs import JobManifest
from agent360.planar.engine import PlanarHighlightEngine
from agent360.qa.repair import TargetedRepairController
from agent360.spatial.cinematography import output_dimensions
from uep.encoding import default_video_codec, video_encoder_arguments
from uep.planar_transform import PlanarTransformGraph, PlanarTransformKeyframe
from uep.project import RenderRecipe, UEPProject, model_sha256, sha256_file
from uep.project_delivery import export_project_delivery, register_project_shots
from uep.projection import apply_projection_override, detect_projection
from uep.quality import validate_mp4_output
from uep.spatial import VirtualCamera, VirtualCameraKeyframe

VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}
SAMPLE_INTERVAL_NS = 200_000_000
MIN_SEGMENT_NS = 1_000_000_000
MAX_SEGMENT_NS = 6_000_000_000
MIN_CLIP_NS = 800_000_000


@dataclass
class FlatAsset:
    asset_id: str
    path: Path
    duration_ns: int
    width: int
    height: int
    frame_rate: Fraction
    has_audio: bool
    sha256: str


@dataclass
class FlatClip:
    asset: FlatAsset
    start_ns: int
    end_ns: int
    score: float


def _candidate_for_flat_clip(candidates: dict, clip: FlatClip):
    exact = candidates.get((clip.asset.asset_id, clip.start_ns, clip.end_ns))
    if exact is not None:
        return exact
    return next(
        (
            candidate
            for (asset_id, start_ns, _end_ns), candidate in candidates.items()
            if asset_id == clip.asset.asset_id and start_ns == clip.start_ns
        ),
        None,
    )


def _safe_id(value: str) -> str:
    cleaned = "".join(character if character.isalnum() or character in "_-" else "_" for character in value)
    return cleaned.strip("_")[:48] or "flat"


def discover_flat_sources(source: Path) -> list[Path]:
    if source.is_file():
        if source.suffix.casefold() not in VIDEO_SUFFIXES:
            raise ValueError("planar input must be a supported video file")
        return [source]
    if not source.is_dir():
        raise ValueError("planar input must be a video file or a directory")
    paths = [
        path for path in sorted(source.rglob("*"))
        if path.is_file() and path.suffix.casefold() in VIDEO_SUFFIXES
    ]
    if not paths:
        raise ValueError("no supported flat video files found")
    return paths


def probe_flat_asset(path: Path) -> FlatAsset:
    path = path.resolve()
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise ValueError(f"flat input has no video stream: {path}")
        video = container.streams.video[0]
        if video.average_rate is None:
            raise ValueError(f"flat input has no average frame rate: {path}")
        frame_rate = Fraction(video.average_rate)
        duration_ns = (
            int(container.duration * 1000)
            if container.duration is not None
            else round(Fraction(video.duration) * Fraction(video.time_base) * 1_000_000_000)
        )
        if duration_ns <= 0 or video.width <= 0 or video.height <= 0:
            raise ValueError(f"flat input has invalid geometry or duration: {path}")
        return FlatAsset(
            asset_id=_safe_id(path.stem),
            path=path,
            duration_ns=duration_ns,
            width=video.width,
            height=video.height,
            frame_rate=frame_rate,
            has_audio=bool(container.streams.audio),
            sha256=sha256_file(path),
        )


def _sample_observations(asset: FlatAsset, cancelled, interval_ns: int = SAMPLE_INTERVAL_NS) -> list[dict]:
    step = max(1, round(interval_ns * asset.frame_rate.numerator / (1_000_000_000 * asset.frame_rate.denominator)))
    observations: list[dict] = []
    previous = None
    with av.open(str(asset.path)) as container:
        video = container.streams.video[0]
        video.thread_type = "AUTO"
        for index, frame in enumerate(container.decode(video)):
            if index % 200 == 0 and cancelled():
                raise CancelledError("planar analysis cancelled")
            if index % step:
                continue
            rgb = frame.reformat(width=64, height=36, format="rgb24").to_ndarray().astype(np.float32)
            change = 0.0 if previous is None else float(np.mean(np.abs(rgb - previous)) / 255.0)
            previous = rgb
            media_time_ns = round(index * 1_000_000_000 * asset.frame_rate.denominator / asset.frame_rate.numerator)
            observations.append(
                {"media_time_ns": media_time_ns, "change_score": change, "sample_interval_ns": interval_ns}
            )
    return observations


def _split_long_segment(start_ns: int, end_ns: int, max_ns: int) -> list[tuple[int, int]]:
    if end_ns - start_ns <= max_ns:
        return [(start_ns, end_ns)]
    pieces = []
    cursor = start_ns
    while cursor < end_ns:
        piece_end = min(end_ns, cursor + max_ns)
        pieces.append((cursor, piece_end))
        cursor = piece_end
    return pieces


def _segments(asset: FlatAsset, observations: list[dict]) -> list[dict]:
    if not observations:
        ranges = [(0, min(asset.duration_ns, MAX_SEGMENT_NS))]
    else:
        scores = np.asarray([item["change_score"] for item in observations], dtype=np.float64)
        median = float(np.median(scores))
        mad = float(np.median(np.abs(scores - median)))
        threshold = max(0.08, median + 5.0 * mad)
        cuts = [item["media_time_ns"] for item in observations if item["change_score"] >= threshold]
        if not cuts:
            ranges = _split_long_segment(0, asset.duration_ns, MAX_SEGMENT_NS)
        else:
            merged = [cuts[0]]
            for value in cuts[1:]:
                if value - merged[-1] >= 500_000_000:
                    merged.append(value)
            boundaries = [0, *merged, asset.duration_ns]
            raw = [
                (left, right)
                for left, right in zip(boundaries, boundaries[1:])
                if right - left >= MIN_SEGMENT_NS
            ]
            if not raw:
                raw = [(0, asset.duration_ns)]
            ranges = []
            for left, right in raw:
                ranges.extend(_split_long_segment(left, right, MAX_SEGMENT_NS))
    candidates = []
    for index, (start_ns, end_ns) in enumerate(ranges):
        window = [
            item["change_score"]
            for item in observations
            if start_ns <= item["media_time_ns"] < end_ns
        ]
        strength = float(np.mean(window)) if window else 0.0
        candidates.append(
            {
                "candidate_id": f"flat_{index + 1:04d}",
                "asset_id": asset.asset_id,
                "source_range_ns": [start_ns, end_ns],
                "event": {"type": "flat_visual_change", "description": "Planar scene/motion change"},
                "signal_strength": round(strength, 6),
                "score": round(strength * 100 + min(4.0, (end_ns - start_ns) / 1_000_000_000), 6),
                "status": "INFERRED",
            }
        )
    return candidates


def _max_shot_ns(intent) -> int:
    if intent.edit_goal in ("social_short", "sports_reel") or intent.pace == "fast":
        return 4_000_000_000
    return 6_000_000_000


def _select_clips(
    assets: list[FlatAsset],
    candidates_by_asset: dict[str, list[dict]],
    intent,
) -> list[FlatClip]:
    asset_order = {asset.asset_id: index for index, asset in enumerate(assets)}
    by_id = {asset.asset_id: asset for asset in assets}
    all_candidates = [
        candidate for asset in assets for candidate in candidates_by_asset.get(asset.asset_id, [])
    ]
    if not all_candidates:
        first = assets[0]
        end_ns = min(first.duration_ns, MAX_SEGMENT_NS)
        return [FlatClip(first, 0, end_ns, 0.0)] if end_ns >= MIN_CLIP_NS else []
    max_shot_ns = _max_shot_ns(intent)
    remaining_ns = intent.target_duration_ns
    selected: list[FlatClip] = []
    for candidate in sorted(all_candidates, key=lambda item: item["score"], reverse=True):
        if len(selected) >= intent.max_shots:
            break
        if remaining_ns is not None and remaining_ns < MIN_CLIP_NS:
            break
        start_ns, end_ns = candidate["source_range_ns"]
        duration_ns = min(end_ns - start_ns, max_shot_ns)
        if remaining_ns is not None:
            duration_ns = min(duration_ns, remaining_ns)
        duration_ns = max(0, duration_ns)
        if duration_ns < MIN_CLIP_NS:
            continue
        selected.append(
            FlatClip(
                asset=by_id[candidate["asset_id"]],
                start_ns=start_ns,
                end_ns=start_ns + duration_ns,
                score=float(candidate["score"]),
            )
        )
        if remaining_ns is not None:
            remaining_ns -= duration_ns
    if intent.edit_goal != "social_short":
        selected.sort(key=lambda clip: (asset_order[clip.asset.asset_id], clip.start_ns))
    return selected


def _frame_range(clip: FlatClip, frame_rate: Fraction) -> tuple[int, int]:
    start_frame = math.floor(clip.start_ns * frame_rate.numerator / (1_000_000_000 * frame_rate.denominator))
    end_frame = math.floor(clip.end_ns * frame_rate.numerator / (1_000_000_000 * frame_rate.denominator))
    return start_frame, max(start_frame + 1, end_frame)


def _render_clip(
    clip: FlatClip,
    output_path: Path,
    frame_rate: Fraction,
    width: int,
    height: int,
) -> dict:
    start_frame, end_frame = _frame_range(clip, frame_rate)
    frame_count = end_frame - start_frame
    start_seconds = start_frame * frame_rate.denominator / frame_rate.numerator
    duration_seconds = frame_count * frame_rate.denominator / frame_rate.numerator
    output_path.parent.mkdir(parents=True, exist_ok=True)
    video_filter = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},fps={frame_rate.numerator}/{frame_rate.denominator}"
    )
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start_seconds:.9f}",
        "-i",
        str(clip.asset.path),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-frames:v",
        str(frame_count),
        "-t",
        f"{duration_seconds:.9f}",
        "-vf",
        video_filter,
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
        str(output_path),
    ]
    subprocess.run(command, check=True)
    output_sha = sha256_file(output_path)
    technical = validate_mp4_output(
        output_path,
        expected_width=width,
        expected_height=height,
        expected_fps=frame_rate,
        expected_frames=frame_count,
        expected_has_audio=clip.asset.has_audio,
    )
    if technical["status"] != "PASS":
        raise RuntimeError(f"planar technical QA failed: {technical.get('reasons')}")
    technical["gate"] = "technical_qa"
    return {
        "output": output_path,
        "sha256": output_sha,
        "frame_count": frame_count,
        "start_frame": start_frame,
        "duration_ns": round(frame_count * 1_000_000_000 * frame_rate.denominator / frame_rate.numerator),
        "technical": technical,
    }


def _camera_for_clip(shot_id: str, aspect_ratio: str) -> VirtualCamera:
    return VirtualCamera(
        camera_id=f"vcam_{shot_id}",
        reference_frame="horizon",
        aspect_ratio=tuple(int(value) for value in aspect_ratio.split(":")),
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=[1.0, 0.0, 0.0, 0.0],
                hfov_rad=math.radians(90.0),
            )
        ],
    )


def _recipe_for_clip(
    shot_id: str,
    asset,
    camera: VirtualCamera,
    duration_ns: int,
    width: int,
    height: int,
    frame_rate: Fraction,
) -> RenderRecipe:
    return RenderRecipe(
        recipe_id=f"recipe_{shot_id}",
        asset_id=asset.asset_id,
        asset_sha256=asset.sha256,
        camera_id=camera.camera_id,
        virtual_camera_sha256=model_sha256(camera),
        source_range_ns=(0, duration_ns),
        handle_before_ns=0,
        handle_after_ns=0,
        output_width=width,
        output_height=height,
        frame_rate_num=frame_rate.numerator,
        frame_rate_den=frame_rate.denominator,
        codec=default_video_codec(),
        backend="ffmpeg-planar",
        backend_version="1.0.0",
    )


def _planar_visual_mae(
    source: Path,
    output: Path,
    start_frame: int,
    frame_count: int,
    frame_rate: Fraction,
    width: int,
    height: int,
) -> float:
    indices = sorted(set((0, frame_count // 2, frame_count - 1)))
    filter_spec = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height}"
    )
    errors = []
    for index in indices:
        source_seconds = (start_frame + index) * frame_rate.denominator / frame_rate.numerator
        output_seconds = index * frame_rate.denominator / frame_rate.numerator
        def raw_frame(path: Path, seconds: float, extra_filter: Optional[str] = None) -> np.ndarray:
            command = [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{seconds:.9f}",
                "-i",
                str(path),
                "-frames:v",
                "1",
            ]
            if extra_filter:
                command.extend(["-vf", extra_filter])
            command.extend(["-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
            data = subprocess.run(command, check=True, capture_output=True).stdout
            return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3).astype(np.float32)
        expected = raw_frame(source, source_seconds, filter_spec)
        actual = raw_frame(output, output_seconds)
        errors.append(float(np.mean(np.abs(expected - actual))))
    return round(float(np.mean(errors)), 4)


def _unique_asset_id(asset_id: str, used: set[str]) -> str:
    candidate = asset_id
    suffix = 2
    while candidate in used:
        candidate = f"{asset_id}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _existing_asset(project: UEPProject, path: Path):
    uri = path.resolve().as_uri()
    return next((asset for asset in project.assets() if asset.uri == uri), None)


def execute_planar_edit(job: JobManifest, workspace: Path, cancelled, report) -> dict:
    from agent360.job_executor import finalize_delivery

    started = time.monotonic()
    workspace.mkdir(parents=True, exist_ok=True)
    source = Path(job.source_directory).resolve()
    paths = discover_flat_sources(source)
    intent = parse_editing_intent(job.task, job.preferences, job.output)
    width, height = output_dimensions(intent.aspect_ratio)
    project_path = workspace / "project.uep"
    project = (
        UEPProject.open(project_path)
        if (project_path / "manifest.json").is_file()
        else UEPProject.create(project_path, job.task)
    )
    used_asset_ids: set[str] = set()
    assets: list[FlatAsset] = []
    descriptors_by_asset = {}
    for path in paths:
        asset = probe_flat_asset(path)
        asset.asset_id = _unique_asset_id(asset.asset_id, used_asset_ids)
        descriptor = detect_projection(path, asset_id=asset.asset_id)
        if not descriptor.is_planar:
            descriptor = apply_projection_override(
                descriptor,
                "RECTILINEAR",
                operator="planar_pipeline",
                reason="explicit planar pipeline execution",
            )
        registered = _existing_asset(project, path)
        if registered is None:
            registered = project.register_asset(path, projection=descriptor)
        else:
            project.save_asset_projection(registered.asset_id, descriptor)
        asset.asset_id = registered.asset_id
        descriptors_by_asset[asset.asset_id] = descriptor.model_copy(update={"asset_id": asset.asset_id})
        assets.append(asset)
    report("ANALYZE", 0.2)
    planar_engine = PlanarHighlightEngine()
    repair_controller = TargetedRepairController(planar_engine=planar_engine)
    candidates_by_asset = {}
    planar_candidate_pool = []
    planar_candidates_by_range = {}
    planar_documents = []
    transform_by_range: dict[tuple[str, int, int], PlanarTransformGraph] = {}
    for asset in assets:
        descriptor = descriptors_by_asset[asset.asset_id]
        doc = planar_engine.run_document(
            asset.path,
            descriptor,
            scene_profile=intent.scene or "default",
            aspect_ratio=intent.aspect_ratio,
            user_goal=job.task,
            target_duration_ns=intent.target_duration_ns,
            preserve_original_motion=bool(job.preferences.get("preserve_original_motion", False)),
        )
        planar_documents.append(doc.model_dump(mode="json", by_alias=True))
        ptg_by_shot = {ptg.transform_id: ptg for ptg in doc.transform_graphs}
        # Deduplicate to best candidate shot per event via TargetedRepairController
        best_per_event = {}
        for cand in doc.candidate_shots:
            repaired = repair_controller.repair_if_needed(cand, alternatives=doc.candidate_shots).shot
            cur = best_per_event.get(repaired.event_id)
            if cur is None or (repaired.event_value + repaired.shot_quality) > (cur.event_value + cur.shot_quality):
                best_per_event[repaired.event_id] = repaired
        engine_candidates = []
        for idx, cand in enumerate(best_per_event.values()):
            s_ns = max(0, min(asset.duration_ns - 1, cand.source_range.start_ns))
            e_ns = max(s_ns + 1, min(asset.duration_ns, cand.source_range.end_ns))
            planar_candidate_pool.append(cand)
            planar_candidates_by_range[(asset.asset_id, s_ns, e_ns)] = cand
            ptg = ptg_by_shot.get(f"ptg_{cand.shot_id}")
            if ptg is not None:
                transform_by_range[(asset.asset_id, s_ns, e_ns)] = ptg
            engine_candidates.append(
                {
                    "candidate_id": cand.shot_id,
                    "asset_id": asset.asset_id,
                    "source_range_ns": [s_ns, e_ns],
                    "event": {
                        "type": cand.categories[0] if cand.categories else "visual",
                        "description": f"Planar highlight ({', '.join(cand.shot_roles)})",
                    },
                    "signal_strength": round(cand.event_value / 100.0, 4),
                    "score": round(0.55 * cand.event_value + 0.45 * cand.shot_quality, 4),
                    "shot_roles": list(cand.shot_roles),
                    "event_value": cand.event_value,
                    "shot_quality": cand.shot_quality,
                    "status": "INFERRED",
                }
            )
        if not engine_candidates:
            observations = _sample_observations(asset, cancelled)
            engine_candidates = _segments(asset, observations)
        candidates_by_asset[asset.asset_id] = engine_candidates
    (workspace / "renders").mkdir(parents=True, exist_ok=True)
    (workspace / "renders" / "planar_highlight_documents.json").write_text(
        json.dumps(
            {"schema": "org.ovolab.vidovo.planar-highlight-set/1", "documents": planar_documents},
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    report("PLAN", 0.45)
    clips = _select_clips(assets, candidates_by_asset, intent)
    if not clips:
        return {"status": "PARTIAL", "error": "no flat clips selected", "artifacts": [], "receipt_refs": []}
    frame_rate = assets[0].frame_rate
    shots = []
    candidates_for_review = []
    for index, clip in enumerate(clips):
        if cancelled():
            return {"status": "PARTIAL", "error": "cancelled", "artifacts": [], "receipt_refs": []}
        shot_id = f"flat_{index + 1:03d}"
        source_candidate = _candidate_for_flat_clip(planar_candidates_by_range, clip)
        candidate_id = source_candidate.shot_id if source_candidate is not None else f"flat_candidate_{index + 1:03d}"
        output = workspace / "renders" / f"{shot_id}.mp4"
        rendered = _render_clip(clip, output, frame_rate, width, height)
        matched_ptg = transform_by_range.get((clip.asset.asset_id, clip.start_ns, clip.end_ns))
        if matched_ptg is not None:
            project.save_planar_transform(matched_ptg.model_copy(update={"transform_id": f"ptg_{shot_id}"}))
        else:
            project.save_planar_transform(
                PlanarTransformGraph(
                    transform_id=f"ptg_{shot_id}",
                    asset_id=clip.asset.asset_id,
                    source_width=clip.asset.width,
                    source_height=clip.asset.height,
                    output_width=width,
                    output_height=height,
                    framing_mode="STATIC_CROP",
                    motion_mode="PRESERVE",
                    keyframes=[
                        PlanarTransformKeyframe(media_time_ns=0, cx=0.5, cy=0.5, width=1.0, height=1.0),
                        PlanarTransformKeyframe(
                            media_time_ns=max(1, rendered["duration_ns"]),
                            cx=0.5,
                            cy=0.5,
                            width=1.0,
                            height=1.0,
                        ),
                    ],
                )
            )
        camera = _camera_for_clip(shot_id, intent.aspect_ratio)
        recipe = _recipe_for_clip(
            shot_id,
            _existing_asset(project, clip.asset.path),
            camera,
            rendered["duration_ns"],
            width,
            height,
            frame_rate,
        )
        mae = _planar_visual_mae(
            clip.asset.path,
            output,
            rendered["start_frame"],
            rendered["frame_count"],
            frame_rate,
            width,
            height,
        )
        sidecar = {
            "schema": "uep.render-result/1",
            "render_recipe_sha256": recipe.content_sha256(),
            "output_sha256": rendered["sha256"],
            "frame_count": rendered["frame_count"],
            "backend": recipe.backend,
            "backend_version": recipe.backend_version,
            "source": "flat_video_trim",
            "audio": "PRESERVED_AAC" if clip.asset.has_audio else "NOT_PRESENT",
            "effective_horizontal_samples": 0,
            "perceptual_qa": {
                "schema": "org.ovolab.vidovo.perceptual-qa/1",
                "gate": "perceptual_qa",
                "status": "UNCHECKED",
                "delivery_blocking": False,
            },
        }
        output.with_suffix(output.suffix + ".json").write_text(
            json.dumps(sidecar, indent=2) + "\n", encoding="utf-8"
        )
        technical = rendered["technical"]
        quality = {
            "status": "PASS" if mae <= 20.0 else "WARNING",
            "technical": technical,
            "visual": {
                "gate": "visual_parity",
                "status": "PASS" if mae <= 20.0 else "WARNING",
                "mean_absolute_error": mae,
                "threshold": 20.0,
                "method": "sampled_rgb_mae_after_planar_crop",
            },
            "perceptual": sidecar["perceptual_qa"],
            "mean_absolute_error": mae,
            "video_duration_ns": rendered["duration_ns"],
            "audio_duration_ns": technical.get("audio_duration_ns"),
            "av_duration_delta_ns": technical.get("av_duration_delta_ns"),
        }
        shots.append(
            {
                "shot_id": shot_id,
                "clip_instance_id": f"clip_{shot_id}",
                "candidate_id": candidate_id,
                "local_candidate_id": f"flat_candidate_{index + 1:03d}",
                "review_id": f"{clip.asset.asset_id}:flat_{index + 1:03d}",
                "spherical_source": str(clip.asset.path),
                "output": str(output),
                "sha256": rendered["sha256"],
                "frame_count": rendered["frame_count"],
                "cached": False,
                "reused": False,
                "render_status": "RENDERED",
                "status": "RENDERED",
                "error": None,
                "camera": camera.model_dump(mode="json", by_alias=True),
                "recipe": recipe.model_dump(mode="json", by_alias=True),
                "quality": quality,
            }
        )
        candidates_for_review.append(
            {
                "candidate_id": candidate_id,
                "event": {"type": "flat_visual_change", "description": "Planar highlight segment"},
                "source_range_ns": [clip.start_ns, clip.end_ns],
                "status": "SELECTED",
                "asset_id": clip.asset.asset_id,
                "signal_strength": clip.score,
            }
        )
    report("RENDER", 0.75)
    register_project_shots(project, shots)
    exports = {}
    export_proof = None
    if job.output.include_uep:
        delivery = export_project_delivery(project, workspace / "exports")
        exports = {target: value["path"] for target, value in delivery["exports"].items()}
        export_proof = delivery["proof"]
    receipt = {
        "schema": "org.ovolab.vidovo.planar-render-delivery/1",
        "status": "DELIVERED",
        "shot_count": len(shots),
        "shot_ids": [shot["shot_id"] for shot in shots],
        "frame_rate": f"{frame_rate.numerator}/{frame_rate.denominator}",
        "output_dimensions": [width, height],
        "assets": [{"asset_id": asset.asset_id, "path": str(asset.path)} for asset in assets],
        "exports": {target: str(path) for target, path in exports.items()},
    }
    receipt_path = workspace / "renders" / "planar_render_delivery.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    (workspace / "renders" / "planar_shots.json").write_text(
        json.dumps({"schema": "org.ovolab.vidovo.planar-shots/1", "shots": shots}, indent=2) + "\n",
        encoding="utf-8",
    )
    (workspace / "renders" / "planar_candidates.json").write_text(
        json.dumps({"schema": "org.ovolab.vidovo.planar-candidates/1", "candidates": candidates_for_review}, indent=2) + "\n",
        encoding="utf-8",
    )
    proof = {
        "schema": "uep.proof-bundle/1",
        "project_id": project.manifest.project_id,
        "gates": {
            "schema_integrity": export_proof["gates"]["schema_integrity"] if export_proof else "PASS",
            "structural_roundtrip": export_proof["gates"]["structural_roundtrip"] if export_proof else "PASS",
            "technical_qa": "PASS",
            "visual_parity": "PASS" if all(shot["quality"]["visual"]["status"] == "PASS" for shot in shots) else "WARNING",
            "perceptual_qa": "UNCHECKED",
            "editorial_qa": "UNCHECKED",
            "host_verification": "UNCHECKED",
        },
        "overall": "PARTIAL",
        "visual_metrics": [shot["quality"]["visual"] for shot in shots],
        "visual_skipped_sources": [],
    }
    from agent360.director_v2.production_bridge import audit_rendered_shots_with_director

    selected_planar_candidates = []
    for clip in clips:
        candidate = _candidate_for_flat_clip(planar_candidates_by_range, clip)
        if candidate is not None:
            selected_planar_candidates.append(candidate)
    director_audit = audit_rendered_shots_with_director(
        shots,
        job=job,
        renders_dir=workspace / "renders",
        selected_candidates=selected_planar_candidates or None,
        candidate_pool=planar_candidate_pool or None,
    )
    render_result = {
        "status": "DELIVERED",
        "shots": shots,
        "successful_shots": shots,
        "proof": proof,
        "exports": exports,
        "receipt": str(receipt_path),
        "project_path": str(project.path),
        "rhythm_sound_plan": director_audit["rhythm_sound_plan"],
        "film_critic": director_audit["film_critic"],
        "pixel_verification": director_audit["pixel_verification"],
        "color_match_plan": director_audit["color_match_plan"],
    }
    result = finalize_delivery(
        job,
        workspace,
        shots,
        candidates_for_review,
        [],
        [str(receipt_path)],
        project=project,
        render_result=render_result,
    )
    result["project_path"] = str(project.path)
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    report("VALIDATE", 0.9)
    return result
