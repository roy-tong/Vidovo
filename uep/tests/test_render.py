import math
import subprocess

import imageio_ffmpeg
import numpy as np
from PIL import Image

from uep.project import RenderRecipe, model_sha256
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
