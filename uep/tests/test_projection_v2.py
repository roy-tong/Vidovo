"""Phase R0 tests (PROJ-001..008): ProjectionDescriptorV2, L0-L4 detection, PlanarTransformGraph, MediaClock & Validator."""

from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pytest
from PIL import Image

from uep.media_clock import MediaClock
from uep.planar_transform import (
    PlanarTransformGraph,
    PlanarTransformKeyframe,
    validate_planar_transform,
)
from uep.project import RenderRecipe, Representation, ShotBinding, UEPProject, model_sha256, sha256_file
from uep.projection import (
    EvidenceItem,
    ProjectionDescriptorV2,
    apply_projection_override,
    detect_projection,
    fuse_projection_evidence,
    probe_media_stream,
)
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.synthetic import create_synthetic_video
from uep.timeline import build_timeline
from uep.validation import validate_project


def _make_video(
    path: Path,
    *,
    width: int,
    height: int,
    duration_s: int = 2,
    fps: int = 10,
    extra_args: list[str] | None = None,
) -> Path:
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_s}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
    ]
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(str(path))
    subprocess.run(cmd, check=True)
    return path


def _make_dual_fisheye_image(path: Path, width: int = 640, height: int = 320) -> Path:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    half = width // 2
    yy, xx = np.mgrid[0:height, 0:half]
    cy, cx = height / 2.0, half / 2.0
    radius = min(height, half) * 0.42
    disc = np.hypot(yy - cy, xx - cx) <= radius
    img[:, :half][disc] = (140, 180, 210)
    img[:, half:][disc] = (130, 175, 200)
    Image.fromarray(img).save(path)
    return path


def test_2_1_flat_cinema_video_is_classified_rectilinear_not_panoramic(tmp_path):
    cinema = _make_video(tmp_path / "cinema_2_1.mp4", width=640, height=320)
    desc = detect_projection(cinema)

    assert desc.schema_ == "uep.projection-descriptor/2"
    assert desc.projection.type == "RECTILINEAR"
    assert desc.classification.status in ("CONFIRMED", "PROBABLE")
    assert desc.is_planar is True
    assert desc.is_panoramic is False
    # 2:1 aspect ratio is recorded only as a weak hint
    assert any(ev.evidence_id == "geometry.aspect_2_1_weak_hint" and ev.weight <= 0.2 for ev in desc.classification.evidence)


def test_true_equirectangular_mp4_is_confirmed_panoramic(tmp_path):
    sphere = tmp_path / "sphere.mp4"
    create_synthetic_video(sphere, width=320, height=160, frame_rate=10, duration_ns=2_000_000_000)

    desc = detect_projection(sphere)

    assert desc.projection.type == "EQUIRECTANGULAR"
    assert desc.classification.status == "CONFIRMED"
    assert desc.projection.horizontal_coverage_deg == 360.0
    assert desc.projection.vertical_coverage_deg == 180.0
    assert desc.is_panoramic is True
    assert desc.capabilities.can_decode is True
    assert desc.capabilities.can_reproject is True


def test_conflicting_sv3d_metadata_on_flat_video_enters_conflicted(tmp_path):
    bad = _make_video(
        tmp_path / "bogus_erp_flat.mp4",
        width=640,
        height=320,
        extra_args=["-metadata", "projection_type=equirectangular", "-movflags", "+faststart+use_metadata_tags"],
    )

    desc = detect_projection(bad)

    assert desc.classification.status == "CONFLICTED"
    assert desc.projection.type == "UNDETERMINED"
    assert desc.classification.conflict_refs
    assert desc.is_actionable is False


def test_dual_fisheye_geometry_and_device_adapters(tmp_path):
    df_img = _make_dual_fisheye_image(tmp_path / "dual_fisheye.png")
    desc = detect_projection(df_img)

    assert desc.projection.type == "DUAL_FISHEYE"
    assert desc.is_raw_dual_fisheye is True
    assert desc.capabilities.needs_stitching is True

    # Corrupt/unreadable file returns UNDETERMINED, never crashes or guesses
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not-a-valid-video")
    broken_desc = detect_projection(broken)
    assert broken_desc.projection.type == "UNDETERMINED"
    assert broken_desc.classification.status == "UNDETERMINED"
    assert broken_desc.capabilities.can_decode is False


def test_human_override_preserves_original_judgment_and_history(tmp_path):
    cinema = _make_video(tmp_path / "flat.mp4", width=360, height=640)
    original = detect_projection(cinema)
    assert original.projection.type == "RECTILINEAR"

    overridden = apply_projection_override(
        original,
        "EQUIRECTANGULAR",
        operator="roy",
        reason="manual spherical override test",
    )

    assert overridden.projection.type == "EQUIRECTANGULAR"
    assert overridden.classification.status == "HUMAN_OVERRIDDEN"
    assert overridden.override is not None
    assert overridden.override.original_projection.type == "RECTILINEAR"
    assert overridden.override.original_status == original.classification.status
    assert overridden.override.operator == "roy"
    # Historical evidence preserved
    assert len(overridden.classification.evidence) == len(original.classification.evidence) + 1


def test_aspect_2_1_alone_cannot_confirm_equirectangular():
    probe = probe_media_stream(Path("/nonexistent/missing.mp4")).model_copy(
        update={"width": 3840, "height": 1920, "probe_error": None}
    )
    weak = [
        EvidenceItem(
            evidence_id="geometry.aspect_2_1_weak_hint",
            layer="L2_GEOMETRY",
            kind="aspect_ratio",
            supports="EQUIRECTANGULAR",
            score=0.25,
            confidence=0.20,
            weight=0.15,
        )
    ]
    proj, cls = fuse_projection_evidence(weak, probe)
    assert proj.type == "UNDETERMINED"
    assert cls.status == "AMBIGUOUS"


def test_uep_project_single_source_of_truth_projection_and_planar_validation(tmp_path):
    flat = _make_video(tmp_path / "cinema_2_1.mp4", width=640, height=320, duration_s=2, fps=25)
    rendered = _make_video(tmp_path / "shot_001.mp4", width=640, height=320, duration_s=1, fps=25)
    project = UEPProject.create(tmp_path / "planar_v2.uep", "Planar V2 Test")
    desc = detect_projection(flat)
    asset = project.register_asset(flat, projection=desc)

    loaded = project.get_asset_projection(asset.asset_id)
    assert loaded is not None
    assert loaded.projection.type == "RECTILINEAR"
    assert asset.projection_ref == f"assets/projections/{asset.asset_id}.json"

    ptg = PlanarTransformGraph(
        transform_id="ptg_shot_001",
        asset_id=asset.asset_id,
        source_width=640,
        source_height=320,
        output_width=640,
        output_height=320,
        framing_mode="ORIGINAL_FRAMING",
        motion_mode="PRESERVE",
        keyframes=[
            PlanarTransformKeyframe(media_time_ns=0, cx=0.5, cy=0.5, width=1.0, height=1.0),
            PlanarTransformKeyframe(media_time_ns=1_000_000_000, cx=0.5, cy=0.5, width=1.0, height=1.0),
        ],
    )
    project.save_planar_transform(ptg)
    assert validate_planar_transform(ptg)["status"] == "PASS"

    camera = VirtualCamera(
        camera_id="vcam_shot_001",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )
    project.save_virtual_camera(camera)
    recipe = RenderRecipe(
        recipe_id="recipe_shot_001",
        asset_id=asset.asset_id,
        asset_sha256=asset.sha256,
        camera_id=camera.camera_id,
        virtual_camera_sha256=model_sha256(camera),
        source_range_ns=(0, 1_000_000_000),
        output_width=640,
        output_height=320,
        frame_rate_num=25,
        frame_rate_den=1,
        backend="planar-v2",
        backend_version="2.0.0",
    )
    project.save_render_recipe(recipe)
    out_sha = sha256_file(rendered)
    rendered.with_suffix(".mp4.json").write_text(
        json.dumps(
            {
                "schema": "uep.render-result/1",
                "render_recipe_sha256": recipe.content_sha256(),
                "output_sha256": out_sha,
                "frame_count": 25,
                "audio": "NOT_PRESENT",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rep = Representation(
        representation_id="rep_shot_001",
        asset_id=asset.asset_id,
        kind="rendered_shot",
        uri=rendered.as_uri(),
        sha256=out_sha,
        duration_ns=1_000_000_000,
        width=640,
        height=320,
        frame_rate_num=25,
        frame_rate_den=1,
        render_recipe_sha256=recipe.content_sha256(),
    )
    project.add_representation(rep)
    project.add_shot(
        ShotBinding(
            shot_id="shot_001",
            clip_instance_id="clip_001",
            asset_id=asset.asset_id,
            representation_id=rep.representation_id,
            virtual_camera_id=camera.camera_id,
            render_recipe_sha256=recipe.content_sha256(),
            source_range_ns=(0, 1_000_000_000),
        )
    )
    build_timeline(project)

    proof = validate_project(project)
    assert proof["gates"]["schema_integrity"] == "PASS"
    assert proof["gates"]["technical_qa"] == "PASS"
    # Planar 2:1 movie MUST mark spherical seam/reprojection as NOT_APPLICABLE!
    rule = proof["rule_verdicts"][0]
    assert rule["domain"] == "PLANAR"
    assert rule["spherical_seam_and_reprojection"] == "NOT_APPLICABLE"
    assert rule["spherical_camera"] == "NOT_APPLICABLE"
    assert rule["planar_transform_bounds"] == "PASS"


def test_media_clock_pts_ns_frame_and_otio_roundtrip():
    clock = MediaClock.from_rational(30000, 1001, time_base_num=1, time_base_den=90000, first_pts=9000)
    t_ns = clock.pts_to_ns(9000 + 90000)
    assert t_ns == 1_000_000_000
    assert clock.ns_to_pts(t_ns) == 99000

    otio_range = clock.to_otio_range(1_000_000_000, 4_000_000_000)
    start_ns, end_ns = clock.from_otio_range(otio_range)
    assert abs(start_ns - 1_000_000_000) <= 10
    assert abs(end_ns - 4_000_000_000) <= 10
