from __future__ import annotations

import json
import math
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
from uep.planar_transform import validate_planar_transform
from uep.project import RenderRecipe, UEPProject, sha256_file
from uep.projection import ProjectionDescriptorV2, detect_projection
from uep.quality import validate_mp4_output
from uep.reproject import render_perspective
from uep.spatial import VirtualCamera
from uep.stream_render import validate_stream_render
from uep.temporal import TimeBase

PLANAR_BACKENDS = {"ffmpeg-planar", "planar-v2", "planar-cpu", "planar-ffmpeg"}
SPHERICAL_BACKENDS = {
    "cpu-stream-reference",
    "cpu-reference",
    "reference-cpu",
    "stream-reference",
    "uep.render",
    "openosv",
    "insv-studio",
    "gopro-max",
    "gpu-metal",
    "gpu-cuda",
}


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


def _resolve_asset_projection(
    project: UEPProject,
    asset,
    source_path: Path,
    recipe: Optional[RenderRecipe],
) -> tuple[Optional[ProjectionDescriptorV2], str, bool]:
    """Read authoritative ProjectionDescriptorV2 from UEP registry without guessing by aspect ratio.

    Returns (descriptor, effective_domain, legacy_migrated) where effective_domain is
    'SPATIAL', 'PLANAR', 'CONFLICTED', or 'UNDETERMINED'.
    """
    if asset.projection_ref:
        descriptor = project.get_asset_projection(asset.asset_id)
        if descriptor is None:
            return None, "UNDETERMINED", False
        if descriptor.classification.status in ("CONFLICTED", "AMBIGUOUS"):
            return descriptor, "CONFLICTED", False
        if descriptor.is_panoramic:
            return descriptor, "SPATIAL", False
        if descriptor.is_planar:
            return descriptor, "PLANAR", False
        return descriptor, "UNDETERMINED", False

    # Legacy project without projection_ref: detect via L0-L4 evidence, never via aspect ratio alone.
    descriptor = detect_projection(source_path, asset_id=asset.asset_id) if source_path.is_file() else None
    backend = (recipe.backend or "").lower() if recipe else ""
    if descriptor is not None:
        if descriptor.classification.status == "CONFLICTED":
            return descriptor, "CONFLICTED", True
        # Respect explicit planar backend in legacy projects
        if backend in PLANAR_BACKENDS:
            return descriptor, "PLANAR", True
        # Respect explicit spherical backend for legacy 2:1 spherical synthetic/pre-V2 projects
        # unless L1 metadata explicitly declares rectilinear or geometry is clearly non-2:1
        if backend in SPHERICAL_BACKENDS:
            non_erp_aspect = any(
                ev.evidence_id == "geometry.non_erp_aspect" for ev in descriptor.classification.evidence
            )
            l1_rectilinear = any(
                ev.layer == "L1_METADATA" and ev.supports == "RECTILINEAR"
                for ev in descriptor.classification.evidence
            )
            if not non_erp_aspect and not l1_rectilinear:
                return descriptor, "SPATIAL", True
        if descriptor.is_panoramic:
            return descriptor, "SPATIAL", True
        if descriptor.is_planar:
            return descriptor, "PLANAR", True
    if backend in PLANAR_BACKENDS:
        return descriptor, "PLANAR", True
    return descriptor, "UNDETERMINED", True


def _validate_spatial_camera(camera: VirtualCamera) -> dict:
    errors: List[str] = []
    max_angular_speed = 0.0
    for kf in camera.keyframes:
        norm = math.hypot(*kf.quaternion_wxyz)
        if abs(norm - 1.0) > 1e-3:
            errors.append(f"non-unit quaternion at {kf.media_time_ns}ns: norm={norm:.4f}")
        if not (0.05 < kf.hfov_rad < math.pi):
            errors.append(f"invalid hfov_rad at {kf.media_time_ns}ns: {kf.hfov_rad:.4f}")
    for first, second in zip(camera.keyframes, camera.keyframes[1:]):
        dt = (second.media_time_ns - first.media_time_ns) / 1_000_000_000.0
        if dt <= 0:
            continue
        dot = abs(sum(a * b for a, b in zip(first.quaternion_wxyz, second.quaternion_wxyz)))
        angle = 2.0 * math.acos(min(1.0, max(-1.0, dot)))
        max_angular_speed = max(max_angular_speed, angle / dt)
    return {
        "status": "FAIL" if errors else "PASS",
        "keyframe_count": len(camera.keyframes),
        "max_angular_speed_rad_s": round(max_angular_speed, 4),
        "errors": errors,
    }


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


def validate_project(project: UEPProject, measured_shots: Optional[list[dict]] = None) -> Dict:
    integrity_errors: List[str] = []
    measured_by_id = {
        str(shot.get("shot_id")): shot
        for shot in (measured_shots or [])
        if shot.get("shot_id") and shot.get("quality")
    }
    assets = {asset.asset_id: asset for asset in project.assets()}
    representations = project.representations()
    for asset in assets.values():
        error = _check_file(asset.uri, asset.sha256)
        if error:
            integrity_errors.append(error)
        if asset.projection_ref:
            try:
                project.get_asset_projection(asset.asset_id)
            except Exception as exc:
                integrity_errors.append(str(exc))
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
    projection_checks: List[dict] = []
    spatial_checks: List[dict] = []
    planar_checks: List[dict] = []
    rule_verdicts: List[dict] = []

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

        descriptor, domain, legacy_migrated = _resolve_asset_projection(project, asset, source_path, recipe)
        proj_verdict = (
            "FAIL"
            if domain == "CONFLICTED"
            else "UNCHECKED"
            if domain == "UNDETERMINED"
            else "PASS"
        )
        projection_checks.append(
            {
                "shot_id": shot.shot_id,
                "asset_id": asset.asset_id,
                "domain": domain,
                "projection_type": descriptor.projection.type if descriptor else "UNDETERMINED",
                "classification_status": descriptor.classification.status if descriptor else "UNDETERMINED",
                "legacy_projection_migrated": legacy_migrated,
                "status": proj_verdict,
            }
        )

        perceptual_expected_count += 1
        perceptual = (sidecar or {}).get("perceptual_qa") or {}
        if perceptual.get("status") == "FAIL":
            perceptual_errors.append(f"perceptual quality failed: {shot.shot_id}")
        if _has_perceptual_metrics(perceptual):
            perceptual_metrics.append({**perceptual, "shot_id": shot.shot_id})
            perceptual_warnings.extend(perceptual.get("warnings", []))

        known_quality = (measured_by_id.get(shot.shot_id) or {}).get("quality") or {}

        technical_checked = True
        known_technical = known_quality.get("technical")
        if known_technical:
            metrics = dict(known_technical)
            metrics["gate"] = "technical_qa"
            metrics["shot_id"] = shot.shot_id
            technical_metrics.append(metrics)
            if metrics.get("status") != "PASS":
                technical_errors.append(f"technical quality failed: {shot.shot_id}: {metrics.get('reasons')}")
        else:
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

        # Split spatial vs planar validation strictly by authoritative projection domain
        shot_rules = {
            "shot_id": shot.shot_id,
            "domain": domain,
            "projection_fact": proj_verdict,
            "spherical_camera": "NOT_APPLICABLE",
            "spherical_seam_and_reprojection": "NOT_APPLICABLE",
            "planar_transform_bounds": "NOT_APPLICABLE",
        }

        if domain == "PLANAR":
            visual_skipped.append(str(source_path))
            transform = project.load_planar_transform(f"ptg_{shot.shot_id}")
            if transform is not None:
                pt_result = validate_planar_transform(transform)
                shot_rules["planar_transform_bounds"] = (
                    "PASS" if pt_result["status"] in ("PASS", "PASS_WITH_GAP") else "FAIL"
                )
                planar_checks.append({"shot_id": shot.shot_id, **pt_result})
                if pt_result["status"] == "FAIL":
                    technical_errors.append(
                        f"planar transform validation failed: {shot.shot_id}: {pt_result['errors']}"
                    )
            else:
                shot_rules["planar_transform_bounds"] = "UNCHECKED"
                planar_checks.append(
                    {
                        "shot_id": shot.shot_id,
                        "status": "UNCHECKED",
                        "reason": "no planar transform graph persisted for shot",
                    }
                )
            rule_verdicts.append(shot_rules)
            continue

        if domain in ("CONFLICTED", "UNDETERMINED"):
            visual_skipped.append(str(source_path))
            shot_rules["spherical_seam_and_reprojection"] = "UNCHECKED"
            shot_rules["planar_transform_bounds"] = "UNCHECKED"
            if domain == "CONFLICTED":
                integrity_errors.append(f"conflicted projection for asset {asset.asset_id} on shot {shot.shot_id}")
            rule_verdicts.append(shot_rules)
            continue

        # SPATIAL domain validation
        source_suffix = source_path.suffix.lower()
        if source_suffix == ".mp4" and not _is_equirectangular_video(source_path):
            visual_skipped.append(str(source_path))
            rule_verdicts.append(shot_rules)
            continue

        if camera_path.is_file():
            try:
                camera = VirtualCamera.model_validate_json(camera_path.read_text(encoding="utf-8"))
                cam_check = _validate_spatial_camera(camera)
                shot_rules["spherical_camera"] = cam_check["status"]
                spatial_checks.append({"shot_id": shot.shot_id, **cam_check})
                if cam_check["status"] == "FAIL":
                    visual_errors.append(f"spatial camera invalid: {shot.shot_id}: {cam_check['errors']}")
            except Exception as error:
                shot_rules["spherical_camera"] = "FAIL"
                visual_errors.append(f"{shot.shot_id}: camera parse error: {error}")
                rule_verdicts.append(shot_rules)
                continue
        else:
            shot_rules["spherical_camera"] = "FAIL"
            rule_verdicts.append(shot_rules)
            continue

        if source_suffix not in (".mp4", ".png", ".jpg", ".jpeg"):
            shot_rules["spherical_seam_and_reprojection"] = "UNCHECKED"
            rule_verdicts.append(shot_rules)
            continue

        known_visual = known_quality.get("visual")
        if known_visual:
            visual_checked = True
            metrics = dict(known_visual)
            metrics["shot_id"] = shot.shot_id
            visual_metrics.append(metrics)
            shot_rules["spherical_seam_and_reprojection"] = metrics.get("status", "UNCHECKED")
            if metrics.get("status") != "PASS":
                visual_errors.append(f"visual parity failed: {shot.shot_id}")
        else:
            visual_checked = True
            try:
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
                shot_rules["spherical_seam_and_reprojection"] = metrics["status"]
                if metrics["status"] != "PASS":
                    visual_errors.append(f"visual parity failed: {shot.shot_id}")
            except Exception as error:
                shot_rules["spherical_seam_and_reprojection"] = "FAIL"
                visual_errors.append(f"{shot.shot_id}: {error}")
        rule_verdicts.append(shot_rules)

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
        "projection_checks": projection_checks,
        "spatial_checks": spatial_checks,
        "planar_checks": planar_checks,
        "rule_verdicts": rule_verdicts,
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
