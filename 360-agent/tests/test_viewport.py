import math
from pathlib import Path

from agent360.spatial.viewport import ViewportRequest, render_viewport_evidence
from uep.media import EquirectangularSphericalStream
from uep.synthetic import create_synthetic_video


def test_viewport_is_generated_only_for_requested_direction_and_times(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=25, duration_ns=1_000_000_000)
    request = ViewportRequest(
        request_id="viewport_001",
        asset_id="asset_001",
        direction_xyz=[1, 0, 0],
        hfov_rad=math.pi / 2,
        media_times_ns=[0, 400_000_000],
        width=64,
        height=64,
    )
    with EquirectangularSphericalStream(source) as stream:
        evidence = render_viewport_evidence(stream, request, tmp_path / "evidence")

    assert len(evidence.files) == 2
    assert evidence.request_id == "viewport_001"
    assert evidence.status == "OBSERVED"
    assert all(Path(path).is_file() for path in evidence.files)
    assert len(evidence.file_sha256) == 2


def test_viewport_rejects_zero_direction():
    import pytest

    with pytest.raises(ValueError, match="non-zero"):
        ViewportRequest(
            request_id="viewport_bad",
            asset_id="asset_001",
            direction_xyz=[0, 0, 0],
            hfov_rad=1.0,
            media_times_ns=[0],
        )
