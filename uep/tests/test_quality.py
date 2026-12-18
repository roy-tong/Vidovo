from fractions import Fraction

import av
import numpy as np

from uep.editing import build_shot_plan, render_shot
from uep.project import RenderRecipe
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.synthetic import create_synthetic_video


def test_mp4_quality_validator_checks_real_render(tmp_path):
    from uep.quality import validate_mp4_output

    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    camera = VirtualCamera(
        camera_id="vcam_qa",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )
    plan = build_shot_plan(
        {"candidate_id": "candidate_001", "asset_id": "asset_001", "source_range_ns": [0, 600_000_000]},
        camera,
        Fraction(25),
        output_width=128,
        output_height=64,
    )
    shot = render_shot(source, camera, plan, tmp_path / "clip.mp4")
    recipe = shot["recipe"]

    report = validate_mp4_output(
        tmp_path / "clip.mp4",
        expected_width=128,
        expected_height=64,
        expected_fps=Fraction(25),
        expected_frames=15,
        expected_has_audio=True,
        expected_recipe_sha256=RenderRecipe.model_validate(recipe).content_sha256(),
        expected_output_sha256=shot["sha256"],
    )

    assert report["status"] == "PASS"
    assert report["frame_count"] == 15
    assert report["unexpected_black_frames"] == 0


def test_quality_validator_detects_black_frames(tmp_path):
    from uep.quality import validate_mp4_output

    output = tmp_path / "black.mp4"
    with av.open(str(output), "w") as container:
        stream = container.add_stream("libx264", rate=5)
        stream.width = 64
        stream.height = 64
        stream.pix_fmt = "yuv420p"
        for _ in range(5):
            frame = av.VideoFrame.from_ndarray(np.zeros((64, 64, 3), dtype=np.uint8), format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)

    report = validate_mp4_output(
        output,
        expected_width=64,
        expected_height=64,
        expected_fps=Fraction(5),
        expected_frames=5,
        expected_has_audio=False,
    )

    assert report["status"] == "FAIL"
    assert report["unexpected_black_frames"] == 5


def test_fps_validation_allows_container_rounding_but_rejects_real_rate_mismatch():
    from uep.quality import _fps_matches

    expected = Fraction(19999000, 667299)
    container_rounded = Fraction(890291, 29706)
    assert _fps_matches(container_rounded, expected)
    assert not _fps_matches(Fraction(30), expected)
    assert not _fps_matches(Fraction(25), expected)
