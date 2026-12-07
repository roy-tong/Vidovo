def test_segment_plan_covers_full_duration():
    from agent360.segmentation import plan_segments

    segments = plan_segments(2_500_000_000, 1_000_000_000)

    assert [(segment.start_ns, segment.end_ns) for segment in segments] == [
        (0, 1_000_000_000),
        (1_000_000_000, 2_000_000_000),
        (2_000_000_000, 2_500_000_000),
    ]


def test_segmented_job_resumes_without_recomputing_completed_segments(tmp_path):
    from agent360.segmentation import plan_segments, run_segmented_job

    calls = []

    def worker(segment):
        calls.append(segment.index)
        return {"segment": segment.index}

    checkpoint = tmp_path / "checkpoint.json"
    first = run_segmented_job(
        plan_segments(2_000_000_000, 1_000_000_000),
        checkpoint,
        worker,
        source_sha256="a" * 64,
        analysis_recipe_version="v1",
        workers=2,
    )
    second = run_segmented_job(
        plan_segments(2_000_000_000, 1_000_000_000),
        checkpoint,
        worker,
        source_sha256="a" * 64,
        analysis_recipe_version="v1",
        workers=2,
    )

    assert first["status"] == "DELIVERED"
    assert second["status"] == "DELIVERED"
    assert sorted(calls) == [0, 1]


def test_segmented_job_can_cancel_and_resume(tmp_path):
    from agent360.segmentation import plan_segments, run_segmented_job

    calls = []

    def worker(segment):
        calls.append(segment.index)
        return {"segment": segment.index}

    checkpoint = tmp_path / "checkpoint.json"
    cancelled = run_segmented_job(
        plan_segments(3_000_000_000, 1_000_000_000),
        checkpoint,
        worker,
        source_sha256="a" * 64,
        analysis_recipe_version="v1",
        workers=1,
        cancelled=lambda: len(calls) >= 1,
    )
    resumed = run_segmented_job(
        plan_segments(3_000_000_000, 1_000_000_000),
        checkpoint,
        worker,
        source_sha256="a" * 64,
        analysis_recipe_version="v1",
        workers=1,
    )

    assert cancelled["status"] == "CANCELLED"
    assert resumed["status"] == "DELIVERED"
    assert calls == [0, 1, 2]


def test_segmented_job_checks_cancellation_after_every_completed_future(tmp_path):
    from agent360.segmentation import plan_segments, run_segmented_job

    checkpoint = tmp_path / "checkpoint.json"

    def worker(segment):
        return {"segment": segment.index}

    cancelled = run_segmented_job(
        plan_segments(2_000_000_000, 1_000_000_000),
        checkpoint,
        worker,
        source_sha256="a" * 64,
        analysis_recipe_version="v1",
        workers=2,
        cancelled=checkpoint.exists,
    )

    assert cancelled["status"] == "CANCELLED"
    assert cancelled["completed_segments"] == 1
