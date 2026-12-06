import json

from uep.diagnostics import benchmark_stream, probe_media
from uep.synthetic import create_synthetic_video


def test_probe_reports_real_streams_and_sensor_limit(tmp_path):
    source = tmp_path / "sphere.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=1_000_000_000)

    report = probe_media(source)

    assert report["video"]["width"] == 128
    assert report["video"]["height"] == 64
    assert report["video"]["frame_count"] == 4
    assert report["audio"]["present"] is True
    assert report["audio"]["sample_rate"] == 48000
    assert report["sensor_status"] == "UNAVAILABLE"


def test_benchmark_covers_dynamic_render_cache_and_quality(tmp_path):
    source = tmp_path / "sphere.mp4"
    output = tmp_path / "clip.mp4"
    create_synthetic_video(source, width=128, height=64, frame_rate=4, duration_ns=2_000_000_000)

    report = benchmark_stream(source, output, width=64, height=64, frame_rate=4)

    assert report["render"]["frame_count"] == 8
    assert report["render"]["frames_per_second"] > 0
    assert report["cache"]["hit"] is True
    assert report["quality"]["status"] == "PASS"
    assert report["quality"]["audio_present"] is True
    assert json.loads((tmp_path / "clip.benchmark.json").read_text())["schema"] == "uep.stream-benchmark/1"
