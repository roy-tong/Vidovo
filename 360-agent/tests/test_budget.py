import pytest

from agent360.jobs import JobManifest, OutputTarget, ResourceBudget


def _job(budget):
    return JobManifest(
        job_id="job_budget",
        source_directory="/tmp/source",
        task="test",
        output=OutputTarget(),
        budget=budget,
    )


def test_analysis_and_render_budgets_are_stage_scoped(tmp_path):
    from agent360.job_executor import check_budget

    with pytest.raises(TimeoutError, match="analysis"):
        check_budget(_job(ResourceBudget(max_analysis_seconds=1)), tmp_path, "DISCOVER", 2)
    check_budget(_job(ResourceBudget(max_analysis_seconds=1)), tmp_path, "RENDER", 2)
    with pytest.raises(TimeoutError, match="render"):
        check_budget(_job(ResourceBudget(max_render_seconds=1)), tmp_path, "RENDER", 2)


def test_disk_budget_counts_the_job_workspace_only(tmp_path):
    from agent360.job_executor import check_budget

    (tmp_path / "payload.bin").write_bytes(b"12345")
    outside = tmp_path.parent / "outside.bin"
    outside.write_bytes(b"123456789")
    try:
        with pytest.raises(ValueError, match="disk"):
            check_budget(_job(ResourceBudget(max_disk_bytes=4)), tmp_path, "RENDER", 0)
        check_budget(_job(ResourceBudget(max_disk_bytes=5)), tmp_path, "RENDER", 0)
    finally:
        outside.unlink()
