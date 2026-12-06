def test_backend_benchmark_separates_measured_speedup_from_uncheckable_gpu():
    from uep.reprojection_benchmark import compare_reprojection_backends

    report = compare_reprojection_backends({
        "cpu_reference": {"frame_count": 100, "elapsed_seconds": 10, "mean_absolute_error": 0.0, "status": "MEASURED"},
        "ffmpeg_v360": {"frame_count": 100, "elapsed_seconds": 5, "mean_absolute_error": 1.2, "status": "MEASURED"},
        "gpu": {"status": "UNCHECKED"},
    })

    assert report["methods"]["ffmpeg_v360"]["fps"] == 20
    assert report["comparisons"]["ffmpeg_v360_vs_cpu"]["speedup"] == 2
    assert report["methods"]["gpu"]["status"] == "UNCHECKED"
    assert "gpu_vs_cpu" not in report["comparisons"]
