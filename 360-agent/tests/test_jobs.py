import json

import pytest

from agent360.jobs import ArtifactRef, JobManifest, OutputTarget, ResourceBudget, submit_edit_job


def test_mp4_only_job_is_lightweight_and_queued():
    job = submit_edit_job(
        "~/Movies/SkiTrip",
        "找出所有精彩片段",
        output=OutputTarget(target_duration_seconds=180),
        budget=ResourceBudget(max_model_calls=20),
    )

    assert job.job_id.startswith("job_")
    assert job.status == "QUEUED"
    assert job.output.format == "mp4"
    assert not job.output.include_uep
    assert job.stage_refs == {}
    assert "shot_plan" not in job.model_dump()


def test_job_manifest_stores_artifact_references_not_embedded_projects():
    job = JobManifest(
        job_id="job_001",
        source_directory="/tmp/source",
        task="render clips",
        output=OutputTarget(include_uep=True),
    )
    job.stage_refs["shot_plan"] = "shotplan_001"
    payload = json.loads(job.model_dump_json(by_alias=True))

    assert payload["stage_refs"]["shot_plan"] == "shotplan_001"
    assert payload["output"]["include_uep"] is True
    assert payload["artifacts"] == []


def test_output_target_requires_at_least_one_delivery():
    with pytest.raises(ValueError, match="at least one"):
        OutputTarget(individual_clips=False, highlight_reel=False, include_uep=False)


def test_output_target_validates_aspect_ratio():
    assert OutputTarget(aspect_ratio="9:16").aspect_ratio == "9:16"
    with pytest.raises(ValueError):
        OutputTarget(aspect_ratio="4:3")


def test_delivered_artifact_does_not_complete_business_acceptance():
    job = submit_edit_job("/tmp/source", "find a shot")
    job.status = "DELIVERED"
    job.artifacts = [
        ArtifactRef(artifact_id="reel", kind="mp4", status="AVAILABLE", uri="reel.mp4"),
        ArtifactRef(artifact_id="preview", kind="mp4", status="FAILED", uri="failed.mp4"),
    ]
    result = job.task_result()
    assert result["status"] == "partial_result"
    assert result["evidence_refs"] == ["reel.mp4"]
    assert result["missing_conditions"][0]["code"] == "business_acceptance_pending"
