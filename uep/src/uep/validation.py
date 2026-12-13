from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import unquote, urlparse

import av
import imageio_ffmpeg
import numpy as np
import opentimelineio as otio
from PIL import Image

from uep.delivery import _timeline_signature
from uep.media import EquirectangularSphericalStream
from uep.project import RenderRecipe, UEPProject, sha256_file
from uep.quality import validate_mp4_output
from uep.reproject import render_perspective
from uep.spatial import VirtualCamera
from uep.stream_render import validate_stream_render
from uep.temporal import TimeBase


def _path_from_uri(uri: str) -> Path:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        raise ValueError(f"only local file URIs are supported by this validator: {uri}")
    return Path(unquote(parsed.path))


def _is_equirectangular_video(path: Path) -> bool:
    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                return False
            video = container.streams.video[0]
            return video.height > 0 and 1.9 <= video.width / video.height <= 2.1
    except Exception:
        return False


def _check_file(uri: str, expected_sha256: str) -> Optional[str]:
    path = _path_from_uri(uri)
    if not path.is_file():
        return f"missing file: {path}"
    actual = sha256_file(path)
    if actual != expected_sha256:
        return f"sha256 mismatch: {path}: expected {expected_sha256}, got {actual}"
    return None


def _load_recipe_for_shot(project: UEPProject, recipe_hash: str) -> Optional[RenderRecipe]:
    for path in (project.path / "spatial" / "render_recipes").glob("*.json"):
        recipe = RenderRecipe.model_validate_json(path.read_text(encoding="utf-8"))
        if recipe.content_sha256() == recipe_hash:
            return recipe
    return None


def _visual_metrics(
    source_path: Path,
    output_path: Path,
    camera: VirtualCamera,
    recipe: RenderRecipe,
    frame_count: int,
) -> Dict:
    time_base = TimeBase(num=recipe.frame_rate_den, den=recipe.frame_rate_num)
    frame_indices = sorted(set((0, frame_count // 2, frame_count - 1)))
    selection = "+".join(f"eq(n\\,{index})" for index in frame_indices)
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(output_path),
        "-vf",
        f"select={selection}",
        "-fps_mode",
        "vfr",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    decoded = subprocess.run(command, check=True, capture_output=True).stdout
    frame_size = recipe.output_width * recipe.output_height * 3
    if len(decoded) != len(frame_indices) * frame_size:
        raise ValueError(
            f"decoded frame count mismatch: expected {len(frame_indices)}, got {len(decoded) // frame_size}"
        )
    spherical = np.asarray(Image.open(source_path).convert("RGB"))
    start_ns, _ = recipe.rendered_range_ns
    errors = []
    for output_index, frame_index in enumerate(frame_indices):
        media_time_ns = start_ns + time_base.frame_to_ns(frame_index)
        pose = camera.at(media_time_ns)
        expected = render_perspective(
            spherical,
            recipe.output_width,
            recipe.output_height,
            pose.hfov_rad,
            pose.quaternion_wxyz,
        ).astype(np.float64)
        actual = np.frombuffer(
            decoded[output_index * frame_size : (output_index + 1) * frame_size], dtype=np.uint8
        ).reshape(recipe.output_height, recipe.output_width, 3).astype(np.float64)
        errors.append(float(np.mean(np.abs(expected - actual))))
    return {
        "sampled_frame_indices": frame_indices,
        "mean_absolute_error_per_frame": errors,
        "mean_absolute_error": float(np.mean(errors)),
        "threshold": 12.0,
        "codec_lossy_comparison": True,
    }


def _has_perceptual_metrics(metric: dict) -> bool:
    sharpness = metric.get("sharpness") or {}
    motion = metric.get("motion") or {}
    completeness = metric.get("completeness") or {}
    return (
        "minimum" in sharpness
        and "mean" in sharpness
        and "max_angular_speed_rad_s" in motion
        and "min_subject_completeness" in completeness
    )


def validate_project(project: UEPProject) -> Dict:
    integrity_errors: List[str] = []
    assets = {asset.asset_id: asset for asset in project.assets()}
    representations = project.representations()
    for asset in assets.values():
        error = _check_file(asset.uri, asset.sha256)
        if error:
            integrity_errors.append(error)
    for representation in representations.values():
        error = _check_file(representation.uri, representation.sha256)
        if error:
            integrity_errors.append(error)
    for shot in project.shots():
        if shot.asset_id not in assets:
            integrity_errors.append(f"missing asset reference: {shot.asset_id}")
        if shot.representation_id not in representations:
            integrity_errors.append(f"missing representation reference: {shot.representation_id}")
        camera_path = project.path / "spatial" / "virtual_cameras" / f"{shot.virtual_camera_id}.json"
        if not camera_path.exists():
            integrity_errors.append(f"missing virtual camera: {shot.virtual_camera_id}")
        recipe = _load_recipe_for_shot(project, shot.render_recipe_sha256)
        if recipe is None:
            integrity_errors.append(f"missing or modified render recipe: {shot.render_recipe_sha256}")
        elif shot.asset_id in assets and recipe.asset_sha256 != assets[shot.asset_id].sha256:
            integrity_errors.append(f"recipe asset hash mismatch: {shot.shot_id}")

    structural_errors: List[str] = []
    try:
        expected = [
            {
                "name": shot.shot_id,
                "start_seconds": shot.handle_before_ns / 1_000_000_000,
                "duration_seconds": (shot.source_range_ns[1] - shot.source_range_ns[0]) / 1_000_000_000,
            }
            for shot in project.shots()
        ]
        timeline_path = project.path / "timelines" / "main.otio"
        timeline = otio.adapters.read_from_file(str(timeline_path))
        actual = _timeline_signature(timeline)
        for expected_clip, actual_clip in zip(expected, actual):
            if expected_clip["name"] != actual_clip["name"]:
                structural_errors.append(f"clip name mismatch: {expected_clip} != {actual_clip}")
            if abs(expected_clip["start_seconds"] - actual_clip["start_seconds"]) > 1e-9:
                structural_errors.append(f"clip start mismatch: {expected_clip} != {actual_clip}")
            if abs(expected_clip["duration_seconds"] - actual_clip["duration_seconds"]) > 1e-9:
                structural_errors.append(f"clip duration mismatch: {expected_clip} != {actual_clip}")
        if len(expected) != len(actual):
            structural_errors.append(f"clip count mismatch: expected {len(expected)}, got {len(actual)}")
    except Exception as error:
        structural_errors.append(str(error))

    technical_metrics = []
    technical_errors: List[str] = []
    technical_checked = False
    visual_metrics = []
    visual_errors: List[str] = []
    visual_skipped: List[str] = []
    visual_checked = False
    perceptual_metrics = []
    perceptual_errors: List[str] = []
    perceptual_warnings: List[str] = []
    perceptual_expected_count = 0
    for shot in project.shots():
        representation = representations.get(shot.representation_id)
        asset = assets.get(shot.asset_id)
        recipe = _load_recipe_for_shot(project, shot.render_recipe_sha256)
        camera_path = project.path / "spatial" / "virtual_cameras" / f"{shot.virtual_camera_id}.json"
        if not representation or not asset or not recipe:
            continue
        source_path = _path_from_uri(asset.uri)
        output_path = _path_from_uri(representation.uri)
        sidecar = None
        sidecar_error = None
        try:
            sidecar_path = output_path.with_suffix(output_path.suffix + ".json")
            sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        except Exception as error:
            sidecar_error = error

        perceptual_expected_count += 1
        perceptual = (sidecar or {}).get("perceptual_qa") or {}
        if perceptual.get("status") == "FAIL":
            perceptual_errors.append(f"perceptual quality failed: {shot.shot_id}")
        if _has_perceptual_metrics(perceptual):
            perceptual_metrics.append({**perceptual, "shot_id": shot.shot_id})
            perceptual_warnings.extend(perceptual.get("warnings", []))

        technical_checked = True
        try:
            if sidecar is None:
                raise sidecar_error
            metrics = validate_mp4_output(
                output_path,
                expected_width=recipe.output_width,
                expected_height=recipe.output_height,
                expected_fps=Fraction(recipe.frame_rate_num, recipe.frame_rate_den),
                expected_frames=sidecar["frame_count"],
                expected_has_audio=sidecar.get("audio") == "PRESERVED_AAC",
                expected_recipe_sha256=recipe.content_sha256(),
                expected_output_sha256=representation.sha256,
            )
            metrics["gate"] = "technical_qa"
            metrics["shot_id"] = shot.shot_id
            technical_metrics.append(metrics)
            if metrics["status"] != "PASS":
                technical_errors.append(
                    f"technical quality failed: {shot.shot_id}: {metrics['reasons']}"
                )
        except Exception as error:
            technical_errors.append(f"{shot.shot_id}: {error}")

        source_suffix = source_path.suffix.lower()
        if source_suffix not in (".mp4", ".png", ".jpg", ".jpeg"):
            continue
        if source_suffix == ".mp4" and not _is_equirectangular_video(source_path):
            visual_skipped.append(str(source_path))
            continue
        visual_checked = True
        try:
            camera = VirtualCamera.model_validate_json(camera_path.read_text(encoding="utf-8"))
            if source_suffix == ".mp4":
                with EquirectangularSphericalStream(source_path) as stream:
                    metrics = validate_stream_render(stream, camera, recipe, output_path)
            else:
                if sidecar is None:
                    raise sidecar_error
                metrics = _visual_metrics(
                    source_path,
                    output_path,
                    camera,
                    recipe,
                    sidecar["frame_count"],
                )
                metrics["gate"] = "visual_parity"
                metrics["status"] = (
                    "PASS" if metrics["mean_absolute_error"] <= metrics["threshold"] else "FAIL"
                )
            metrics["shot_id"] = shot.shot_id
            visual_metrics.append(metrics)
            if metrics["status"] != "PASS":
                visual_errors.append(f"visual parity failed: {shot.shot_id}")
        except Exception as error:
            visual_errors.append(f"{shot.shot_id}: {error}")

    perceptual_gate = (
        "FAIL"
        if perceptual_errors
        else "UNCHECKED"
        if not perceptual_metrics or len(perceptual_metrics) != perceptual_expected_count
        else "WARNING"
        if any(metric.get("status") == "WARNING" for metric in perceptual_metrics)
        else "PASS"
        if all(metric.get("status") == "PASS" for metric in perceptual_metrics)
        else "UNCHECKED"
    )
    gates = {
        "schema_integrity": "FAIL" if integrity_errors else "PASS",
        "structural_roundtrip": "FAIL" if structural_errors else "PASS",
        "technical_qa": "FAIL" if technical_errors else ("PASS" if technical_checked else "UNCHECKED"),
        "visual_parity": "FAIL" if visual_errors else ("PASS" if visual_checked else "UNCHECKED"),
        "perceptual_qa": perceptual_gate,
        "editorial_qa": "UNCHECKED",
        "host_verification": "UNCHECKED",
    }
    proof = {
        "schema": "uep.proof-bundle/1",
        "project_id": project.manifest.project_id,
        "gates": gates,
        "overall": "FAIL" if "FAIL" in gates.values() else "PARTIAL",
        "integrity_errors": integrity_errors,
        "structural_errors": structural_errors,
        "technical_errors": technical_errors,
        "technical_metrics": technical_metrics,
        "visual_errors": visual_errors,
        "visual_metrics": visual_metrics,
        "visual_skipped_sources": visual_skipped,
        "perceptual_errors": perceptual_errors,
        "perceptual_warnings": perceptual_warnings,
        "perceptual_metrics": perceptual_metrics,
        "host_verification_reason": "No supported NLE host application was detected or invoked.",
        "evidence_refs": [
            "manifest.json",
            "assets/registry.json",
            "assets/representations.json",
            "timelines/main.otio",
            "bindings/shot_media_map.json",
        ],
    }
    (project.path / "receipts" / "validation.json").write_text(
        json.dumps(proof, indent=2) + "\n", encoding="utf-8"
    )
    (project.path / "receipts" / "proof_bundle.json").write_text(
        json.dumps(proof, indent=2) + "\n", encoding="utf-8"
    )
    return proof
