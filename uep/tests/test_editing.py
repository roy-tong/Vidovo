from fractions import Fraction
from pathlib import Path

import av

from uep.editing import (
    aligned_source_range,
    assemble_reel,
    build_shot_plan,
    render_shot,
    select_shots_for_target,
    validate_reel,
)
from uep.media import EquirectangularSphericalStream
from uep.spatial import VirtualCamera, VirtualCameraKeyframe
from uep.synthetic import create_synthetic_video


def _camera():
    return VirtualCamera(
        camera_id="vcam_test",
        keyframes=[VirtualCameraKeyframe(media_time_ns=0, quaternion_wxyz=[1, 0, 0, 0], hfov_rad=1.5)],
    )


def test_selected_shot_and_reel_are_real_mp4s(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=5, duration_ns=1_000_000_000)
    candidate = {
        "candidate_id": "candidate_001",
        "asset_id": "asset_001",
        "source_range_ns": [200_000_000, 800_000_000],
    }
    plan = build_shot_plan(candidate, _camera(), Fraction(5))

    shot = render_shot(source, _camera(), plan, tmp_path / "clip.mp4")
    result = assemble_reel([shot], tmp_path / "reel.mp4", target_duration_ns=1_000_000_000)

    assert shot["frame_count"] == 3
    assert shot["plan"]["shot_id"] == "shot_asset_001_candidate_001"
    assert shot["camera"]["camera_id"] == "vcam_test"
    assert shot["recipe"]["source_range_ns"] == [200_000_000, 800_000_000]
    assert shot["spherical_source"] == str(source)
    assert result.shot_count == 1
    assert result.duration_ns == 600_000_000
    assert result.av_duration_delta_ns <= 200_000_000
    assert validate_reel(result, 1, Fraction(5))["status"] == "PASS"
    with av.open(str(result.output_path)) as container:
        assert len(container.streams.video) == 1
        assert len(container.streams.audio) == 1


def test_target_duration_does_not_pad_or_repeat():
    shots = [
        {"quality": {"video_duration_ns": 400_000_000}},
        {"quality": {"video_duration_ns": 400_000_000}},
    ]

    selected, reason = select_shots_for_target(shots, 1_000_000_000)

    assert selected == shots
    assert "no repeated or padded" in reason


def test_source_range_is_frame_aligned():
    assert aligned_source_range((250_000_000, 900_000_000), Fraction(4)) == (250_000_000, 1_000_000_000)


def test_assemble_reel_supports_relative_output_path(tmp_path, monkeypatch):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=5, duration_ns=1_000_000_000)
    plan = build_shot_plan(
        {"candidate_id": "candidate_relative", "asset_id": "asset_001", "source_range_ns": [0, 400_000_000]},
        _camera(),
        Fraction(5),
    )
    shot = render_shot(source, _camera(), plan, tmp_path / "clip.mp4")
    monkeypatch.chdir(tmp_path)

    result = assemble_reel([shot], Path("relative-reel.mp4"))

    assert result.output_path.is_absolute()
    assert result.output_path.is_file()
    assert result.shot_count == 1
