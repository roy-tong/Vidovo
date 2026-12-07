import json
import math
import subprocess
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image

from uep.encoding import default_video_codec
from uep.project import RenderRecipe, model_sha256, sha256_file
from uep.render import render_shot
from uep.spatial import VirtualCamera, VirtualCameraKeyframe


def _camera(yaw_rad=0):
    return VirtualCamera(
        camera_id="vcam_001",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=[1, 0, 0, 0],
                hfov_rad=math.pi / 2,
            ),
            VirtualCameraKeyframe(
                media_time_ns=2_000_000_000,
                quaternion_wxyz=[
                    math.cos(yaw_rad / 2),
                    0,
                    math.sin(yaw_rad / 2),
                    0,
                ],
                hfov_rad=math.pi / 2,
            ),
        ],
    )


def _recipe(camera, asset_sha256):
    return RenderRecipe(
        recipe_id="recipe_001",
        asset_id="asset_001",
        asset_sha256=asset_sha256,
        camera_id=camera.camera_id,
        virtual_camera_sha256=model_sha256(camera),
        source_range_ns=(0, 2_000_000_000),
        output_width=64,
        output_height=64,
        frame_rate_num=2,
        frame_rate_den=1,
        codec=default_video_codec(),
        backend="cpu-reference",
        backend_version="0.1.0",
    )


def test_rendered_video_is_decodable_and_cached(tmp_path):
    pixels = np.zeros((32, 64, 3), dtype=np.uint8)
    pixels[:, :32, 0] = 255
    pixels[:, 32:, 1] = 255
    source = tmp_path / "sphere.png"
    Image.fromarray(pixels).save(source)
    camera = _camera(math.pi / 2)
    recipe = _recipe(camera, "a" * 64)
    output = tmp_path / "shot.mp4"

    result = render_shot(source, camera, recipe, output)
    cached = render_shot(source, camera, recipe, output)

    decoded = subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-loglevel",
            "error",
            "-i",
            str(output),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        check=True,
        capture_output=True,
    ).stdout
    assert result.frame_count == 4
    assert not result.cached
    assert cached.cached
    assert cached.sha256 == result.sha256
    assert len(decoded) == 4 * 64 * 64 * 3


def test_recipe_hash_covers_camera_trajectory_and_source():
    first_camera = _camera()
    second_camera = _camera(math.pi / 2)

    assert _recipe(first_camera, "a" * 64).content_sha256() != _recipe(second_camera, "a" * 64).content_sha256()
    assert _recipe(first_camera, "a" * 64).content_sha256() != _recipe(first_camera, "b" * 64).content_sha256()


def test_controlled_ffmpeg_identity_includes_version_path_and_binary_hash():
    from uep.encoding import ffmpeg_identity

    identity = ffmpeg_identity()

    assert identity["ffmpeg_executable"] == str(Path(imageio_ffmpeg.get_ffmpeg_exe()).resolve())
    assert identity["ffmpeg_version"].startswith("ffmpeg version")
    assert identity["ffmpeg_sha256"] == sha256_file(Path(imageio_ffmpeg.get_ffmpeg_exe()))


def test_render_cache_rejects_old_sidecar_and_changed_ffmpeg_binary(tmp_path):
    source = tmp_path / "sphere.png"
    Image.fromarray(np.zeros((32, 64, 3), dtype=np.uint8)).save(source)
    camera = _camera()
    recipe = _recipe(camera, "a" * 64)
    output = tmp_path / "shot.mp4"
    render_shot(source, camera, recipe, output)
    sidecar_path = output.with_suffix(output.suffix + ".json")

    sidecar = json.loads(sidecar_path.read_text())
    for key in ("ffmpeg_executable", "ffmpeg_version", "ffmpeg_sha256"):
        sidecar.pop(key, None)
    sidecar_path.write_text(json.dumps(sidecar))
    old_sidecar_result = render_shot(source, camera, recipe, output)

    sidecar = json.loads(sidecar_path.read_text())
    sidecar["ffmpeg_sha256"] = "0" * 64
    sidecar_path.write_text(json.dumps(sidecar))
    changed_ffmpeg_result = render_shot(source, camera, recipe, output)

    assert old_sidecar_result.cached is False
    assert changed_ffmpeg_result.cached is False
    final_sidecar = json.loads(sidecar_path.read_text())
    assert final_sidecar["ffmpeg_sha256"] == sha256_file(Path(imageio_ffmpeg.get_ffmpeg_exe()))
