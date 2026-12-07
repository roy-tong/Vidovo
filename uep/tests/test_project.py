import json
import math

import opentimelineio as otio

from uep.project import (
    Asset,
    RenderRecipe,
    Representation,
    ShotBinding,
    UEPProject,
    sha256_file,
    model_sha256,
)
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.timeline import build_timeline


def test_package_timeline_preserves_identity_and_handles(tmp_path):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"original-media-placeholder")
    rendered = tmp_path / "shot_001.mp4"
    rendered.write_bytes(b"rendered-media-placeholder")
    project = UEPProject.create(tmp_path / "demo.uep", "Demo")
    asset = project.register_asset(source)
    camera = VirtualCamera(
        camera_id="vcam_001",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=[1, 0, 0, 0],
                hfov_rad=math.pi / 2,
            )
        ],
    )
    project.save_virtual_camera(camera)
    recipe = RenderRecipe(
        recipe_id="recipe_001",
        asset_id=asset.asset_id,
        asset_sha256=asset.sha256,
        camera_id=camera.camera_id,
        virtual_camera_sha256=model_sha256(camera),
        source_range_ns=(2_000_000_000, 8_000_000_000),
        handle_before_ns=2_000_000_000,
        handle_after_ns=2_000_000_000,
        output_width=1920,
        output_height=1080,
        frame_rate_num=30,
        frame_rate_den=1,
        backend="cpu-reference",
        backend_version="0.1.0",
    )
    representation = Representation(
        representation_id="render_001",
        asset_id=asset.asset_id,
        kind="rendered_shot",
        uri=rendered.as_uri(),
        sha256=sha256_file(rendered),
        duration_ns=10_000_000_000,
        width=1920,
        height=1080,
        render_recipe_sha256=recipe.content_sha256(),
    )
    project.add_representation(representation)
    shot = ShotBinding(
        shot_id="shot_001",
        clip_instance_id="clip_001",
        asset_id=asset.asset_id,
        representation_id=representation.representation_id,
        virtual_camera_id=camera.camera_id,
        render_recipe_sha256=recipe.content_sha256(),
        source_range_ns=(2_000_000_000, 8_000_000_000),
        handle_before_ns=2_000_000_000,
        handle_after_ns=2_000_000_000,
    )
    project.add_shot(shot)

    timeline = build_timeline(project)
    loaded = UEPProject.open(project.path)

    clip = timeline.tracks[0][0]
    assert clip.name == "shot_001"
    assert clip.source_range.start_time.to_seconds() == 2
    assert clip.source_range.duration.to_seconds() == 6
    assert clip.media_reference.available_range.duration.to_seconds() == 10
    assert clip.metadata["org.ovolab.uep"]["shot_id"] == "shot_001"
    assert clip.metadata["org.ovolab.uep"]["clip_instance_id"] == "clip_001"
    assert clip.metadata["org.ovolab.uep"]["representation_id"] == "render_001"
    assert loaded.manifest.name == "Demo"
    assert len(loaded.shots()) == 1
    assert json.loads((project.path / "timelines" / "main.otio").read_text())["OTIO_SCHEMA"] == "Timeline.1"


def test_asset_registration_hashes_without_modifying_source(tmp_path):
    source = tmp_path / "source.insv"
    original = b"\x00\x01private-camera-data"
    source.write_bytes(original)
    project = UEPProject.create(tmp_path / "demo.uep", "Demo")

    asset = project.register_asset(source)

    assert isinstance(asset, Asset)
    assert len(asset.sha256) == 64
    assert source.read_bytes() == original
    assert asset.uri == source.as_uri()


def test_uep_stores_opaque_vidovo_extension(tmp_path):
    project = UEPProject.create(tmp_path / "extension.uep", "Extension")
    payload = {"schema": "org.ovolab.vidovo.spatial-graph/1", "graph_id": "graph_001"}

    project.save_extension("org.ovolab.vidovo", "spatial_graph", payload)

    assert project.read_extension("org.ovolab.vidovo", "spatial_graph") == payload


def test_extension_rejects_unsafe_document_id(tmp_path):
    project = UEPProject.create(tmp_path / "extension.uep", "Extension")

    import pytest
    with pytest.raises(ValueError, match="safe characters"):
        project.save_extension("org.ovolab.vidovo", "../escape", {})


def test_missing_codec_recipe_preserves_project_integrity_validation(tmp_path, monkeypatch):
    from uep.validation import validate_project

    monkeypatch.setenv("VIDOVO_VIDEO_CODEC", "h264_videotoolbox")
    source = tmp_path / "source.mp4"
    source.write_bytes(b"legacy-source")
    rendered = tmp_path / "rendered.mp4"
    rendered.write_bytes(b"legacy-rendered-output")
    project = UEPProject.create(tmp_path / "legacy.uep", "Legacy")
    asset = project.register_asset(source)
    camera = VirtualCamera(
        camera_id="vcam_legacy_001",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )
    project.save_virtual_camera(camera)
    payload = {
        "schema": "uep.render-recipe/1",
        "recipe_id": "recipe_legacy_001",
        "asset_id": asset.asset_id,
        "asset_sha256": asset.sha256,
        "camera_id": camera.camera_id,
        "virtual_camera_sha256": model_sha256(camera),
        "source_range_ns": [0, 1_000_000_000],
        "output_width": 1920,
        "output_height": 1080,
        "frame_rate_num": 25,
        "frame_rate_den": 1,
        "backend": "cpu-stream-reference",
        "backend_version": "0.1.0",
    }
    legacy_recipe = RenderRecipe.model_validate_json(json.dumps({**payload, "codec": "libx264"}))
    legacy_hash = legacy_recipe.content_sha256()
    (project.path / "spatial" / "render_recipes" / "recipe_legacy_001.json").write_text(json.dumps(payload))
    representation = Representation(
        representation_id="render_legacy_001",
        asset_id=asset.asset_id,
        kind="rendered_shot",
        uri=rendered.as_uri(),
        sha256=sha256_file(rendered),
        duration_ns=1_000_000_000,
        width=1920,
        height=1080,
        frame_rate_num=25,
        frame_rate_den=1,
        render_recipe_sha256=legacy_hash,
    )
    project.add_representation(representation)
    project.add_shot(ShotBinding(
        shot_id="shot_legacy_001",
        clip_instance_id="clip_legacy_001",
        asset_id=asset.asset_id,
        representation_id=representation.representation_id,
        virtual_camera_id=camera.camera_id,
        render_recipe_sha256=legacy_hash,
        source_range_ns=(0, 1_000_000_000),
    ))
    build_timeline(project)

    proof = validate_project(project)

    assert proof["gates"]["schema_integrity"] == "PASS"
    assert proof["integrity_errors"] == []
