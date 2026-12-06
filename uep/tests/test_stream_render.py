import math

import av
import numpy as np

from uep.media import EquirectangularSphericalStream
from uep.project import RenderRecipe, model_sha256, sha256_file
from uep.spatial import VirtualCamera, VirtualCameraKeyframe, quaternion_from_euler
from uep.stream_render import render_stream_shot, validate_stream_render
from uep.synthetic import create_synthetic_video


def _camera(duration_ns):
    return VirtualCamera(
        camera_id="vcam_stream_001",
        keyframes=[
            VirtualCameraKeyframe(
                media_time_ns=0,
                quaternion_wxyz=[1, 0, 0, 0],
                hfov_rad=math.radians(90),
            ),
            VirtualCameraKeyframe(
                media_time_ns=duration_ns,
                quaternion_wxyz=quaternion_from_euler(yaw_rad=math.pi / 2).tolist(),
                hfov_rad=math.radians(80),
            ),
        ],
    )


def test_dynamic_video_render_preserves_audio_and_matches_reference(tmp_path):
    source = tmp_path / "sphere.mp4"
    output = tmp_path / "clip.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=2_000_000_000)
    camera = _camera(2_000_000_000)
    recipe = RenderRecipe(
        recipe_id="recipe_stream_001",
        asset_id="asset_stream_001",
        asset_sha256=sha256_file(source),
        camera_id=camera.camera_id,
        virtual_camera_sha256=model_sha256(camera),
        source_range_ns=(0, 2_000_000_000),
        output_width=64,
        output_height=64,
        frame_rate_num=4,
        frame_rate_den=1,
        backend="cpu-stream-reference",
        backend_version="0.1.0",
    )

    with EquirectangularSphericalStream(source) as stream:
        result = render_stream_shot(stream, camera, recipe, output)
        cached = render_stream_shot(stream, camera, recipe, output)
        metrics = validate_stream_render(stream, camera, recipe, output)

    assert result.frame_count == 8
    assert not result.cached
    assert cached.cached
    assert metrics["mean_absolute_error"] < 20
    with av.open(str(output)) as container:
        assert len(container.streams.video) == 1
        assert len(container.streams.audio) == 1
        frames = list(container.decode(video=0))
        assert len(frames) == 8
        first_rgb = frames[0].to_ndarray(format="rgb24")
        last_rgb = frames[-1].to_ndarray(format="rgb24")
        assert not np.array_equal(first_rgb, last_rgb)
