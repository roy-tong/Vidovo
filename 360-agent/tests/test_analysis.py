import json
from concurrent.futures import CancelledError

import pytest

from agent360.jobs import JobManifest
from uep.ingest import SourceAsset
from uep.project import sha256_file
from uep.synthetic import create_synthetic_video


def _asset(source, brand="dji"):
    return SourceAsset(
        asset_id="asset_001",
        brand=brand,
        source_format="osv" if brand == "dji" else "insv",
        source_uris=[source.as_uri()],
        size_bytes=source.stat().st_size,
    )


def test_edit_prepares_complete_raw_without_diagnostic_duplicate(monkeypatch, tmp_path):
    from agent360.job_executor import execute_edit_job

    source = tmp_path / "source.osv"
    source.write_bytes(b"raw")
    observed = {}

    def fake_process(asset, output, frame_count=50, render_diagnostic=True):
        observed.update(frame_count=frame_count, render_diagnostic=render_diagnostic)
        raise RuntimeError("stop-after-contract")

    monkeypatch.setattr("agent360.job_executor.discover_media", lambda path: [_asset(source)])
    monkeypatch.setattr("agent360.job_executor.process_raw_asset", fake_process)
    job = JobManifest(job_id="job_001", source_directory=str(tmp_path), task="edit")

    with pytest.raises(RuntimeError, match="stop-after-contract"):
        execute_edit_job(job, tmp_path / "workspace", lambda: False, lambda *args: None)

    assert observed == {"frame_count": None, "render_diagnostic": False}


def test_edit_delegates_visual_analysis_to_segmented_fusion(monkeypatch, tmp_path):
    from agent360.job_executor import execute_edit_job

    source = tmp_path / "source.osv"
    source.write_bytes(b"raw")
    sphere = tmp_path / "workspace" / "assets" / "asset_001_001" / "sphere-1440.mp4"
    sphere.parent.mkdir(parents=True)
    sphere.write_bytes(b"sphere-v1")
    observed = {}

    def fake_process(asset, output, frame_count=50, render_diagnostic=True):
        return {"sphere": str(sphere), "source_sha256": "a" * 64}

    def fake_analyze(source, asset_id, sphere_sha256, workspace, cancelled=None):
        observed.update(
            source=source,
            asset_id=asset_id,
            sphere_sha256=sphere_sha256,
            workspace=workspace,
            cancelled=cancelled,
        )
        raise RuntimeError("stop-after-analysis")

    def fail_if_called(*args, **kwargs):
        raise AssertionError("legacy unsegmented analysis must not be called")

    monkeypatch.setattr("agent360.job_executor.discover_media", lambda path: [_asset(source)])
    monkeypatch.setattr("agent360.job_executor.process_raw_asset", fake_process)
    monkeypatch.setattr("agent360.job_executor.analyze_spherical_asset", fake_analyze)
    monkeypatch.setattr("agent360.job_executor.write_candidate_pool", fail_if_called)
    monkeypatch.setattr("agent360.job_executor.track_spherical_subjects", fail_if_called)
    job = JobManifest(job_id="job_001", source_directory=str(tmp_path), task="edit")

    with pytest.raises(RuntimeError, match="stop-after-analysis"):
        execute_edit_job(job, tmp_path / "workspace", lambda: False, lambda *args: None)

    assert observed["source"] == sphere
    assert observed["asset_id"] == "asset_001"
    assert observed["sphere_sha256"] == sha256_file(sphere)
    assert observed["sphere_sha256"] != "a" * 64
    assert observed["workspace"] == tmp_path / "workspace" / "assets" / "asset_001_001"
    assert callable(observed["cancelled"])


def test_segmented_analysis_fuses_global_candidates_and_resumes(tmp_path, monkeypatch):
    import agent360.analysis as analysis_module
    from agent360.analysis import analyze_spherical_asset
    from uep.discovery import scan_spherical_stream
    from uep.media import EquirectangularSphericalStream
    from uep.tracking import WHITE_TARGET, track_spherical_subjects

    source = tmp_path / "sphere.mp4"
    create_synthetic_video(
        source,
        width=128,
        height=64,
        frame_rate=10,
        duration_ns=2_500_000_000,
        cut_frame_index=12,
    )
    workspace = tmp_path / "analysis"
    source_sha256 = "a" * 64

    first = analyze_spherical_asset(
        source,
        "asset_001",
        source_sha256=source_sha256,
        workspace=workspace,
        segment_duration_ns=1_000_000_000,
        detector_mode="legacy_white",
    )

    assert first["status"] == "DELIVERED"
    assert first["sphere_sha256"] == source_sha256
    assert first["completed_segments"] == 3
    assert first["source_duration_ns"] == 2_500_000_000
    assert first["planned_temporal_coverage"] == 1.0
    assert first["analyzed_ranges_ns"] == [
        [0, 1_000_000_000],
        [1_000_000_000, 2_000_000_000],
        [2_000_000_000, 2_500_000_000],
    ]
    assert first["coverage"]["completed_segments"] == 3
    assert first["checkpoint"] == str(workspace / "analysis-checkpoint.json")
    assert [candidate["candidate_id"] for candidate in first["pool"]["candidates"]] == [
        f"candidate_{index + 1:04d}" for index in range(len(first["pool"]["candidates"]))
    ]
    assert all(
        0 <= candidate["source_range_ns"][0] < 2_500_000_000
        for candidate in first["pool"]["candidates"]
    )
    assert (workspace / "candidate_pool.json").exists()
    assert (workspace / "subject_tracking.json").exists()
    assert list(workspace.glob("candidate_*.jpg"))

    checkpoint = json.loads((workspace / "analysis-checkpoint.json").read_text(encoding="utf-8"))
    assert checkpoint["source_sha256"] == source_sha256
    assert checkpoint["analysis_recipe_version"].startswith("spherical-analysis-v4:")
    assert len(checkpoint["artifacts"]) == 3
    for artifact in checkpoint["artifacts"].values():
        assert "observations" in artifact
        assert "detections" in artifact
        assert "candidates" not in artifact
        assert "tracks" not in artifact

    with EquirectangularSphericalStream(source) as stream:
        unsegmented_pool = scan_spherical_stream(stream, "asset_001")
    with EquirectangularSphericalStream(source) as stream:
        unsegmented_tracking = track_spherical_subjects(stream, WHITE_TARGET)
    assert first["pool"]["observations"] == unsegmented_pool["observations"]
    assert first["pool"]["adaptive_change_threshold"] == unsegmented_pool["adaptive_change_threshold"]
    assert [
        {**candidate, "evidence_refs": []} for candidate in first["pool"]["candidates"]
    ] == unsegmented_pool["candidates"]
    assert all(candidate["evidence_refs"] for candidate in first["pool"]["candidates"])
    assert first["tracking"] == unsegmented_tracking

    calls = {"observations": 0, "detections": 0}
    original_observations = analysis_module.scan_spherical_observations
    original_detections = analysis_module.detect_spherical_subject_range

    def counted_observations(*args, **kwargs):
        calls["observations"] += 1
        return original_observations(*args, **kwargs)

    def counted_detections(*args, **kwargs):
        calls["detections"] += 1
        return original_detections(*args, **kwargs)

    monkeypatch.setattr("agent360.analysis.scan_spherical_observations", counted_observations)
    monkeypatch.setattr("agent360.analysis.detect_spherical_subject_range", counted_detections)
    second = analyze_spherical_asset(
        source,
        "asset_001",
        source_sha256,
        workspace,
        segment_duration_ns=1_000_000_000,
        detector_mode="legacy_white",
    )

    assert calls == {"observations": 0, "detections": 0}
    assert second["status"] == "DELIVERED"
    assert second["completed_segments"] == 3
    assert second["pool"] == first["pool"]
    assert second["tracking"] == first["tracking"]


def test_global_candidate_ranges_do_not_exceed_source_duration():
    from uep.discovery import build_candidate_pool

    observations = [
        {
            "media_time_ns": media_time_ns,
            "sample_interval_ns": 200_000_000,
            "change_score": 1.0 if media_time_ns == 400_000_000 else 0.0,
        }
        for media_time_ns in (0, 200_000_000, 400_000_000)
    ]

    pool = build_candidate_pool("asset_001", 450_000_000, 200_000_000, observations)

    assert pool["candidates"][0]["source_range_ns"] == [400_000_000, 450_000_000]


def test_segment_worker_checks_cancellation_at_each_sample(tmp_path):
    from agent360.analysis import analyze_spherical_asset

    source = tmp_path / "sphere.mp4"
    create_synthetic_video(
        source,
        width=128,
        height=64,
        frame_rate=5,
        duration_ns=1_000_000_000,
    )

    cancellation_checks = 0

    def cancelled():
        nonlocal cancellation_checks
        cancellation_checks += 1
        return cancellation_checks > 1

    with pytest.raises(CancelledError):
        analyze_spherical_asset(
            source,
            "asset_001",
            "a" * 64,
            tmp_path / "analysis",
            segment_duration_ns=1_000_000_000,
            cancelled=cancelled,
        )


def test_same_raw_hash_with_changed_sphere_content_recomputes_analysis(
    monkeypatch, tmp_path
):
    import agent360.analysis as analysis_module
    from agent360.job_executor import execute_edit_job

    raw = tmp_path / "source.osv"
    raw.write_bytes(b"raw")
    sphere = tmp_path / "workspace" / "assets" / "asset_001_001" / "sphere-1440.mp4"
    sphere.parent.mkdir(parents=True)
    create_synthetic_video(
        sphere,
        width=128,
        height=64,
        frame_rate=5,
        duration_ns=1_000_000_000,
        cut_frame_index=1,
    )
    raw_sha256 = "a" * 64
    observation_calls = []
    original_scan = analysis_module.scan_spherical_observations

    def counted_scan(*args, **kwargs):
        observation_calls.append((kwargs["start_ns"], kwargs["end_ns"]))
        return original_scan(*args, **kwargs)

    monkeypatch.setattr("agent360.analysis.scan_spherical_observations", counted_scan)
    monkeypatch.setattr("agent360.job_executor.discover_media", lambda path: [_asset(raw)])
    monkeypatch.setattr(
        "agent360.job_executor.process_raw_asset",
        lambda *args, **kwargs: {
            "sphere": str(sphere),
            "source_sha256": raw_sha256,
        },
    )
    monkeypatch.setattr(
        "agent360.job_executor._sensors_for_asset",
        lambda *args: (_ for _ in ()).throw(RuntimeError("stop-after-analysis")),
    )
    job = JobManifest(job_id="job_001", source_directory=str(tmp_path), task="edit")
    workspace = tmp_path / "workspace"

    with pytest.raises(RuntimeError, match="stop-after-analysis"):
        execute_edit_job(job, workspace, lambda: False, lambda *args: None)
    first_sphere_sha256 = sha256_file(sphere)
    create_synthetic_video(
        sphere,
        width=128,
        height=64,
        frame_rate=5,
        duration_ns=1_000_000_000,
        cut_frame_index=3,
    )
    second_sphere_sha256 = sha256_file(sphere)
    assert first_sphere_sha256 != second_sphere_sha256

    with pytest.raises(RuntimeError, match="stop-after-analysis"):
        execute_edit_job(job, workspace, lambda: False, lambda *args: None)

    assert observation_calls == [(0, 1_000_000_000), (0, 1_000_000_000)]
    checkpoint = json.loads(
        (workspace / "assets" / "asset_001_001" / "analysis-checkpoint.json").read_text(encoding="utf-8")
    )
    assert checkpoint["source_sha256"] == second_sphere_sha256
    assert checkpoint["source_sha256"] != raw_sha256


def test_segmented_sampling_matches_global_grid_and_prior_frame_pts(tmp_path):
    from agent360.segmentation import plan_segments
    from uep.discovery import (
        build_candidate_pool,
        scan_spherical_observations,
        scan_spherical_stream,
    )
    from uep.media import EquirectangularSphericalStream

    source = tmp_path / "sphere.mp4"
    create_synthetic_video(
        source,
        width=128,
        height=64,
        frame_rate=4,
        duration_ns=3_000_000_000,
        cut_frame_index=6,
    )
    with EquirectangularSphericalStream(source) as stream:
        expected = scan_spherical_stream(stream, "asset_001")

    observations = []
    for segment in plan_segments(3_000_000_000, 1_050_000_000):
        with EquirectangularSphericalStream(source) as stream:
            report = scan_spherical_observations(
                stream,
                "asset_001",
                start_ns=segment.start_ns,
                end_ns=segment.end_ns,
            )
        observations.extend(report["observations"])
    actual = build_candidate_pool(
        "asset_001", 3_000_000_000, 200_000_000, observations
    )

    assert [item["media_time_ns"] for item in actual["observations"]] == list(
        range(0, 3_000_000_000, 200_000_000)
    )
    for key in ("media_time_ns", "pts_ticks", "change_score"):
        assert [item[key] for item in actual["observations"]] == [
            item[key] for item in expected["observations"]
        ]


def test_large_source_decodes_once_per_segment_and_shares_analysis_proxy(tmp_path, monkeypatch):
    from agent360.analysis import analyze_spherical_asset
    from uep.media import EquirectangularSphericalStream

    source = tmp_path / "large-sphere.mp4"
    create_synthetic_video(source, width=1440, height=720, frame_rate=5, duration_ns=1_000_000_000)
    original_iter = EquirectangularSphericalStream.iter_frames
    proxy_decode_calls = 0

    def counted_iter(self, *args, **kwargs):
        nonlocal proxy_decode_calls
        if kwargs.get("output_width") is not None:
            proxy_decode_calls += 1
        return original_iter(self, *args, **kwargs)

    monkeypatch.setattr(EquirectangularSphericalStream, "iter_frames", counted_iter)
    original_read_calls = 0
    original_read = EquirectangularSphericalStream.read_frame

    def counted_read(self, media_time_ns):
        nonlocal original_read_calls
        original_read_calls += 1
        return original_read(self, media_time_ns)

    monkeypatch.setattr(EquirectangularSphericalStream, "read_frame", counted_read)
    result = analyze_spherical_asset(
        source,
        "asset_large",
        "a" * 64,
        tmp_path / "analysis",
        segment_duration_ns=1_000_000_000,
        detector_mode="legacy_white",
    )

    assert result["status"] == "DELIVERED"
    assert proxy_decode_calls == 1
    assert original_read_calls == 0
    assert result["source_dimensions"] == (1440, 720)
    assert result["analysis_dimensions"] == [720, 360]
    assert result["evidence_source"] == "ANALYSIS_PROXY_JPEG"
    assert len(list((tmp_path / "analysis" / "analysis_frames").glob("*/*/*.jpg"))) == 5
    checkpoint = json.loads((tmp_path / "analysis" / "analysis-checkpoint.json").read_text(encoding="utf-8"))
    assert checkpoint["artifacts"]["0"]["analysis_dimensions"] == [720, 360]


def test_analysis_jpeg_cache_is_partitioned_by_source_hash(tmp_path):
    from agent360.analysis import analyze_spherical_asset

    source = tmp_path / "sphere.mp4"
    workspace = tmp_path / "analysis"
    create_synthetic_video(source, width=128, height=64, frame_rate=5, duration_ns=1_000_000_000, cut_frame_index=1)
    first_sha = sha256_file(source)
    analyze_spherical_asset(source, "asset", first_sha, workspace, detector_mode="legacy_white")

    create_synthetic_video(source, width=128, height=64, frame_rate=5, duration_ns=1_000_000_000, cut_frame_index=3)
    second_sha = sha256_file(source)
    analyze_spherical_asset(source, "asset", second_sha, workspace, detector_mode="legacy_white")

    cache_roots = {path.name for path in (workspace / "analysis_frames").iterdir() if path.is_dir()}
    assert cache_roots == {first_sha[:16], second_sha[:16]}


def test_candidate_evidence_generation_stops_on_cancellation(tmp_path, monkeypatch):
    import agent360.analysis as analysis_module

    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=5, duration_ns=1_000_000_000)
    generated_sheets = []

    def fake_pool(*args, **kwargs):
        return {
            "candidates": [
                {"candidate_id": "candidate_0001", "source_range_ns": [0, 400_000_000]},
                {"candidate_id": "candidate_0002", "source_range_ns": [400_000_000, 800_000_000]},
            ]
        }

    def fake_sheet(_stream, candidate, output_path):
        generated_sheets.append(candidate["candidate_id"])
        output_path.write_bytes(b"jpeg")

    monkeypatch.setattr(analysis_module, "build_candidate_pool", fake_pool)
    monkeypatch.setattr(analysis_module, "_write_contact_sheet", fake_sheet)

    with pytest.raises(CancelledError, match="evidence generation cancelled"):
        analysis_module.analyze_spherical_asset(
            source,
            "asset",
            "a" * 64,
            tmp_path / "analysis",
            detector_mode="legacy_white",
            cancelled=lambda: bool(generated_sheets),
        )

    assert generated_sheets == ["candidate_0001"]
