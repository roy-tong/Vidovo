import av

from uep.discovery import scan_spherical_stream, write_candidate_pool
from uep.media import EquirectangularSphericalStream
from uep.synthetic import create_synthetic_video


def test_scan_plan_covers_all_time_without_claiming_frame_coverage(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=5, duration_ns=1_000_000_000)

    with EquirectangularSphericalStream(source) as stream:
        report = scan_spherical_stream(stream, "asset_001")

    assert report["planned_temporal_coverage"] == 1.0
    assert report["observation_count"] == 5
    assert report["selected_highlights"] == []
    assert report["selection_status"] == "NOT_STARTED"
    assert "frames may be skipped" in report["coverage_semantics"]


def test_candidate_pool_contains_unverified_evidence_and_previews(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(
        source,
        width=128,
        height=64,
        frame_rate=5,
        duration_ns=1_000_000_000,
        cut_frame_index=2,
    )

    with EquirectangularSphericalStream(source) as stream:
        report = write_candidate_pool(stream, "asset_001", tmp_path / "pool")

    assert report["candidates"]
    assert all(candidate["status"] == "UNVERIFIED" for candidate in report["candidates"])
    assert all(candidate["confidence"] is None for candidate in report["candidates"])
    assert (tmp_path / "pool" / "candidate_pool.json").exists()
    assert list((tmp_path / "pool").glob("candidate_*.jpg"))


def test_scan_uses_one_sequential_decoder(monkeypatch, tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=5, duration_ns=1_000_000_000)
    stream = EquirectangularSphericalStream(source)
    calls = 0
    original_open = av.open

    def counted_open(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original_open(*args, **kwargs)

    monkeypatch.setattr(av, "open", counted_open)
    report = scan_spherical_stream(stream, "asset_001")

    assert report["observation_count"] == 5
    assert calls == 1
